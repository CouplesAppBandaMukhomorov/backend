from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005_member_questionnaires"
down_revision: str | None = "0004_profile_questionnaires"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "couple_members",
        sa.Column("questionnaire", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
    )


def downgrade() -> None:
    op.drop_column("couple_members", "questionnaire")
