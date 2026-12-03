import re
import uuid
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx
from pydantic import ValidationError
from sqlalchemy import and_, delete, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ApiError, BadRequest, Conflict, Forbidden, GoogleNotConnected, NotFound
from app.db.base import utcnow
from app.integrations.google.calendar import SCOPE_PROPERTY, GoogleCalendarClient
from app.models.buildin import DateAgreement, EventMemory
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
from app.services import activity_service, date_service, google_service, recurrence_service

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
    important = await db.scalars(select(CalendarEvent).where(
        CalendarEvent.couple_id == couple.id, CalendarEvent.source_key.is_not(None),
        CalendarEvent.payload.is_not(None),
    ))
    for event in important:
        if event.exported_calendar_id != calendar_id or event.google_pending:
            await date_service.queue_google(db, couple, event)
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
        .where(CalendarEvent.couple_id == couple_id, CalendarEvent.source_key.is_(None))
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
            payload["reminders"] = _build_reminders(fields.reminders) or {"useDefault": False, "overrides": []}
        prepared.append((event, payload))
    return prepared


async def _export_events(
    db: AsyncSession, client: GoogleCalendarClient, pending: CalendarExport,
    events: list[tuple[CalendarEvent, dict | None]],
) -> None:
    deleted_ids: set[str] = set()
    for event, payload in events:
        if payload is None:
            if event.keep_local and event.exported_calendar_id == pending.calendar_id:
                await client.delete_managed_event(pending.calendar_id, google_event_id(event))
            else:
                deleted_ids.add(event.id.hex)
        elif event.exported_calendar_id != pending.calendar_id or event.google_pending:
            agreement = await db.get(DateAgreement, event.id)
            await client.export_event(
                pending.calendar_id, google_event_id(event), google_payload(event, agreement, payload),
                pending.id.hex, pending.couple_id.hex,
            )
            await export_exceptions(client, pending.calendar_id, event)
            if event.keep_local:
                event.exported_calendar_id = pending.calendar_id
                event.google_pending = False
        if not event.keep_local:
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


def _read_local_event(event: CalendarEvent, raw: dict | None = None) -> EventRead:
    result = to_event_read({
        **(raw if raw is not None else event.payload),
        "id": raw.get("id", event.id.hex) if raw is not None else event.id.hex,
        "status": "confirmed",
        "updated": _ensure_aware(event.updated_at).isoformat(),
    })
    return _apply_metadata(event, result)


def _apply_metadata(event: CalendarEvent, result: EventRead) -> EventRead:
    result.owner_id = event.owner_id
    result.ownership = "personal" if event.owner_id else "couple"
    result.created_by = event.created_by
    if event.source_key:
        result.kind = "important_date"
        result.reminders = read_reminders(event.payload)
    if result.recurrence is None and event.payload:
        result.recurrence = event.payload.get("recurrence") or None
    return result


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
    if ends_at.astimezone(timezone.utc) <= starts_at.astimezone(timezone.utc):
        raise BadRequest("Event end must be after its start", code="invalid_event_time")

    event.payload = body
    event.starts_at = starts_at.astimezone(timezone.utc)
    event.ends_at = ends_at.astimezone(timezone.utc)
    event.updated_at = utcnow()


def event_id_parts(event_id: str) -> tuple[uuid.UUID | None, str | None]:
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,255}", event_id):
        raise NotFound("Event not found", code="calendar_not_found")
    base, _, suffix = event_id.partition("_")
    try:
        return uuid.UUID(hex=base), suffix or None
    except ValueError:
        return None, None


async def find_event(
    db: AsyncSession, couple_id: uuid.UUID, event_id: str,
) -> tuple[CalendarEvent | None, str | None]:
    event_uuid, suffix = event_id_parts(event_id)
    if event_uuid is None:
        return None, None
    event = await db.scalar(select(CalendarEvent).where(
        or_(CalendarEvent.id == event_uuid, CalendarEvent.remote_id == event_uuid.hex),
    ).execution_options(populate_existing=True))
    if event is not None and event.couple_id != couple_id:
        raise NotFound("Event not found", code="calendar_not_found")
    return event, suffix


def google_author(couple_id: uuid.UUID, user_id: uuid.UUID) -> dict:
    return {"extendedProperties": {"private": {"couplesCreatedBy": f"{couple_id.hex}:{user_id.hex}"}}}


