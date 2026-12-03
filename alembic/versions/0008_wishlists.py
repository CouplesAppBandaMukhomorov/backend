from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0008_wishlists"
down_revision: str | None = "0007_calendar_exports"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "wishlist_folders",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "couple_id",
            sa.Uuid(),
            sa.ForeignKey("couples.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("owner_id", sa.Uuid(), sa.ForeignKey("users.id")),
        sa.Column("title", sa.String(50)),
        sa.Column("photo_url", sa.String(2048)),
        sa.Column("preset", sa.String(24)),
        sa.Column("is_private", sa.Boolean(), nullable=False),
        sa.Column("is_wishlist", sa.Boolean(), nullable=False),
        sa.Column("allows_activities", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "NOT (is_wishlist AND allows_activities)",
            name="ck_wishlist_folder_activity",
        ),
    )
    op.create_index("ix_wishlist_folders_couple_id", "wishlist_folders", ["couple_id"])

    op.create_table(
        "wishlist_cards",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "folder_id",
            sa.Uuid(),
            sa.ForeignKey("wishlist_folders.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("author_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("title", sa.String(80), nullable=False),
        sa.Column("description", sa.Text()),
        sa.Column("photo_url", sa.String(2048)),
        sa.Column("link_url", sa.String(2048)),
        sa.Column("price_min", sa.Numeric(12, 2)),
        sa.Column("price_max", sa.Numeric(12, 2)),
        sa.Column("priority", sa.String(8)),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("is_activity", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "price_min >= 0 AND price_max >= price_min", name="ck_wishlist_card_prices"
        ),
        sa.CheckConstraint(
            "price_max IS NULL OR price_min IS NOT NULL",
            name="ck_wishlist_card_price_min",
        ),
    )
    op.create_index("ix_wishlist_cards_folder_id", "wishlist_cards", ["folder_id"])

    op.create_table(
        "wishlist_comments",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "card_id",
            sa.Uuid(),
            sa.ForeignKey("wishlist_cards.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("author_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_wishlist_comments_card_id", "wishlist_comments", ["card_id"])

    op.create_table(
        "wishlist_reactions",
        sa.Column(
            "card_id",
            sa.Uuid(),
            sa.ForeignKey("wishlist_cards.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id"), primary_key=True),
        sa.Column("reaction", sa.String(8), nullable=False),
    )

    op.execute(
        """
        INSERT INTO wishlist_folders
            (id, couple_id, title, preset, is_private, is_wishlist, allows_activities, created_at, updated_at)
        SELECT gen_random_uuid(), couples.id, defaults.title, defaults.preset,
               false, false, defaults.allows_activities, now(), now()
        FROM couples
        CROSS JOIN (VALUES
            ('Свидания', 'dates', true),
            ('Цели и мечты', 'goals', false),
            ('Путешествия', 'travel', true),
            ('Заведения', 'places', true),
            ('Фильмы', 'movies', true),
            ('Игры', 'games', true)
        ) AS defaults(title, preset, allows_activities)
        """
    )
    op.execute(
        """
        INSERT INTO wishlist_folders
            (id, couple_id, owner_id, title, preset, is_private, is_wishlist, allows_activities,
             created_at, updated_at)
        SELECT gen_random_uuid(), couple_members.couple_id, couple_members.user_id, defaults.title,
               defaults.preset, defaults.is_private, defaults.is_wishlist, false, now(), now()
        FROM couple_members
        CROSS JOIN (VALUES
            (NULL, 'personal_wishlist', false, true),
            ('Подарки для партнёра', 'partner_gifts', true, false)
        ) AS defaults(title, preset, is_private, is_wishlist)
        """
    )


def downgrade() -> None:
    op.drop_table("wishlist_reactions")
    op.drop_table("wishlist_comments")
    op.drop_table("wishlist_cards")
    op.drop_table("wishlist_folders")
