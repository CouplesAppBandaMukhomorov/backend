import asyncio
import hashlib
import logging
import smtplib
import ssl
import uuid
from datetime import timedelta
from email.message import EmailMessage

import requests
from pydantic import HttpUrl
from pywebpush import WebPushException, webpush
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.crypto import decrypt
from app.db.base import utcnow
from app.integrations.google.calendar import GoogleCalendarClient
from app.models.buildin import (
    Activity,
    DateAgreement,
    DeliveryJob,
    EmailChange,
    PushSubscription,
)
from app.models.calendar_event import CalendarEvent
from app.models.couple import Couple
from app.schemas.buildin import ActivityRead
from app.services import (
    activity_service,
    calendar_service,
    google_service,
    push_service,
)

logger = logging.getLogger(__name__)


class PushSession(requests.Session):
    def post(self, url, data=None, json=None, **kwargs):
        return super().post(url, data=data, json=json, allow_redirects=False, **kwargs)


def send_email(address: str, token: str, change_id: uuid.UUID) -> None:
    settings = get_settings()
    msg = EmailMessage()
    msg["From"] = settings.smtp_from
    msg["To"] = address
    msg["Subject"] = "Подтвердите новый email в «МыВместе»"
    domain = settings.smtp_from.rsplit("@", 1)[-1]
    msg["Message-ID"] = f"<email-change-{change_id}@{domain}>"
    msg.set_content(
        f"Код подтверждения для приложения «МыВместе»:\n\n{token}\n\nСрок действия — 30 минут."
    )
    context = ssl.create_default_context()
    client = (
        smtplib.SMTP_SSL(
            settings.smtp_host, settings.smtp_port, context=context, timeout=15
        )
        if settings.smtp_security == "tls"
        else smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=15)
    )
    with client:
        if settings.smtp_security == "starttls":
            client.starttls(context=context)
        if settings.smtp_username:
            client.login(settings.smtp_username, settings.smtp_password)
        client.send_message(msg)


def send_push(subscription: PushSubscription, activity: ActivityRead) -> None:
    settings = get_settings()
    push_service.validate_endpoint(HttpUrl(subscription.endpoint))
    with PushSession() as session:
        response = webpush(
            {
                "endpoint": subscription.endpoint,
                "keys": {"p256dh": subscription.p256dh, "auth": subscription.auth},
            },
            data=activity.model_dump_json(),
            vapid_private_key=settings.web_push_vapid_private_key,
            vapid_claims={"sub": settings.web_push_vapid_subject},
            headers={"Topic": hashlib.sha256(activity.id.bytes).hexdigest()[:32]},
            ttl=3600 if activity.kind == "event_reminder" else 86400,
            timeout=15,
            requests_session=session,
        )
        if not 200 <= response.status_code < 300:
            raise WebPushException("Unexpected push response", response=response)


async def deliver_push(db: AsyncSession, job: DeliveryJob) -> None:
    row = await db.get(Activity, uuid.UUID(job.payload["activity_id"]))
    subscription = await db.get(
        PushSubscription, uuid.UUID(job.payload["subscription_id"])
    )
    if row is None or subscription is None or row.recipient_id != subscription.user_id:
        return
    settings = get_settings()
    if not settings.web_push_vapid_private_key or not settings.web_push_vapid_subject:
        raise RuntimeError("Web Push is not configured")
    # Keep visibility stable for the duration of delivery, including a concurrent move to a private folder.
    locked = await db.scalar(
        select(Couple.id).where(Couple.id == row.couple_id).with_for_update(read=True)
    )
    if locked is None or not await activity_service.visible(
        db, row, subscription.user_id
    ):
        return
    if row.kind == "event_reminder" and utcnow() - activity_service.as_utc(
        row.created_at
    ) > timedelta(hours=1):
        return
    try:
        await asyncio.to_thread(
            send_push, subscription, await activity_service.present(db, row)
        )
    except WebPushException as exc:
        status = exc.response.status_code if exc.response is not None else None
        if status in (404, 410):
            await db.delete(subscription)
        elif status == 400:
            logger.warning("Push subscription %s was rejected", subscription.id)
        else:
            raise


async def deliver_email(db: AsyncSession, job: DeliveryJob) -> None:
    change = await db.get(EmailChange, uuid.UUID(job.payload["change_id"]))
    if (
        change is not None
        and change.used_at is None
        and activity_service.as_utc(change.expires_at) > utcnow()
    ):
        await asyncio.to_thread(
            send_email,
            change.new_email,
            decrypt(job.payload["encrypted_token"]),
            change.id,
        )


async def sync_google(db: AsyncSession, job: DeliveryJob) -> None:
    event = await db.get(CalendarEvent, uuid.UUID(job.payload["event_id"]))
    if event is None:
        return
    couple = await db.get(
        Couple, event.couple_id, with_for_update=True, populate_existing=True
    )
    if couple is None:
        return
    await db.refresh(event)
    link = calendar_service.get_link(couple)
    if (
        not link
        or link.calendar_id != job.payload["calendar_id"]
        or not event.google_pending
    ):
        return
    token = await google_service.get_access_token(db, link.owner_id, commit=False)
    async with GoogleCalendarClient(token) as client:
        remote_id = calendar_service.google_event_id(event)
        if event.payload is None:
            if event.exported_calendar_id == link.calendar_id:
                await client.delete_managed_event(link.calendar_id, remote_id)
            else:
                await client.remove_exported_events(
                    link.calendar_id, couple.id.hex, {remote_id}
                )
            if event.source_key is not None:
                # A deleted Google identifier remains reserved.
                event.remote_id = uuid.uuid4().hex
                event.exported_calendar_id = None
        else:
            agreement = await db.get(DateAgreement, event.id)
            payload = calendar_service.google_payload(event, agreement, event.payload)
            if event.exported_calendar_id == link.calendar_id:
                await client.update_event(link.calendar_id, remote_id, payload)
            else:
                await client.export_event(
                    link.calendar_id, remote_id, payload, couple.id.hex, couple.id.hex
                )
            await calendar_service.export_exceptions(client, link.calendar_id, event)
            event.exported_calendar_id = link.calendar_id
    event.google_pending = False


HANDLERS = {
    "push": deliver_push,
    "email_change": deliver_email,
    "google_event": sync_google,
}


async def deliver_batch(db: AsyncSession, limit: int = 50) -> int:
    delivered = 0
    for _ in range(limit):
        job = await db.scalar(
            select(DeliveryJob)
            .where(
                DeliveryJob.done_at.is_(None),
                DeliveryJob.due_at <= utcnow(),
            )
            .order_by(DeliveryJob.due_at, DeliveryJob.id)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        if job is None:
            break
        try:
            async with db.begin_nested():
                await HANDLERS[job.kind](db, job)
        except Exception as exc:
            job.attempts += 1
            job.due_at = utcnow() + timedelta(
                seconds=min(3600, 15 * 2 ** min(job.attempts, 8))
            )
            logger.warning(
                "Retrying %s job %s after %s", job.kind, job.id, type(exc).__name__
            )
        else:
            job.done_at = utcnow()
            job.payload = {}
            delivered += 1
        await db.commit()
    return delivered
