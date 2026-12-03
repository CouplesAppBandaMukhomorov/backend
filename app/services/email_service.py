import hashlib
import secrets
from datetime import timedelta

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.crypto import encrypt
from app.core.errors import BadRequest, ConfigurationError, Conflict, Forbidden
from app.core.security import verify_password
from app.db.base import utcnow
from app.integrations.google.oauth import verify_id_token
from app.models.buildin import EmailChange
from app.models.user import User
from app.schemas.buildin import EmailChangeRequest
from app.services import activity_service, auth_service


def token_digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


async def request_change(
    db: AsyncSession, user: User, payload: EmailChangeRequest
) -> None:
    if not get_settings().smtp_host or not get_settings().smtp_from:
        raise ConfigurationError(
            "Email delivery is not configured", code="email_delivery_unavailable"
        )
    user = await db.scalar(
        select(User)
        .where(User.id == user.id)
        .with_for_update()
        .execution_options(
            populate_existing=True,
        )
    )
    if payload.current_password is not None:
        if not user.password_hash or not verify_password(
            payload.current_password.get_secret_value(), user.password_hash
        ):
            raise BadRequest(
                "Invalid current password", code="invalid_current_password"
            )
    else:
        claims = await verify_id_token(payload.google_id_token.get_secret_value())
        if claims["sub"] != user.google_sub:
            raise Forbidden(
                "The Google account is different", code="google_identity_mismatch"
            )

    email = payload.email.lower()
    if await auth_service.get_by_email(db, email) is not None:
        raise Conflict(
            "This email is already registered", code="email_already_registered"
        )
    now = utcnow()
    pending = await db.scalar(
        select(EmailChange.id).where(
            EmailChange.user_id == user.id,
            EmailChange.new_email == email,
            EmailChange.used_at.is_(None),
            EmailChange.expires_at > now,
        )
    )
    if pending is not None:
        return
    await db.execute(
        update(EmailChange)
        .where(
            EmailChange.user_id == user.id,
            EmailChange.used_at.is_(None),
            EmailChange.expires_at > now,
        )
        .values(expires_at=now)
    )
    token = secrets.token_urlsafe(32)
    change = EmailChange(
        user_id=user.id,
        new_email=email,
        token_digest=token_digest(token),
        expires_at=now + timedelta(minutes=30),
    )
    db.add(change)
    await db.flush()
    await activity_service.enqueue(
        db,
        "email_change",
        f"email:{change.id}",
        {
            "change_id": str(change.id),
            "encrypted_token": encrypt(token),
        },
    )
    await db.commit()


async def confirm_change(db: AsyncSession, user: User, token: str) -> None:
    user = await db.scalar(
        select(User)
        .where(User.id == user.id)
        .with_for_update()
        .execution_options(
            populate_existing=True,
        )
    )
    change = await db.scalar(
        select(EmailChange)
        .where(
            EmailChange.user_id == user.id,
            EmailChange.token_digest == token_digest(token),
        )
        .with_for_update()
    )
    if (
        change is not None
        and change.used_at is not None
        and user.email == change.new_email
    ):
        return
    if (
        change is None
        or change.used_at is not None
        or activity_service.as_utc(change.expires_at) <= utcnow()
    ):
        raise BadRequest(
            "Invalid or expired email confirmation", code="invalid_email_confirmation"
        )
    if await auth_service.get_by_email(db, change.new_email) is not None:
        raise Conflict(
            "This email is already registered", code="email_already_registered"
        )
    user.email = change.new_email
    change.used_at = utcnow()
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise Conflict(
            "This email is already registered", code="email_already_registered"
        ) from exc
