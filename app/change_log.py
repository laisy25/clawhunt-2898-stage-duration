"""通用变更历史写入 —— 企业变更历史工单的桩。

工单约定：``crm_change_log`` 与
``record_change(session, object_type, object_id, action, before, after, actor,
reason=None, operation_id=None)`` 由企业变更历史工单提供，未合入时按此签名写桩。

桩与真组件的唯一差异：**作用域来源**。真组件从请求上下文取 org/site，
桩按 ``object_type`` 查业务行拿 org/site（查不到再退回快照里的 org/site）。
签名、参数语义、表结构、可空性都与约定一致，接真组件时只替换本文件的
``record_change`` 实现，调用方与读取侧不动。

历史行是「追加写」：应用角色只有 SELECT/INSERT，UPDATE/DELETE 由数据库拒绝
（见 scripts/bootstrap_db.py 的授权），所以阶段历程可以当成不可变事实来推导。
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.clock import utcnow
from app.fields import build_changes
from app.models import CHANGE_ACTIONS, CrmChangeLog, Opportunity

# object_type → (模型, 可用的字段快照)
OBJECT_MODELS: dict[str, Any] = {
    "crm_opportunity": Opportunity,
}


def _resolve_scope(
    session: Session,
    object_type: str,
    object_id: uuid.UUID,
    before: dict[str, Any] | None,
    after: dict[str, Any] | None,
) -> tuple[uuid.UUID, uuid.UUID | None]:
    model = OBJECT_MODELS.get(object_type)
    if model is None:
        raise ValueError(f"未登记的对象类型：{object_type}")
    row = session.get(model, object_id)
    if row is not None:
        return row.org_id, row.site_id
    for snap in (after, before):
        if snap and snap.get("org_id"):
            site = snap.get("site_id")
            return uuid.UUID(str(snap["org_id"])), uuid.UUID(str(site)) if site else None
    raise ValueError(f"{object_type}/{object_id} 既不存在也没有携带 org_id 快照")


def record_change(
    session: Session,
    object_type: str,
    object_id: uuid.UUID,
    action: str,
    before: dict[str, Any] | None,
    after: dict[str, Any] | None,
    actor: uuid.UUID | None,
    reason: str | None = None,
    operation_id: uuid.UUID | None = None,
) -> CrmChangeLog:
    """追加一条变更历史。

    - ``changes`` 只对 ``action='update'`` 计算字段增量；``create`` 的初始值
      由 ``after`` 快照承载（create 不是「变化」），``merge``/``delete`` 只留痕。
    - ``occurred_at`` 落库时间为准（UTC），排序用 ``(occurred_at, seq)``。
    - 同一业务动作（如一次合并写主+被合并两条）传同一个 ``operation_id``。
    """
    if action not in CHANGE_ACTIONS:
        raise ValueError(f"非法 action：{action}")
    if action == "create" and after is None:
        raise ValueError("action=create 必须提供 after 快照")

    org_id, site_id = _resolve_scope(session, object_type, object_id, before, after)
    changes = build_changes(before, after) if action == "update" else []

    row = CrmChangeLog(
        org_id=org_id,
        site_id=site_id,
        object_type=object_type,
        object_id=object_id,
        action=action,
        before=before,
        after=after,
        changes=changes,
        actor_id=actor,
        reason=reason,
        operation_id=operation_id,
        occurred_at=utcnow(),
    )
    session.add(row)
    session.flush()
    return row


def list_changes(
    session: Session,
    org_id: uuid.UUID,
    object_type: str,
    object_id: uuid.UUID,
    *,
    ascending: bool = True,
) -> list[CrmChangeLog]:
    """按 (occurred_at, seq) 取某个对象的历史；seq 是同一时刻的定序依据。"""
    order = (
        (CrmChangeLog.occurred_at.asc(), CrmChangeLog.seq.asc())
        if ascending
        else (CrmChangeLog.occurred_at.desc(), CrmChangeLog.seq.desc())
    )
    stmt = (
        select(CrmChangeLog)
        .where(
            CrmChangeLog.org_id == org_id,
            CrmChangeLog.object_type == object_type,
            CrmChangeLog.object_id == object_id,
        )
        .order_by(*order)
    )
    return list(session.scalars(stmt))
