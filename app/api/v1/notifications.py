import uuid
from typing import Annotated

from fastapi import APIRouter, Body, Depends, Path, Query, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.api.openapi import error_response
from app.db.session import get_db
from app.models.user import User
from app.schemas.buildin import ActivityPage, ActivityRead, PushRead, PushWrite
from app.services import activity_service, push_service

router = APIRouter(prefix="/notifications", tags=["notifications"])

Limit = Annotated[
    int, Query(ge=1, le=100, description="Размер страницы.", examples=[20])
]
Cursor = Annotated[
    str | None,
    Query(
        max_length=128,
        description="Значение next_cursor предыдущей страницы.",
        examples=["2026-12-01T10:00:00+00:00~27b642d2-8b78-43f9-a070-8d0085d5a40a"],
    ),
]
ObjectId = Annotated[
    uuid.UUID,
    Path(
        description="Идентификатор записи.",
        examples=["27b642d2-8b78-43f9-a070-8d0085d5a40a"],
    ),
]
InvalidCursor = error_response("Некорректный курсор. Код: `invalid_cursor`.")


@router.get(
    "",
    summary="Получить центр уведомлений",
    description="Возвращает только доступные уведомления текущего получателя, от новых к старым.",
    responses={400: InvalidCursor},
)
async def read_notifications(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    limit: Limit = 20,
    cursor: Cursor = None,
) -> ActivityPage:
    return await activity_service.page(db, user.id, limit, cursor, inbox=True)


@router.put(
    "/{notification_id}/read",
    summary="Отметить уведомление прочитанным",
    description="Устанавливает read_at. Повторный вызов возвращает исходное время прочтения.",
    responses={
        404: error_response("Уведомление недоступно. Код: `notification_not_found`.")
    },
)
async def read_one(
    notification_id: ObjectId,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ActivityRead:
    return await activity_service.mark_read(db, user.id, notification_id)


@router.post(
    "/push-subscriptions",
    summary="Зарегистрировать push-подписку",
    description="Сохраняет endpoint и ключи Web Push. Повторная регистрация обновляет ключи подписки.",
    responses={400: error_response("Endpoint или ключи подписки недопустимы.")},
)
async def subscribe(
    payload: Annotated[
        PushWrite,
        Body(
            openapi_examples={
                "browser": {
                    "value": {
                        "endpoint": "https://fcm.googleapis.com/fcm/send/subscription-id",
                        "keys": {"p256dh": "B" + "A" * 86, "auth": "A" * 22},
                    }
                }
            }
        ),
    ],
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> PushRead:
    return await push_service.subscribe(db, user.id, payload)


@router.delete(
    "/push-subscriptions/{subscription_id}",
    status_code=204,
    summary="Удалить push-подписку",
    description="Удаляет подписку текущего пользователя. Повторное удаление возвращает 204.",
    responses={
        404: error_response("Подписка недоступна. Код: `push_subscription_not_found`.")
    },
)
async def unsubscribe(
    subscription_id: ObjectId,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Response:
    await push_service.unsubscribe(db, user.id, subscription_id)
    return Response(status_code=204)
