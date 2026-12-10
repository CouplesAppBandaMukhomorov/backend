import hashlib
import json
import uuid
from datetime import UTC, datetime

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import BadRequest, Conflict, NotFound
from app.db.base import utcnow
from app.models.buildin import (
    Activity,
    DateAgreement,
    DeliveryJob,
    PushSubscription,
    RequestReplay,
)
from app.models.calendar_event import CalendarEvent
from app.models.couple import CoupleMember
from app.models.wishlist import WishlistCard, WishlistFolder
from app.schemas.buildin import ActivityPage, ActivityRead


async def partner_id(
    db: AsyncSession, couple_id: uuid.UUID, user_id: uuid.UUID
) -> uuid.UUID | None:
    return await db.scalar(
        select(CoupleMember.user_id).where(
            CoupleMember.couple_id == couple_id,
            CoupleMember.user_id != user_id,
        )
    )


async def enqueue(db: AsyncSession, kind: str, key: str, payload: dict) -> None:
    if await db.scalar(select(DeliveryJob.id).where(DeliveryJob.key == key)) is None:
        db.add(DeliveryJob(kind=kind, key=key, payload=payload, due_at=utcnow()))


async def record(
    db: AsyncSession,
    couple_id: uuid.UUID,
    actor_id: uuid.UUID | None,
    recipient_id: uuid.UUID | None,
    kind: str,
    object_type: str,
    object_id: str,
    key: str,
    *,
    context: dict | None = None,
) -> None:
    if (
        await db.scalar(select(Activity.id).where(Activity.dedupe_key == key))
        is not None
    ):
        return
    row = Activity(
        couple_id=couple_id,
        actor_id=actor_id,
        recipient_id=recipient_id,
        kind=kind,
        object_type=object_type,
        object_id=object_id,
        dedupe_key=key,
        context=context,
    )
    db.add(row)
    await db.flush()
    if recipient_id is not None:
        subscriptions = await db.scalars(
            select(PushSubscription.id).where(
                PushSubscription.user_id == recipient_id,
            )
        )
        for subscription in subscriptions:
            await enqueue(
                db,
                "push",
                f"push:{row.id}:{subscription}",
                {
                    "activity_id": str(row.id),
                    "subscription_id": str(subscription),
                },
            )


def _replay_digest(payload: dict) -> str:
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


async def replay(
    db: AsyncSession,
    user_id: uuid.UUID,
    scope: str,
    key: str | None,
    payload: dict,
    *,
    legacy_payload: dict | None = None,
) -> tuple[RequestReplay | None, RequestReplay | None]:
    if not key:
        return None, None
    digest = _replay_digest(payload)
    previous = await db.get(RequestReplay, (user_id, scope, key))
    if previous is not None:
        legacy_digest = _replay_digest(legacy_payload) if legacy_payload is not None else None
        if previous.digest not in (digest, legacy_digest):
            raise Conflict(
                "Idempotency key already used with different data",
                code="idempotency_conflict",
            )
        return None, previous
    return RequestReplay(user_id=user_id, scope=scope, key=key, digest=digest), None


async def visible(db: AsyncSession, row: Activity, user_id: uuid.UUID) -> bool:
    membership = await db.get(CoupleMember, (row.couple_id, user_id))
    if membership is None:
        return False
    if row.object_type == "card":
        return bool(
            await db.scalar(
                select(WishlistCard.id)
                .join(WishlistFolder)
                .where(
                    WishlistCard.id == uuid.UUID(row.object_id),
                    WishlistFolder.couple_id == row.couple_id,
                    or_(
                        WishlistFolder.is_private.is_(False),
                        WishlistFolder.owner_id == user_id,
                    ),
                )
            )
        )
    result = (
        await db.execute(
            select(CalendarEvent, DateAgreement)
            .outerjoin(DateAgreement, DateAgreement.event_id == CalendarEvent.id)
            .where(
                CalendarEvent.id == uuid.UUID(row.object_id.split("_", 1)[0]),
                CalendarEvent.couple_id == row.couple_id,
                CalendarEvent.payload.is_not(None),
            )
        )
    ).one_or_none()
    if result is None or (
        result[1] and user_id not in (result[1].author_id, result[1].partner_id)
    ):
        return False
    if row.kind == "event_reminder":
        from app.services.reminder_service import reminder_is_current

        return await reminder_is_current(db, row, *result)
    return True


