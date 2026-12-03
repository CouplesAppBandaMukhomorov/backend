import uuid
from datetime import date
from hashlib import sha256

from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.errors import Conflict, NotFound
from app.db.base import utcnow
from app.models.couple import Couple, CoupleMember, CoupleRole
from app.models.invitation import Invitation, InvitationStatus
from app.models.user import User
from app.schemas.calendar import CalendarLink
from app.schemas.couple import CoupleCreate, CoupleMemberRead, CoupleRead, CoupleUpdate
from app.schemas.questionnaire import (
    CoupleMemberQuestionnaire,
    CoupleQuestionnaire,
    SelfQuestionnaire,
)
from app.services import date_service, reminder_service, note_service, questionnaire_service, wishlist_service


def days_together(together_since: date | None) -> int | None:
    if together_since is None:
        return None
    return max((date.today() - together_since).days, 0)


def couple_questionnaire_version(members: list[CoupleMember]) -> str | None:
    if len(members) != 2:
        return None

    # Include the time each member joined so that rejoining also invalidates old forms.
    composition = "|".join(
        f"{member.couple_id}:{member.user_id}:{member.joined_at.isoformat()}"
        for member in sorted(members, key=lambda member: member.user_id)
    )
    return sha256(composition.encode("ascii")).hexdigest()


def to_couple_read(couple: Couple, current_user_id: uuid.UUID) -> CoupleRead:
    calendar = None
    if couple.calendar_id and couple.calendar_owner_id:
        calendar = CalendarLink(
            calendar_id=couple.calendar_id,
            summary=couple.calendar_summary,
            owner_id=couple.calendar_owner_id,
        )
    ordered_members = sorted(couple.members, key=lambda item: item.joined_at)
    members = [
        CoupleMemberRead(
            id=member.user.id,
            display_name=member.user.display_name,
            avatar_url=member.user.avatar_url,
            role=member.role,
            email=member.user.email,
            birthday=member.user.birthday,
            questionnaire=SelfQuestionnaire.model_validate(member.user.questionnaire or {}),
            couple_questionnaire=CoupleMemberQuestionnaire.model_validate(
                member.questionnaire or {}
            ),
        )
        for member in ordered_members
    ]
    membership = next(
        (member for member in ordered_members if member.user_id == current_user_id),
        None,
    )
    if membership is None:
        raise NotFound("Couple membership not found", code="couple_not_found")
    return CoupleRead(
        id=couple.id,
        title=couple.title,
        timezone=couple.timezone,
        together_since=couple.together_since,
        wedding_date=couple.wedding_date,
        questionnaire=CoupleQuestionnaire.model_validate(couple.questionnaire or {}),
        couple_questionnaire_version=couple_questionnaire_version(ordered_members),
        days_together=days_together(couple.together_since),
        created_at=couple.created_at,
        my_role=membership.role,
        members=members,
        calendar=calendar,
    )


async def load_couple(db: AsyncSession, couple_id: uuid.UUID) -> Couple:
    stmt = (
        select(Couple)
        .where(Couple.id == couple_id)
        .options(selectinload(Couple.members).selectinload(CoupleMember.user))
    )
    couple = (await db.execute(stmt)).scalar_one_or_none()
    if couple is None:
        raise NotFound("Couple not found", code="couple_not_found")
    return couple


async def get_membership(db: AsyncSession, user_id: uuid.UUID) -> CoupleMember | None:
    result = await db.execute(select(CoupleMember).where(CoupleMember.user_id == user_id))
    return result.scalar_one_or_none()


async def get_couple_members(db: AsyncSession, user_id: uuid.UUID) -> list[CoupleMember]:
    couple_id = (
        select(CoupleMember.couple_id).where(CoupleMember.user_id == user_id).scalar_subquery()
    )
    members = await db.scalars(select(CoupleMember).where(CoupleMember.couple_id == couple_id))
    return list(members)


