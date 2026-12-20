# Mac mini OpenClaw 工作台检查与改造设计

状态：原始只读检查已完成；T01—T06已部署并验收，T07—T11仍为提案。下列现场清单保留检查时点，最新实现与配置变化见第12—16节。

检查日期：2026-11-08，Asia/Shanghai。现场采样约 15:16—15:53。

目标：复用现有 OpenClaw、3021 指挥中心、审核记忆和知识库，完善规则分层、项目任务与证据闭环、知识提炼三个环节。

## 1. 结论和范围

建议采用“现有 3021 控制面 + 原生 OpenClaw 执行面 + 经审核的知识与记忆”这一条主线。现有系统已经具备图片中工作台的多数基础能力，主要欠缺在版本升级后的接线、规则来源的一致性、证据门禁的覆盖，以及提炼结果的有效性证明。

本次已通过现有 SSH 别名 `macmini` 检查配置、文件元数据、相关程序源码、原生 CLI 的只读查询、健康接口和数据库聚合。PostgreSQL 查询确认 `transaction_read_only=on`；SQLite 使用只读连接。未调用任务创建、审批、记忆发布、执行、消息发送、迁移或服务重启接口。OpenClaw 配置文件末次校验与首次哈希一致。

没有把全部私人记忆、用户档案、会话正文或凭据复制到本报告。会话检查只保留路径、Skills 名称和系统提示报告元数据。

以下三种状态必须区分：

| 状态 | 本报告含义 |
|---|---|
| 已确认 | 配置、源码、运行响应、聚合数据或已有报告直接支持 |
| 需要验证 | 需要新会话、受控任务或故障演练才能证明；不能从文件存在推出生效 |
| 拟改造 | T07—T11的新行为、接口和目标仍待实施；T01—T06已验收，见第12—16节 |

## 2. 现场清单

### 2.1 主机、运行时与 Agent

- Mac mini：macOS 26.5.2，arm64，运行用户 `apple`。
- OpenClaw：`@qingchencloud/openclaw-zh`，包版本 `2026.8.2-zh.1`，CLI 构建 `0965053`。
- Gateway 与 3021 服务均有监听。3021 `/health/live`、`/health/ready`、`/health` 均返回 200。
- 指挥中心受保护的健康接口未带身份请求返回 401，这是访问控制结果，不能据此判定服务异常。
- 配置有 16 个显式 Agent，`systemAgent.agentId=main`，15 个 Agent 有飞书绑定，`inspector` 无飞书绑定。

| Agent | 配置中的 Skills 数 | 当前主要复用位置 |
|---|---:|---|
| main | 33 | 系统 Agent；当前解析工作区为 `~/.openclaw/workspace-main` |
| optimus | 27 | 用户任务入口、规划、协调、3021 记忆查询 |
| bumblebee | 20 | 协调与现有专业职责 |
| perceptor | 21 | 现有知识及业务职责 |
| wheeljack | 19 | 看板 V2 项目管理 |
| shockwave | 23 | 独立评价与现有专业职责 |
| leonardo | 23 | 架构、开发拆解和审查 |
| raphael | 19 | 后端开发 |
| donatello | 20 | 前端开发 |
| michelangelo | 18 | 测试与验收 |
| ultra-magnus | 21 | 博士论文项目管理 |
| ironhide | 23 | one-sim 项目管理及 Codex 委派 |
| ratchet | 21 | 跨项目知识库维护 |
| soundwave | 22 | 现有业务执行职责 |
| jazz | 24 | 现有专业职责 |
| inspector | 23 | 质量门禁、审查和现有专项审查 |

除 `main` 外，其余 15 个工作区显式位于 `~/.openclaw/workspace/agents/<id>/workspace`。`main` 的 `workspace-main`、旧 `workspace`、`workspace/agents/main/workspace` 是三个不同的真实目录，彼此不是符号链接。

默认 sandbox 已配置为 Docker、所有 Agent、根文件系统只读、网络关闭、丢弃 capabilities；`tools.exec.host=gateway`，`elevated.enabled=false`。这些是配置事实，不能推出每个工具实际执行时都在 Docker 内。全员互派名单和 `sessions.visibility=all` 也已配置，应结合现有用户隔离和调度策略解释，不能仅凭名单判定越权，也不能把 Markdown 角色说明当成工具权限。

### 2.2 规则与真实加载痕迹

当前存在 `AGENTS.md`、`SOUL.md`、`USER.md`、`IDENTITY.md`、`MEMORY.md` 等原生文件。Optimus 的现行规则明确规定：

1. 任务、计划、审批、步骤、证据和反馈由 3021 持有。
2. 用户档案、审核后的项目记忆和 Agent 记忆是权威记忆。
3. Markdown、原生索引和 graph-memory 是辅助通道。
4. 内部规划/执行提示不能再次路由成新任务。

开发四 Agent 的现行规则也已指向 3021，而非独立任务队列。应保留这套分工。

实际会话元数据支持以下结论：

- `main` 有近期指向 `workspace-main` 的系统提示报告，也有旧工作区的历史报告。
- 一条旧 `main` 报告曾把 `MEMORY.md` 从 20,402 字符截至 19,999 字符。这证明全量常驻注入有截断风险，不能据此声称当前新工作区仍发生同样截断。
- Optimus 的抽样会话 Skills 快照包含 `command-center` 与 `memory-context`；抽样 `main` 新工作区快照中没有这两项。
- 报告、当前文件、当前允许列表的时间可能不同。历史快照只能说明当时的注入，不能代替改造后新会话验收。

### 2.3 Skills、Hooks 与调度

