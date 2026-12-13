"""验收 3：days_in_stage 与冻结时间推进的天数一致。

冻结时钟用 ``CRM_NOW``（见 app/clock.py）；「今天」与历史时间戳同一个时钟，
所以这些断言是精确相等，不是「大于等于」。
"""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from app.timeutil import business_date, days_between
from tests.conftest import freeze, t

SHANGHAI = ZoneInfo("Asia/Shanghai")


def test_acceptance_3_days_in_stage_matches_frozen_clock_advance(api):
    freeze(t(0))
    oid = api.create(stage="discovery")["id"]
    api.set_stage(oid, "proposal", at=t(1))
    api.set_stage(oid, "negotiation", at=t(4))

    # 冻结在 +4 天：discovery 1 天、proposal 3 天、negotiation 0 天
    segments = api.stage_history(oid, at=t(4))
    assert [s["days_in_stage"] for s in segments] == [1, 3, 0]

    # 每推进 1 天，当前段的 days_in_stage 恰好 +1（未来时间不被倒算）
    for delta in (5, 6, 7, 30):
        advanced = api.stage_history(oid, at=t(delta))
        assert advanced[-1]["days_in_stage"] == delta - 4, f"+{delta} 天时当前段天数不对"
        assert advanced[0]["days_in_stage"] == 1  # 已封口段不随时间变化
        assert advanced[1]["days_in_stage"] == 3


def test_acceptance_3_closed_segment_freezes_at_left_at(api):
    """已离开的阶段不再增长：把今天推到很远的将来，第一段仍是 2 天。"""
    freeze(t(0))
    oid = api.create(stage="discovery")["id"]
    api.set_stage(oid, "proposal", at=t(2))

    far_future = api.stage_history(oid, at=t(200))
    assert far_future[0]["days_in_stage"] == 2
    assert far_future[0]["left_at"] is not None
    assert far_future[-1]["days_in_stage"] == 198


def test_acceptance_3_same_day_is_zero_days(api):
    freeze(t(0))
    oid = api.create(stage="discovery")["id"]
    api.set_stage(oid, "proposal", at=t(hours=9))  # 同一天 18:00

    segments = api.stage_history(oid, at=t(hours=14))  # 当天 23:00
    assert segments[0]["days_in_stage"] == 0
    assert segments[1]["days_in_stage"] == 0


def test_acceptance_3_crossing_local_midnight_counts_one_day(api):
    """结算日边界：同一天 23:59 进入，次日 00:01 就是 1 天（口径 B，见 README）。"""
    freeze(t(0, hours=14, minutes=59))  # 2026-03-01 23:59 +08
    oid = api.create(stage="discovery")["id"]

    morning = api.stage_history(oid, at=t(1, hours=0, minutes=1))  # 03-02 00:01 +08
    assert morning[0]["days_in_stage"] == 1


def test_acceptance_3_clock_skew_into_the_future_is_clamped_to_zero(api):
    """历史时间戳晚于「今天」（时钟回拨/补录）时不返回负数。"""
    freeze(t(5))
    oid = api.create(stage="proposal")["id"]
    segments = api.stage_history(oid, at=t(2))
    assert segments[0]["days_in_stage"] == 0


@pytest.mark.parametrize(
    ("start", "end", "expected"),
    [
        ("2026-03-01T09:00:00+08:00", "2026-03-02T09:00:00+08:00", 1),
        ("2026-03-01T09:00:00+08:00", "2026-03-01T23:59:59+08:00", 0),
        ("2026-03-01T23:59:59+08:00", "2026-03-02T00:00:00+08:00", 1),
        ("2026-03-01T00:00:00+08:00", "2026-03-31T23:00:00+08:00", 30),
        ("2026-03-02T09:00:00+08:00", "2026-03-01T09:00:00+08:00", 0),
    ],
)
def test_acceptance_3_days_between_table(start, end, expected):
    assert days_between(datetime.fromisoformat(start), datetime.fromisoformat(end)) == expected


def test_acceptance_3_business_date_uses_configured_timezone(monkeypatch):
    """同一时刻在上海与 UTC 属于不同结算日：时区不是装饰品。"""
    moment = datetime.fromisoformat("2026-03-01T23:30:00+00:00")
    assert business_date(moment).isoformat() == "2026-03-02"  # 上海 03-02 07:30
    monkeypatch.setenv("CRM_BUSINESS_TZ", "UTC")
    assert business_date(moment).isoformat() == "2026-03-01"


def test_acceptance_3_dst_day_still_counts_as_one_business_day(monkeypatch):
    """America/New_York 2026-03-08 只有 23 小时，跨该日仍应算 1 天。"""
    monkeypatch.setenv("CRM_BUSINESS_TZ", "America/New_York")
    start = datetime.fromisoformat("2026-03-08T00:30:00-05:00")
    end = datetime.fromisoformat("2026-03-09T00:30:00-04:00")
    assert (end - start).total_seconds() == 23 * 3600
    assert days_between(start, end) == 1
