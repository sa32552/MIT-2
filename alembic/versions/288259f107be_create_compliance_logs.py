"""create_compliance_logs

Revision ID: 288259f107be
Revises:
Create Date: 2025-01-01 00:00:00.000000
"""
from alembic import op
import sqlalchemy as sa

revision = "288259f107be"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "compliance_logs",
        sa.Column("id",               sa.String(36),    nullable=False),
        sa.Column("sender_address",   sa.String(128),   nullable=False),
        sa.Column("receiver_address", sa.String(128),   nullable=False),
        sa.Column("chain",            sa.String(32),    nullable=False),
        sa.Column("amount_usdc",      sa.Numeric(20, 6), nullable=False),
        sa.Column("status",           sa.Enum(
            "APPROVED", "AML_BLOCKED", "SANCTIONED_ADDRESS", "PROVIDER_ERROR",
            name="compliancestatus"
        ), nullable=False),
        sa.Column("decision_source",  sa.String(32),    nullable=False),
        sa.Column("reason",           sa.Text,          nullable=True),
        sa.Column("checked_at",       sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_compliance_logs_sender_address",   "compliance_logs", ["sender_address"])
    op.create_index("ix_compliance_logs_receiver_address", "compliance_logs", ["receiver_address"])
    op.create_index("ix_compliance_logs_status",           "compliance_logs", ["status"])


def downgrade() -> None:
    op.drop_index("ix_compliance_logs_status",           "compliance_logs")
    op.drop_index("ix_compliance_logs_receiver_address", "compliance_logs")
    op.drop_index("ix_compliance_logs_sender_address",   "compliance_logs")
    op.drop_table("compliance_logs")
    op.execute("DROP TYPE IF EXISTS compliancestatus")
