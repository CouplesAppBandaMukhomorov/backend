from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Body, Depends, Header, Path, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_couple, get_current_user
from app.api.openapi import error_response
from app.db.session import get_db
from app.models.couple import Couple
from app.models.user import User
from app.schemas.buildin import DateReply, MemoryRead, MemoryWrite
from app.schemas.calendar import (
    CalendarLink,
    CalendarLinkRequest,
    EventCreate,
    EventRead,
    EventUpdate,
)
from app.services import calendar_service, date_service

router = APIRouter(prefix="/couple/calendar", tags=["calendar"])
RequestKey = Annotated[str | None, Header(
    alias="Idempotency-Key", min_length=1, max_length=128,
    description="Повторите этот ключ при повторной отправке того же запроса.", examples=["schedule-unique-key"],
)]
Scope = Annotated[Literal["series", "occurrence"] | None, Query(
    description="При ID вхождения явно выберите правку серии или только вхождения.", examples=["series"],
)]

COUPLE_NOT_FOUND = error_response(
    "Пользователь не состоит в паре, поэтому календаря у него нет. Код: `couple_not_found`."
)
GOOGLE_RECONNECT_REQUIRED = error_response(
    "Google-аккаунт не подключён или требует повторного подключения. "
    "Коды: `google_not_connected`, `google_reconnect_required`."
)
GOOGLE_ACCESS_DENIED = error_response("Google отказал в доступе. Код: `google_access_denied`.")
GOOGLE_UNAVAILABLE = error_response("Ошибка Google Calendar API. Код: `google_api_error`.")
EVENT_NOT_FOUND = error_response("Событие не найдено или недоступно. Код: `calendar_not_found`.")
EVENT_ID_PATH = Path(
    description=(
        "Идентификатор события из ответов `GET /couple/calendar/events` или "
        "`POST /couple/calendar/events`. Для события из серии это идентификатор конкретного "
        "вхождения вида `abc123_20261013T160000Z`."
    ),
    examples=["6k3vk8bq1abc"],
)
TIME_MIN_QUERY = Query(
    description=(
        "Начало окна выборки, ISO 8601. Если не передано — текущий момент. "
        "Смещение передавайте через `Z` либо кодируйте `+` как `%2B`."
    ),
    examples=["2026-10-01T00:00:00Z"],
)
TIME_MAX_QUERY = Query(
    description=(
        "Конец окна выборки, ISO 8601, должен быть больше `time_min`. "
        "Если не передано — `time_min` плюс 30 дней."
    ),
    examples=["2026-11-01T00:00:00Z"],
)


@router.get(
    "",
    response_model=CalendarLink | None,
    summary="Получить привязанный календарь",
    description=(
        "Возвращает привязанный Google-календарь пары или `null`, если он ещё не привязан. "
        "`null` — это не ошибка.\n\n"
        "То же значение лежит в поле `calendar` ответа `GET /couples/me`."
    ),
    responses={404: COUPLE_NOT_FOUND},
)
async def read_link(couple: Couple = Depends(get_current_couple)) -> CalendarLink | None:
    return calendar_service.get_link(couple)