async def apply_google_metadata(db: AsyncSession, couple: Couple, raw: dict, result: EventRead) -> None:
    metadata = (raw.get("extendedProperties") or {}).get("private", {})
    author_scope, _, author_id = metadata.get("couplesCreatedBy", "").partition(":")
    if author_scope == couple.id.hex:
        try:
            result.created_by = uuid.UUID(author_id)
        except ValueError:
            pass
    if metadata.get("couplesOwnerScope") != couple.id.hex:
        return
    try:
        user_id = uuid.UUID(metadata.get("couplesOwner", ""))
    except ValueError:
        return
    if await db.get(CoupleMember, (couple.id, user_id)) is not None:
        result.owner_id = user_id
        result.ownership = "personal"


def _event_start(item: EventRead, zone: ZoneInfo) -> datetime:
    if item.start.date is not None:
        return datetime.combine(item.start.date, datetime.min.time(), zone)
    return _ensure_aware(item.start.date_time) if item.start.date_time else datetime.max.replace(tzinfo=timezone.utc)


async def list_events(
    db: AsyncSession,
    couple: Couple,
    time_min: datetime | None,
    time_max: datetime | None,
    user_id: uuid.UUID,
    *,
    upcoming: bool = False,
    search: str | None = None,
) -> list[EventRead]:
    now = utcnow()
    start = _ensure_aware(time_min) if time_min else now
    if upcoming:
        start = max(start, now)
    if time_max:
        end = _ensure_aware(time_max)
    elif upcoming:
        end = datetime(9998, 1, 1, tzinfo=timezone.utc)
    else:
        end = start + timedelta(days=DEFAULT_EVENT_WINDOW_DAYS)
    if end <= start:
        raise BadRequest("'time_max' must be greater than 'time_min'", code="invalid_time_range")

    # Read the link and event rows in one statement so export cannot hide local rows mid-request.
    rows = (await db.execute(
        select(Couple, CalendarEvent).outerjoin(CalendarEvent, and_(
            CalendarEvent.couple_id == Couple.id,
            or_(CalendarEvent.keep_local.is_(True), and_(
                CalendarEvent.starts_at < end, CalendarEvent.ends_at > start,
            )),
        )).where(Couple.id == couple.id).execution_options(populate_existing=True)
    )).all()
    if not rows:
        raise NotFound("Couple not found", code="couple_not_found")
    couple = rows[0][0]
    zone = _event_zone(couple.timezone)
    link = get_link(couple)
    local = {event.id.hex: event for _, event in rows if event is not None}
    remote_mapping = {google_event_id(event): event for event in local.values()}
    result = []
    for event in local.values():
        if event.payload is None:
            continue
        if link and event.exported_calendar_id == link.calendar_id and not event.google_pending:
            continue
        agreement = await db.get(DateAgreement, event.id)
        if agreement and user_id not in (agreement.author_id, agreement.partner_id):
            continue
        for item in recurrence_service.instances(event, zone, start, end, upcoming=upcoming):
            read = _read_local_event(event, item)
            if agreement:
                read = await date_service.decorate(db, event, read, user_id, agreement)
            result.append(read)
    if link:
        access_token = await google_service.get_access_token(db, link.owner_id, commit=False)
        async with GoogleCalendarClient(access_token) as client:
            remote = await client.list_events(
                link.calendar_id, start.isoformat(), end.isoformat() if time_max or not upcoming else None,
                search=search,
            )
        other_ids = await other_couple_event_ids(db, couple.id, remote)
        for item in remote:
            scope = (item.get("extendedProperties") or {}).get("private", {}).get(SCOPE_PROPERTY)
            base_id = item.get("recurringEventId") or item["id"]
            if item.get("status") == "cancelled" or base_id in other_ids or (scope and scope != couple.id.hex):
                continue
            event = remote_mapping.get(base_id)
            read = to_event_read(item)
            if event is not None:
                if (
                    event.payload is None or event.google_pending
                    or event.exported_calendar_id != link.calendar_id
                ):
                    continue
                _apply_metadata(event, read)
                apply_google_identity(event, item, read)
                read = await date_service.decorate(db, event, read, user_id)
                if read is None:
                    continue
            else:
                await apply_google_metadata(db, couple, item, read)
            result.append(read)
    if search:
        folded = search.casefold()
        result = [
            item for item in result
            if any(folded in (text or "").casefold() for text in (item.summary, item.description, item.location))
        ]
    if upcoming:
        result = [
            item for item in result if item.ownership == "couple" and _event_start(item, zone) >= start
            and (item.agreement is None or item.agreement.status == "confirmed")
        ]
    result.sort(key=lambda item: (_event_start(item, zone), item.id))
    return result[:1 if upcoming else MAX_LOCAL_EVENTS]


