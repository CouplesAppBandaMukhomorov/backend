import uuid

from sqlalchemy import or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import BadRequest, Conflict, Forbidden, NotFound
from app.db.base import utcnow
from app.integrations.google.calendar import GoogleCalendarClient
from app.models.buildin import DateAgreement, EventMemory, RequestReplay
from app.models.calendar_event import CalendarEvent
from app.models.couple import Couple
from app.models.wishlist import CardStatus, WishlistCard, WishlistFolder
from app.schemas.buildin import DateReply, MemoryRead, MemoryWrite
from app.schemas.calendar import AgreementRead, EventCreate, EventRead, EventUpdate
from app.services import (
    activity_service,
    calendar_service,
    couple_service,
    google_service,
)


async def lock_couple(
    db: AsyncSession, user_id: uuid.UUID, couple_id: uuid.UUID
) -> None:
    membership = await couple_service.lock_membership(db, user_id)
    if membership is None or membership.couple_id != couple_id:
        raise NotFound("Couple not found", code="couple_not_found")


async def accessible_card(
    db: AsyncSession,
    couple_id: uuid.UUID,
    user_id: uuid.UUID,
    card_id: uuid.UUID,
    *,
    for_schedule: bool = False,
) -> WishlistCard:
    row = (
        await db.execute(
            select(WishlistCard, WishlistFolder)
            .join(WishlistFolder)
            .where(
                WishlistCard.id == card_id,
                WishlistFolder.couple_id == couple_id,
                or_(
                    WishlistFolder.is_private.is_(False),
                    WishlistFolder.owner_id == user_id,
                ),
            )
        )
    ).one_or_none()
    if row is None:
        raise NotFound("Card not found", code="wishlist_card_not_found")
    card, folder = row
    if for_schedule and (
        folder.is_wishlist
        or not folder.allows_activities
        or not card.is_activity
        or card.status != CardStatus.ACTIVE
    ):
        raise BadRequest("This card cannot be scheduled", code="card_not_schedulable")
    return card


async def visible_card_id(
    db: AsyncSession,
    couple_id: uuid.UUID,
    user_id: uuid.UUID,
    card_id: uuid.UUID | None,
) -> uuid.UUID | None:
    if card_id is None:
        return None
    try:
        await accessible_card(db, couple_id, user_id, card_id)
    except NotFound:
        return None
    return card_id


async def decorate(
    db: AsyncSession,
    event: CalendarEvent,
    result: EventRead,
    user_id: uuid.UUID,
    agreement: DateAgreement | None = None,
) -> EventRead | None:
    agreement = agreement or await db.get(DateAgreement, event.id)
    if agreement is None:
        return result
    if user_id not in (agreement.author_id, agreement.partner_id):
        return None
    result.kind = "date"
    result.created_by = agreement.author_id
    result.reminders = calendar_service.read_reminders(event.payload)
    result.card_id = await visible_card_id(db, event.couple_id, user_id, event.card_id)
    proposal = agreement.proposal or {}
    proposed_id = uuid.UUID(proposal["card_id"]) if proposal.get("card_id") else None
    result.agreement = AgreementRead(
        status=agreement.status,
        version=agreement.version,
        author_id=agreement.author_id,
        partner_id=agreement.partner_id,
        comment=agreement.comment,
        proposed_start=calendar_service.read_time(proposal["start"])
        if "start" in proposal
        else None,
        proposed_end=calendar_service.read_time(proposal["end"])
        if "end" in proposal
        else None,
        proposed_card_id=await visible_card_id(
            db, event.couple_id, user_id, proposed_id
        ),
    )
    return result


async def get_date(
    db: AsyncSession,
    couple: Couple,
    user_id: uuid.UUID,
    event_id: str,
) -> tuple[CalendarEvent, DateAgreement]:
    event = await calendar_service._get_local_event(db, couple, event_id)
    agreement = await db.get(DateAgreement, event.id)
    if agreement is None or user_id not in (agreement.author_id, agreement.partner_id):
        raise NotFound("Date not found", code="date_not_found")
    return event, agreement


async def state(
    db: AsyncSession,
    event: CalendarEvent,
    agreement: DateAgreement,
    user_id: uuid.UUID,
) -> EventRead:
    return await decorate(
        db, event, calendar_service._read_local_event(event), user_id, agreement
    )


