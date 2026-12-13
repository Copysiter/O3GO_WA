"""
Маршруты API для работы с сессиями аккаунтов.

Функциональность
----------------
- Получение списка сессий аккаунтов с фильтрацией, сортировкой и пагинацией
  (через fastapi-filter). Если параметр сортировки `order_by` не передан,
  применяется значение по умолчанию: `-id` (по убыванию).
- Создание, чтение, обновление и удаление сессий аккаунтов.

Безопасность
------------
Все эндпоинты требуют авторизованного активного пользователя
(`deps.get_current_active_user`).

Зависимости
-----------
- SQLAlchemy AsyncSession (`deps.get_db`)
- fastapi-filter (`FilterDepends(schemas.SessionFilter)`)

Примеры сортировки
------------------
- По одному полю (ASC):   `GET /sessions?order_by=id`
- По одному полю (DESC):  `GET /sessions?order_by=-created_at`
- По двум полям:          `GET /sessions?order_by=status&order_by=-id`

Примеры фильтров
----------------
По текстовому полю `ext_id`:
- Равенство (eq):         `GET /sessions?ext_id=12345`
- Вхождение (in):         `GET /sessions?ext_id__in=100,200,300`
- Подстрока (like/ilike): `GET /sessions?ext_id__like=%123%`
                          `GET /sessions?ext_id__ilike=%123%`
  Примечание: для `ilike` в фильтре должен быть определён атрибут
  `ext_id__ilike: str | None = None`. В значении используются SQL-шаблоны
  (`%` — любой набор символов, `_` — один символ).

Другие примеры:
- По аккаунту:        `GET /sessions?account=42`
- По статусам:            `GET /sessions?status__in=1,2`
- По дате создания:       `GET /sessions?created_at__gte=2025-09-01T00:00:00Z`
"""

from typing import Any

from fastapi import APIRouter, Query, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logger import logger, E
from app.crud.filter.base import FilterDepends

import app.deps as deps
import app.crud as crud
import app.models as models
import app.schemas as schemas
from app.services.log import log_service


router = APIRouter()


@router.get('/', response_model=schemas.SessionList)
async def read_sessions(
    db: AsyncSession = Depends(deps.get_db),
    f: schemas.SessionFilter = FilterDepends(
        schemas.SessionFilter, as_query=True
    ),
    skip: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=1000),
    current_user: models.User = Depends(deps.get_current_active_user)
) -> Any:
    """
    Возвращает список сессий аккаунтов с поддержкой фильтрации,
    сортировки и пагинации.

    Если параметр сортировки `order_by` не указан, применяется сортировка
    по умолчанию: `-id` (DESC).

    Args:
        db: Асинхронная сессия базы данных.
        f: Фильтр `SessionFilter` (query-параметров через fastapi-filter).
        skip: Смещение (offset) для пагинации.
        limit: Максимальное число записей (limit) для пагинации.
        _current_user: Текущий активный пользователь.

    Returns:
        Объект `schemas.SessionList` вида:
        `{"data": [schemas.Session, ...], "total": <int>}` —
        где `total` учитывает применённый фильтр.

    Примеры:
        - `GET /sessions?status__in=1,2&order_by=-id`
        - `GET /sessions?account_id=42&order_by=created_at&order_by=-id`
    """
    try:
        if not getattr(f, "order_by", None):
            f.order_by = ["-id"]
        if not current_user.is_superuser:
            if f.account is None:
                f.account = schemas.AccountFilter(user_id=current_user.id)
            else:
                f.account.user_id = current_user.id
        data = await crud.session.list(db, filter=f, skip=skip, limit=limit)
        count = await crud.session.count(db, filter=f)
        return {'data': data, 'total': count}
    except Exception as e:
        logger.exception(
            event=E.SYSTEM.API.ERROR, extra={
                "error": {"type": type(e).__name__, "msg": str(e)}
            }
        )
        raise e


