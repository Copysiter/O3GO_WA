"""Run the hourly archival/file cleanup immediately, without confirmation.

    docker compose exec api python /app/cleanup_banned_files.py
    docker compose exec api python /app/cleanup_banned_files.py --dry-run

Only files are deleted. Account/session/message/log rows remain in the database.
Old BANNED accounts become ARCHIVED; previously pending ARCHIVED file cleanup is
also retried. The age threshold is strictly one calendar month by updated_at.
"""
from __future__ import annotations

import argparse
import asyncio
import re
from datetime import datetime, timezone
from pathlib import Path
import sys

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def database_error_summary(error: Exception) -> str:
    """Report driver types and SQLSTATE, never SQL, parameters or row contents."""
    from sqlalchemy.exc import DBAPIError

    if not isinstance(error, DBAPIError):
        return ""
    seen = set()
    pending = [error]
    classes = []
    sqlstate = None
    while pending and len(seen) < 12:
        item = pending.pop(0)
        if id(item) in seen:
            continue
        seen.add(id(item))
        classes.append(type(item).__name__)
        for field in ("sqlstate", "pgcode"):
            value = getattr(item, field, None)
            if isinstance(value, str) and re.fullmatch(r"[0-9A-Z]{5}", value):
                sqlstate = sqlstate or value
        for field in ("orig", "__cause__", "__context__"):
            nested = getattr(item, field, None)
            if isinstance(nested, BaseException):
                pending.append(nested)
    hints = {
        "40P01": "PostgreSQL обнаружил взаимную блокировку транзакций.",
        "55P03": "Не удалось получить блокировку (возможно, истёк lock_timeout).",
        "57014": "Запрос отменён (в том числе возможен statement_timeout).",
        "53100": "На стороне PostgreSQL закончилось место на диске.",
        "53200": "PostgreSQL сообщил о нехватке памяти.",
        "53300": "Превышен лимит подключений PostgreSQL.",
        "54000": "Превышен программный лимит PostgreSQL.",
        "23502": "Нарушено ограничение NOT NULL.",
        "23503": "Нарушен внешний ключ.",
        "23505": "Нарушено ограничение уникальности.",
        "23514": "Нарушено ограничение CHECK.",
        "22001": "Значение не помещается в строковую колонку.",
        "42P01": "В БД отсутствует требуемая таблица.",
        "42703": "В БД отсутствует требуемая колонка.",
        "08006": "Ошибка соединения с PostgreSQL.",
    }
    return (
        f"SQLSTATE: {sqlstate or 'не получен'}. "
        f"Типы ошибок: {' -> '.join(dict.fromkeys(classes))}. "
        f"{hints.get(sqlstate, 'Подробности причины нужно проверить в журнале PostgreSQL.')} "
        f"Соединение признано недействительным: {error.connection_invalidated}."
    )


async def run_cleanup(db, *, dry_run: bool = False, now: datetime | None = None) -> int:
    from sqlalchemy import func, or_, select
    from app.models.account import Account, AccountStatus
    from app.services.account_archive import (
        archive_old_banned_accounts, banned_archive_cutoff, retry_archived_files,
    )

    now = now or datetime.now(timezone.utc)
    cutoff = banned_archive_cutoff(now)
    old_banned = select(func.count()).select_from(Account).where(
        Account.status == AccountStatus.BANNED, Account.updated_at < cutoff,
    )
    pending_cleanup = select(func.count()).select_from(Account).where(
        Account.status == AccountStatus.ARCHIVED,
        or_(Account.file_name.is_not(None), Account.profile_file_name.is_not(None)),
    )
    candidates = await db.scalar(old_banned)
    pending = await db.scalar(pending_cleanup)
    print(f"Граница updated_at (строго раньше, UTC): {cutoff.isoformat()}")
    print(f"Забаненных аккаунтов старше одного месяца: {candidates}")
    print(f"Архивных аккаунтов с незавершённой очисткой: {pending}")
    if dry_run:
        print("Проверка завершена. БД и файлы не изменялись.")
        return 0

    await db.commit()  # Release the read transaction before batch processing.
    print("Запуск без подтверждения: архивирование и удаление архива и профиля.", flush=True)
    print("Этап 1/3: перевод BANNED в ARCHIVED и запись аудита в БД.", flush=True)
    archived = await archive_old_banned_accounts(
        db, now=now,
        on_batch_committed=lambda count: print(
            f"Подтверждён commit: всего переведено в ARCHIVED {count}.", flush=True,
        ),
    )
    print("Этап 2/3: удаление файлов и очистка ссылок.", flush=True)
    await retry_archived_files(db)
    print("Этап 3/3: проверка оставшихся аккаунтов.", flush=True)
    remaining = await db.scalar(pending_cleanup)
    unprocessed = await db.scalar(old_banned)
    print(f"Переведено в ARCHIVED: {archived}")
    print(f"Осталось архивных аккаунтов с неочищенными ссылками: {remaining}")
    print(f"Осталось подходящих BANNED (например, занятых другой операцией): {unprocessed}")
    print("Аккаунты, сессии, сообщения и старые логи сохранены в БД.")
    print("Общие файлы сохраняются, если на них ссылаются другие аккаунты.")
    if remaining or unprocessed:
        print("Обработка неполная. Повторите запуск или дождитесь ежечасной задачи.")
        return 1
    return 0


async def run(*, dry_run: bool) -> int:
    from app.adapters.db.session import async_session, engine

    try:
        async with async_session() as db:
            return await run_cleanup(db, dry_run=dry_run)
    finally:
        await engine.dispose()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Немедленное удаление файлов BANNED-аккаунтов старше одного "
                    "календарного месяца с сохранением истории в БД. "
                    "Без --dry-run выполняется БЕЗ подтверждения, для всех пользователей.",
    )
    parser.add_argument("--dry-run", action="store_true", help="Только показать количество кандидатов.")
    args = parser.parse_args(argv)
    try:
        return asyncio.run(run(dry_run=args.dry_run))
    except KeyboardInterrupt:
        print("Операция прервана; часть изменений могла сохраниться. Запуск можно повторить.", file=sys.stderr)
        return 130
    except Exception as error:
        print(f"Ошибка: {type(error).__name__}. Часть изменений могла сохраниться.", file=sys.stderr)
        diagnostic = database_error_summary(error)
        if diagnostic:
            print(diagnostic, file=sys.stderr)
        print("Проверьте журнал PostgreSQL и состояние через --dry-run. "
              "Перед повторным запуском устраните причину ошибки.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