def as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


MESSAGES = {
    "idea_created": "Новая идея",
    "date_created": "Запланировано свидание",
    "date_confirm": "Партнёр подтвердил свидание",
    "date_decline": "Партнёр отклонил свидание",
    "date_propose": "Партнёр предложил изменения",
    "date_comment": "Новый комментарий к свиданию",
    "date_accept": "Предложение принято",
    "date_reject": "Предложение отклонено",
    "date_updated": "Свидание изменилось",
    "event_reminder": "Напоминание о событии",
}


async def present(db: AsyncSession, row: Activity) -> ActivityRead:
    if row.object_type == "card":
        title = await db.scalar(
            select(WishlistCard.title).where(
                WishlistCard.id == uuid.UUID(row.object_id)
            )
        )
    else:
        event = await db.get(CalendarEvent, uuid.UUID(row.object_id.split("_", 1)[0]))
        title = (event.payload or {}).get("summary") if event else None
    message = MESSAGES[row.kind]
    return ActivityRead(
        id=row.id,
        kind=row.kind,
        object_type=row.object_type,
        object_id=row.object_id,
        actor_id=row.actor_id,
        created_at=row.created_at,
        read_at=row.read_at,
        message=f"{message}: {title}" if title else message,
    )


async def page(
    db: AsyncSession,
    user_id: uuid.UUID,
    limit: int,
    cursor: str | None,
    *,
    inbox: bool,
) -> ActivityPage:
    from app.services.couple_service import lock_membership

    membership = await lock_membership(db, user_id, read_only=True)
    if membership is None:
        return ActivityPage(items=[], next_cursor=None)
    base = select(Activity).where(Activity.couple_id == membership.couple_id)
    if inbox:
        base = base.where(Activity.recipient_id == user_id)
    else:
        base = base.where(
            or_(Activity.recipient_id == user_id, Activity.actor_id == user_id),
            Activity.kind != "event_reminder",
        )
    position = None
    if cursor:
        try:
            timestamp, item_id = cursor.split("~")
            position = as_utc(datetime.fromisoformat(timestamp)), uuid.UUID(item_id)
        except ValueError as exc:
            raise BadRequest("Invalid page cursor", code="invalid_cursor") from exc
    items: list[Activity] = []
    while len(items) <= limit:
        query = base.order_by(Activity.created_at.desc(), Activity.id.desc()).limit(100)
        if position is not None:
            timestamp, item_id = position
            query = query.where(
                or_(
                    Activity.created_at < timestamp,
                    and_(Activity.created_at == timestamp, Activity.id < item_id),
                )
            )
        rows = list(await db.scalars(query))
        for row in rows:
            if await visible(db, row, user_id):
                items.append(row)
                if len(items) > limit:
                    break
        if not rows or len(rows) < 100:
            break
        position = as_utc(rows[-1].created_at), rows[-1].id
    next_cursor = None
    if len(items) > limit:
        last = items[limit - 1]
        next_cursor = f"{as_utc(last.created_at).isoformat()}~{last.id}"
    return ActivityPage(
        items=[await present(db, row) for row in items[:limit]],
        next_cursor=next_cursor,
    )


async def mark_read(
    db: AsyncSession, user_id: uuid.UUID, item_id: uuid.UUID
) -> ActivityRead:
    from app.services.couple_service import lock_membership

    membership = await lock_membership(db, user_id, read_only=True)
    if membership is None:
        raise NotFound("Notification not found", code="notification_not_found")
    row = await db.get(Activity, item_id, with_for_update=True)
    if (
        row is None
        or row.couple_id != membership.couple_id
        or row.recipient_id != user_id
        or not await visible(db, row, user_id)
    ):
        raise NotFound("Notification not found", code="notification_not_found")
    row.read_at = row.read_at or utcnow()
    result = await present(db, row)
    await db.commit()
    return result
