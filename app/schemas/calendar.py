import uuid
from datetime import date as DateType
from datetime import datetime as DateTimeType
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, computed_field, model_validator


class CalendarLinkRequest(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "examples": [{"calendar_id": "abc123@group.calendar.google.com"}]
        }
    )

    calendar_id: str = Field(
        min_length=1,
        max_length=255,
        description=(
            "Идентификатор календаря из `GET /google/calendars`. Годится только календарь, "
            "доступный на запись подключённому Google-аккаунту."
        ),
        examples=["abc123@group.calendar.google.com"],
    )


class CalendarLink(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "calendar_id": "abc123@group.calendar.google.com",
                    "summary": "Our calendar",
                    "owner_id": "e9d4fbcc-a250-4b76-a2fc-4dd5fd442fde",
                }
            ]
        }
    )

    calendar_id: str = Field(
        description="Идентификатор привязанного календаря в Google.",
        examples=["abc123@group.calendar.google.com"],
    )
    summary: str | None = Field(
        default=None,
        description="Название календаря на момент привязки.",
        examples=["Our calendar"],
    )
    owner_id: uuid.UUID = Field(
        description=(
            "Пользователь, чьим Google-аккаунтом читается и пишется этот календарь. "
            "Именно он должен был пройти `GET /google/connect`."
        ),
    )


class EventDateTime(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {"date": None, "date_time": "2026-10-14T19:00:00+03:00", "time_zone": "Europe/Moscow"},
                {"date": "2026-06-01", "date_time": None, "time_zone": None},
            ]
        }
    )

    date: DateType | None = Field(
        default=None,
        description=(
            "Дата для события на весь день, `YYYY-MM-DD`. Взаимоисключающе с `date_time`: "
            "передавайте ровно одно из этих полей. Для `end` помните, что дата исключающая."
        ),
        examples=["2026-06-01"],
    )
    date_time: DateTimeType | None = Field(
        default=None,
        description=(
            "Момент времени для обычного события, ISO 8601. Взаимоисключающе с `date`. "
            "Если смещение не указано, время трактуется в таймзоне из `time_zone` "
            "или в таймзоне пары."
        ),
        examples=["2026-10-14T19:00:00+03:00"],
    )
    time_zone: str | None = Field(
        default=None,
        description=(
            "Таймзона IANA для этого события. Если не указана, используется таймзона пары, "
            "а неизвестное значение приводит к фолбэку на UTC."
        ),
        examples=["Europe/Moscow"],
    )


class EventReminder(BaseModel):
    method: Literal["email", "popup"] = Field(
        description="Канал доставки в Google Calendar. В приложении используется только значение minutes.",
    )
    minutes: int = Field(ge=0, le=40320, description="За сколько минут до начала напомнить о событии.")


class EventReminders(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {"use_default": True, "overrides": None},
                {"use_default": False, "overrides": [{"method": "popup", "minutes": 30}]},
                {"use_default": False, "overrides": []},
            ]
        }
    )

    use_default: bool | None = Field(
        default=None,
        description=(
            "Использовать настройки календаря по умолчанию. В локальном календаре это сутки, "
            "час и момент начала. Передайте false и пустой список overrides для отключения."
        ),
        examples=[True],
    )
    overrides: list[EventReminder] | None = Field(
        default=None,
        max_length=5,
        description=(
            "До пяти настроек с method (email или popup) и minutes (от 0 до 40320). "
            "При PATCH список заменяется целиком."
        ),
        examples=[[{"method": "popup", "minutes": 30}]],
    )

    @model_validator(mode="after")
    def validate_default(self) -> "EventReminders":
        if self.use_default and self.overrides:
            raise ValueError("Default and custom reminders cannot be used together")
        return self


class EventRecurrence(BaseModel):
    frequency: Literal["daily", "weekly", "monthly", "yearly"] = Field(description="Период повторения.")
    interval: int = Field(default=1, ge=1, le=365, description="Шаг между повторами в единицах frequency.")
    count: int | None = Field(default=None, ge=1, le=5000, description="Максимальное число вхождений серии.")
    until: DateType | None = Field(default=None, description="Последняя допустимая локальная дата вхождения включительно.")

    @model_validator(mode="after")
    def validate_limit(self) -> "EventRecurrence":
        if self.count is not None and self.until is not None:
            raise ValueError("Specify only one of count and until")
        return self


class AgreementRead(BaseModel):
    status: Literal["pending", "proposed", "confirmed", "declined", "closed"] = Field(description="Состояние согласования свидания.")
    version: int = Field(description="Версия для следующего вызова изменения.")
    author_id: uuid.UUID = Field(description="Участник, создавший свидание.")
    partner_id: uuid.UUID = Field(description="Партнёр, которому отправили запрос.")
    comment: str | None = Field(default=None, description="Комментарий к последнему ответу или предложению.")
    proposed_start: EventDateTime | None = Field(default=None, description="Начало из текущего предложения.")
    proposed_end: EventDateTime | None = Field(default=None, description="Окончание из текущего предложения.")
    proposed_card_id: uuid.UUID | None = Field(default=None, description="Карточка из предложения, если она доступна зрителю.")


