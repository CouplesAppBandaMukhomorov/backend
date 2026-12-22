"""Store wishlist photo metadata and associations.

Revision ID: 0013_wishlist_photos
Revises: 0012_user_consents
"""

import sqlalchemy as sa
from alembic import op

revision = "0013_wishlist_photos"
down_revision = "0012_user_consents"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "wishlist_photos",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "couple_id", sa.Uuid(), sa.ForeignKey("couples.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("uploader_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="SET NULL")),
    )
    op.create_index("ix_wishlist_photos_couple_id", "wishlist_photos", ["couple_id"])
    for table in ("wishlist_folders", "wishlist_cards"):
        op.add_column(table, sa.Column("photo_id", sa.Uuid()))
        op.create_foreign_key(
            f"fk_{table}_photo_id", table, "wishlist_photos", ["photo_id"], ["id"], ondelete="SET NULL"
        )
        op.create_index(f"ix_{table}_photo_id", table, ["photo_id"])


def downgrade() -> None:
    for table in ("wishlist_cards", "wishlist_folders"):
        op.drop_index(f"ix_{table}_photo_id", table_name=table)
        op.drop_constraint(f"fk_{table}_photo_id", table, type_="foreignkey")
        op.drop_column(table, "photo_id")
    op.drop_table("wishlist_photos")
