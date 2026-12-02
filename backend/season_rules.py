"""试验季业务规则：入试门槛、小区重复、性状齐套与发证前置。"""
from __future__ import annotations

import sqlite3

from fastapi import HTTPException

from models import TRAIT_CODES


MIN_REPLICATES = 2
MIN_CANDIDATE_ENTRIES = 1
MIN_PHENO_ROWS_FOR_SEAL = 5
MIN_TRAIT_KINDS_FOR_SEAL = 3

# seedtrial-13：入试互斥占位键前缀（并发段独立约定，不入取舍册正文）
ENTRY_MUTEX_KEY_PREFIX = "入试互斥"
ENTRY_MUTEX_TTL_SECONDS = 300


def entry_mutex_key(season_id: int) -> str:
    """入试班互斥占位键：每季一把，两路并发抢同一键。"""
    return f"{ENTRY_MUTEX_KEY_PREFIX}:{season_id}"


def assert_crop_consistent(season_crop: str | None, variety_crop: str | None) -> None:
    """作物一致闸（品种册联查后的唯一判据）：作物字段与入试行错位即拒。"""
    if season_crop != variety_crop:
        raise HTTPException(400, "品种作物与试验季作物不一致，禁止入试")


def find_crop_conflicts(conn: sqlite3.Connection, season_id: int) -> list[dict]:
    """分册对读：trial_entries 入试登记行 JOIN varieties 品种册 JOIN trial_seasons 季册，

    找出品种作物与季作物错位的正式入试行（现网遗留/旁路写入均在此显形）。
    """
    rows = conn.execute(
        """SELECT te.id AS entry_id,
                  te.entry_role AS entry_role,
                  v.id AS variety_id,
                  v.code AS variety_code,
                  v.name AS variety_name,
                  v.crop AS variety_crop,
                  ts.crop AS season_crop,
                  ts.code AS season_code
             FROM trial_entries te
             JOIN varieties v ON v.id = te.variety_id
             JOIN trial_seasons ts ON ts.id = te.season_id
            WHERE te.season_id = ? AND v.crop != ts.crop
            ORDER BY te.id""",
        (season_id,),
    ).fetchall()
    return [dict(r) for r in rows]


def crop_conflict_note(conflicts: list[dict]) -> str:
    codes = "、".join(c["variety_code"] for c in conflicts[:8])
    return f"作物不一致入试行 {len(conflicts)} 条（{codes}），禁止入试/布设，须清退或对齐作物"


def assert_can_add_entry(
    season_status: str,
    existing_count: int,
    role: str,
    season_crop: str | None = None,
    variety_crop: str | None = None,
) -> None:
    if season_status != "open":
        raise HTTPException(409, "试验季非开放态，禁止入试")
    if role not in ("candidate", "check", "border"):
        raise HTTPException(400, "入试角色非法")
    if existing_count > 80:
        raise HTTPException(409, "单季入试品种过多")
    # seedtrial-13：季门卫联查品种册作物，作物不一致禁入试（甲路径同事务核验）
    if season_crop is not None and variety_crop is not None:
        assert_crop_consistent(season_crop, variety_crop)


def assert_plot_layout(replicate_no: int, area_m2: float, plot_role: str) -> None:
    if replicate_no < 1 or replicate_no > 12:
        raise HTTPException(400, "重复号超出范围")
    if area_m2 <= 0 or area_m2 > 500:
        raise HTTPException(400, "小区面积不合理")
    if plot_role not in ("candidate", "check", "border"):
        raise HTTPException(400, "小区角色非法")


def assert_ready_for_dus_seal(pheno_count: int, trait_kinds: int, replicate_groups: int) -> None:
    if pheno_count < MIN_PHENO_ROWS_FOR_SEAL:
        raise HTTPException(409, "性状记载行数不足，禁止封存 DUS")
    if trait_kinds < MIN_TRAIT_KINDS_FOR_SEAL:
        raise HTTPException(409, "性状种类不足，禁止封存 DUS")
    if replicate_groups < MIN_REPLICATES:
        raise HTTPException(409, "有效重复不足，禁止封存 DUS")


def missing_core_traits(present: set[str]) -> list[str]:
    return [c for c in TRAIT_CODES if c not in present]


def season_health(entry_n: int, plot_n: int, pheno_n: int, sealed_dus: int, formal_certs: int) -> dict:
    score = 0
    notes = []
    if entry_n >= MIN_CANDIDATE_ENTRIES:
        score += 20
    else:
        notes.append("入试偏少")
    if plot_n >= entry_n * MIN_REPLICATES:
        score += 20
    else:
        notes.append("小区重复不足")
    if pheno_n >= plot_n:
        score += 20
    else:
        notes.append("性状覆盖偏稀")
    if sealed_dus:
        score += 20
    else:
        notes.append("尚无封存 DUS")
    if formal_certs:
        score += 20
    else:
        notes.append("尚无正式证")
    grade = "优" if score >= 80 else ("中" if score >= 50 else "弱")
    return {"score": score, "grade": grade, "notes": notes}


def cert_precheck(has_sealed_dus: bool, has_open_lock: bool, holder: str | None, actor: str) -> None:
    if not has_sealed_dus:
        raise HTTPException(409, "未封存 DUS，禁止正式发证")
    if has_open_lock and holder and holder != actor:
        raise HTTPException(409, "发证锁被他人持有")


def recommend_next_actions(health: dict, missing_traits: list[str]) -> list[str]:
    acts = []
    for n in health.get("notes") or []:
        if "入试" in n:
            acts.append("补充候选品种入试")
        elif "小区" in n:
            acts.append("按重复补齐小区布设")
        elif "性状" in n:
            acts.append("补记核心性状")
        elif "DUS" in n:
            acts.append("完成并封存 DUS")
        elif "正式证" in n:
            acts.append("在 DUS 封存后正式发证")
    if missing_traits:
        acts.append("补齐性状: " + ",".join(missing_traits[:5]))
    return acts or ["维持现网观察"]


def crop_region_whitelist() -> dict[str, list[str]]:
    return {
        "水稻": ["长江中游", "华南", "东北"],
        "玉米": ["黄淮海", "东北", "西南"],
        "小麦": ["黄淮", "长江中下游"],
        "大豆": ["东北", "黄淮"],
    }


def assert_region_for_crop(crop: str, region: str) -> None:
    allowed = crop_region_whitelist().get(crop)
    if allowed and region not in allowed:
        # 软提示：不硬拒，返回由调用方决定；此处提供校验布尔
        return
