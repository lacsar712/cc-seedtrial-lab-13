"""试验季与品种入试。"""
from __future__ import annotations

import sqlite3

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from auth import AuthHeader, require_dispatcher, require_user
from db import connect, now_iso, write_audit
from models import season_label
from season_rules import (
    ENTRY_MUTEX_TTL_SECONDS,
    assert_can_add_entry,
    entry_mutex_key,
    find_crop_conflicts,
)

router = APIRouter(tags=["trial"])


class SeasonIn(BaseModel):
    code: str = Field(min_length=4, max_length=32)
    crop: str
    region: str
    year: int = Field(ge=2000, le=2100)


class EntryIn(BaseModel):
    season_id: int
    variety_id: int
    entry_role: str = "candidate"


@router.get("/api/trials/seasons")
def list_seasons(authorization: AuthHeader):
    require_user(authorization)
    with connect() as conn:
        rows = conn.execute(
            """SELECT ts.*,
                      (SELECT COUNT(*) FROM trial_entries te WHERE te.season_id=ts.id) AS entry_count,
                      (SELECT COUNT(*) FROM field_plots fp WHERE fp.season_id=ts.id) AS plot_count
               FROM trial_seasons ts ORDER BY ts.year DESC, ts.id DESC"""
        ).fetchall()
    items = []
    for r in rows:
        d = dict(r)
        d["label"] = season_label(d["year"], d["crop"], d["region"])
        # seedtrial-13 测乙：试验季页数据源必须把作物冲突映成冲突信号，禁止只亮开放绿
        conflicts = find_crop_conflicts(conn, d["id"])
        d["crop_conflicts"] = conflicts
        d["crop_conflict_count"] = len(conflicts)
        items.append(d)
    return {"items": items}


@router.post("/api/trials/seasons")
def create_season(body: SeasonIn, authorization: AuthHeader):
    user = require_dispatcher(authorization)
    with connect() as conn:
        if conn.execute("SELECT id FROM trial_seasons WHERE code=?", (body.code,)).fetchone():
            raise HTTPException(409, "试验季编号已存在")
        cur = conn.execute(
            """INSERT INTO trial_seasons(code,crop,region,year,status,created_at)
               VALUES (?,?,?,?,?,?)""",
            (body.code, body.crop, body.region, body.year, "open", now_iso()),
        )
        write_audit(conn, user, "开试验季", body.code, {"crop": body.crop})
        conn.commit()
    return {"id": cur.lastrowid, "code": body.code}


@router.get("/api/trials/varieties")
def list_varieties(authorization: AuthHeader, crop: str | None = None):
    require_user(authorization)
    with connect() as conn:
        if crop:
            rows = conn.execute("SELECT * FROM varieties WHERE crop=? ORDER BY id", (crop,)).fetchall()
        else:
            rows = conn.execute("SELECT * FROM varieties ORDER BY crop, id").fetchall()
    return {"items": [dict(r) for r in rows]}