async def other_couple_event_ids(
    db: AsyncSession, couple_id: uuid.UUID, events: list[dict],
) -> set[str]:
    candidates = set()
    for item in events:
        try:
            candidates.add(uuid.UUID(item.get("recurringEventId") or item["id"]))
        except ValueError:
            continue
    if not candidates:
        return set()
    rows = (await db.execute(select(CalendarEvent.id, CalendarEvent.remote_id).where(
        CalendarEvent.couple_id != couple_id,
        or_(CalendarEvent.id.in_(candidates), CalendarEvent.remote_id.in_([value.hex for value in candidates])),
    ))).all()
    return {value for local, remote in rows for value in (local.hex, remote) if value is not None}


async def get_event(db: AsyncSession, couple: Couple, event_id: str, user_id: uuid.UUID) -> EventRead:
    current = await db.get(Couple, couple.id, populate_existing=True)
    if current is None:
        raise NotFound("Couple not found", code="couple_not_found")
    event, suffix = await find_event(db, couple.id, event_id)
    link = get_link(current)
    agreement = await db.get(DateAgreement, event.id) if event else None
    if event is not None:
        if event.payload is None or (agreement and user_id not in (agreement.author_id, agreement.partner_id)):
            raise NotFound("Event not found", code="calendar_not_found")
        if link is None or event.exported_calendar_id != link.calendar_id or event.google_pending:
            body = event.payload
            if suffix is not None:
                body = recurrence_service.get_occurrence(event, suffix, _event_zone(couple.timezone))
                if body is None:
                    raise NotFound("Occurrence not found", code="calendar_not_found")
                body = {**body, "id": event_id, "recurringEventId": event.id.hex}
            result = _read_local_event(event, body)
            return await date_service.decorate(db, event, result, user_id, agreement) if agreement else result
    if link is None:
        raise NotFound("Event not found", code="calendar_not_found")

    access_token = await google_service.get_access_token(db, link.owner_id, commit=False)
    async with GoogleCalendarClient(access_token) as client:
        remote_id = google_event_id(event) if event is not None else event_id
        try:
            if suffix and event is not None:
                try:
                    original = recurrence_service.original_time(suffix)
                except ValueError as exc:
                    raise NotFound("Occurrence not found", code="calendar_not_found") from exc
                raw = await client.get_occurrence(link.calendar_id, remote_id, original)
            else:
                raw = await client.get_event(link.calendar_id, remote_id)
        except ApiError as exc:
            if exc.status_code != 404 or event is None or not agreement or agreement.status not in ("declined", "closed"):
                raise
            return await date_service.state(db, event, agreement, user_id)
    scope = (raw.get("extendedProperties") or {}).get("private", {}).get(SCOPE_PROPERTY)
    if raw.get("status") == "cancelled" or (scope and scope != current.id.hex):
        raise NotFound("Event not found", code="calendar_not_found")
    result = to_event_read(raw)
    if event is not None:
        _apply_metadata(event, result)
        apply_google_identity(event, raw, result)
        if agreement:
            return await date_service.decorate(db, event, result, user_id, agreement)
    else:
        await apply_google_metadata(db, current, raw, result)
    return result


async def set_ownership(
    db: AsyncSession, couple: Couple, event: CalendarEvent, user_id: uuid.UUID,
    ownership: str | None, owner_id: uuid.UUID | None, body: dict,
) -> None:
    if ownership == "couple" and owner_id is not None:
        raise BadRequest("A shared event does not have an owner", code="invalid_event_owner")
    if ownership == "couple":
        event.owner_id = None
    elif ownership == "personal" or owner_id is not None:
        requested = owner_id or event.owner_id or user_id
        membership = await db.get(CoupleMember, (couple.id, requested))
        if membership is None:
            raise BadRequest("Owner must be a current member", code="invalid_event_owner")
        event.owner_id = requested
        if "colorId" not in body:
            earliest = await db.scalar(select(CoupleMember.user_id).where(
                CoupleMember.couple_id == couple.id,
            ).order_by(CoupleMember.joined_at, CoupleMember.user_id).limit(1))
            body["colorId"] = "9" if requested == earliest else "4"
    if event.owner_id is None:
        body.setdefault("colorId", "5")


