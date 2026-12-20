# OpenClaw agent-system · 系统评估分析报告

**版本**: v1.0
**日期**: 2026-11-21
**性质**: 独立评估（基于代码、设计文档、git 演进与运行现状的实测）
**配套文档**: 处方见 [`SYSTEM-LEAN-EXECUTION-PLAN.md`](SYSTEM-LEAN-EXECUTION-PLAN.md)
**评估口径**: 不美化，结论以仓库现状与文档自述互相印证为准

---

## 1. 执行摘要（TL;DR）

一句话结论：**这是一个工程能力远超产品收敛度的单用户运营控制台**——底层数据治理、可靠性、可回滚性做得相当专业，但大量投入沉淀在后台服务与文档里，尚未转化为用户可感知的价值。

- 定位清醒：单用户（博士研究者本人）控制台，不是多用户 SaaS、不是通用 AI 助手。
- 技术先进：FastAPI + Vue3 + PG/SQLite 双轨 + LangGraph + pgvector。
- 规模庞大：后端 18.7 万行、前端 5.7 万行、229 篇文档。
- 核心矛盾：架构过度 / 产品不足，文档过度 / 闭环不足，厚后端 / 薄前端。
- 真正瓶颈：**不在技术，而在是否愿意做减法**。
- 建议：先做减负与价值暴露（配套实施方案），再谈智能体真做与跨系统集成。

---

## 2. 系统画像

### 2.1 定位与边界（来自 `SYSTEM-CLOSURE-MASTER-PLAN.md`）

- **是什么**：给作者本人的单用户运营控制台——统一看论文 / 竞赛 / 多产品 portfolio / 研究项目的状态、任务、证据；论文三版治理执行环境；产品矩阵展示门面；未来跨系统证据回流中心。
- **不是什么**：不是多用户 SaaS、不是通用 AI 助手、不是 one-sim / ai-planning 的替代品、不是 10 个真独立 agent 的集群。
- **唯一目标用户**：sunyi 本人（博士研究者，同时跑多条业务线）。

### 2.2 技术栈（实测 `requirements.txt` / `package.json`）

| 层 | 技术 |
|---|---|
| 前端 | Vue 3、TypeScript、Element Plus、Tiptap（协同写作）、AntV X6 + Dagre（画图）、ECharts、Pinia、Vite、Vitest |
| 后端 | FastAPI、Uvicorn、Pydantic、SQLAlchemy 2、Alembic、Celery 无（用自研 worker + APScheduler） |
| 数据库 | SQLite（开发/回退）+ PostgreSQL（生产），pgvector，多子域独立 DATABASE_URL |
| 编排/队列 | LangGraph（checkpoint SQLite/PG）、自研租约队列、Redis |
| 其他 | WebSocket、boto3、python-docx/openpyxl/pypdf、GenOffice 本机 Sidecar |

### 2.3 规模（实测）

| 指标 | 数量 | 说明 |
|---|---|---|
| 后端 Python 文件 / 行数 | 686 / 187,476 | 排除 venv、__pycache__ |
| 前端 Vue / TS 文件 | 77 / 76 | 合计 56,951 行 |
| Markdown 文档 | 229 | 含 docs/、superpowers/、review/ 等；主方案自述口径为"92 docs + 17 顶层"（2026-09-22），差异来自统计范围 |
| active / legacy router | 39 / 9 | legacy 已标记待删 |
| service | 100+ | 主方案称"至少 30% 实验/未上线" |
| 后端 / 前端测试文件 | 173 / 33 | 全量测试最近记录约 1,487 通过，基线 9 失败 |
| 服务端口 | 1 个（3021） | ✅ 清晰 |

### 2.4 运行现状（评估时点）

- 当前分支：`codex/mac-mini-runtime-recovery-20261108`
- 工作区：101 个未提交改动（多集中于 command_center、memory、service 层）
- 3021 端口有 Python 进程监听，健康接口三项 200
- 主入口 `main_slim_v2.py`（281 行），`api_registry.py` 已是 shim（实现迁至 `core/`），`command_center_service.py` 已拆为 `services/command_center/` 包（约 12 个 Mixin 模块，累计数千行）

> 说明：代码库正处于 P2 布局重构（批次 A–E：Manager 迁 services、基础设施迁 core、forum_api 迁 routers、裸 except 清理、类型收敛）与工作台 P1 改造的交汇期，短暂的不一致是演进中的正常现象。

---

## 3. 架构与子域成熟度

主方案对 14 个子域做了 4 维评估，归纳如下：

| 状态 | 子域 | 特征 |
|---|---|---|
| ✅ 已闭环（6） | 项目中枢、任务调度、财务、系统监视、讨论、用户权限（基础） | 后端前端齐备，用户真在用 |
| 🟡 半成品（3） | 知识/检索、产品矩阵、部分权限 | 后端有，前端未闭环 |
| ❌ 严重断层（5） | 智能体注册、智能体团队、指挥中心、业务流编排、记忆系统 | 后端极厚 / 前端近乎为零，是补强重点 |