async def replay_date(
    db: AsyncSession,
    event: CalendarEvent,
    agreement: DateAgreement,
    user_id: uuid.UUID,
    previous: RequestReplay,
) -> EventRead:
    if previous.response is None:
        return await state(db, event, agreement, user_id)
    response = dict(previous.response)
    if response.get("reminders") is None:
        response.pop("reminders", None)
    result = EventRead.model_validate(response)
    result.created_by = agreement.author_id
    result.card_id = await visible_card_id(db, event.couple_id, user_id, result.card_id)
    result.agreement.proposed_card_id = await visible_card_id(
        db,
        event.couple_id,
        user_id,
        result.agreement.proposed_card_id,
    )
    return result


async def queue_google(db: AsyncSession, couple: Couple, event: CalendarEvent) -> None:
    link = calendar_service.get_link(couple)
    if link is not None or event.exported_calendar_id is not None:
        event.google_pending = True
    if link is not None:
        await activity_service.enqueue(
            db,
            "google_event",
            f"google:{event.id}:{uuid.uuid4()}",
            {
                "event_id": str(event.id),
                "calendar_id": link.calendar_id,
            },
        )


async def create(
    db: AsyncSession,
    couple: Couple,
    user_id: uuid.UUID,
    payload: EventCreate,
    request_key: str | None,
) -> EventRead:
    await lock_couple(db, user_id, couple.id)
    couple = await calendar_service._lock_couple(db, couple)
    replay, previous = await activity_service.replay(
        db,
        user_id,
        f"calendar-create:{couple.id}",
        request_key,
        payload.model_dump(mode="json", exclude={"event_type"}),
    )
    if previous is not None:
        event, agreement = await get_date(db, couple, user_id, previous.object_id)
        return await replay_date(db, event, agreement, user_id, previous)
    if (
        payload.recurrence is not None
        or payload.ownership == "personal"
        or payload.owner_id is not None
    ):
        raise BadRequest(
            "A date must be a single shared event", code="invalid_date_event"
        )
    if payload.card_id is not None:
        await accessible_card(
            db, couple.id, user_id, payload.card_id, for_schedule=True
        )
    partner = await activity_service.partner_id(db, couple.id, user_id)
    if partner is None:
        raise Conflict("An active partner is required", code="couple_partner_required")
    event = CalendarEvent(couple_id=couple.id, card_id=payload.card_id, keep_local=True)
    body = calendar_service._build_payload(payload, couple.timezone)
    calendar_service._set_local_payload(event, body, couple.timezone)
    if activity_service.as_utc(event.ends_at) <= utcnow():
        raise BadRequest(
            "Schedule a date that has not ended", code="invalid_date_event"
        )
    db.add(event)
    await db.flush()
    agreement = DateAgreement(event_id=event.id, author_id=user_id, partner_id=partner)
    db.add(agreement)
    if replay is not None:
        replay.object_id = event.id.hex
        db.add(replay)
    await activity_service.record(
        db,
        couple.id,
        user_id,
        partner,
        "date_created",
        "event",
        event.id.hex,
        f"date:{event.id}:1",
    )
    await queue_google(db, couple, event)
    result = await state(db, event, agreement, user_id)
    if replay is not None:
        replay.response = result.model_dump(mode="json")
    await db.commit()
    return result


async def check_google_schedule(
    db: AsyncSession,
    couple: Couple,
    event: CalendarEvent,
    agreement: DateAgreement,
) -> None:
    link = calendar_service.get_link(couple)
    if (
        not link
        or event.google_pending
        or event.exported_calendar_id != link.calendar_id
    ):
        return
    token = await google_service.get_access_token(db, link.owner_id, commit=False)
    async with GoogleCalendarClient(token) as client:
        raw = await client.get_event(
            link.calendar_id, calendar_service.google_event_id(event)
        )
    if raw.get("status") == "cancelled":
        raise NotFound("Date not found", code="date_not_found")
    changes = {field: raw[field] for field in ("start", "end")}
    latest = CalendarEvent(couple_id=couple.id)
    calendar_service._set_local_payload(
        latest, {**event.payload, **changes}, couple.timezone
    )
    if all(
        activity_service.as_utc(getattr(event, field)).replace(microsecond=0)
        == activity_service.as_utc(getattr(latest, field)).replace(microsecond=0)
        for field in ("starts_at", "ends_at")
    ):
        return
    if agreement.status in ("pending", "proposed", "confirmed"):
        calendar_service._set_local_payload(event, latest.payload, couple.timezone)
        agreement.status = "pending"
        agreement.proposal = None
        agreement.version += 1
        await db.commit()
        raise Conflict(
            "The date moved in Google Calendar. Reload it to respond.",
            code="date_version_conflict",
        )


