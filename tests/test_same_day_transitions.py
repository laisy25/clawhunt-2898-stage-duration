"""同一天多次流转、同一时刻多行、以及「阶段流转事件从哪来」的边界。

工单要求把这几件事写成用例：事件来源、同一天多次流转怎么算、跨阶段怎么切分。
"""

from __future__ import annotations

import uuid
from datetime import timedelta

from tests.conftest import BASE, freeze, t


def test_same_day_three_transitions_give_three_zero_day_segments(api):
    """同一天（甚至同一秒）连续流转：每行单独成段，段长 0 天，顺序按 seq。"""
    freeze(t(0))
    oid = api.create(stage="discovery")["id"]
    # 三次流转共用同一冻结时刻 → occurred_at 完全相同，只能靠 seq 定序
    api.set_stage(oid, "proposal", at=t(hours=1))
    api.set_stage(oid, "negotiation", at=t(hours=1))
    api.set_stage(oid, "proposal", at=t(hours=1))

    segments = api.stage_history(oid, at=t(hours=9))
    assert [s["stage"] for s in segments] == ["discovery", "proposal", "negotiation", "proposal"]
    assert [s["days_in_stage"] for s in segments] == [0, 0, 0, 0]
    # 同一时刻的三段互相首尾相接：proposal 与 negotiation 的 entered_at 相同
    assert segments[1]["entered_at"] == segments[1]["left_at"] == segments[2]["entered_at"]
    assert segments[-1]["left_at"] is None
    assert segments[-1]["days_in_stage"] == 0


def test_same_day_different_times_still_zero_days(api):
    freeze(t(0))
    oid = api.create(stage="discovery")["id"]
    api.set_stage(oid, "proposal", at=t(hours=3))  # 12:00
    api.set_stage(oid, "negotiation", at=t(hours=12))  # 21:00

    segments = api.stage_history(oid, at=t(hours=14))  # 23:00
    assert [s["days_in_stage"] for s in segments] == [0, 0, 0]


def test_non_stage_updates_do_not_create_segments(api):
    """改金额/负责人/日期都不产生阶段事件，只产生历史行。"""
    freeze(t(0))
    oid = api.create(stage="discovery")["id"]
    api.patch(oid, at=t(1), expected_first_year_amount_fen=500000, owner_user_id=str(uuid.uuid4()))
    api.patch(oid, at=t(2), seats_needed=12, area_sqm="88.50")
    api.set_stage(oid, "proposal", at=t(3))

    segments = api.stage_history(oid, at=t(4))
    assert [s["stage"] for s in segments] == ["discovery", "proposal"]
    assert [s["days_in_stage"] for s in segments] == [3, 1]
    assert len(api.items(oid)) == 4  # create + 2 次非阶段更新 + 1 次阶段流转


def test_stage_events_ordered_by_seq_when_timestamps_tie(api, raw):
    """同一 occurred_at 的多行历史：按 seq 定序，不因插入顺序错乱。"""
    freeze(t(0))
    oid = api.create(stage="discovery")["id"]

    moment = BASE + timedelta(days=1)
    for stage in ("proposal", "negotiation", "won"):
        raw.insert_change(
            object_id=oid,
            occurred_at=moment,
            action="update",
            before={"stage": "discovery"},
            after={"stage": stage},
            changes=[{"field": "stage", "old": "discovery", "new": stage, "significant": False}],
            reason=f"->{stage}",
        )

    segments = api.stage_history(oid, at=t(1, hours=9))
    assert [s["stage"] for s in segments] == ["discovery", "proposal", "negotiation", "won"]
    assert [s["days_in_stage"] for s in segments] == [1, 0, 0, 0]


def test_legacy_record_without_create_row_is_backfilled(api, raw):
    """历史数据没有 create 行：用最早一次流转的 old 值 + created_at 回填首段。"""
    freeze(t(0))
    oid = api.create(stage="discovery")["id"]
    raw.delete_change(oid, action="create")

    raw.insert_change(
        object_id=oid,
        occurred_at=t(3),
        action="update",
        before={"stage": "discovery"},
        after={"stage": "proposal"},
        changes=[{"field": "stage", "old": "discovery", "new": "proposal", "significant": False}],
    )

    segments = api.stage_history(oid, at=t(5))
    assert [s["stage"] for s in segments] == ["discovery", "proposal"]
    assert segments[0]["note"] == "backfilled_from_created_at"
    assert segments[0]["entered_at"].startswith("2026-03-01T01:00:00")  # = 创建时刻
    assert segments[0]["days_in_stage"] == 3


def test_object_without_any_stage_events_returns_empty_list(api, raw):
    """没有任何阶段证据时不臆造历程（返回空数组）。"""
    freeze(t(0))
    oid = api.create(stage="discovery")["id"]
    raw.delete_change(oid, action="create")
    assert api.stage_history(oid, at=t(1)) == []


def test_merge_rows_do_not_change_stage_history(api):
    freeze(t(0))
    main = api.create(stage="negotiation")["id"]
    source = api.create(stage="proposal")["id"]
    api.merge(main, [source], at=t(2), reason="同一客户两个商机合并")

    main_segments = api.stage_history(main, at=t(3))
    source_segments = api.stage_history(source, at=t(3))
    assert [s["stage"] for s in main_segments] == ["negotiation"]
    assert [s["stage"] for s in source_segments] == ["proposal"]
    assert main_segments[0]["days_in_stage"] == 3
    assert source_segments[0]["days_in_stage"] == 3


def test_stage_history_is_derived_from_change_log_not_stored(api, raw):
    """阶段历程不落库：直接往历史表补一行真实流转，接口立刻反映出来。"""
    freeze(t(0))
    oid = api.create(stage="discovery")["id"]
    assert [s["stage"] for s in api.stage_history(oid, at=t(1))] == ["discovery"]

    raw.insert_change(
        object_id=oid,
        occurred_at=t(1),
        action="update",
        before={"stage": "discovery"},
        after={"stage": "won"},
        changes=[{"field": "stage", "old": "discovery", "new": "won", "significant": False}],
    )
    segments = api.stage_history(oid, at=t(2))
    assert [s["stage"] for s in segments] == ["discovery", "won"]
