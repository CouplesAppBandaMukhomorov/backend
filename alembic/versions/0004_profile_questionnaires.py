from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004_profile_questionnaires"
down_revision: str | None = "0003_couple_details"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("users", sa.Column("birthday", sa.Date(), nullable=True))
    op.add_column(
        "users",
        sa.Column(
            "questionnaire",
            sa.JSON(),
            nullable=False,
            server_default=sa.text("'{}'"),
        ),
    )
    op.add_column(
        "users",
        sa.Column(
            "couple_questionnaire",
            sa.JSON(),
            nullable=False,
            server_default=sa.text("'{}'"),
        ),
    )
    op.add_column(
        "couples",
        sa.Column(
            "questionnaire",
            sa.JSON(),
            nullable=False,
            server_default=sa.text("'{}'"),
        ),
    )


def downgrade() -> None:
    op.drop_column("couples", "questionnaire")
    op.drop_column("users", "couple_questionnaire")
    op.drop_column("users", "questionnaire")
    op.drop_column("users", "birthday")
