#!/usr/bin/env python3
"""seedtrial-13 · race_st_f13_crop：入试互斥并发双请求脚本。

两路（或 --pressure N 路）并发抢同一「入试互斥:{season_id}」键写入同一正式入试位，
核验：
  1. 正式入试册 trial_entries 恰好 1 行；
  2. 恰好 1 路 200，其余 409；
  3. 落败方各留一条「入试锁争用」审计痕，目标含占位键「入试互斥」；
  4. 争用结束 row_locks 无残留占位键。

用法：
  python3 scripts/race_st_f13_crop.py                # 双请求
  python3 scripts/race_st_f13_crop.py --pressure 120 # P6 压迫（>110）
"""
from __future__ import annotations

import argparse
import os
import sys
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

_db_fd, _db_path = tempfile.mkstemp(prefix="race_st_f13_crop_", suffix=".db")
os.close(_db_fd)
os.environ["SEEDTRIAL_DB"] = _db_path

import db as dbmod  # noqa: E402

dbmod.DB_PATH = Path(_db_path)
dbmod.init_db(force=True)

from fastapi.testclient import TestClient  # noqa: E402
import app as appmod  # noqa: E402


def run(pressure: int) -> int:
    with TestClient(appmod.app) as client:
        token = client.post(
            "/api/auth/login", json={"username": "dispatcher", "password": "seedtrial"}
        ).json()["token"]
        headers = {"Authorization": f"Bearer {token}"}

        season = client.post(
            "/api/trials/seasons",
            headers=headers,
            json={"code": "SQ-RACE-F13", "crop": "水稻", "region": "华南", "year": 2026},
        ).json()
        season_id = season["id"]
        varieties = client.get("/api/trials/varieties", headers=headers).json()["items"]
        variety_id = next(v["id"] for v in varieties if v["code"] == "VN-RY-01")
        key = f"入试互斥:{season_id}"

        statuses: list[int] = []
        if pressure == 2:
            barrier = threading.Barrier(2)

            def fire() -> None:
                barrier.wait()
                r = client.post(
                    "/api/trials/entries",
                    headers=headers,
                    json={"season_id": season_id, "variety_id": variety_id, "entry_role": "candidate"},
                )
                statuses.append(r.status_code)

            threads = [threading.Thread(target=fire) for _ in range(2)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=60)
        else:
            def fire(_idx: int) -> int:
                r = client.post(
                    "/api/trials/entries",
                    headers=headers,
                    json={"season_id": season_id, "variety_id": variety_id, "entry_role": "candidate"},
                )
                return r.status_code

            with ThreadPoolExecutor(max_workers=24) as pool:
                statuses = list(pool.map(fire, range(pressure)))

        with dbmod.connect() as conn:
            entry_n = conn.execute(
                "SELECT COUNT(*) c FROM trial_entries WHERE season_id=? AND variety_id=?",
                (season_id, variety_id),
            ).fetchone()["c"]
            traces = conn.execute(
                "SELECT actor, action, target, detail_json FROM audit_logs "
                "WHERE action LIKE '%入试锁争用%' OR target LIKE '%入试互斥%' ORDER BY id"
            ).fetchall()
            locks = conn.execute(
                "SELECT lock_key, holder FROM row_locks WHERE lock_key LIKE '入试互斥%'"
            ).fetchall()

        wins = [s for s in statuses if s == 200]
        losses = [s for s in statuses if s == 409]
        other = [s for s in statuses if s not in (200, 409)]
        print(f"[race_st_f13_crop] pressure={pressure} key={key}")
        print(f"  HTTP 200 x{len(wins)}  HTTP 409 x{len(losses)}  other={other}")
        print(f"  formal trial_entries rows = {entry_n} (expect 1)")
        print(f"  入试锁争用痕 = {len(traces)} (expect >= {max(pressure - 1, 1)})")
        for t in traces[:5]:
            print(f"    - {t['actor']} {t['action']} -> {t['target']} {t['detail_json']}")
        if len(traces) > 5:
            print(f"    ... 其余 {len(traces) - 5} 条略")
        print(f"  residual mutex locks = {[dict(l) for l in locks]} (expect [])")

        ok = (
            len(wins) == 1
            and not other
            and entry_n == 1
            and len(traces) >= max(pressure - 1, 1)
            and not locks
        )
        print("  VERDICT:", "PASS — 入试互斥生效，落败方仅留争用痕，正式入试位无多写" if ok
              else "FAIL — 无锁双成或争用痕缺失")
        return 0 if ok else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--pressure", type=int, default=2, help="并发请求数（默认 2；P6 压迫用 120）")
    args = parser.parse_args()
    raise SystemExit(run(args.pressure))
