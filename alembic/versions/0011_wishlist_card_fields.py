from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0011_wishlist_card_fields"
down_revision: str | None = "0010_calendar_event_author"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("wishlist_cards") as batch:
        batch.add_column(
            sa.Column("currency", sa.String(3), nullable=False, server_default="RUB")
        )
        batch.create_check_constraint(
            "ck_wishlist_card_currency", "currency IN ('RUB', 'USD', 'EUR', 'KZT')"
        )
        batch.alter_column("is_activity", existing_type=sa.Boolean(), nullable=True)


def downgrade() -> None:
    op.execute("UPDATE wishlist_cards SET is_activity = false WHERE is_activity IS NULL")
    with op.batch_alter_table("wishlist_cards") as batch:
        batch.alter_column("is_activity", existing_type=sa.Boolean(), nullable=False)
        batch.drop_constraint("ck_wishlist_card_currency", type_="check")
        batch.drop_column("currency")
