"""文本字段含 NUL（0x00）必须在入口变成 422，不能落库变 500。

PostgreSQL 的 text/varchar 不接受 NUL 字节；pydantic 的 ``str`` 默认会放行。
这组用例锁住「所有可写文本入口都在 schema 层拒绝」，包括变更历史的 ``reason``。
"""

from __future__ import annotations

import pytest

from tests.conftest import Api, freeze, t

TEXT_FIELDS = ("name", "membership_tier", "space_type", "lost_reason", "force_reason")


def _pointers(response) -> list[str]:
    return [item["pointer"] for item in response.json()["error"]["details"]["errors"]]


@pytest.mark.parametrize("field", TEXT_FIELDS)
def test_create_rejects_nul_in_text_field(client, field):
    payload = {"name": "虚构会员企业"}
    payload[field] = "a\x00b"
    response = client.post(
        "/api/crm/opportunities", json=payload, headers=Api(client).headers()
    )
    assert response.status_code == 422, response.text
    assert response.json()["error"]["code"] == "invalid_request"
    assert f"body.{field}" in _pointers(response), response.text


@pytest.mark.parametrize("field", TEXT_FIELDS)
def test_patch_rejects_nul_in_text_field(api, field):
    freeze(t(0))
    oid = api.create()["id"]
    response = api.client.patch(
        f"/api/crm/opportunities/{oid}",
        json={field: "a\x00b"},
        headers=api.headers(),
    )
    assert response.status_code == 422, response.text
    assert response.json()["error"]["code"] == "invalid_request"
    assert f"body.{field}" in _pointers(response), response.text
    assert len(api.items(oid)) == 1  # 没有写出垃圾历史


def test_patch_reason_nul_is_rejected_before_any_write(api):
    freeze(t(0))
    oid = api.create(seats_needed=8)["id"]
    response = api.client.patch(
        f"/api/crm/opportunities/{oid}",
        json={"reason": "a\x00b", "seats_needed": 12},
        headers=api.headers(),
    )
    assert response.status_code == 422, response.text
    assert "body.reason" in _pointers(response), response.text
    assert api.detail(oid)["seats_needed"] == 8  # 同一请求里的其它字段也不能落库
    assert len(api.items(oid)) == 1


def test_merge_reason_nul_is_rejected(api):
    freeze(t(0))
    main = api.create()["id"]
    source = api.create()["id"]
    response = api.merge(main, [source], at=t(1), reason="a\x00b")
    assert response.status_code == 422, response.text
    assert response.json()["error"]["code"] == "invalid_request"
    assert "body.reason" in _pointers(response), response.text
    assert api.detail(source)["merged_into_id"] is None
    assert all(item["action"] != "merge" for item in api.items(main))
