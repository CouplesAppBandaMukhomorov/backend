import logging
import uuid

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from app.core.errors import ApiError, Unauthorized
from app.models.user import User
from app.services import image_service

logger = logging.getLogger(__name__)


def avatar_key(user_id: uuid.UUID, avatar_id: uuid.UUID) -> str:
    return f"avatars/{user_id}/{avatar_id}.webp"


async def discard_avatar(user_id: uuid.UUID, avatar_id: uuid.UUID | None) -> None:
    if avatar_id is None:
        return
    try:
        await run_in_threadpool(
            image_service.discard_image, avatar_key(user_id, avatar_id), kind="avatar"
        )
    except ApiError:
        logger.exception("Could not clean up avatar %s", avatar_id)


async def save_avatar(db: AsyncSession, user_id: uuid.UUID, data: bytes) -> str:
    avatar_id = uuid.uuid4()
    url = image_service.api_url(f"/users/{user_id}/avatar/{avatar_id}")
    if url is None or len(url) > 1024:
        raise image_service.storage_unconfigured("avatar")

    await db.rollback()
    webp = await run_in_threadpool(image_service.prepare_image, data, kind="avatar", max_side=512)
    try:
        await run_in_threadpool(
            image_service.store_image, avatar_key(user_id, avatar_id), webp, kind="avatar"
        )
    except ApiError as exc:
        # A timed-out PUT may already have reached S3.
        if exc.status_code == 502:
            await discard_avatar(user_id, avatar_id)
        raise

    previous_id = None
    try:
        user = await db.get(User, user_id, with_for_update=True, populate_existing=True)
        if user is None:
            raise Unauthorized("User no longer exists", code="invalid_token")
        previous_id = user.avatar_object_id
        user.avatar_url = url
        user.avatar_object_id = avatar_id
        await db.commit()
    except (ApiError, SQLAlchemyError) as exc:
        try:
            await db.rollback()
            # A commit can reach PostgreSQL even if the driver loses its reply.
            active_id = await db.scalar(
                select(User.avatar_object_id).where(User.id == user_id).with_for_update()
            )
            await db.rollback()
            if active_id != avatar_id:
                await discard_avatar(user_id, avatar_id)
            if active_id != previous_id:
                await discard_avatar(user_id, previous_id)
        except SQLAlchemyError:
            logger.exception("Could not verify which avatar to clean up for user %s", user_id)
        if isinstance(exc, ApiError):
            raise
        logger.exception("Could not save avatar %s", avatar_id)
        raise ApiError("Could not save avatar", code="avatar_save_failed", status_code=500) from exc

    await discard_avatar(user_id, previous_id)
    return url


async def read_avatar(db: AsyncSession, user_id: uuid.UUID, avatar_id: uuid.UUID) -> bytes:
    await db.rollback()
    return await run_in_threadpool(image_service.read_image, avatar_key(user_id, avatar_id), kind="avatar")
