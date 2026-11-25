from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003_couple_details"
down_revision: str | None = "0002_notes"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("couples", sa.Column("wedding_date", sa.Date(), nullable=True))
    op.add_column(
        "couple_members",
        sa.Column(
            "role",
            sa.String(length=16),
            nullable=False,
            server_default="creator",
        ),
    )
    op.execute(
        """
        WITH ranked AS (
            SELECT
                member.couple_id,
                member.user_id,
                ROW_NUMBER() OVER (
                    PARTITION BY member.couple_id
                    ORDER BY member.joined_at, member.user_id
                ) AS row_position,
                EXISTS (
                    SELECT 1
                    FROM invitations AS invitation
                    WHERE invitation.couple_id = member.couple_id
                      AND invitation.invited_user_id = member.user_id
                      AND invitation.status = 'accepted'
                ) AS was_invited
            FROM couple_members AS member
        )
        UPDATE couple_members AS member
        SET role = CASE
            WHEN ranked.was_invited THEN 'invitee'
            WHEN ranked.row_position = 1 THEN 'creator'
            ELSE 'invitee'
        END
        FROM ranked
        WHERE member.couple_id = ranked.couple_id
          AND member.user_id = ranked.user_id
        """
    )
    op.alter_column("couple_members", "role", server_default=None)


def downgrade() -> None:
    op.drop_column("couple_members", "role")
    op.drop_column("couples", "wedding_date")
