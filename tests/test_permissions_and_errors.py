"""错误信封、权限码、组织隔离、软删除、404/405/422。

统一原则：先鉴权后查库（越权看不到资源是否存在）；所有失败响应都是
``{"error": {"code", "message", "details"}}``。
"""

from __future__ import annotations

import uuid

import pytest

from tests.conftest import ACTOR, MERGE, ORG_A, ORG_B, READ, WRITE, Api, freeze, t


def _assert_envelope(response, status: int, code: str) -> dict:
    assert response.status_code == status, response.text
    body = response.json()
    assert set(body) == {"error"}
    error = body["error"]
    assert error["code"] == code
    assert isinstance(error["message"], str) and error["message"]
    assert isinstance(error["details"], dict)
    return error


def test_missing_actor_header_is_401(client):
    response = client.get("/api/crm/opportunities", headers={"X-Org-Id": str(ORG_A)})
    error = _assert_envelope(response, 401, "actor_required")
    assert error["details"] == {}


def test_missing_org_header_is_401(client):
    response = client.get("/api/crm/opportunities", headers={"X-Actor-Id": str(ACTOR)})
    _assert_envelope(response, 401, "actor_required")


def test_malformed_uuid_header_is_422(client):
    response = client.get(
        "/api/crm/opportunities",
        headers={"X-Actor-Id": "not-a-uuid", "X-Org-Id": str(ORG_A)},
    )
    error = _assert_envelope(response, 422, "invalid_request")
    assert error["details"]["header"] == "X-Actor-Id"


def test_missing_read_permission_is_403(client):
    readonly = Api(client, permissions=())
    response = client.get(
        "/api/crm/opportunities", headers=readonly.headers()
    )
    error = _assert_envelope(response, 403, "permission_denied")
    assert error["details"]["required_permission"] == READ


def test_permission_checked_before_existence(client):
    """越权请求随机 UUID 也返回 403，不泄露「不存在」。"""
    response = client.get(
        f"/api/crm/opportunities/{uuid.uuid4()}/stage-history",
        headers=Api(client, permissions=()).headers(),
    )
    _assert_envelope(response, 403, "permission_denied")


def test_write_permission_required_for_create(client):
    creator = Api(client, permissions=(READ,))
    response = client.post(
        "/api/crm/opportunities",
        json={"name": "虚构企业"},
        headers=creator.headers(),
    )
    error = _assert_envelope(response, 403, "permission_denied")
    assert error["details"]["required_permission"] == WRITE


def test_merge_permission_required(api, client):
    freeze(t(0))
    main = api.create()["id"]
    source = api.create()["id"]
    response = client.post(
        f"/api/crm/opportunities/{main}/merge",
        json={"source_ids": [source]},
        headers=Api(client, permissions=(READ, WRITE)).headers(),
    )
    error = _assert_envelope(response, 403, "permission_denied")
    assert error["details"]["required_permission"] == MERGE


def test_other_org_opportunity_is_404(api, client):
    freeze(t(0))
    oid = api.create(stage="discovery")["id"]
    foreign = Api(client, org=ORG_B)
    response = client.get(f"/api/crm/opportunities/{oid}", headers=foreign.headers())
    _assert_envelope(response, 404, "not_found")
    response = client.get(
        f"/api/crm/opportunities/{oid}/stage-history", headers=foreign.headers()
    )
    _assert_envelope(response, 404, "not_found")


def test_soft_deleted_opportunity_is_404(api, raw):
    freeze(t(0))
    oid = api.create(stage="discovery")["id"]
    raw.soft_delete(oid)
    response = api.client.get(f"/api/crm/opportunities/{oid}", headers=api.headers())
    _assert_envelope(response, 404, "not_found")


def test_unknown_opportunity_is_404(api):
    response = api.client.get(
        f"/api/crm/opportunities/{uuid.uuid4()}/history", headers=api.headers()
    )
    _assert_envelope(response, 404, "not_found")


def test_invalid_path_uuid_is_422(api):
    response = api.client.get("/api/crm/opportunities/abc/stage-history", headers=api.headers())
    error = _assert_envelope(response, 422, "invalid_request")
    assert any("opportunity_id" in item["pointer"] for item in error["details"]["errors"])


def test_unknown_route_is_404_envelope(api):
    _assert_envelope(api.client.get("/api/crm/nope", headers=api.headers()), 404, "not_found")


def test_wrong_method_is_405_envelope(api):
    freeze(t(0))
    oid = api.create()["id"]
    response = api.client.put(f"/api/crm/opportunities/{oid}", headers=api.headers())
    _assert_envelope(response, 405, "method_not_allowed")


@pytest.mark.parametrize(
    ("payload", "pointer"),
    [
        ({"name": "x", "unknown_field": 1}, "body.unknown_field"),
        ({"name": "x", "stage": "qualified"}, "body.stage"),
        ({"name": "x", "expected_first_year_amount_fen": -1}, "body.expected_first_year_amount_fen"),
        ({"name": "x", "expected_first_year_amount_fen": 2**63}, "body.expected_first_year_amount_fen"),
        ({"name": "x", "seats_needed": 2**31}, "body.seats_needed"),
        ({"name": "x", "win_probability": 101}, "body.win_probability"),
        ({"name": ""}, "body.name"),
    ],
)
def test_invalid_body_is_422_with_pointer(client, payload, pointer):
    response = client.post(
        "/api/crm/opportunities",
        json=payload,
        headers=Api(client).headers(),
    )
    error = _assert_envelope(response, 422, "invalid_request")
    assert any(item["pointer"] == pointer for item in error["details"]["errors"]), error


@pytest.mark.parametrize(
    ("payload", "pointer"),
    [
        ({"name": None}, "body.name"),
        ({"stage": None}, "body.stage"),
        ({"expected_first_year_amount_fen": 2**63}, "body.expected_first_year_amount_fen"),
        ({"seats_needed": 2**31}, "body.seats_needed"),
    ],
)
def test_invalid_patch_body_is_422_with_pointer(api, payload, pointer):
    """NOT NULL 列传 null、BIGINT/INTEGER 超界都必须是 422，不能落到数据库变 500。"""
    freeze(t(0))
    oid = api.create()["id"]
    response = api.patch(oid, **payload)
    error = _assert_envelope(response, 422, "invalid_request")
    assert any(item["pointer"] == pointer for item in error["details"]["errors"]), error
    assert len(api.items(oid)) == 1  # 没有写出垃圾历史


def test_empty_patch_is_422(api):
    freeze(t(0))
    oid = api.create()["id"]
    response = api.client.patch(f"/api/crm/opportunities/{oid}", json={}, headers=api.headers())
    error = _assert_envelope(response, 422, "invalid_request")
    assert error["details"]["reason"] == "empty_patch"


def test_healthz_reports_ok_and_time(client):
    response = client.get("/healthz")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["now"].endswith("+00:00")


def test_openapi_exposes_spec_and_required_paths(client):
    response = client.get("/openapi.json")
    assert response.status_code == 200
    spec = response.json()
    paths = spec["paths"]
    assert "/api/crm/opportunities/{opportunity_id}/stage-history" in paths
    assert "/api/crm/opportunities/{opportunity_id}/history" in paths
    assert "get" in paths["/api/crm/opportunities/{opportunity_id}/stage-history"]
    params = paths["/api/crm/opportunities/{opportunity_id}/history"]["get"]["parameters"]
    assert {param["name"] for param in params} >= {"limit", "cursor"}
