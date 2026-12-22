"""Archive accounts of any status listed by archive filename; retain history.

    docker compose exec -T api python /app/cleanup_matches.py --matches - < matches.txt
    docker compose exec -T api python /app/cleanup_matches.py --matches - --apply < matches.txt

Default is read-only. --apply requires no interactive confirmation. No age
or status filter: exact archive filenames from the supplied list qualify.
ACTIVE and AVAILABLE accounts are included. Existing ARCHIVED accounts are
cleaned too; sessions/messages retain their existing statuses and history.
Pending cleanup from a previous invocation of this script is resumable by audit.
"""
from __future__ import annotations

import argparse
import asyncio
from dataclasses import dataclass, field
from pathlib import Path
import sys

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import and_, or_, select, update

from app.models import Account, Log
from app.models.account import AccountStatus
from app.services.account_archive import FileCleanupStats, cleanup_archived_files
from app.services.log import log_service


@dataclass
class Summary:
    entries: int = 0
    unique_names: int = 0
    candidates: int = 0
    archived: int = 0
    resumed: int = 0
    skipped: int = 0
    names_without_candidates: int = 0
    unfinished: int = 0
    commit_unknown: bool = False
    files: FileCleanupStats = field(default_factory=FileCleanupStats)


def load_names(text: str, summary: Summary) -> list[str]:
    names = []
    seen = set()
    for line_number, line in enumerate(text.removeprefix("\ufeff").splitlines(), 1):
        name = line.strip()
        if not name:
            continue
        if (Path(name).name != name or "/" in name or "\\" in name
                or not name.endswith(".tar.gz")):
            raise ValueError(f"Недопустимое имя архива в строке {line_number}")
        summary.entries += 1
        if name not in seen:
            seen.add(name)
            names.append(name)
    summary.unique_names = len(names)
    return names


def resume_log_match(names):
    return and_(
        Log.event == "account.status", Log.status == "archived",
        Log.source == "cli",
        Log.context["reason"].astext == "matches_cleanup",
        Log.context["archive_file_name"].astext.in_(names),
    )


def eligible(names):
    # Audit retains the original archive name even after file_name becomes NULL,
    # allowing a subsequent run to finish a failed profile unlink.
    previous_run = select(Log.id).where(
        Log.account_id == Account.id, resume_log_match(names),
    ).exists()
    return or_(
        Account.file_name.in_(names),
        and_(Account.status == AccountStatus.ARCHIVED, previous_run,
             or_(Account.file_name.is_not(None), Account.profile_file_name.is_not(None))),
    )


async def process(db, names: list[str], summary: Summary, *, apply: bool) -> None:
    for offset in range(0, len(names), 200):
        group = names[offset:offset + 200]
        # Separate lookups keep the archive filename predicate indexable;
        # do not evaluate a correlated audit lookup for every account.
        new_accounts = select(Account.id, Account.file_name).where(
            Account.file_name.in_(group),
        )
        pending_accounts = select(Account.id, Account.file_name).join(
            Log, Log.account_id == Account.id,
        ).where(
            Account.status == AccountStatus.ARCHIVED, resume_log_match(group),
            or_(Account.file_name.is_not(None), Account.profile_file_name.is_not(None)),
        )
        rows = (await db.execute(
            new_accounts.union(pending_accounts).order_by("id")
        )).all()
        summary.candidates += len(rows)
        matched = {row.file_name for row in rows}
        # Names with no matching accounts do not cause any file deletion.
        summary.names_without_candidates += len(set(group) - matched)
        await db.commit()  # Read transaction only; also bounds the dry-run scan.
        if not apply:
            continue
        ids = [row.id for row in rows]
        for start in range(0, len(ids), 100):
            selected_ids = ids[start:start + 100]
            # Recheck filenames/retry eligibility under a lock. Concurrently
            # locked accounts are skipped; a changed status alone is not excluded.
            batch = (await db.execute(select(
                Account.id, Account.status, Account.user_id, Account.geo,
                Account.file_name, Account.profile_file_name,
            ).where(Account.id.in_(selected_ids), eligible(group))
                .order_by(Account.id).with_for_update(skip_locked=True))).all()
            summary.skipped += len(selected_ids) - len(batch)
            changed = 0
            for row in batch:
                if row.status != AccountStatus.ARCHIVED:
                    await db.execute(update(Account).where(Account.id == row.id).values(
                        status=AccountStatus.ARCHIVED,
                    ))
                    changed += 1
                elif row.file_name not in group or await db.scalar(select(
                    select(Log.id).where(
                        Log.account_id == row.id, resume_log_match([row.file_name]),
                    ).exists()
                )):
                    continue
                # Also enroll previously archived accounts in this script's
                # retry audit before cleanup can clear their archive filename.
                await log_service.record(
                    db, event="account.status", source="cli",
                    geo=row.geo,
                    account_id=row.id, user_id=row.user_id,
                    status=AccountStatus.ARCHIVED,
                    context={"reason": "matches_cleanup",
                             "archive_file_name": row.file_name,
                             "profile_file_name": row.profile_file_name},
                    commit=False,
                )
            summary.commit_unknown = True
            await db.commit()
            summary.commit_unknown = False
            summary.archived += changed
            summary.resumed += len(batch) - changed
            # Release files now, not after archiving the entire list.
            for row in batch:
                if not await cleanup_archived_files(
                    db, row.id, source="cli", stats=summary.files,
                ):
                    summary.unfinished += 1
            print(f"Прогресс: архивировано {summary.archived}, "
                  f"удалено архивов {summary.files.archives_deleted}, "
                  f"профилей {summary.files.profiles_deleted}", flush=True)


