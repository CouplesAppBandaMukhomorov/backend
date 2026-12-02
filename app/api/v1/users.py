from typing import Annotated

from fastapi import APIRouter, Body, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.api.openapi import error_response
from app.core.errors import Conflict
from app.db.session import get_db
from app.models.couple import CoupleMember
from app.models.user import User
from app.schemas.questionnaire import CoupleMemberQuestionnaire
from app.schemas.user import (
    COUPLE_QUESTIONNAIRE_VERSION_EXAMPLE,
    PasswordChangeRequest,
    UserRead,
    UserUpdate,
)
from app.services import auth_service, couple_service, questionnaire_service

router = APIRouter(prefix="/users", tags=["users"])


def to_user_read(user: User, members: list[CoupleMember]) -> UserRead:
    profile = UserRead.model_validate(user)
    membership = next((member for member in members if member.user_id == user.id), None)
    if membership is not None:
        profile.couple_questionnaire = CoupleMemberQuestionnaire.model_validate(
            membership.questionnaire
        )
    profile.couple_questionnaire_version = couple_service.couple_questionnaire_version(members)
    return profile


@router.get(
    "/me",
    response_model=UserRead,
    summary="Получить свой профиль",
    description=(
        "Данные аккаунта: email, имя, аватар, дата рождения, анкета о себе и личные ответы "
        "на вопросы текущей пары и версия её состава. В `legacy_couple_questionnaire` "
        "доступны ваши старые ответы из профиля. Информацию о паре и календаре возвращает "
        "`GET /couples/me`."
    ),
)
async def read_me(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> UserRead:
    return to_user_read(user, await couple_service.get_couple_members(db, user.id))


@router.patch(
    "/me",
    response_model=UserRead,
    summary="Обновить свой профиль",
    description=(
        "Меняет только переданные поля: чего нет в теле, то не изменится.\n\n"
        "`display_name` — обязательное поле, `null` в нём вернёт `422`. "
        "`avatar_url` и `birthday` можно очистить, передав `null`.\n\n"
        "В `questionnaire` и `couple_questionnaire` передайте нужные поля внутри разделов. "
        "`null` вместо анкеты очищает её целиком. Для изменения или очистки "
        "`couple_questionnaire` обязательно передайте `couple_questionnaire_version`, "
        "полученную при открытии формы."
    ),
    responses={
        409: error_response(
            "Партнёр отсутствует (`couple_partner_required`) или состав пары изменился "
            "(`couple_questionnaire_version_mismatch`)."
        ),
    },
)
async def update_me(
    payload: Annotated[
        UserUpdate,
        Body(
            openapi_examples={
                "rename": {
                    "summary": "Сменить имя и указать дату рождения",
                    "value": {"display_name": "Ann Cooper", "birthday": "1997-05-12"},
                },
                "questionnaire": {
                    "summary": "Заполнить часть анкеты о себе",
                    "value": {
                        "questionnaire": {
                            "taste_and_preferences": {"favorite_food": "Паста"},
                            "custom_questions": [
                                {
                                    "question": "Какой фильм мы пересматриваем каждый год?",
                                    "answer": "«Амели»",
                                }
                            ],
                        }
                    },
                },
                "couple_questionnaire": {
                    "summary": "Ответить на вопросы анкеты пары",
                    "value": {
                        "couple_questionnaire_version": COUPLE_QUESTIONNAIRE_VERSION_EXAMPLE,
                        "couple_questionnaire": {
                            "meeting_and_history": {
                                "first_impression": "Показался очень спокойным.\nМного улыбался.",
                            },
                            "romance_and_intimacy": {
                                "my_ideal_evening": "Ужин дома и настольные игры",
                            },
                        }
                    },
                },
                "clear_avatar": {"summary": "Убрать аватар", "value": {"avatar_url": None}},
            }
        ),
    ],
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> UserRead:
    changes = payload.model_dump(exclude_unset=True)
    questionnaire = changes.pop("questionnaire", None)
    couple_questionnaire = changes.pop("couple_questionnaire", None)
    submitted_version = changes.pop("couple_questionnaire_version", None)
    if "couple_questionnaire" in payload.model_fields_set:
        membership = await couple_service.lock_membership(db, user.id)
        if membership is None:
            raise Conflict("Join a couple with a partner first", code="couple_partner_required")
        members = await couple_service.get_couple_members(db, user.id)
        current_version = couple_service.couple_questionnaire_version(members)
        if current_version is None:
            raise Conflict("Join a couple with a partner first", code="couple_partner_required")
        if submitted_version != current_version:
            raise Conflict(
                "The couple changed after the questionnaire was opened",
                code="couple_questionnaire_version_mismatch",
            )
        if couple_questionnaire is None:
            membership.questionnaire = {}
        else:
            current = CoupleMemberQuestionnaire.model_validate(membership.questionnaire)
            membership.questionnaire = questionnaire_service.merge_documents(
                current.model_dump(exclude_unset=True), couple_questionnaire
            )
    else:
        members = await couple_service.get_couple_members(db, user.id)
    for field, value in changes.items():
        setattr(user, field, value)
    if "questionnaire" in payload.model_fields_set:
        user.questionnaire = (
            {}
            if questionnaire is None
            else questionnaire_service.merge_documents(user.questionnaire, questionnaire)
        )
    await db.commit()
    await db.refresh(user)
    return to_user_read(user, members)


@router.patch(
    "/me/password",
    status_code=204,
    summary="Сменить пароль своего аккаунта",
    description="Проверяет текущий пароль и сохраняет новый пароль длиной от 8 до 128 символов.",
    responses={400: error_response("Неверный или отсутствующий пароль. Код `invalid_current_password`.")},
)
async def change_my_password(
    payload: Annotated[
        PasswordChangeRequest,
        Body(openapi_examples={
            "basic": {"value": {"current_password": "old-pass", "new_password": "new-pass"}},
        }),
    ],
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> None:
    await auth_service.change_password(db, user, payload.current_password, payload.new_password)