async def create_event(
    db: AsyncSession, couple: Couple, payload: EventCreate, user_id: uuid.UUID,
    request_key: str | None = None,
) -> EventRead:
    if payload.kind == "date" or payload.card_id is not None:
        return await date_service.create(
            db, couple, user_id, payload.model_copy(update={"kind": "date"}), request_key,
        )
    await date_service.lock_couple(db, user_id, couple.id)
    couple = await _lock_couple(db, couple)
    body = _build_payload(payload, couple.timezone)
    link = get_link(couple)
    extended = any(value is not None for value in (payload.ownership, payload.owner_id, payload.recurrence))
    if link is not None and not extended and request_key is None:
        access_token = await google_service.get_access_token(db, link.owner_id, commit=False)
        async with GoogleCalendarClient(access_token) as client:
            raw = await client.create_event(link.calendar_id, {**body, **google_author(couple.id, user_id)})
        await db.commit()
        result = to_event_read(raw)
        result.created_by = user_id
        return result

    replay, previous = await activity_service.replay(
        db, user_id, f"calendar-create:{couple.id}", request_key,
        payload.model_dump(mode="json", exclude={"event_type"}),
    )
    if previous is not None:
        return await get_event(db, couple, previous.object_id, user_id)
    event = CalendarEvent(
        couple_id=couple.id, created_by=user_id, keep_local=extended or link is not None or request_key is not None,
    )
    if extended:
        await set_ownership(db, couple, event, user_id, payload.ownership, payload.owner_id, body)
    _set_local_payload(event, body, couple.timezone)
    db.add(event)
    await db.flush()
    if replay is not None:
        replay.object_id = event.id.hex
        db.add(replay)
    await date_service.queue_google(db, couple, event)
    result = _read_local_event(event)
    await db.commit()
    return result


