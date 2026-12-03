from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.api.deps import get_current_couple
from app.api.openapi import error_response
from app.api.v1.wishlists import ReadAccess
from app.core.errors import BadRequest
from app.models.couple import Couple
from app.schemas.buildin import SearchHit
from app.services import search_service

router = APIRouter(prefix="/search", tags=["search"])


@router.get(
    "",
    summary="Найти данные в пространстве пары",
    description=(
        "Ищет по доступным карточкам вне архива, заметкам и событиям. "
        "limit ограничивает число результатов каждого типа."
    ),
    responses={
        400: error_response("Поисковый запрос пуст. Код: `empty_search_query`."),
        404: error_response("Пара недоступна. Код: `couple_not_found`."),
        502: error_response("Google Calendar недоступен. Код: `google_api_error`."),
    },
)
async def search(
    access: ReadAccess,
    q: Annotated[
        str,
        Query(
            min_length=1,
            max_length=200,
            description="Подстрока поиска.",
            examples=["кино"],
        ),
    ],
    limit: Annotated[
        int, Query(ge=1, le=100, description="Лимит на тип объекта.", examples=[20])
    ] = 20,
    couple: Couple = Depends(get_current_couple),
) -> list[SearchHit]:
    if not q.strip():
        raise BadRequest("Search query is empty", code="empty_search_query")
    hits = await search_service.search(access.db, couple, access, q.strip(), limit)
    await access.db.commit()
    return hits
