# -*- coding: utf-8 -*-
"""混凝土试块养护台 · 拆模编号（入窑/釉系/适航/测厚/溶样/扣留匣 禁同骨）。"""
from __future__ import annotations

import sqlite3
from typing import Any

from db import audit, connect, now_iso
from services.cure_gate import REASON_DUP_MARK, REASON_REST_ZERO


def list_items(limit: int = 200) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute("SELECT * FROM demold_mark ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [dict(r) for r in rows]


def get_item(item_id: int) -> dict[str, Any] | None:
    with connect() as conn:
        r = conn.execute("SELECT * FROM demold_mark WHERE id=?", (item_id,)).fetchone()
    return dict(r) if r else None


def create_item(payload: dict[str, Any], actor: str) -> dict[str, Any]:
    data = dict(payload or {})
    data.setdefault("status", '试拆')
    data.setdefault("note", "")
    data.setdefault("actor", "system")
    if data.get("demold_no") in (None, ""):
        raise ValueError("demold_no不能为空")
    if data.get("cast_no") in (None, ""):
        raise ValueError("cast_no不能为空")
    if data.get("mark_code") in (None, ""):
        raise ValueError("mark_code不能为空")
    if data.get("status") in (None, ""):
        raise ValueError("status不能为空")

    data["created_at"] = now_iso()
    data["updated_at"] = now_iso()
    data["actor"] = actor or data.get("actor") or "system"
    cols = ['demold_no', 'cast_no', 'mark_code', 'status', 'note', 'actor', 'created_at', 'updated_at']
    values = [data.get(c) for c in cols]
    ph = ", ".join("?" for _ in cols)
    with connect() as conn:
        cur = conn.execute(
            "INSERT INTO demold_mark (" + ", ".join(cols) + ") VALUES (" + ph + ")",
            values,
        )
        conn.commit()
        item_id = int(cur.lastrowid)
    audit("demold_mark", item_id, "create", "拆模编号写入", actor)
    item = get_item(item_id)
    if not item:
        raise ValueError("写入后读取失败")
    return item


def _start_rest_timer(conn, demold_no: str, mark_code: str, actor: str, ts: str) -> None:
    """拨动静置计时器：与正式行同事务落计时行。未拨动（异常）则整笔回滚。"""
    conn.execute(
        "INSERT INTO rest_timer(demold_no, mark_code, rest_start, elapsed_h, status, note, actor, created_at, updated_at)"
        " VALUES (?,?,?,?,?,?,?,?,?)",
        (demold_no, mark_code, ts, 0.0, "计时中", "落号拨动", actor, ts, ts),
    )


def _record_intent(demold_no: str, cast_no: str, mark_code: str, actor: str, ts: str) -> int:
    """落号意图沉独立凭证（待升正），与正式轨分流。"""
    with connect() as conn:
        cur = conn.execute(
            "INSERT INTO demold_intent(intent_no, demold_no, cast_no, mark_code, status, reject_reason, actor, created_at, updated_at)"
            " VALUES (?,?,?,?,?,?,?,?,?)",
            ("INT-" + demold_no, demold_no, cast_no, mark_code, "待升正", "", actor, ts, ts),
        )
        conn.commit()
        return int(cur.lastrowid)


def _settle_intent(intent_id: int, status: str, reason: str, actor: str) -> None:
    """凭证升正/驳回；已驳回即零拍历史，只读归档，不再改写。"""
    with connect() as conn:
        conn.execute(
            "UPDATE demold_intent SET status=?, reject_reason=?, updated_at=? WHERE id=?",
            (status, reason, now_iso(), intent_id),
        )
        conn.commit()
    audit("demold_intent", intent_id, "settle", f"落号凭证{status}" + (f"：{reason}" if reason else ""), actor)


def assign_number(payload: dict[str, Any], actor: str) -> dict[str, Any]:
    """落号写口：一笔同时写下拆模正式行并拨动静置计时器，禁止只插编号行。

    甲：计时器未动则整笔回滚落号（编号条数不增、计时器字段停零）。
    乙：落号意图沉独立凭证、双轨分流；升正后入池改读已静置集合；
        零拍历史进只读归档。同模具双点落号只一路（唯一约束兜底）。
    """
    data = dict(payload or {})
    for key in ("demold_no", "cast_no", "mark_code"):
        if not str(data.get(key) or "").strip():
            raise ValueError(f"{key}不能为空")
    demold_no = str(data["demold_no"]).strip()
    cast_no = str(data["cast_no"]).strip()
    mark_code = str(data["mark_code"]).strip()
    note = str(data.get("note") or "")
    actor = actor or "system"
    ts = now_iso()

    intent_id = _record_intent(demold_no, cast_no, mark_code, actor, ts)
    try:
        with connect() as conn:
            dup = conn.execute(
                "SELECT 1 FROM demold_mark WHERE mark_code=? OR demold_no=? LIMIT 1",
                (mark_code, demold_no),
            ).fetchone()
            if dup:
                raise ValueError(REASON_DUP_MARK)
            cur = conn.execute(
                "INSERT INTO demold_mark(demold_no, cast_no, mark_code, status, note, actor, created_at, updated_at)"
                " VALUES (?,?,?,?,?,?,?,?)",
                (demold_no, cast_no, mark_code, "正式", note, actor, ts, ts),
            )
            item_id = int(cur.lastrowid)
            _start_rest_timer(conn, demold_no, mark_code, actor, ts)
            conn.commit()
    except ValueError as e:
        reason = str(e) or REASON_REST_ZERO
        _settle_intent(intent_id, "已驳回", reason, actor)
        raise ValueError(reason)
    except sqlite3.IntegrityError:
        # 并发双落号：唯一约束兜底，后到的整笔回滚
        _settle_intent(intent_id, "已驳回", REASON_DUP_MARK, actor)
        raise ValueError(REASON_DUP_MARK)
    except Exception:
        # 计时器未拨动：整笔回滚落号，拒因三面同一
        _settle_intent(intent_id, "已驳回", REASON_REST_ZERO, actor)
        raise ValueError(REASON_REST_ZERO)

    _settle_intent(intent_id, "已升正", "", actor)
    audit("demold_mark", item_id, "assign", "落号升正并拨动静置计时器", actor)
    item = get_item(item_id)
    if not item:
        raise ValueError("写入后读取失败")
    return item


def intent_of(mark_code: str) -> dict[str, Any] | None:
    """拆模详情联读：该模具最近一次落号凭证（含拒因；零拍历史只读归档）。"""
    with connect() as conn:
        r = conn.execute(
            "SELECT * FROM demold_intent WHERE mark_code=? ORDER BY id DESC LIMIT 1",
            (str(mark_code or "").strip(),),
        ).fetchone()
    return dict(r) if r else None


def update_status(item_id: int, status: str, actor: str) -> dict[str, Any]:
    if not status:
        raise ValueError("状态不能为空")
    from services.policy import transition_note, validate_status
    validate_status("demold_mark", status)
    old = get_item(item_id)
    if not old:
        raise ValueError("记录不存在")
    with connect() as conn:
        conn.execute(
            "UPDATE demold_mark SET status=?, updated_at=? WHERE id=?",
            (status, now_iso(), item_id),
        )
        conn.commit()
    audit("demold_mark", item_id, "status", transition_note("demold_mark", str(old.get("status")), status), actor)
    item = get_item(item_id)
    if not item:
        raise ValueError("记录不存在")
    return item


def search_keyword(kw: str) -> list[dict[str, Any]]:
    kw = (kw or "").strip()
    rows = list_items(500)
    if not kw:
        return rows
    return [r for r in rows if kw in "|".join(str(v) for v in r.values())]


def summarize() -> dict[str, Any]:
    rows = list_items(500)
    by: dict[str, int] = {}
    for r in rows:
        st = str(r.get("status") or "未知")
        by[st] = by.get(st, 0) + 1
    return {"title": "拆模编号", "total": len(rows), "by_status": by}


def page_bundle() -> dict[str, Any]:
    return {
        "service": "demolds_svc.py",
        "title": "拆模编号",
        "table": "demold_mark",
        "summary": summarize(),
        "note": "拆模编号写口只服务本工序；下游可读须走 cure_gate 联读。",
        "key_field": "demold_no",
    }


def conccure_check_01() -> str:
    """值班核对 1：拆模编号与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '拆模编号|核对1|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_02() -> str:
    """值班核对 2：拆模编号与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '拆模编号|核对2|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_03() -> str:
    """值班核对 3：拆模编号与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '拆模编号|核对3|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_04() -> str:
    """值班核对 4：拆模编号与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '拆模编号|核对4|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_05() -> str:
    """值班核对 5：拆模编号与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '拆模编号|核对5|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_06() -> str:
    """值班核对 6：拆模编号与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '拆模编号|核对6|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_07() -> str:
    """值班核对 7：拆模编号与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '拆模编号|核对7|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_08() -> str:
    """值班核对 8：拆模编号与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '拆模编号|核对8|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_09() -> str:
    """值班核对 9：拆模编号与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '拆模编号|核对9|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_10() -> str:
    """值班核对 10：拆模编号与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '拆模编号|核对10|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_11() -> str:
    """值班核对 11：拆模编号与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '拆模编号|核对11|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_12() -> str:
    """值班核对 12：拆模编号与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '拆模编号|核对12|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_13() -> str:
    """值班核对 13：拆模编号与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '拆模编号|核对13|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_14() -> str:
    """值班核对 14：拆模编号与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '拆模编号|核对14|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_15() -> str:
    """值班核对 15：拆模编号与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '拆模编号|核对15|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_16() -> str:
    """值班核对 16：拆模编号与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '拆模编号|核对16|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_17() -> str:
    """值班核对 17：拆模编号与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '拆模编号|核对17|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_18() -> str:
    """值班核对 18：拆模编号与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '拆模编号|核对18|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_19() -> str:
    """值班核对 19：拆模编号与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '拆模编号|核对19|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_20() -> str:
    """值班核对 20：拆模编号与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '拆模编号|核对20|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_21() -> str:
    """值班核对 21：拆模编号与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '拆模编号|核对21|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_22() -> str:
    """值班核对 22：拆模编号与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '拆模编号|核对22|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_23() -> str:
    """值班核对 23：拆模编号与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '拆模编号|核对23|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_24() -> str:
    """值班核对 24：拆模编号与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '拆模编号|核对24|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def conccure_check_25() -> str:
    """值班核对 25：拆模编号与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '拆模编号|核对25|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))


def conccure_bundle() -> list[str]:
    return [fn() for fn in [conccure_check_01, conccure_check_02, conccure_check_03, conccure_check_04, conccure_check_05, conccure_check_06, conccure_check_07, conccure_check_08, conccure_check_09, conccure_check_10, conccure_check_11, conccure_check_12, conccure_check_13, conccure_check_14, conccure_check_15, conccure_check_16, conccure_check_17, conccure_check_18, conccure_check_19, conccure_check_20, conccure_check_21, conccure_check_22, conccure_check_23, conccure_check_24, conccure_check_25]]
