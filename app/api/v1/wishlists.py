import uuid
from typing import Annotated

from fastapi import APIRouter, Body, Depends, Path, Query, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_couple, get_current_user
from app.api.v1.calendar import RequestKey
from app.api.openapi import error_response
from app.core.errors import NotFound
from app.db.session import get_db
from app.models.couple import Couple
from app.models.user import User
from app.models.wishlist import CardPriority, CardStatus
from app.schemas.calendar import EventCreate, EventRead
from app.schemas.wishlist import (
    CardCreate,
    CardRead,
    CardUpdate,
    CommentInput,
    CommentRead,
    FolderCreate,
    FolderRead,
    FolderUpdate,
    ReactionInput,
    ReactionRead,
)
from app.services import couple_service, date_service, wishlist_service
from app.services.wishlist_service import WishlistAccess

router = APIRouter(prefix="/couple/wishlists", tags=["wishlists"])

FOLDER_NOT_FOUND = error_response(
    "Пара или папка недоступна. Коды: `couple_not_found`, `wishlist_folder_not_found`."
)
CARD_NOT_FOUND = error_response(
    "Пара, папка или карточка недоступна. "
    "Коды: `couple_not_found`, `wishlist_folder_not_found`, `wishlist_card_not_found`."
)
COMMENT_NOT_FOUND = error_response(
    "Пара, карточка или комментарий недоступны. "
    "Коды: `couple_not_found`, `wishlist_card_not_found`, `wishlist_comment_not_found`."
)
FORBIDDEN = error_response(
    "Текущему пользователю недоступно это изменение. Код: `wishlist_forbidden`."
)
INVALID_CARD = error_response(
    "Пустое обновление, недопустимая активность или диапазон цен. "
    "Коды: `empty_update`, `wishlist_activity_disabled`, `wishlist_invalid_price`."
)
EXAMPLE_ID = "f0c1a3f2-6f1e-4b6e-9d5a-2c9a1b7e4d31"
Limit = Annotated[
    int,
    Query(
        ge=1,
        le=100,
        description="Максимальное число записей на странице.",
        examples=[20],
    ),
]
Offset = Annotated[
    int,
    Query(
        ge=0,
        description="Сколько записей пропустить перед началом страницы.",
        examples=[0],
    ),
]


FolderId = Annotated[
    uuid.UUID, Path(description="Идентификатор папки Копилки.", examples=[EXAMPLE_ID])
]
CardId = Annotated[
    uuid.UUID,
    Path(description="Идентификатор карточки Копилки.", examples=[EXAMPLE_ID]),
]
CommentId = Annotated[
    uuid.UUID,
    Path(description="Идентификатор комментария к карточке.", examples=[EXAMPLE_ID]),
]
FolderCreateBody = Annotated[
    FolderCreate,
    Body(
        openapi_examples={
            "wishlist": {"value": {"title": "Подарки", "is_wishlist": True}}
        }
    ),
]
FolderUpdateBody = Annotated[
    FolderUpdate,
    Body(openapi_examples={"rename": {"value": {"title": "Идеи для подарков"}}}),
]
CardCreateBody = Annotated[
    CardCreate,
    Body(
        openapi_examples={
            "gift": {
                "value": {
                    "folder_id": EXAMPLE_ID,
                    "title": "Настольная игра",
                    "price_min": "2500.00",
                    "priority": "high",
                }
            }
        }
    ),
]
CardUpdateBody = Annotated[
    CardUpdate,
    Body(openapi_examples={"complete": {"value": {"status": "completed"}}}),
]
CommentBody = Annotated[
    CommentInput,
    Body(openapi_examples={"comment": {"value": {"text": "Отличная идея!"}}}),
]
ReactionBody = Annotated[
    ReactionInput,
    Body(openapi_examples={"reaction": {"value": {"reaction": "want"}}}),
]


async def get_wishlist_access(
    db: AsyncSession, user_id: uuid.UUID, *, read_only: bool = False
) -> WishlistAccess:
    membership = await couple_service.lock_membership(db, user_id, read_only=read_only)
    if membership is None:
        raise NotFound("You are not in a couple yet", code="couple_not_found")
    return WishlistAccess(db, membership.couple_id, membership.user_id)


