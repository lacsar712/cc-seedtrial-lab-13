"""seedtrial-13 · 测甲：作物不一致禁入试（入试落库正确性 · 甲路径）。

甲路径口径（取舍册定案）：作物一致核验与正式入试行（trial_entries）在同一事务内，
不一致则事务失败、入试册无新行。小区布设服务的入试闸必须联查品种册作物，
错位入试行不得经「布设小区」变成事实入试。

事故夹具：fixtures/crop_mismatch_case.json「玉米品种入水稻季」
（玉米 VN-YM-07 豫密七号 → 水稻季 SQ-2025A）。
"""
from __future__ import annotations

import json
from pathlib import Path

import db as dbmod

FIXTURE_PATH = Path(__file__).resolve().parents[1] / "fixtures" / "crop_mismatch_case.json"
CASE = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))


def _season_and_variety(client, auth, *, season_code=None, variety_code=None):
    seasons = client.get("/api/trials/seasons", headers=auth).json()["items"]
    varieties = client.get("/api/trials/varieties", headers=auth).json()["items"]
    season = next(s for s in seasons if s["code"] == (season_code or CASE["season_code"]))
    variety = next(v for v in varieties if v["code"] == (variety_code or CASE["variety_code"]))
    return season, variety


def _formal_rows(season_id: int, variety_id: int) -> list:
    with dbmod.connect() as conn:
        return conn.execute(
            "SELECT id, season_id, variety_id FROM trial_entries WHERE season_id=? AND variety_id=?",
            (season_id, variety_id),
        ).fetchall()


def _plot_count_for_entry(entry_id: int) -> int:
    with dbmod.connect() as conn:
        return conn.execute(
            "SELECT COUNT(*) c FROM field_plots WHERE entry_id=?", (entry_id,)
        ).fetchone()["c"]


def _plant_legacy_mismatched_entry(season_id: int, variety_id: int) -> int:
    """模拟现网遗留：作物错位的正式入试行已在入试册（分册对读：品种册作物≠季作物）。"""
    with dbmod.connect() as conn:
        cur = conn.execute(
            """INSERT INTO trial_entries(season_id,variety_id,entry_role,created_at)
               VALUES (?,?,?,?)""",
            (season_id, variety_id, CASE["entry_role"], dbmod.now_iso()),
        )
        conn.commit()
        return cur.lastrowid


def test_crop_mismatch_entry_port_writes_no_formal_row(client, auth):
    """盯点：作物不一致仍写入 formal 入试行 —— 甲路径要求同事务失败、零新行。"""
    season, variety = _season_and_variety(client, auth)
    before = len(_formal_rows(season["id"], variety["id"]))

    r = client.post(
        "/api/trials/entries",
        headers=auth,
        json={
            "season_id": season["id"],
            "variety_id": variety["id"],
            "entry_role": CASE["entry_role"],
        },
    )

    assert r.status_code in (400, 409), r.text
    assert "作物" in r.json().get("detail", "")
    assert len(_formal_rows(season["id"], variety["id"])) == before


def test_crop_mismatch_blocked_at_plot_gate_single(client, auth):
    """联改第二闸：错位入试行走单条小区布设必须被作物一致核验拦下，且无小区行。"""
    season, variety = _season_and_variety(client, auth)
    entry_id = _plant_legacy_mismatched_entry(season["id"], variety["id"])

    r = client.post(
        "/api/plots",
        headers=auth,
        json={
            "season_id": season["id"],
            "entry_id": entry_id,
            "plot_code": "P-F13-MIS-01",
            "replicate_no": 1,
            "plot_role": "candidate",
            "area_m2": 20.0,
        },
    )

    assert r.status_code in (400, 409), r.text
    assert _plot_count_for_entry(entry_id) == 0


def test_crop_mismatch_blocked_at_plot_gate_batch(client, auth):
    """联改第二闸：批量布设同样必须联查品种册作物，不得批量放行错位入试。"""
    season, variety = _season_and_variety(client, auth)
    entry_id = _plant_legacy_mismatched_entry(season["id"], variety["id"])

    r = client.post(
        "/api/plots/batch",
        headers=auth,
        json={
            "season_id": season["id"],
            "entry_id": entry_id,
            "prefix": "P-F13-BAD",
            "replicates": 3,
            "plot_role": "candidate",
            "area_m2": 20.0,
        },
    )

    assert r.status_code in (400, 409), r.text
    assert _plot_count_for_entry(entry_id) == 0


def test_same_crop_entry_and_plot_still_pass(client, auth):
    """防过杀：同作物品种的入试与布设维持现网通路。"""
    fresh = CASE["fresh_season"]
    r = client.post("/api/trials/seasons", headers=auth, json=fresh)
    assert r.status_code == 200, r.text
    season_id = r.json()["id"]
    varieties = client.get("/api/trials/varieties", headers=auth, params={"crop": "水稻"}).json()["items"]
    rice = next(v for v in varieties if "CK" not in v["code"])

    r = client.post(
        "/api/trials/entries",
        headers=auth,
        json={"season_id": season_id, "variety_id": rice["id"], "entry_role": "candidate"},
    )
    assert r.status_code == 200, r.text
    entry_id = r.json()["id"]

    r = client.post(
        "/api/plots",
        headers=auth,
        json={
            "season_id": season_id,
            "entry_id": entry_id,
            "plot_code": "P-F13-OK-01",
            "replicate_no": 1,
            "plot_role": "candidate",
            "area_m2": 20.0,
        },
    )
    assert r.status_code == 200, r.text
    assert _plot_count_for_entry(entry_id) == 1