@router.put(
    "",
    response_model=CalendarLink,
    summary="Привязать Google-календарь к паре",
    description=(
        "Привязывает календарь из списка `GET /google/calendars`. Привязать может любой из "
        "партнёров, но календарь должен быть доступен **на запись его** Google-аккаунту: "
        "это важно, потому что дальше бэкенд работает токеном владельца календаря, "
        "а не того, кто нажимает кнопку в интерфейсе.\n\n"
        "При привязке все локальные события переносятся в выбранный календарь. После успешного "
        "переноса события читаются в Google, а данные согласования хранятся в PostgreSQL. При сбое приложение сохраняет локальные "
        "события, а запрос к тому же календарю можно повторить без дублей. При выборе другого "
        "календаря приложение сначала очистит копии незавершённого переноса в прежнем календаре."
    ),
    responses={
        400: error_response(
            "Календарь недоступен для записи или сохранённое событие требует исправления. "
            "Коды: `calendar_not_available`, `calendar_not_writable`, `calendar_event_invalid`. "
            "Для `calendar_event_invalid` в `detail` указан ID события."
        ),
        403: GOOGLE_ACCESS_DENIED,
        404: error_response("Пара, календарь или событие не найдены. Коды: `couple_not_found`, `calendar_not_found`."),
        409: error_response(
            "Google-аккаунт требует подключения, перенос изменился или не удалось очистить его копии. "
            "Коды: `google_not_connected`, `google_reconnect_required`, `calendar_export_changed`, "
            "`calendar_export_cleanup_failed`."
        ),
        502: GOOGLE_UNAVAILABLE,
    },
)
async def link_calendar(
    payload: Annotated[
        CalendarLinkRequest,
        Body(
            openapi_examples={
                "basic": {
                    "summary": "Привязать календарь по id из GET /google/calendars",
                    "value": {"calendar_id": "abc123@group.calendar.google.com"},
                }
            }
        ),
    ],
    couple: Couple = Depends(get_current_couple),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> CalendarLink:
    return await calendar_service.link_calendar(db, couple, user, payload.calendar_id)


@router.delete(
    "",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Отвязать календарь",
    description=(
        "Переключает пару на локальный календарь. Свидания и серии приложения остаются доступны. "
        "Копии событий в Google сохраняются. Google-аккаунт остаётся подключённым."
    ),
    responses={404: COUPLE_NOT_FOUND},
)
async def unlink_calendar(
    couple: Couple = Depends(get_current_couple),
    db: AsyncSession = Depends(get_db),
) -> Response:
    await calendar_service.unlink_calendar(db, couple)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/events",
    response_model=list[EventRead],
    summary="Список событий пары",
    description=(
        "Читает события из базы приложения или из привязанного Google-календаря.\n\n"
        "- Без параметров: от текущего момента на 30 дней вперёд.\n"
        "- Повторяющиеся события возвращаются развёрнутыми, по объекту на вхождение, "
        "отсортированными по началу.\n"
        "- Отменённые события в ответ не попадают.\n"
        "- Максимум 5000 событий за запрос. `upcoming=true` возвращает до одного совместного события.\n\n"
        "Изменения, сделанные прямо в Google Calendar, будут видны при следующем чтении. "
        "Свидания, серии и важные даты синхронизируются из приложения через фоновые задачи."
    ),
    responses={
        400: error_response("`time_max` не больше `time_min`. Код: `invalid_time_range`."),
        403: GOOGLE_ACCESS_DENIED,
        404: COUPLE_NOT_FOUND,
        409: GOOGLE_RECONNECT_REQUIRED,
        502: GOOGLE_UNAVAILABLE,
    },
)
async def list_events(
    time_min: Annotated[datetime | None, TIME_MIN_QUERY] = None,
    time_max: Annotated[datetime | None, TIME_MAX_QUERY] = None,
    upcoming: Annotated[bool, Query(description="Только ближайшее совместное событие.", examples=[True])] = False,
    user: User = Depends(get_current_user),
    couple: Couple = Depends(get_current_couple),
    db: AsyncSession = Depends(get_db),
) -> list[EventRead]:
    result = await calendar_service.list_events(db, couple, time_min, time_max, user.id, upcoming=upcoming)
    await db.commit()
    return result


@router.post(
    "/events",
    response_model=EventRead,
    status_code=status.HTTP_201_CREATED,
    summary="Создать событие",
    description=(
        "Создаёт событие в календаре пары. Если привязан Google-календарь, событие сразу "
        "появится в Google Calendar. Свидания и серии синхронизируются фоновым процессом.\n\n"
        "Задайте `event_type` как `personal` или `shared`. Автор `created_by` определяется по "
        "авторизованному пользователю. Обычные общие события создаются сразу. Для согласования "
        "передайте `kind: date`. Идею можно связать через `card_id`.\n\n"
        "Для повторов передайте `recurrence`, например `{\"frequency\":\"weekly\",\"count\":4}`. "
        "В ответе правило возвращается в формате RRULE.\n\n"
        "Правила времени:\n"
        "- в `start` и `end` нужно ровно одно из `date` или `date_time`;\n"
        "- `date` создаёт событие на весь день, при этом `end` в Google исключающий: "
        "на один день передавайте `start.date = 2026-06-01`, `end.date = 2026-06-02`;\n"
        "- наивный `date_time` трактуется в таймзоне из `time_zone`, а если её нет — "
        "в таймзоне пары."
    ),
    responses={
        400: error_response("Недопустимое время, принадлежность, серия или карточка."),
        403: GOOGLE_ACCESS_DENIED,
        404: error_response("Пара или карточка недоступны. Коды: `couple_not_found`, `wishlist_card_not_found`."),
        409: error_response("Нет партнёра, конфликт ключа запроса или Google требует подключения."),
        502: GOOGLE_UNAVAILABLE,
    },
)
async def create_event(
    payload: Annotated[
        EventCreate,
        Body(
            openapi_examples={
                "timed": {
                    "summary": "Встреча с конкретным временем",
                    "value": {
                        "summary": "Ужин",
                        "event_type": "shared",
                        "description": "Итальянский ресторан",
                        "location": "ул. Пушкина, 1",
                        "start": {
                            "date_time": "2026-10-14T19:00:00+03:00",
                            "time_zone": "Europe/Moscow",
                        },
                        "end": {
                            "date_time": "2026-10-14T21:00:00+03:00",
                            "time_zone": "Europe/Moscow",
                        },
                        "attendees": ["partner@example.com"],
                        "reminders": {"use_default": True},
                    },
                },
                "all_day": {
                    "summary": "Событие на весь день",
                    "value": {
                        "summary": "Годовщина",
                        "start": {"date": "2026-06-01"},
                        "end": {"date": "2026-06-02"},
                    },
                },
                "series": {
                    "summary": "Еженедельная серия",
                    "value": {
                        "summary": "Тренировка",
                        "event_type": "personal",
                        "start": {"date_time": "2026-10-14T19:00:00+05:00", "time_zone": "Asia/Yekaterinburg"},
                        "end": {"date_time": "2026-10-14T20:00:00+05:00", "time_zone": "Asia/Yekaterinburg"},
                        "recurrence": {"frequency": "weekly", "count": 4},
                    },
                },
            }
        ),
    ],
    key: RequestKey = None,
    user: User = Depends(get_current_user),
    couple: Couple = Depends(get_current_couple),
    db: AsyncSession = Depends(get_db),
) -> EventRead:
    return await calendar_service.create_event(db, couple, payload, user.id, key)


