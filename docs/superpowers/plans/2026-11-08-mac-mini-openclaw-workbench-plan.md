# Mac mini OpenClaw 工作台改造 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 在现有 OpenClaw 与 3021 上补齐规则分层、项目任务和证据闭环、知识提炼，先修复升级后的失效接线。

**Architecture:** 3021 保持任务和审核记忆的逻辑所有者；OpenClaw 保持 Agent、会话、工具及原生执行状态的所有者。规则模块装配进原生入口，证据门禁和提炼队列扩展现有实现；知识域先保持受控 shadow。

**Tech Stack:** OpenClaw `2026.8.2-zh.1`、Python/FastAPI、现有 PostgreSQL/SQLite、graph-memory `1.5.8-private.8`、现有 Ollama 与 launchd。

**Spec:** [现场检查与改造设计](../specs/2026-11-08-mac-mini-openclaw-workbench-design.md)。实施前阅读全文及其证据限制。

## Global Constraints

- 状态：T01—T06已在Mac mini完成部署和验收；T07—T11保持proposed。实施结果与配置差异见文末P1-A回执。
- `B=/Users/apple/工作桌面/Workspace/agent-system/backend`；`S=/Users/apple/工作桌面/Workspace/agent-system`；`H=/Users/apple/.openclaw`。下文路径相对 B，明确写 H/S 的除外。
- CLI 原生入口、现有 `services/openclaw_cli.py::openclaw_command(*args)`、任务仓储、候选队列和生命周期优先复用。
- T01—T06文件与接口已实现；T07—T11所列新增内容仍为拟新增。
- 不修改 OpenClaw 安装目录，不以复制私人 MEMORY 或启动另一套队列作为迁移办法。
- `main` 当前工作区为 `/Users/apple/.openclaw/workspace-main`，其他15个显式工作区照现有配置解析，禁止一律拼同一目录模板。
- 权限在服务端和工具策略执行；规则文本、角色人格和检索内容不能扩权。
- 延续现有计划审批、重新规划、补偿和幂等机制；讨论不创建 mission，内部提示不递归创建任务。
- 指挥中心任务使用 PostgreSQL；审核记忆和 context pack 使用现有 SQLite；不可宣称跨库原子事务。
- MemoryCandidate 原生状态仍为 `pending_review/published/rejected`，提案和健康状态不能混成发布状态。
- `SECOND_BRAIN_*` 当前关闭；P1 不开启知识域正式注入，不将 export_only 提案自动转 Memory。
- 不全局开启被禁用 Skills，不无差别缩小跨 Agent 能力；所有调整有角色需求和回归证据。
- 测试使用隔离数据库、临时目录、模拟 RPC/CLI；生产只运行明确受控的验收，不发送真实业务消息。
- T01—T04验证命令已执行，结果见对应回执；其他任务的命令仍为待执行要求。

## Review Focus

1. 原生会话升级、schema 不支持或历史分页缺口时，摘录应报告不可读/有缺口，不返回“成功且0条”；归 T02。
2. `main` 与旧会话使用不同工作区、规则文件刚更新但会话快照未刷新时，应显示来源和时间，不隐式混用；归 T01/T03。
3. 回执迟到、重复或引用旧计划时，不能让当前步骤完成，也不能重复副作用；归 T04。
4. 任务已交付而提炼入队失败、管理员重复审批、知识来源随后撤回时，应分别恢复并阻止无效知识进入检索；归 T05/T08。
5. 用户/项目/Agent 范围不匹配、语义相似但无依据的问题、知识域不可用时，应拒绝、弃答或保留基线，不跨范围补全；归 T05/T08/T09。

## 任务与批次

| ID | 优先级 | 负责人角色建议 | 依赖 | 状态 | 工程量估计 |
|---|---|---|---|---|---|
| T01 | P1-A | Raphael；Michelangelo 验证 | 无 | completed | 1人日 |
| T02 | P1-A | Raphael；Inspector/Michelangelo 验证 | T01 | completed | 1—2人日 |
| T03 | P1-B | Leonardo；Raphael；Ironhide 提供项目约束 | T01 | completed | 1—2人日 |
| T04 | P1-B | Raphael；Michelangelo；Shockwave 独立审查 | T03 | completed | 2人日 |
| T05 | P1-B | Raphael；Ratchet 提炼模板；Inspector 审查 | T04 | completed | 2—3人日 |
| T06 | P2 | Inspector；Raphael | T01/T03 | completed | 1—2人日 |
| T07 | P2 | Donatello/Raphael；项目经理验收 | T04 | proposed | 1—2人日 |
| T08 | P2 | Michelangelo；Ratchet；管理员审核 | T05 | proposed | 2人日 |
| T09 | P2 | Ratchet/Raphael；Shockwave 评价 | T05/T08 | proposed | 2—3人日 |
| T10 | P3，按实际需要启用 | Leonardo/Raphael | T04/T06 | proposed | 2—3人日 |
| T11 | P3 | Leonardo/Ratchet；独立审查者 | T03/T08 | proposed | 2—3人日 |