async def lock_membership(
    db: AsyncSession, user_id: uuid.UUID, *, read_only: bool = False
) -> CoupleMember | None:
    membership = await get_membership(db, user_id)
    if membership is None:
        return None

    couple_id = membership.couple_id
    # Readers can share the lock. Leaving and accepting an invitation use the same row.
    locked_id = await db.scalar(
        select(Couple.id).where(Couple.id == couple_id).with_for_update(read=read_only)
    )
    if locked_id is None:
        return None

    return await db.scalar(
        select(CoupleMember)
        .where(
            CoupleMember.couple_id == couple_id,
            CoupleMember.user_id == user_id,
            CoupleMember.joined_at == membership.joined_at,
        )
        .execution_options(populate_existing=True)
    )


async def count_members(db: AsyncSession, couple_id: uuid.UUID) -> int:
    result = await db.execute(select(CoupleMember.user_id).where(CoupleMember.couple_id == couple_id))
    return len(result.scalars().all())


async def create_couple(db: AsyncSession, user: User, payload: CoupleCreate) -> CoupleRead:
    if await get_membership(db, user.id) is not None:
        raise Conflict("You are already in a couple", code="already_in_couple")
    couple = Couple(
        title=payload.title,
        timezone=payload.timezone,
        together_since=payload.together_since,
        wedding_date=payload.wedding_date,
    )
    db.add(couple)
    await db.flush()
    db.add(
        CoupleMember(
            couple_id=couple.id,
            user_id=user.id,
            role=CoupleRole.CREATOR.value,
        )
    )
    wishlist_service.add_shared_folders(db, couple.id)
    wishlist_service.add_member_folders(db, couple.id, user.id)
    try:
        await reminder_service.reconcile_dates(db, couple)
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise Conflict("You are already in a couple", code="already_in_couple") from exc
    return to_couple_read(await load_couple(db, couple.id), user.id)


async def update_couple(
    db: AsyncSession,
    couple: Couple,
    payload: CoupleUpdate,
    current_user_id: uuid.UUID,
) -> CoupleRead:
    membership = await lock_membership(db, current_user_id)
    if membership is None or membership.couple_id != couple.id:
        raise NotFound("Couple not found", code="couple_not_found")
    await db.refresh(couple)
    changes = payload.model_dump(exclude_unset=True)
    questionnaire = changes.pop("questionnaire", None)
    if questionnaire is not None:
        await db.refresh(couple, attribute_names=["questionnaire"], with_for_update=True)
    for field, value in changes.items():
        setattr(couple, field, value)
    if "questionnaire" in payload.model_fields_set:
        if questionnaire is None:
            couple.questionnaire = {}
        else:
            current = CoupleQuestionnaire.model_validate(couple.questionnaire or {})
            couple.questionnaire = questionnaire_service.merge_documents(
                current.model_dump(exclude_unset=True), questionnaire
            )
    if {"together_since", "wedding_date", "timezone"} & changes.keys():
        await reminder_service.reconcile_dates(db, couple)
    await db.commit()
    return to_couple_read(await load_couple(db, couple.id), current_user_id)


async def leave_couple(db: AsyncSession, user: User) -> None:
    membership = await lock_membership(db, user.id)
    if membership is None:
        raise NotFound("You are not in a couple", code="not_in_couple")

    couple_id = membership.couple_id
    await date_service.close_for_departure(db, couple_id, user.id)
    await wishlist_service.remove_member_folders(db, couple_id, user.id)
    await db.delete(membership)
    await db.flush()
    await db.execute(
        update(CoupleMember)
        .where(CoupleMember.couple_id == couple_id)
        .values(questionnaire={})
    )

    couple = await db.get(Couple, couple_id)
    if couple is not None:
        await reminder_service.reconcile_dates(db, couple)
    if couple is not None and couple.calendar_owner_id == user.id:
        couple.calendar_id = None
        couple.calendar_summary = None
        couple.calendar_owner_id = None

    reminders = (
        await db.execute(
            select(Invitation).where(
                Invitation.couple_id == couple_id,
                Invitation.status == InvitationStatus.PENDING.value,
            )
        )
    ).scalars().all()
    for invitation in reminders:
        invitation.status = InvitationStatus.CANCELLED.value
        invitation.responded_at = utcnow()

    if await count_members(db, couple_id) == 0:
        await db.execute(delete(Invitation).where(Invitation.couple_id == couple_id))
        await note_service.delete_couple_notes(db, couple_id)
        await db.execute(delete(Couple).where(Couple.id == couple_id))

    await db.commit()