@router.get(
    "/events/{event_id}",
    response_model=EventRead,
    summary="Получить одно событие",
    description=(
        "Отдаёт событие по идентификатору. Пригодится, чтобы обновить карточку после "
        "правки или проверить, что событие ещё существует."
    ),
    responses={
        403: GOOGLE_ACCESS_DENIED,
        404: EVENT_NOT_FOUND,
        409: GOOGLE_RECONNECT_REQUIRED,
        502: GOOGLE_UNAVAILABLE,
    },
)
async def read_event(
    event_id: Annotated[str, EVENT_ID_PATH],
    user: User = Depends(get_current_user),
    couple: Couple = Depends(get_current_couple),
    db: AsyncSession = Depends(get_db),
) -> EventRead:
    result = await calendar_service.get_event(db, couple, event_id, user.id)
    await db.commit()
    return result


@router.patch(
    "/events/{event_id}",
    response_model=EventRead,
    summary="Изменить событие",
    description=(
        "Частичное обновление: меняются только переданные поля.\n\n"
        "Очистить `description` или `location` нельзя, их можно только заменить. "
        "Пустое тело вернёт `400` с кодом `empty_update`.\n\n"
        "Для свидания (`kind: date`) передайте текущую `agreement.version` в поле `version`. "
        "Правка второго партнёра сразу подтверждает свидание в статусе `pending`, "
        "`proposed` или `confirmed`, очищает текущее предложение и увеличивает версию.\n\n"
        "ID вхождения меняет вхождение. Используйте ID серии или `scope=series` для всей серии. "
        "Измените `recurrence.until`, чтобы задать последний день повторов, или передайте "
        "`recurrence: null`, чтобы оставить только исходное событие.\n\n"
        "`reminders` заменяет настройки напоминаний. Передайте `{\"use_default\":true}` для "
        "сброса к настройкам календаря или `{\"use_default\":false,\"overrides\":[]}` для отключения."
    ),
    responses={
        400: error_response(
            "В теле нет полей для изменения или неверно задано начало и окончание. "
            "Коды: `empty_update`, `invalid_event_time`, `invalid_date_event`."
        ),
        403: error_response("Нет права на запись в Google или изменение автоматической даты."),
        404: EVENT_NOT_FOUND,
        409: error_response(
            "Google требует подключения либо правка свидания недоступна. "
            "Коды для свидания: `date_version_conflict`, `date_transition_conflict`."
        ),
        502: GOOGLE_UNAVAILABLE,
    },
)
async def update_event(
    event_id: Annotated[str, EVENT_ID_PATH],
    payload: Annotated[
        EventUpdate,
        Body(
            openapi_examples={
                "rename": {"summary": "Перенести время и переименовать", "value": {
                    "summary": "Ужин перенесён",
                    "start": {"date_time": "2026-10-15T20:00:00+03:00", "time_zone": "Europe/Moscow"},
                    "end": {"date_time": "2026-10-15T22:00:00+03:00", "time_zone": "Europe/Moscow"},
                }},
                "location": {"summary": "Сменить место", "value": {"location": "ул. Ленина, 5"}},
            }
        ),
    ],
    scope: Scope = None,
    user: User = Depends(get_current_user),
    couple: Couple = Depends(get_current_couple),
    db: AsyncSession = Depends(get_db),
) -> EventRead:
    return await calendar_service.update_event(db, couple, event_id, payload, user.id, scope)