这里是负责人分工建议，不代表已向任何 Agent 发送任务。任务进入生产时复用真实项目 ID，由 Optimus 走已有3021入口；本文件不捏造项目 ID 或直接写队列。

## T01 — P1-A：统一 Agent 位置和运行版本清单

**问题：** 摘录、记忆浏览和辅助健康检查各自拼目录，无法覆盖 main 的真实工作区。

**Files:**
- Create: `services/openclaw_runtime_inventory_service.py`
- Modify: `services/openclaw_cli.py`、`services/memory_service.py`、`services/memory_awareness_service.py`、`services/context_retrieval_service.py`
- Create: `routers/agent_runtime_router.py`；Modify: `main_slim_v2.py`。独立挂载v3只读资源，保留既有v2 Agent接口。
- Test: Create `tests/test_openclaw_runtime_inventory.py`；扩展现有记忆访问和 awareness 测试。

**Interfaces:**
- Consumes: `openclaw_command('agents','list','--json')` 的现场原生结果；原生配置的脱敏版本/哈希；会话元数据的采样时间和绑定路径。
- Produces: `OpenClawRuntimeInventoryService.get_agent_manifest(agent_id: str) -> AgentRuntimeManifest` 与 `list_agent_manifests() -> list[AgentRuntimeManifest]`。
- `AgentRuntimeManifest` 为新 DTO：`agent_id/configured_workspace/resolved_workspace/session_store/agent_dir/openclaw_version/config_fingerprint/observed_at/status/diagnostics`；历史会话绑定单独列出，不覆盖当前解析值。
- 已上线 `GET /api/v3/agents/{agent_id}/runtime-manifest`，复用现有管理员认证；只返回元数据，不返回凭据或正文。生产验证路由和未认证401；管理员成功/403/404/503由隔离HTTP测试覆盖。

- [x] 写 `test_main_uses_cli_resolved_workspace`：main 必须解析为 workspace-main，不能返回旧两个目录。
- [x] 写未知 Agent、CLI 失败、非交互 PATH、显式 OPENCLAW_BIN、配置变化缓存失效测试；断言不静默回落、不执行 shell 拼接命令。
- [x] 运行上述测试确认缺少统一解析能力的用例失败，再实现 DTO、解析服务和调用方迁移。
- [x] 为辅助记忆不存在和“权威记忆不存在”分别断言；保持原有用户与项目访问检查。
- [x] Run: `venv/bin/python -m pytest tests/test_openclaw_runtime_inventory.py tests/test_memory_access_policy.py tests/test_memory_awareness_service.py tests/test_context_retrieval_service.py -q`；预期全部通过。
- [x] 生成16 Agent路径基线及来源时间，脱敏审查后独立提交。

**验收：** 16/16 有可解释清单；main三目录区分；未知或失败返回显式状态；CLI/配置哈希变化可失效缓存；响应不泄露用户档案、令牌和消息。

**回滚：** 回滚调用方代码与新增路由，不移动任何工作区；保留路径不一致告警，避免重新把旧目录当成已确认的新目录。

## T02 — P1-A：适配原生会话存储并恢复辅助摘录

**问题：** 当前源脚本与部署脚本哈希一致，但只读已迁走的 sessions.json；最近一轮为0条。

**Files:**
- Modify: `scripts/openclaw_memory_extract.py`，作为版本控制中的唯一源。
- Create: `services/openclaw_session_reader.py`、`services/openclaw_memory_policy.py`
- Test: Modify `tests/test_openclaw_memory_extract.py`；Create `tests/test_openclaw_session_reader.py`。
- Deploy target: `H/scripts/auto-memory-extract.py`，由源脚本校验部署，不维护第二份手写实现。
- Update existing docs: `H/workspace/memory-system-doc.md`，注明新存储、16 Agent、当前 compaction 与不截断历史。

