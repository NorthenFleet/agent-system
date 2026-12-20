# P1-B T04：证据强制试点实施与验收

状态：**T04 completed**。验收时间：2026-11-11T01:43:22.555682+08:00。最终代码 `16328ab9b5b1eba07e46f217fd28a5402065d8ce`，首次实现 `6119938013c63e04cbec53c73c77de566da2a530`；隔离基线 `7422c17355d6dc73878f431f515667a61954f734`。T01—T04已完成，T05—T11仍为proposed。本批没有启动知识提炼或扩大到全部Agent。

## 试点范围与责任

真实项目为 `proj-b098ac3dbf`（OpenClaw 团队信息看板），由现有统一项目库只读复核为active，来源 `projects-v3-json`。配置位于 `backend/config/execution_evidence_policy.json`，版本 `2026.11.11-pilot.1`，SHA-256 `212ad33454149b95a65cd3cb6f8b2491a0a26704f7032ec6c6e50b3001387025`。4个Agent为main、optimus、ironhide、inspector；仅新计划中的analysis/testing、风险L0/L1、显式side_effect=false步骤参与。test同义写法在既有边界归一化为testing。

范围外沿用原shadow/pilot/strict选择；已有确定性执行器strict、显式失败、成果完整性与补偿阻断仍优先。T03原生规则版本仍为 `2026.11.09-pilot.1`。当前源码使用13个相关文件，没有新队列、新状态表或另一套任务状态所有者；3021继续拥有任务、成果、证据和交付状态，OpenClaw继续拥有原生执行和权限。

## 计划与接口契约

`evidence_scope_policy.py`校验execution-evidence-policy.v1：结构、版本、开关、真实项目、允许任务、已注册Agent、绝对成果根目录均需有效。配置缺失/损坏会阻止新规划，不静默退出试点；停止招募需显式enabled=false。

save_plan在批准前生成真实step ID，并在现有raw_plan中固定evidence-scope.v1：policy版本/摘要、project、是否选中及原因、当前mission/vN/step成果目录。范围来自服务器，模型提交的同名字段被清除。服务端必须收到规划器实际渲染的planning binding，并在事务内核对其仍是当前版本；并发A→B变化不能把看过A的计划伪记为B。规划失败继续使用现有waiting_feedback，不保存可批准的回退计划。

`resolve_evidence_scope(step,workflow,policy)`组合冻结范围和原有模式，输出mode/enforced/reason/policy_version。`get_execution_receipt_binding(step_id, context_binding=实际渲染绑定)`产生服务器回执，绑定mission/project/plan/step/work_run、planning/execution context pack与版本、Agent、T03规则及原生投影摘要。当前绑定与已渲染内容不一致时使用typed规则失败，进入原有requires_replan流程。模型JSON不能伪造该恢复控制。

证据要求和验收标准继续使用contract_items稳定ID。evidence_required/required_evidence在输入边界同等校验后归一化；无效别名不被丢弃或字符串化。scope下不接受仅凭旧文本匹配的新证据。evidence关联requirement_id、type、source_ref、artifact_key；acceptance_results关联criterion_id与同源evidence_refs，最终完成还会复查当前版本及报告文件。

## 来源、成果与交付校验

受控成果根目录为 `/Users/apple/工作桌面/Workspace/agent-system/data/command-center-artifacts`。每个已选步骤固定mission/vN/step目录，回执只接受该目录内的普通本地报告。通过不跟随符号链接的目录/文件描述符逐层打开，从可信词法路径校验到实际读取；不使用resolve后再open，拒绝父目录/嵌套目录/最终文件的软链接与路径穿越，并从同一文件描述符验证类型、大小和实际SHA-256。上限64MiB；不支持安全描述符的平台拒绝通过。

成果键与来源必须匹配同一已验证文件，冲突键拒绝，完全相同的重复项可归一。已保存的证据metadata继续绑定稳定requirement ID、成果修订与回执；指纹包含当前关联，重试新修订不会覆盖旧审计记录。交付门禁检查所有步骤，而非抽取首个样本；缺门禁、未完成步骤、过期来源、版本变化、显式验收失败或仅ACK不能被最终评估器的success=true越过。

这些检查证明字节、身份、版本与引用一致，不能自动证明任意自然语言报告在语义上真实。报告生产者的可信程度仍需既有权限、可复现命令和独立验收支持。未知远程URI没有可信解析器，继续拒绝通过。

## 并发、租约与恢复

复用WorkRunService.claim_at_most_once，以当前step既有幂等键加evidence-attempt:N保留一次执行权。worker先检查租约、取得该次唯一保留，再初始化可变execution context和认领开发点；重复调用不更换赢家的context，不运行模型或重复认领。输入的mission/project/plan/step等保留字段由服务器值覆盖。