@router.delete(
    "/events/{event_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Удалить событие",
    description=(
        "Удаляет событие из календаря пары. Тело ответа пустое.\n\n"
        "ID вхождения удаляет вхождение. Для серии укажите ID серии или `scope=series`."
    ),
    responses={
        400: error_response("Для `scope=occurrence` нужен ID вхождения. Код: `invalid_event_scope`."),
        403: error_response("Нет права на запись в Google, удаление автоматической даты или чужого свидания."),
        404: EVENT_NOT_FOUND,
        409: error_response("Google требует подключения либо версия согласования изменилась."),
        502: GOOGLE_UNAVAILABLE,
    },
)
async def delete_event(
    event_id: Annotated[str, EVENT_ID_PATH],
    scope: Scope = None,
    version: Annotated[int | None, Query(ge=1, description="Версия согласования свидания.", examples=[2])] = None,
    user: User = Depends(get_current_user),
    couple: Couple = Depends(get_current_couple),
    db: AsyncSession = Depends(get_db),
) -> Response:
    await calendar_service.delete_event(db, couple, event_id, user.id, scope, version)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


DATE_CONFLICT = error_response(
    "Версия устарела, переход недопустим или свидание ещё не закончилось. "
    "Коды: `date_version_conflict`, `date_transition_conflict`, `date_not_finished`."
)


@router.post(
    "/events/{event_id}/agreement",
    summary="Ответить на свидание или предложение",
    description="Партнёр подтверждает, отклоняет или предлагает изменения. Автор принимает или отклоняет предложение.",
    responses={
        400: error_response("Предложено уже закончившееся свидание. Код: `invalid_date_event`."),
        403: error_response("Действие недоступно. Код: `date_forbidden`."),
        404: EVENT_NOT_FOUND,
        409: DATE_CONFLICT,
    },
)
async def reply_date(
    event_id: Annotated[str, EVENT_ID_PATH],
    payload: Annotated[DateReply, Body(openapi_examples={
        "confirm": {"value": {"action": "confirm", "version": 1}},
        "propose": {"value": {"action": "propose", "version": 1, "comment": "Давай после работы."}},
    })],
    key: RequestKey = None,
    user: User = Depends(get_current_user),
    couple: Couple = Depends(get_current_couple),
    db: AsyncSession = Depends(get_db),
) -> EventRead:
    return await date_service.reply(db, couple, user.id, event_id, payload, key)


@router.post(
    "/events/{event_id}/complete", status_code=204, summary="Отметить идею выполненной",
    description="После окончания подтверждённого свидания отправляет доступную связанную карточку в архив.",
    responses={404: EVENT_NOT_FOUND, 409: DATE_CONFLICT},
)
async def complete_date(
    event_id: Annotated[str, EVENT_ID_PATH],
    user: User = Depends(get_current_user),
    couple: Couple = Depends(get_current_couple),
    db: AsyncSession = Depends(get_db),
) -> Response:
    await date_service.complete(db, couple, user.id, event_id)
    return Response(status_code=204)


@router.get(
    "/events/{event_id}/memories", summary="Прочитать воспоминания о свидании",
    description="Возвращает отзывы участников после окончания подтверждённого свидания.",
    responses={404: EVENT_NOT_FOUND, 409: DATE_CONFLICT},
)
async def read_memories(
    event_id: Annotated[str, EVENT_ID_PATH],
    user: User = Depends(get_current_user),
    couple: Couple = Depends(get_current_couple),
    db: AsyncSession = Depends(get_db),
) -> list[MemoryRead]:
    return await date_service.memories(db, couple, user.id, event_id)


@router.put(
    "/events/{event_id}/memories/me", summary="Сохранить своё воспоминание",
    description="После подтверждённого свидания сохраните оценку от 1 до 5, отзыв и необязательный URL фото.",
    responses={404: EVENT_NOT_FOUND, 409: DATE_CONFLICT},
)
async def save_memory(
    event_id: Annotated[str, EVENT_ID_PATH],
    payload: Annotated[MemoryWrite, Body(openapi_examples={
        "review": {"value": {"rating": 5, "review": "Ужин получился отличным."}},
    })],
    user: User = Depends(get_current_user),
    couple: Couple = Depends(get_current_couple),
    db: AsyncSession = Depends(get_db),
) -> MemoryRead:
    return await date_service.save_memory(db, couple, user.id, event_id, payload)