**Interfaces:**
- Consumes: T01 manifest；已验证存在的原生 `sessions --agent <id> --json` 和 `sessions export-trajectory --agent <id> --session-key <key> --workspace <resolved> --output <name> --json`。
- 不假定 `sessions list` 能返回消息正文，也不重新读取迁移备份冒充当前数据。
- Produces: `NativeSessionReader.read_since(agent_id: str, cursor: SessionCursor | None) -> SessionBatch`。新 DTO `SessionBatch` 含 `events/next_cursor/status/gaps/source_version`；统一事件只含稳定标识、位置、角色、时间和经筛选文本；新增base_cursor保留配额延后会话的稳定起点。原生事件源使用events.jsonl封套，不依赖可能脱敏成字符串的诊断branch。
- 读取器封装已安装版本的导出结构；版本不支持、无稳定事件标识或导出不完整时返回 degraded/gap，并且不推进游标。先用隔离合成会话建立该版本的脱敏 golden fixture，不在本计划中猜造原生导出字段。
- 保留现有摘录状态路径及已有 seen IDs；新增来源版本/游标时做显式状态升级，历史状态留备份。

- [x] 以原生当前版本生成隔离 fixture：用户/助手消息、工具结果、内部消息、压缩后窗口和空会话；记录导出格式及版本。
- [x] 写失败测试：SQLite当前会话可摘录、旧JSON缺失不影响、不同 Agent 不串写、目标工作区取manifest、真正空会话与读取失败状态不同。
- [x] 写游标测试：连续两次运行只写一次；目标写入前后崩溃均可重试；较快多轮对话/窗口变化不静默跳过；内部/工具消息不得进入用户摘录。
- [x] 实现只读原生适配与现有 write_entries 的成功后游标提交。将原生导出包限定在受控暂存目录，不将全量轨迹当长期记忆，也不改动原生会话。
- [x] Run: `venv/bin/python -m pytest tests/test_openclaw_session_reader.py tests/test_openclaw_memory_extract.py -q`；预期全部通过。
- [x] 使用 dry-run 生成计数、来源版本和错误状态；部署源脚本并核对哈希，复用现有每30分钟 launchd，不另建调度器。
- [x] 观察两个周期：有合成新增消息时只追加一次；无新增时明确idle；读失败明确degraded。同步旧说明，独立提交验收材料。

**验收：** 新原生存储链路可读；16 Agent 的存在性检查不再依赖旧JSON；正确增量、去重和恢复；原生历史不截断、不删除；不会自动发布长期记忆。

**回滚：** 停止新增辅助写入并保存游标/诊断，保留原生数据；不能回退成“找不到JSON但仍报告成功”的旧行为。需要时启用显式告警模式，3021权威记忆不受影响。

## T03 — P1-B：装配分层规则并绑定上下文版本

**Files:**
- Create: `S/agent-policies/manifest.yaml`、`S/agent-policies/common.md`、`S/agent-policies/roles/{main,optimus,ironhide,inspector}.md`
- Create: `services/agent_policy_service.py`、`scripts/publish_agent_policies.py`
- Modify: `services/command_center_worker.py::_ensure_context_pack/_planning_context/_execution_context`，接入现有上下文。
- Modify: `services/context_retrieval_service.py`、`services/command_center/execution.py`（typed规则失败复用既有恢复），复用 `context_pack_items.metadata` 保存回执。
- Test: Create `tests/test_agent_policy_service.py`；新增 `tests/test_agent_policy_context.py`、`tests/test_agent_policy_review_boundaries.py`；复用并运行 `tests/test_command_center_planning_context_visibility.py`。
- Deploy: T01解析出的4个试点工作区 AGENTS 的明确托管区块；保留非托管内容及原始备份。

**Interfaces:**
- `AgentPolicyService.compile(agent_id: str, project_refs: list[dict]) -> CompiledAgentPolicy`：输出 `managed_text/receipt/diagnostics`。
- `receipt.schema_version='policy-receipt.v1'`，字段见设计；内容以哈希绑定，固定排序保证可重现。
- `publish_agent_policies.py` 默认 dry-run；apply 必须指定 manifest 哈希。发布器只写清单列出的目标，不写用户私人 MEMORY、USER 或 OpenClaw 安装文件。
- 初始 Unicode 字符预算：common≤3000、role≤3000、project≤4000；超预算拒绝发布或上下文装配，不静默截断。

- [x] 写规则冲突、托管外文本保留、main路径、内容相同无变更、缺源/超预算拒绝发布及回滚测试。
- [x] 写已批准任务规则变化用例：原契约保持固定；重大变更返回现有重新规划流程，而非偷偷修改在途步骤。
- [x] 写 PM 收到执行请求与内部执行提示用例：分别进入现有3021入口、直接完成内部调用；不另建任务、不由规则文字扩权。
- [x] 实现装配与上下文回执；SOUL/IDENTITY保持人格/角色，权限仍在L0，USER/记忆不复制公共规则。
- [x] Run: `venv/bin/python -m pytest tests/test_agent_policy_service.py tests/test_command_center_planning_context_visibility.py tests/test_openclaw_memory_context_skill.py tests/test_context_retrieval_service.py -q`；预期全部通过。
- [x] 先dry-run再发布4个试点；用受控新会话核对规则来源和Skills快照，不能只拿旧systemPromptReport验收。记录新回执并独立提交。

