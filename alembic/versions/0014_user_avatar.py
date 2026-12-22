"""Track the current uploaded avatar for each user.

Revision ID: 0014_user_avatar
Revises: 0013_wishlist_photos
"""

import sqlalchemy as sa
from alembic import op

revision = "0014_user_avatar"
down_revision = "0013_wishlist_photos"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("avatar_object_id", sa.Uuid(), nullable=True))


def downgrade() -> None:
    op.drop_column("users", "avatar_object_id")
