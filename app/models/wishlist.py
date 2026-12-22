import uuid
from decimal import Decimal
from enum import StrEnum

from sqlalchemy import Boolean, CheckConstraint, ForeignKey, Numeric, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.models.user import User


class CardStatus(StrEnum):
    ACTIVE = "active"
    PLANNED = "planned"
    COMPLETED = "completed"


class CardPriority(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class CardCurrency(StrEnum):
    RUB = "RUB"
    USD = "USD"
    EUR = "EUR"
    KZT = "KZT"


class CardReaction(StrEnum):
    LIKE = "like"
    WANT = "want"
    MAYBE = "maybe"
    DISLIKE = "dislike"


class WishlistPhoto(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "wishlist_photos"

    couple_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("couples.id", ondelete="CASCADE"), index=True
    )
    uploader_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )


class WishlistFolder(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "wishlist_folders"
    __table_args__ = (
        CheckConstraint(
            "NOT (is_wishlist AND allows_activities)",
            name="ck_wishlist_folder_activity",
        ),
    )

    couple_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("couples.id", ondelete="CASCADE"), index=True
    )
    owner_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    title: Mapped[str | None] = mapped_column(String(50))
    photo_url: Mapped[str | None] = mapped_column(String(2048))
    photo_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("wishlist_photos.id", ondelete="SET NULL"), index=True
    )
    preset: Mapped[str | None] = mapped_column(String(24))
    is_private: Mapped[bool] = mapped_column(Boolean, default=False)
    is_wishlist: Mapped[bool] = mapped_column(Boolean, default=False)
    allows_activities: Mapped[bool] = mapped_column(Boolean, default=True)

    owner: Mapped[User | None] = relationship()


class WishlistCard(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "wishlist_cards"
    __table_args__ = (
        CheckConstraint(
            "price_min >= 0 AND price_max >= price_min", name="ck_wishlist_card_prices"
        ),
        CheckConstraint(
            "price_max IS NULL OR price_min IS NOT NULL",
            name="ck_wishlist_card_price_min",
        ),
        CheckConstraint(
            "currency IN ('RUB', 'USD', 'EUR', 'KZT')",
            name="ck_wishlist_card_currency",
        ),
    )

    folder_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("wishlist_folders.id", ondelete="CASCADE"), index=True
    )
    author_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    title: Mapped[str] = mapped_column(String(80))
    description: Mapped[str | None] = mapped_column(Text)
    photo_url: Mapped[str | None] = mapped_column(String(2048))
    photo_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("wishlist_photos.id", ondelete="SET NULL"), index=True
    )
    link_url: Mapped[str | None] = mapped_column(String(2048))
    price_min: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    price_max: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    currency: Mapped[str] = mapped_column(String(3), server_default=CardCurrency.RUB)
    priority: Mapped[str | None] = mapped_column(String(8))
    status: Mapped[str] = mapped_column(String(12), default=CardStatus.ACTIVE)
    is_activity: Mapped[bool | None] = mapped_column(Boolean)

    author: Mapped[User] = relationship()
    reactions: Mapped[list["WishlistReaction"]] = relationship(
        order_by="WishlistReaction.user_id", passive_deletes=True
    )


class WishlistComment(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "wishlist_comments"

    card_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("wishlist_cards.id", ondelete="CASCADE"), index=True
    )
    author_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    text: Mapped[str] = mapped_column(Text)

    author: Mapped[User] = relationship()


class WishlistReaction(Base):
    __tablename__ = "wishlist_reactions"

    card_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("wishlist_cards.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), primary_key=True)
    reaction: Mapped[str] = mapped_column(String(8))
