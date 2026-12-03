from datetime import datetime, timedelta

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.base import utcnow
from app.models.buildin import Activity, DateAgreement
from app.models.calendar_event import CalendarEvent
from app.models.couple import Couple, CoupleMember
from app.models.user import User
from app.services import (
    activity_service,
    calendar_service,
    date_service,
    recurrence_service,
)

DEFAULT_OFFSETS = (1440, 60, 0)
IMPORTANT_OFFSETS = (10080, 1440)
MAX_OFFSET = timedelta(days=28)


async def reconcile_dates(db: AsyncSession, couple: Couple) -> None:
    birthdays = (
        await db.execute(
            select(CoupleMember, User)
            .join(User, User.id == CoupleMember.user_id)
            .where(CoupleMember.couple_id == couple.id)
            .order_by(CoupleMember.joined_at, CoupleMember.user_id)
        )
    ).all()
    sources = {
        f"birthday:{member.user_id}": (
            user.birthday,
            f"День рождения: {user.display_name}",
            member.user_id,
            "9" if index == 0 else "4",
        )
        for index, (member, user) in enumerate(birthdays)
        if user.birthday is not None
    }
    if couple.together_since:
        sources["relationship_anniversary"] = (
            couple.together_since,
            "Годовщина отношений",
            None,
            "5",
        )
    if couple.wedding_date:
        sources["wedding_anniversary"] = (
            couple.wedding_date,
            "Годовщина свадьбы",
            None,
            "5",
        )
    existing = {
        event.source_key: event
        for event in await db.scalars(
            select(CalendarEvent).where(
                CalendarEvent.couple_id == couple.id,
                CalendarEvent.source_key.is_not(None),
            )
        )
    }
    for key, (date, title, owner, color) in sources.items():
        payload = {
            "summary": title,
            "start": {"date": date.isoformat()},
            "end": {"date": (date + timedelta(days=1)).isoformat()},
            "recurrence": ["RRULE:FREQ=YEARLY"],
            "colorId": color,
            "reminders": {
                "useDefault": False,
                "overrides": [
                    {"method": "popup", "minutes": offset}
                    for offset in IMPORTANT_OFFSETS
                ],
            },
        }
        event = existing.pop(key, None)
        if event is None:
            event = CalendarEvent(couple_id=couple.id, source_key=key, keep_local=True)
            db.add(event)
        if payload == event.payload and owner == event.owner_id:
            starts = recurrence_service.moment(
                payload["start"], calendar_service._event_zone(couple.timezone)
            )
            if activity_service.as_utc(event.starts_at) == starts:
                continue
        event.owner_id = owner
        calendar_service._set_local_payload(event, payload, couple.timezone)
        await db.flush()
        await date_service.queue_google(db, couple, event)
    for event in existing.values():
        if event.payload is None:
            continue
        event.payload = None
        event.starts_at = event.ends_at = None
        await date_service.queue_google(db, couple, event)


def offsets(event: CalendarEvent, payload: dict) -> set[int]:
    if event.source_key:
        return set(IMPORTANT_OFFSETS)
    reminders = payload.get("reminders")
    if reminders is None or reminders.get("useDefault"):
        return set(DEFAULT_OFFSETS)
    return {item["minutes"] for item in reminders.get("overrides", [])}


async def reminder_is_current(
    db: AsyncSession,
    row: Activity,
    event: CalendarEvent,
    agreement: DateAgreement | None,
) -> bool:
    if agreement is not None and agreement.status != "confirmed":
        return False
    couple = await db.get(Couple, row.couple_id)
    if couple is None:
        return False
    if (
        agreement is None
        and not event.source_key
        and event.owner_id
        and event.owner_id != row.recipient_id
    ):
        return False
    base, _, suffix = row.object_id.partition("_")
    zone = calendar_service._event_zone(couple.timezone)
    payload = (
        recurrence_service.get_occurrence(event, suffix, zone)
        if suffix
        else event.payload
    )
    if payload is None or not row.context:
        return False
    start = recurrence_service.moment(payload["start"], zone)
    return activity_service.as_utc(start).isoformat() == row.context[
        "starts_at"
    ] and row.context["offset"] in offsets(event, payload)


async def scan_couple(db: AsyncSession, couple: Couple, now: datetime) -> None:
    await reconcile_dates(db, couple)
    previous = (
        activity_service.as_utc(couple.reminders_checked_at)
        if couple.reminders_checked_at
        else now - timedelta(minutes=5)
    )
    members = set(
        await db.scalars(
            select(CoupleMember.user_id).where(
                CoupleMember.couple_id == couple.id,
            )
        )
    )
    events = await db.scalars(
        select(CalendarEvent).where(
            CalendarEvent.couple_id == couple.id,
            CalendarEvent.payload.is_not(None),
            or_(
                CalendarEvent.keep_local.is_(True), CalendarEvent.starts_at >= previous
            ),
            or_(
                CalendarEvent.starts_at <= now + MAX_OFFSET,
                CalendarEvent.exceptions.is_not(None),
            ),
        )
    )
    zone = calendar_service._event_zone(couple.timezone)
    for event in events:
        agreement = await db.get(DateAgreement, event.id)
        if agreement is not None:
            if agreement.status != "confirmed":
                continue
            recipients = members & {agreement.author_id, agreement.partner_id}
        elif event.source_key:
            recipients = members
        elif calendar_service.get_link(couple):
            continue
        else:
            recipients = (
                members if event.owner_id is None else members & {event.owner_id}
            )
        for item in recurrence_service.instances(
            event, zone, previous, now + MAX_OFFSET + timedelta(seconds=1)
        ):
            starts = activity_service.as_utc(
                recurrence_service.moment(item["start"], zone)
            )
            for offset in offsets(event, item):
                due = starts - timedelta(minutes=offset)
                if previous < due <= now:
                    for user_id in recipients:
                        await activity_service.record(
                            db,
                            couple.id,
                            None,
                            user_id,
                            "event_reminder",
                            "event",
                            item["id"],
                            f"reminder:{item['id']}:{starts.isoformat()}:{offset}:{user_id}",
                            context={"starts_at": starts.isoformat(), "offset": offset},
                        )
    couple.reminders_checked_at = now


async def scan_due(db: AsyncSession, now: datetime | None = None) -> None:
    now = now or utcnow()
    pair_ids = await db.scalars(
        select(Couple.id).where(
            or_(
                Couple.reminders_checked_at.is_(None),
                Couple.reminders_checked_at < now - timedelta(seconds=10),
            ),
        )
    )
    for couple_id in list(pair_ids):
        couple = await db.scalar(
            select(Couple)
            .where(
                Couple.id == couple_id,
                or_(
                    Couple.reminders_checked_at.is_(None),
                    Couple.reminders_checked_at < now - timedelta(seconds=10),
                ),
            )
            .with_for_update(skip_locked=True)
            .execution_options(populate_existing=True)
        )
        if couple is not None:
            await scan_couple(db, couple, now)
        await db.commit()