新增bind_execution_context_once仅更新现有work_runs.input_context：核对当前认领者、租约、标记与任务身份，以比较更新固定第一次上下文。必须与mission/step使用同一规范任务仓储；分开的work-run库不获得试点执行权。

租约到期而已有持久保留记录（包括attach前中断）的执行属于结果不明，进入原有失败/反馈并要求重新规划，不自动加attempt重跑；即使generic recovery关闭，scope仍执行预算。没有保留记录且有剩余额度可沿现有流程恢复；已明确记录安全门禁拒绝后的新尝试可在预算内进行。补偿和外部副作用控制仍由原实现负责。

Inspector是已经存在且经T03核验的原生QA Agent；本批只补齐现有command-center registry中的analysis/testing/review身份，修复原先被默认替换的问题。未增加原生工具权限、Skills或路由绑定。

## 10类部署后受控验收

下表均由实际部署源码创建新的合成mission，读取真实项目元数据；全部任务、work_run及context写入私有隔离SQLite。context只装配实际T03公开规则，不检索私人记忆。每例运行一次无害Python断言并写真实物理报告，再分别施加反例，调用真实complete_step和complete_mission门禁。不是向生产PostgreSQL投递10个可自动执行业务任务。

| 类别 | Agent / 类型 | 范围 | step / mission状态 | 交付门禁 | 合成mission ID |
|---|---|---|---|---|---|
| 1 完整证据 | main / analysis | 强制 | completed / completed | 通过 | `mission-8b567f2913da` |
| 2 缺证据 | optimus / analysis | 强制 | failed / waiting_feedback | 拒绝 | `mission-d0675e14f6bb` |
| 3 错误哈希 | ironhide / analysis | 强制 | failed / waiting_feedback | 拒绝 | `mission-d78c5271705b` |
| 4 失效来源 | inspector / analysis | 强制 | failed / waiting_feedback | 拒绝 | `mission-cb97ba5d0096` |
| 5 旧计划回执 | main / analysis | 强制 | failed / waiting_feedback | 拒绝 | `mission-746d302efc30` |
| 6 重复回执 | optimus / testing | 强制 | completed / completed | 通过 | `mission-81ba436cbb0e` |
| 7 仅委派ACK | ironhide / testing | 强制 | failed / waiting_feedback | 拒绝 | `mission-aeaea296732a` |
| 8 显式验收失败 | inspector / testing | 强制 | failed / waiting_feedback | 拒绝 | `mission-f1aa9272554e` |
| 9 租约过期 | main / testing | 强制 | failed / waiting_feedback | 拒绝 | `mission-e3bfb7a6d207` |
| 10 范围外兼容 | optimus / testing | 沿用旧策略 | completed / completed | 通过 | `mission-c989edd4d137` |

重复回执在拒绝第二次complete后逐项对比delivery-evidence，确认成果/证据/门禁未增加或改写。过期租约拒绝迟到完成，已有保留记录不重新执行业务。范围外例使用明确合成的其他项目，只证明兼容路径，不冒充第二个真实项目试点。每例保存原始验证命令、stdout、exit、文件hash、scope与native回执、delivery-evidence/run-ledger；具体记录见审核包 `implementation-p1b-t04-20261110/acceptance-deployed/`。

Mac原始目录：`/private/tmp/agent-system-openclaw-t04-evidence-20261110/acceptance-deployed`。候选代码上先运行同样10类，部署后再用全新ID复测；20例受控过程均无模型调用、真实业务消息或权威Memory发布。没有在生产PostgreSQL进行破坏性并发/故障注入；同仓储并发与异常边界由维护测试覆盖。

## 验证与独立审查

- TDD先保留有效RED记录：scope首次26失败/4通过，交付边界30失败/4通过；后续并发、来源、规划与关联边界复现后修复。早期缺文件/网络失败只作传输故障，未算作行为RED。
- 新增50项scope测试、27项审查边界测试；聚焦回归 **212 passed**，隔离工作树和实际部署目录均通过。
- 新鲜全量基线：1280 passed、8 failed、5 errors、228 skipped、2 xfailed。最终全量：**1357 passed、8 failed、5 errors、228 skipped、2 xfailed**。13个失败/错误节点完全相同，无新增失败；不能宣称整套全绿。逐项比较见 `19-baseline-comparison.json`。
- 一次独立最终审查后完成一次修复：目录链接/检查读取竞争、失联重跑/预算、冷启动上下文竞争、规划渲染版本漂移、Inspector身份、畸形别名。实际复现为16失败/9通过，另2项接口失败；修复后27项边界及212项聚焦全部通过，不以重复模型复审代替验证。最初4项剩余失败是测试错把既有waiting_feedback期望成failed，已纠正断言，状态机未改。
- 延后的Minor T04-F01（建议P2）：通用SSH工作区提示需要区分远程工作目标与本地验证报告，并在报告metadata保留远程引用。当前只验收本地报告链；远程URI解析器仍未实现，不宣称远程组合流程已覆盖。T05/T08/T09的知识发布、来源撤回和效果验收继续归原任务。