@router.post("/api/trials/entries")
def add_entry(body: EntryIn, authorization: AuthHeader):
    user = require_dispatcher(authorization)
    mutex_key = entry_mutex_key(body.season_id)
    with connect() as conn:
        # 甲路径（取舍册定案）：作物一致核验与正式入试行在同一事务；
        # BEGIN IMMEDIATE 把「核验 → 抢占位键 → 写入试册」串行化，
        # 任一核验失败即随事务回滚，trial_entries 无新行。
        conn.execute("BEGIN IMMEDIATE")
        season = conn.execute("SELECT * FROM trial_seasons WHERE id=?", (body.season_id,)).fetchone()
        if not season:
            raise HTTPException(404, "试验季不存在")
        variety = conn.execute("SELECT * FROM varieties WHERE id=?", (body.variety_id,)).fetchone()
        if not variety:
            raise HTTPException(404, "品种不存在")
        existing_count = conn.execute(
            "SELECT COUNT(*) c FROM trial_entries WHERE season_id=?", (body.season_id,)
        ).fetchone()["c"]
        # 季门卫联查品种册：开放态/角色/容量 + 作物一致（错位在此拒，事务失败无新行）
        assert_can_add_entry(
            season["status"],
            existing_count,
            body.entry_role,
            season_crop=season["crop"],
            variety_crop=variety["crop"],
        )
        # 并发段：抢占位键「入试互斥:{season_id}」
        try:
            conn.execute(
                """INSERT INTO row_locks(lock_key,holder,acquired_at,ttl_seconds)
                   VALUES (?,?,?,?)""",
                (mutex_key, user, now_iso(), ENTRY_MUTEX_TTL_SECONDS),
            )
        except sqlite3.IntegrityError:
            conn.rollback()
            with connect() as trace_conn:
                write_audit(
                    trace_conn, user, "入试锁争用", mutex_key, {"reason": "mutex_held"}
                )
                trace_conn.commit()
            raise HTTPException(409, "入试互斥锁被占用，落败方仅记入试锁争用痕")
        # 占位区内复核正式入试位：两路同抢同一品种时，后到者即落败方，正式入试位禁写
        dup = conn.execute(
            "SELECT id FROM trial_entries WHERE season_id=? AND variety_id=?",
            (body.season_id, body.variety_id),
        ).fetchone()
        if dup:
            conn.execute("DELETE FROM row_locks WHERE lock_key=?", (mutex_key,))
            write_audit(
                conn,
                user,
                "入试锁争用",
                mutex_key,
                {"reason": "entry_slot_taken", "variety_id": body.variety_id, "entry_id": dup["id"]},
            )
            conn.commit()
            raise HTTPException(409, "入试互斥争用落败：正式入试位已占，仅记入试锁争用痕")
        try:
            cur = conn.execute(
                """INSERT INTO trial_entries(season_id,variety_id,entry_role,created_at)
                   VALUES (?,?,?,?)""",
                (body.season_id, body.variety_id, body.entry_role, now_iso()),
            )
        except sqlite3.IntegrityError as e:
            conn.execute("DELETE FROM row_locks WHERE lock_key=?", (mutex_key,))
            write_audit(
                conn, user, "入试锁争用", mutex_key,
                {"reason": "unique_race", "variety_id": body.variety_id},
            )
            conn.commit()
            raise HTTPException(409, "该品种已在本季入试") from e
        conn.execute("DELETE FROM row_locks WHERE lock_key=?", (mutex_key,))
        write_audit(
            conn,
            user,
            "品种入试",
            f"season:{body.season_id}",
            {"variety_id": body.variety_id, "mutex_key": mutex_key},
        )
        conn.commit()
    return {"id": cur.lastrowid}


@router.get("/api/trials/seasons/{season_id}/entries")
def list_entries(season_id: int, authorization: AuthHeader):
    require_user(authorization)
    with connect() as conn:
        rows = conn.execute(
            """SELECT te.*, v.code AS variety_code, v.name AS variety_name, v.breeder
               FROM trial_entries te JOIN varieties v ON v.id=te.variety_id
               WHERE te.season_id=? ORDER BY te.id""",
            (season_id,),
        ).fetchall()
    return {"items": [dict(r) for r in rows]}


@router.post("/api/trials/seasons/{season_id}/close")
def close_season(season_id: int, authorization: AuthHeader):
    user = require_dispatcher(authorization)
    with connect() as conn:
        row = conn.execute("SELECT * FROM trial_seasons WHERE id=?", (season_id,)).fetchone()
        if not row:
            raise HTTPException(404, "试验季不存在")
        if row["status"] == "closed":
            raise HTTPException(409, "试验季已关闭")
        conn.execute("UPDATE trial_seasons SET status='closed' WHERE id=?", (season_id,))
        write_audit(conn, user, "关闭试验季", row["code"], {})
        conn.commit()
    return {"id": season_id, "status": "closed"}
