"""数据模型。

统一约定列（业务表）：id(UUID) / org_id / site_id / created_at / created_by /
updated_at / deleted_at（软删除）。金额一律以「分」存整数。

``crm_change_log`` 是**企业变更历史工单**提供的通用表，本单按约定表名与
``record_change`` 签名写桩（见 app/change_log.py）；字段类型与索引一并对齐，
真组件合入时替换的是 app/change_log.py 里的写入实现，表结构无需改。
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID as PgUUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

OPPORTUNITY_STAGES: tuple[str, ...] = (
    "discovery",
    "proposal",
    "negotiation",
    "won",
    "lost",
)

CHANGE_ACTIONS: tuple[str, ...] = ("create", "update", "merge", "delete")


class Base(DeclarativeBase):
    pass


def _uuid_pk() -> Mapped[uuid.UUID]:
    return mapped_column(
        PgUUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )


class Opportunity(Base):
    """招商商机（CRM 核心对象）。"""

    __tablename__ = "crm_opportunity"

    id: Mapped[uuid.UUID] = _uuid_pk()
    org_id: Mapped[uuid.UUID] = mapped_column(PgUUID(as_uuid=True), nullable=False)
    site_id: Mapped[uuid.UUID | None] = mapped_column(PgUUID(as_uuid=True), nullable=True)

    name: Mapped[str] = mapped_column(Text, nullable=False)
    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(PgUUID(as_uuid=True))
    stage: Mapped[str] = mapped_column(String(32), nullable=False, server_default=text("'discovery'"))
    win_probability: Mapped[int | None] = mapped_column(Integer)
    expected_first_year_amount_fen: Mapped[int | None] = mapped_column(BigInteger)
    membership_tier: Mapped[str | None] = mapped_column(String(64))
    space_type: Mapped[str | None] = mapped_column(String(64))
    seats_needed: Mapped[int | None] = mapped_column(Integer)
    area_sqm: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    expected_move_in_date: Mapped[date | None] = mapped_column(Date)
    expected_close_date: Mapped[date | None] = mapped_column(Date)
    lost_reason: Mapped[str | None] = mapped_column(Text)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    force_reason: Mapped[str | None] = mapped_column(Text)

    # 合并归属：被合并记录指向主记录；本单不做字段搬运（见 README 边界）。
    merged_into_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("crm_opportunity.id", ondelete="RESTRICT")
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(PgUUID(as_uuid=True))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint(
            "stage IN ('discovery','proposal','negotiation','won','lost')",
            name="ck_crm_opportunity_stage",
        ),
        CheckConstraint(
            "win_probability IS NULL OR (win_probability >= 0 AND win_probability <= 100)",
            name="ck_crm_opportunity_win_probability",
        ),
        CheckConstraint(
            "expected_first_year_amount_fen IS NULL OR expected_first_year_amount_fen >= 0",
            name="ck_crm_opportunity_amount_nonneg",
        ),
        CheckConstraint(
            "seats_needed IS NULL OR seats_needed >= 0",
            name="ck_crm_opportunity_seats_nonneg",
        ),
        CheckConstraint(
            "area_sqm IS NULL OR area_sqm >= 0",
            name="ck_crm_opportunity_area_nonneg",
        ),
        Index("ix_crm_opportunity_org_stage", "org_id", "stage"),
        Index("ix_crm_opportunity_org_deleted", "org_id", "deleted_at"),
    )


class CrmChangeLog(Base):
    """通用变更历史（企业组件桩表）。

    ``seq`` 是 BIGINT Identity：同一 ``occurred_at`` 的多条历史靠它定序，
    这是「同一天/同一秒多次流转」不乱序的唯一依据。
    """

    __tablename__ = "crm_change_log"

    id: Mapped[uuid.UUID] = _uuid_pk()
    seq: Mapped[int] = mapped_column(BigInteger, Identity(always=False), nullable=False)
    org_id: Mapped[uuid.UUID] = mapped_column(PgUUID(as_uuid=True), nullable=False)
    site_id: Mapped[uuid.UUID | None] = mapped_column(PgUUID(as_uuid=True))

    object_type: Mapped[str] = mapped_column(String(64), nullable=False)
    object_id: Mapped[uuid.UUID] = mapped_column(PgUUID(as_uuid=True), nullable=False)
    action: Mapped[str] = mapped_column(String(16), nullable=False)

    before: Mapped[dict | None] = mapped_column(JSONB)
    after: Mapped[dict | None] = mapped_column(JSONB)
    changes: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))

    actor_id: Mapped[uuid.UUID | None] = mapped_column(PgUUID(as_uuid=True))
    reason: Mapped[str | None] = mapped_column(Text)
    operation_id: Mapped[uuid.UUID | None] = mapped_column(PgUUID(as_uuid=True))
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(PgUUID(as_uuid=True))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint(
            "action IN ('create','update','merge','delete')",
            name="ck_crm_change_log_action",
        ),
        UniqueConstraint("seq", name="uq_crm_change_log_seq"),
        Index(
            "ix_crm_change_log_object",
            "org_id",
            "object_type",
            "object_id",
            "occurred_at",
            "seq",
        ),
        Index("ix_crm_change_log_operation", "operation_id"),
    )