async def update_event(
    db: AsyncSession, couple: Couple, event_id: str, payload: EventUpdate,
    user_id: uuid.UUID, scope: str,
) -> EventRead:
    await date_service.lock_couple(db, user_id, couple.id)
    couple = await _lock_couple(db, couple)
    link = get_link(couple)
    event, suffix = await find_event(db, couple.id, event_id)
    if event is not None and event.payload is not None:
        agreement = await db.get(DateAgreement, event.id)
        if agreement:
            if suffix or user_id not in (agreement.author_id, agreement.partner_id):
                raise NotFound("Event not found", code="calendar_not_found")
            return await date_service.edit(db, couple, user_id, event, agreement, payload)
        if event.source_key:
            raise Forbidden("Edit the date in its profile or couple", code="automatic_event_read_only")
        if "card_id" in payload.model_fields_set:
            raise BadRequest("Only dates can link cards", code="invalid_date_event")
        zone = _event_zone(couple.timezone)
        if scope == "occurrence" and suffix is None and event.payload.get("recurrence"):
            raise BadRequest("Provide an occurrence ID", code="invalid_event_scope")
        occurrence = suffix is not None and scope != "series"
        if occurrence:
            original = recurrence_service.get_occurrence(event, suffix, zone)
            if original is None:
                raise NotFound("Occurrence not found", code="calendar_not_found")
            if {"recurrence", "ownership", "owner_id"} & payload.model_fields_set:
                raise BadRequest("Change recurrence or ownership on the series", code="invalid_event_scope")
        else:
            original = event.payload
        body = _build_payload(payload, couple.timezone)
        if payload.recurrence:
            body["recurrence"] = recurrence_service.rule(
                payload.recurrence, body.get("start", original["start"]), zone,
            )
        elif "recurrence" in payload.model_fields_set:
            body["recurrence"] = []
        if payload.ownership or payload.owner_id:
            await set_ownership(db, couple, event, user_id, payload.ownership, payload.owner_id, body)
            event.keep_local = True
        if not body:
            raise BadRequest("Nothing to update", code="empty_update")
        merged = {**original, **body}
        if occurrence:
            _set_local_payload(CalendarEvent(couple_id=couple.id), merged, couple.timezone)
            overrides = {**(event.exceptions or {}).get(suffix, {}), **body}
            overrides.update(start=merged["start"], end=merged["end"])
            event.exceptions = {**(event.exceptions or {}), suffix: overrides}
            result = _read_local_event(event, {**merged, "id": event_id, "recurringEventId": event.id.hex})
        else:
            if any(field in body and body[field] != original.get(field) for field in ("start", "end", "recurrence")):
                event.exceptions = None
            if "recurrence" in body:
                event.keep_local = True
            _set_local_payload(event, merged, couple.timezone)
            result = _read_local_event(event)
        await date_service.queue_google(db, couple, event)
        await db.commit()
        return result

    if link is None or event is not None:
        raise NotFound("Event not found", code="calendar_not_found")
    if "card_id" in payload.model_fields_set:
        raise BadRequest("Only dates can link cards", code="invalid_date_event")
    body = _build_payload(payload, couple.timezone)
    access_token = await google_service.get_access_token(db, link.owner_id, commit=False)
    async with GoogleCalendarClient(access_token) as client:
        change_owner = payload.ownership is not None or payload.owner_id is not None
        change_recurrence = "recurrence" in payload.model_fields_set
        resource = None
        if scope is not None or change_owner or change_recurrence:
            resource = await client.get_event(link.calendar_id, event_id)
            if scope == "series" and resource.get("recurringEventId"):
                event_id = resource["recurringEventId"]
                resource = await client.get_event(link.calendar_id, event_id)
        if scope == "occurrence" and resource.get("recurrence"):
            raise BadRequest("Provide an occurrence ID", code="invalid_event_scope")
        if change_owner or change_recurrence:
            if resource.get("recurringEventId"):
                raise BadRequest("Change recurrence or ownership on the series", code="invalid_event_scope")
        if change_owner:
            current = to_event_read(resource)
            await apply_google_metadata(db, couple, resource, current)
            event_options = CalendarEvent(couple_id=couple.id, owner_id=current.owner_id)
            await set_ownership(db, couple, event_options, user_id, payload.ownership, payload.owner_id, body)
            properties = resource.get("extendedProperties") or {}
            body["extendedProperties"] = {**properties, "private": {
                **(properties.get("private") or {}),
                "couplesOwnerScope": couple.id.hex,
                "couplesOwner": event_options.owner_id.hex if event_options.owner_id else "",
            }}
        if change_recurrence:
            body["recurrence"] = recurrence_service.rule(
                payload.recurrence, body.get("start", resource["start"]), _event_zone(couple.timezone),
            ) if payload.recurrence else []
        if not body:
            raise BadRequest("Nothing to update", code="empty_update")
        raw = await client.update_event(link.calendar_id, event_id, body)
    result = to_event_read(raw)
    await apply_google_metadata(db, couple, raw, result)
    await db.commit()
    return result


async def delete_event(
    db: AsyncSession, couple: Couple, event_id: str, user_id: uuid.UUID, scope: str, version: int | None,
) -> None:
    await date_service.lock_couple(db, user_id, couple.id)
    couple = await _lock_couple(db, couple)
    link = get_link(couple)
    event, suffix = await find_event(db, couple.id, event_id)
    if event is not None:
        if event.source_key:
            raise Forbidden("Edit the date in its profile or couple", code="automatic_event_read_only")
        agreement = await db.get(DateAgreement, event.id)
        if agreement:
            if suffix or user_id not in (agreement.author_id, agreement.partner_id):
                raise NotFound("Event not found", code="calendar_not_found")
            if user_id != agreement.author_id:
                raise Forbidden("Only the author can delete a date", code="date_forbidden")
        if event.payload is None:
            return
        if agreement:
            date_service.ensure_version(agreement, version)
            await db.execute(delete(EventMemory).where(EventMemory.event_id == event.id))
        if scope == "occurrence" and suffix is None and event.payload.get("recurrence"):
            raise BadRequest("Provide an occurrence ID", code="invalid_event_scope")
        if suffix and scope != "series":
            key_exists = suffix in (event.exceptions or {})
            if not key_exists and recurrence_service.get_occurrence(event, suffix, _event_zone(couple.timezone)) is None:
                raise NotFound("Occurrence not found", code="calendar_not_found")
            event.exceptions = {**(event.exceptions or {}), suffix: None}
        else:
            event.payload = None
            event.card_id = None
            event.starts_at = event.ends_at = None
        await date_service.queue_google(db, couple, event)
        await db.commit()
        return
    if link is None:
        raise NotFound("Event not found", code="calendar_not_found")
    access_token = await google_service.get_access_token(db, link.owner_id, commit=False)
    async with GoogleCalendarClient(access_token) as client:
        if scope is not None:
            item = await client.get_event(link.calendar_id, event_id)
            if scope == "occurrence" and item.get("recurrence"):
                raise BadRequest("Provide an occurrence ID", code="invalid_event_scope")
            if scope == "series":
                event_id = item.get("recurringEventId") or event_id
        await client.delete_event(link.calendar_id, event_id)
    await db.commit()


