import uuid
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx
from pydantic import ValidationError
from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ApiError, BadRequest, Conflict, GoogleNotConnected, NotFound
from app.db.base import utcnow
from app.integrations.google.calendar import GoogleCalendarClient
from app.models.calendar_event import CalendarEvent
from app.models.calendar_export import CalendarExport
from app.models.couple import Couple, CoupleMember
from app.models.user import User
from app.schemas.calendar import (
    CalendarLink,
    EventBase,
    EventCreate,
    EventDateTime,
    EventRead,
    EventReminders,
    EventUpdate,
)
from app.services import google_service

DEFAULT_EVENT_WINDOW_DAYS = 30
MAX_LOCAL_EVENTS = 5000


def get_link(couple: Couple) -> CalendarLink | None:
    if not couple.calendar_id or not couple.calendar_owner_id:
        return None
    return CalendarLink(
        calendar_id=couple.calendar_id,
        summary=couple.calendar_summary,
        owner_id=couple.calendar_owner_id,
    )


async def link_calendar(db: AsyncSession, couple: Couple, user: User, calendar_id: str) -> CalendarLink:
    access_token = await google_service.get_access_token(db, user.id)
    async with GoogleCalendarClient(access_token) as client:
        calendars = await client.list_calendars()
        match = next((item for item in calendars if item.get("id") == calendar_id), None)
        if match is None:
            raise BadRequest(
                "This calendar is not writable by the connected Google account",
                code="calendar_not_available",
            )
        if match.get("accessRole") not in ("owner", "writer"):
            raise BadRequest(
                "This calendar is read-only for the connected Google account",
                code="calendar_not_writable",
            )

        couple = await _lock_link(db, couple, user)
        local_events = await _events_for_export(db, couple.id)
        pending = await db.get(CalendarExport, couple.id, populate_existing=True)
        if pending is not None and pending.calendar_id != calendar_id:
            writable = any(
                item.get("id") == pending.calendar_id and item.get("accessRole") in ("owner", "writer")
                for item in calendars
            )
            await _clear_previous_export(db, pending, client if writable else None)
            await db.delete(pending)
            await db.flush()
            pending = None

        if local_events or pending is not None:
            if pending is None:
                pending = CalendarExport(couple_id=couple.id, calendar_id=calendar_id, owner_id=user.id)
                db.add(pending)
            if pending.id is None or pending.owner_id != user.id:
                pending.owner_id = user.id
                await db.flush()
                export_id = pending.id
                # Persist the destination before any remote write, even if the request later fails.
                await db.commit()
                couple = await _lock_link(db, couple, user)
                pending = await db.get(CalendarExport, couple.id, populate_existing=True)
                if pending is None or pending.id != export_id or pending.owner_id != user.id:
                    raise Conflict("The calendar export changed. Retry linking.", code="calendar_export_changed")
                local_events = await _events_for_export(db, couple.id)

            await _export_events(db, client, pending, local_events)
            await db.delete(pending)

    couple.calendar_id = calendar_id
    couple.calendar_summary = match.get("summary")
    couple.calendar_owner_id = user.id
    await db.commit()
    return CalendarLink(
        calendar_id=calendar_id,
        summary=couple.calendar_summary,
        owner_id=user.id,
    )


async def _lock_link(db: AsyncSession, couple: Couple, user: User) -> Couple:
    await db.scalar(select(User.id).where(User.id == user.id).with_for_update())
    if await google_service.get_credential(db, user.id) is None:
        raise GoogleNotConnected("Google account is not connected")
    couple = await _lock_couple(db, couple)
    if await db.get(CoupleMember, (couple.id, user.id), populate_existing=True) is None:
        raise NotFound("You are not in this couple", code="couple_not_found")
    return couple