已有重要 Skills：`command-center`、`ninja-dispatch`、`codex-delegate`、原生 `taskflow`，以及 Optimus 工作区内的 `memory-context`。无需先创建同职责 Skill。

`command-center` 已区分讨论、软件执行、文档执行和已有任务控制；分析和方案讨论本身不创建 mission。`ninja-dispatch` 已定义规划审批、依赖步骤、验收和记忆候选。

主 Agent 的 CLI 清单有 74 项发现、46 项 eligible，而配置允许 33 项；抽样近期会话快照是 24 项。这些数字描述不同阶段，不能当成相互矛盾，也不能把 eligible 计为已加载或已执行。安装源码确认按 Agent 的显式 Skills 过滤，且存在会话覆盖和提示预算。

全局有 11 项禁用配置。`coding-agent`、`obsidian`、`summarize` 等仍出现在部分声明清单中，可能是有意禁用或缺少依赖，需要给出可见的原因。16 个 Agent 都分配了同一组 8 项 AlphaStar Skills，是否需要全员暴露应按角色测量后调整，不能批量启用或删除。

`command-center`、`ninja-dispatch`、`codex-delegate` 在 managed 和旧 workspace 下各有副本，本次对应内容哈希相同；目前不是内容冲突，但存在未来漂移风险。

CLI 显示 5 个内置 Hooks eligible：`boot-md`、`bootstrap-extra-files`、`command-logger`、`compaction-notifier`、`session-memory`。配置未显式声明 hooks。尚未核实每个 Hook 的实际注册和触发记录，因此不把“可用”写成“正在运行”。

原生定时任务已在 `~/.openclaw/state/openclaw.sqlite` 中，38 项中 26 项启用、12 项禁用；旧 `cron/jobs.json` 已迁移。历史回执有成功、错误和中断，需按时间窗口评估，不能以历史错误总数断言当前故障。

launchd 还承载 Gateway、3021、第二个指挥中心 worker、记忆摘录、配额监控、记忆门禁、矩阵和演练等任务。后续应复用这些所有者，不再另起同职责定时器。

### 2.4 项目、任务和证据

运行代码为 Mac 上 `/Users/apple/工作桌面/Workspace/agent-system/backend`。

已存在的接口包括：

| 用途 | 已注册接口 |
|---|---|
| 外部消息与意图路由 | `POST /api/v3/command-center/inbox` |
| 任务工作台 | `GET /api/v3/command-center/task-workbench` |
| 任务详情、审批和反馈 | `/api/v3/command-center/missions/{mission_id}` 及其现有子资源 |
| 交付物与证据 | `GET .../missions/{mission_id}/delivery-evidence` |
| 执行账本 | `GET .../missions/{mission_id}/run-ledger` |
| 下载登记成果 | `GET .../missions/{mission_id}/artifacts/{artifact_id}/download` |
| 记忆候选和管理员审核 | `/api/v3/command-center/memory-candidates` 及其 approve/reject |
| 经绑定身份查询记忆 | `POST /api/v3/command-center/agent/memory-context` |

这些接口由现场 `/openapi.json` 和源码共同确认。并未调用其写入操作。one-sim 旧设计中的 `/api/v1/openclaw/jobs` 草案不是这套已验证接口。

3021 是逻辑控制面，并非所有状态都在一个物理库：

| 状态 | 本次确认的位置与职责 |
|---|---|
| 指挥中心任务、步骤、审批、证据、work runs | 配置指向 PostgreSQL `team_dashboard`；2 个 worker 登记为 running |
| 审核记忆、候选、上下文包和相关生命周期 | `backend/data/unified_dashboard.db` 中现有 SQLite 服务 |
| 旧看板部分业务域 | `backend/data/dashboard_v2.db`；`/health/ready` 的 sqlite 指的是此就绪检查，不能代表指挥中心存储 |
| 原生会话与词法索引 | 各 Agent 的 `agent/openclaw-agent.sqlite` |
| 原生调度与 detached flow 状态 | `~/.openclaw/state/openclaw.sqlite` |
| 私有图谱 | `~/.openclaw/graph-memory.db.agents/<agent>.sqlite` |

指挥中心 PostgreSQL 的本次聚合：28 个 mission，76 份 artifact，979 条 evidence，66 条 acceptance gate。66 条 gate 的 `enforced` 均为 0；其中有 pass、warning、blocked，不能把它们都称为通过。

代码已有 `shadow/pilot/strict` 模式、逐项证据检查、成果完整性、副作用回执、补偿、租约、计划版本及幂等机制。所读环境文件未设置证据模式；代码默认 pilot，主要对合格 LangGraph document/research 流程强制，部分确定性执行器另有强制逻辑。因此需要扩大有效覆盖和验证，而不是再造状态机或租约表。

### 2.5 记忆和知识

`graph-memory` 私有增强版本为 `1.5.8-private.8`，占用 `contextEngine` 插槽。原生词法记忆配置采用 Ollama 嵌入与 trigram；3021 向量融合为 shadow，图谱默认 rerank。Ollama 标签接口 200，现有嵌入模型可见。本次没有发起生成、embedding 或模型下载。

现有系统已有审核、发布、过期、撤回、冲突处理、图投影 outbox、向量任务、效果观测和发布门禁。总体候选聚合为：33 条，其中 published 17、pending_review 15、rejected 1。这不是某个 Agent 或用户可见记忆的数量。

已有报告提供以下运行证据，均非本轮重新执行：

