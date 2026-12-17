"""Interactive account/archive maintenance. --dry-run never changes data.

All default answers mean skip. Physical account deletion requires DELETE.
Only root regular .tar.gz archives are inventoried. Alternatives must be free,
>=1 MiB, >=15 minutes old by mtime/ctime, with the newest numeric name timestamp.
Already archived accounts are excluded from missing-file restoration/actions.
Profiles of selected accounts are cleaned, but never independently inventoried.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import delete, select, text, update

from app.cleanup_unreferenced_archives import (
    age_cutoff_ns, archive_snapshot, identity, old_enough,
)
from app.missing_files import DEFAULT_UPLOAD_DIR, _file_prefix
from app.missing_files_full import parse_archive_timestamp
from app.models import Account, Log
from app.models.account import AccountStatus
from app.utils.account_files import account_file_exists

MIB = 1024 * 1024
ARCHIVED = int(AccountStatus.ARCHIVED)


@dataclass
class Plan:
    rows: dict = field(default_factory=dict)
    files: dict = field(default_factory=dict)
    restore: dict = field(default_factory=dict)  # id -> (old_name, new_name)
    missing: set = field(default_factory=set)
    small: dict = field(default_factory=dict)  # file -> referencing account ids
    recent: int = 0


@dataclass
class Results:
    restored: int = 0
    archived: int = 0
    accounts_deleted: int = 0
    archives_deleted: int = 0
    profiles_deleted: int = 0
    deleted_bytes: int = 0
    shared: int = 0
    skipped: int = 0
    errors: int = 0


def root_name(directory, name):
    """Normalize references, including aliases, for shared-file protection."""
    if not name:
        return None
    path = (directory / name).resolve()
    return path.name if path.parent == directory else None


def refs(rows, directory, column):
    result = {}
    for row in rows.values():
        name = root_name(directory, row[column])
        if name:
            result.setdefault(name, set()).add(row["id"])
    return result


async def read_rows(db):
    # Column-only reads avoid loading account/session relationships.
    columns = (Account.id, Account.user_id, Account.geo, Account.status,
               Account.file_name, Account.profile_file_name)
    return {row.id: dict(row._mapping) for row in (await db.execute(select(*columns))).all()}


def make_plan(directory, rows):
    plan = Plan(rows=rows, files=archive_snapshot(directory))
    cutoff = age_cutoff_ns()
    used = refs(rows, directory, "file_name")
    alternatives = {}
    for name, info in plan.files.items():
        if not old_enough(info, cutoff):
            plan.recent += 1
            continue
        if info.st_size < MIB:
            plan.small[name] = used.get(name, set())
        elif name not in used:
            timestamp = parse_archive_timestamp(name)
            if timestamp is not None:
                alternatives.setdefault(_file_prefix(name), []).append((timestamp, name))
    for choices in alternatives.values():
        choices.sort(reverse=True)
    for account_id, row in sorted(rows.items()):
        name = row["file_name"]
        if not name or row["status"] == ARCHIVED or account_file_exists(directory, name):
            continue
        # Unsafe/path-shaped missing references cannot identify root alternatives.
        prefix = _file_prefix(name)
        choices = alternatives.get(prefix, []) if prefix is not None else []
        if choices:
            _, replacement = choices.pop(0)
            plan.restore[account_id] = (name, replacement)
        else:
            plan.missing.add(account_id)
    return plan


async def scan(db, directory):
    return await asyncio.to_thread(make_plan, directory, await read_rows(db))


async def lock(db):
    # Serialize account changes, but never wait for user input under this lock.
    await db.execute(text("SET LOCAL lock_timeout = '5s'"))
    await db.execute(text('LOCK TABLE "account" IN SHARE ROW EXCLUSIVE MODE'))


def audit(db, row, event, reason, **context):
    db.add(Log(event=event, source="cli", geo=row.get("geo"),
               account_id=None if event == "account.delete" else row.get("id"),
               user_id=row.get("user_id"),
               status="archived" if event == "account.status" else None,
               context={"reason": reason, "script": "account_profiling",
                        "target_account_id": row.get("id"), **context}))


async def restore(db, directory, approved, results):
    count = 0
    async with db.begin():
        await lock(db)
        current = await scan(db, directory)
        for account_id, assignment in approved.restore.items():
            if current.restore.get(account_id) != assignment:
                results.skipped += 1
                continue
            old, new = assignment
            # The preview file itself must still be the same file.
            if identity(current.files[new]) != identity(approved.files[new]):
                results.skipped += 1
                continue
            await db.execute(update(Account).where(Account.id == account_id).values(file_name=new))
            audit(db, current.rows[account_id], "account.update", "profiling_restore",
                  old_file_name=old, new_file_name=new)
            count += 1
    results.restored += count


def snapshot_file(directory, name):
    """None means absent. Reject symlinks, subdirectories and unsafe names."""
    if not name:
        return None
    if Path(name).name != name or name in (".", ".."):
        raise ValueError("Unsafe filename")
    path = directory / name
    if path.is_symlink():
        raise ValueError("Symlink is not a deletion target")
    try:
        info = path.stat()
    except FileNotFoundError:
        return None
    import stat
    if not stat.S_ISREG(info.st_mode):
        raise ValueError("Not a regular file")
    return info


def unchanged(directory, name, expected):
    current = snapshot_file(directory, name)
    return (current is None and expected is None) or (
        current is not None and expected is not None and identity(current) == identity(expected)
    )


async def act(db, directory, approved, kind, action, results):
    """Commit ARCHIVED first; clean files next; delete rows only after cleanup.

    Errors leave archived rows/references for the existing hourly retry queue.
    A later run requires fresh consent; deletion is never automatically queued.
    """
    if action == "skip":
        return
    profile_dir = directory / "profile"
    staged, expected, orphans = {}, {}, {}
    changed = 0
    async with db.begin():
        await lock(db)
        current = await scan(db, directory)
        selected = set()
        if kind == "missing":
            for account_id in approved.missing:
                if (account_id in current.missing
                        and current.rows[account_id] == approved.rows[account_id]):
                    selected.add(account_id)
                else:
                    results.skipped += 1
        else:
            for name, ids in approved.small.items():
                if (name not in current.small or ids != current.small[name]
                        or identity(current.files[name]) != identity(approved.files[name])
                        or any(current.rows[i] != approved.rows[i] for i in ids)):
                    results.skipped += 1
                    continue
                if ids:
                    selected.update(ids)
                else:
                    orphans[name] = current.files[name]
        for account_id in sorted(selected):
            row = current.rows[account_id]
            try:
                archive_info = snapshot_file(directory, row["file_name"])
                profile_info = snapshot_file(profile_dir, row["profile_file_name"])
            except (OSError, ValueError):
                results.skipped += 1
                continue
            staged[account_id] = dict(row, status=ARCHIVED)
            expected[account_id] = (archive_info, profile_info)
            if row["status"] != ARCHIVED:
                await db.execute(update(Account).where(Account.id == account_id).values(status=ARCHIVED))
                audit(db, row, "account.status", "profiling_" + kind,
                      requested_action=action, file_name=row["file_name"],
                      profile_file_name=row["profile_file_name"])
                changed += 1
    results.archived += changed
    if not staged and not orphans:
        return
    # Separate transaction: a failed archival commit can never remove files.
    async with db.begin():
        await lock(db)
        rows = await read_rows(db)
        valid = set()
        for account_id, row in staged.items():
            if rows.get(account_id) != row:
                results.skipped += 1
                continue
            try:
                same = unchanged(directory, row["file_name"], expected[account_id][0]) if row["file_name"] else True
                same &= unchanged(profile_dir, row["profile_file_name"], expected[account_id][1]) if row["profile_file_name"] else True
            except (OSError, ValueError):
                same = False
            if same:
                valid.add(account_id)
            else:
                results.skipped += 1
        failed = set()
        for index, (column, folder, counter) in enumerate((
                ("file_name", directory, "archives_deleted"),
                ("profile_file_name", profile_dir, "profiles_deleted"))):
            references = refs(rows, folder, column)
            tasks = {}
            for account_id in valid:
                name = rows[account_id][column]
                if name:
                    tasks.setdefault(name, (expected[account_id][index], set()))[1].add(account_id)
            if index == 0:
                for name, info in orphans.items():
                    tasks.setdefault(name, (info, set()))
            for name, (info, ids) in tasks.items():
                shared = bool(references.get(name, set()) - valid)
                deleted = False
                try:
                    if not shared:
                        if not unchanged(folder, name, info):
                            results.skipped += 1
                            failed.update(ids)
                            continue
                        if info is not None:
                            (folder / name).unlink()
                            deleted = True
                            setattr(results, counter, getattr(results, counter) + 1)
                            results.deleted_bytes += info.st_size
                    else:
                        results.shared += 1
                    for account_id in ids:
                        await db.execute(update(Account).where(Account.id == account_id).values(
                            **{column: None}, updated_at=Account.updated_at))
                    audit(db, {}, "account.file.delete", "profiling_" + kind,
                          file_kind="archive" if index == 0 else "profile",
                          file_name=name, deleted=deleted, shared=shared,
                          account_ids=sorted(ids))
                except OSError as error:
                    failed.update(ids)
                    results.errors += 1
                    print(json.dumps({"file_name": name, "error": type(error).__name__}), file=sys.stderr)
        deleted_accounts = 0
        if action == "delete":
            for account_id in sorted(valid - failed):
                row = rows[account_id]
                audit(db, row, "account.delete", "profiling_" + kind,
                      file_name=row["file_name"], profile_file_name=row["profile_file_name"])
                await db.execute(delete(Account).where(Account.id == account_id))
                deleted_accounts += 1
    results.accounts_deleted += deleted_accounts


def report(plan, details=False):
    print(f"Аккаунтов с альтернативой: {len(plan.restore)}")
    print(f"Аккаунтов без архива и без свободной подходящей альтернативы: {len(plan.missing)}")
    print(f"Архивов меньше 1 МиБ (возраст >=15 минут): {len(plan.small)}")
    print(f"Ссылающихся на маленькие архивы аккаунтов: {len(set().union(*plan.small.values())) if plan.small else 0}")
    print(f"Свежих архивов исключено из подбора и удаления: {plan.recent}")
    if details:
        for account_id, names in plan.restore.items():
            print(json.dumps({"account_id": account_id, "old": names[0], "new": names[1]}))
        print(json.dumps({"missing_account_ids": sorted(plan.missing)}))
        for name, ids in plan.small.items():
            print(json.dumps({"small_file": name, "account_ids": sorted(ids)}))


def answer(prompt):
    try:
        return input(prompt).strip()
    except EOFError:
        return ""


def action_prompt(title):
    print(title)
    print("0 — ничего не делать; 1 — удалить архивы/профили и архивировать аккаунты; 2 — удалить архивы/профили и аккаунты.")
    return {"1": "archive", "2": "delete"}.get(answer("Выбор [0]: "), "skip")


def choices(plan):
    restore_choice = bool(plan.restore) and answer("Подставить найденные альтернативы? [y/N]: ").lower() == "y"
    missing = action_prompt("Для всех аккаунтов без подходящей альтернативы:") if plan.missing else "skip"
    small = action_prompt("Для всех маленьких архивов и ссылающихся аккаунтов (включая архивированные):") if plan.small else "skip"
    if "delete" in (missing, small):
        print("ВНИМАНИЕ: удаление аккаунтов каскадно удаляет связанные сессии, сообщения и историю. Отката после commit нет.")
        if answer("Для подтверждения физического удаления аккаунтов введите DELETE: ") != "DELETE":
            missing = "skip" if missing == "delete" else missing
            small = "skip" if small == "delete" else small
    return restore_choice, missing, small


async def run(directory, results, dry_run=False, details=False):
    from app.adapters.db.session import async_session, engine
    try:
        async with async_session() as db:
            async with db.begin():
                plan = await scan(db, directory)
            report(plan, details)
            if dry_run:
                print("Проверка завершена. БД и файлы не изменялись.")
                return
            restore_choice, missing, small = choices(plan)
            if restore_choice:
                await restore(db, directory, plan, results)
            await act(db, directory, plan, "missing", missing, results)
            await act(db, directory, plan, "small", small, results)
    finally:
        await engine.dispose()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="Только отчёт, без вопросов и изменений.")
    parser.add_argument("--details", action="store_true", help="Показать имена файлов и ID аккаунтов.")
    parser.add_argument("--upload-dir", type=Path, default=DEFAULT_UPLOAD_DIR)
    args = parser.parse_args(argv)
    results = Results()
    code = 0
    try:
        directory = args.upload_dir.expanduser().resolve(strict=True)
        if not directory.is_dir() or (directory / "profile").is_symlink():
            raise ValueError("Unsafe storage directory")
        print(f"Каталог: {directory}; 1 МиБ = {MIB} байт.")
        print("Профили выбранных аккаунтов тоже удаляются. Общие файлы сохраняются.")
        print("Во время изменений запись в account блокируется. 15 минут не исключают риск зависших загрузок; рекомендуется окно обслуживания.")
        asyncio.run(run(directory, results, args.dry_run, args.details))
        if results.errors or results.skipped:
            code = 1
    except KeyboardInterrupt:
        print("Прервано. Ранее подтверждённые изменения могли сохраниться.", file=sys.stderr)
        code = 130
    except Exception as error:
        print(f"Ошибка: {type(error).__name__}. Ранее подтверждённые изменения могли сохраниться.", file=sys.stderr)
        code = 1
    finally:
        print("Итоги (при ошибке — частичные):")
        print(f"Восстановлено ссылок: {results.restored}; переходов в ARCHIVED: {results.archived}; удалено аккаунтов: {results.accounts_deleted}")
        print(f"Удалено архивов: {results.archives_deleted}; профилей: {results.profiles_deleted}; размер: {results.deleted_bytes} байт")
        print(f"Общих файлов сохранено: {results.shared}; пропущено изменившихся/небезопасных объектов: {results.skipped}; ошибок: {results.errors}")
        print("При незавершённой очистке аккаунты остаются ARCHIVED для фонового повтора. Физическое удаление аккаунтов автоматически не повторяется.")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
