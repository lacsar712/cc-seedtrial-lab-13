"""复现 seedtrial-13：玉米品种入水稻季 —— 三处洞口实录（修复后复跑应全部被拦/映红）。"""
import os, sys, threading, tempfile
from pathlib import Path

ROOT = Path("/workspace")
sys.path.insert(0, str(ROOT / "backend"))

_db_fd, _db_path = tempfile.mkstemp(prefix="repro_f13_", suffix=".db")
os.close(_db_fd)
os.environ["SEEDTRIAL_DB"] = _db_path

import db as dbmod
dbmod.DB_PATH = Path(_db_path)
dbmod.init_db(force=True)

from fastapi.testclient import TestClient
import app as appmod

with TestClient(appmod.app) as c:
    tok = c.post("/api/auth/login", json={"username": "dispatcher", "password": "seedtrial"}).json()["token"]
    H = {"Authorization": f"Bearer {tok}"}
    seasons = c.get("/api/trials/seasons", headers=H).json()["items"]
    rice = next(s for s in seasons if s["crop"] == "水稻")
    varieties = c.get("/api/trials/varieties", headers=H).json()["items"]
    corn = next(v for v in varieties if v["crop"] == "玉米" and "CK" not in v["code"])
    print(f"[夹具] 水稻季 {rice['code']}(id={rice['id']}) × 玉米品种 {corn['code']} {corn['name']}(id={corn['id']})")

    print("\n== 洞口0: 入试写口直撞 ==")
    r = c.post("/api/trials/entries", headers=H,
               json={"season_id": rice["id"], "variety_id": corn["id"], "entry_role": "candidate"})
    print("POST /api/trials/entries ->", r.status_code, r.json())

    print("\n== 洞口1: 错位入试行经小区布设闸放行（de-facto 入试） ==")
    with dbmod.connect() as conn:  # 现网遗留：错位入试行已在册
        cur = conn.execute(
            "INSERT INTO trial_entries(season_id,variety_id,entry_role,created_at) VALUES (?,?,?,?)",
            (rice["id"], corn["id"], "candidate", dbmod.now_iso()))
        conn.commit()
        bad_entry_id = cur.lastrowid
    print("遗留错位入试行 entry_id =", bad_entry_id)
    r = c.post("/api/plots", headers=H,
               json={"season_id": rice["id"], "entry_id": bad_entry_id,
                     "plot_code": "P-BAD-01", "replicate_no": 1, "plot_role": "candidate", "area_m2": 20.0})
    print("POST /api/plots ->", r.status_code, r.json())

    print("\n== 洞口2: 试验季页数据源假绿 ==")
    sl = c.get("/api/trials/seasons", headers=H).json()["items"]
    rice_row = next(s for s in sl if s["id"] == rice["id"])
    print("试验季页行:", {k: rice_row[k] for k in ("code", "status", "entry_count", "plot_count")})
    print("行内作物冲突字段:", [k for k in rice_row if "conflict" in k.lower()] or "无（假绿）")
    board = c.get(f"/api/dashboard/season/{rice['id']}", headers=H).json()
    print("季看板 health:", board["health"], " pipeline.add_entry:", board["pipeline"]["writes"]["add_entry"])
    print("看板作物冲突字段:", [k for k in board if "conflict" in k.lower()] or "无（假绿）")

    print("\n== 洞口3: 两路抢入试无互斥 ==")
    r = c.post("/api/trials/seasons", headers=H,
               json={"code": "SQ-2026C", "crop": "水稻", "region": "华南", "year": 2026})
    sid = r.json()["id"]
    rv = next(v for v in varieties if v["code"] == "VN-RY-01")
    results = []
    def fire(tag):
        rr = c.post("/api/trials/entries", headers=H,
                    json={"season_id": sid, "variety_id": rv["id"], "entry_role": "candidate"})
        results.append((tag, rr.status_code))
    t1, t2 = threading.Thread(target=fire, args=("A",)), threading.Thread(target=fire, args=("B",))
    t1.start(); t2.start(); t1.join(); t2.join()
    print("两路结果:", results)
    audits = c.get("/api/audit/logs", headers=H, params={"limit": 300}).json()["items"]
    traces = [a for a in audits if "争用" in a["action"] or "互斥" in (a["target"] or "")]
    print("入试互斥争用痕:", traces or "无")
    locks = c.get("/api/locks", headers=H).json()["items"]
    print("入试互斥锁痕迹:", [l for l in locks if "入试" in l["lock_key"]] or "无")
