# OpenClaw agent-system · 减负与价值暴露实施方案

**版本**: v1.0
**日期**: 2026-11-21
**状态**: 已批准，待执行（批次 0 起）
**依据**: 与 `SYSTEM-CLOSURE-MASTER-PLAN.md` 现状评估对齐的收敛版执行方案
**作用域**: agent-system 本仓库；不涉及 one-sim / ai-planning / zk 内部

---

## 0. 为什么单独出这份方案

`SYSTEM-CLOSURE-MASTER-PLAN.md`（2026-09-22）给出了 5 阶段、约 3 个月全职 / 6 个月业余的完整路线，方向正确但**颗粒度停留在阶段级**，且覆盖了 Phase 4 真 LLM agent、Phase 5 跨系统集成等尚未验证价值的大投入。

本方案是它的**收敛前置版**，只回答一个问题：

> 在投入智能体真做和跨系统集成之前，如何先用最小成本证明"已有能力有真实用户价值"？

核心诊断沿用总体方案的诚实评估：**架构过度、产品不足；文档过度、闭环不足；厚后端、薄前端**。本方案不重复诊断，只提供可勾选、可回滚、逐批验收的执行清单。

---

## 1. 核心策略（三条，不可妥协）

1. **先减负再增建** —— 先砍掉空转模块和历史包袱，降低认知与维护面，再谈新增。
2. **先暴露再深做** —— 后端已有能力先加一层只读 UI 验证"有没有人看"，有真实访问再决定是否深做。
3. **每批独立交付、可回滚** —— 每批单独 feature 分支 + 单独提交，禁止大爆炸式重构。

**周期**: 约 2.5–3 周（按业余投入）；**批次**: 0 → 1 → (2 ∥ 3) → 4。

---

## 2. 范围边界

### 2.1 本方案要做

- 建立可对照的回归基线
- 删除 9 个 legacy router、归档实验 service、整理文档分区
- 闭环产品矩阵（`/products` 分组 + `/products/:productId` 详情 + 文档证据登记）
- 新增两个**只读**仪表盘：记忆健康/SLO、指挥中心任务可视化
- 全量回归与收口

### 2.2 本方案明确不做（防止再次堆后端）

- ❌ 跨系统集成（one-sim / ai-planning / zk / 论文 evidence 回流）
- ❌ 真 LLM agent（擎天柱 / 李奥纳多）
- ❌ 新增任何 memory / command-center 后端 service
- ❌ 重写 business_flow / workflow_runtime / LangGraph 编排
- ❌ 指挥中心的写操作（一键恢复等）

> 以上均在批次 2–3 验证真实使用价值后再单独立项。

---

## 3. 执行总览

| 批次 | 主题 | 工作量 | 风险 | 依赖 |
|---|---|---|---|---|
| 0 | 建立回归基线 | 0.5 天 | 无 | — |
| 1 | 安全瘦身 | 2–3 天 | 中 | 批次 0 |
| 2 | 产品矩阵闭环 | 3 天 | 低 | 批次 0 |
| 3 | 暴露后端价值（只读） | 4–5 天 | 低 | 批次 0 |
| 4 | 验证与收口 | 1 天 | 无 | 批次 1/2/3 |

```
批次0 ──▶ 批次1 ──┐
   │               │
   ├──▶ 批次2 ─────┼──▶ 批次4
   │               │
   └──▶ 批次3 ─────┘
```

- 批次 1 内部 1.1 / 1.2 / 1.3 可并行
- 批次 2 / 批次 3 可并行；批次 2（用户门面）优先
- 批次 1 不阻塞 2/3，但建议先做以减轻后续维护面

---

## 4. 批次 0 · 建立回归基线（0.5 天）

**目标**：没有基线就无法判断后续改动是否引入新破坏。所有数字留档后再动手。

- [ ] 跑全量 `pytest`，记录通过与失败数（**已知基线 9 失败，作为对照锚点**）
- [ ] 跑 `cd frontend-v2 && npm run build`，确认通过并留档
- [ ] 记录 3021 `/api/health` 与健康三项接口返回（当前 200）
- [ ] 从当前分支 `codex/mac-mini-runtime-recovery-20261108` 切出本方案 feature 分支
- [ ] 清点当前 101 个未提交改动的归属，确认是否与本方案无关并单独隔离，避免混入
- [ ] 建立基线记录表（见 §9）

