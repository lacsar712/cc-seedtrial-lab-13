"""田间小区布设。"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from auth import AuthHeader, require_dispatcher, require_user
from db import connect, now_iso, write_audit
from season_rules import assert_crop_consistent

router = APIRouter(tags=["plot"])


class PlotIn(BaseModel):
    season_id: int
    entry_id: int
    plot_code: str = Field(min_length=2, max_length=24)
    replicate_no: int = Field(ge=1, le=12)
    plot_role: str = "candidate"
    area_m2: float = Field(gt=0, le=500)


class PlotBatchIn(BaseModel):
    season_id: int
    entry_id: int
    prefix: str
    replicates: int = Field(ge=1, le=6)
    plot_role: str = "candidate"
    area_m2: float = 20.0


def _assert_entry_layout_gate(conn, season_id: int, entry_id: int):
    """小区布设入试闸（seedtrial-13 联改第二闸）：

    入试行↔试验季匹配、季开放、且品种册作物与季作物一致；
    错位入试行（如玉米入水稻季）不得经布设小区变成事实入试。
    """
    row = conn.execute(
        """SELECT te.id AS entry_id,
                  te.season_id AS entry_season_id,
                  ts.status AS season_status,
                  ts.crop AS season_crop,
                  v.crop AS variety_crop,
                  v.code AS variety_code
             FROM trial_entries te
             JOIN trial_seasons ts ON ts.id = te.season_id
             JOIN varieties v ON v.id = te.variety_id
            WHERE te.id = ?""",
        (entry_id,),
    ).fetchone()
    if not row or row["entry_season_id"] != season_id:
        raise HTTPException(400, "入试行与试验季不匹配")
    if row["season_status"] != "open":
        raise HTTPException(409, "试验季不可布设小区")
    assert_crop_consistent(row["season_crop"], row["variety_crop"])
    return row


@router.get("/api/plots")
def list_plots(authorization: AuthHeader, season_id: int | None = None):
    require_user(authorization)
    with connect() as conn:
        if season_id:
            rows = conn.execute(
                """SELECT fp.*, v.code AS variety_code, v.name AS variety_name,
                          v.crop AS variety_crop, ts.crop AS season_crop, te.entry_role
                   FROM field_plots fp
                   JOIN trial_entries te ON te.id=fp.entry_id
                   JOIN varieties v ON v.id=te.variety_id
                   JOIN trial_seasons ts ON ts.id=fp.season_id
                   WHERE fp.season_id=? ORDER BY fp.plot_code""",
                (season_id,),
            ).fetchall()
        else:
            rows = conn.execute(
                """SELECT fp.*, v.code AS variety_code, v.name AS variety_name,
                          v.crop AS variety_crop, ts.crop AS season_crop, te.entry_role
                   FROM field_plots fp
                   JOIN trial_entries te ON te.id=fp.entry_id
                   JOIN varieties v ON v.id=te.variety_id
                   JOIN trial_seasons ts ON ts.id=fp.season_id
                   ORDER BY fp.season_id, fp.plot_code LIMIT 300"""
            ).fetchall()
    return {"items": [dict(r) for r in rows]}


@router.post("/api/plots")
def create_plot(body: PlotIn, authorization: AuthHeader):
    user = require_dispatcher(authorization)
    with connect() as conn:
        _assert_entry_layout_gate(conn, body.season_id, body.entry_id)
        try:
            cur = conn.execute(
                """INSERT INTO field_plots(season_id,entry_id,plot_code,replicate_no,plot_role,area_m2)
                   VALUES (?,?,?,?,?,?)""",
                (body.season_id, body.entry_id, body.plot_code, body.replicate_no, body.plot_role, body.area_m2),
            )
        except Exception as e:
            raise HTTPException(409, "小区编号冲突") from e
        write_audit(conn, user, "布设小区", body.plot_code, {"rep": body.replicate_no})
        conn.commit()
    return {"id": cur.lastrowid, "plot_code": body.plot_code}


@router.post("/api/plots/batch")
def batch_plots(body: PlotBatchIn, authorization: AuthHeader):
    user = require_dispatcher(authorization)
    created = []
    with connect() as conn:
        _assert_entry_layout_gate(conn, body.season_id, body.entry_id)
        for i in range(1, body.replicates + 1):
            code = f"{body.prefix}-{i:02d}"
            cur = conn.execute(
                """INSERT INTO field_plots(season_id,entry_id,plot_code,replicate_no,plot_role,area_m2)
                   VALUES (?,?,?,?,?,?)""",
                (body.season_id, body.entry_id, code, i, body.plot_role, body.area_m2),
            )
            created.append({"id": cur.lastrowid, "plot_code": code})
        write_audit(conn, user, "批量布设小区", body.prefix, {"n": len(created)})
        conn.commit()
    return {"created": created}


@router.get("/api/plots/{plot_id}/summary")
def plot_summary(plot_id: int, authorization: AuthHeader):
    require_user(authorization)
    with connect() as conn:
        plot = conn.execute(
            """SELECT fp.*, v.code AS variety_code, v.name AS variety_name
               FROM field_plots fp
               JOIN trial_entries te ON te.id=fp.entry_id
               JOIN varieties v ON v.id=te.variety_id
               WHERE fp.id=?""",
            (plot_id,),
        ).fetchone()
        if not plot:
            raise HTTPException(404, "小区不存在")
        pheno = conn.execute(
            """SELECT trait_code, AVG(value_num) avg_v, COUNT(*) n
               FROM phenotype_records WHERE plot_id=? GROUP BY trait_code""",
            (plot_id,),
        ).fetchall()
    return {"plot": dict(plot), "traits": [dict(r) for r in pheno]}
