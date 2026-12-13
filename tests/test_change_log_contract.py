"""crm_change_log 与 record_change 契约。

工单把表与写入函数定义在企业变更历史工单里，本单按签名写桩。这里锁住：
- 签名逐参数一致（含默认值）；
- create 行只带 after 快照、changes 为空；
- update 行只写真实变化的字段，快照只含 14 个跟踪字段（不带 org/site/创建人等）；
- 历史行对应用角色是追加写（UPDATE/DELETE 被数据库拒绝）。
"""

from __future__ import annotations

import inspect
import uuid
from datetime import timezone

import pytest
from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError

from app.change_log import record_change
from app.fields import TRACKED_FIELD_NAMES, snapshot
from app.models import Opportunity
from tests.conftest import freeze, t


def test_record_change_signature_matches_contract():
    parameters = inspect.signature(record_change).parameters
    assert list(parameters) == [
        "session",
        "object_type",
        "object_id",
        "action",
        "before",
        "after",
        "actor",
        "reason",
        "operation_id",
    ]
    assert parameters["reason"].default is None
    assert parameters["operation_id"].default is None


def test_create_row_has_snapshot_only_and_no_changes(api, raw, db_session):
    freeze(t(0))
    oid = api.create(
        stage="discovery",
        expected_first_year_amount_fen=100000,
        seats_needed=8,
        area_sqm="120.00",
    )["id"]

    from app.models import CrmChangeLog

    row = db_session.query(CrmChangeLog).filter_by(object_id=uuid.UUID(oid)).one()
    assert row.action == "create"
    assert row.before is None
    assert row.changes == []
    assert set(row.after) == set(TRACKED_FIELD_NAMES)
    assert row.after["stage"] == "discovery"
    assert row.after["expected_first_year_amount_fen"] == 100000
    assert row.after["area_sqm"] == "120.00"
    assert row.occurred_at.astimezone(timezone.utc).isoformat().startswith(
        "2026-03-01T01:00:00"
    )
    assert row.org_id == api.org
    assert row.actor_id == api.actor
    assert row.operation_id is not None


def test_update_row_records_only_changed_fields(api, db_session):
    freeze(t(0))
    oid = api.create(stage="discovery", seats_needed=8)["id"]
    api.patch(oid, at=t(1), seats_needed=12, reason="客户扩租")

    from app.models import CrmChangeLog

    rows = (
        db_session.query(CrmChangeLog)
        .filter_by(object_id=uuid.UUID(oid))
        .order_by(CrmChangeLog.seq)
        .all()
    )
    update = rows[-1]
    assert update.action == "update"
    assert update.changes == [
        {"field": "seats_needed", "old": 8, "new": 12, "significant": False}
    ]
    assert update.reason == "客户扩租"
    assert update.after["seats_needed"] == 12
    assert "org_id" not in update.after and "created_at" not in update.after


def test_noop_patch_writes_no_history_and_says_so(api):
    freeze(t(0))
    oid = api.create(stage="discovery", seats_needed=8)["id"]
    response = api.patch(oid, at=t(1), seats_needed=8)
    assert response.status_code == 200
    assert response.headers.get("X-No-Change") == "true"
    assert "X-Operation-Id" not in response.headers
    assert len(api.items(oid)) == 1


def test_patch_rejects_untracked_field(api):
    freeze(t(0))
    oid = api.create(stage="discovery")["id"]
    response = api.patch(oid, at=t(1), site_id=str(uuid.uuid4()))
    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "invalid_request"
    assert any(item["pointer"] == "body.site_id" for item in error["details"]["errors"])
    assert len(api.items(oid)) == 1  # 没有历史行


def test_record_change_can_be_called_directly_with_contract_arguments(db_session, api):
    """真组件替换后，只要表在、签名一致，服务层调用不用改。"""
    freeze(t(0))
    oid = uuid.UUID(api.create(stage="discovery")["id"])
    opportunity = db_session.get(Opportunity, oid)
    before = snapshot(opportunity)
    opportunity.stage = "proposal"
    after = snapshot(opportunity)
    operation_id = uuid.uuid4()

    row = record_change(
        db_session,
        "crm_opportunity",
        oid,
        "update",
        before,
        after,
        api.actor,
        reason="直调契约",
        operation_id=operation_id,
    )
    assert row.action == "update"
    assert row.changes[0]["field"] == "stage"
    assert row.operation_id == operation_id


def test_change_log_is_append_only_for_app_role(api, app_engine):
    freeze(t(0))
    oid = api.create(stage="discovery")["id"]

    with app_engine.connect() as conn:
        with pytest.raises(ProgrammingError) as update_error:
            conn.execute(text("UPDATE crm_change_log SET reason = 'tampered'"))
    assert "permission denied" in str(update_error.value).lower()

    with app_engine.connect() as conn:
        with pytest.raises(ProgrammingError) as delete_error:
            conn.execute(text("DELETE FROM crm_change_log"))
    assert "permission denied" in str(delete_error.value).lower()

    with app_engine.connect() as conn:
        with pytest.raises(ProgrammingError) as truncate_error:
            conn.execute(text("TRUNCATE crm_change_log"))
    assert "permission denied" in str(truncate_error.value).lower()

    # 插入仍然允许：create 行就是应用角色写的
    assert api.items(oid)[0]["action"] == "create"


def test_history_recomputes_changes_when_component_stored_none(api, raw):
    """历史行没有 changes（真组件写入的旧行）时，读侧按快照重算增量。"""
    freeze(t(0))
    oid = api.create(stage="discovery", expected_first_year_amount_fen=100000)["id"]
    raw.insert_change(
        object_id=oid,
        occurred_at=t(1),
        action="update",
        before={"expected_first_year_amount_fen": 100000},
        after={"expected_first_year_amount_fen": 120000},
        changes=[],
    )
    change = api.items(oid)[0]["changes"][0]
    assert change == {
        "field": "expected_first_year_amount_fen",
        "old": 100000,
        "new": 120000,
        "significant": True,
    }