**验收：** 4个新会话正确绑定规则版本；可重现编译；冲突/预算/范围不一致显式阻断；当前源、原生入口和context pack哈希可追踪；回滚复原托管区块。

**回滚：** 使用发布前备份和manifest切回上一版本；保留审计，不对在途任务更换已批准契约。

## T04 — P1-B：扩大现有证据门禁的强制覆盖

**Files:**
- Modify: `services/command_center/execution.py::_execution_enforcement/complete_step/_evaluate_delivery_gate`
- Modify: `services/execution_evidence_service.py`、`services/command_center_worker.py`，只在契约映射确有缺口时调整。
- Create: `config/execution_evidence_policy.json`，项目/任务类型灰度范围。
- Create: `services/evidence_scope_policy.py`；Modify: `services/command_center/missions.py`、`serialization.py`、`workflow.py`、`services/work_run_service.py`、`services/plan_quality_service.py`、`services/agent_capability_registry.py`。
- Test: 新增 `tests/test_evidence_enforcement_scope.py`、`tests/test_evidence_scope_review.py`；现有证据、command-center、work-run与T03测试保持原文件并运行。

**Interfaces:**
- `resolve_evidence_scope(step: dict, workflow: dict, policy: dict) -> dict` 返回既有 `mode/enforced/reason` 并附 `policy_version`；项目范围取已验证的真实 project_id，不在源码写猜测ID。
- 保持原生 `evidence_required`、`acceptance_criteria` 与 `contract_items` 产生的稳定ID；Skills的同义写法在输入边界归一化。
- 保留确定性执行器的既有 strict、显式失败和成果完整性硬阻断；范围选择不能把这些检查降级。
- 先对一个项目的新 analysis/test 类步骤强制；范围外保持既有策略。

- [x] 新增10类用例：完整证据、缺证据、错误哈希、失效来源、旧计划、重复回执、仅委派ACK、显式验收失败、租约过期、范围外兼容。逐类断言状态与门禁结果。
- [x] 测试计划/项目/上下文/规则版本关联；旧计划证据不能满足新步骤，同一次回执重试不能重复成果、证据或副作用。
- [x] 实现范围解析，复用现有验证器、work_run/租约/补偿，不建新的流程状态表。
- [x] Run: `venv/bin/python -m pytest tests/test_evidence_enforcement_scope.py tests/test_execution_evidence_service.py tests/test_command_center_service.py tests/test_work_run_at_most_once.py tests/test_command_center_rejection_feedback.py -q`；预期全部通过。
- [x] 在隔离环境和试点新任务运行10类验收，保存 delivery-evidence/run-ledger、scope policy版本、原始验证输出；独立审查后提交。

**验收：** 10类用例全部达到各自预期；试点缺证据不可能completed；ACK不算完成；in-flight任务不偷偷切契约；范围外与既有严格行为均无回归。

**回滚：** 显式enabled=false停止新计划招募；保留已经冻结的scope契约和V2校验代码、原strict/完整性阻断及失败/补偿记录。已批准计划如需改变范围，走取消/反馈/重新规划；不能直接恢复成忽略scope的旧代码。

**实际验收：** 2026-11-11T01:43:22.555682+08:00，代码 `16328ab9b5b1eba07e46f217fd28a5402065d8ce`，scope `2026.11.11-pilot.1`。真实项目 `proj-b098ac3dbf`，4个Agent、新analysis/testing、低风险无副作用；候选及部署后各10类新合成任务通过，数据库隔离，无业务消息或模型调用。212项聚焦通过，全量1357通过，保留基线同13项失败/错误。详见 [T04回执](../../OPENCLAW-P1B-T04-EVIDENCE-GATE-20261111.md)。延后的Minor T04-F01（远程工作提示与本地报告区分）另行跟踪。

## T05 — P1-B：完善提炼来源、审核和跨库存储恢复

**Files:**
- Modify: `services/memory_feedback_service.py::enqueue_candidate_job/process_candidate_job/review_candidate`
- Modify: `services/command_center_worker.py::_evaluate_one/_drain_memory_jobs/normalize_memory_candidates`
- Modify: `services/memory_lifecycle_service.py`、`services/command_center/queries.py`，接入状态解释和来源失效处理。
- Create: `services/memory_candidate_source_service.py`、`scripts/reconcile_memory_handoffs.py`
- Test: Modify `tests/test_memory_access_policy.py`、`tests/test_memory_lifecycle_service.py`；Create `tests/test_memory_candidate_handoff.py`。

