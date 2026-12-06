# -*- coding: utf-8 -*-
"""争用失败测：同模具双会话双落号，只一路生效。

浦江静置并发双请求脚本：两个登录会话对同一 mark_code 同时点落号。
"""
from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor

import pytest

BODY_A = {"demold_no": "DEMO-R01", "cast_no": "CAST-R01", "mark_code": "MARK-R01", "note": "会话甲"}
BODY_B = {"demold_no": "DEMO-R02", "cast_no": "CAST-R01", "mark_code": "MARK-R01", "note": "会话乙"}


def _post_assign(token: str, body: dict):
    import http_core

    status, payload, _ct = http_core.handle(
        "POST", "/api/demolds/assign", dict(body), {"conccure_session": token}, {}
    )[:3]
    return status, json.loads(payload.decode("utf-8"))


def test_concurrent_same_mark_double_assign_only_one_wins(lab):
    """并发双请求：一成一拒；编号条数只 +1；计时器只一路。"""
    import auth
    from db import connect

    token_a = auth.login("dispatcher", "conccure")
    token_b = auth.login("dispatcher", "conccure")
    assert token_a and token_b and token_a != token_b

    with connect() as conn:
        demolds_before = conn.execute("SELECT COUNT(*) AS c FROM demold_mark").fetchone()["c"]

    with ThreadPoolExecutor(max_workers=2) as pool:
        fut_a = pool.submit(_post_assign, token_a, BODY_A)
        fut_b = pool.submit(_post_assign, token_b, BODY_B)
        results = [fut_a.result(), fut_b.result()]

    codes = sorted(r[0] for r in results)
    assert codes == [200, 400], f"同模具双落号必须只一路: {results}"
    loser = next(r for r in results if r[0] == 400)
    assert "同模具" in loser[1].get("error", "")

    with connect() as conn:
        assert conn.execute("SELECT COUNT(*) AS c FROM demold_mark").fetchone()["c"] == demolds_before + 1
        timers = conn.execute(
            "SELECT * FROM rest_timer WHERE mark_code=?", (BODY_A["mark_code"],)
        ).fetchall()
    assert len(timers) == 1


def test_sequential_second_assign_same_mark_rejected(lab):
    """顺序双点：第二路同模具落号被拒，拒因入凭证。"""
    from db import connect
    from services import demolds_svc

    first = demolds_svc.assign_number(dict(BODY_A), "dispatcher")
    assert first["status"] == "正式"

    with pytest.raises(ValueError) as exc:
        demolds_svc.assign_number(dict(BODY_B), "dispatcher")
    assert "同模具" in str(exc.value)

    with connect() as conn:
        n = conn.execute(
            "SELECT COUNT(*) AS c FROM demold_mark WHERE mark_code=?", (BODY_A["mark_code"],)
        ).fetchone()["c"]
    assert n == 1

    detail = demolds_svc.intent_of(BODY_B["mark_code"])
    assert detail["demold_no"] == BODY_B["demold_no"]
    assert detail["status"] == "已驳回"
    assert "同模具" in detail["reject_reason"]
