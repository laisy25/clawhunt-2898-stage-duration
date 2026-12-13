"""商机「跟踪字段」注册表 —— 变更留痕的唯一事实来源。

只登记工单点名的 14 个字段；未登记字段的改动不写历史（不允许把整张表
的表结构变化悄悄带进历史，也不允许用 ``*`` 泛化）。新增跟踪字段只改
``TRACKED_FIELDS`` 一处，写入、显著性判定、快照序列化、接口输出全部跟随。

金额显著性规则（整数运算，与工单原文一致）：

    |新值 − 旧值| × 5 ≥ 旧值   →  significant = true

即变化幅度 ≥ 20%。用乘法比较而不是浮点除法，避免 0.2 在二进制浮点下
把 119999/100000 判成 20%（实测 0.19999*5 = 0.99995 < 1）。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Literal

# 字段类型：决定快照里怎么序列化、怎么比较
FieldKind = Literal["text", "uuid", "enum", "int", "money", "decimal", "date", "timestamp"]


@dataclass(frozen=True)
class FieldSpec:
    name: str
    kind: FieldKind
    label: str


TRACKED_FIELDS: tuple[FieldSpec, ...] = (
    FieldSpec("name", "text", "商机名称"),
    FieldSpec("owner_user_id", "uuid", "负责人"),
    FieldSpec("stage", "enum", "阶段"),
    FieldSpec("win_probability", "int", "赢单概率"),
    FieldSpec("expected_first_year_amount_fen", "money", "预计首年金额（分）"),
    FieldSpec("membership_tier", "text", "会员等级"),
    FieldSpec("space_type", "text", "空间类型"),
    FieldSpec("seats_needed", "int", "需求工位数"),
    FieldSpec("area_sqm", "decimal", "需求面积（㎡）"),
    FieldSpec("expected_move_in_date", "date", "预计入驻日期"),
    FieldSpec("expected_close_date", "date", "预计签约日期"),
    FieldSpec("lost_reason", "text", "丢单原因"),
    FieldSpec("closed_at", "timestamp", "关闭时间"),
    FieldSpec("force_reason", "text", "强制流转原因"),
)

TRACKED_FIELD_NAMES: tuple[str, ...] = tuple(spec.name for spec in TRACKED_FIELDS)
MONEY_FIELDS: frozenset[str] = frozenset(
    spec.name for spec in TRACKED_FIELDS if spec.kind == "money"
)


class UnknownFieldError(ValueError):
    """出现了不在跟踪范围内的字段：写入侧必须拒绝，不能静默丢弃。"""


def spec_for(name: str) -> FieldSpec:
    for spec in TRACKED_FIELDS:
        if spec.name == name:
            return spec
    raise UnknownFieldError(name)


def is_significant_amount_change(old: int | None, new: int | None) -> bool:
    """金额变化幅度 ≥20%（整数运算）。

    边界口径（有用例固定）：
    - 旧值为 None → 没有基线，False（首次录入金额不算「变化」）；
    - 新值为 None → 无法比较，False（清空另行预警，不在本规则内）；
    - 旧值为 0  → 字面规则 |新−0|×5 ≥ 0 恒成立，所以任何非 0 变化都是 True；
                   业务含义是「从无到有」没有可比基线，仍标记出来供复核。
    - 递减同样适用：100000 → 80000 恰好 20%，标记 True。
    """
    if old is None or new is None:
        return False
    if old == new:
        return False
    return abs(new - old) * 5 >= old


def _normalize_decimal(value: Any) -> str:
    try:
        quantized = Decimal(str(value)).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError) as exc:  # pragma: no cover - 防御
        raise ValueError(f"无法解析为 Decimal: {value!r}") from exc
    return f"{quantized:.2f}"


def serialize_value(spec: FieldSpec, value: Any) -> Any:
    """把 ORM 值转成 JSONB 里稳定可比的表示。"""
    if value is None:
        return None
    if spec.kind == "uuid":
        return str(uuid.UUID(str(value)))
    if spec.kind == "money":
        return int(value)
    if spec.kind == "int":
        return int(value)
    if spec.kind == "decimal":
        return _normalize_decimal(value)
    if spec.kind == "date":
        if isinstance(value, datetime):
            value = value.date()
        if isinstance(value, date):
            return value.isoformat()
        return str(value)
    if spec.kind == "timestamp":
        moment = value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=timezone.utc)
        return moment.astimezone(timezone.utc).isoformat()
    if spec.kind == "enum":
        return str(value)
    return str(value)


def snapshot(source: Any) -> dict[str, Any]:
    """从 ORM 对象或 dict 生成「只含跟踪字段」的快照。"""
    out: dict[str, Any] = {}
    for spec in TRACKED_FIELDS:
        if isinstance(source, dict):
            raw = source.get(spec.name)
        else:
            raw = getattr(source, spec.name, None)
        out[spec.name] = serialize_value(spec, raw)
    return out


def build_changes(before: dict[str, Any] | None, after: dict[str, Any] | None) -> list[dict[str, Any]]:
    """逐字段比对快照，返回增量列表；没有变化返回空列表。

    ``significant`` 只在金额字段上可能为 True，其它字段恒为 False（键始终存在，
    调用方不必区分字段类型）。
    """
    before = before or {}
    after = after or {}
    changes: list[dict[str, Any]] = []
    for spec in TRACKED_FIELDS:
        old = before.get(spec.name)
        new = after.get(spec.name)
        if old == new:
            continue
        item: dict[str, Any] = {"field": spec.name, "old": old, "new": new, "significant": False}
        if spec.kind == "money":
            item["significant"] = is_significant_amount_change(
                None if old is None else int(old),
                None if new is None else int(new),
            )
        changes.append(item)
    return changes


def changes_from_snapshots(before: dict[str, Any] | None, after: dict[str, Any] | None) -> list[dict[str, Any]]:
    """与 ``build_changes`` 同义，供读取侧在历史行缺 ``changes`` 时重算。"""
    return build_changes(before, after)
