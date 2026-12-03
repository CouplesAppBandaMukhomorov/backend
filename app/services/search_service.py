from datetime import timedelta

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ApiError
from app.db.base import utcnow
from app.models.buildin import DateAgreement
from app.models.calendar_event import CalendarEvent
from app.models.couple import Couple
from app.models.note import Note
from app.schemas.buildin import SearchHit
from app.services import calendar_service, wishlist_service


async def search(
    db: AsyncSession,
    couple: Couple,
    access: wishlist_service.WishlistAccess,
    query: str,
    limit: int,
) -> list[SearchHit]:
    cards = await wishlist_service.list_cards(
        access,
        folder_id=None,
        search=query,
        status=None,
        priority=None,
        archived=False,
        limit=limit,
        offset=0,
    )
    notes = await db.scalars(
        select(Note)
        .where(
            Note.couple_id == couple.id,
            or_(
                Note.title.icontains(query, autoescape=True),
                Note.content.icontains(query, autoescape=True),
            ),
        )
        .order_by(Note.updated_at.desc(), Note.id.desc())
        .limit(limit)
    )
    hits = [SearchHit(type="card", id=str(card.id), title=card.title) for card in cards]
    hits.extend(
        SearchHit(type="note", id=str(note.id), title=note.title or note.content[:80])
        for note in notes
    )

    events = await db.scalars(
        select(CalendarEvent)
        .outerjoin(DateAgreement)
        .where(
            CalendarEvent.couple_id == couple.id,
            CalendarEvent.payload.is_not(None),
            or_(
                DateAgreement.event_id.is_(None),
                DateAgreement.author_id == access.user_id,
                DateAgreement.partner_id == access.user_id,
            ),
            or_(
                CalendarEvent.payload["summary"]
                .as_string()
                .icontains(query, autoescape=True),
                CalendarEvent.payload["description"]
                .as_string()
                .icontains(query, autoescape=True),
                CalendarEvent.payload["location"]
                .as_string()
                .icontains(query, autoescape=True),
            ),
        )
        .order_by(CalendarEvent.starts_at.desc(), CalendarEvent.id.desc())
        .limit(limit)
    )
    remote_results: dict[str, str] = {}
    link = calendar_service.get_link(couple)
    if link is not None:
        now = utcnow()
        remote = await calendar_service.list_events(
            db,
            couple,
            now - timedelta(days=366),
            now + timedelta(days=366),
            access.user_id,
            search=query,
        )
        for event in remote:
            remote_results[event.recurring_event_id or event.id] = event.summary or ""
    results: dict[str, str] = {}
    folded = query.casefold()
    for event in events:
        event_id = event.id.hex
        if event_id in remote_results:
            results[event_id] = remote_results[event_id]
            continue
        if (
            link is None
            or event.google_pending
            or event.exported_calendar_id != link.calendar_id
        ):
            results[event_id] = event.payload.get("summary", "")
            continue
        try:
            current = await calendar_service.get_event(
                db, couple, event_id, access.user_id
            )
        except ApiError as exc:
            if exc.status_code != 404:
                raise
            continue
        if any(
            folded in (value or "").casefold()
            for value in (current.summary, current.description, current.location)
        ):
            results[event_id] = current.summary or ""
    results.update(remote_results)
    hits.extend(
        SearchHit(type="event", id=event_id, title=title)
        for event_id, title in list(results.items())[:limit]
    )
    return hits