async def _clear_previous_export(
    db: AsyncSession, pending: CalendarExport, client: GoogleCalendarClient | None,
) -> None:
    try:
        if client is not None:
            await client.remove_exported_events(pending.calendar_id, pending.id.hex)
            return
        if pending.owner_id is None or await db.get(CoupleMember, (pending.couple_id, pending.owner_id)) is None:
            raise GoogleNotConnected("The previous calendar owner is unavailable")
        token = await google_service.get_access_token(db, pending.owner_id, commit=False)
        async with GoogleCalendarClient(token) as previous_client:
            await previous_client.remove_exported_events(pending.calendar_id, pending.id.hex)
    except (ApiError, httpx.RequestError) as exc:
        raise Conflict(
            f"Could not clean up the unfinished export in calendar {pending.calendar_id}: {exc}",
            code="calendar_export_cleanup_failed",
        ) from exc


async def _events_for_export(db: AsyncSession, couple_id: uuid.UUID) -> list[tuple[CalendarEvent, dict | None]]:
    events = list(await db.scalars(
        select(CalendarEvent)
        .where(CalendarEvent.couple_id == couple_id)
        .order_by(CalendarEvent.created_at, CalendarEvent.id)
        .execution_options(populate_existing=True)
    ))
    prepared = []
    for event in events:
        if event.payload is None:
            prepared.append((event, None))
            continue
        payload = dict(event.payload)
        reminders = payload.get("reminders")
        try:
            fields = EventBase.model_validate({
                "attendees": [item.get("email") for item in payload.get("attendees", [])],
                "color_id": payload.get("colorId"),
                "reminders": (
                    {"use_default": reminders.get("useDefault"), "overrides": reminders.get("overrides")}
                    if reminders is not None else None
                ),
            })
        except ValidationError as exc:
            field = ".".join(str(part) for part in exc.errors()[0]["loc"])
            raise BadRequest(
                f"Event {event.id.hex} has invalid {field}. Update it before linking Google Calendar.",
                code="calendar_event_invalid",
            ) from exc
        if fields.reminders is not None:
            payload["reminders"] = _build_reminders(fields.reminders)
        prepared.append((event, payload))
    return prepared


async def _export_events(
    db: AsyncSession, client: GoogleCalendarClient, pending: CalendarExport,
    events: list[tuple[CalendarEvent, dict | None]],
) -> None:
    deleted_ids: set[str] = set()
    for event, payload in events:
        if payload is None:
            deleted_ids.add(event.id.hex)
        else:
            await client.export_event(
                pending.calendar_id, event.id.hex, payload, pending.id.hex, pending.couple_id.hex,
            )
        await db.delete(event)
    if deleted_ids:
        await client.remove_exported_events(pending.calendar_id, pending.id.hex, deleted_ids)
        await client.remove_exported_events(pending.calendar_id, pending.couple_id.hex, deleted_ids)


async def unlink_calendar(db: AsyncSession, couple: Couple) -> None:
    couple = await _lock_couple(db, couple)
    couple.calendar_id = None
    couple.calendar_summary = None
    couple.calendar_owner_id = None
    await db.commit()


async def _lock_couple(db: AsyncSession, couple: Couple) -> Couple:
    current = await db.get(
        Couple, couple.id, populate_existing=True, with_for_update=True,
    )
    if current is None:
        raise NotFound("Couple not found", code="couple_not_found")
    return current


async def _get_local_event(db: AsyncSession, couple: Couple, event_id: str) -> CalendarEvent:
    try:
        local_id = uuid.UUID(hex=event_id)
    except ValueError:
        raise NotFound("Event not found", code="calendar_not_found") from None

    event = await db.scalar(
        select(CalendarEvent).where(
            CalendarEvent.id == local_id,
            CalendarEvent.couple_id == couple.id,
            CalendarEvent.payload.is_not(None),
        )
    )
    if event is None:
        raise NotFound("Event not found", code="calendar_not_found")
    return event


def _calendar_snapshot(couple_id: uuid.UUID, *event_filters):
    # Read the link and local events from the same statement snapshot during cutover.
    return (
        select(Couple, CalendarEvent)
        .outerjoin(CalendarEvent, and_(
            CalendarEvent.couple_id == Couple.id,
            CalendarEvent.payload.is_not(None),
            Couple.calendar_id.is_(None) | Couple.calendar_owner_id.is_(None),
            *event_filters,
        ))
        .where(Couple.id == couple_id)
        .execution_options(populate_existing=True)
    )


