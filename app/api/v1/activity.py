from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.api.v1.notifications import Cursor, InvalidCursor, Limit
from app.db.session import get_db
from app.models.user import User
from app.schemas.buildin import ActivityPage
from app.services import activity_service

router = APIRouter(prefix="/activity", tags=["activity"])


@router.get(
    "",
    summary="Получить ленту активности пары",
    description="Возвращает доступные идеи, свидания и ответы от новых к старым. Для следующей страницы передайте next_cursor.",
    responses={400: InvalidCursor},
)
async def read_activity(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    limit: Limit = 20,
    cursor: Cursor = None,
) -> ActivityPage:
    return await activity_service.page(db, user.id, limit, cursor, inbox=False)