async def get_read_access(
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> WishlistAccess:
    return await get_wishlist_access(db, user.id, read_only=True)


async def get_write_access(
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> WishlistAccess:
    return await get_wishlist_access(db, user.id)


ReadAccess = Annotated[WishlistAccess, Depends(get_read_access)]
WriteAccess = Annotated[WishlistAccess, Depends(get_write_access)]


@router.get(
    "/folders",
    summary="Список папок Копилки",
    description="Возвращает преднастроенные и созданные пользователями папки, доступные текущему участнику.",
    responses={
        404: error_response("Пользователь не состоит в паре. Код: `couple_not_found`.")
    },
)
async def list_folders(access: ReadAccess) -> list[FolderRead]:
    return await wishlist_service.list_folders(access)


@router.post(
    "/folders",
    status_code=201,
    summary="Создать папку Копилки",
    description="Создаёт общую или приватную папку. Для вишлиста флаг активности всегда выключен.",
    responses={
        404: error_response("Пользователь не состоит в паре. Код: `couple_not_found`.")
    },
)
async def create_folder(payload: FolderCreateBody, access: WriteAccess) -> FolderRead:
    return await wishlist_service.create_folder(access, payload)


@router.get(
    "/folders/{folder_id}",
    summary="Получить папку Копилки",
    description="Возвращает свойства выбранной папки, если текущему участнику разрешено её видеть.",
    responses={404: FOLDER_NOT_FOUND},
)
async def get_folder(folder_id: FolderId, access: ReadAccess) -> FolderRead:
    folder = await wishlist_service.load_folder(access, folder_id)
    return wishlist_service.folder_read(folder)


@router.patch(
    "/folders/{folder_id}",
    summary="Изменить папку Копилки",
    description="Применяет переданные поля. Менять папку может её владелец, а папку без владельца — оба партнёра.",
    responses={
        400: error_response("В теле нет полей для изменения. Код: `empty_update`."),
        403: FORBIDDEN,
        404: FOLDER_NOT_FOUND,
    },
)
async def update_folder(
    folder_id: FolderId, payload: FolderUpdateBody, access: WriteAccess
) -> FolderRead:
    return await wishlist_service.update_folder(access, folder_id, payload)


@router.delete(
    "/folders/{folder_id}",
    status_code=204,
    summary="Удалить папку Копилки",
    description="Удаляет папку, все её карточки и связанные с ними комментарии и реакции.",
    responses={403: FORBIDDEN, 404: FOLDER_NOT_FOUND},
)
async def delete_folder(folder_id: FolderId, access: WriteAccess) -> Response:
    await wishlist_service.delete_folder(access, folder_id)
    return Response(status_code=204)


@router.get(
    "/cards",
    summary="Список карточек Копилки",
    description=(
        "По умолчанию возвращает карточки вне архива. Передайте archived=true для завершённых "
        "или status для выбора видимого текущему участнику статуса."
    ),
    responses={404: FOLDER_NOT_FOUND},
)
async def list_cards(
    access: ReadAccess,
    folder_id: Annotated[
        uuid.UUID | None,
        Query(description="Ограничить выдачу выбранной папкой.", examples=[EXAMPLE_ID]),
    ] = None,
    q: Annotated[
        str | None,
        Query(
            max_length=200,
            description="Поиск по названию и описанию.",
            examples=["игра"],
        ),
    ] = None,
    status: Annotated[
        CardStatus | None,
        Query(description="Видимый текущему участнику статус.", examples=["active"]),
    ] = None,
    priority: Annotated[
        CardPriority | None,
        Query(description="Фильтр по приоритету.", examples=["high"]),
    ] = None,
    archived: Annotated[
        bool | None,
        Query(
            description="true — архив, false — карточки вне архива.", examples=[True]
        ),
    ] = None,
    limit: Limit = 20,
    offset: Offset = 0,
    is_activity: Annotated[
        bool | None,
        Query(description="Фильтр по признаку активности. Для выбора идеи передайте true.", examples=[True]),
    ] = None,
) -> list[CardRead]:
    return await wishlist_service.list_cards(
        access,
        folder_id=folder_id,
        search=q.strip() if q else None,
        status=status,
        priority=priority,
        archived=archived,
        limit=limit,
        offset=offset,
        is_activity=is_activity,
    )


@router.post(
    "/cards",
    status_code=201,
    summary="Создать карточку Копилки",
    description="Добавляет карточку в выбранную папку в статусе active. В личный вишлист добавляет его владелец.",
    responses={400: INVALID_CARD, 403: FORBIDDEN, 404: FOLDER_NOT_FOUND},
)
async def create_card(payload: CardCreateBody, access: WriteAccess, key: RequestKey = None) -> CardRead:
    return await wishlist_service.create_card(access, payload, key)


@router.get(
    "/cards/{card_id}",
    summary="Получить карточку Копилки",
    description="Возвращает карточку с реакциями и статусом, который видит текущий участник.",
    responses={404: CARD_NOT_FOUND},
)
async def get_card(card_id: CardId, access: ReadAccess) -> CardRead:
    return await wishlist_service.read_card(access, card_id)


@router.patch(
    "/cards/{card_id}",
    summary="Изменить карточку Копилки",
    description=(
        "Редактировать карточку может автор или оставшийся участник после выхода автора из пары. "
        "Отметить карточку выполненной может любой участник с доступом. "
        "Статус planned в общем вишлисте может поставить только партнёр автора."
    ),
    responses={400: INVALID_CARD, 403: FORBIDDEN, 404: CARD_NOT_FOUND},
)
async def update_card(
    card_id: CardId, payload: CardUpdateBody, access: WriteAccess
) -> CardRead:
    return await wishlist_service.update_card(access, card_id, payload)


@router.delete(
    "/cards/{card_id}",
    status_code=204,
    summary="Удалить карточку Копилки",
    description=(
        "Автор карточки, владелец папки или оставшийся участник после выхода автора из пары "
        "может удалить карточку вместе с обсуждением и реакциями."
    ),
    responses={403: FORBIDDEN, 404: CARD_NOT_FOUND},
)
async def delete_card(card_id: CardId, access: WriteAccess) -> Response:
    await wishlist_service.delete_card(access, card_id)
    return Response(status_code=204)


@router.get(
    "/cards/{card_id}/comments",
    summary="Список комментариев к карточке",
    description="Возвращает доступные комментарии от старых к новым с постраничной выдачей.",
    responses={404: CARD_NOT_FOUND},
)
async def list_comments(
    card_id: CardId, access: ReadAccess, limit: Limit = 20, offset: Offset = 0
) -> list[CommentRead]:
    comments = await wishlist_service.list_comments(access, card_id, limit, offset)
    return [CommentRead.model_validate(comment) for comment in comments]


@router.post(
    "/cards/{card_id}/comments",
    status_code=201,
    summary="Добавить комментарий к карточке",
    description="Публикует комментарий от текущего участника, если ему видна карточка.",
    responses={404: CARD_NOT_FOUND},
)
async def create_comment(
    card_id: CardId, payload: CommentBody, access: WriteAccess
) -> CommentRead:
    comment = await wishlist_service.create_comment(access, card_id, payload.text)
    return CommentRead.model_validate(comment)


@router.patch(
    "/cards/{card_id}/comments/{comment_id}",
    summary="Изменить комментарий к карточке",
    description="Обновляет текст комментария. Изменять сообщение может только его автор.",
    responses={403: FORBIDDEN, 404: COMMENT_NOT_FOUND},
)
async def update_comment(
    card_id: CardId,
    comment_id: CommentId,
    payload: CommentBody,
    access: WriteAccess,
) -> CommentRead:
    comment = await wishlist_service.update_comment(
        access, card_id, comment_id, payload.text
    )
    return CommentRead.model_validate(comment)


@router.delete(
    "/cards/{card_id}/comments/{comment_id}",
    status_code=204,
    summary="Удалить комментарий к карточке",
    description="Удаляет комментарий навсегда. Удалять сообщение может только его автор.",
    responses={403: FORBIDDEN, 404: COMMENT_NOT_FOUND},
)
async def delete_comment(
    card_id: CardId, comment_id: CommentId, access: WriteAccess
) -> Response:
    await wishlist_service.delete_comment(access, card_id, comment_id)
    return Response(status_code=204)


@router.put(
    "/cards/{card_id}/reaction",
    summary="Поставить реакцию на карточку",
    description="Сохраняет реакцию текущего участника. Повторный запрос заменяет его предыдущую реакцию.",
    responses={404: CARD_NOT_FOUND},
)
async def set_reaction(
    card_id: CardId, payload: ReactionBody, access: WriteAccess
) -> ReactionRead:
    reaction = await wishlist_service.set_reaction(access, card_id, payload.reaction)
    return ReactionRead.model_validate(reaction)


@router.delete(
    "/cards/{card_id}/reaction",
    status_code=204,
    summary="Убрать реакцию с карточки",
    description="Удаляет реакцию текущего участника. Если реакции уже нет, результат тот же.",
    responses={404: CARD_NOT_FOUND},
)
async def delete_reaction(card_id: CardId, access: WriteAccess) -> Response:
    await wishlist_service.delete_reaction(access, card_id)
    return Response(status_code=204)


@router.post(
    "/cards/{card_id}/schedule", status_code=201, summary="Запланировать свидание из карточки",
    description="Создаёт совместное свидание и отправляет партнёру запрос на согласование.",
    responses={
        400: error_response("Карточка не подходит для планирования. Код: `card_not_schedulable`."),
        404: CARD_NOT_FOUND,
        409: error_response("Нет партнёра или ключ запроса использован с другим телом."),
    },
)
async def schedule_card(
    card_id: CardId,
    payload: Annotated[EventCreate, Body(openapi_examples={"date": {"value": {
        "summary": "Ужин",
        "start": {"date_time": "2027-01-20T19:00:00+05:00"},
        "end": {"date_time": "2027-01-20T21:00:00+05:00"},
    }}})],
    key: RequestKey = None,
    user: User = Depends(get_current_user),
    couple: Couple = Depends(get_current_couple),
    db: AsyncSession = Depends(get_db),
) -> EventRead:
    return await date_service.create(
        db, couple, user.id, payload.model_copy(update={"card_id": card_id, "kind": "date"}), key,
    )
