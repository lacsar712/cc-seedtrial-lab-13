# cc-seedtrial-lab · 种业田间试验审定台

**所属领域：其它垂类行业 · 子方向：种业审定与田间试验（非 Web3、非电力出清、非矿样化验、非跨链、非岸桥装卸）**

面向省级种业审定办公室的田间小区试验台：试验季排程 → 小区布设 → 性状记载 → DUS（特异性/一致性/稳定性）审查封存 → 正式审定证书落库。支持影子审定草案与争用锁。

## 一键起

```bash
docker compose up -d --build
# 浏览器 http://localhost:12720
```

开发回路（秒级）：

```bash
cd backend && python -c "from db import init_db; init_db()"
uvicorn app:app --app-dir . --reload --port 12720
pytest -q
```

默认账号：`dispatcher` / `seedtrial`（审定调度）、`observer` / `seedtrial`（只读）。

## 主链路骨架

未过 DUS 封存禁发正式审定证。正确性钉在落库路径：甲=封存校验与正式证同事务直写（失败则正式证表无新增）；乙=独立影子审定草案，升正前正式证零改动，齐套后服务端原子迁移。禁止把取舍写成「整笔拒写/回滚」状态机（平台会收进 H1，H3 空）。

### seedtrial-13 · 作物不一致禁入试（取舍册定案：只定甲）

事故夹具「玉米品种入水稻季」：玉米品种 `VN-YM-07` 豫密七号入水稻季 `SQ-2025A`（见 `fixtures/crop_mismatch_case.json`）。入试落库正确性二择，本枪锁死**甲路径**：作物一致核验（品种册 `varieties.crop` 与季册 `trial_seasons.crop` 分册联查）与正式入试行 `trial_entries` 写入在同一事务（`BEGIN IMMEDIATE`），作物不一致即抛 400、事务失败，入试册无新行。乙路径（不一致先入独立影子入试申请，作物对齐后服务端原子入册）**不采用**，禁止甲乙交叉、禁止旁岔。

落地为联改两处入试闸 + 一个季门卫：

- `trial_svc.add_entry`：接入季门卫 `season_rules.assert_can_add_entry`（开放态/角色/容量 + 作物一致），核验与插入同事务；
- `plot_svc.create_plot` / `plot_svc.batch_plots`：小区布设闸 JOIN 入试行→品种册→季册，作物不一致同拒，错位入试行不得经布设变成事实入试；
- 读口映红：`GET /api/trials/seasons` 与 `GET /api/dashboard/season/{id}` 返回 `crop_conflicts`/`crop_conflict_count` 并压低健康分；试验季页、审定总览页、小区布设页、对照差异页只如实映冲突（红 pill/横幅/冲突行），**禁止只改试验季页放行字**。

红测先行（先红后改）：`tests/st_f13_crop_mismatch.py`（测甲，盯错位仍写 formal 入试行/布设放行）、`tests/st_f13_mirage_entry.py`（测乙，盯试验季页把作物冲突映成可入试假绿）、`tests/st_f13_race_entry.py`（争用 + P6 压迫 >110）。

## 并发段 · 入试互斥（seedtrial-13 运行约定，另起，不写进取舍册正文）

入试写口使用占位键 `入试互斥:{season_id}`（落在 `row_locks`，临界区结束即释放）。两路并发抢同一键：成者写正式入试行；落败方**仅**写入 `audit_logs` 的「入试锁争用」痕（`target` 含 `入试互斥:` 键，`detail_json` 记 `reason`/`entry_id`），正式入试位禁写、不留半截锁。`db.connect()` 设 `busy_timeout=30000` 与 WAL，保证 120 路压迫下串行队列排空。并发双请求脚本：`python3 scripts/race_st_f13_crop.py`（双路）/ `--pressure 120`（P6 压迫目标大于 110：1 行正式入试、119 条争用痕）。

## 模块

- `trial_svc` 试验季与品种入试
- `plot_svc` 小区布设与重复
- `phenotype_svc` 性状记载
- `dus_svc` DUS 审查与封存
- `certificate_svc` 审定证书草案/升正/正式
- `locks_svc` 行级争用
- `audit_svc` 审计
- `stubs_molab` / `stubs_weather` 分子标记实验室与气象站空桩
