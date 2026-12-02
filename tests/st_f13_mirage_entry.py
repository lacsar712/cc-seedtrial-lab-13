"""seedtrial-13 · 测乙：试验季页不得把作物冲突映成「可入试」假绿。

试验季页（frontend/js/views/season_view.js）的数据源是
GET /api/trials/seasons（季表行）与 GET /api/dashboard/season/{id}（季看板）。
若错位入试行在册，这两个读口必须把作物冲突显式映成冲突信号（红），
而不是只凭 season.status=='open' 亮「开放入试」绿 pill、把错位行计入健康分。

假绿与测甲分属不同服务读口，本测只盯读口映像，不替写口救齐。
"""
from __future__ import annotations

import json
from pathlib import Path

import db as dbmod

CASE = json.loads(
    (Path(__file__).resolve().parents[1] / "fixtures" / "crop_mismatch_case.json").read_text(encoding="utf-8")
)


def _plant_mismatch(client, auth):
    seasons = client.get("/api/trials/seasons", headers=auth).json()["items"]
    varieties = client.get("/api/trials/varieties", headers=auth).json()["items"]
    season = next(s for s in seasons if s["code"] == CASE["season_code"])
    variety = next(v for v in varieties if v["code"] == CASE["variety_code"])
    with dbmod.connect() as conn:
        cur = conn.execute(
            """INSERT INTO trial_entries(season_id,variety_id,entry_role,created_at)
               VALUES (?,?,?,?)""",
            (season["id"], variety["id"], CASE["entry_role"], dbmod.now_iso()),
        )
        conn.commit()
        entry_id = cur.lastrowid
    return season, variety, entry_id


def test_season_list_row_surfaces_crop_conflict(client, auth):
    """试验季页季表行：作物冲突必须显式计数/明细，禁止纯绿。"""
    season, variety, _ = _plant_mismatch(client, auth)

    rows = client.get("/api/trials/seasons", headers=auth).json()["items"]
    row = next(s for s in rows if s["id"] == season["id"])

    assert row.get("crop_conflict_count", 0) >= 1, "季表行未映出作物冲突（假绿）"
    conflicts = row.get("crop_conflicts") or []
    assert any(c.get("variety_code") == CASE["variety_code"] for c in conflicts)
    assert any(c.get("season_crop") == CASE["season_crop"] and c.get("variety_crop") == CASE["variety_crop"]
               for c in conflicts)


def test_season_board_flags_crop_conflict_and_degrades_health(client, auth):
    """季看板（总览页同源）：冲突明细非空且健康备注必须点出作物不一致。"""
    season, _, _ = _plant_mismatch(client, auth)

    board = client.get(f"/api/dashboard/season/{season['id']}", headers=auth).json()

    conflicts = board.get("crop_conflicts") or []
    assert len(conflicts) >= 1, "季看板未映出作物冲突（假绿）"
    notes = " ".join(board["health"].get("notes") or [])
    assert "作物" in notes, f"健康备注未点作物冲突: {board['health']}"


def test_clean_season_shows_no_crop_conflict(client, auth):
    """无错位行的季必须保持干净信号，防把正常季也映成红。"""
    rows = client.get("/api/trials/seasons", headers=auth).json()["items"]
    for row in rows:
        assert row.get("crop_conflict_count", 0) == 0, row
        assert not (row.get("crop_conflicts") or []), row

    board = client.get(f"/api/dashboard/season/{rows[0]['id']}", headers=auth).json()
    assert board.get("crop_conflicts") == []