def ensure_version(agreement: DateAgreement, version: int | None) -> None:
    if version != agreement.version:
        raise Conflict("The date has changed", code="date_version_conflict")


async def reply(
    db: AsyncSession,
    couple: Couple,
    user_id: uuid.UUID,
    event_id: str,
    payload: DateReply,
    request_key: str | None,
) -> EventRead:
    await lock_couple(db, user_id, couple.id)
    couple = await calendar_service._lock_couple(db, couple)
    event, agreement = await get_date(db, couple, user_id, event_id)
    replay, previous = await activity_service.replay(
        db,
        user_id,
        f"date-reply:{event.id}",
        request_key,
        payload.model_dump(mode="json"),
    )
    if previous is not None:
        return await replay_date(db, event, agreement, user_id, previous)
    await check_google_schedule(db, couple, event, agreement)
    ensure_version(agreement, payload.version)
    if (
        agreement.status in ("closed", "declined")
        or activity_service.as_utc(event.ends_at) <= utcnow()
    ):
        raise Conflict(
            "This date is closed for responses", code="date_transition_conflict"
        )
    action = payload.action
    if action in ("accept", "reject") and user_id != agreement.author_id:
        raise Forbidden("Only the author can resolve a proposal", code="date_forbidden")
    if action in ("confirm", "decline", "propose") and user_id != agreement.partner_id:
        raise Forbidden(
            "Only the partner can respond to the date", code="date_forbidden"
        )
    if action in ("confirm", "decline", "propose") and agreement.status != "pending":
        raise Conflict(
            "The date is not awaiting a partner response",
            code="date_transition_conflict",
        )
    if action in ("accept", "reject") and agreement.status != "proposed":
        raise Conflict(
            "There is no proposal to resolve", code="date_transition_conflict"
        )
    if action == "propose":
        proposed = EventUpdate(start=payload.start, end=payload.end)
        changes = calendar_service._build_payload(proposed, couple.timezone)
        candidate = CalendarEvent(couple_id=couple.id)
        calendar_service._set_local_payload(
            candidate,
            {**event.payload, **changes},
            couple.timezone,
        )
        if activity_service.as_utc(candidate.ends_at) <= utcnow():
            raise BadRequest(
                "Propose a date that has not ended", code="invalid_date_event"
            )
        if payload.card_id:
            await accessible_card(
                db, couple.id, user_id, payload.card_id, for_schedule=True
            )
            changes["card_id"] = str(payload.card_id)
        agreement.proposal = changes
        agreement.status = "proposed"
    elif action == "accept":
        changes = dict(agreement.proposal or {})
        card_id = changes.pop("card_id", None)
        if card_id:
            card = await accessible_card(
                db, couple.id, user_id, uuid.UUID(card_id), for_schedule=True
            )
            event.card_id = card.id
        calendar_service._set_local_payload(
            event, {**event.payload, **changes}, couple.timezone
        )
        if activity_service.as_utc(event.ends_at) <= utcnow():
            raise Conflict(
                "The proposed date has already ended", code="date_transition_conflict"
            )
        agreement.proposal = None
        agreement.status = "confirmed"
        await queue_google(db, couple, event)
    elif action == "reject":
        agreement.proposal = None
        agreement.status = "pending"
    elif action == "decline":
        agreement.status = "declined"
        await queue_google(db, couple, event)
    elif action == "confirm":
        agreement.status = "confirmed"
        await queue_google(db, couple, event)
    if payload.comment is not None:
        agreement.comment = payload.comment
    agreement.version += 1
    if replay is not None:
        replay.object_id = event.id.hex
        db.add(replay)
    recipient = (
        agreement.partner_id if user_id == agreement.author_id else agreement.author_id
    )
    await activity_service.record(
        db,
        couple.id,
        user_id,
        recipient,
        f"date_{action}",
        "event",
        event.id.hex,
        f"date:{event.id}:{agreement.version}",
    )
    result = await state(db, event, agreement, user_id)
    if replay is not None:
        replay.response = result.model_dump(mode="json")
    await db.commit()
    return result


