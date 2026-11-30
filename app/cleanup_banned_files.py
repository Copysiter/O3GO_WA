"""Run the daily archival/file cleanup immediately, without confirmation.

    docker compose exec api python /app/cleanup_banned_files.py
    docker compose exec api python /app/cleanup_banned_files.py --dry-run

Only files are deleted. Account/session/message/log rows remain in the database.
Old BANNED accounts become ARCHIVED; previously pending ARCHIVED file cleanup is
also retried. The age threshold is strictly two calendar months by updated_at.
"""
from __future__ import annotations

import argparse
import asyncio
from datetime import datetime, timezone
from pathlib import Path
import sys

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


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
    print(f"Забаненных аккаунтов старше двух месяцев: {candidates}")
    print(f"Архивных аккаунтов с незавершённой очисткой: {pending}")
    if dry_run:
        print("Проверка завершена. БД и файлы не изменялись.")
        return 0

    await db.commit()  # Release the read transaction before batch processing.
    print("Запуск без подтверждения: архивирование и удаление архива и профиля.", flush=True)
    archived = await archive_old_banned_accounts(db, now=now)
    await retry_archived_files(db)
    remaining = await db.scalar(pending_cleanup)
    unprocessed = await db.scalar(old_banned)
    print(f"Переведено в ARCHIVED: {archived}")
    print(f"Осталось архивных аккаунтов с неочищенными ссылками: {remaining}")
    print(f"Осталось подходящих BANNED (например, занятых другой операцией): {unprocessed}")
    print("Аккаунты, сессии, сообщения и старые логи сохранены в БД.")
    print("Общие файлы сохраняются, если на них ссылаются другие аккаунты.")
    if remaining or unprocessed:
        print("Обработка неполная. Повторите запуск или дождитесь ежедневной задачи.")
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
        description="Немедленное удаление файлов BANNED-аккаунтов старше двух "
                    "календарных месяцев с сохранением истории в БД. "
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
        print(f"Ошибка: {type(error).__name__}. Часть изменений могла сохраниться. "
              "Проверьте БД и доступ к файлам; запуск можно повторить.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
