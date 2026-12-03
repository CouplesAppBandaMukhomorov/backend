from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0010_calendar_event_author"
down_revision: str | None = "0009_buildin"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("calendar_events") as batch:
        batch.add_column(sa.Column("created_by", sa.Uuid(), nullable=True))
        batch.create_foreign_key(
            "fk_calendar_events_created_by", "users", ["created_by"], ["id"], ondelete="SET NULL",
        )


def downgrade() -> None:
    with op.batch_alter_table("calendar_events") as batch:
        batch.drop_constraint("fk_calendar_events_created_by", type_="foreignkey")
        batch.drop_column("created_by")