class EventBase(BaseModel):
    event_type: Literal["personal", "shared"] | None = Field(
        default=None, description="Личное или общее событие. При создании по умолчанию общее.",
    )
    ownership: Literal["couple", "personal"] | None = Field(
        default=None, description="Совместимое поле принадлежности. couple соответствует shared."
    )
    owner_id: uuid.UUID | None = Field(default=None, description="Владелец персонального события.")
    recurrence: EventRecurrence | None = Field(
        default=None, description="Настройки серии. При правке серии null отключает повторы."
    )

    summary: str | None = Field(
        default=None,
        max_length=1024,
        description="Название события. Для создания обязательно.",
        examples=["Ужин"],
    )
    description: str | None = Field(
        default=None,
        description="Описание события. При `PATCH` можно только заменить, очистить нельзя.",
        examples=["Итальянский ресторан"],
    )
    location: str | None = Field(
        default=None,
        description="Место события. При `PATCH` можно только заменить, очистить нельзя.",
        examples=["ул. Пушкина, 1"],
    )
    start: EventDateTime | None = Field(
        default=None,
        description="Начало события. Обязательно при создании.",
    )
    end: EventDateTime | None = Field(
        default=None,
        description=(
            "Окончание события. Обязательно при создании. Для события на весь день "
            "`end.date` должен быть следующим днём: Google трактует её как исключающую."
        ),
    )
    reminders: EventReminders | None = Field(
        default=None,
        description="Настройки напоминаний. Локальный календарь доставляет их через центр уведомлений и Web Push.",
    )
    attendees: list[EmailStr] | None = Field(
        default=None,
        description=(
            "Email участников. В локальном календаре сохраняются для переноса в Google Calendar."
        ),
        examples=[["partner@example.com"]],
    )
    color_id: str | None = Field(
        default=None,
        pattern=r"^(?:[1-9]|1[01])$",
        description=(
            "Цвет события в палитре Google Calendar, идентификатор от `1` до `11`. "
            "Соответствие цветов смотрите в документации Google."
        ),
        examples=["7"],
    )

    @model_validator(mode="after")
    def normalize_event_type(self) -> "EventBase":
        if self.event_type is not None:
            ownership = "couple" if self.event_type == "shared" else "personal"
            if self.ownership is not None and self.ownership != ownership:
                raise ValueError("event_type and ownership must match")
            self.ownership = ownership
        return self


class EventCreate(EventBase):
    card_id: uuid.UUID | None = Field(default=None, description="Идея из Копилки для свидания.")
    kind: Literal["event", "date"] = Field(default="event", description="Обычное событие или свидание с согласованием.")
    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "summary": "Ужин",
                    "description": "Итальянский ресторан",
                    "location": "ул. Пушкина, 1",
                    "start": {"date_time": "2026-10-14T19:00:00+03:00", "time_zone": "Europe/Moscow"},
                    "end": {"date_time": "2026-10-14T21:00:00+03:00", "time_zone": "Europe/Moscow"},
                    "attendees": ["partner@example.com"],
                    "reminders": {"use_default": True},
                },
                {
                    "summary": "Годовщина",
                    "start": {"date": "2026-06-01"},
                    "end": {"date": "2026-06-02"},
                },
            ]
        }
    )

    summary: str = Field(
        min_length=1,
        max_length=1024,
        description="Название события, обязательное поле.",
        examples=["Ужин"],
    )
    start: EventDateTime = Field(description="Начало: ровно одно из `date` или `date_time`.")
    end: EventDateTime = Field(
        description=(
            "Окончание: ровно одно из `date` или `date_time`. Для события на весь день "
            "укажите следующий день, иначе Google вернёт ошибку."
        )
    )

    @model_validator(mode="after")
    def validate_times(self) -> "EventCreate":
        for name in ("start", "end"):
            value = getattr(self, name)
            if (value.date is None) == (value.date_time is None):
                raise ValueError(f"'{name}' must define exactly one of 'date' or 'date_time'")
        return self


class EventUpdate(EventBase):
    card_id: uuid.UUID | None = Field(default=None, description="Новая идея для свидания.")
    version: int | None = Field(default=None, ge=1, description="Текущая версия согласования.")
    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "summary": "Ужин перенесён",
                    "start": {"date_time": "2026-10-15T20:00:00+03:00", "time_zone": "Europe/Moscow"},
                    "end": {"date_time": "2026-10-15T22:00:00+03:00", "time_zone": "Europe/Moscow"},
                },
                {"location": "ул. Ленина, 5"},
            ]
        }
    )

    @model_validator(mode="after")
    def validate_times(self) -> "EventUpdate":
        for name in ("start", "end"):
            value = getattr(self, name)
            if value is None:
                continue
            if (value.date is None) == (value.date_time is None):
                raise ValueError(f"'{name}' must define exactly one of 'date' or 'date_time'")
        return self