def print_summary(summary: Summary, *, apply: bool) -> None:
    print("\nИТОГИ " + ("ОЧИСТКИ" if apply else "ПРОВЕРКИ БЕЗ ИЗМЕНЕНИЙ"))
    for label, value in (
        ("Непустых строк списка", summary.entries),
        ("Уникальных имён архивов", summary.unique_names),
        ("Повторов в списке", summary.entries - summary.unique_names),
        ("Подходящих аккаунтов при поиске (включая повторную очистку)", summary.candidates),
        ("Переведено в ARCHIVED (commit подтверждён)", summary.archived),
        ("Направлено на очистку уже архивированных аккаунтов", summary.resumed),
        ("Пропущено: аккаунт изменился или занят", summary.skipped),
        ("Имён без подходящей ссылки file_name при поиске", summary.names_without_candidates),
        ("Реально удалено архивов этим запуском", summary.files.archives_deleted),
        ("Реально удалено профилей этим запуском", summary.files.profiles_deleted),
        ("Файлов уже не было на диске", summary.files.missing_files),
        ("Пропусков удаления общих файлов при очистке ссылок", summary.files.shared_files),
        ("Ошибок очистки файлов/сохранения результата", summary.files.errors),
        ("Аккаунтов с незавершённой очисткой", summary.unfinished),
    ):
        print(f"{label}: {value}")
    if summary.commit_unknown:
        print("Результат последнего commit неизвестен: статистика аккаунтов может быть неполной.")
    print("Записи аккаунтов, сессии, сообщения и старые логи из БД не удаляются.")


async def run(names: list[str], summary: Summary, *, apply: bool) -> None:
    from app.adapters.db.session import async_session, engine
    try:
        async with async_session() as db:
            try:
                await process(db, names, summary, apply=apply)
            except BaseException:
                await db.rollback()
                raise
    finally:
        await engine.dispose()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--matches", default="matches.txt", help="Путь к списку; '-' — читать stdin.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--apply", action="store_true", help="Выполнить архивирование и удаление файлов.")
    mode.add_argument("--dry-run", action="store_true", help="Только проверка (по умолчанию).")
    args = parser.parse_args(argv)
    print("Обрабатываются все статусы, включая ACTIVE и AVAILABLE. "
          "С --apply удаляются архивы и профили; статусы сессий не меняются.")
    summary = Summary()
    exit_code = 0
    try:
        text = sys.stdin.read() if args.matches == "-" else Path(args.matches).read_text(encoding="utf-8-sig")
        names = load_names(text, summary)
        if names:
            asyncio.run(run(names, summary, apply=args.apply))
        if summary.unfinished or summary.skipped:
            exit_code = 1
    except KeyboardInterrupt:
        print("Прервано. Часть изменений могла сохраниться; запуск можно повторить.", file=sys.stderr)
        exit_code = 130
    except Exception as error:
        from app.cleanup_banned_files import database_error_summary
        print(f"Ошибка: {type(error).__name__}. {database_error_summary(error)}", file=sys.stderr)
        if isinstance(error, ValueError):
            print(str(error), file=sys.stderr)
        print("Проверьте причину перед повторным запуском. Итоги могут быть неполными.", file=sys.stderr)
        exit_code = 1
    finally:
        print_summary(summary, apply=args.apply)
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
