"""HTTP 路由。"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.clock import utcnow
from app.db import get_session
from app.history import DEFAULT_LIMIT, MAX_LIMIT, fetch_history_page
from app.iam import (
    PERMISSION_MERGE,
    PERMISSION_READ,
    PERMISSION_WRITE,
    Principal,
    requires,
)
from app.schemas import MergeRequest, OpportunityCreate, OpportunityPatch
from app.service import (
    OBJECT_TYPE,
    create_opportunity,
    get_opportunity_or_404,
    merge_opportunities,
    patch_opportunity,
    serialize_opportunity,
)
from app.stage_history import derive_stage_history
from app.timeutil import iso_utc

router = APIRouter(prefix="/api/crm/opportunities", tags=["crm-opportunities"])
health_router = APIRouter(tags=["health"])

SessionDep = Annotated[Session, Depends(get_session)]
ReadPrincipal = Annotated[Principal, Depends(requires(PERMISSION_READ))]
WritePrincipal = Annotated[Principal, Depends(requires(PERMISSION_WRITE))]
MergePrincipal = Annotated[Principal, Depends(requires(PERMISSION_MERGE))]


@router.get("", summary="商机列表（最小实现，按 created_at 倒序）")
def list_opportunities(
    principal: ReadPrincipal,
    session: SessionDep,
    limit: int = Query(20, ge=1, le=MAX_LIMIT),
) -> dict:
    from app.models import Opportunity

    rows = (
        session.query(Opportunity)
        .filter(Opportunity.org_id == principal.org_id, Opportunity.deleted_at.is_(None))
        .order_by(Opportunity.created_at.desc())
        .limit(limit)
        .all()
    )
    return {"items": [serialize_opportunity(row) for row in rows]}


@router.post("", status_code=201, summary="创建商机（写一条 create 历史）")
def create(
    payload: OpportunityCreate,
    principal: WritePrincipal,
    session: SessionDep,
    response: Response,
) -> dict:
    opportunity, operation_id = create_opportunity(session, principal, payload)
    response.headers["X-Operation-Id"] = str(operation_id)
    return serialize_opportunity(opportunity)


@router.get("/{opportunity_id}", summary="商机详情")
def detail(opportunity_id: uuid.UUID, principal: ReadPrincipal, session: SessionDep) -> dict:
    return serialize_opportunity(get_opportunity_or_404(session, principal, opportunity_id))


@router.patch("/{opportunity_id}", summary="更新商机（只写真实变化的字段）")
def patch(
    opportunity_id: uuid.UUID,
    payload: OpportunityPatch,
    principal: WritePrincipal,
    session: SessionDep,
    response: Response,
) -> dict:
    opportunity, operation_id = patch_opportunity(session, principal, opportunity_id, payload)
    if operation_id is not None:
        response.headers["X-Operation-Id"] = str(operation_id)
    else:
        response.headers["X-No-Change"] = "true"
    return serialize_opportunity(opportunity)


@router.post("/{opportunity_id}/merge", summary="合并商机（主/被合并各写一条，共用 operation_id）")
def merge(
    opportunity_id: uuid.UUID,
    payload: MergeRequest,
    principal: MergePrincipal,
    session: SessionDep,
    response: Response,
) -> dict:
    result = merge_opportunities(session, principal, opportunity_id, payload)
    response.headers["X-Operation-Id"] = str(result["operation_id"])
    return result


@router.get(
    "/{opportunity_id}/stage-history",
    summary="阶段历程（从 crm_change_log 推导）",
)
def stage_history(
    opportunity_id: uuid.UUID,
    principal: ReadPrincipal,
    session: SessionDep,
) -> list[dict]:
    opportunity = get_opportunity_or_404(session, principal, opportunity_id)
    now = utcnow()
    return [segment.as_dict() for segment in derive_stage_history(session, opportunity, now)]


@router.get("/{opportunity_id}/history", summary="变更历史（游标分页）")
def history(
    opportunity_id: uuid.UUID,
    principal: ReadPrincipal,
    session: SessionDep,
    limit: int = Query(DEFAULT_LIMIT, ge=1, le=MAX_LIMIT),
    cursor: str | None = Query(None, description="上一页返回的 next_cursor"),
) -> dict:
    opportunity = get_opportunity_or_404(session, principal, opportunity_id)
    return fetch_history_page(
        session,
        opportunity.org_id,
        OBJECT_TYPE,
        opportunity.id,
        limit=limit,
        cursor=cursor,
    )


@health_router.get("/healthz", summary="存活探针（含数据库连通性）")
def healthz(session: SessionDep) -> dict:
    session.execute(text("SELECT 1"))
    return {"status": "ok", "now": iso_utc(utcnow())}
