import uuid
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import case, delete, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload, selectinload

from app.core.errors import BadRequest, Forbidden, NotFound
from app.models.buildin import DateAgreement
from app.models.calendar_event import CalendarEvent
from app.models.couple import CoupleMember
from app.models.wishlist import (
    CardCurrency,
    CardPriority,
    CardReaction,
    CardStatus,
    WishlistCard,
    WishlistComment,
    WishlistFolder,
    WishlistPhoto,
    WishlistReaction,
)
from app.schemas.wishlist import (
    CardCreate,
    CardRead,
    CardUpdate,
    FolderCreate,
    FolderRead,
    FolderUpdate,
)
from app.services import activity_service, wishlist_photo_service

PERSONAL_WISHLIST = "personal_wishlist"
SHARED_PRESETS = (
    ("dates", "Свидания", True),
    ("goals", "Цели и мечты", False),
    ("travel", "Путешествия", True),
    ("places", "Заведения", True),
    ("movies", "Фильмы", True),
    ("games", "Игры", True),
)


@dataclass(frozen=True)
class WishlistAccess:
    db: AsyncSession
    couple_id: uuid.UUID
    user_id: uuid.UUID

    def visible_folder(self):
        return (WishlistFolder.couple_id == self.couple_id) & or_(
            WishlistFolder.is_private.is_(False),
            WishlistFolder.owner_id == self.user_id,
        )


async def require_photo_access(access: WishlistAccess, photo_id: uuid.UUID) -> None:
    linked_folders = select(WishlistFolder.id).where(
        or_(
            WishlistFolder.photo_id == photo_id,
            WishlistFolder.id.in_(
                select(WishlistCard.folder_id).where(WishlistCard.photo_id == photo_id)
            ),
        )
    )
    photo = await access.db.scalar(
        select(WishlistPhoto.id).where(
            WishlistPhoto.id == photo_id,
            WishlistPhoto.couple_id == access.couple_id,
            or_(
                linked_folders.where(access.visible_folder()).exists(),
                (WishlistPhoto.uploader_id == access.user_id) & ~linked_folders.exists(),
            ),
        )
    )
    if photo is None:
        raise wishlist_photo_service.photo_not_found()


async def resolve_photo_id(access: WishlistAccess, url: str | None) -> uuid.UUID | None:
    prefix = wishlist_photo_service.photo_url_prefix()
    if not url or not prefix or not url.startswith(prefix):
        return None
    try:
        photo_id = uuid.UUID(url[len(prefix):])
    except ValueError as exc:
        raise wishlist_photo_service.photo_not_found() from exc
    if url != f"{prefix}{photo_id}":
        raise wishlist_photo_service.photo_not_found()
    await require_photo_access(access, photo_id)
    return photo_id


def add_shared_folders(db: AsyncSession, couple_id: uuid.UUID) -> None:
    db.add_all(
        [
            WishlistFolder(
                couple_id=couple_id,
                preset=preset,
                title=title,
                allows_activities=activities,
            )
            for preset, title, activities in SHARED_PRESETS
        ]
    )


def add_member_folders(
    db: AsyncSession, couple_id: uuid.UUID, user_id: uuid.UUID
) -> None:
    db.add_all(
        [
            WishlistFolder(
                couple_id=couple_id,
                owner_id=user_id,
                preset=PERSONAL_WISHLIST,
                is_wishlist=True,
                allows_activities=False,
            ),
            WishlistFolder(
                couple_id=couple_id,
                owner_id=user_id,
                preset="partner_gifts",
                title="Подарки для партнёра",
                is_private=True,
                allows_activities=False,
            ),
        ]
    )