**Interfaces:**
- 复用现有 `MemoryFeedbackService.enqueue_candidate_job(...)`、`process_pending_jobs(...)`、`review_candidate(...)`；不增加另一套候选队列。
- `MemoryCandidateSourceService.validate(candidate: dict) -> SourceValidation`：返回 `valid/reason/source_snapshot/dependency_refs`。任务来源通过当前任务仓储访问PostgreSQL，不能查旧SQLite mission镜像来决定批准。
- `source_snapshot` 固定 mission/plan/step、当前成果与证据哈希、验收结论和适用范围。保留现有 fingerprint 去重。
- 对账只处理“交付已完成但尚无提炼决定/入队回执”的差异；重用候选作业幂等键。没有值得提炼的内容允许显式记录跳过原因。
- 来源变更无法同步确认时保持pending；发布后来源失效按既有生命周期撤回并阻止检索。跨库读后发生变更的情况须通过依赖版本校验/失效传播及检索准入覆盖，不能假装两库原子提交。
- 本任务先覆盖mission派生候选；用户直接档案维护继续沿原API授权路径。经复核的失败经验可以单独提案，但必须描述真实失败，不能伪写已修复的成功经验。

- [x] 写7组用例：有效交付生成候选、无证据拒绝、未审核不可检索、跨用户/项目拒绝、来源换版或撤回、重复入队/审批幂等、任务完成后入队失败恢复。
- [x] 加入“来源检查后立即变更”及“检索时来源不可验证”的用例，断言无效记忆不会被当成权威结论返回；保留可解释的降级状态。
- [x] 加入无需提炼的任务、有效用户反馈、经审核的失败教训，避免强迫所有任务产出记忆或错误阻断正常档案更新。
- [x] 实现来源验证与对账，复用生命周期、graph outbox和vector任务；生成候选只进入pending_review，发布仍由既有管理员API执行。
- [x] Run: `venv/bin/python -m pytest tests/test_memory_candidate_handoff.py tests/test_memory_access_policy.py tests/test_memory_lifecycle_service.py tests/test_context_retrieval_service.py tests/test_graph_memory_operations_service.py -q`；预期全部通过。
- [x] 用隔离任务演练队列暂停/恢复；业务执行次数必须始终为1，候选最终至多1条。保存恢复账本及审查材料，独立提交。

**验收：** 上述7组及竞争/降级用例全部通过；未审核与已失效内容不进入权威检索；候选可追溯真实来源；跨库中断不重跑业务；提炼进度与任务交付进度分开。

**回滚：** 停止新提炼并保留持久作业，不删除已审核记录；必要时经生命周期撤回新发布项并处理投影。不会回滚已完成业务步骤或绕过管理员审核。

**实际验收：** 2026-11-16T07:21:37.427031+00:00，代码 `fdb1ed82a7746ca35e1e4dcec0890d206e5b3c0a`，隔离基线 `f875caa66644e1e3f437b2217da8a3a600c052d7`。72项来源/竞争专项、246项聚焦及部署后同组回归通过；现网shadow模式下72项准入另行通过。全量1433 passed、9 failed、228 skipped、2 xfailed，9个失败节点与1361通过的新鲜基线完全相同，无新增失败。部署后4个Agent、9类真实PostgreSQL/独立记忆SQLite演练通过，队列中断后业务一次、候选一条；根目录配置与旧镜像诱饵检查通过。真实签名图谱桥验证了撤回、恢复、项目范围和全局控制。25个文件已部署；三项健康200、两个Worker正常、原生配置及四AGENTS不变。1条旧项目档案记忆按生命周期撤回并清理图谱，审核历史保留。详见 [T05回执](../../OPENCLAW-P1B-T05-MEMORY-SOURCE-RECOVERY-20261116.md)。

## T06 — P2：展示有效 Skills、Hooks 和调度状态

**Files:** Create `services/agent_capability_audit_service.py`、`tests/test_agent_capability_audit.py`；Modify `services/skill_manager.py`、`routers/agents_router.py`；复用 T01 manifest 和现有记忆矩阵脚本。

**Interfaces:** `AgentCapabilityAuditService.inspect(agent_id: str) -> dict` 返回 `declared/discovered/config_enabled/eligible/agent_allowed/session_snapshot/last_verified_invocation/blocked_reasons`；Hook含注册和最近触发状态；cron含调度所有者和有限时间窗的运行结果。未观测到的阶段返回unknown，不填false冒充未启用。

