"""商机与通用变更历史

Revision ID: 2898a1
Revises:
Create Date: 2026-12-13 21:30:00+08:00
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "2898a1"
down_revision = None
branch_labels = None
depends_on = None


def _scope_columns() -> list[sa.Column]:
    """统一约定列（业务表都有）。"""
    return [
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
    ]


def upgrade() -> None:
    op.create_table(
        "crm_opportunity",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("org_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("site_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("owner_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("stage", sa.String(length=32), nullable=False, server_default=sa.text("'discovery'")),
        sa.Column("win_probability", sa.Integer(), nullable=True),
        sa.Column("expected_first_year_amount_fen", sa.BigInteger(), nullable=True),
        sa.Column("membership_tier", sa.String(length=64), nullable=True),
        sa.Column("space_type", sa.String(length=64), nullable=True),
        sa.Column("seats_needed", sa.Integer(), nullable=True),
        sa.Column("area_sqm", sa.Numeric(12, 2), nullable=True),
        sa.Column("expected_move_in_date", sa.Date(), nullable=True),
        sa.Column("expected_close_date", sa.Date(), nullable=True),
        sa.Column("lost_reason", sa.Text(), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("force_reason", sa.Text(), nullable=True),
        sa.Column(
            "merged_into_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("crm_opportunity.id", ondelete="RESTRICT", name="fk_crm_opportunity_merged_into"),
            nullable=True,
        ),
        *_scope_columns(),
        sa.CheckConstraint(
            "stage IN ('discovery','proposal','negotiation','won','lost')",
            name="ck_crm_opportunity_stage",
        ),
        sa.CheckConstraint(
            "win_probability IS NULL OR (win_probability >= 0 AND win_probability <= 100)",
            name="ck_crm_opportunity_win_probability",
        ),
        sa.CheckConstraint(
            "expected_first_year_amount_fen IS NULL OR expected_first_year_amount_fen >= 0",
            name="ck_crm_opportunity_amount_nonneg",
        ),
        sa.CheckConstraint(
            "seats_needed IS NULL OR seats_needed >= 0",
            name="ck_crm_opportunity_seats_nonneg",
        ),
        sa.CheckConstraint(
            "area_sqm IS NULL OR area_sqm >= 0",
            name="ck_crm_opportunity_area_nonneg",
        ),
    )
    op.create_index("ix_crm_opportunity_org_stage", "crm_opportunity", ["org_id", "stage"])
    op.create_index("ix_crm_opportunity_org_deleted", "crm_opportunity", ["org_id", "deleted_at"])

    op.create_table(
        "crm_change_log",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("seq", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("org_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("site_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("object_type", sa.String(length=64), nullable=False),
        sa.Column("object_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("action", sa.String(length=16), nullable=False),
        sa.Column("before", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("after", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column(
            "changes",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("actor_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("operation_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "occurred_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        *_scope_columns(),
        sa.CheckConstraint(
            "action IN ('create','update','merge','delete')",
            name="ck_crm_change_log_action",
        ),
        sa.UniqueConstraint("seq", name="uq_crm_change_log_seq"),
    )
    op.create_index(
        "ix_crm_change_log_object",
        "crm_change_log",
        ["org_id", "object_type", "object_id", "occurred_at", "seq"],
    )
    op.create_index("ix_crm_change_log_operation", "crm_change_log", ["operation_id"])


def downgrade() -> None:
    op.drop_index("ix_crm_change_log_operation", table_name="crm_change_log")
    op.drop_index("ix_crm_change_log_object", table_name="crm_change_log")
    op.drop_table("crm_change_log")
    op.drop_index("ix_crm_opportunity_org_deleted", table_name="crm_opportunity")
    op.drop_index("ix_crm_opportunity_org_stage", table_name="crm_opportunity")
    op.drop_table("crm_opportunity")