async def remove_member_folders(
    db: AsyncSession, couple_id: uuid.UUID, user_id: uuid.UUID
) -> None:
    # Only the departing member's private folders and named personal wishlist leave with them.
    await db.execute(
        delete(WishlistFolder).where(
            WishlistFolder.couple_id == couple_id,
            WishlistFolder.owner_id == user_id,
            or_(
                WishlistFolder.is_private.is_(True),
                WishlistFolder.preset == PERSONAL_WISHLIST,
            ),
        )
    )
    await db.execute(
        update(WishlistFolder)
        .where(
            WishlistFolder.couple_id == couple_id, WishlistFolder.owner_id == user_id
        )
        .values(owner_id=None)
    )
    # A new partner must not inherit reservations made by the former partner.
    await db.execute(
        update(WishlistCard)
        .where(
            WishlistCard.folder_id.in_(
                select(WishlistFolder.id).where(WishlistFolder.couple_id == couple_id)
            ),
            WishlistCard.status == CardStatus.PLANNED,
        )
        .values(status=CardStatus.ACTIVE)
    )


def folder_read(folder: WishlistFolder) -> FolderRead:
    title = folder.title
    if title is None:
        title = f"Вишлист {folder.owner.display_name}"[:50]
    return FolderRead(
        id=folder.id,
        title=title,
        photo_url=folder.photo_url,
        owner_id=folder.owner_id,
        preset=folder.preset,
        is_private=folder.is_private,
        is_wishlist=folder.is_wishlist,
        allows_activities=folder.allows_activities,
    )


async def list_folders(access: WishlistAccess) -> list[FolderRead]:
    folders = await access.db.scalars(
        select(WishlistFolder)
        .where(access.visible_folder())
        .options(joinedload(WishlistFolder.owner))
        .order_by(WishlistFolder.created_at, WishlistFolder.id)
    )
    return [folder_read(folder) for folder in folders]


async def load_folder(access: WishlistAccess, folder_id: uuid.UUID) -> WishlistFolder:
    folder = await access.db.scalar(
        select(WishlistFolder)
        .where(access.visible_folder(), WishlistFolder.id == folder_id)
        .options(joinedload(WishlistFolder.owner))
    )
    if folder is None:
        raise NotFound("Folder not found", code="wishlist_folder_not_found")
    return folder


def require_folder_owner(access: WishlistAccess, folder: WishlistFolder) -> None:
    if folder.owner_id not in (None, access.user_id):
        raise Forbidden(
            "Only the folder owner can change it", code="wishlist_forbidden"
        )


async def create_folder(access: WishlistAccess, payload: FolderCreate) -> FolderRead:
    fields = payload.model_dump()
    if payload.is_wishlist:
        fields["allows_activities"] = False
    folder = WishlistFolder(
        couple_id=access.couple_id,
        owner_id=access.user_id,
        photo_id=await resolve_photo_id(access, payload.photo_url),
        **fields,
    )
    access.db.add(folder)
    await access.db.commit()
    return folder_read(folder)


async def update_folder(
    access: WishlistAccess, folder_id: uuid.UUID, payload: FolderUpdate
) -> FolderRead:
    folder = await load_folder(access, folder_id)
    require_folder_owner(access, folder)
    changes = payload.model_dump(exclude_unset=True)
    require_changes(changes)
    if changes.get("is_private") and folder.owner_id is None:
        changes["owner_id"] = access.user_id
    if changes.get("is_wishlist", folder.is_wishlist):
        changes["allows_activities"] = False
    if "photo_url" in changes:
        changes["photo_id"] = await resolve_photo_id(access, payload.photo_url)
    for field, value in changes.items():
        setattr(folder, field, value)
    if not folder.allows_activities:
        await access.db.execute(
            update(WishlistCard)
            .where(
                WishlistCard.folder_id == folder.id, WishlistCard.is_activity.is_(True)
            )
            .values(is_activity=False)
        )
    if not folder.is_wishlist or folder.is_private:
        await access.db.execute(
            update(WishlistCard)
            .where(
                WishlistCard.folder_id == folder.id,
                WishlistCard.status == CardStatus.PLANNED,
            )
            .values(status=CardStatus.ACTIVE)
        )
    await access.db.commit()
    return folder_read(folder)