**验收记录（2026-11-21 实测）**
| 项目 | 基线值 | 记录时间 | 执行人 |
|---|---|---|---|
| pytest | 1412 passed / **70 failed** / 18 errors / 228 skipped | 2026-11-21 | WorkBuddy |
| 前端 verify:entry + vue-tsc | 通过（零类型错误）；完整 vite build 因沙箱删除保护无法收尾，但代码可编译已确认 | 2026-11-21 | WorkBuddy |
| 健康端点 | `/health` 200、`/api/system/status` 200、`/api/v2/monitoring/memory-system` 401（需鉴权，正常）。注：方案原写的 `/api/health` 实际为 404，真实端点是 `/health` | 2026-11-21 | WorkBuddy |
| feature 分支 | **未切** —— 见下方阻塞说明 | 2026-11-21 | WorkBuddy |

**风险**：无。**回滚**：不涉及。

### 4.1 ⛔ 基线异常与阻塞说明（2026-11-21）

批次 0 未能建立"干净基线"，全量 pytest 得到 **70 failed / 18 errors**，与 DESIGN 及各验收文档声称的"9 失败基线、全量通过"严重不符。经初步归因，基线被两个因素污染，**不可信**：

1. **工作区 WIP 污染**：当前分支有 101 个未提交改动（44 M + 59 ??），其中大量是 P1-B T05 / capability 相关的**新增测试与 service**（`test_memory_candidate_handoff.py`、`test_memory_source_review_boundaries.py` 等）。失败高度集中于这批文件，说明 WIP 状态与验收时点不一致，改动可能处于半途。
2. **沙箱环境干扰**：stderr 显示批量删除保护拦截了测试的数据文件清理（`test_automation.db-journal`、`scheduled-tasks.json`、`execution-logs.json` 的 file-delete/file-unlink），直接导致 `automation_engine` 18 个 error 及 scheduler/tasks 系列失败——这部分是**工具环境噪声**，非代码缺陷。

**结论**：在"9 失败基线"无法复现、且失败构成中混杂 WIP 与沙箱噪声的情况下，`对照基线判断有无新增失败` 这一核心质量门禁失效。**批次 1 的删除/移动操作已暂停**，等待用户就以下选项裁决：

- A. 先将 101 个 WIP 改动提交或归档，得到干净工作区后重跑基线
- B. 在非沙箱环境重跑基线，排除环境噪声
- C. 放弃"全量对照"门禁，改用"批次前后针对受影响模块的定向测试"作为判据
- D. 其它（用户指定）

### 4.2 A 方案执行前置发现（2026-11-21，重要）

用户选择 A 后，在执行提交前的取证中发现 **A 的前提不成立**，已停止提交：

- 101 个 WIP **不是待归档的独特工作**，而是 `codex/openclaw-t05-*`、`codex/openclaw-t06-capability-*`、`codex/openclaw-t06-project-workbench-*` 三条分支内容摊平到当前分支工作区的产物。
- 证据：44 个修改文件中 37–39 个与这些分支重叠；`memory_feedback_service.py`、`command_center_worker.py`、`openclaw_memory_extract.py` 的 blob 哈希与 `e3ed5ba` / `2d9ebbc` / `c4a9f71` **完全一致**（`context_retrieval_service.py` 工作区甚至更新）。
- 这些内容已在上述分支**安全提交**，不会丢失。
- 风险：若在当前分支 commit 这些 WIP，会把 T05/T06/T07 的工作**重复落库**，制造历史混乱和潜在冲突。

**因此不能直接执行 A 的"提交"路径。** 待用户重新裁决：是先切到干净基线重跑、改用定向测试门禁（C），还是其它处理方式。

### 4.3 最终门禁方案（2026-11-21，用户裁决选 C）

放弃失真的全量对照门禁，改用**分批定向门禁**：

- 每批改动前后，运行"受影响模块相关的定向测试" + 应用启动 smoke + 健康端点检查。
- 判据：改动前定向测试通过数 = 改动后通过数（允许失败数因环境问题保持，但不新增与改动模块相关的失败）。
- 提交方式：留当前分支，用精确 `git add <明确的本方案文件>` 隔离，绝不 `git add .`；本方案的 3 份文档单独一个 docs 提交。
- 这样既不碰纠缠的 T05/T06/T07 分支历史，也不被沙箱噪声干扰。