def _read_local_event(event: CalendarEvent) -> EventRead:
    return to_event_read({
        **event.payload,
        "id": event.id.hex,
        "status": "confirmed",
        "updated": _ensure_aware(event.updated_at).isoformat(),
    })


def _set_local_payload(event: CalendarEvent, body: dict, default_timezone: str) -> None:
    start, end = body["start"], body["end"]
    if ("date" in start) != ("date" in end):
        raise BadRequest("Start and end must both use dates or date-times", code="invalid_event_time")
    if "date" in start:
        zone = _event_zone(default_timezone)
        starts_at = datetime.fromisoformat(start["date"]).replace(tzinfo=zone)
        ends_at = datetime.fromisoformat(end["date"]).replace(tzinfo=zone)
    else:
        starts_at = datetime.fromisoformat(start["dateTime"])
        ends_at = datetime.fromisoformat(end["dateTime"])
    if ends_at <= starts_at:
        raise BadRequest("Event end must be after its start", code="invalid_event_time")

    event.payload = body
    event.starts_at = starts_at.astimezone(timezone.utc)
    event.ends_at = ends_at.astimezone(timezone.utc)
    event.updated_at = utcnow()


async def list_events(
    db: AsyncSession,
    couple: Couple,
    time_min: datetime | None,
    time_max: datetime | None,
) -> list[EventRead]:
    start = _ensure_aware(time_min) if time_min else datetime.now(timezone.utc)
    end = _ensure_aware(time_max) if time_max else start + timedelta(days=DEFAULT_EVENT_WINDOW_DAYS)
    if end <= start:
        raise BadRequest("'time_max' must be greater than 'time_min'", code="invalid_time_range")

    stmt = _calendar_snapshot(
        couple.id,
        CalendarEvent.starts_at < end.astimezone(timezone.utc),
        CalendarEvent.ends_at > start.astimezone(timezone.utc),
    ).order_by(CalendarEvent.starts_at, CalendarEvent.id).limit(MAX_LOCAL_EVENTS)
    rows = (await db.execute(stmt)).all()
    if not rows:
        raise NotFound("Couple not found", code="couple_not_found")
    link = get_link(rows[0][0])
    if link is None:
        return [_read_local_event(event) for _, event in rows if event is not None]

    access_token = await google_service.get_access_token(db, link.owner_id)
    async with GoogleCalendarClient(access_token) as client:
        raw_events = await client.list_events(link.calendar_id, start.isoformat(), end.isoformat())

    return [to_event_read(item) for item in raw_events if item.get("status") != "cancelled"]


async def get_event(db: AsyncSession, couple: Couple, event_id: str) -> EventRead:
    try:
        local_id = uuid.UUID(hex=event_id)
    except ValueError:
        local_id = None
    row = (await db.execute(_calendar_snapshot(couple.id, CalendarEvent.id == local_id))).one_or_none()
    if row is None:
        raise NotFound("Couple not found", code="couple_not_found")
    current, event = row
    link = get_link(current)
    if link is None:
        if event is None:
            raise NotFound("Event not found", code="calendar_not_found")
        return _read_local_event(event)

    access_token = await google_service.get_access_token(db, link.owner_id)
    async with GoogleCalendarClient(access_token) as client:
        raw = await client.get_event(link.calendar_id, event_id)
    return to_event_read(raw)


async def create_event(db: AsyncSession, couple: Couple, payload: EventCreate) -> EventRead:
    couple = await _lock_couple(db, couple)
    body = _build_payload(payload, couple.timezone)
    link = get_link(couple)
    if link is None:
        event = CalendarEvent(couple_id=couple.id)
        _set_local_payload(event, body, couple.timezone)
        db.add(event)
        await db.commit()
        return _read_local_event(event)

    access_token = await google_service.get_access_token(db, link.owner_id)
    async with GoogleCalendarClient(access_token) as client:
        raw = await client.create_event(link.calendar_id, body)
    return to_event_read(raw)


