from typing import Annotated

from fastapi import APIRouter, Body, Depends, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_couple, get_current_user
from app.api.openapi import error_response
from app.db.session import get_db
from app.models.couple import Couple
from app.models.user import User
from app.schemas.couple import CoupleCreate, CoupleRead, CoupleUpdate
from app.services import couple_service

router = APIRouter(prefix="/couples", tags=["couples"])


@router.post(
    "",
    response_model=CoupleRead,
    status_code=status.HTTP_201_CREATED,
    summary="Создать пару",
    description=(
        "Создаёт пару и делает вызывающего её участником. Человек может состоять только "
        "в одной паре, поэтому повторный вызов вернёт `409`.\n\n"
        "`title` и `together_since` обязательны: без них фронту нечего показать. "
        "`wedding_date` можно не передавать. Пара создаётся с одним участником — партнёр "
        "присоединяется позже через приглашение. Остальные настройки можно менять через "
        "`PATCH /couples/me`."
    ),
    responses={
        409: error_response("Пользователь уже состоит в паре. Код: `already_in_couple`."),
    },
)
async def create_couple(
    payload: Annotated[
        CoupleCreate,
        Body(
            openapi_examples={
                "minimal": {
                    "summary": "Название и дата начала отношений",
                    "value": {
                        "title": "Us",
                        "together_since": "2024-02-14",
                    },
                },
                "with_settings": {
                    "summary": "Сразу указать дату свадьбы и таймзону",
                    "value": {
                        "title": "Us",
                        "together_since": "2024-02-14",
                        "wedding_date": "2026-08-15",
                        "timezone": "Europe/Moscow",
                    },
                },
            }
        ),
    ],
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> CoupleRead:
    return await couple_service.create_couple(db, user, payload)


@router.get(
    "/me",
    response_model=CoupleRead,
    summary="Получить состояние пары",
    description=(
        "Главный эндпоинт для экрана пары.\n\n"
        "- `members` — от одного до двух участников, отсортированы по времени вступления. "
        "У каждого есть `role`, `email`, `birthday`, анкета о себе и личные ответы на "
        "вопросы анкеты пары.\n"
        "- `my_role` — роль текущего пользователя, чтобы фронт сразу выбрал правильный "
        "вариант футера.\n"
        "- `questionnaire` — общая анкета пары с ответами по разделам.\n"
        "- `days_together` — сколько дней пара вместе, считается по `together_since`. "
        "`null`, если дата не задана.\n"
        "- `wedding_date` — дата свадьбы или `null`.\n"
        "- `calendar` — привязанный Google-календарь или `null`. Дублируется в `GET /couple/calendar`.\n\n"
        "Возвращает `404`, если пользователь ещё не состоит в паре."
    ),
    responses={
        404: error_response("Пользователь не состоит в паре. Код: `couple_not_found`."),
    },
)
async def read_couple(
    couple: Couple = Depends(get_current_couple),
    user: User = Depends(get_current_user),
) -> CoupleRead:
    return couple_service.to_couple_read(couple, user.id)


@router.patch(
    "/me",
    response_model=CoupleRead,
    summary="Обновить настройки пары",
    description=(
        "Меняет только переданные поля.\n\n"
        "`title` и `together_since` обязательны по смыслу: `null` в них вернёт `422`. "
        "`wedding_date` можно очистить, передав `null`. `timezone` используется как таймзона "
        "по умолчанию для новых событий, `null` в ней тоже вернёт `422`.\n\n"
        "`questionnaire` — общая анкета пары с ответами по разделам. Меняются только "
        "переданные ответы, а `null` вместо анкеты очищает её целиком.\n\n"
        "Права у обоих партнёров одинаковые, кто именно вызывает — не важно."
    ),
    responses={
        404: error_response("Пользователь не состоит в паре. Код: `couple_not_found`."),
    },
)
async def update_couple(
    payload: Annotated[
        CoupleUpdate,
        Body(
            openapi_examples={
                "anniversary": {
                    "summary": "Указать, сколько уже вместе",
                    "value": {"together_since": "2024-02-14", "timezone": "Europe/Moscow"},
                },
                "rename": {
                    "summary": "Переименовать пару и указать дату свадьбы",
                    "value": {"title": "Our story", "wedding_date": "2026-08-15"},
                },
                "questionnaire": {
                    "summary": "Заполнить общую анкету пары",
                    "value": {
                        "questionnaire": {
                            "meeting_and_history": {"how_we_met": "Познакомились на выставке"},
                            "romance_and_intimacy": {"traditions": "Пятничный ужин вместе"},
                        }
                    },
                },
            }
        ),
    ],
    couple: Couple = Depends(get_current_couple),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> CoupleRead:
    return await couple_service.update_couple(db, couple, payload, user.id)


@router.delete(
    "/me",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Покинуть пару",
    description=(
        "Удаляет участника из пары. Побочные эффекты:\n\n"
        "- активные приглашения пары отменяются;\n"
        "- приватные папки и личный вишлист вышедшего участника удаляются, скрытые статусы сбрасываются;\n"
        "- если вышел последний участник, пара удаляется целиком;\n"
        "- если вышел партнёр, чей Google-аккаунт владел календарём, привязка календаря "
        "снимается — оставшийся партнёр не продолжает работать через его токен.\n\n"
        "Тело ответа пустое."
    ),
    responses={
        404: error_response("Пользователь не состоит в паре. Код: `not_in_couple`."),
    },
)
async def leave_couple(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Response:
    await couple_service.leave_couple(db, user)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
