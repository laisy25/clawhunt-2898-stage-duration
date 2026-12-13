"""阶段历程推导 —— 本单的核心算法。

输入只有 ``crm_change_log``（追加写、不可变），不额外维护职位表，因此
「阶段历史」永远可以从历史行重算，不会与商机当前值打架。

口径（每条都有用例固定）：

1. 事件来源
   - ``action='create'`` 的行：``after.stage`` 是初始阶段，进入时刻 = 该行
     ``occurred_at``（创建时写入，等于商机 created_at）。
   - ``action='update'`` 且 ``changes`` 里 ``stage`` 的 old≠new：一次阶段流转，
     进入时刻 = 该行 ``occurred_at``。
   - 其它行（改负责人、改金额、merge、delete）不产生阶段事件。
2. 同一天/同一秒多次流转
   每行都单独成段，不做合并。定序键是 ``(occurred_at, seq)``，``seq`` 是
   BIGINT Identity，所以同一时刻的多条历史也有确定顺序；段长可以为 0 天。
3. 跨阶段切分
   每段是半开区间 ``[entered_at, 下一段 entered_at)``，``left_at`` 取下一段
   的 entered_at。后退（negotiation→proposal）与重开（won→negotiation）各自
   成段，不与历史上同名阶段合并 —— 「第二次进入 proposal」是事实的第二次。
4. 当前阶段
   最后一段 ``left_at=None``，``days_in_stage`` 算到「今天」（见 app.timeutil）。
   即使商机已 won/lost 也不封口：本单口径下阶段不变，停留天数继续累计，
   关闭事实由 ``closed_at`` 字段单独表达。
5. 历史数据没有 create 行
   用最早一条阶段流转行的 old 值 + 商机 ``created_at`` 回填首段，
   note 固定为 ``backfilled_from_created_at``；连一条阶段流转都没有则返回
   空列表（不臆造阶段）。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Iterable

from sqlalchemy.orm import Session

from app.change_log import list_changes
from app.fields import changes_from_snapshots
from app.models import OPPORTUNITY_STAGES, CrmChangeLog, Opportunity
from app.timeutil import days_between, iso_utc

BACKFILL_NOTE = "backfilled_from_created_at"


@dataclass(frozen=True)
class StageEvent:
    stage: str
    at: datetime
    actor_id: uuid.UUID | None
    note: str | None


@dataclass(frozen=True)
class StageSegment:
    stage: str
    entered_at: datetime
    left_at: datetime | None
    days_in_stage: int
    changed_by: uuid.UUID | None
    note: str | None

    def as_dict(self) -> dict[str, Any]:
        return {
            "stage": self.stage,
            "entered_at": iso_utc(self.entered_at),
            "left_at": iso_utc(self.left_at),
            "days_in_stage": self.days_in_stage,
            "changed_by": str(self.changed_by) if self.changed_by else None,
            "note": self.note,
        }


def _row_changes(row: CrmChangeLog) -> list[dict[str, Any]]:
    """历史行的字段增量；缺 ``changes``（真组件写入的旧行）时按快照重算。"""
    stored = row.changes or []
    if stored:
        return list(stored)
    if row.action == "update":
        return changes_from_snapshots(row.before, row.after)
    return []


def _stage_transition(row: CrmChangeLog) -> tuple[str | None, str | None]:
    for item in _row_changes(row):
        if item.get("field") == "stage":
            old = item.get("old")
            new = item.get("new")
            return (old if isinstance(old, str) else None, new if isinstance(new, str) else None)
    return (None, None)


def stage_events(rows: Iterable[CrmChangeLog], opportunity: Opportunity) -> list[StageEvent]:
    """把历史行折算成有序的阶段进入事件。"""
    events: list[StageEvent] = []
    has_create = False
    earliest_old_stage: str | None = None

    for row in rows:
        if row.action == "create":
            stage = (row.after or {}).get("stage")
            if stage in OPPORTUNITY_STAGES:
                has_create = True
                events.append(StageEvent(stage, row.occurred_at, row.actor_id, row.reason))
            continue
        if row.action != "update":
            continue
        old, new = _stage_transition(row)
        if earliest_old_stage is None and old in OPPORTUNITY_STAGES:
            earliest_old_stage = old
        if new in OPPORTUNITY_STAGES and new != old:
            events.append(StageEvent(new, row.occurred_at, row.actor_id, row.reason))

    if not has_create:
        if earliest_old_stage is not None:
            events.insert(
                0,
                StageEvent(
                    earliest_old_stage,
                    opportunity.created_at,
                    opportunity.created_by,
                    BACKFILL_NOTE,
                ),
            )
        else:
            return []
    return events


def segments_from_events(events: list[StageEvent], now: datetime) -> list[StageSegment]:
    segments: list[StageSegment] = []
    for index, event in enumerate(events):
        left_at = events[index + 1].at if index + 1 < len(events) else None
        if left_at is not None and left_at < event.at:
            left_at = event.at
        end = left_at if left_at is not None else now
        segments.append(
            StageSegment(
                stage=event.stage,
                entered_at=event.at,
                left_at=left_at,
                days_in_stage=days_between(event.at, end),
                changed_by=event.actor_id,
                note=event.note,
            )
        )
    return segments


def derive_stage_history(
    session: Session,
    opportunity: Opportunity,
    now: datetime,
) -> list[StageSegment]:
    rows = list_changes(session, opportunity.org_id, "crm_opportunity", opportunity.id)
    return segments_from_events(stage_events(rows, opportunity), now)
