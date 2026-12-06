# -*- coding: utf-8 -*-
"""联读门闩 · 混凝土试块养护台。"""
from __future__ import annotations
from typing import Any
from db import connect

# 三面同一拒因（拆模详情 / 静置进度 / 入池待办 共用同一文本）
REASON_REST_ZERO = "静置计时器仍是零（未拨动）"
REASON_DUP_MARK = "同模具已落号，仅一路生效"


def rested_demold_nos() -> set[str]:
    """已静置集合：计时器已拨动（rest_start 非空）的编号。入池闸口只读此集。"""
    with connect() as conn:
        rows = conn.execute(
            "SELECT demold_no FROM rest_timer WHERE rest_start IS NOT NULL AND rest_start != ''"
        ).fetchall()
    return {str(r["demold_no"]) for r in rows}


def demolded_cast_nos() -> set[str]:
    """已拆集合：正式落号且计时器已拨动的浇筑批号（浇筑详情已拆徽联读）。"""
    with connect() as conn:
        rows = conn.execute(
            """
            SELECT d.cast_no AS cast_no FROM demold_mark d
            JOIN rest_timer t ON t.demold_no = d.demold_no
            WHERE d.status='正式' AND t.rest_start IS NOT NULL AND t.rest_start != ''
            """
        ).fetchall()
    return {str(r["cast_no"]) for r in rows}


def rest_progress() -> dict[str, Any]:
    """静置进度：计时行 + 零拍归档（已驳回凭证）统一成一面进度视图。"""
    with connect() as conn:
        timers = [dict(r) for r in conn.execute("SELECT * FROM rest_timer ORDER BY id DESC").fetchall()]
        rejected = [dict(r) for r in conn.execute(
            "SELECT * FROM demold_intent WHERE status='已驳回' ORDER BY id DESC").fetchall()]
    items: list[dict[str, Any]] = []
    for t in timers:
        items.append({
            "demold_no": t["demold_no"],
            "mark_code": t["mark_code"],
            "rest_start": t["rest_start"],
            "status": t["status"],
            "reject_reason": "",
        })
    for r in rejected:
        items.append({
            "demold_no": r["demold_no"],
            "mark_code": r["mark_code"],
            "rest_start": "",
            "status": "未静置",
            "reject_reason": r["reject_reason"] or "",
        })
    return {"title": "静置进度", "items": items}


def pool_todo() -> dict[str, Any]:
    """入池待办：ready 只列已静置集合；blocked 挂与拆模详情同一拒因。"""
    rested = rested_demold_nos()
    with connect() as conn:
        officials = [dict(r) for r in conn.execute(
            "SELECT * FROM demold_mark WHERE status='正式' ORDER BY id DESC").fetchall()]
        pooled = {str(r["demold_no"]) for r in conn.execute("SELECT demold_no FROM std_pool").fetchall()}
        rejected = [dict(r) for r in conn.execute(
            "SELECT * FROM demold_intent WHERE status='已驳回' ORDER BY id DESC").fetchall()]
    ready = [o for o in officials if str(o["demold_no"]) in rested and str(o["demold_no"]) not in pooled]
    blocked = [
        {
            "demold_no": r["demold_no"],
            "mark_code": r["mark_code"],
            "reason": r["reject_reason"] or REASON_REST_ZERO,
        }
        for r in rejected
    ]
    return {"title": "入池待办", "ready": ready, "blocked": blocked}


def rest_reconcile() -> dict[str, Any]:
    """计时器跨表联查账实对账：正式行 ↔ 计时行 一一对应。"""
    with connect() as conn:
        officials = [dict(r) for r in conn.execute(
            "SELECT demold_no, mark_code FROM demold_mark WHERE status='正式'").fetchall()]
        timers = [dict(r) for r in conn.execute(
            "SELECT demold_no, mark_code, rest_start FROM rest_timer").fetchall()]
    timer_by_no = {str(t["demold_no"]): t for t in timers}
    official_nos = {str(o["demold_no"]) for o in officials}
    missing_timer = [
        str(o["demold_no"]) for o in officials
        if str(o["demold_no"]) not in timer_by_no or not timer_by_no[str(o["demold_no"])]["rest_start"]
    ]
    orphan_timer = [no for no in timer_by_no if no not in official_nos]
    return {
        "title": "静置账实对账",
        "officials": len(officials),
        "timers": len(timers),
        "missing_timer": missing_timer,
        "orphan_timer": orphan_timer,
        "balanced": not missing_timer and not orphan_timer,
    }


def snapshot(ref: str = "") -> dict[str, Any]:
    with connect() as conn:
        packs = {
        "casts": conn.execute("SELECT * FROM cast_batch ORDER BY id DESC LIMIT 8").fetchall(),
        "demolds": conn.execute("SELECT * FROM demold_mark ORDER BY id DESC LIMIT 8").fetchall(),
        "pools": conn.execute("SELECT * FROM std_pool ORDER BY id DESC LIMIT 8").fetchall(),
        "fields": conn.execute("SELECT * FROM field_cure ORDER BY id DESC LIMIT 8").fetchall(),
        "breaks": conn.execute("SELECT * FROM break_test ORDER BY id DESC LIMIT 8").fetchall(),
        "grades": conn.execute("SELECT * FROM strength_grade ORDER BY id DESC LIMIT 8").fetchall(),
        "ages": conn.execute("SELECT * FROM age_ledger ORDER BY id DESC LIMIT 8").fetchall(),
        "reports": conn.execute("SELECT * FROM report_issue ORDER BY id DESC LIMIT 8").fetchall(),
        }
    out = {k: [dict(r) for r in rows] for k, rows in packs.items()}
    checks = []
    for k, rows in out.items():
        ok = bool(rows)
        checks.append({
            "title": k,
            "ok": ok,
            "detail": ("已有记录" if ok else "尚无记录") + (f" · 引用={ref}" if ref else ""),
        })
    from services.rules import rules_bundle
    return {
        "ref": ref,
        "pages": out,
        "rules": rules_bundle(),
        "readiness": {
            "summary_zh": "联读齐套概览（基线占位，功能题再钉门闩）",
            "checks": checks,
        },
    }


def triage() -> dict[str, Any]:
    items = []
    snap = snapshot()
    for c in snap["readiness"]["checks"]:
        if not c["ok"]:
            items.append({"kind": "缺册", "ref": c["title"], "text": c["detail"]})
    from services.rules import all_rule_entries
    for e in all_rule_entries():
        if e.get("status") in {"草稿", "试焙", "试煮", "试凝", "试拆", "试配", "失败"}:
            items.append({"kind": "规则提示", "ref": e["slug"], "text": e["hint"]})
    return {"count": len(items), "items": items}


def board() -> dict[str, Any]:
    t = triage()
    from services.rules import rules_bundle
    return {"title": '混凝土试块养护台', "triage": t, "chain": '试块浇筑 → 拆模编号 → 标养入池 → 同条件养护 → 抗压破型 → 强度评定 → 龄期台账 → 报告签发', "rules": rules_bundle()}
