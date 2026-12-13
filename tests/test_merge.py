"""合并留痕：主记录与被合并记录各写一条，共用 operation_id；阶段历程不受影响。"""

from __future__ import annotations

import uuid

from tests.conftest import ORG_B, Api, freeze, t


def test_merge_writes_one_row_per_record_sharing_operation_id(api, raw):
    freeze(t(0))
    main = api.create(stage="negotiation", expected_first_year_amount_fen=300000)["id"]
    first = api.create(stage="proposal")["id"]
    second = api.create(stage="discovery")["id"]

    response = api.merge(main, [first, second], at=t(2), reason="同一会员企业两个商机合并")
    assert response.status_code == 200, response.text
    body = response.json()
    operation_id = body["operation_id"]
    assert body["main_id"] == main
    assert body["merged_ids"] == [first, second]
    assert response.headers["X-Operation-Id"] == operation_id

    main_rows = [item for item in api.items(main) if item["action"] == "merge"]
    first_rows = [item for item in api.items(first) if item["action"] == "merge"]
    second_rows = [item for item in api.items(second) if item["action"] == "merge"]
    assert len(main_rows) == 1  # 主记录一条
    assert len(first_rows) == 1  # 被合并记录各一条
    assert len(second_rows) == 1
    assert {row["operation_id"] for row in main_rows + first_rows + second_rows} == {operation_id}
    assert raw.count_rows(main) == 2  # create + merge


def test_merge_marks_source_and_keeps_both_readable(api):
    freeze(t(0))
    main = api.create(stage="negotiation")["id"]
    source = api.create(stage="proposal")["id"]
    api.merge(main, [source], at=t(1), reason="合并")

    source_detail = api.detail(source)
    assert source_detail["merged_into_id"] == main
    assert source_detail["stage"] == "proposal"  # 阶段不因合并被改写
    assert api.detail(main)["merged_into_id"] is None
    # 被合并记录仍可查历史与阶段历程（审计需要）
    assert [s["stage"] for s in api.stage_history(source, at=t(2))] == ["proposal"]


def test_merge_does_not_add_stage_segments(api):
    freeze(t(0))
    main = api.create(stage="negotiation")["id"]
    source = api.create(stage="proposal")["id"]
    api.merge(main, [source], at=t(5), reason="合并")

    assert [s["stage"] for s in api.stage_history(main, at=t(6))] == ["negotiation"]
    assert [s["stage"] for s in api.stage_history(source, at=t(6))] == ["proposal"]
    assert api.stage_history(main, at=t(6))[0]["days_in_stage"] == 6


def test_merge_self_is_422(api):
    freeze(t(0))
    main = api.create()["id"]
    response = api.merge(main, [main], at=t(1))
    assert response.status_code == 422
    assert response.json()["error"]["details"]["source_id"] == main


def test_merge_duplicate_source_is_422(api):
    freeze(t(0))
    main = api.create()["id"]
    source = api.create()["id"]
    response = api.merge(main, [source, source], at=t(1))
    assert response.status_code == 422
    assert "重复" in response.json()["error"]["message"]


def test_merge_already_merged_source_is_409(api):
    freeze(t(0))
    main = api.create()["id"]
    other = api.create()["id"]
    source = api.create()["id"]
    assert api.merge(main, [source], at=t(1)).status_code == 200

    response = api.merge(other, [source], at=t(2))
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "already_merged"


def test_merge_source_from_other_org_is_404(api, client):
    freeze(t(0))
    main = api.create()["id"]
    foreign = Api(client, org=ORG_B).create()["id"]
    response = api.merge(main, [foreign], at=t(1))
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"


def test_merge_uses_one_operation_id_for_the_whole_request(api):
    freeze(t(0))
    main = api.create()["id"]
    sources = [api.create()["id"] for _ in range(3)]
    body = api.merge(main, sources, at=t(1)).json()
    rows = [item for item in api.items(main) if item["action"] == "merge"]
    assert len(rows) == 1
    assert rows[0]["operation_id"] == body["operation_id"]
    assert uuid.UUID(body["operation_id"]).version == 4