async def delete_folder(access: WishlistAccess, folder_id: uuid.UUID) -> None:
    folder = await load_folder(access, folder_id)
    require_folder_owner(access, folder)
    await access.db.delete(folder)
    await access.db.commit()


def card_query(access: WishlistAccess):
    # Use the same viewer-specific status for responses and filters.
    visible_status = case(
        (
            (WishlistCard.status == CardStatus.PLANNED)
            & (WishlistCard.author_id == access.user_id),
            CardStatus.ACTIVE,
        ),
        else_=WishlistCard.status,
    )
    query = (
        select(WishlistCard, visible_status)
        .join(WishlistFolder, WishlistFolder.id == WishlistCard.folder_id)
        .where(access.visible_folder())
        .options(joinedload(WishlistCard.author), selectinload(WishlistCard.reactions))
    )
    return query, visible_status


async def list_cards(
    access: WishlistAccess,
    *,
    folder_id: uuid.UUID | None,
    search: str | None,
    status: CardStatus | None,
    priority: CardPriority | None,
    archived: bool | None,
    limit: int,
    offset: int,
    is_activity: bool | None = None,
) -> list[CardRead]:
    query, visible_status = card_query(access)
    if is_activity is not None:
        query = query.where(WishlistCard.is_activity.is_(is_activity))
    if folder_id is not None:
        await load_folder(access, folder_id)
        query = query.where(WishlistCard.folder_id == folder_id)
    if search:
        query = query.where(
            or_(
                WishlistCard.title.icontains(search, autoescape=True),
                WishlistCard.description.icontains(search, autoescape=True),
            )
        )
    if status is not None:
        query = query.where(visible_status == status)
    if archived is not None:
        completed = visible_status == CardStatus.COMPLETED
        query = query.where(completed if archived else ~completed)
    if status is None and archived is None:
        query = query.where(visible_status != CardStatus.COMPLETED)
    if priority is not None:
        query = query.where(WishlistCard.priority == priority)
    results = await access.db.execute(
        query.order_by(WishlistCard.created_at.desc(), WishlistCard.id.desc())
        .limit(limit)
        .offset(offset)
    )
    cards = [card_read(card, status) for card, status in results]
    await attach_events(access, cards)
    return cards


def card_read(card: WishlistCard, visible_status: str) -> CardRead:
    return CardRead.model_validate(card).model_copy(
        update={"status": CardStatus(visible_status)}
    )


async def load_card(
    access: WishlistAccess, card_id: uuid.UUID
) -> tuple[WishlistCard, str]:
    query, _ = card_query(access)
    result = (
        await access.db.execute(query.where(WishlistCard.id == card_id))
    ).one_or_none()
    if result is None:
        raise NotFound("Card not found", code="wishlist_card_not_found")
    card, visible_status = result
    return card, visible_status


async def attach_events(access: WishlistAccess, cards: list[CardRead]) -> None:
    if not cards:
        return
    by_id = {card.id: card for card in cards}
    rows = await access.db.execute(
        select(CalendarEvent.id, CalendarEvent.card_id)
        .join(DateAgreement, DateAgreement.event_id == CalendarEvent.id)
        .where(
            CalendarEvent.couple_id == access.couple_id, CalendarEvent.card_id.in_(by_id),
            CalendarEvent.payload.is_not(None),
            or_(DateAgreement.author_id == access.user_id, DateAgreement.partner_id == access.user_id),
        ).order_by(CalendarEvent.starts_at, CalendarEvent.id)
    )
    for event_id, card_id in rows:
        by_id[card_id].event_ids.append(event_id.hex)


async def read_card(access: WishlistAccess, card_id: uuid.UUID) -> CardRead:
    card, visible_status = await load_card(access, card_id)
    result = card_read(card, visible_status)
    await attach_events(access, [result])
    return result


def require_changes(changes: dict) -> None:
    if not changes:
        raise BadRequest("Nothing to update", code="empty_update")


