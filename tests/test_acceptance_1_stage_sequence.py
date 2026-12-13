"""验收 1：discovery → proposal → negotiation → proposal → won，stage-history 5 段且顺序正确。

用例名与工单条款一一对应（test_acceptance_1_*）。
"""

from __future__ import annotations

from tests.conftest import ACTOR, Api, OTHER_ACTOR, freeze, t


def test_acceptance_1_five_segments_discovery_proposal_negotiation_proposal_won(api):
    freeze(t(0))
    oid = api.create(stage="discovery")["id"]
    api.set_stage(oid, "proposal", at=t(2), reason="方案已提交")
    api.set_stage(oid, "negotiation", at=t(6), reason="客户进入商务谈判")
    api.set_stage(oid, "proposal", at=t(9), reason="客户要求回退补方案")
    api.set_stage(oid, "won", at=t(15), reason="签约")

    segments = api.stage_history(oid, at=t(17))

    assert [segment["stage"] for segment in segments] == [
        "discovery",
        "proposal",
        "negotiation",
        "proposal",
        "won",
    ]
    assert len(segments) == 5

    # 首段从创建时刻开始（BASE 09:00 +08 = 01:00 UTC），末段未封口
    assert segments[0]["entered_at"].startswith("2026-03-01T01:00:00")
    assert segments[-1]["left_at"] is None

    # 段与段首尾相接：left_at 恒等于下一段 entered_at
    for index in range(len(segments) - 1):
        assert segments[index]["left_at"] == segments[index + 1]["entered_at"]

    # 结算日口径：03-01 / +2 / +6 / +9 / +15，今天 +17
    assert [segment["days_in_stage"] for segment in segments] == [2, 4, 3, 6, 2]

    # 后退进入 proposal 与首次进入是两段（第 2、4 段同名）
    assert segments[1]["stage"] == segments[3]["stage"] == "proposal"


def test_acceptance_1_repeated_stage_is_a_new_segment_not_merged(api):
    """同一阶段第二次进入必须单独成段（工单：后退与重开按实际发生顺序列出）。"""
    freeze(t(0))
    oid = api.create(stage="discovery")["id"]
    api.set_stage(oid, "proposal", at=t(1))
    api.set_stage(oid, "negotiation", at=t(3))
    api.set_stage(oid, "proposal", at=t(5))
    api.set_stage(oid, "negotiation", at=t(8))

    segments = api.stage_history(oid, at=t(10))
    assert [s["stage"] for s in segments] == [
        "discovery",
        "proposal",
        "negotiation",
        "proposal",
        "negotiation",
    ]
    proposal_segments = [s for s in segments if s["stage"] == "proposal"]
    assert len(proposal_segments) == 2
    assert proposal_segments[0]["entered_at"] != proposal_segments[1]["entered_at"]
    assert proposal_segments[0]["left_at"] is not None


def test_acceptance_1_transition_note_is_the_reason(api):
    freeze(t(0))
    oid = api.create(stage="discovery")["id"]
    api.set_stage(oid, "proposal", at=t(1), reason="首次方案评审通过")

    segments = api.stage_history(oid, at=t(2))
    assert segments[0]["note"] is None  # create 行没有 reason
    assert segments[1]["note"] == "首次方案评审通过"


def test_acceptance_1_changed_by_records_actor(api):
    freeze(t(0))
    oid = api.create(stage="discovery")["id"]
    other = Api(api.client, actor=OTHER_ACTOR)
    other.set_stage(oid, "proposal", at=t(1))

    segments = api.stage_history(oid, at=t(2))
    assert segments[0]["changed_by"] == str(ACTOR)
    assert segments[1]["changed_by"] == str(OTHER_ACTOR)


def test_acceptance_1_unchanged_stage_update_creates_no_segment(api):
    """PATCH 里带上同名 stage（其它字段变化）不应制造新段。"""
    freeze(t(0))
    oid = api.create(stage="proposal")["id"]
    response = api.patch(oid, at=t(1), stage="proposal", name="虚构企业改名")
    assert response.status_code == 200, response.text

    segments = api.stage_history(oid, at=t(2))
    assert len(segments) == 1
    assert segments[0]["stage"] == "proposal"
    assert segments[0]["days_in_stage"] == 2


def test_acceptance_1_won_stage_stays_open_even_after_closed_at(api):
    """工单口径：当前阶段 left_at 恒为 null、天数算到今天；关闭事实由 closed_at 表达。"""
    freeze(t(0))
    oid = api.create(stage="discovery")["id"]
    api.set_stage(oid, "won", at=t(2), reason="签约")
    api.patch(oid, at=t(2), closed_at="2026-03-03T18:00:00+08:00")

    detail = api.detail(oid)
    assert detail["closed_at"].startswith("2026-03-03T10:00:00")
    segments = api.stage_history(oid, at=t(9))
    assert [s["stage"] for s in segments] == ["discovery", "won"]
    assert segments[-1]["left_at"] is None
    assert segments[-1]["days_in_stage"] == 7  # 继续累计，不因成交而封口


def test_acceptance_1_naive_closed_at_is_treated_as_utc(api):
    """``closed_at`` 不带偏移时按 UTC 解释，不猜数据库会话的本地时区。"""
    freeze(t(0))
    created = api.create(stage="discovery", closed_at="2026-03-03T18:00:00")
    assert created["closed_at"].startswith("2026-03-03T18:00:00+00:00")

    oid = created["id"]
    response = api.patch(oid, at=t(1), closed_at="2026-03-04T01:00:00")
    assert response.status_code == 200, response.text
    assert response.json()["closed_at"].startswith("2026-03-04T01:00:00+00:00")
