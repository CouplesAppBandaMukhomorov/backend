import uuid
from datetime import date as DateType
from datetime import datetime as DateTimeType
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.models.couple import CoupleRole
from app.schemas.calendar import CalendarLink
from app.schemas.user import UserShort

CoupleTitle = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=120),
]


class CoupleCreate(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "title": "Us",
                    "together_since": "2024-02-14",
                    "timezone": "Europe/Moscow",
                },
                {
                    "title": "Наша история",
                    "together_since": "2023-09-01",
                    "wedding_date": "2026-08-15",
                    "timezone": "Europe/Moscow",
                },
            ]
        }
    )

    title: CoupleTitle = Field(
        description=(
            "Название пространства пары. Обязательное поле: пустая строка и строка из одних "
            "пробелов вернут `422`, пробелы по краям обрезаются."
        ),
        examples=["Us"],
    )
    timezone: str = Field(
        default="UTC",
        max_length=64,
        description=(
            "Таймзона пары в формате IANA. Используется как таймзона по умолчанию для новых "
            "событий и подставляется, когда `time_zone` не указан в самом событии."
        ),
        examples=["Europe/Moscow"],
    )
    together_since: DateType = Field(
        description=(
            "Дата начала отношений, обязательное поле. Из неё считается `days_together`, "
            "чтобы фронт мог показать «вместе уже N дней»."
        ),
        examples=["2024-02-14"],
    )
    wedding_date: DateType | None = Field(
        default=None,
        description=(
            "Дата свадьбы или `null`, если она ещё не назначена. На `days_together` "
            "не влияет."
        ),
        examples=["2026-08-15"],
    )


class CoupleUpdate(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {"together_since": "2024-02-14", "timezone": "Europe/Moscow"},
                {"title": "Our story", "wedding_date": "2026-08-15"},
            ]
        }
    )

    title: CoupleTitle | None = Field(
        default=None,
        description=(
            "Новое название пары. Обязательное по смыслу поле: `null`, пустая строка и строка "
            "из одних пробелов вернут `422`. Пробелы по краям обрезаются. Отсутствие поля — "
            "без изменений."
        ),
        examples=["Our story"],
    )
    timezone: str | None = Field(
        default=None,
        max_length=64,
        description=(
            "Новая таймзона пары. Обязательное по смыслу поле: `null` вернёт `422`. "
            "Отсутствие поля — без изменений."
        ),
        examples=["Europe/Moscow"],
    )
    together_since: DateType | None = Field(
        default=None,
        description=(
            "Новая дата начала отношений. Обязательное по смыслу поле: `null` вернёт `422`. "
            "Отсутствие поля — без изменений."
        ),
        examples=["2024-02-14"],
    )
    wedding_date: DateType | None = Field(
        default=None,
        description="Новая дата свадьбы. Передайте `null`, чтобы очистить.",
        examples=["2026-08-15"],
    )

    @model_validator(mode="after")
    def reject_null_required_fields(self) -> "CoupleUpdate":
        for field in ("title", "timezone", "together_since"):
            if field in self.model_fields_set and getattr(self, field) is None:
                raise ValueError(f"'{field}' cannot be null")
        return self


class CoupleMemberRead(UserShort):
    model_config = ConfigDict(
        from_attributes=True,
        json_schema_extra={
            "examples": [
                {
                    "id": "e9d4fbcc-a250-4b76-a2fc-4dd5fd442fde",
                    "display_name": "Ann",
                    "avatar_url": None,
                    "role": "creator",
                }
            ]
        }
    )

    role: CoupleRole = Field(
        description=(
            "Роль участника: `creator` — создал пару, `invitee` — присоединился по "
            "приглашению. На права не влияет, нужна для отображения."
        ),
        examples=["creator"],
    )


class CoupleRead(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "id": "099bc611-969c-4626-92eb-8aa03b013cb2",
                    "title": "Us",
                    "timezone": "Europe/Moscow",
                    "together_since": "2024-02-14",
                    "wedding_date": "2026-08-15",
                    "days_together": 972,
                    "created_at": "2026-10-13T11:43:15.622104Z",
                    "my_role": "creator",
                    "members": [
                        {
                            "id": "e9d4fbcc-a250-4b76-a2fc-4dd5fd442fde",
                            "display_name": "Ann",
                            "avatar_url": None,
                            "role": "creator",
                        },
                        {
                            "id": "d11ff450-74f2-4d6a-a4d2-fedf3dc89210",
                            "display_name": "Bob",
                            "avatar_url": None,
                            "role": "invitee",
                        },
                    ],
                    "calendar": {
                        "calendar_id": "abc123@group.calendar.google.com",
                        "summary": "Our calendar",
                        "owner_id": "e9d4fbcc-a250-4b76-a2fc-4dd5fd442fde",
                    },
                }
            ]
        }
    )

    id: uuid.UUID = Field(description="Идентификатор пары.")
    title: str | None = Field(default=None, description="Название пары или `null`.")
    timezone: str = Field(
        description="Таймзона пары, она же значение по умолчанию для новых событий.",
        examples=["Europe/Moscow"],
    )
    together_since: DateType | None = Field(
        default=None,
        description=(
            "Дата начала отношений или `null` у пары, созданной до появления обязательного "
            "поля."
        ),
    )
    wedding_date: DateType | None = Field(
        default=None,
        description="Дата свадьбы или `null`, если она ещё не назначена.",
        examples=["2026-08-15"],
    )
    days_together: int | None = Field(
        default=None,
        description=(
            "Сколько дней пара вместе на сегодня, считается по `together_since`. "
            "`null`, если дата не задана. Значение готово для показа, считать на фронте не нужно."
        ),
        examples=[972],
    )
    created_at: DateTimeType = Field(description="Момент создания пары.")
    my_role: CoupleRole = Field(
        description=(
            "Роль текущего пользователя в паре: `creator` или `invitee`. Готова для "
            "отображения футера, считать по `members` не нужно."
        ),
        examples=["creator"],
    )
    members: list[CoupleMemberRead] = Field(
        description="Участники пары: один, пока партнёр не принял приглашение, затем два. "
        "Отсортированы по времени вступления, у каждого есть роль.",
    )
    calendar: CalendarLink | None = Field(
        default=None,
        description="Привязанный Google-календарь или `null`, если он ещё не привязан.",
    )
