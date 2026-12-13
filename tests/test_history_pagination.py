"""变更历史游标分页：默认 20、最大 100、无重无漏、非法游标 400。"""

from __future__ import annotations

import base64

from tests.conftest import freeze, t


def _seed_history(api, count: int) -> str:
    """create + (count-1) 次金额变更，共 count 条历史。"""
    freeze(t(0))
    oid = api.create(stage="discovery", expected_first_year_amount_fen=100000)["id"]
    for index in range(1, count):
        api.set_amount(oid, 100000 + index * 1000, at=t(0, minutes=index))
    return oid


def test_history_default_limit_is_20(api):
    oid = _seed_history(api, 25)
    response = api.history(oid)
    assert response.status_code == 200, response.text
    body = response.json()
    assert len(body["items"]) == 20
    assert body["limit"] == 20
    assert body["next_cursor"]


def test_history_cursor_walks_all_pages_without_gaps_or_duplicates(api):
    oid = _seed_history(api, 45)

    seen_ids: list[str] = []
    cursor = None
    pages = 0
    while True:
        params = {"limit": 20}
        if cursor:
            params["cursor"] = cursor
        response = api.history(oid, **params)
        assert response.status_code == 200, response.text
        body = response.json()
        seen_ids.extend(item["id"] for item in body["items"])
        pages += 1
        cursor = body["next_cursor"]
        if not cursor:
            break
        assert pages < 10

    assert pages == 3
    assert len(seen_ids) == 45
    assert len(set(seen_ids)) == 45

    # 严格倒序：occurred_at 递减，同刻按 seq 递减
    keys = [(item["occurred_at"], item["seq"]) for item in _all_items(api, oid)]
    assert keys == sorted(keys, reverse=True)


def _all_items(api, oid) -> list[dict]:
    items: list[dict] = []
    cursor = None
    while True:
        params = {"limit": 100}
        if cursor:
            params["cursor"] = cursor
        body = api.history(oid, **params).json()
        items.extend(body["items"])
        cursor = body["next_cursor"]
        if not cursor:
            return items


def test_history_limit_max_100(api):
    oid = _seed_history(api, 3)
    response = api.history(oid, limit=100)
    assert response.status_code == 200, response.text


def test_history_limit_over_max_is_422(api):
    oid = _seed_history(api, 2)
    response = api.history(oid, limit=101)
    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "invalid_request"
    assert any(item["pointer"].endswith("limit") for item in error["details"]["errors"])


def test_history_limit_zero_is_422(api):
    oid = _seed_history(api, 2)
    assert api.history(oid, limit=0).status_code == 422


def test_history_invalid_cursor_is_400(api):
    oid = _seed_history(api, 2)
    for cursor in ("not-a-cursor", base64.urlsafe_b64encode(b"nonsense").decode()):
        response = api.history(oid, cursor=cursor)
        assert response.status_code == 400, response.text
        assert response.json()["error"]["code"] == "invalid_cursor"


def test_history_cursor_is_opaque_base64_of_time_and_seq(api):
    oid = _seed_history(api, 22)
    body = api.history(oid).json()
    decoded = base64.urlsafe_b64decode(body["next_cursor"] + "==").decode()
    moment_text, _, seq_text = decoded.rpartition("|")
    assert moment_text.endswith("+00:00")
    assert seq_text.isdigit()
    assert body["items"][-1]["seq"] == int(seq_text)


def test_history_only_contains_this_object(api):
    first = _seed_history(api, 2)
    second = _seed_history(api, 3)
    assert len(_all_items(api, first)) == 2
    assert len(_all_items(api, second)) == 3


def test_history_items_carry_operation_id_and_changes(api):
    oid = _seed_history(api, 2)
    item = api.items(oid)[0]
    assert item["action"] == "update"
    assert item["operation_id"]
    assert item["changes"][0]["field"] == "expected_first_year_amount_fen"
    assert set(item["changes"][0]) == {"field", "old", "new", "significant"}


def test_history_pagination_orders_tied_timestamps_by_seq(api, raw):
    """同一 occurred_at 的多行：游标用 (occurred_at, seq)，翻页不漏不重。"""
    from tests.conftest import BASE

    freeze(t(0))
    oid = api.create(stage="discovery")["id"]
    from datetime import timedelta

    moment = BASE + timedelta(days=1)
    for index in range(4):
        raw.insert_change(
            object_id=oid,
            occurred_at=moment,
            action="update",
            before={"seats_needed": index},
            after={"seats_needed": index + 1},
            changes=[
                {
                    "field": "seats_needed",
                    "old": index,
                    "new": index + 1,
                    "significant": False,
                }
            ],
        )

    first = api.history(oid, limit=2).json()
    second = api.history(oid, limit=2, cursor=first["next_cursor"]).json()
    third = api.history(oid, limit=2, cursor=second["next_cursor"]).json()
    assert third["next_cursor"] is None

    seqs = [item["seq"] for page in (first, second, third) for item in page["items"]]
    assert seqs == [5, 4, 3, 2, 1]  # create 行 seq=1，四条同刻行 seq=2..5
    assert len(set(seqs)) == 5