async def edit(
    db: AsyncSession,
    couple: Couple,
    user_id: uuid.UUID,
    event: CalendarEvent,
    agreement: DateAgreement,
    payload: EventUpdate,
) -> EventRead:
    partner_edit = user_id == agreement.partner_id
    await check_google_schedule(db, couple, event, agreement)
    ensure_version(agreement, payload.version)
    if (
        agreement.status == "closed"
        or (partner_edit and agreement.status == "declined")
        or activity_service.as_utc(event.ends_at) <= utcnow()
    ):
        raise Conflict("This date cannot be edited", code="date_transition_conflict")
    if (
        "recurrence" in payload.model_fields_set
        or payload.ownership == "personal"
        or payload.owner_id
    ):
        raise BadRequest(
            "A date must be a single shared event", code="invalid_date_event"
        )
    body = calendar_service._build_payload(payload, couple.timezone)
    if not body and "card_id" not in payload.model_fields_set:
        raise BadRequest("Nothing to update", code="empty_update")
    if "card_id" in payload.model_fields_set:
        if payload.card_id:
            await accessible_card(
                db, couple.id, user_id, payload.card_id, for_schedule=True
            )
        event.card_id = payload.card_id
    calendar_service._set_local_payload(
        event, {**event.payload, **body}, couple.timezone
    )
    if partner_edit:
        if activity_service.as_utc(event.ends_at) <= utcnow():
            raise BadRequest(
                "Confirm a date that has not ended", code="invalid_date_event"
            )
        agreement.status = "confirmed"
        agreement.proposal = None
    elif (
        {"start", "end"} & body.keys()
        or "card_id" in payload.model_fields_set
        or agreement.status == "declined"
    ):
        agreement.status = "pending"
        agreement.proposal = None
    agreement.version += 1
    await activity_service.record(
        db,
        couple.id,
        user_id,
        agreement.author_id if partner_edit else agreement.partner_id,
        "date_confirm" if partner_edit else "date_updated",
        "event",
        event.id.hex,
        f"date:{event.id}:{agreement.version}",
    )
    await queue_google(db, couple, event)
    result = await state(db, event, agreement, user_id)
    await db.commit()
    return result


async def require_finished(
    db: AsyncSession,
    couple: Couple,
    user_id: uuid.UUID,
    event_id: str,
) -> CalendarEvent:
    couple = await calendar_service._lock_couple(db, couple)
    event, agreement = await get_date(db, couple, user_id, event_id)
    await check_google_schedule(db, couple, event, agreement)
    if (
        agreement.status != "confirmed"
        or activity_service.as_utc(event.ends_at) > utcnow()
    ):
        raise Conflict(
            "Wait for the confirmed date to finish", code="date_not_finished"
        )
    return event


async def complete(
    db: AsyncSession, couple: Couple, user_id: uuid.UUID, event_id: str
) -> None:
    await lock_couple(db, user_id, couple.id)
    event = await require_finished(db, couple, user_id, event_id)
    if event.card_id is None:
        raise NotFound("There is no linked card", code="wishlist_card_not_found")
    card = await accessible_card(db, couple.id, user_id, event.card_id)
    card.status = CardStatus.COMPLETED
    await db.commit()


async def memories(
    db: AsyncSession,
    couple: Couple,
    user_id: uuid.UUID,
    event_id: str,
) -> list[MemoryRead]:
    await lock_couple(db, user_id, couple.id)
    event = await require_finished(db, couple, user_id, event_id)
    rows = await db.scalars(
        select(EventMemory)
        .where(
            EventMemory.event_id == event.id,
        )
        .order_by(EventMemory.created_at, EventMemory.author_id)
    )
    return [MemoryRead.model_validate(row) for row in rows]


async def save_memory(
    db: AsyncSession,
    couple: Couple,
    user_id: uuid.UUID,
    event_id: str,
    payload: MemoryWrite,
) -> MemoryRead:
    await lock_couple(db, user_id, couple.id)
    event = await require_finished(db, couple, user_id, event_id)
    row = await db.get(EventMemory, (event.id, user_id))
    if row is None:
        row = EventMemory(event_id=event.id, author_id=user_id)
        db.add(row)
    data = payload.model_dump(mode="json")
    if data["photo_url"] and len(data["photo_url"]) > 2048:
        raise BadRequest("Photo URL is too long", code="invalid_photo_url")
    for field, value in data.items():
        setattr(row, field, value)
    await db.commit()
    return MemoryRead.model_validate(row)


async def close_for_departure(
    db: AsyncSession, couple_id: uuid.UUID, user_id: uuid.UUID
) -> None:
    await db.execute(
        update(DateAgreement)
        .where(
            DateAgreement.event_id.in_(
                select(CalendarEvent.id).where(CalendarEvent.couple_id == couple_id)
            ),
            or_(
                DateAgreement.author_id == user_id, DateAgreement.partner_id == user_id
            ),
            DateAgreement.status.in_(("pending", "proposed")),
        )
        .values(status="closed", version=DateAgreement.version + 1, proposal=None)
    )
