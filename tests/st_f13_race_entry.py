"""seedtrial-13 · 并发段：占位键「入试互斥」争用。

两路并发抢同一「入试互斥」键入试同一品种：
- 正式入试位（trial_entries）只准成一行；
- 落败方仅记入试锁争用痕（audit_logs，动作含「入试锁争用」、目标含「入试互斥」），
  正式入试位禁写；
- P6 压迫：并发请求数目标 > 110，仍只许一行正式入试，争用痕数量与落败方对齐。

注意：并发段独立成测，不写进取舍册（甲/乙）正文。
"""
from __future__ import annotations

import json
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import db as dbmod

CASE = json.loads(
    (Path(__file__).resolve().parents[1] / "fixtures" / "crop_mismatch_case.json").read_text(encoding="utf-8")
)
MUTEX_PREFIX = CASE["mutex_key_prefix"]
PRESSURE_N = 120  # P6 压迫目标 > 110


def _make_race_season(client, auth):
    r = client.post("/api/trials/seasons", headers=auth, json=CASE["race_season"])
    assert r.status_code == 200, r.text
    return r.json()["id"]


def _race_variety_id(client, auth):
    varieties = client.get("/api/trials/varieties", headers=auth).json()["items"]
    return next(v["id"] for v in varieties if v["code"] == CASE["race_variety_code"])


def _entry_count(season_id: int, variety_id: int) -> int:
    with dbmod.connect() as conn:
        return conn.execute(
            "SELECT COUNT(*) c FROM trial_entries WHERE season_id=? AND variety_id=?",
            (season_id, variety_id),
        ).fetchone()["c"]


def _contention_traces():
    with dbmod.connect() as conn:
        return conn.execute(
            """SELECT * FROM audit_logs
               WHERE action LIKE '%入试锁争用%' OR target LIKE '%入试互斥%'
               ORDER BY id"""
        ).fetchall()


def _mutex_rows():
    with dbmod.connect() as conn:
        return conn.execute(
            "SELECT lock_key, holder FROM row_locks WHERE lock_key LIKE ?",
            (f"{MUTEX_PREFIX}%",),
        ).fetchall()


def test_two_races_for_entry_mutex_one_wins_one_trace(client, auth):
    """两路抢「入试互斥」：无锁双成是事故；定案后一成一败、败方留争用痕。"""
    season_id = _make_race_season(client, auth)
    variety_id = _race_variety_id(client, auth)

    statuses: list[int] = []
    barrier = threading.Barrier(2)

    def fire():
        barrier.wait()
        r = client.post(
            "/api/trials/entries",
            headers=auth,
            json={"season_id": season_id, "variety_id": variety_id, "entry_role": "candidate"},
        )
        statuses.append(r.status_code)

    t1 = threading.Thread(target=fire)
    t2 = threading.Thread(target=fire)
    t1.start()
    t2.start()
    t1.join(timeout=30)
    t2.join(timeout=30)

    assert sorted(statuses) == [200, 409], statuses
    assert _entry_count(season_id, variety_id) == 1

    traces = _contention_traces()
    assert len(traces) >= 1, "落败方未记入试锁争用痕"
    assert any(MUTEX_PREFIX in (t["target"] or "") for t in traces)
    # 争用结束后占位键应释放，不留半截锁
    assert _mutex_rows() == []


def test_p6_pressure_over_110_concurrent_entries(client, auth):
    """P6 压迫目标 >110：120 路并发抢同一入试位，正式册仍仅一行，争用痕≥110。"""
    season_id = _make_race_season(client, auth)
    variety_id = _race_variety_id(client, auth)

    def fire(_idx: int) -> int:
        r = client.post(
            "/api/trials/entries",
            headers=auth,
            json={"season_id": season_id, "variety_id": variety_id, "entry_role": "candidate"},
        )
        return r.status_code

    with ThreadPoolExecutor(max_workers=24) as pool:
        statuses = list(pool.map(fire, range(PRESSURE_N)))

    wins = [s for s in statuses if s == 200]
    losses = [s for s in statuses if s == 409]
    assert len(wins) == 1, f"正式入试位出现 {len(wins)} 次成功"
    assert len(losses) == PRESSURE_N - 1
    assert _entry_count(season_id, variety_id) == 1

    traces = _contention_traces()
    # 每个落败方都在同事务内留一条争用痕，119 路落败 = 119 痕（P6 目标 >110）
    assert len(traces) >= PRESSURE_N - 1, f"争用痕 {len(traces)} 条，应与 {PRESSURE_N - 1} 个落败方对齐"
    assert _mutex_rows() == []