async def update_event(
    db: AsyncSession,
    couple: Couple,
    event_id: str,
    payload: EventUpdate,
) -> EventRead:
    couple = await _lock_couple(db, couple)
    body = _build_payload(payload, couple.timezone)
    if not body:
        raise BadRequest("Nothing to update", code="empty_update")
    link = get_link(couple)
    if link is None:
        event = await _get_local_event(db, couple, event_id)
        if "reminders" in body:
            reminders = {**event.payload.get("reminders", {}), **body["reminders"]}
            if reminders.get("useDefault"):
                reminders.pop("overrides", None)
            body["reminders"] = reminders
        _set_local_payload(event, {**event.payload, **body}, couple.timezone)
        await db.commit()
        return _read_local_event(event)

    access_token = await google_service.get_access_token(db, link.owner_id)
    async with GoogleCalendarClient(access_token) as client:
        raw = await client.update_event(link.calendar_id, event_id, body)
    return to_event_read(raw)


async def delete_event(db: AsyncSession, couple: Couple, event_id: str) -> None:
    couple = await _lock_couple(db, couple)
    link = get_link(couple)
    if link is None:
        event = await _get_local_event(db, couple, event_id)
        event.payload = None
        event.starts_at = event.ends_at = None
        await db.commit()
        return

    access_token = await google_service.get_access_token(db, link.owner_id)
    async with GoogleCalendarClient(access_token) as client:
        await client.delete_event(link.calendar_id, event_id)


def _ensure_aware(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def _event_zone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name or "UTC")
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("UTC")


def _build_time(value: EventDateTime, default_timezone: str) -> dict:
    if value.date is not None:
        return {"date": value.date.isoformat()}
    if value.date_time is None:
        raise BadRequest("Event time is missing", code="invalid_event_time")

    moment = value.date_time
    zone = _event_zone(value.time_zone or default_timezone)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=zone)
    return {"dateTime": moment.isoformat(), "timeZone": zone.key}


def _build_reminders(reminders: EventReminders) -> dict:
    if reminders.use_default:
        return {"useDefault": True}
    if reminders.overrides is not None:
        return {
            "useDefault": False,
            "overrides": [reminder.model_dump() for reminder in reminders.overrides],
        }
    if reminders.use_default is False:
        return {"useDefault": False}
    return {}


def _build_payload(payload: EventCreate | EventUpdate, default_timezone: str) -> dict:
    body: dict = {}
    for field in ("summary", "description", "location"):
        value = getattr(payload, field)
        if value is not None:
            body[field] = value
    if payload.color_id is not None:
        body["colorId"] = payload.color_id
    if payload.attendees is not None:
        body["attendees"] = [{"email": email} for email in payload.attendees]
    if payload.reminders is not None:
        body["reminders"] = _build_reminders(payload.reminders)
    if payload.start is not None:
        body["start"] = _build_time(payload.start, default_timezone)
    if payload.end is not None:
        body["end"] = _build_time(payload.end, default_timezone)
    return body


def to_event_read(raw: dict) -> EventRead:
    start = raw.get("start") or {}
    end = raw.get("end") or {}
    attendees = raw.get("attendees") or []
    updated = raw.get("updated")
    return EventRead(
        id=raw["id"],
        summary=raw.get("summary"),
        description=raw.get("description"),
        location=raw.get("location"),
        start=EventDateTime(
            date=start.get("date"),
            date_time=start.get("dateTime"),
            time_zone=start.get("timeZone"),
        ),
        end=EventDateTime(
            date=end.get("date"),
            date_time=end.get("dateTime"),
            time_zone=end.get("timeZone"),
        ),
        is_all_day=bool(start.get("date")),
        status=raw.get("status"),
        html_link=raw.get("htmlLink"),
        recurring_event_id=raw.get("recurringEventId"),
        attendees=[item.get("email") for item in attendees] or None,
        updated=datetime.fromisoformat(updated.replace("Z", "+00:00")) if updated else None,
    )
