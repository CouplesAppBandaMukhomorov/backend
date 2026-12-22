import uuid
from datetime import datetime, timezone
from decimal import Decimal
from typing import Annotated, TypeVar

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    HttpUrl,
    StringConstraints,
    TypeAdapter,
    field_serializer,
)

from pydantic.json_schema import SkipJsonSchema

from app.models.wishlist import CardCurrency, CardPriority, CardReaction, CardStatus
from app.schemas.user import UserShort

HTTP_URL = TypeAdapter(HttpUrl)


def validate_url(value: str) -> str:
    HTTP_URL.validate_python(value)
    return value


def as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


UtcDateTime = Annotated[datetime, AfterValidator(as_utc)]
Url = Annotated[str, StringConstraints(max_length=2048), AfterValidator(validate_url)]
FolderTitle = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=50)
]
CardTitle = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)
]
Price = Annotated[Decimal, Field(ge=0, max_digits=12, decimal_places=2)]
Description = Annotated[str, StringConstraints(max_length=20000)]
CommentText = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)
]


PatchValue = TypeVar("PatchValue")


def reject_null(value: PatchValue | None) -> PatchValue:
    if value is None:
        raise ValueError("Field cannot be null")
    return value


def omitted() -> None:
    return None


Omittable = Annotated[PatchValue | SkipJsonSchema[None], AfterValidator(reject_null)]


class WishlistInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class WishlistPhotoRead(BaseModel):
    photo_url: Url = Field(description="Абсолютный URL для чтения фото с Bearer-токеном.")


class FolderCreate(WishlistInput):
    title: FolderTitle = Field(description="Название папки до 50 символов.")
    photo_url: Url | None = Field(
        default=None, description="HTTP(S)-ссылка на обложку папки."
    )
    is_private: bool = Field(
        default=False, description="Приватную папку видит только её владелец."
    )
    is_wishlist: bool = Field(
        default=False, description="В папке действуют скрытые статусы вишлиста."
    )
    allows_activities: bool = Field(
        default=True, description="Разрешены активности. В вишлисте всегда false."
    )


class FolderUpdate(WishlistInput):
    title: Omittable[FolderTitle] = Field(
        default_factory=omitted, description="Новое название папки до 50 символов."
    )
    photo_url: Url | None = Field(
        default=None, description="Новая обложка или null для её удаления."
    )
    is_private: Omittable[bool] = Field(
        default_factory=omitted, description="Приватную папку видит только её владелец."
    )
    is_wishlist: Omittable[bool] = Field(
        default_factory=omitted, description="Включает скрытые статусы вишлиста."
    )
    allows_activities: Omittable[bool] = Field(
        default_factory=omitted,
        description="Разрешены активности. В вишлисте всегда false.",
    )


class FolderRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID = Field(description="Идентификатор папки.")
    title: str = Field(
        description="Название папки. Для личного вишлиста берётся из профиля до переименования."
    )
    photo_url: str | None = Field(
        description="HTTP(S)-ссылка на обложку, если она задана."
    )
    is_private: bool = Field(description="Папку видит только владелец.")
    is_wishlist: bool = Field(description="В папке действуют скрытые статусы вишлиста.")
    allows_activities: bool = Field(description="В папке разрешены активности.")
    owner_id: uuid.UUID | None = Field(
        description="Владелец папки. У общих преднастроенных папок может отсутствовать."
    )
    preset: str | None = Field(
        description="Ключ преднастроенной папки, если она была создана автоматически."
    )


class CardFields(BaseModel):
    title: CardTitle = Field(description="Название карточки до 80 символов.")
    description: Description | None = Field(
        default=None, description="Описание карточки."
    )
    photo_url: Url | None = Field(
        default=None, description="HTTP(S)-ссылка на фотографию."
    )
    link_url: Url | None = Field(
        default=None, description="HTTP(S)-ссылка на товар, место или событие."
    )
    price_min: Price | None = Field(
        default=None, description="Цена или нижняя граница диапазона."
    )
    price_max: Price | None = Field(
        default=None, description="Верхняя граница диапазона цен."
    )
    priority: CardPriority | None = Field(default=None, description="Приоритет идеи.")


class CardCreate(CardFields, WishlistInput):
    folder_id: uuid.UUID = Field(
        description="Идентификатор папки, в которой создаётся карточка."
    )
    currency: CardCurrency = Field(
        default=CardCurrency.RUB, description="Валюта цены карточки."
    )
    is_activity: bool | None = Field(
        default=None,
        description="null — «Без типа». При пропуске поля значение берётся из папки.",
    )


class CardUpdate(WishlistInput):
    folder_id: Omittable[uuid.UUID] = Field(
        default_factory=omitted, description="Папка, в которую переносится карточка."
    )
    title: Omittable[CardTitle] = Field(
        default_factory=omitted, description="Новое название карточки до 80 символов."
    )
    description: Description | None = Field(
        default=None, description="Новое описание или null для его удаления."
    )
    photo_url: Url | None = Field(
        default=None, description="Новая фотография или null для её удаления."
    )
    link_url: Url | None = Field(
        default=None, description="Новая ссылка или null для её удаления."
    )
    price_min: Price | None = Field(
        default=None, description="Цена или нижняя граница диапазона."
    )
    price_max: Price | None = Field(
        default=None, description="Верхняя граница диапазона цен."
    )
    currency: Omittable[CardCurrency] = Field(
        default_factory=omitted, description="Новая валюта цены карточки."
    )
    priority: CardPriority | None = Field(
        default=None, description="Приоритет или null для его удаления."
    )
    is_activity: bool | None = Field(
        default=None, description="Новый признак активности. null — «Без типа»."
    )
    status: Omittable[CardStatus] = Field(
        default_factory=omitted,
        description="Новый статус. Planned доступен партнёру автора.",
    )


class ReactionInput(WishlistInput):
    reaction: CardReaction = Field(description="Реакция пользователя на карточку.")


class ReactionRead(ReactionInput):
    model_config = ConfigDict(from_attributes=True)

    user_id: uuid.UUID = Field(description="Пользователь, который поставил реакцию.")


class CardRead(CardFields):
    event_ids: list[str] = Field(default_factory=list, description="Связанные свидания, доступные участнику.")
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID = Field(description="Идентификатор карточки.")
    folder_id: uuid.UUID = Field(description="Идентификатор текущей папки.")
    author: UserShort = Field(description="Автор карточки с именем и аватаром.")
    created_at: UtcDateTime = Field(description="Когда карточка была добавлена.")
    status: CardStatus = Field(
        description="Статус для текущего пользователя. Автор видит planned как active."
    )
    is_activity: bool | None = Field(
        description="Признак активности. null — «Без типа»."
    )
    currency: CardCurrency = Field(description="Валюта цены карточки.")
    reactions: list[ReactionRead] = Field(description="Реакции участников на карточку.")

    @field_serializer("price_min", "price_max", when_used="json")
    def serialize_price(self, price: Decimal | None) -> str | None:
        return f"{price:.2f}" if price is not None else None


class CommentInput(WishlistInput):
    text: CommentText = Field(description="Текст комментария до 4000 символов.")


class CommentRead(CommentInput):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID = Field(description="Идентификатор комментария.")
    author: UserShort = Field(description="Автор комментария с именем и аватаром.")
    created_at: UtcDateTime = Field(description="Когда комментарий был добавлен.")
    updated_at: UtcDateTime = Field(description="Когда комментарий был изменён.")