def require_can_add(access: WishlistAccess, folder: WishlistFolder) -> None:
    if folder.preset == PERSONAL_WISHLIST:
        require_folder_owner(access, folder)


def validate_card_fields(
    folder: WishlistFolder,
    is_activity: bool | None,
    price_min: Decimal | None,
    price_max: Decimal | None,
) -> None:
    if is_activity and not folder.allows_activities:
        raise BadRequest(
            "Activities are disabled in this folder", code="wishlist_activity_disabled"
        )
    if price_max is not None and (price_min is None or price_max < price_min):
        raise BadRequest("Invalid price range", code="wishlist_invalid_price")


async def create_card(
    access: WishlistAccess, payload: CardCreate, key: str | None = None
) -> CardRead:
    activity_provided = "is_activity" in payload.model_fields_set
    replay_payload = payload.model_dump(mode="json")
    legacy_payload = None
    if payload.currency == CardCurrency.RUB:
        legacy_payload = replay_payload.copy()
        legacy_payload.pop("currency")
    if not activity_provided:
        replay_payload.pop("is_activity")
    replay, previous = await activity_service.replay(
        access.db, access.user_id, f"card-create:{access.couple_id}", key, replay_payload,
        legacy_payload=legacy_payload,
    )
    if previous is not None:
        return await read_card(access, uuid.UUID(previous.object_id))
    folder = await load_folder(access, payload.folder_id)
    require_can_add(access, folder)
    fields = payload.model_dump(exclude={"is_activity"})
    activity = payload.is_activity if activity_provided else folder.allows_activities
    validate_card_fields(folder, activity, payload.price_min, payload.price_max)
    card = WishlistCard(
        author_id=access.user_id,
        is_activity=activity,
        photo_id=await resolve_photo_id(access, payload.photo_url),
        **fields,
    )
    access.db.add(card)
    await access.db.flush()
    if replay is not None:
        replay.object_id = str(card.id)
        access.db.add(replay)
    if not folder.is_private:
        partner = await activity_service.partner_id(access.db, access.couple_id, access.user_id)
        await activity_service.record(
            access.db, access.couple_id, access.user_id, partner,
            "idea_created", "card", str(card.id), f"idea:{card.id}",
        )
    result = await read_card(access, card.id)
    await access.db.commit()
    return result


def apply_status(
    card: WishlistCard,
    requested: CardStatus | None,
    folder: WishlistFolder,
    is_author: bool,
) -> None:
    if requested == CardStatus.PLANNED:
        if is_author or not folder.is_wishlist or folder.is_private:
            raise Forbidden(
                "Only the partner can plan a shared wishlist card",
                code="wishlist_forbidden",
            )
    if (
        is_author
        and card.status == CardStatus.PLANNED
        and requested == CardStatus.ACTIVE
        and folder.is_wishlist
        and not folder.is_private
    ):
        return
    if requested is not None:
        card.status = requested
    elif card.status == CardStatus.PLANNED and (
        not folder.is_wishlist or folder.is_private
    ):
        card.status = CardStatus.ACTIVE


async def can_manage_card(access: WishlistAccess, card: WishlistCard) -> bool:
    if card.author_id == access.user_id:
        return True
    author_is_member = await access.db.scalar(
        select(CoupleMember.user_id).where(
            CoupleMember.couple_id == access.couple_id,
            CoupleMember.user_id == card.author_id,
        )
    )
    return author_is_member is None


