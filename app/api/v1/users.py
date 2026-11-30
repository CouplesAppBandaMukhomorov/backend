from typing import Annotated

from fastapi import APIRouter, Body, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.api.openapi import error_response
from app.db.session import get_db
from app.models.user import User
from app.schemas.user import PasswordChangeRequest, UserRead, UserUpdate
from app.services import auth_service, questionnaire_service

router = APIRouter(prefix="/users", tags=["users"])


@router.get(
    "/me",
    response_model=UserRead,
    summary="Получить свой профиль",
    description=(
        "Данные аккаунта: email, имя, аватар, дата рождения, анкета о себе и личные ответы "
        "на вопросы анкеты пары. Пары и календаря здесь нет — для этого используйте "
        "`GET /couples/me`."
    ),
)
async def read_me(user: User = Depends(get_current_user)) -> UserRead:
    return UserRead.model_validate(user)


@router.patch(
    "/me",
    response_model=UserRead,
    summary="Обновить свой профиль",
    description=(
        "Меняет только переданные поля: чего нет в теле, то не изменится.\n\n"
        "`display_name` — обязательное поле, `null` в нём вернёт `422`. "
        "`avatar_url` и `birthday` можно очистить, передав `null`.\n\n"
        "Анкеты обновляются частично: `questionnaire` и `couple_questionnaire` меняют только "
        "переданные поля, а `null` очищает соответствующую анкету целиком."
    ),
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
                        "couple_questionnaire": {
                            "first_impression": "Показался очень спокойным",
                            "my_ideal_evening": "Ужин дома и настольные игры",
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
    for field, value in changes.items():
        setattr(user, field, value)
    if "questionnaire" in payload.model_fields_set:
        user.questionnaire = (
            {}
            if questionnaire is None
            else questionnaire_service.merge_documents(user.questionnaire, questionnaire)
        )
    if "couple_questionnaire" in payload.model_fields_set:
        user.couple_questionnaire = (
            {}
            if couple_questionnaire is None
            else questionnaire_service.merge_documents(
                user.couple_questionnaire, couple_questionnaire
            )
        )
    await db.commit()
    await db.refresh(user)
    return UserRead.model_validate(user)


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
