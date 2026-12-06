# -*- coding: utf-8 -*-
"""失败测乙：标养入池只读「已静置」集合；未静置编号不得刷成可入池。

落号意图沉独立凭证、双轨分流：正式 demolds 与计时器未升正前零改；
升正后入池改读已静置集合；零拍历史进只读归档。
"""
from __future__ import annotations

import pytest

REASON_REST_ZERO = "静置计时器仍是零（未拨动）"

DEMOLD = {"demold_no": "DEMO-B01", "cast_no": "CAST-B01", "mark_code": "MARK-B01"}
POOL = {"pool_no": "POOL-B01", "demold_no": "DEMO-B01", "pool_c": 20.0}


def test_pool_rejects_never_assigned_number(lab):
    """未静置编号（从未落号）入池必须被拒，拒因统一。"""
    from services import pools_svc

    with pytest.raises(ValueError) as exc:
        pools_svc.create_item(
            {"pool_no": "POOL-B00", "demold_no": "DEMO-NEVER", "pool_c": 20.0}, "dispatcher"
        )
    assert REASON_REST_ZERO in str(exc.value)


def test_pool_rejects_zero_tick_number(lab, monkeypatch):
    """落号失败（计时器未拨）的编号：入池仍被拒，且与拆模详情同一拒因。"""
    from services import cure_gate, demolds_svc, pools_svc

    def _broken_timer(*args, **kwargs):
        raise RuntimeError("timer driver offline")

    monkeypatch.setattr(demolds_svc, "_start_rest_timer", _broken_timer)
    with pytest.raises(ValueError):
        demolds_svc.assign_number(dict(DEMOLD), "dispatcher")

    with pytest.raises(ValueError) as exc:
        pools_svc.create_item(dict(POOL), "dispatcher")
    assert REASON_REST_ZERO in str(exc.value)

    # 与拆模详情同一拒因
    detail = demolds_svc.intent_of(DEMOLD["mark_code"])
    assert detail["reject_reason"] == REASON_REST_ZERO

    # 零拍历史进只读归档：已驳回凭证仍在册，入池待办可联读同一拒因
    blocked = [b for b in cure_gate.pool_todo()["blocked"] if b["demold_no"] == DEMOLD["demold_no"]]
    assert blocked and blocked[0]["reason"] == REASON_REST_ZERO


def test_pool_accepts_rested_number_after_promotion(lab):
    """升正后入池改读「已静置」集合：落号拨表成功的编号可入池。"""
    from db import connect
    from services import cure_gate, demolds_svc, pools_svc

    demolds_svc.assign_number(dict(DEMOLD), "dispatcher")

    # 入池待办 ready 集合只列已静置编号
    todo = cure_gate.pool_todo()
    assert DEMOLD["demold_no"] in [r["demold_no"] for r in todo["ready"]]

    item = pools_svc.create_item(dict(POOL), "dispatcher")
    assert item["demold_no"] == DEMOLD["demold_no"]

    # 已入池后不再挂在待办 ready
    todo_after = cure_gate.pool_todo()
    assert DEMOLD["demold_no"] not in [r["demold_no"] for r in todo_after["ready"]]

    with connect() as conn:
        row = conn.execute("SELECT * FROM std_pool WHERE pool_no=?", (POOL["pool_no"],)).fetchone()
    assert row is not None
