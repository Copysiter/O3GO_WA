"""Remove unreferenced root archives, never account rows.

Default: dry-run. --apply only considers files whose mtime AND ctime are at
least 15 minutes old. Stopped writers are no longer required, but uploads or
DB writes delayed beyond that window still risk losing an unreferenced file.
A PostgreSQL SHARE table lock prevents account writes throughout the apply
scan and deletion; it cannot prevent filesystem writers.
Recovery candidates (same prefix as a missing account archive) are kept unless
--include-recovery-candidates is explicitly supplied. No account age/status/user filter.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import stat
import sys
import time
from dataclasses import dataclass
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import text

from app.missing_files import DEFAULT_UPLOAD_DIR, SCAN_BATCH_SIZE, _file_prefix
from app.utils.account_files import account_file_exists


MIN_FILE_AGE_NS = 15 * 60 * 1_000_000_000


def age_cutoff_ns():
    return time.time_ns() - MIN_FILE_AGE_NS


def old_enough(info, cutoff_ns):
    # ctime is metadata-change time, not creation time on Linux.
    return max(info.st_mtime_ns, info.st_ctime_ns) <= cutoff_ns


@dataclass
class Summary:
    checked_accounts: int = 0
    archives: int = 0
    unreferenced: int = 0
    recovery_kept: int = 0
    recent_kept: int = 0
    candidates: int = 0
    candidate_bytes: int = 0
    deleted: int = 0
    deleted_bytes: int = 0
    changed_or_missing: int = 0
    errors: int = 0
    scan_complete: bool = False


def identity(info):
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def archive_snapshot(directory: Path):
    """Only regular root *.tar.gz files; never follow directory/file symlinks."""
    result = {}
    with os.scandir(directory) as entries:
        for entry in entries:
            if not entry.name.endswith(".tar.gz"):
                continue
            info = entry.stat(follow_symlinks=False)
            if stat.S_ISREG(info.st_mode):
                result[entry.name] = info
    return result


def add_references(directory, rows, referenced, missing_prefixes):
    for _, name in rows:
        # Also protect aliases such as ./archive.tar.gz, absolute paths and
        # symlinks referenced by an account, rather than deleting their targets.
        referenced.add(name)
        resolved = (directory / name).resolve()
        if resolved.parent == directory:
            referenced.add(resolved.name)
        if not account_file_exists(directory, name):
            prefix = _file_prefix(name)
            if prefix is not None:
                missing_prefixes.add(prefix)


def unlink_unchanged(directory, fd, name, expected):
    root = directory.stat()
    opened = os.fstat(fd)
    if (root.st_dev, root.st_ino) != (opened.st_dev, opened.st_ino):
        raise RuntimeError("Archive directory changed")
    try:
        current = os.stat(name, dir_fd=fd, follow_symlinks=False)
    except FileNotFoundError:
        return False
    if (not stat.S_ISREG(current.st_mode)
            or identity(current) != identity(expected)
            or not old_enough(current, age_cutoff_ns())):
        return False
    try:
        os.unlink(name, dir_fd=fd)
    except FileNotFoundError:
        return False
    return True


async def process(db, directory: Path, summary: Summary, *, apply=False,
                  include_recovery_candidates=False, details=False):
    from app.crud.account import account

    directory = directory.resolve(strict=True)
    # Freeze the selection boundary: files must already be old at scan start.
    cutoff_ns = age_cutoff_ns()
    # The caller owns the transaction. No commits or account mutations here.
    if apply:
        await db.execute(text("SET LOCAL lock_timeout = '5s'"))
        await db.execute(text('LOCK TABLE "account" IN SHARE MODE'))
    files = await asyncio.to_thread(archive_snapshot, directory)
    summary.archives = len(files)
    referenced, missing_prefixes = set(), set()
    before_id = None
    while True:
        rows = await account.list_archive_files(db, before_id=before_id, limit=SCAN_BATCH_SIZE)
        if not rows:
            break
        await asyncio.to_thread(add_references, directory, rows, referenced, missing_prefixes)
        summary.checked_accounts += len(rows)
        before_id = rows[-1][0]
        if len(rows) < SCAN_BATCH_SIZE:
            break
    unreferenced = sorted(files.keys() - referenced)
    summary.unreferenced = len(unreferenced)
    candidates = []
    for name in unreferenced:
        if not old_enough(files[name], cutoff_ns):
            summary.recent_kept += 1
            continue
        if not include_recovery_candidates and _file_prefix(name) in missing_prefixes:
            summary.recovery_kept += 1
            continue
        candidates.append(name)
        summary.candidate_bytes += files[name].st_size
    summary.candidates = len(candidates)
    summary.scan_complete = True
    print(f"Проверка завершена. Кандидатов на удаление: {summary.candidates}", flush=True)
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for index, name in enumerate(candidates, 1):
            action = "would_delete"
            if apply:
                try:
                    # Keep unlink and accounting in the same task: cancellation
                    # must not close/reuse fd while a worker is still deleting.
                    removed = unlink_unchanged(directory, fd, name, files[name])
                except OSError as error:
                    summary.errors += 1
                    action = "error"
                    print(json.dumps({"file_name": name, "error": type(error).__name__}), file=sys.stderr)
                else:
                    if removed:
                        summary.deleted += 1
                        summary.deleted_bytes += files[name].st_size
                        action = "deleted"
                    else:
                        summary.changed_or_missing += 1
                        action = "changed_or_missing"
            if details:
                print(json.dumps({"file_name": name, "size": files[name].st_size, "action": action}))
            if apply and index % 1000 == 0:
                # Detect lost DB connections/locks before continuing another batch.
                await db.execute(text("SELECT 1"))
                print(f"Обработано: {index}; удалено: {summary.deleted}; ошибок: {summary.errors}", flush=True)
            if apply:
                await asyncio.sleep(0)
    finally:
        os.close(fd)


async def run(directory, summary, **options):
    from app.adapters.db.session import async_session, engine

    try:
        async with async_session() as db:
            async with db.begin():
                await process(db, directory, summary, **options)
    finally:
        await engine.dispose()


def print_summary(summary):
    print("\nИТОГИ (частичные, если выполнение прервано)")
    print(f"Проверка БД завершена: {'да' if summary.scan_complete else 'нет'}")
    print(f"Проверено аккаунтов с непустым file_name: {summary.checked_accounts}")
    print(f"Обычных архивов .tar.gz в корне каталога: {summary.archives}")
    print(f"Архивов без ссылок (с учётом путей и символьных ссылок): {summary.unreferenced}")
    print(f"Сохранено свежих файлов (mtime или ctime моложе 15 минут): {summary.recent_kept}")
    print(f"Сохранено возможных вариантов восстановления среди старых файлов: {summary.recovery_kept}")
    print(f"Кандидатов на удаление: {summary.candidates}")
    print(f"Размер кандидатов: {summary.candidate_bytes} байт ({summary.candidate_bytes / 1024**3:.2f} ГиБ)")
    print(f"Фактически удалено файлов: {summary.deleted}")
    print(f"Размер удалённых файлов: {summary.deleted_bytes} байт ({summary.deleted_bytes / 1024**3:.2f} ГиБ)")
    print(f"Пропущено изменившихся/исчезнувших файлов: {summary.changed_or_missing}")
    print(f"Ошибок удаления: {summary.errors}")
    print("Размер файлов не равен гарантированно освобождённому месту: проверьте df -h.")
    print("Записи БД, профили и вложенные каталоги не изменялись.")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="Только проверка (по умолчанию).")
    mode.add_argument("--apply", action="store_true", help="Удалять архивы без ссылок. Необратимо.")
    parser.add_argument("--writers-stopped", action="store_true", help="Устаревший необязательный флаг для совместимости; не отключает порог 15 минут.")
    parser.add_argument("--include-recovery-candidates", action="store_true", help="Удалять также возможные варианты восстановления отсутствующих архивов.")
    parser.add_argument("--upload-dir", type=Path, default=DEFAULT_UPLOAD_DIR)
    parser.add_argument("--details", action="store_true", help="Вывести имена и действия в JSON.")
    args = parser.parse_args(argv)
    summary = Summary()
    code = 0
    print("Режим: " + ("УДАЛЕНИЕ" if args.apply else "проверка без изменений"), flush=True)
    print("Удаляются только файлы, у которых mtime и ctime не новее 15 минут назад.", flush=True)
    if args.apply:
        print("Внимание: запись в account блокируется на время очистки. Порог 15 минут не исключает риск при длительных загрузках/задержках БД.", flush=True)
    try:
        directory = args.upload_dir.expanduser().resolve(strict=True)
        print(f"Каталог: {directory}", flush=True)
        asyncio.run(run(directory, summary, apply=args.apply,
                        include_recovery_candidates=args.include_recovery_candidates, details=args.details))
        if summary.errors or summary.changed_or_missing:
            code = 1
    except KeyboardInterrupt:
        print("Выполнение прервано. См. частичные итоги ниже.", file=sys.stderr)
        code = 130
    except Exception as error:
        # Do not expose SQL parameters, credentials or account row contents.
        print(f"Ошибка проверки/очистки: {type(error).__name__}. Выполнение прекращено.", file=sys.stderr)
        sqlstate = getattr(getattr(error, "orig", None), "sqlstate", None)
        if isinstance(sqlstate, str) and len(sqlstate) == 5 and sqlstate.isascii() and sqlstate.isalnum():
            print(f"SQLSTATE: {sqlstate}", file=sys.stderr)
            if sqlstate == "55P03":
                print("Не удалось получить блокировку account. Остановите конкурирующие операции и повторите проверку.", file=sys.stderr)
        code = 1
    finally:
        print_summary(summary)
        if not args.apply:
            print("Проверка без изменений: БД и файлы не изменялись.")
        elif summary.deleted:
            print("Удалённые файлы не восстанавливаются откатом транзакции БД.")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
