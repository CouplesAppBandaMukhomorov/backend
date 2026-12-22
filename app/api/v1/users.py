import uuid
from typing import Annotated

from fastapi import APIRouter, Body, Depends, File, Path, Request, Response, UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.api.openapi import AVATAR_READ_RESPONSES, AVATAR_STORAGE_ERRORS, error_response
from app.core.errors import BadRequest, Conflict
from app.db.session import get_db
from app.models.couple import Couple, CoupleMember
from app.models.user import User
from app.schemas.buildin import EmailChangeConfirm, EmailChangeRequest
from app.schemas.questionnaire import CoupleMemberQuestionnaire
from app.schemas.user import (
    COUPLE_QUESTIONNAIRE_VERSION_EXAMPLE,
    AvatarRead,
    PasswordChangeRequest,
    UserRead,
    UserUpdate,
)
from app.services import (
    auth_service,
    avatar_service,
    couple_service,
    email_service,
    image_service,
    questionnaire_service,
    reminder_service,
)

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


@router.post(
    "/me/avatar",
    status_code=201,
    summary="Загрузить аватар профиля",
    description="Устанавливает аватар текущего пользователя и возвращает ссылку на него.",
    responses={
        400: error_response("Неверный файл или формат. Код `avatar_invalid`."),
        413: error_response("Файл больше 5 МиБ. Код `avatar_too_large`."),
        500: error_response("Не удалось обновить профиль. Код `avatar_save_failed`."),
        **AVATAR_STORAGE_ERRORS,
    },
)
async def upload_my_avatar(
    request: Request,
    file: Annotated[
        UploadFile, File(description="Одно статическое фото JPEG, PNG или WebP до 5 МиБ и 16 мегапикселей.")
    ],
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> AvatarRead:
    if len((await request.form()).multi_items()) != 1:
        raise BadRequest("Expected one image in the file field", code="avatar_invalid")
    data = await file.read(image_service.MAX_UPLOAD_BYTES + 1)
    return AvatarRead(avatar_url=await avatar_service.save_avatar(db, user.id, data))


@router.get(
    "/{user_id}/avatar/{avatar_id}",
    summary="Получить аватар пользователя",
    description="Актуальный загруженный аватар доступен владельцу и его текущему партнёру.",
    response_class=Response,
    responses=AVATAR_READ_RESPONSES,
)
async def get_avatar(
    user_id: Annotated[
        uuid.UUID,
        Path(description="ID владельца аватара.", examples=["e9d4fbcc-a250-4b76-a2fc-4dd5fd442fde"]),
    ],
    avatar_id: Annotated[
        uuid.UUID,
        Path(description="ID загруженного аватара.", examples=["f0c1a3f2-6f1e-4b6e-9d5a-2c9a1b7e4d31"]),
    ],
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Response:
    if user_id != user.id:
        members = await couple_service.get_couple_members(db, user.id)
        if all(member.user_id != user_id for member in members):
            raise image_service.image_not_found("avatar")
    owner = await db.get(User, user_id, populate_existing=True)
    if owner is None or owner.avatar_object_id != avatar_id:
        raise image_service.image_not_found("avatar")
    content = await avatar_service.read_avatar(db, user_id, avatar_id)
    return Response(content, media_type=image_service.MEDIA_TYPE, headers=image_service.RESPONSE_HEADERS)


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
    await db.refresh(user, with_for_update=True)
    changes = payload.model_dump(exclude_unset=True)
    previous_avatar_id = None
    if "avatar_url" in changes and changes["avatar_url"] != user.avatar_url:
        previous_avatar_id = user.avatar_object_id
        user.avatar_object_id = None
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
    date_membership = None
    if {"birthday", "display_name"} & changes.keys():
        date_membership = await couple_service.lock_membership(db, user.id)
    for field, value in changes.items():
        setattr(user, field, value)
    if "questionnaire" in payload.model_fields_set:
        user.questionnaire = (
            {}
            if questionnaire is None
            else questionnaire_service.merge_documents(user.questionnaire, questionnaire)
        )
    if date_membership is not None:
        couple = await db.get(Couple, date_membership.couple_id)
        await reminder_service.reconcile_dates(db, couple)
    await db.commit()
    await avatar_service.discard_avatar(user.id, previous_avatar_id)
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


@router.post(
    "/me/email/change", status_code=202,
    summary="Запросить смену email",
    description="Проверяет пароль или Google-идентичность и отправляет одноразовый токен на новый адрес.",
    responses={
        400: error_response("Неверные данные для подтверждения личности."),
        403: error_response("Использован другой Google-аккаунт. Код: `google_identity_mismatch`."),
        409: error_response("Адрес занят. Код: `email_already_registered`."),
        500: error_response("SMTP не настроен. Код: `email_delivery_unavailable`."),
    },
)
async def request_email_change(
    payload: Annotated[EmailChangeRequest, Body(openapi_examples={
        "password": {"value": {"email": "new@example.com", "current_password": "current-password"}},
    })],
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> None:
    await email_service.request_change(db, user, payload)


@router.post(
    "/me/email/confirm", status_code=204,
    summary="Подтвердить новый email",
    description="Подтверждает новый адрес токеном из письма. Идентификатор профиля и Google-привязка сохраняются.",
    responses={
        400: error_response("Токен недействителен или просрочен. Код: `invalid_email_confirmation`."),
        409: error_response("Адрес уже занят. Код: `email_already_registered`."),
    },
)
async def confirm_email_change(
    payload: Annotated[EmailChangeConfirm, Body(openapi_examples={
        "token": {"value": {"token": "S8xCpV3WN0NDtOoh8C5wGlL7oPnY5bV_k9jpZ0Qnf0Y"}},
    })],
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> None:
    await email_service.confirm_change(db, user, payload.token)
