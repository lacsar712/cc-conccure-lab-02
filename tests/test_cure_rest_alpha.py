# -*- coding: utf-8 -*-
"""失败测甲：落号写口必须原子拨动静置计时器；计时器未动则整笔回滚落号。

复现夹具：浦江拆模台落下编号后，静置计时器表仍是零 ——
现行写口只插编号行（任务明令禁止），本文件先红后绿。
"""
from __future__ import annotations

import pytest

REASON_REST_ZERO = "静置计时器仍是零（未拨动）"

CAST = {"cast_no": "CAST-A01", "mix": "MIX-A01", "cubes": 3}
DEMOLD = {"demold_no": "DEMO-A01", "cast_no": "CAST-A01", "mark_code": "MARK-A01", "note": "浦江落号"}


def _count(conn, table: str) -> int:
    return conn.execute(f"SELECT COUNT(*) AS c FROM {table}").fetchone()["c"]


def test_assign_writes_official_row_and_moves_timer(lab):
    """落号写口：一笔同时写下拆模正式行并拨动静置计时器。"""
    from db import connect
    from services import demolds_svc

    item = demolds_svc.assign_number(dict(DEMOLD), "dispatcher")
    assert item["status"] == "正式"
    assert item["demold_no"] == DEMOLD["demold_no"]
    with connect() as conn:
        timer = conn.execute(
            "SELECT * FROM rest_timer WHERE demold_no=?", (DEMOLD["demold_no"],)
        ).fetchone()
    assert timer is not None, "落号后静置计时器表仍是零：查无计时行"
    assert timer["rest_start"], "计时器字段停零：rest_start 未拨动"
    assert timer["mark_code"] == DEMOLD["mark_code"]


def test_timer_not_moved_rolls_back_whole_assign(lab, monkeypatch):
    """夹具「落号不拨计时器」：计时器未动则整笔回滚，三面同一拒因。"""
    from db import connect
    from services import casts_svc, cure_gate, demolds_svc

    cast = casts_svc.create_item(dict(CAST), "dispatcher")

    def _broken_timer(*args, **kwargs):
        raise RuntimeError("timer driver offline")

    monkeypatch.setattr(demolds_svc, "_start_rest_timer", _broken_timer)

    with connect() as conn:
        demolds_before = _count(conn, "demold_mark")

    with pytest.raises(ValueError) as exc:
        demolds_svc.assign_number(dict(DEMOLD), "dispatcher")
    assert REASON_REST_ZERO in str(exc.value)

    with connect() as conn:
        # 收口一：编号条数不增
        assert _count(conn, "demold_mark") == demolds_before
        # 收口二：计时器字段停零（无计时行）
        assert conn.execute(
            "SELECT COUNT(*) AS c FROM rest_timer WHERE demold_no=?", (DEMOLD["demold_no"],)
        ).fetchone()["c"] == 0

    # 收口三：拒因在拆模详情（落号凭证）
    detail = demolds_svc.intent_of(DEMOLD["mark_code"])
    assert detail is not None
    assert detail["status"] == "已驳回"
    assert detail["reject_reason"] == REASON_REST_ZERO

    # 三面同一拒因：静置进度
    progress = [i for i in cure_gate.rest_progress()["items"] if i["mark_code"] == DEMOLD["mark_code"]]
    assert progress and progress[0]["reject_reason"] == REASON_REST_ZERO
    assert progress[0]["rest_start"] in (None, "")
    # 三面同一拒因：入池待办
    blocked = [b for b in cure_gate.pool_todo()["blocked"] if b["demold_no"] == DEMOLD["demold_no"]]
    assert blocked and blocked[0]["reason"] == REASON_REST_ZERO

    # 浇筑详情看不到已拆徽
    assert casts_svc.get_item(cast["id"])["demolded"] is False


def test_assign_success_shows_demolded_badge_on_cast(lab):
    """落号成功：浇筑详情挂已拆徽（联读正式行 + 计时器）。"""
    from services import casts_svc, demolds_svc

    cast = casts_svc.create_item(dict(CAST), "dispatcher")
    assert casts_svc.get_item(cast["id"])["demolded"] is False
    demolds_svc.assign_number(dict(DEMOLD), "dispatcher")
    assert casts_svc.get_item(cast["id"])["demolded"] is True


def test_rest_reconcile_cross_table_balances(lab):
    """计时器跨表联查账实对账：正式行 ↔ 计时行 一一对应。"""
    from services import cure_gate, demolds_svc

    before = cure_gate.rest_reconcile()
    assert before["balanced"], f"基线账实应平衡: {before}"
    demolds_svc.assign_number(dict(DEMOLD), "dispatcher")
    after = cure_gate.rest_reconcile()
    assert after["officials"] == before["officials"] + 1
    assert after["timers"] == before["timers"] + 1
    assert after["balanced"], f"落号后账实必须平衡: {after}"
    assert not after["missing_timer"] and not after["orphan_timer"]