def google_event_id(event: CalendarEvent) -> str:
    return event.remote_id or event.id.hex


def apply_google_identity(event: CalendarEvent, raw: dict, result: EventRead) -> None:
    if result.recurring_event_id:
        original = raw.get("originalStartTime")
        suffix = recurrence_service.occurrence_key(original) if original else result.id.partition("_")[2]
        result.recurring_event_id = event.id.hex
        result.id = f"{event.id.hex}_{suffix}"
    else:
        result.id = event.id.hex


def google_payload(event: CalendarEvent, agreement: DateAgreement | None, body: dict) -> dict:
    if agreement is not None:
        return {
            **body, "transparency": "opaque" if agreement.status == "confirmed" else "transparent",
            "reminders": {"useDefault": False, "overrides": []},
        }
    if event.source_key is not None:
        return {**body, "reminders": {"useDefault": False, "overrides": []}}
    if not event.keep_local and event.created_by is not None:
        return {**body, **google_author(event.couple_id, event.created_by)}
    return body


async def export_exceptions(client: GoogleCalendarClient, calendar_id: str, event: CalendarEvent) -> None:
    for key, patch in (event.exceptions or {}).items():
        await client.update_occurrence(
            calendar_id, google_event_id(event), recurrence_service.original_time(key), patch,
        )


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
        if moment.astimezone(timezone.utc).astimezone(zone).replace(tzinfo=None) != value.date_time:
            raise BadRequest("This local time does not exist in the event time zone", code="invalid_event_time")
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
        return {"useDefault": False, "overrides": []}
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
        reminders = _build_reminders(payload.reminders)
        if reminders:
            body["reminders"] = reminders
    if payload.start is not None:
        body["start"] = _build_time(payload.start, default_timezone)
    if payload.end is not None:
        body["end"] = _build_time(payload.end, default_timezone)
    if isinstance(payload, EventCreate) and payload.recurrence is not None:
        body["recurrence"] = recurrence_service.rule(
            payload.recurrence, body["start"], _event_zone(default_timezone),
        )
    return body


def read_time(value: dict) -> EventDateTime:
    return EventDateTime(
        date=value.get("date"), date_time=value.get("dateTime"), time_zone=value.get("timeZone"),
    )


def read_reminders(raw: dict) -> EventReminders:
    reminders = raw.get("reminders")
    if reminders is None:
        return EventReminders(use_default=True)
    use_default = bool(reminders.get("useDefault"))
    return EventReminders(
        use_default=use_default,
        overrides=None if use_default else reminders.get("overrides") or [],
    )


def to_event_read(raw: dict) -> EventRead:
    attendees = raw.get("attendees") or []
    updated = raw.get("updated")
    return EventRead(
        id=raw["id"],
        summary=raw.get("summary"),
        description=raw.get("description"),
        location=raw.get("location"),
        start=read_time(raw.get("start") or {}),
        end=read_time(raw.get("end") or {}),
        is_all_day=bool((raw.get("start") or {}).get("date")),
        recurrence=raw.get("recurrence") or None,
        color_id=raw.get("colorId") or "5",
        reminders=read_reminders(raw),
        status=raw.get("status"),
        html_link=raw.get("htmlLink"),
        recurring_event_id=raw.get("recurringEventId"),
        attendees=[item.get("email") for item in attendees] or None,
        updated=datetime.fromisoformat(updated.replace("Z", "+00:00")) if updated else None,
    )