- [x] 写声明允许但全局禁用、缺binary、重复同名不同哈希、旧快照、Hook仅eligible、历史错误但近期恢复的fixture。
- [x] 实现按来源版本审计，先确认原生或现有API已经提供的字段；新增视图不另建调度器。
- [x] Run: `venv/bin/python -m pytest tests/test_agent_capability_audit.py tests/test_skills_v3.py tests/test_agent_team_router.py -q`。
- [x] 16/16覆盖；逐项评审无关专业Skills和副本；修正失效知识引用与旧说明。保持有意禁用项，发布可回滚的角色差异后提交。

**验收：** 每种“为什么不可用”可解释；当前清单和历史快照分开；不把74发现、46eligible或24快照当成同一指标。后续扩大规则试点使用本矩阵验证。

**实际验收：** 2026-11-16T11:50:13.856769+00:00，代码`49e80f66b2810bee30470019aeaeebab5c48c4ad`。16/16覆盖，54项专项、58项聚焦及部署后同组通过；全量1487通过，保留新鲜基线同组9失败，无新增失败。角色权限差异0，11项禁用保持；2处Ratchet引用及旧记忆说明修正。Hooks实际注册/触发与验证调用仍为unknown，历史会话不冒充当前。详见[T06回执](../../OPENCLAW-P2-T06-CAPABILITY-MATRIX-20261116.md)。

## T07 — P2：项目工作台与可再生 PROJECT.md

**Files:** Modify `services/command_center/queries.py`；Create `scripts/export_project_workbench.py`、`tests/test_project_workbench_export.py`。界面沿用现有task-workbench页面和API，不新建第二任务系统。

**Interfaces:** 导出器按已授权 project_id 查询既有 task-workbench/delivery-evidence/run-ledger，输出目标、当前批准计划、阻塞、证据、产物和提炼状态，附 `generated_at/source_revision`；目标文件位于已解析的项目工作目录。

- [ ] 测试已完成、阻塞、等待审批、重新规划、取消、无提炼、待审、来源不可用等状态；路径/下载沿用范围检查。
- [ ] 实现只读视图；编辑PROJECT.md不反向更新任务，过期视图有时间戳和刷新提示。
- [ ] Run: `venv/bin/python -m pytest tests/test_project_workbench_export.py tests/test_command_center_router.py -q`；在10个隔离任务上核对API和视图一致。
- [ ] 记录生成位置和重建方式，交项目经理验收后提交。

**验收：** 可删除后重建；无影子状态；当前版本与证据可点开；业务完成/执行结束/验收通过/记忆发布不会混为一个状态。回滚只关闭导出，不影响任务库。

## T08 — P2：完成审核记忆检索的效果验收

**Files:** Modify `services/memory_retrieval_evaluation_service.py`、`scripts/memory_effectiveness_integrated_gate.py` 的现有用例与报告流程；复用 `scripts/memory_release_gate.py` 和 `tests/test_memory_retrieval_evaluation_service.py`、`tests/test_memory_system_matrix.py`。

**Interfaces:** 复用 `/api/v3/context/evaluations/retrieval/*` 现有资源；先审核现有35个draft case及in_review批次，不重新造一批同名样本。使用 existing expected/forbidden source refs 和审核记录。

- [ ] 对35个草案逐项审核，覆盖正向回忆、跨用户/项目、撤回/过期/冲突、无依据弃答、语义近似；不足的类别补充用例，不能为了凑35项降低质量。
- [ ] 在隔离数据和已授权评估范围运行baseline/图谱/向量shadow比较，记录数据版本、有效样本分母、失败case及延迟。
- [ ] Run: `venv/bin/python -m pytest tests/test_memory_retrieval_evaluation_service.py tests/test_memory_retrieval_service.py tests/test_memory_system_matrix.py tests/test_memory_release_governance.py -q`。
- [ ] 提交效果报告并走既有发布门禁，向量融合不因“基础设施ready”自动晋级。

**验收：** 权限泄露、无效来源被作为权威引用均为0；在已审核相关样本上拟定Hit@5≥90%、引用有效率≥95%，同时满足已有更严格门槛；弃答类单独评估；未达标保留shadow并给出失败清单。健康5/5不能替代效果验收。

## T09 — P2：现有知识域的单项目 shadow 试点

**Files:** 复用 `services/knowledge/{runtime,context,bridges,retrieval,maintenance,backup}.py`、4组现有知识迁移、`scripts/knowledge_preflight.py`、`scripts/knowledge_backup.py`、`tests/knowledge/*`。新增fixture与报告放 `evals/knowledge/`，不另建知识服务。

**Interfaces:** 沿用 `KnowledgeContextService.build/capture`、`KnowledgeBridges.import_reference/propose_memory`；一项目一显式space映射，`mode=shadow/injected=false`；Memory提案维持export_only。

