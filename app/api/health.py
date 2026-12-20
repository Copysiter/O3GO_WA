"""HTTP health routes; importing this module does not initialize the application."""
import asyncio
from collections.abc import Awaitable, Callable

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from sqlalchemy import text


SERVICE_NAME = 'o3go_wa'
CHECK_TIMEOUT_SECONDS = 3.0
router = APIRouter(prefix='/health', include_in_schema=False)


async def check_postgres() -> None:
    from app.adapters.db.session import engine

    async with engine.connect() as connection:
        await connection.execute(text('SELECT 1'))


async def run_check(probe: Callable[[], Awaitable[None]]) -> str:
    try:
        # Includes pool acquisition, the query and connection cleanup.
        await asyncio.wait_for(probe(), timeout=CHECK_TIMEOUT_SECONDS)
    except Exception:
        # Never expose credentials, connection strings or exception text.
        return 'error'
    return 'ok'


def health_response(checks: dict[str, str]) -> JSONResponse:
    healthy = all(status == 'ok' for status in checks.values())
    return JSONResponse(
        status_code=200 if healthy else 503,
        content={
            'service': SERVICE_NAME,
            'status': 'ok' if healthy else 'error',
            'checks': checks,
        },
        headers={'Cache-Control': 'no-store'},
    )


@router.get('/live')
async def liveness() -> JSONResponse:
    return health_response({})


@router.get('/ready')
async def readiness() -> JSONResponse:
    return health_response({'postgres': await run_check(check_postgres)})