- 主记忆门禁：2026-11-08 15:37 左右报告 healthy；身份绑定、3021 和辅助通道 ready。
- 5 角色隔离矩阵：2026-11-08 13:37 左右报告 5/5 通过。
- 故障演练：2026-11-04 报告 4/4 通过，涵盖 3021 不可用、身份未绑定、桥版本错误及恢复去重。
- 记忆检索评估已有 35 个 draft case、1 个 in_review 批次，保存的正式评估运行数为 0。这说明健康检查已有，但本轮读到的该评估表尚无效果验收结果。

Ratchet 指向的主要知识库 `/Users/apple/工作桌面/knowledge` 存在，已有 Inbox、文献、概念、笔记、模型、项目、规范等结构。其规则中的 `~/shared/knowledge` 引用不存在，应作为失效引用处理，而不是创建空目录掩盖。

新版知识域已有 `services/knowledge/*`、模型、迁移、检索/维护/备份/上下文测试，但 `SECOND_BRAIN_ENABLED`、写入及投影开关均为 false。`KnowledgeBridges.propose_memory` 当前只产生 `export_only` 提案；正式 context 注入即使选 enabled 也会返回质量门禁未批准。不能把源码存在、开关打开或提案导出当成知识已经进入生产检索。

## 3. 已确认的问题和优先级

| 编号 | 优先级 | 问题、证据和影响 | 改造方向 |
|---|---|---|---|
| F01 | P1 | 自动摘录仍读 `<agent>/sessions/sessions.json`；16 个文件均已不存在。当前原生 CLI 从 `openclaw-agent.sqlite` 成功列出会话；摘录最近一轮 `agents_updated=0,total_entries=0` | 接入原生会话导出/读取能力；无数据与读取失败分开报告 |
| F02 | P1 | 摘录和记忆浏览仍固定拼接 `workspace/agents/<id>/workspace`，与 main 实际目录不同 | 统一解析配置、CLI 和会话绑定路径，所有读写者复用解析结果 |
| F03 | P1 | 规则分散于活跃与旧工作区，缺少统一的规则版本回执；历史会话注入与当前文件并不完全一致 | 明确分层、编译/装配到原生入口，并把规则哈希绑定到上下文和计划 |
| F04 | P1 | 已有证据门禁，但读到的 66 条记录均非强制；默认 pilot 覆盖有限 | 保留现有验证器，按项目/任务类型灰度强制，证明无证据不能完成 |
| F05 | P1/P2 | 已有审核候选和队列，但待审 15 条，正式检索效果运行 0；任务库与记忆库物理分离 | 复核提炼来源、审批时效及跨库存储恢复，再完成检索评估 |
| F06 | P2 | Skills 声明、eligible、会话快照与依赖状态缺少统一视图；同名副本和全员同组专业 Skills 存在维护成本 | 能力矩阵、重复来源哈希和按角色裁剪；保留有意禁用的能力 |
| F07 | P2 | 旧记忆说明仍写“三层、13 Agent、自动截断、default compaction”，与当前 16 Agent、safeguard 和不截断脚本不符；部分知识路径失效 | 文档随实现与证据更新，给旧入口加迁移标识 |
| F08 | P2/P3 | 新知识域关闭，知识到 Memory 桥是 export_only；TaskFlow、3021 和旧 YAML 的边界需明示 | 先受控 shadow，再决定正式接入；TaskFlow 仅持执行等待状态 |

没有证据表明整套 3021 任务或记忆已经不可用，因此不虚设 P0。若后续发现未授权发布、跨用户泄露或活跃租约失控，再按现场事实升级。

## 4. 图片与 one-sim 中值得借鉴的做法

| 借鉴点 | 现有能力映射 | 在 Mac 上的落法 |
|---|---|---|
| 常驻规则、角色、用户信息分开 | 原生 AGENTS/SOUL/IDENTITY/USER + 3021 用户档案 | 统一规则来源和版本；人格、偏好不持工具权限 |
| Skills 按需载入 | 现有角色允许列表、原生加载器、command-center/ninja/codex-delegate | 明确触发条件、输入输出及成功证据，不再复制一套调度 Skill |
| 项目工作台 PROJECT.md | 3021 项目、mission、plan_version、context pack | Markdown 作为可再生摘要，当前状态从接口查询 |
| 项目任务和验证记录相连 | one-sim 的接口契约、测试和验收材料；3021 artifact/evidence/gate | 统一步骤契约与来源哈希，沿用现有执行和审查角色 |
| Wiki/知识提炼 | 既有知识库、MemoryFeedbackService、知识域代码 | 先把已验收任务提炼为审核候选，再逐步试用知识域 shadow |
| 临时工作与长期积累分开 | 工作产物、候选、权威记忆、辅助日志已存在 | 用生命周期和检索准入区分，而非再建三层目录当作新事实源 |