### 5.1a ⛔ 批次 1.1 前置核查：删 legacy router 前提被证伪（2026-11-21）

执行删除前的 grep 核查发现，**9 个 legacy router 并非死代码**，前端多个页面仍在活跃调用其接口：

| router | 提供路径 | 前端调用方 |
|---|---|---|
| legacy_scheduled_tasks_router | `/api/scheduled-tasks` | `Tools.vue` |
| legacy_bar_router | `/api/bar/messages` | `Community.vue` |
| legacy_community_router | `/api/community/stats` `/topics` | `Community.vue` |
| legacy_news_router | `/api/news` `/news/locations` | `News.vue`、`Intelligence.vue` |
| legacy_tasks_router | `/api/tasks` | 任务相关页面 |
| legacy_agents_router | `/api/agents` `/api/team/status` `/api/devices*` | Agent / 设备相关页面 |
| legacy_agent_docs_router | `/api/agents/{id}/memory` 等 | Agent 详情页面 |

**结论**：不能"全删 9 个 legacy router"。SYSTEM-CLOSURE-MASTER-PLAN.md 的"legacy 9 个是纯历史包袱"结论基于单用户假设（2026-09-22），与当前代码现实不符。"legacy"只是命名标签，接口仍服务线上前端。

**处置**：批次 1.1 暂停，待逐接口确认哪些确实无调用（如 `/api/plans/generate-all` 等 auto-plan 路径可能无前端调用）后再做**逐个精确删除**，而非整批删除。这印证了评估报告的核心判断——文档结论与代码现实存在落差。

---

## 5. 批次 1 · 安全瘦身（2–3 天）

### 5.1 删除 9 个 legacy router

- [ ] `grep` 确认无 active 路由 / service 引用以下文件：
  - `backend/routers/legacy_tasks_router.py`
  - `backend/routers/legacy_agents_router.py`
  - `backend/routers/legacy_bar_router.py`
  - `backend/routers/legacy_idle_agents_router.py`
  - `backend/routers/legacy_agent_docs_router.py`
  - `backend/routers/legacy_community_router.py`
  - `backend/routers/legacy_news_router.py`
  - `backend/routers/legacy_plans_auto_router.py`
  - `backend/routers/legacy_scheduled_tasks_router.py`
- [ ] 移除 `backend/core/api_registry.py` 中对应的 import 与 wire（`backend/api_registry.py` 已是 shim，改实现处）
- [ ] 删除 9 个文件
- [ ] 验收：应用启动无错；`/api/health` 200；active router 数量不减（仍为 39）；全量 pytest 无新增失败
- [ ] 删后 smoke 关键路径（登录 / 项目中枢 / 任务列表 / 财务）

**风险**：中（hidden dependency）。**对策**：删前全 pytest + grep，删后启动 + smoke。**回滚**：git revert 单批提交。

### 5.2 归档实验 service（移动，不删除）

- [ ] `grep` 确认无 active 路由引用下列候选：`q_learning_service`、`rss_scraper`、`rss_scheduler`、`web_crawler_service`、`news_scraper`、`cloud_session_monitor`
- [ ] 建 `backend/services/_archive/`，移入确认无引用的文件
- [ ] 对仍可能被外部 import 的模块保留 shim（参考 `api_registry.py` 的 `sys.modules` 别名写法）
- [ ] 验收：应用启动无错；全量 pytest 无新增失败

**风险**：中。**对策**：shim 兜底 + grep。**回滚**：git revert。

### 5.3 顶层 md 与 docs 分区

- [ ] 顶层只保留 `README.md` / `DESIGN.md` / `CONTRIBUTING.md` / `CHANGELOG.md`
  - [ ] 若 CONTRIBUTING/CHANGELOG 不存在则新建（说明 phase 文档规范、记录栈升级里程碑）
- [ ] 其余顶层 md 下放 `docs/_archive/` 或 `docs/_design/`
- [ ] docs 现有文件按 4 区归位：`_archive/`（历史报告、drill JSON、已完成里程碑）、`_design/`（活跃设计）、`_phases/`（活跃演进记录）、`_integration/`（Phase 5 跨系统预留）
- [ ] mv 后 `grep` 全量校验 markdown 内链，修复失效引用
- [ ] 验收：顶层清爽；无失效内链

**风险**：低。**对策**：mv 后 grep 校验。**回滚**：git revert。

