import sqlalchemy as sa
from alembic import op

revision = "0012_user_consents"
down_revision = "0011_wishlist_card_fields"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "user_consents",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("consent_type", sa.String(50), nullable=False),
        sa.Column("document_version", sa.String(32), nullable=False),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("user_id", "consent_type", "document_version", name="uq_user_consent_version"),
    )


def downgrade() -> None:
    op.drop_table("user_consents")
