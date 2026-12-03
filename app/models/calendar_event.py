import uuid
from datetime import datetime

from sqlalchemy import JSON, DateTime, ForeignKey, Index, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


class CalendarEvent(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "calendar_events"
    __table_args__ = (
        Index("ix_calendar_events_couple_start", "couple_id", "starts_at"),
        Index("ix_calendar_events_card_id", "card_id"),
        UniqueConstraint("couple_id", "source_key", name="uq_calendar_source"),
        UniqueConstraint("remote_id", name="uq_calendar_events_remote_id"),
    )

    couple_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("couples.id", ondelete="CASCADE"))
    starts_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ends_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # A deleted event keeps only its ID so a retry can remove a partial Google copy.
    payload: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))

    owner_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", name="fk_calendar_events_owner", ondelete="SET NULL"))
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", name="fk_calendar_events_created_by", ondelete="SET NULL"),
    )
    card_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("wishlist_cards.id", name="fk_calendar_events_card", ondelete="SET NULL")
    )
    source_key: Mapped[str | None] = mapped_column(String(80))
    exported_calendar_id: Mapped[str | None] = mapped_column(String(255))
    exceptions: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    keep_local: Mapped[bool] = mapped_column(default=False, server_default="false")
    google_pending: Mapped[bool] = mapped_column(default=False, server_default="false")
    remote_id: Mapped[str | None] = mapped_column(String(255))