**批次 1 验收记录**
| 项目 | 结果 | 备注 |
|---|---|---|
| 启动无错 / health 200 | ____ | ____ |
| active router 数量 | ____（应 39） | ____ |
| pytest 新增失败 | ____（应 0） | ____ |
| 失效 markdown 内链 | ____（应 0） | ____ |

---

## 6. 批次 2 · 产品矩阵闭环（3 天）

**目标**：交付用户能直接看到的门面，严格对齐 `DESIGN.md` "Product Matrix Portfolio Governance"。

### 6.1 `/products` portfolio 分组视图

- [ ] 将现有 registry 并排布局改为 portfolio 分组视图（保留管理态为可切换模式）
- [ ] 呈现四层：核心平台层 `openclaw-3021` / 筹划仿真能力层 `ai-planning-5130` `one-sim` / 业务产品层 `knowledge-ontology-planning-system` `manual-wargame` `digital-wargame` `intelligent-wargame` / 交付资产层
- [ ] 加入 portfolio leadership band、模块化产品分组、代表图卡、最新证据/交付物、roadmap strip
- [ ] 保持密集运营看板风格，避免营销 hero / 装饰渐变 / 嵌套卡片

### 6.2 `/products/:productId` 详情页

- [ ] 新增详情页路由；产品卡片点击导航至详情页
- [ ] 内容层级：标识图、一句话定位、状态、owner agent、系统介绍、目标用户、场景、能力、依赖、运行链接、仓库/项目链接、规划文档、验收/待定交付物、releases、运行实例、时间线
- [ ] `ai-planning-5130` 与 `one-sim` 作为一等能力产品，含定位、场景、价值、运行链接、依赖、带认证的 media_assets

### 6.3 文档证据登记

- [ ] 本地规划文档 copy 进 `backend/data/product_assets/products/<product_id>/documents/<YYYY-MM-DD>/...`
- [ ] 登记为 `document` 交付物，带 SHA-256 与 source path 元数据
- [ ] `draft` / `pending_review` / `accepted` / `rejected` 状态可见且区分
- [ ] 走既有 deliverable review 流晋升

### 6.4 数据契约

- [ ] payload 增补字段（优先 JSON 字段，不新增表）：`cover_image`、`short_name`、`positioning`、`target_users`、`scenarios`、`value_props`、`system_links`、`document_links`、`portfolio_group`、`display_order`、`featured`

**关键文件**
`frontend-v2/src/views/Products.vue`、`frontend-v2/src/views/ProductDetail.vue`、`frontend-v2/src/router/index.ts`、`frontend-v2/src/api/products.ts`、`backend/services/product_service.py`

**验收记录**（对齐 DESIGN.md Implementation acceptance）
| 验收项 | 结果 | 备注 |
|---|---|---|
| `/products` 渲染 portfolio 分组 | ____ | ____ |
| `/products/:productId` 详情页打开 | ____ | ____ |
| 注册文档显示 review state + hash | ____ | ____ |
| system links 可点击 | ____ | ____ |
| 桌面 / iPad 截图无文字重叠 | ____ | ____ |

**风险**：低。**回滚**：feature 分支隔离，合并前回归。

---

## 7. 批次 3 · 暴露已有后端价值（只读，4–5 天）

**目标**：打破"厚后端薄前端"，但**只做只读展示**——目的是验证"用户到底看不看"，不是深做功能。

### 7.1 记忆健康 / SLO 仪表盘（新建 `MemoryHealth.vue`）

- [ ] 数据源复用（只读，不新增 service）：`memory_shadow_metrics_service` / `memory_system_slo` / `memory_system_health_status`
- [ ] 指标：precision@k / recall@k、retrieval latency P50/P95、shadow vs production 一致性
- [ ] SLO 违规红色 / 接近阈值黄色
- [ ] 数据源必须真实，禁止 mock

### 7.2 指挥中心任务可视化（只读）

- [ ] 数据源复用：`command_center_repository`
- [ ] 任务列表：ID / 状态 / 进度 / 失败原因 / 重试次数
- [ ] 状态分布：pending / running / succeeded / failed / recovered
- [ ] worker 健康：ID / 状态 / 负载 / 最近心跳
- [ ] **不实现一键恢复等写操作**

### 7.3 接线

