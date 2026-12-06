"""Archive old banned accounts and clean files, retaining database history."""
from app.adapters.db.session import async_session
from app.jobs import registry
from app.services.account_archive import (
    archive_old_banned_accounts, retry_archived_files,
)


@registry.job(hour="*", minute=0, id="cleanup_archived_accounts",
              name="Удаление файлов архивированных аккаунтов")
async def cleanup_archived_accounts():
    async with async_session() as db:
        await archive_old_banned_accounts(db)
        await retry_archived_files(db)
