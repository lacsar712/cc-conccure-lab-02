# -*- coding: utf-8 -*-
"""测试基建：backend 上 sys.path；lab 夹具给每个用例一座独立实验台。"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1] / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))


@pytest.fixture()
def lab(tmp_path, monkeypatch):
    """独立数据目录 + 种子；db 模块级路径按用例改指，拆卸时还原。"""
    monkeypatch.setenv("CONCCURE_DATA", str(tmp_path))
    monkeypatch.setenv("LAB_FRONTEND", str(Path(__file__).resolve().parents[1] / "frontend"))
    import db
    monkeypatch.setattr(db, "DATA", tmp_path)
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "conccure.sqlite3")
    from seed import seed_data
    seed_data()
    return tmp_path