async def update_card(
    access: WishlistAccess, card_id: uuid.UUID, payload: CardUpdate
) -> CardRead:
    card, _ = await load_card(access, card_id)
    changes = payload.model_dump(exclude_unset=True)
    require_changes(changes)
    requested_status = changes.pop("status", None)
    is_author = card.author_id == access.user_id
    if changes and not await can_manage_card(access, card):
        raise Forbidden("You cannot edit this card", code="wishlist_forbidden")

    destination_id = changes.get("folder_id", card.folder_id)
    folder = await load_folder(access, destination_id)
    if destination_id != card.folder_id:
        require_can_add(access, folder)
        if not folder.allows_activities and card.is_activity is True:
            changes.setdefault("is_activity", False)
    validate_card_fields(
        folder,
        changes.get("is_activity", card.is_activity),
        changes.get("price_min", card.price_min),
        changes.get("price_max", card.price_max),
    )
    if "photo_url" in changes:
        changes["photo_id"] = await resolve_photo_id(access, payload.photo_url)
    apply_status(card, requested_status, folder, is_author)
    for field, value in changes.items():
        setattr(card, field, value)
    result = await read_card(access, card.id)
    await access.db.commit()
    return result


async def delete_card(access: WishlistAccess, card_id: uuid.UUID) -> None:
    card, _ = await load_card(access, card_id)
    if card.author_id != access.user_id:
        folder = await load_folder(access, card.folder_id)
        if folder.owner_id != access.user_id and not await can_manage_card(
            access, card
        ):
            raise Forbidden("You cannot delete this card", code="wishlist_forbidden")
    # Use a direct delete so the database cascades to the loaded reactions and comments.
    await access.db.execute(delete(WishlistCard).where(WishlistCard.id == card.id))
    await access.db.commit()


async def list_comments(
    access: WishlistAccess, card_id: uuid.UUID, limit: int, offset: int
) -> list[WishlistComment]:
    await load_card(access, card_id)
    comments = await access.db.scalars(
        select(WishlistComment)
        .where(WishlistComment.card_id == card_id)
        .options(joinedload(WishlistComment.author))
        .order_by(WishlistComment.created_at, WishlistComment.id)
        .limit(limit)
        .offset(offset)
    )
    return list(comments)


async def create_comment(
    access: WishlistAccess, card_id: uuid.UUID, text: str
) -> WishlistComment:
    await load_card(access, card_id)
    comment = WishlistComment(card_id=card_id, author_id=access.user_id, text=text)
    access.db.add(comment)
    await access.db.flush()
    result = await load_comment(access, card_id, comment.id)
    await access.db.commit()
    return result


async def load_comment(
    access: WishlistAccess, card_id: uuid.UUID, comment_id: uuid.UUID
) -> WishlistComment:
    await load_card(access, card_id)
    comment = await access.db.scalar(
        select(WishlistComment)
        .where(WishlistComment.card_id == card_id, WishlistComment.id == comment_id)
        .options(joinedload(WishlistComment.author))
    )
    if comment is None:
        raise NotFound("Comment not found", code="wishlist_comment_not_found")
    if comment.author_id != access.user_id:
        raise Forbidden(
            "Only the comment author can change it", code="wishlist_forbidden"
        )
    return comment


async def update_comment(
    access: WishlistAccess, card_id: uuid.UUID, comment_id: uuid.UUID, text: str
) -> WishlistComment:
    comment = await load_comment(access, card_id, comment_id)
    comment.text = text
    await access.db.commit()
    return comment


async def delete_comment(
    access: WishlistAccess, card_id: uuid.UUID, comment_id: uuid.UUID
) -> None:
    comment = await load_comment(access, card_id, comment_id)
    await access.db.delete(comment)
    await access.db.commit()


async def set_reaction(
    access: WishlistAccess, card_id: uuid.UUID, reaction: CardReaction
) -> WishlistReaction:
    await load_card(access, card_id)
    existing = await access.db.get(WishlistReaction, (card_id, access.user_id))
    if existing is None:
        existing = WishlistReaction(
            card_id=card_id, user_id=access.user_id, reaction=reaction
        )
        access.db.add(existing)
    else:
        existing.reaction = reaction
    await access.db.commit()
    return existing


async def delete_reaction(access: WishlistAccess, card_id: uuid.UUID) -> None:
    await load_card(access, card_id)
    await access.db.execute(
        delete(WishlistReaction).where(
            WishlistReaction.card_id == card_id,
            WishlistReaction.user_id == access.user_id,
        )
    )
    await access.db.commit()