- [ ] 在隔离PostgreSQL检查现有迁移、项目/空间授权、固定修订、来源hash、撤回以及备份恢复测试；生产不先开写入或迁移。
- [ ] 从已验收成果和现有知识库中选10份有明确授权/来源的试点材料，保留原文和派生关系，编写预期/禁止引用集合。
- [ ] Run: `venv/bin/python -m pytest tests/knowledge -q`；执行现有 preflight 的只读检查，再按已验证配置做单项目shadow试点。
- [ ] 比较shadow和既有context pack；记录预算、固定修订、来源链接和失败原因；不得更改基线记忆选择顺序。
- [ ] 交付备份恢复证据和检索差异报告；正式注入仍关闭。要晋级必须另行实现/验收同步依赖检查及发布门禁，不能只改enabled开关。

**验收：** 来源修订/范围不合法时阻断；shadow失败保留既有流程；正式注入0次、自动Memory发布0次；备份可恢复。回滚关闭试点开关，保留审计和源材料。

## T10 — P3：按需对齐原生 TaskFlow 与3021执行引用

**启用条件：** T06证实存在需要跨提示/重启等待的detached流程，而且现有映射不足。若没有此需求，记录“不需要适配”的证据即可，不强造流程。

**Files:** 若确有缺口才Create `services/openclaw_taskflow_adapter.py`、`tests/test_openclaw_taskflow_adapter.py`；Modify现有 `services/openclaw_task_executor.py` 和执行元数据映射。

**Interfaces:** 保留原生 `managedFlows`/只读 `flows` 的职责，记录 `mission_id/plan_version/step_id/work_run_id/native_flow_id/native_revision`。所有native变更遵守其expectedRevision；3021业务状态仍走原门禁。

- [ ] 用受控flow证明创建/等待/恢复/取消/重启后查找及revision冲突行为。
- [ ] 若已有映射足够，仅补测试和说明；有缺口才实现薄适配，禁止双向猜测状态或创建第二任务队列。
- [ ] Run新增适配测试及 `tests/test_work_run_at_most_once.py`；断言native完成不能直接把mission设为completed。

**验收：** 同一执行仅一条关联；冲突可重试且不重复业务副作用；等待/取消状态可解释；3021门禁不可绕过。回滚停止创建新关联，保留既有原生flow和执行账本。

## T11 — P3：把经验证的经验转为规则或 Skill 变更提案

**Files:** 扩展现有 `services/memory_feedback_service.py` 的提案元数据、`services/agent_policy_service.py` 的版本发布校验；Create `tests/test_learning_change_proposals.py`。Skill源仍放入实际生效的既有Skill根目录，不创建另一套学习库。

**Interfaces:** 从已发布且有效的经验和检索效果反馈提出 `rule_change/skill_change` 文档任务，沿用3021规划、开发审查和证据；不后台改AGENTS、不直接改工具允许列表。上述类型为提案元数据，不新增原生MemoryCandidate状态。

- [ ] 选一个有重复问题和可复现用例的真实改进；预先规定成功、回归和失败反例，不把一次主观反馈直接改成常驻规则。
- [ ] 写“提案不等于发布”、作者/审查者分工、来源过期、行为回归、回滚等测试。
- [ ] 通过既有开发流程修改单一规则/Skill，比较变更前后同组评估；公共Skill只保留一个受控源。
- [ ] 产出规则版本、Skill来源哈希、回归报告和回滚记录，提交审查。若不能证明改善，拒绝提案并保存原因。

**验收：** 有复现和对照证据；所有常驻行为变更经过现有审查/发布门禁；任何提炼、图谱或自我改进脚本都不能自行扩权或发布。回滚恢复上一源版本并同步原生投影。

## 首批总验收与交接

- [x] T01/T02：16 Agent位置和原生存储被正确解析；辅助摘录至少两个周期去重与故障恢复通过。
- [x] T03：4个试点新会话的规则版本和上下文回执可核对；旧快照清楚标时，不能代替新验证。
- [x] T04：10类正负用例全部符合预期；试点强制门禁确有enforced=true记录；无证据不能完成。
- [x] T05：任务完成后的队列中断可恢复，业务执行一次、候选至多一次；未审核/失效/跨范围内容不可进入权威检索。
- [ ] 回归现有记忆主门禁、隔离矩阵和相关任务测试；新报告带时间、部署版本、来源hash和失败项。
- [ ] 实际结果保存到3021既有evidence/artifact；设计、任务进度和规则/Skill说明同步更新，只有通过验收的任务标为completed。

