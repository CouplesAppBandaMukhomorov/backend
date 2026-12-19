import uuid

from sqlalchemy.exc import IntegrityError
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.errors import ApiError, BadRequest, Conflict, Unauthorized
from app.core.security import (
    REFRESH_TOKEN_TYPE,
    create_access_token,
    create_refresh_token,
    decode_token,
    hash_password,
    verify_password,
)
from app.integrations.google.oauth import verify_id_token
from app.models.user import User
from app.models.user_consent import UserConsent
from app.schemas.auth import GoogleLoginRequest, LoginRequest, RegisterRequest, TokenPair


def issue_tokens(user: User) -> TokenPair:
    settings = get_settings()
    return TokenPair(
        access_token=create_access_token(user.id),
        refresh_token=create_refresh_token(user.id),
        expires_in=settings.access_token_ttl_minutes * 60,
    )


async def get_by_email(db: AsyncSession, email: str) -> User | None:
    result = await db.execute(select(User).where(User.email == email.lower()))
    return result.scalar_one_or_none()


def add_new_user(db: AsyncSession, user: User, document_version: str) -> None:
    db.add(UserConsent(user=user, consent_type="personal_data", document_version=document_version))


async def register(db: AsyncSession, payload: RegisterRequest) -> TokenPair:
    if await get_by_email(db, payload.email) is not None:
        raise Conflict("This email is already registered", code="email_already_registered")
    user = User(
        email=payload.email.lower(),
        password_hash=hash_password(payload.password),
        display_name=payload.display_name.strip(),
        birthday=payload.birthday,
    )
    add_new_user(db, user, payload.document_version)
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        if await get_by_email(db, payload.email) is None:
            raise ApiError("Could not save account", code="account_save_failed", status_code=500) from exc
        raise Conflict("This email is already registered", code="email_already_registered") from exc
    await db.refresh(user)
    return issue_tokens(user)


async def login(db: AsyncSession, payload: LoginRequest) -> TokenPair:
    user = await get_by_email(db, payload.email)
    if user is None or user.password_hash is None:
        raise Unauthorized("Invalid email or password", code="invalid_credentials")
    if not verify_password(payload.password, user.password_hash):
        raise Unauthorized("Invalid email or password", code="invalid_credentials")
    return issue_tokens(user)


async def change_password(
    db: AsyncSession, user: User, current_password: str, new_password: str
) -> None:
    current_hash = user.password_hash
    if current_hash is None or not verify_password(current_password, current_hash):
        raise BadRequest("Invalid current password", code="invalid_current_password")
    statement = update(User).where(User.id == user.id, User.password_hash == current_hash)
    result = await db.execute(statement.values(password_hash=hash_password(new_password)).returning(User.id))
    if result.scalar_one_or_none() is None:
        raise BadRequest("Invalid current password", code="invalid_current_password")
    await db.commit()


async def login_with_google(
    db: AsyncSession, payload: GoogleLoginRequest,
) -> TokenPair:
    claims = await verify_id_token(payload.id_token)
    google_sub = claims["sub"]
    email = claims["email"].lower()

    result = await db.execute(select(User).where(User.google_sub == google_sub))
    user = result.scalar_one_or_none()
    if user is not None:
        return issue_tokens(user)

    user = await db.scalar(select(User).where(User.email == email).with_for_update().execution_options(
        populate_existing=True,
    ))
    creating_account = user is None
    if user is None:
        if not payload.personal_data_consent or payload.document_version is None:
            raise Conflict("Personal data consent is required", code="personal_data_consent_required")
        user = User(
            email=email,
            password_hash=None,
            google_sub=google_sub,
            display_name=claims.get("name") or email.split("@")[0],
            avatar_url=claims.get("picture"),
        )
        add_new_user(db, user, payload.document_version)
    else:
        current_password = payload.current_password.get_secret_value() if payload.current_password else None
        if user.google_sub == google_sub:
            return issue_tokens(user)
        if (
            user.google_sub is not None or current_password is None or user.password_hash is None
            or not verify_password(current_password, user.password_hash)
        ):
            raise Conflict("Verify the existing account before linking Google", code="google_link_proof_required")
        user.google_sub = google_sub
        if user.avatar_url is None:
            user.avatar_url = claims.get("picture")
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        existing = await db.scalar(select(User).where(User.google_sub == google_sub))
        if existing is not None:
            return issue_tokens(existing)
        if not creating_account or await get_by_email(db, email) is None:
            raise ApiError("Could not save account", code="account_save_failed", status_code=500) from exc
        raise Conflict("Verify the existing account before linking Google", code="google_link_proof_required") from exc
    await db.refresh(user)
    return issue_tokens(user)


async def refresh(db: AsyncSession, refresh_token: str) -> TokenPair:
    payload = decode_token(refresh_token, REFRESH_TOKEN_TYPE)
    try:
        user_id = uuid.UUID(payload["sub"])
    except (KeyError, ValueError) as exc:
        raise Unauthorized("Invalid refresh token", code="invalid_token") from exc
    user = await db.get(User, user_id)
    if user is None:
        raise Unauthorized("User no longer exists", code="invalid_token")
    return issue_tokens(user)
