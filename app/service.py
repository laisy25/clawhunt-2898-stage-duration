"""业务服务：商机的读、建、改、合并。

写入路径的共同点：**业务行与历史行同一个事务**。``record_change`` 拿到的
``occurred_at`` 来自 ``app.clock.utcnow()``（可冻结），因此阶段历程的时间轴
与「今天」永远是同一个时钟，冻结时间测试才有意义。
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.change_log import record_change
from app.clock import utcnow
from app.errors import conflict, invalid_request, not_found
from app.fields import TRACKED_FIELD_NAMES, snapshot
from app.iam import Principal
from app.models import Opportunity
from app.schemas import MergeRequest, OpportunityCreate, OpportunityPatch
from app.timeutil import iso_utc

OBJECT_TYPE = "crm_opportunity"


# ---- 序列化 ---------------------------------------------------------------


def _iso(value: datetime | None) -> str | None:
    return iso_utc(value)


def serialize_opportunity(opportunity: Opportunity) -> dict[str, Any]:
    return {
        "id": str(opportunity.id),
        "org_id": str(opportunity.org_id),
        "site_id": str(opportunity.site_id) if opportunity.site_id else None,
        "name": opportunity.name,
        "owner_user_id": str(opportunity.owner_user_id) if opportunity.owner_user_id else None,
        "stage": opportunity.stage,
        "win_probability": opportunity.win_probability,
        "expected_first_year_amount_fen": opportunity.expected_first_year_amount_fen,
        "membership_tier": opportunity.membership_tier,
        "space_type": opportunity.space_type,
        "seats_needed": opportunity.seats_needed,
        "area_sqm": float(opportunity.area_sqm) if opportunity.area_sqm is not None else None,
        "expected_move_in_date": (
            opportunity.expected_move_in_date.isoformat()
            if opportunity.expected_move_in_date
            else None
        ),
        "expected_close_date": (
            opportunity.expected_close_date.isoformat()
            if opportunity.expected_close_date
            else None
        ),
        "lost_reason": opportunity.lost_reason,
        "closed_at": _iso(opportunity.closed_at),
        "force_reason": opportunity.force_reason,
        "merged_into_id": (
            str(opportunity.merged_into_id) if opportunity.merged_into_id else None
        ),
        "created_at": _iso(opportunity.created_at),
        "created_by": str(opportunity.created_by) if opportunity.created_by else None,
        "updated_at": _iso(opportunity.updated_at),
        "deleted_at": _iso(opportunity.deleted_at),
        "tracked_fields": list(TRACKED_FIELD_NAMES),
    }


# ---- 读取 -----------------------------------------------------------------


def get_opportunity_or_404(
    session: Session, principal: Principal, opportunity_id: uuid.UUID
) -> Opportunity:
    """按 org 收敛：别的组织的数据一律 404（不泄露存在性），软删除同样 404。"""
    stmt = select(Opportunity).where(
        Opportunity.id == opportunity_id,
        Opportunity.org_id == principal.org_id,
        Opportunity.deleted_at.is_(None),
    )
    opportunity = session.scalars(stmt).one_or_none()
    if opportunity is None:
        raise not_found("商机不存在或不属于当前组织")
    return opportunity


# ---- 创建 -----------------------------------------------------------------


def create_opportunity(
    session: Session, principal: Principal, payload: OpportunityCreate
) -> tuple[Opportunity, uuid.UUID]:
    now = utcnow()
    operation_id = uuid.uuid4()
    opportunity = Opportunity(
        id=uuid.uuid4(),
        org_id=principal.org_id,
        site_id=principal.site_id,
        name=payload.name,
        stage=payload.stage,
        owner_user_id=payload.owner_user_id,
        win_probability=payload.win_probability,
        expected_first_year_amount_fen=payload.expected_first_year_amount_fen,
        membership_tier=payload.membership_tier,
        space_type=payload.space_type,
        seats_needed=payload.seats_needed,
        area_sqm=payload.area_sqm,
        expected_move_in_date=payload.expected_move_in_date,
        expected_close_date=payload.expected_close_date,
        lost_reason=payload.lost_reason,
        closed_at=payload.closed_at,
        force_reason=payload.force_reason,
        created_by=principal.actor_id,
        created_at=now,
        updated_at=now,
    )
    session.add(opportunity)
    session.flush()
    record_change(
        session,
        OBJECT_TYPE,
        opportunity.id,
        "create",
        None,
        snapshot(opportunity),
        principal.actor_id,
        reason=None,
        operation_id=operation_id,
    )
    return opportunity, operation_id


# ---- 更新 -----------------------------------------------------------------


def _coerce(field: str, value: Any) -> Any:
    if value is None:
        return None
    if field == "area_sqm" and isinstance(value, Decimal):
        return value.quantize(Decimal("0.01"))
    return value


def patch_opportunity(
    session: Session,
    principal: Principal,
    opportunity_id: uuid.UUID,
    payload: OpportunityPatch,
) -> tuple[Opportunity, uuid.UUID | None]:
    opportunity = get_opportunity_or_404(session, principal, opportunity_id)

    supplied = payload.model_dump(exclude_unset=True)
    reason = supplied.pop("reason", None)
    if not supplied:
        raise invalid_request(
            "PATCH 至少要包含一个可更新字段",
            {"reason": "empty_patch", "tracked_fields": list(TRACKED_FIELD_NAMES)},
        )

    before = snapshot(opportunity)
    for field, value in supplied.items():
        setattr(opportunity, field, _coerce(field, value))
    after = snapshot(opportunity)

    if before == after:
        # 值没变就不写历史：历史只记录真实发生的字段变化，避免垃圾行。
        return opportunity, None

    now = utcnow()
    opportunity.updated_at = now
    operation_id = uuid.uuid4()
    session.flush()
    record_change(
        session,
        OBJECT_TYPE,
        opportunity.id,
        "update",
        before,
        after,
        principal.actor_id,
        reason=reason,
        operation_id=operation_id,
    )
    return opportunity, operation_id


# ---- 合并 -----------------------------------------------------------------


def merge_opportunities(
    session: Session,
    principal: Principal,
    main_id: uuid.UUID,
    payload: MergeRequest,
) -> dict[str, Any]:
    """合并商机：主记录写 1 条，每个被合并记录各写 1 条，全部共用 operation_id。

    只做归属标记（``merged_into_id``）与留痕，不搬运字段、不动阶段，因此
    两侧的阶段历程都保持原样；字段归并属后续工单，届时应作为一次显式
    update 写进历史，而不是合并时静默覆盖。
    """
    main = get_opportunity_or_404(session, principal, main_id)
    if main.merged_into_id is not None:
        raise conflict(
            "already_merged",
            "该商机已被合并，不能再作为合并主体",
            {"main_id": str(main.id), "merged_into_id": str(main.merged_into_id)},
        )

    source_ids: list[uuid.UUID] = []
    for source_id in payload.source_ids:
        if source_id == main.id:
            raise invalid_request("不能把商机合并进自己", {"source_id": str(source_id)})
        if source_id in source_ids:
            raise invalid_request("source_ids 存在重复项", {"source_id": str(source_id)})
        source_ids.append(source_id)

    sources: list[Opportunity] = []
    for source_id in source_ids:
        source = get_opportunity_or_404(session, principal, source_id)
        if source.merged_into_id is not None:
            raise conflict(
                "already_merged",
                "被合并商机已被合并过",
                {"source_id": str(source.id), "merged_into_id": str(source.merged_into_id)},
            )
        sources.append(source)

    operation_id = uuid.uuid4()
    now = utcnow()

    main_before = snapshot(main)
    main.updated_at = now
    main_after = snapshot(main)
    session.flush()
    record_change(
        session,
        OBJECT_TYPE,
        main.id,
        "merge",
        main_before,
        main_after,
        principal.actor_id,
        reason=payload.reason,
        operation_id=operation_id,
    )

    for source in sources:
        source_before = snapshot(source)
        source.merged_into_id = main.id
        source.updated_at = now
        session.flush()
        source_after = snapshot(source)
        record_change(
            session,
            OBJECT_TYPE,
            source.id,
            "merge",
            source_before,
            source_after,
            principal.actor_id,
            reason=payload.reason,
            operation_id=operation_id,
        )

    return {
        "main_id": str(main.id),
        "merged_ids": [str(source.id) for source in sources],
        "operation_id": str(operation_id),
    }