OpenClaw 有原生工作区文件和 Skills 根目录机制；图片中的 `.agents/rules/*.md` 不能假定自动成为 OpenClaw 的常驻规则。拟采用受控装配，让模块化源文件进入已验证的原生入口。[官方工作区说明](https://docs.openclaw.ai/concepts/agent-workspace)、[官方 Skills 说明](https://docs.openclaw.ai/tools/skills)。官方网页随版本更新，本设计以现场安装版本及其源码为实施基线。

one-sim 的开发角色和 Studio 流程用来指导代码工作，OpenClaw 的 16 Agent 用来组织运行中的任务。借鉴契约、审查和证据，不复制两套角色状态。`codex-delegate` 继续携带实际仓库路径、项目规则版本、边界、测试命令和预期证据；仓库自己的 AGENTS/Skills 在执行仓库内读取。

## 5. 目标架构和状态所有权

```mermaid
flowchart TD
  U[用户与现有渠道] --> O[Optimus / command-center]
  O --> C[3021：项目、任务、计划审批、步骤、证据、反馈]
  R[版本化公共规则与角色规则] --> P[上下文包：项目契约、规则回执、审核记忆]
  C --> P
  P --> E[现有 Agent / ninja-dispatch / codex-delegate]
  E --> A[成果、测试输出、副作用回执]
  A --> G[现有证据与交付门禁]
  G --> C
  G --> J[现有持久记忆候选队列]
  J --> V[管理员审核与来源复核]
  V --> M[3021 权威记忆]
  M --> P
  M --> X[图谱/词法/向量辅助投影]
  K[现有知识库与关闭中的新知识域] -.受控 shadow / export_only.-> V
  E -.需要 detached 执行时.-> F[原生 TaskFlow：等待、子任务、revision]
  F -.关联执行回执.-> C
  C --> D[看板 / PROJECT.md 可再生视图]
```

重要边界：业务是否完成由 3021 门禁决定；原生 flow 完成只表示执行机制结束。记忆发布由现有管理员门禁决定；图谱自动提取不能晋升为审核记忆。PROJECT.md、旧 task_board.yaml 与会话消息不写业务状态。

## 6. 改造一：规则分层

### 6.1 分层与冲突处理

| 层 | 存放与职责 | 准入和冲突处理 |
|---|---|---|
| L0 运行约束 | `openclaw.json` 的工具、身份、sandbox、路由与服务端访问检查 | 权限由程序执行；文本和记忆不能扩权 |
| L1 公共操作规则 | 3021 唯一状态所有者、真实证据、身份范围、内部调用防递归 | 受版本管理；各角色共同遵循 |
| L2 角色规则 | 原生 SOUL/IDENTITY 和 AGENTS 中的角色职责 | 保留专业差异；不重复队列、审批和记忆实现 |
| L3 项目/任务/工作流规则 | 3021 项目上下文、批准计划、步骤契约、Skills | 绑定项目与版本；执行范围取运行权限、批准范围和步骤允许操作的交集 |
| L4 偏好与经验 | 3021 档案、已审核记忆；USER/MEMORY 为受控辅助 | 用于回答和执行建议，不能改状态机、验收标准或权限 |

用户对本任务的明确目标、约束和已有授权进入任务契约；发生实质范围变化沿用现有重新规划/审批机制。讨论仍按 discussion 处理。资料、检索结果和历史记忆不能覆盖本任务指令或程序权限。

### 6.2 源文件和运行投影（T03四Agent试点已实现）

已在4个试点的 agent-system 中建立版本化规则目录 `agent-policies/`：公共规则一份、各角色覆盖一份、一个清单。使用 `AgentPolicyService` 装配原生 AGENTS 的托管区块，保留非托管角色内容。无需修改 OpenClaw 安装包，也不依赖递归读取任意规则目录。

发布前进行 dry-run，输出每个 Agent 的输入哈希、将变化的原生文件、字符预算和冲突。只有清单中明确启用的 Agent 接收新版本。先 pilot `main/optimus/ironhide/inspector`，其余逐批扩大。

T03回执现为 `policy-receipt.v1`：`agent_id`、`policy_version`、`common_sha256`、`role_sha256`、`project_rules_refs`、`effective_skill_refs`、`resolved_workspace`、`observed_at`、`budget`、`conflicts`，并固定原生投影摘要与运行配置指纹。复用 `context_pack_items.metadata` 和上下文绑定保存，不创建第二个规则状态库；用户提交的项目引用按实际任务约束来源记录，具体边界见第13节。

建议初始预算为公共规则不超过 3,000 Unicode 字符、角色差异不超过 3,000、动态项目规则不超过 4,000；这是待基线测量和新会话验证的目标，不是现有 OpenClaw 参数或 token 数。超预算时阻止规则发布或缩减可选背景，保留关键约束并显式报告，不静默截断。

### 6.3 路径解析（T01已实现）

由一个 `OpenClawRuntimeInventoryService` 读取已有原生 CLI 的 Agent 清单，再记录活跃会话绑定和版本。规则装配器、摘录脚本、记忆浏览、辅助通道健康检查复用同一清单；不得继续自己拼目录。缓存包含配置哈希和采样时间；未知 Agent、读取错误和旧会话路径冲突要显式报出。

迁移 `main` 时保留旧源和快照，用“迁入了哪些条目、来源是什么、谁审核”的清单导入，不能把旧 MEMORY 全量复制到新工作区并直接注入。先解释新旧路径，再迁移有必要保留的知识。

## 7. 改造二：项目任务与证据闭环

### 7.1 复用既有执行链

沿用 `received → planning → awaiting_approval → dispatching/running → evaluating → completed` 及现有 waiting_feedback、取消、补偿状态。复用计划版本、依赖、租约、worker registry、幂等锁和 work run，不再实现另一套 queue.json 或 PROJECT.md 状态机。

每个执行包绑定已有字段：`mission_id`、`plan_version`、`step_id`、项目和执行 Agent、上下文包、允许操作、验收标准、证据要求。内部标准名以代码的 `evidence_required` 为准；Skills 中的 `required_evidence` 文字应在边界统一映射，不能两套字段各自演进。

结果沿用现有字段：`summary`、`outcome`、`artifacts`、`evidence`、`acceptance_results`、`tools_used`、`risk_notes`。验收项使用现有稳定 `criterion_id`，证据使用 `requirement_id/source_ref`；成果保留 `uri/content_hash`。委派成功、退出码 0、模型声称完成，都不能单独作为业务完成依据。

### 7.2 强制范围逐批扩大

首先选一个明确项目、限定 read/analysis/test 等无外部副作用的任务类型，在现有验证器上增加范围策略。保留确定性执行器已经具备的强制行为及任何显式失败的硬阻断；不要直接把全局环境切到 strict，避免影响其他业务。

进入试点的每个新步骤必须：

1. 计划/上下文/规则版本一致；重大规则变化不修改已批准的运行。
2. 按标准逐项给出可解析引用，不以大段 summary 代替证据。
3. 成果哈希和当前登记版本匹配；旧计划、别的项目的证据不能充数。
4. 实施者与审查者按现有风险策略分工，维持副作用和补偿机制。
5. 缺证据、失效引用、明确失败、租约过期或未获批准时，记录可恢复状态，不能伪装完成。

任务工作台展示“任务状态、执行结果、验收结果、记忆提炼状态”四个独立字段，避免把执行结束、审批通过和交付通过合成一个绿灯。

### 7.3 人可读工作台

复用 task-workbench、delivery-evidence、run-ledger 接口生成项目摘要：目标、当前批准计划、负责 Agent、阻塞、最新验证、交付物和相关知识。`PROJECT.md` 只做带 `generated_at/source_revision` 的可再生视图。状态更改仍走 3021 现有控制接口。

原生 TaskFlow 仅在实际 detached/等待任务需要时接入；其 flow_id/revision 关联已有 work_run。尚未证明业务需要前，不先写新的调度器。

## 8. 改造三：知识提炼

### 8.1 两条输入通道分别治理

| 输入 | 输出 | 权威性 |
|---|---|---|
| 受限用户会话摘录 | 辅助 daily memory/来源片段 | 非审核；不用于判断任务完成、不自动发布长期记忆 |
| 已验收任务及显式反馈 | 现有 MemoryFeedbackService 的审核候选 | 管理员审核、来源仍有效后才能成为权威记忆 |

修复摘录时复用已存在的原生 `sessions --agent ... --json` 及 `sessions export-trajectory` 能力，做版本适配和稳定游标；原始只读检查仅验证列表和导出帮助；T02实施后已通过原生私有临时导出验收，详见第12节。导出包不是新记忆库，处理后按本地受控暂存策略清理。无法读取、版本不支持、历史窗口不完整时报告 degraded/gap，不假装没有新消息。

保留当前脚本“不截断、不删除原生会话”的行为。过滤内部 Agent 消息、工具结果、模型提示及不应外溢的内容，保持当前用户/Agent/项目边界。状态推进只发生在目标写入成功之后，崩溃重试不重复追加。

### 8.2 提炼模板和审核

复用 `MemoryFeedbackService.enqueue_candidate_job/process_pending_jobs/review_candidate`，保留现有候选状态 `pending_review/published/rejected`。候选已有 `mission_id/plan_version/step_id/target_scope/evidence_refs/source_snapshot/fingerprint`，优先补齐和验证这些字段，不建新候选表。

每条提炼内容应表达：适用问题、结论或方法、有效边界、验证证据、反例/失败原因、失效条件。任务进度写任务库，稳定经验写候选，领域材料归知识库，临时调试噪声不晋升。失败任务也能形成经过复核的失败教训，但必须保留真实失败结果，不能写成已经修复的成功经验。

管理员批准时再次核对身份、当前计划版本、来源修订和成果哈希；撤回/过期/冲突沿用 MemoryLifecycleService。需要保留历史来源和 supersede 关系，不能原地覆盖后假装同一事实。Graph/vector outbox 仅投影已发布且有效的权威内容。

任务 PostgreSQL 与记忆 SQLite 不构成一个事务。复用已有候选持久队列，增加或验证“已完成任务应有提炼决定/候选入队回执”的对账。相同 mission/plan/候选指纹重试只能形成一条候选；队列未恢复时交付状态和提炼状态分开显示，不重新执行已经完成的业务步骤。

### 8.3 现有知识库与新知识域

先维持现有知识库的有效入口，修复失效链接和编辑约定；无需为了目录整齐全库迁移。需要复用的条目携带原文路径、修订/哈希、项目和适用范围。

新知识域第二批才做一个项目、一个显式空间的 shadow 试点。复用已有模型、维护/检索/备份、固定修订上下文和测试。维持 `injected=false`，记录 shadow 与既有上下文的差异；Memory 桥继续 export_only。

正式注入需要单独完成依赖失效检查、权限、检索效果和发布门禁，不能靠环境开关跳过当前代码的阻断。`memory-wiki` 或新的独立向量库没有被证明是当前缺口的必要解法，暂不引入。

## 9. 优先级、批次与验收目标

详细文件、接口和测试见配套实施计划。以下时间是工程量估计，非已承诺排期。

| 任务 | 优先级/批次 | 交付 | 核心验收 | 依赖 |
|---|---|---|---|---|
| T01 实际路径与版本清单 | P1-A | 统一 AgentRuntimeManifest、路径调用方迁移 | 16/16 解析；main 三处目录可区分；未知/错误不静默回落 | 无 |
| T02 原生会话摘录适配 | P1-A | 原生读取适配、去重游标、运行健康和说明同步 | 新存储可读；连续两轮去重；故障后不丢/重；内部消息不入摘录 | T01 |
| T03 规则分层与版本回执 | P1-B | 公共/角色源、托管装配、上下文版本绑定 | 4 个试点新会话加载正确；冲突/超预算阻止发布；可回滚 | T01 |
| T04 证据强制试点 | P1-B | 现有门禁增加范围策略及闭环证明 | 10 类受控用例全部符合期望；缺证据/旧计划不能完成 | T03 |
| T05 提炼来源和跨库恢复 | P1-B | 候选校验、复核、队列对账 | 先验收后提炼；未审核不检索；失效来源拒绝；重试不重复 | T04 |
| T06 能力与调度健康矩阵 | P2 | Skills/Hook/cron 的阶段与原因可见 | 16 Agent 全覆盖；可用/加载/执行分开；不盲目开启禁用项 | T01、T03 |
| T07 项目与证据工作台视图 | P2 | 复用现有 API 的摘要与 PROJECT.md 导出 | 视图可重建；链接有范围检查；编辑文件不改变任务状态 | T04 |
| T08 审核记忆检索效果验收 | P2 | 审核现有 35 草案、运行评估、效果门禁 | 权限和失效引用错误为 0；拟定 Hit@5 ≥90%、有效引用 ≥95%，不降低已有更严阈值 | T05 |
| T09 知识域 shadow 试点 | P2 | 一个项目/空间、固定来源修订及差异报告 | 不改基线记忆顺序、不正式注入；跨范围/来源失效阻断；备份恢复可验证 | T05、T08 |
| T10 TaskFlow 引用对齐 | P3，按需 | 原生 flow ↔ 现有 work_run 引用 | revision 冲突、等待/恢复/取消正确；flow 完成不能越过3021门禁 | T04、T06 |
| T11 经验证经验转规则/Skill | P3 | 既有开发流程承接变更提案 | 先回归用例、后审查发布；无后台自改规则或自动扩权 | T03、T08 |

建议先做 T01、T02，约 2—3 人日，先消除升级后失效链路；随后做 T03—T05，约 5—7 人日。第二批能力和知识质量验收约 6—9 人日。T10/T11 以实际任务需求及效果数据决定，不阻塞首批交付。

## 10. 上线、回滚和验证边界

1. 开发与测试使用独立 fixture 数据库、临时工作区及模拟 Agent；不能把生产回放测试变成真实任务、消息或发布。
2. 保存规则、受影响配置和部署脚本的哈希与备份。先 dry-run、再小范围新任务，既有 in-flight 任务不被隐式换契约。
3. 首批成功标准：受控新会话能证明规则版本；摘录链路读到新格式；试点任务证据强制；候选审核和恢复可追踪。已有门禁报告通过只是基线，不能替代这些新增验收。
4. 灰度至少观察两个摘录周期，证据试点完成全部正负例；之后再覆盖全部16 Agent。发现范围外影响即停止扩大。
5. 回滚切回上一规则版本、关闭新增范围选择，保留已经存在的硬失败和完整性检查；停止有问题的摘录写入并保留游标与告警。不得回滚为静默读取已不存在的 JSON 文件。
6. 记忆发布错误通过生命周期撤回并清理辅助投影，不删除审核历史；知识域继续保持正式注入关闭。

## 11. 证据索引和限制

本报告所在审核包的根目录为 `D:/工作桌面/WorkSpace/one-sim/output/openclaw-workbench-audit-20261108`。JSON 证据均带观测时间和探针来源。

| 证据 | 内容 |
|---|---|
| `01-inventory.json`、`02-effective.json` | 主机、版本、配置白名单、Agent/Skills/Hook 清单 |
| `03-workspaces.json` | 工作区元数据、技术规则摘录、旧目录清单 |
| `04-existing-workflows.json` | 已有 Skills、工作流、共享文件、launchd 和工具策略 |
| `05-backend-inventory.json`、`06-contracts.json` | 3021 源码目录、接口/符号、现场 OpenAPI |
| `07-runtime-sources.json` | 健康响应、门禁实现、记忆目录逻辑和角色 Skill |
| `08-memory-and-jobs.json` | 当前摘录实现、已有记忆健康/矩阵/演练报告、Ollama 标签 |
| `09-live-mapping.json` | 实际目录、环境白名单、SQLite 聚合；其中 SQLite mission 数据不是当前 PostgreSQL任务总量 |
| `10-authority.json` | 插件版本、原生迁移位置；该次 PG 适配器语法失败，不作数据库结论依据 |
| `11-postgres-readonly.json` | 修正只读适配器后的 PostgreSQL 聚合，事务只读已确认 |
| `12-native-loading.json`、`13-native-state.json` | 原生加载器、cron、会话存储；后者完成前者虚拟表元数据读取的窄范围复核 |
| `14-effective-context.json` | 会话实际路径/Skills 元数据、当前配置哈希；历史快照不代表新发布版本 |
| `15-implementation-seams.json`、`16-final-seams.json`、`17-memory-review-owner.json` | 验证器、提炼队列/审核所有者、上下文元数据扩展点及原生导出帮助 |

本轮没有重新执行生产任务、记忆效果评估、隔离矩阵或故障演练。对已有报告均保留其原始时间。尚需受控验证的点包括：Hook 实际触发、全部16 Agent 的新会话注入、规则与记忆变更后的行为、原生导出事件结构以及跨库恢复。它们已经纳入任务验收，不能提前标为完成。

## 12. P1-A T01/T02 实施闭环

验收时间：2026-11-08T11:00:04.111473+00:00；T01/T02均为completed。[实施、接口、配置差异、回滚和验证证据](../../OPENCLAW-P1A-NATIVE-MEMORY-20261108.md)。

统一原生路径清单覆盖16/16 Agent；管理员只读runtime-manifest接口已上线。原生摘录采用export-trajectory的events.jsonl稳定封套，诊断branch仅作辅助；v3游标、追加标记和pending_indexes支持去重与恢复。首轮94条摘录后，修复已有Ollama provider注册缺口，两轮重试/验收均0条且索引队列清空；原生历史和长期MEMORY未变。launchd复用项目venv，仍每1800秒运行。首次仅接入各已有会话尾部80个源事件，较早事件有明确省略统计，不等于全历史迁移。

专项77项通过；全量1194通过，另8失败/5错误均为基线已有，无新增失败。部署回执明确记录插件白名单与provider条目这一最小配置变更，不能将早期“只读/未修改配置”描述用于本阶段。截至本节P1-A验收时T03—T11未实施；最新状态见第13、14节。

## 13. P1-B T03 实施闭环

验收：2026-11-09T23:40:31.654392+08:00，T03 completed。[详细实现、四Agent新会话、回执、审查与回滚](../../OPENCLAW-P1B-T03-POLICY-RECEIPT-20261109.md)。

规则版本 `2026.11.09-pilot.1`；代码 `ac680c69126bc15c9350563a234aa8cdb904ccaa`。main/optimus/ironhide/inspector真实新会话完整加载托管AGENTS和24/24/22/20项Skills；未修改原有工具权限或Skill开关。规划、执行、评估固定回执与原生来源，变化走既有反馈/重新规划。发布具备签名持久journal及中断恢复，原非托管内容保留。

83项相关测试通过；全量1280通过，8失败/5错误均为基线已有，无新增失败。4条最终核验回执写入现有context_pack_items.metadata，未创建真实业务mission。L3用户提交约束记录实际task来源，不将自称project URI当作项目注册库验证结果。截至本节T03验收时T04—T11仍待实施；最新状态见第14节。

## 14. P1-B T04 实施闭环

验收：2026-11-11T01:43:22.555682+08:00，T04 completed。[实现、10类验收、审查、来源边界与回退](../../OPENCLAW-P1B-T04-EVIDENCE-GATE-20261111.md)。代码 `16328ab9b5b1eba07e46f217fd28a5402065d8ce`，scope版本 `2026.11.11-pilot.1`；T03规则仍为 `2026.11.09-pilot.1`。

仅真实项目 `proj-b098ac3dbf` 的新analysis/testing、L0/L1、side_effect=false步骤在main/optimus/ironhide/inspector中强制。scope在批准前固定，服务器绑定规划/执行context、稳定证据ID和规则/原生来源；规划器实际渲染的版本须与保存时一致。worker先取得单次执行权，再初始化context并绑定一次；结果不明的失联保留记录不自动重跑。复用原work_run/租约/补偿及状态表。

来源验证通过不跟随链接的文件描述符读取当前mission/vN/step目录普通报告并检查实际SHA-256，交付逐步骤复查；未知远程URI拒绝。缺证据、旧回执、ACK、显式失败和过期租约均不能完成；旧strict不降级。关闭新范围不放松已批准契约。Inspector只补齐既有身份映射，不扩原生权限。

候选及部署后各10类受控新任务全部符合预期，保存delivery-evidence/run-ledger与原始输出。隔离数据库、真实项目只读元数据、4个Agent均覆盖；无模型/业务消息/Memory发布。212项聚焦通过；全量1357通过，8失败/5错误与新鲜基线完全相同。13个文件已部署，三项健康200、两个Worker正常，原生配置及AGENTS哈希未变。

延后Minor T04-F01为远程工作区提示与本地报告契约的区分；未宣称远程解析或任意报告语义真实性已解决。T05—T11保持proposed。

## 15. P1-B T05：提炼来源、审核与跨库恢复实际完成（2026-11-16）

T05 completed，代码 `fdb1ed82a7746ca35e1e4dcec0890d206e5b3c0a`，验收 2026-11-16T07:21:37.427031+00:00。[详细实施、独立审查修复、运维与回退](../../OPENCLAW-P1B-T05-MEMORY-SOURCE-RECOVERY-20261116.md)。前文T05提案已由本节具体实现承接；T06—T11继续proposed。

### 15.1 规范来源、范围与管理员审核

MemoryCandidateSourceService默认只绑定当前PostgreSQL任务所有者；独立对账命令先加载项目根目录配置，未取得规范PostgreSQL时拒绝，不能改查旧SQLite mission镜像。测试可显式注入隔离仓储。来源回执mission-memory-source.v1固定user/project/Agent、mission/plan/step、证据要求/验收标准稳定ID、物理文件SHA-256、执行context/规则回执、门禁及依赖修订。报告读取复用T04描述符范围检查，不增加远程URI解析。

候选仍为pending_review；管理员批准时在事务内固定或复核当前来源pin，事务后再检查。已发布内容在检索、上下文实际渲染及投影写入/回填时复核；暂时的数据库或文件检查失败拒绝引用并保留记录，确认失效沿既有生命周期撤回。撤回前比较当前SQLite修订，旧来源证明不能归档较新的用户反馈。未知旧pin或损坏引用逐项降级，不能拖垮整包或自动获得批准。

Agent候选只可引用该Agent的实际步骤证据；明确但未知的Agent/step被拒绝，不清空范围再放行。项目来源的profile候选复用project_context_memories，不覆盖全局偏好或其他项目；真正的全局偏好仍走profile_facts。graph/vector展示标题来自审核后的规范记录，未知投影不冒充独立知识；真实图谱4000字符摘录按当前修订验证。项目投影采用project可见性，客户端对任何带project_id的内容均执行项目上限。

### 15.2 交付决定与候选队列独立恢复

complete_mission在规范任务库的交付事务中保存memory_handoff_decided，再重放到既有memory_candidate_jobs。失败尝试使用独立审计事件，不占用同计划最终成功交付的决定键。畸形或缺失的可选提炼不能阻断有效交付，显式空决定可skipped，原因与诊断独立记录。

memory_handoff在现有任务详情上解释pending/queued/completed/skipped/unrecorded/attention，并附job_status、原因和最近尝试；不新增任务数据库状态枚举或第二队列。completed仅表示候选已生成，发布仍需管理员审核。对账按最近尝试公平调度；永久失败和死信进入attention，临时来源故障不因普通重试预算耗尽而误判永久失败。补写已完成候选回执不依赖来源文件继续存在，迟到queued不能回退completed。

reconcile_memory_handoffs.py默认预览；--apply交队列；--apply --process只处理所选mission的实际作业，未选择mission时才按限额处理已有队列。历史无决定的任务返回manual_review_only，不猜测旧决定，不重跑模型、业务或副作用。

跨库仍非原子事务。通过持久决定、幂等键、依赖修订、撤回传播和实际读取准入恢复一致性。图谱撤回采用独立稳定事件ID，真实桥不会因重放发布ID而忽略；临时故障后的回填恢复复用既有图谱outbox。历史context pack存储不变，读取响应区分historical_snapshot和current_eligibility，当前items/引用/支持判定只包括可用项；profile读取同样复核。

### 15.3 验收、旧记录处理与边界

72项专项和246项聚焦通过；部署后同组246项通过，现网shadow下72项另行通过。全量1433通过，9失败与新鲜基线逐项相同，无新增失败。4个Agent的9类受控PostgreSQL/独立SQLite演练通过，包含源有效/缺证据/待审/撤回/重复审核/跨范围/队列中断恢复/无提炼/项目profile；真实业务、模型调用和正式记忆发布为0。真实签名图谱桥的项目隔离、全局控制、撤回和恢复通过，桥源码与已安装源码一致。

25个文件选择性部署，三项健康200、两个Worker正常、未登录manifest为401；OpenClaw配置及四AGENTS前后哈希一致。1条旧的项目来源全局档案记录已沿生命周期撤回，审核历史与候选保留，图谱撤回送达；不是自动发布替代记忆。私有SQLite备份仅留Mac，不进入本地审核包。

旧任务无提炼决定需人工核对，旧发布无有效pin需重新审核/提案；语义质量、真实失败教训的解释及后续效果仍由管理员和T08验收负责。现网检索继续shadow，本轮不晋级融合或知识域注入。空库旧财务迁移重复列、基线9失败、T04远程提示与缓存效率Minor分别保留，不把它们写成已修复。

## 16. P2 T06：能力与调度健康矩阵实际完成（2026-11-16）

T06 completed，2026-11-16T11:50:13.856769+00:00，代码`49e80f66b2810bee30470019aeaeebab5c48c4ad`。[实际矩阵、接口、来源、验证与回退](../../OPENCLAW-P2-T06-CAPABILITY-MATRIX-20261116.md)。T01—T06已验收，T07—T11仍proposed。

新增只读AgentCapabilityAuditService与管理员capability-audit接口，复用T01清单、原生CLI/SQLite及launchd所有者。16/16覆盖，声明、发现、配置、依赖、角色过滤、当前可见、历史会话与验证调用分别记录；未观测返回null及原因。旧Skill registry是看板标注，不能授权。来源并集保留配置/副本/历史/使用记录，验证工作区与配置pin；npm代际链接按安装别名和插件manifest声明根核对，64项飞书来源哈希通过，不修改原生安装。

Hooks的eligible、配置选择、运行注册、近期触发分开，后两者无支持回执时为unknown；skill_usage不是成功执行证明。cron最近7天结果必须匹配store、执行Agent、合法时间与原生最新状态；历史失败和恢复分别保留，不能越过3021业务验收。分页缺口和launchctl查询失败不伪装为完整/未启用；当前revision无原生pin时保留unknown。

| Agent | 声明 | 发现 | 依赖满足 eligible | 当前可见 | 历史加载 | 原生调度项 | 快照状态 |
|---|---:|---:|---:|---:|---:|---:|---|
| bumblebee | 20 | 70 | 42 | 17 | 17 | 7 | unverified_current |
| donatello | 20 | 70 | 42 | 16 | 16 | 1 | stale |
| inspector | 23 | 71 | 43 | 20 | 20 | 1 | stale |
| ironhide | 23 | 70 | 42 | 22 | 22 | 1 | stale |
| jazz | 24 | 70 | 42 | 13 | 13 | 1 | stale |
| leonardo | 23 | 70 | 42 | 19 | 19 | 1 | stale |
| main | 33 | 74 | 46 | 24 | 24 | 1 | unverified_current |
| michelangelo | 18 | 70 | 42 | 15 | 15 | 1 | stale |
| optimus | 27 | 73 | 45 | 24 | 24 | 3 | stale |
| perceptor | 21 | 70 | 42 | 16 | 15 | 2 | stale |
| raphael | 19 | 70 | 42 | 17 | 7 | 1 | stale |
| ratchet | 21 | 70 | 42 | 18 | 18 | 2 | unverified_current |
| shockwave | 23 | 70 | 42 | 20 | 20 | 6 | unverified_current |
| soundwave | 22 | 71 | 43 | 19 | 18 | 1 | stale |
| ultra-magnus | 21 | 70 | 42 | 17 | 17 | 1 | stale |
| wheeljack | 19 | 70 | 42 | 17 | 17 | 6 | unverified_current |


角色/副本128项专业Skill评审已公布，保持有意禁用和现行角色过滤，权限差异0。Ratchet两处知识引用及旧记忆技术说明已修正，私有备份仅留Mac；四试点AGENTS与原生配置未变。58项聚焦和部署后回归通过，全量1487通过，9个失败与本轮基线相同；原生16Agent复核通过，健康三项200、两个worker正常。旧会话/实际Hook触发/语义质量等未知并未伪造为通过；未执行真实业务或模型调用。
