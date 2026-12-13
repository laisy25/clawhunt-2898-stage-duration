"""请求/响应契约（输入用 pydantic 严格校验，输出用扁平 dict 稳定字段序）。"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Stage = Literal["discovery", "proposal", "negotiation", "won", "lost"]


class OpportunityCreate(BaseModel):
    """创建商机。未提供 stage 时默认 discovery（= 首段历程的入口）。"""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=200)
    stage: Stage = "discovery"
    owner_user_id: uuid.UUID | None = None
    win_probability: int | None = Field(default=None, ge=0, le=100)
    expected_first_year_amount_fen: int | None = Field(default=None, ge=0)
    membership_tier: str | None = Field(default=None, max_length=64)
    space_type: str | None = Field(default=None, max_length=64)
    seats_needed: int | None = Field(default=None, ge=0)
    area_sqm: Decimal | None = Field(default=None, ge=0, max_digits=12, decimal_places=2)
    expected_move_in_date: date | None = None
    expected_close_date: date | None = None
    lost_reason: str | None = Field(default=None, max_length=2000)
    closed_at: datetime | None = None
    force_reason: str | None = Field(default=None, max_length=2000)


class OpportunityPatch(BaseModel):
    """局部更新。``reason`` 不是商机字段，只写进该次变更历史的备注。"""

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=200)
    stage: Stage | None = None
    owner_user_id: uuid.UUID | None = None
    win_probability: int | None = Field(default=None, ge=0, le=100)
    expected_first_year_amount_fen: int | None = Field(default=None, ge=0)
    membership_tier: str | None = Field(default=None, max_length=64)
    space_type: str | None = Field(default=None, max_length=64)
    seats_needed: int | None = Field(default=None, ge=0)
    area_sqm: Decimal | None = Field(default=None, ge=0, max_digits=12, decimal_places=2)
    expected_move_in_date: date | None = None
    expected_close_date: date | None = None
    lost_reason: str | None = Field(default=None, max_length=2000)
    closed_at: datetime | None = None
    force_reason: str | None = Field(default=None, max_length=2000)
    reason: str | None = Field(default=None, max_length=500)


class MergeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_ids: list[uuid.UUID] = Field(min_length=1, max_length=50)
    reason: str | None = Field(default=None, max_length=500)
