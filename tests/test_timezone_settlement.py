"""时区与结算日边界（接口级）。

入库时间戳一律 UTC；「天数」按业务时区的结算日切分（口径 B，见 app/timeutil.py）。
同一组绝对时刻，在 Asia/Shanghai 与 UTC 下可能落在不同的结算日 —— 这些用例
就是把这个差异钉住，避免以后有人把时区当成装饰品。
"""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from tests.conftest import freeze, t

SHANGHAI = ZoneInfo("Asia/Shanghai")


def test_business_day_split_at_local_midnight(api):
    # 03-01 23:59 进入，03-02 00:01 流转 → 首段 1 天
    freeze(datetime(2026, 3, 1, 23, 59, tzinfo=SHANGHAI))
    oid = api.create(stage="discovery")["id"]
    api.set_stage(oid, "proposal", at=datetime(2026, 3, 2, 0, 1, tzinfo=SHANGHAI))

    segments = api.stage_history(oid, at=datetime(2026, 3, 2, 9, 0, tzinfo=SHANGHAI))
    assert [s["days_in_stage"] for s in segments] == [1, 0]
    assert segments[0]["left_at"] == segments[1]["entered_at"]


def test_same_instants_under_utc_business_tz_are_same_day(api, monkeypatch):
    """同一组绝对时刻在 UTC 结算日下不跨日 → 0 天，证明切分随业务时区变。"""
    monkeypatch.setenv("CRM_BUSINESS_TZ", "UTC")
    # 上海 03-01 23:59 = UTC 03-01 15:59；上海 03-02 00:01 = UTC 03-01 16:01
    freeze(datetime(2026, 3, 1, 15, 59, tzinfo=ZoneInfo("UTC")))
    oid = api.create(stage="discovery")["id"]
    api.set_stage(oid, "proposal", at=datetime(2026, 3, 1, 16, 1, tzinfo=ZoneInfo("UTC")))

    segments = api.stage_history(oid, at=datetime(2026, 3, 1, 23, 0, tzinfo=ZoneInfo("UTC")))
    assert [s["days_in_stage"] for s in segments] == [0, 0]


def test_api_timestamps_are_utc_regardless_of_business_tz(api):
    freeze(t(0))
    oid = api.create(stage="discovery")["id"]
    api.set_stage(oid, "proposal", at=t(1))

    segments = api.stage_history(oid, at=t(3))
    for segment in segments:
        for key in ("entered_at", "left_at"):
            if segment[key] is not None:
                assert segment[key].endswith("+00:00"), segment


def test_changing_business_tz_does_not_rewrite_timestamps(api, monkeypatch):
    """时区只影响「天数」，不改写已落库的时刻。

    同一组绝对时刻：上海 03-01 23:59 进入、03-02 00:01 离开 → 1 天；
    纽约下这两个时刻是 03-01 10:59 与 11:01，同一天 → 0 天。
    """
    freeze(datetime(2026, 3, 1, 23, 59, tzinfo=SHANGHAI))
    oid = api.create(stage="discovery")["id"]
    api.set_stage(oid, "proposal", at=datetime(2026, 3, 2, 0, 1, tzinfo=SHANGHAI))

    before = api.stage_history(oid, at=datetime(2026, 3, 2, 9, 0, tzinfo=SHANGHAI))
    monkeypatch.setenv("CRM_BUSINESS_TZ", "America/New_York")
    after = api.stage_history(oid, at=datetime(2026, 3, 2, 9, 0, tzinfo=SHANGHAI))
    assert before[0]["entered_at"] == after[0]["entered_at"]
    assert before[0]["left_at"] == after[0]["left_at"]
    assert before[0]["days_in_stage"] == 1
    assert after[0]["days_in_stage"] == 0


def test_default_business_tz_is_asia_shanghai(monkeypatch):
    monkeypatch.delenv("CRM_BUSINESS_TZ", raising=False)
    monkeypatch.delenv("APP_TIMEZONE", raising=False)
    from app.settings import business_tz

    assert str(business_tz()) == "Asia/Shanghai"