既有失败/错误节点：

- `FAILED tests/test_computer_use_regressions.py::test_invalid_planning_never_saves_fallback[not JSON]`
- `FAILED tests/test_computer_use_regressions.py::test_invalid_planning_never_saves_fallback[{"steps":[]}]`
- `FAILED tests/test_computer_use_regressions.py::test_invalid_planning_never_saves_fallback[{"steps":[{"title":"\u7528\u6237\u5ba1\u6279"}]}]`
- `FAILED tests/test_computer_use_regressions.py::test_invalid_planning_never_saves_fallback[{"steps":[{"title":"\u5ba1\u6838","evidence_required":[{"type":"review_report"}]}]}]`
- `FAILED tests/test_computer_use_regressions.py::test_invalid_planning_never_saves_fallback[{"steps":[{"title":"\u5ba1\u6838","output_contract":{"artifact_types":[{"type":"document"}]}}]}]`
- `FAILED tests/test_context_router.py::test_admin_can_inspect_and_backfill_vector_memory`
- `FAILED tests/test_graph_memory_bridge_deploy.py::test_deploy_builds_tests_records_version_and_becomes_noop`
- `FAILED tests/test_graph_memory_bridge_deploy.py::test_plugin_version_change_invalidates_verified_manifest`
- `ERROR tests/test_tasks_router_v2.py::TestTasksRouterV2::test_create_task_success`
- `ERROR tests/test_tasks_router_v2.py::TestTasksRouterV2::test_create_task_missing_title_422`
- `ERROR tests/test_tasks_router_v2.py::TestTasksRouterV2::test_list_tasks_pagination`
- `ERROR tests/test_tasks_router_v2.py::TestTasksRouterV2::test_get_task_stats`
- `ERROR tests/test_tasks_router_v2.py::TestTasksRouterV2::test_get_gantt_data`

## 部署、保护与回退

Mac隔离分支 `codex/openclaw-t04-evidence-enforcement-20261110`保留代码提交，生产仍在原工作分支 `codex/mac-mini-runtime-recovery-20261108`、HEAD `bc319e2e0558aebc720c19e6f87c9fb47fb9dd89`，没有合并/重置其他人的改动。部署前逐文件比对基线字节并备份；以下13个文件独立发布：

- `backend/services/evidence_scope_policy.py`
- `backend/services/command_center/execution.py`
- `backend/services/command_center/missions.py`
- `backend/services/command_center/serialization.py`
- `backend/services/command_center_worker.py`
- `backend/services/plan_quality_service.py`
- `backend/services/execution_evidence_service.py`
- `backend/config/execution_evidence_policy.json`
- `backend/tests/test_evidence_enforcement_scope.py`
- `backend/services/work_run_service.py`
- `backend/services/command_center/workflow.py`
- `backend/services/agent_capability_registry.py`
- `backend/tests/test_evidence_scope_review.py`

备份与部署journal：`/private/tmp/agent-system-openclaw-t04-evidence-20261110/deploy-backup`、同级deployment.json。生产只读复核无在途work_run/mission/step；暂停API和worker-2的整个已有进程树后复查，再原子替换文件，协调重载两个LaunchAgent，不重启OpenClaw Gateway。三项健康200、两个Worker正常、受保护runtime-manifest未认证401。全部源码摘要部署后回读相同；原生OpenClaw配置与4个AGENTS整文件摘要均未变，原Skill启停和Memory开关未变。

回退首选在上述现有scope配置中显式enabled=false并发布新的配置版本，只停止新计划招募；保留已批准计划固定的evidence-scope.v1与V2校验代码、原strict/完整性阻断、失败与补偿记录。配置缺失不能代替关闭。已经选中的计划如需改变范围，走既有取消/反馈/重新规划，不原地放松。

仅在确认没有任何新scope计划且服务处于协调维护窗口时，才可用备份恢复13个源码及其“原本不存在”状态后重载；一旦存在scope计划，不能直接退回不识别冻结契约的旧代码。中途发布失败的恢复记录留在journal，禁止批量把失败标成成功。证据目录用于审计，不能充当另一份运行状态库。

## 文档与后续

本记录、设计第14节、已批准计划T04的5个实施勾选及总验收项、结构化进度同步更新；Mac现有DESIGN、主收口计划、文档索引及原生记忆说明增加本次增量，保留T01/T02/T03历史回执。完成状态为T01—T04；下一项仍为 **T05 提炼来源、审核与跨库恢复**。