class EventRead(BaseModel):
    kind: Literal["event", "date", "important_date"] = Field(default="event", description="Обычное событие, свидание или автоматически добавленная дата.")
    ownership: Literal["couple", "personal"] = Field(default="couple", description="Принадлежность события участнику или паре.")
    owner_id: uuid.UUID | None = Field(default=None, description="Идентификатор владельца персонального события.")
    created_by: uuid.UUID | None = Field(
        default=None, description="ID автора в приложении. null, если автор неизвестен или событие создано автоматически.",
    )

    color_id: str = Field(default="5", description="Отображаемый цвет из палитры календаря, по умолчанию 5 для пары.")
    recurrence: list[str] | None = Field(default=None, description="Правило RRULE, для одиночных событий null.")
    reminders: EventReminders = Field(
        default_factory=lambda: EventReminders(use_default=True),
        description="Текущие настройки напоминаний события.",
    )
    card_id: uuid.UUID | None = Field(default=None, description="Идентификатор связанной карточки, если она доступна зрителю.")
    agreement: AgreementRead | None = Field(default=None, description="Согласование, заполнено для свиданий.")

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "id": "6k3vk8bq1abc",
                    "summary": "Ужин",
                    "event_type": "shared",
                    "created_by": "e9d4fbcc-a250-4b76-a2fc-4dd5fd442fde",
                    "reminders": {"use_default": True, "overrides": None},
                    "description": "Итальянский ресторан",
                    "location": "ул. Пушкина, 1",
                    "start": {"date": None, "date_time": "2026-10-14T19:00:00+03:00", "time_zone": "Europe/Moscow"},
                    "end": {"date": None, "date_time": "2026-10-14T21:00:00+03:00", "time_zone": "Europe/Moscow"},
                    "is_all_day": False,
                    "status": "confirmed",
                    "html_link": "https://calendar.google.com/event?eid=6k3vk8bq1abc",
                    "recurring_event_id": None,
                    "attendees": ["partner@example.com"],
                    "updated": "2026-10-01T10:00:00Z",
                },
                {
                    "id": "base123_20260601T160000Z",
                    "summary": "Годовщина",
                    "event_type": "shared",
                    "created_by": None,
                    "reminders": {"use_default": True, "overrides": None},
                    "description": None,
                    "location": None,
                    "start": {"date": "2026-06-01", "date_time": None, "time_zone": None},
                    "end": {"date": "2026-06-02", "date_time": None, "time_zone": None},
                    "is_all_day": True,
                    "status": "confirmed",
                    "html_link": "https://calendar.google.com/event?eid=base123",
                    "recurring_event_id": "base123",
                    "attendees": None,
                    "updated": "2026-10-01T10:00:00Z",
                },
            ]
        }
    )

    @computed_field(description="Личное или общее событие.")
    @property
    def event_type(self) -> Literal["personal", "shared"]:
        return "personal" if self.ownership == "personal" else "shared"

    id: str = Field(
        description=(
            "Идентификатор события в календаре пары. Для события из серии это идентификатор конкретного "
            "вхождения. Передавайте как есть в `GET`, `PATCH` и `DELETE`."
        ),
        examples=["6k3vk8bq1abc"],
    )
    summary: str | None = Field(default=None, description="Название события.", examples=["Ужин"])
    description: str | None = Field(default=None, description="Описание события.")
    location: str | None = Field(default=None, description="Место события.")
    start: EventDateTime = Field(description="Начало события.")
    end: EventDateTime = Field(description="Окончание события.")
    is_all_day: bool = Field(
        description=(
            "`true`, если событие на весь день. Признак посчитан на бэкенде: смотрите на него, "
            "а не на `start.date`, чтобы не разбирать два варианта формата."
        ),
        examples=[False],
    )
    status: str | None = Field(
        default=None,
        description=(
            "Статус события. Для локальных событий `confirmed`. Отменённые события Google "
            "отфильтрованы в списках."
        ),
        examples=["confirmed"],
    )
    html_link: str | None = Field(
        default=None,
        description="Ссылка на событие в Google Calendar. Для локальных событий `null`.",
    )
    recurring_event_id: str | None = Field(
        default=None,
        description=(
            "Для события из серии — идентификатор базового повторяющегося события. "
            "`null` для одиночного события. Правки применяются только к текущему вхождению."
        ),
    )
    attendees: list[str] | None = Field(
        default=None,
        description="Email участников события. `null`, если участников нет.",
        examples=[["partner@example.com"]],
    )
    updated: DateTimeType | None = Field(
        default=None,
        description=(
            "Когда событие последний раз менялось. Удобно для инвалидации кэша "
            "на фронте, если он у вас будет."
        ),
    )