@router.post(
    '/',
    response_model=schemas.Session,
    status_code=status.HTTP_201_CREATED
)
async def create_session(
    *,
    db: AsyncSession = Depends(deps.get_db),
    obj_in: schemas.SessionCreate,
    current_user: models.User = Depends(deps.get_current_active_user),
) -> Any:
    """
    Создаёт новую сессию аккаунта.

    Перед созданием выполняется проверка на уникальность по полю `ext_id`.
    При обнаружении дубликата возвращается HTTP 400.

    Args:
        db: Асинхронная сессия базы данных.
        obj_in: Данные для создания аккаунта (`schemas.SessionCreate`).
        _current_user: Текущий активный пользователь.

    Returns:
        Созданный объект `schemas.Session` (HTTP 201).
    """
    try:
        session = await crud.session.get_by(db, ext_id=obj_in.ext_id)
        if session:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail='The session with this ext_id already exists'
            )
        session = await crud.session.create(db=db, obj_in=obj_in, commit=False)
        await log_service.record(
            db,
            event="session.create",
            source="api",
            geo=session.account.geo,
            account_id=session.account_id,
            session_id=session.id,
            user_id=current_user.id,
            status=session.status,
            commit=False
        )
        await db.commit()
        return session
    except Exception as e:
        logger.exception(
            event=E.SYSTEM.API.ERROR, extra={
                "error": {"type": type(e).__name__, "msg": str(e)}
            }
        )
        raise e


@router.put('/{id}', response_model=schemas.Session)
async def update_session(
    *,
    db: AsyncSession = Depends(deps.get_db),
    id: int,
    obj_in: schemas.SessionUpdate,
    current_user: models.User = Depends(deps.get_current_active_user),
) -> Any:
    """
    Обновляет данные сессии аккаунта по идентификатору.

    Возвращает 404, если аккаунт не найден.

    Args:
        db: Асинхронная сессия базы данных.
        id: Идентификатор аккаунта.
        obj_in: Данные для обновления (`schemas.SessionUpdate`).
        _current_user: Текущий активный пользователь.

    Returns:
        Обновлённый объект `schemas.Session`.
    """
    try:
        session = await crud.session.get(db=db, id=id)
        if not session:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail='The session with this ID does not exist'
            )
        event = "session.status" if "status" in obj_in.model_dump(
            exclude_unset=True
        ) else "session.update"
        db_obj = await crud.session.update(
            db=db, db_obj=session, obj_in=obj_in, commit=False
        )
        await log_service.record(
            db,
            event=event,
            source="api",
            geo=db_obj.account.geo,
            account_id=db_obj.account_id,
            session_id=db_obj.id,
            user_id=current_user.id,
            status=db_obj.status,
            commit=False
        )
        await db.commit()
        return db_obj
    except Exception as e:
        logger.exception(
            event=E.SYSTEM.API.ERROR, extra={
                "error": {"type": type(e).__name__, "msg": str(e)}
            }
        )
        raise e


@router.get('/{id}', response_model=schemas.Session)
async def read_session(
    *,
    db: AsyncSession = Depends(deps.get_db),
    id: int,
    _current_user: models.User = Depends(deps.get_current_active_user),
) -> Any:
    """
    Возвращает сессию аккаунта по идентификатору.

    Args:
        db: Асинхронная сессия базы данных.
        id: Идентификатор аккаунта.
        _current_user: Текущий активный пользователь.

    Returns:
        Объект `schemas.Session`.

    Raises:
        HTTPException(404): Если сессия аккаунта не найдена.
    """
    try:
        session = await crud.session.get(db=db, id=id)
        if not session:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail='The session with this ID does not exist'
            )
        return session
    except Exception as e:
        logger.exception(
            event=E.SYSTEM.API.ERROR, extra={
                "error": {"type": type(e).__name__, "msg": str(e)}
            }
        )
        raise e


@router.delete('/{id}', response_model=schemas.Session)
async def delete_session(
    *,
    db: AsyncSession = Depends(deps.get_db),
    id: int,
    _current_user: models.User = Depends(deps.get_current_active_user),
) -> Any:
    """
    Удаляет аккаунт по идентификатору.

    Args:
        db: Асинхронная сессия базы данных.
        id: Идентификатор сессии аккаунта.
        _current_user: Текущий активный пользователь.

    Returns:
        Удалённый объект `schemas.Session`.

    Raises:
        HTTPException(404): Если сессия аккаунта не найдена.
    """
    try:
        session = await crud.session.get(db=db, id=id)
        if not session:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail='The session with this ID does not exist'
            )
        db_obj = await crud.session.delete(db=db, id=id)
        return db_obj
    except Exception as e:
        logger.exception(
            event=E.SYSTEM.API.ERROR, extra={
                "error": {"type": type(e).__name__, "msg": str(e)}
            }
        )
        raise e