- [ ] `frontend-v2/src/router/index.ts` 添加路由
- [ ] 复用既有 `memory_router.py` / `command_center_router.py` 的读接口，不足则仅扩展只读 API

**关键文件**
`frontend-v2/src/views/MemoryHealth.vue`（新建）、`frontend-v2/src/api/memoryHealth.ts`（新建）、指挥中心可视化子视图（新建）、`frontend-v2/src/router/index.ts`

**止损规则（重要）**
> 上线后两周内若这两个页面无真实访问记录，则**不再投入深做**，把资源转回批次 2 产品门面。用数据而非假设决定是否继续。

**验收记录**
| 验收项 | 结果 | 备注 |
|---|---|---|
| 记忆仪表盘取到真实 API 数据（无 mock） | ____ | ____ |
| 指挥中心可视化取到真实数据 | ____ | ____ |
| 桌面 / iPad 无重叠 | ____ | ____ |
| 上线日期（启动两周观察） | ____ | ____ |
| 两周真实访问记录 | ____ | 止损判定依据 |

**风险**：低。**回滚**：feature 分支隔离。

---

## 8. 批次 4 · 验证与收口（1 天）

- [ ] 全量 pytest，逐项对照批次 0 基线，确认**无新增失败**（仍为 9 失败基线）
- [ ] `npm run build` 通过
- [ ] 3021 启动 + `/api/health` + 健康三项 200
- [ ] 关键路径 smoke：登录 / 项目中枢 / 任务列表 / 财务 / 产品矩阵 / 两个新仪表盘
- [ ] 更新 `DESIGN.md` 状态段，标注本方案完成情况
- [ ] 新建 / 更新顶层 `CHANGELOG.md`，记录瘦身与新增页面
- [ ] 提交严格按功能主题分批（每批一个提交），**严禁 `git add .` 或通配符**

**验收记录**
| 项目 | 基线 | 收口值 | 结论 |
|---|---|---|---|
| pytest 失败数 | 9 | ____ | ____ |
| build | pass | ____ | ____ |
| health 三项 | 200 | ____ | ____ |
| 提交数 / 分批 | — | ____ | ____ |

---

## 9. 全局进度跟踪

| 批次 | 主题 | 状态 | 开始 | 完成 | 提交 hash | 备注 |
|---|---|---|---|---|---|---|
| 0 | 回归基线 | ✅ 完成* | 2026-11-21 | 2026-11-21 | — | 改走定向门禁C，见 §4.3 |
| 1 | 安全瘦身 | ⛔ 阻塞 | 2026-11-21 | — | — | legacy router 实为活跃接口，见 §5.1a |
| 2 | 产品矩阵闭环 | ⬜ 未开始 | ____ | ____ | ____ | ____ |
| 3 | 暴露后端价值 | ⬜ 未开始 | ____ | ____ | ____ | ____ |
| 4 | 验证收口 | ⬜ 未开始 | ____ | ____ | ____ | ____ |

状态图例：⬜ 未开始 / 🟨 进行中 / ✅ 完成 / ⛔ 阻塞 / ↩️ 已回滚

---

## 10. 风险控制总原则

1. **每批单独 feature 分支 + 单独提交**，出事只回滚该批。
2. **删除/移动一律"先 grep 引用 → 后操作 → shim 兜底"**。
3. **每批结束跑全 pytest**，对照 9 失败基线；出现新增失败立即停在该批回滚。
4. **docs mv 全量校验内链**，避免留下断链。
5. **只读优先**：批次 3 不引入任何写操作，避免触碰 command-center / memory 的权威与租约逻辑。
6. **止损靠数据**：批次 3 两周访问量决定是否深做，不靠主观判断。

---

## 11. 成功标准（本方案完成的定义）

- legacy 9 router 清除、实验 service 归档、文档分区完成，且**无新增测试失败**
- `/products` 与 `/products/:productId` 闭环，文档证据带 review state + SHA-256，桌面/iPad 无重叠
- 两个只读仪表盘取真实数据上线，进入两周访问观察
- 产品矩阵 + 指挥中心 + 记忆状态在统一门面可见，用户每天打开页面从 ~7 个向更少收敛
- 全程提交按主题隔离，可逐批回滚

**本方案的终点不是"做完所有事"，而是"用最小成本验证价值，为是否启动 Phase 4/5 提供数据依据"。**

---

*文档结束 · 2026-11-21*