典型反差：
- 记忆系统：20+ service + 22 个 phase 文档，前端仅 1 页（MemoryEvaluation.vue），指标用户看不到。
- 指挥中心：`command_center_service` 拆包后数千行 + 28 个演练文档（10 md + 18 json），前端仅 1 个演练态页面，不可作为日常调度 UI。

---

## 4. 核心优势

1. **设计治理成熟**：DESIGN.md 与各分方案对"权威源 / 投影"边界、变更审批、证据门禁、影子模式、可回滚写得极清晰。结构化 JSON / PG 为权威，Markdown 为投影，实验事实不可变，检索结果不自动升级为证据。这种克制在个人项目里罕见。
2. **质量工程扎实**：迁移、预检、故障演练、回退都有配套文档和 JSON 证据；近期 P1-A / P1-B T01–T06 逐个验收通过，测试覆盖充分。
3. **权威边界意识强**：数据库分层、租约、补偿、ChangeSet、人工审批门等设计，保证"先进架构"不是空谈。
4. **定位诚实**：系统自己明确写出"单用户""智能体角色是 DB 数据""实验即空转"等判断，没有被自己的技术栈迷惑。

---

## 5. 问题诊断（六条，系统自身亦承认）

1. **架构过度，产品不足**：栈很先进（PG 双轨 + LangGraph + 20+ memory service + 数千行指挥中心），但用户每天打开的页面不超过 7 个，中间地带几乎空转。
2. **文档过度，闭环不足**：229 篇 md 多为内部里程碑（COMMAND-CENTER phase 1-18、MEMORY phase 1-11），跑出的指标一个都看不到——"黑箱给黑箱做记录"。
3. **角色叙事，虚构成分**：10 个智能体角色（擎天柱 / 李奥纳多 / 铁皮 / 感知器 / 大黄蜂 / 千斤顶 / 震荡波 + 4 龟）只存在于 `agents/` DB 表 + HEARTBEAT 叙事，代码层没有真 LLM agent 实例。近期才通过 `agent-policies/manifest.yaml`（角色规则 + SHA-256 + Skills 快照）向真实化过渡，但仍在试点。
4. **跨系统孤岛**：one-sim / ai-planning / zk / 论文是作者真正在做的事，但 3021 与它们几乎零真实集成代码，DESIGN.md 的边界声明停留在纸面。
5. **DB 真相分层不清**：两个 SQLite 库（dashboard_v2 + unified_dashboard）+ PG 多 schema，谁是谁的真相、哪些 model 写哪个库缺乏统一规则。
6. **实验标签泛滥**：business_flow / workflow_runtime / compensation / execution_evidence / plan_quality 全标"实验"，实验 1 月以上仍无用户入口，等于实验即空转。

---

## 6. 近期演进轨迹（2026-11）

- **P1-A**（T01/T02）：16 Agent 统一原生路径清单、管理员只读 runtime-manifest、原生会话摘录适配与索引恢复，77 项专项通过。
- **P1-B T03**：规则分层与版本回执，四 Agent 托管规则发布，83 项通过。
- **P1-B T04**：证据强制试点，10 类受控任务通过，212 项聚焦通过。
- **P1-B T05**：提炼来源、审核与跨库恢复，246 项聚焦通过，9 类真实演练通过。
- **P2 T06**：16 Agent 能力与调度健康矩阵，全量 1,487 通过。

结论：**本地验证充分、工程质量可信**；但普遍状态是"生产默认关闭、真实观察未开始、质量晋级待做"。即能力已备，价值未证。

---

## 7. 综合判断

用一句话概括当前阶段：

> **技术债不在代码质量，而在价值验证的缺位。** 系统不缺能力，缺的是"让能力被看见、被使用、被数据证明"的闭环。

战略方向已收口（单用户、5 决策已裁决、5 阶段约 3 个月全职路线），真正的分水岭是：
- 若继续堆后端（Phase 4 真 agent、Phase 5 跨系统），会放大"架构过度、产品不足"；
- 若先做减法 + 价值暴露（配套实施方案），能用最低成本验证假设，为后续大投入提供数据依据。

**推荐路径**：执行 `SYSTEM-LEAN-EXECUTION-PLAN.md` 的批次 0–4；其中批次 3 设两周止损线——两个只读仪表盘若无真实访问，则停止深做，把资源转回产品门面。

---

## 8. 附：证据来源

- `README.md`、`DESIGN.md`、`AGENTS.md`
- `docs/SYSTEM-CLOSURE-MASTER-PLAN.md`、`docs/00-README.md`、`docs/01-集群架构设计.md`
- `docs/代码架构检查报告.md`（2026-04-06 历史报告，结论已过时，仅作纵向对比）
- 实测：`backend/requirements.txt`、`frontend-v2/package.json`、`git log/status`、文件与行数统计、3021 端口监听、service / router 目录清单
- 配套处方：`docs/SYSTEM-LEAN-EXECUTION-PLAN.md`

---

*文档结束 · 2026-11-21*
