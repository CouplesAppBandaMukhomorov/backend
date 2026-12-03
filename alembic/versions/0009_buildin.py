"""Buildin calendar and delivery

Revision ID: 0009_buildin
Revises: 0008_wishlists
Create Date: 2026-12-03 17:55:43.959157

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = "0009_buildin"
down_revision: str | None = "0008_wishlists"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "delivery_jobs",
        sa.Column("kind", sa.String(length=24), nullable=False),
        sa.Column("key", sa.String(length=255), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("done_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("key"),
    )
    op.create_index(
        "ix_delivery_jobs_due", "delivery_jobs", ["done_at", "due_at"], unique=False
    )
    op.create_table(
        "email_changes",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("new_email", sa.String(length=320), nullable=False),
        sa.Column("token_digest", sa.String(length=64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("token_digest"),
    )
    op.create_index(
        op.f("ix_email_changes_user_id"), "email_changes", ["user_id"], unique=False
    )
    op.create_table(
        "push_subscriptions",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("endpoint", sa.String(length=2048), nullable=False),
        sa.Column("endpoint_hash", sa.String(length=64), nullable=False),
        sa.Column("p256dh", sa.String(length=128), nullable=False),
        sa.Column("auth", sa.String(length=64), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("endpoint_hash"),
    )
    op.create_index(
        op.f("ix_push_subscriptions_user_id"),
        "push_subscriptions",
        ["user_id"],
        unique=False,
    )
    op.create_table(
        "request_replays",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("scope", sa.String(length=100), nullable=False),
        sa.Column("key", sa.String(length=128), nullable=False),
        sa.Column("digest", sa.String(length=64), nullable=False),
        sa.Column("object_id", sa.String(length=255), nullable=False),
        sa.Column("response", sa.JSON(none_as_null=True), nullable=True),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("user_id", "scope", "key"),
    )
    op.create_table(
        "couple_activity",
        sa.Column("couple_id", sa.Uuid(), nullable=False),
        sa.Column("actor_id", sa.Uuid(), nullable=True),
        sa.Column("recipient_id", sa.Uuid(), nullable=True),
        sa.Column("kind", sa.String(length=50), nullable=False),
        sa.Column("object_type", sa.String(length=20), nullable=False),
        sa.Column("object_id", sa.String(length=255), nullable=False),
        sa.Column("dedupe_key", sa.String(length=255), nullable=False),
        sa.Column("context", sa.JSON(none_as_null=True), nullable=True),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["actor_id"], ["users.id"]),
        sa.ForeignKeyConstraint(["couple_id"], ["couples.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["recipient_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("dedupe_key"),
    )
    op.create_index(
        "ix_activity_feed",
        "couple_activity",
        ["couple_id", "created_at", "id"],
        unique=False,
    )
    op.create_index(
        "ix_activity_inbox",
        "couple_activity",
        ["recipient_id", "created_at", "id"],
        unique=False,
    )
    op.create_table(
        "date_agreements",
        sa.Column("event_id", sa.Uuid(), nullable=False),
        sa.Column("author_id", sa.Uuid(), nullable=False),
        sa.Column("partner_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("proposal", sa.JSON(none_as_null=True), nullable=True),
        sa.Column("comment", sa.String(length=2000), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["author_id"], ["users.id"]),
        sa.ForeignKeyConstraint(
            ["event_id"], ["calendar_events.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["partner_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("event_id"),
    )
    op.create_table(
        "event_memories",
        sa.Column("event_id", sa.Uuid(), nullable=False),
        sa.Column("author_id", sa.Uuid(), nullable=False),
        sa.Column("rating", sa.Integer(), nullable=False),
        sa.Column("review", sa.String(length=4000), nullable=False),
        sa.Column("photo_url", sa.String(length=2048), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["author_id"], ["users.id"]),
        sa.ForeignKeyConstraint(
            ["event_id"], ["calendar_events.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("event_id", "author_id"),
    )
    op.add_column("calendar_events", sa.Column("owner_id", sa.Uuid(), nullable=True))
    op.add_column("calendar_events", sa.Column("card_id", sa.Uuid(), nullable=True))
    op.add_column(
        "calendar_events", sa.Column("source_key", sa.String(length=80), nullable=True)
    )
    op.add_column(
        "calendar_events",
        sa.Column("exported_calendar_id", sa.String(length=255), nullable=True),
    )
    op.add_column(
        "calendar_events",
        sa.Column("exceptions", sa.JSON(none_as_null=True), nullable=True),
    )
    op.add_column(
        "calendar_events",
        sa.Column("keep_local", sa.Boolean(), server_default="false", nullable=False),
    )
    op.add_column(
        "calendar_events",
        sa.Column(
            "google_pending", sa.Boolean(), server_default="false", nullable=False
        ),
    )
    op.add_column(
        "calendar_events", sa.Column("remote_id", sa.String(length=255), nullable=True)
    )
    op.create_index(
        "ix_calendar_events_card_id", "calendar_events", ["card_id"], unique=False
    )
    op.create_unique_constraint(
        "uq_calendar_source", "calendar_events", ["couple_id", "source_key"]
    )
    op.create_unique_constraint(
        "uq_calendar_events_remote_id", "calendar_events", ["remote_id"]
    )
    op.create_foreign_key(
        "fk_calendar_events_card",
        "calendar_events",
        "wishlist_cards",
        ["card_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_calendar_events_owner",
        "calendar_events",
        "users",
        ["owner_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.add_column(
        "couples",
        sa.Column("reminders_checked_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("couples", "reminders_checked_at")
    op.drop_constraint(
        "fk_calendar_events_owner", "calendar_events", type_="foreignkey"
    )
    op.drop_constraint("fk_calendar_events_card", "calendar_events", type_="foreignkey")
    op.drop_constraint(
        "uq_calendar_events_remote_id", "calendar_events", type_="unique"
    )
    op.drop_constraint("uq_calendar_source", "calendar_events", type_="unique")
    op.drop_index("ix_calendar_events_card_id", table_name="calendar_events")
    op.drop_column("calendar_events", "remote_id")
    op.drop_column("calendar_events", "google_pending")
    op.drop_column("calendar_events", "keep_local")
    op.drop_column("calendar_events", "exceptions")
    op.drop_column("calendar_events", "exported_calendar_id")
    op.drop_column("calendar_events", "source_key")
    op.drop_column("calendar_events", "card_id")
    op.drop_column("calendar_events", "owner_id")
    op.drop_table("event_memories")
    op.drop_table("date_agreements")
    op.drop_index("ix_activity_inbox", table_name="couple_activity")
    op.drop_index("ix_activity_feed", table_name="couple_activity")
    op.drop_table("couple_activity")
    op.drop_table("request_replays")
    op.drop_index(
        op.f("ix_push_subscriptions_user_id"), table_name="push_subscriptions"
    )
    op.drop_table("push_subscriptions")
    op.drop_index(op.f("ix_email_changes_user_id"), table_name="email_changes")
    op.drop_table("email_changes")
    op.drop_index("ix_delivery_jobs_due", table_name="delivery_jobs")
    op.drop_table("delivery_jobs")
