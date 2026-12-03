import base64
import hashlib
import uuid

from cryptography.hazmat.primitives.asymmetric.ec import (
    SECP256R1,
    EllipticCurvePublicKey,
)
from pydantic import HttpUrl
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import BadRequest, NotFound
from app.models.buildin import PushSubscription
from app.models.user import User
from app.schemas.buildin import PushRead, PushWrite

PUSH_HOSTS = {"fcm.googleapis.com", "android.googleapis.com", "web.push.apple.com"}
PUSH_SUFFIXES = (".push.services.mozilla.com", ".notify.windows.com", ".push.apple.com")


def validate_endpoint(endpoint: HttpUrl) -> None:
    host = endpoint.host or ""
    if (
        endpoint.scheme != "https"
        or endpoint.port not in (443, None)
        or endpoint.username is not None
        or endpoint.password is not None
        or endpoint.fragment is not None
        or (host not in PUSH_HOSTS and not host.endswith(PUSH_SUFFIXES))
    ):
        raise BadRequest(
            "Unsupported browser push endpoint", code="invalid_push_endpoint"
        )


def decode_key(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


async def subscribe(
    db: AsyncSession, user_id: uuid.UUID, payload: PushWrite
) -> PushRead:
    validate_endpoint(payload.endpoint)
    try:
        EllipticCurvePublicKey.from_encoded_point(
            SECP256R1(), decode_key(payload.keys.p256dh)
        )
        if len(decode_key(payload.keys.auth)) != 16:
            raise ValueError("Invalid auth key")
    except ValueError as exc:
        raise BadRequest(
            "Invalid push subscription keys", code="invalid_push_keys"
        ) from exc
    await db.scalar(select(User.id).where(User.id == user_id).with_for_update())
    endpoint = str(payload.endpoint)
    digest = hashlib.sha256(endpoint.encode()).hexdigest()
    row = await db.scalar(
        select(PushSubscription).where(PushSubscription.endpoint_hash == digest)
    )
    if row is not None and row.user_id != user_id:
        raise BadRequest(
            "Push endpoint already registered", code="invalid_push_endpoint"
        )
    if row is None:
        row = PushSubscription(user_id=user_id, endpoint=endpoint, endpoint_hash=digest)
        db.add(row)
    row.p256dh = payload.keys.p256dh
    row.auth = payload.keys.auth
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise BadRequest(
            "Push endpoint already registered", code="invalid_push_endpoint"
        ) from exc
    return PushRead(id=row.id)


async def unsubscribe(
    db: AsyncSession, user_id: uuid.UUID, subscription_id: uuid.UUID
) -> None:
    row = await db.get(PushSubscription, subscription_id, with_for_update=True)
    if row is None:
        return
    if row.user_id != user_id:
        raise NotFound(
            "Push subscription not found", code="push_subscription_not_found"
        )
    await db.delete(row)
    await db.commit()