方案自查：三条主线分别由T03、T04、T05承接；已确认升级兼容问题由T01/T02先处理；5类Review Focus均有测试归属；新增DTO和接口均明确为拟新增；T01/T02的生产部署、最小provider兼容配置和任务进度已记录；其余任务没有提前标为完成。

## P1-A 实施回执

验收时间：2026-11-08T11:00:04.111473+00:00。T01/T02 completed；代码 `145a4d2b247643fe537ed97ab08cbaec2bafe2e3`（前置T01 `78d1a4cf6315a2ce38486dec6e3348df39f927ab`）。[详细记录](../../OPENCLAW-P1A-NATIVE-MEMORY-20261108.md)。

77项专项通过；真实CLI隔离合成库2、0、1、0条；生产首轮94条，索引provider问题被显式报告，最小配置修复后两轮均0条且pending_indexes清空。原有原生历史完整保留，长期MEMORY哈希不变，API三项健康200，两个worker运行，新接口未认证401。30分钟间隔保留，第二轮kickstart恢复，第三轮为自然调度。

实现裁定：独立v3管理员路由；共享helpers且部署脚本为指向后端源的软链接；launchd改用现有venv；只补齐已有Ollama embedding provider并关闭模型发现和节点推理，不安装/下载模型；窗口缺口保留游标并要求对账；首轮每个既有会话尾部80事件，旧历史省略可见。当前安装版本的真实合成原生库用于协议验收，压缩后缺口与空窗口使用隔离导出fixture验证，没有在线强制压缩。

全量1194 passed、8 failed、5 errors；其余失败/错误在基线全部复现，不宣称全绿。任务进度以本已批准计划跟踪，没有重复创建3021可执行业务mission。首批总验收中的T03—T05及完整记忆效果/发布门禁仍待对应阶段；本轮的权限隔离回归不替代那些后续验收。

## P1-B规则试点实施回执

验收：2026-11-09T23:40:31.654392+08:00，T03 completed；[详细记录](../../OPENCLAW-P1B-T03-POLICY-RECEIPT-20261109.md)。规则 `2026.11.09-pilot.1`，代码 `ac680c69126bc15c9350563a234aa8cdb904ccaa`。4个新会话的原生完整注入、来源摘要、Skills快照及不提供答案映射的场景核验通过；83项相关测试通过，生产回读4条最终版本回执。全量1280通过，另13项失败/错误与基线相同。

实现裁定：服务器typed失败接入现有重新规划控制，模型JSON仍不能伪造；journal支持prepared/部分回滚重试及原始缺失恢复；丢失密钥时拒绝未验证回滚；用户提交项目引用只作真实task约束来源，不冒充注册库权威；非托管原生规则和运行配置变更保守要求重规划；必需规则与记忆不足说明均不截断。截至本节T03验收时T04及后续仍待实施；最新状态见下方T04回执。

## T04 实施回执

T04 completed，2026-11-11T01:43:22.555682+08:00；[详细记录](../../OPENCLAW-P1B-T04-EVIDENCE-GATE-20261111.md)。独立审查后一次修复，通过212项聚焦与10类部署后验收。全量1357通过，8失败/5错误与1280通过的新鲜基线相同，无新增失败。冻结scope/回执、实际来源读取、单赢家context及模糊失联停止重跑均复用现有状态所有者。三项健康200、两个Worker正常，配置/四AGENTS不变。T01—T04 completed，T05—T11 proposed。

## P1-B T05 完成回执（2026-11-16）

T05 completed，实施时间与验证范围以本节及结构化进度为准。T01—T05 completed，T06—T11 proposed；没有创建新的3021业务mission来替代本计划的进度。

本批复用现有任务事件、候选持久队列、管理员审核、生命周期及图谱/向量outbox。隐式来源只允许规范PostgreSQL；直接用户反馈沿既有API；项目来源的profile候选存入项目记忆。attention与job_status说明死信/人工处理，公平对账不重跑业务，同计划失败尝试不消耗最终交付的提炼决定。旧任务无决定仍为unrecorded，人工核对；未知旧发布pin拒绝权威检索，需重新审核或提案。

保留基线9项失败及旧财务空库迁移问题；本轮不宣称冷安装全量迁移已通过。缓存/扫描效率优化延至T08测量，不削弱最终复核；T04远程提示Minor继续独立跟踪。[完整实施与回退](../../OPENCLAW-P1B-T05-MEMORY-SOURCE-RECOVERY-20261116.md)。

## P2 T06 完成回执（2026-11-16）

T01—T06 completed，T07—T11 proposed。本节2026-11-16T11:50:13.856769+00:00结果优先于上方各历史阶段的旧状态描述。[矩阵、来源、边界、回退](../../OPENCLAW-P2-T06-CAPABILITY-MATRIX-20261116.md)。
