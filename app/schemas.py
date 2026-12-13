"""请求/响应契约（输入用 pydantic 严格校验，输出用扁平 dict 稳定字段序）。"""

from __future__ import annotations

import uuid
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

Stage = Literal["discovery", "proposal", "negotiation", "won", "lost"]

# 数据库里金额是 BIGINT、工位等是 INTEGER。超界值必须在入口变成 422，
# 不能等到 flush 时由 PostgreSQL 抛 numeric out of range（那会变成 500）。
MAX_BIGINT = 9_223_372_036_854_775_807
MAX_INTEGER = 2_147_483_647


def _assume_utc(value: datetime | None) -> datetime | None:
    """时间戳入参统一成 aware UTC；不带偏移的按 UTC 解释（不猜本地时区）。"""
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def _reject_nul(value: str | None) -> str | None:
    """PostgreSQL 文本列不接受 NUL（0x00）字节。

    pydantic 的 ``str`` 会放行 ``"a\\x00b"``，直到 flush 才由数据库
    抛 DataError，最终变成 500。文本入口统一在这里拒绝，返回 422。
    """
    if value is not None and "\x00" in value:
        raise ValueError("文本不能包含 NUL（0x00）字符")
    return value


class OpportunityCreate(BaseModel):
    """创建商机。未提供 stage 时默认 discovery（= 首段历程的入口）。"""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=200)
    stage: Stage = "discovery"
    owner_user_id: uuid.UUID | None = None
    win_probability: int | None = Field(default=None, ge=0, le=100)
    expected_first_year_amount_fen: int | None = Field(default=None, ge=0, le=MAX_BIGINT)
    membership_tier: str | None = Field(default=None, max_length=64)
    space_type: str | None = Field(default=None, max_length=64)
    seats_needed: int | None = Field(default=None, ge=0, le=MAX_INTEGER)
    area_sqm: Decimal | None = Field(default=None, ge=0, max_digits=12, decimal_places=2)
    expected_move_in_date: date | None = None
    expected_close_date: date | None = None
    lost_reason: str | None = Field(default=None, max_length=2000)
    closed_at: datetime | None = None
    force_reason: str | None = Field(default=None, max_length=2000)

    @field_validator("closed_at")
    @classmethod
    def _closed_at_utc(cls, value: datetime | None) -> datetime | None:
        return _assume_utc(value)

    @field_validator("name", "membership_tier", "space_type", "lost_reason", "force_reason")
    @classmethod
    def _text_has_no_nul(cls, value: str | None) -> str | None:
        return _reject_nul(value)


class OpportunityPatch(BaseModel):
    """局部更新。``reason`` 不是商机字段，只写进该次变更历史的备注。"""

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=200)
    stage: Stage | None = None
    owner_user_id: uuid.UUID | None = None
    win_probability: int | None = Field(default=None, ge=0, le=100)
    expected_first_year_amount_fen: int | None = Field(default=None, ge=0, le=MAX_BIGINT)
    membership_tier: str | None = Field(default=None, max_length=64)
    space_type: str | None = Field(default=None, max_length=64)
    seats_needed: int | None = Field(default=None, ge=0, le=MAX_INTEGER)
    area_sqm: Decimal | None = Field(default=None, ge=0, max_digits=12, decimal_places=2)
    expected_move_in_date: date | None = None
    expected_close_date: date | None = None
    lost_reason: str | None = Field(default=None, max_length=2000)
    closed_at: datetime | None = None
    force_reason: str | None = Field(default=None, max_length=2000)
    reason: str | None = Field(default=None, max_length=500)

    @field_validator("name", "stage")
    @classmethod
    def _not_null_when_present(cls, value: object, info) -> object:
        """``name``/``stage`` 是 NOT NULL 列，显式传 null 必须 422。

        可选字段用 ``None`` 表达「未提供」；这两个字段没有「清空」语义，
        之前会把 None 写进数据库触发 NotNullViolation，最终变成 500。
        """
        if value is None:
            raise ValueError(f"{info.field_name} 不能为 null")
        return value

    @field_validator("closed_at")
    @classmethod
    def _closed_at_utc(cls, value: datetime | None) -> datetime | None:
        return _assume_utc(value)

    @field_validator("name", "membership_tier", "space_type", "lost_reason", "force_reason", "reason")
    @classmethod
    def _text_has_no_nul(cls, value: str | None) -> str | None:
        return _reject_nul(value)


class MergeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_ids: list[uuid.UUID] = Field(min_length=1, max_length=50)
    reason: str | None = Field(default=None, max_length=500)

    @field_validator("reason")
    @classmethod
    def _text_has_no_nul(cls, value: str | None) -> str | None:
        return _reject_nul(value)
