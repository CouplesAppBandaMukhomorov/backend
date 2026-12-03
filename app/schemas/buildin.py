import uuid
from datetime import UTC, datetime
from typing import Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    HttpUrl,
    SecretStr,
    field_validator,
    model_validator,
)

from app.schemas.calendar import EventDateTime


class DateReply(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal["confirm", "decline", "propose", "comment", "accept", "reject"] = (
        Field(description="Действие над согласованием.")
    )
    version: int = Field(
        ge=1, description="Версия согласования, полученная при чтении события."
    )
    start: EventDateTime | None = Field(
        default=None, description="Предложенное начало свидания."
    )
    end: EventDateTime | None = Field(
        default=None, description="Предложенное окончание свидания."
    )
    card_id: uuid.UUID | None = Field(
        default=None, description="Предложенная карточка из Копилки."
    )
    comment: str | None = Field(
        default=None,
        min_length=1,
        max_length=2000,
        description="Текст, который увидит второй участник.",
    )

    @model_validator(mode="after")
    def check_fields(self) -> "DateReply":
        proposed = any(
            value is not None for value in (self.start, self.end, self.card_id)
        )
        if proposed and self.action != "propose":
            raise ValueError("Only a proposal can change event details")
        if self.action == "propose" and not proposed and not self.comment:
            raise ValueError("A proposal must include a change or a comment")
        if self.action == "comment" and not self.comment:
            raise ValueError("A comment is required")
        return self


class MemoryWrite(BaseModel):
    rating: int = Field(
        ge=1, le=5, strict=True, description="Оценка свидания, целое число от 1 до 5."
    )
    review: str = Field(
        min_length=1, max_length=4000, description="Текст отзыва о свидании."
    )
    photo_url: HttpUrl | None = Field(
        default=None, description="Необязательная HTTP(S)-ссылка на фото."
    )


class MemoryRead(MemoryWrite):
    model_config = ConfigDict(from_attributes=True)

    author_id: uuid.UUID = Field(description="Автор воспоминания.")
    created_at: datetime = Field(description="Время создания записи.")
    updated_at: datetime = Field(description="Время последнего изменения воспоминания.")

    @field_validator("created_at", "updated_at")
    @classmethod
    def normalize_time(cls, value: datetime) -> datetime:
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value


class ActivityRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID = Field(description="Идентификатор записи.")
    kind: str = Field(description="Тип действия для обработки на клиенте.")
    message: str = Field(description="Текст уведомления для отображения.")
    object_type: Literal["card", "event"] = Field(
        description="Тип объекта для перехода."
    )
    object_id: str = Field(description="Идентификатор объекта для перехода.")
    actor_id: uuid.UUID | None = Field(
        description="Участник, совершивший действие. Для напоминания null."
    )
    created_at: datetime = Field(description="Время создания записи.")
    read_at: datetime | None = Field(
        description="Время первого прочтения. Для непрочитанного null."
    )

    @field_validator("created_at", "read_at")
    @classmethod
    def normalize_time(cls, value: datetime | None) -> datetime | None:
        return (
            value.replace(tzinfo=UTC)
            if value is not None and value.tzinfo is None
            else value
        )


class ActivityPage(BaseModel):
    items: list[ActivityRead] = Field(description="Записи текущей страницы.")
    next_cursor: str | None = Field(description="Курсор следующей страницы либо null.")


class PushKeys(BaseModel):
    p256dh: str = Field(
        pattern=r"^[A-Za-z0-9_-]{87}={0,2}$",
        description="Публичный ключ подписки в Base64URL.",
    )
    auth: str = Field(
        pattern=r"^[A-Za-z0-9_-]{22}={0,2}$", description="Секрет подписки в Base64URL."
    )


class PushWrite(BaseModel):
    endpoint: HttpUrl = Field(description="HTTPS-адрес браузерной push-подписки.")
    keys: PushKeys = Field(description="Ключи браузерной подписки.")


class PushRead(BaseModel):
    id: uuid.UUID = Field(description="Идентификатор записи.")


class SearchHit(BaseModel):
    type: Literal["card", "event", "note"] = Field(
        description="Тип найденного объекта."
    )
    id: str = Field(description="Идентификатор записи.")
    title: str = Field(description="Заголовок для показа в результатах.")


class EmailChangeRequest(BaseModel):
    email: EmailStr = Field(
        description="Новый адрес, на который отправляется подтверждение."
    )
    current_password: SecretStr | None = Field(
        default=None, description="Текущий пароль при смене адреса."
    )
    google_id_token: SecretStr | None = Field(
        default=None, description="Токен привязанного Google-аккаунта."
    )

    @model_validator(mode="after")
    def check_proof(self) -> "EmailChangeRequest":
        if (self.current_password is None) == (self.google_id_token is None):
            raise ValueError("Provide either current_password or google_id_token")
        return self


class EmailChangeConfirm(BaseModel):
    token: str = Field(
        min_length=32, max_length=128, description="Одноразовый токен из письма."
    )
