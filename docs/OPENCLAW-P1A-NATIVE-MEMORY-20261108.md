# P1-A T01 / T02 实施与验收记录

验收时间：2026-11-08T11:00:04.111473+00:00。任务状态：**T01 completed；T02 completed**。本记录补充原设计的实现结果；T03—T11 仍为 proposed。

## 结果与版本

T01 将记忆浏览、context 辅助检索和 awareness 的 Agent 位置统一到原生清单；T02 将失效的 sessions.json 摘录改为当前原生事件导出，恢复辅助笔记和原生索引的更新。路径解析覆盖16/16 Agent。现有3021、任务库、审核记忆、知识域和调度职责继续复用。

- 代码提交：T01 `78d1a4cf6315a2ce38486dec6e3348df39f927ab`；T02及边界修复 `145a4d2b247643fe537ed97ab08cbaec2bafe2e3`。
- 隔离分支：`codex/openclaw-p1a-native-memory-20261108`；工作树 `/private/tmp/agent-system-openclaw-p1a-20261108`。
- 部署：10个运行文件、8个测试/fixture文件逐文件校验后同步；保留生产分支及其他未提交修改。
- 安装版本：OpenClaw包 `2026.8.2-zh.1`，CLI `2026.8.2 (0965053)`；未修改其安装源码。
- 备份和完整私有证据：`/private/tmp/agent-system-openclaw-p1a-evidence-20261108/deploy-backup` 及其父目录。配置备份含凭据，保留在Mac的受限目录，不进入本地审核包或Git。

## T01 实际实现和接口

`OpenClawRuntimeInventoryService` 通过既有 `openclaw_command()` 调用原生 `agents list --json`、`sessions --agent <id> --json` 和版本查询，返回显式配置、实际工作区、物理会话库、版本、配置指纹、采样时间和历史工作区绑定。构造无I/O；缓存60秒且配置哈希变化立即失效。未知Agent/CLI错误不会回落到拼接路径。历史绑定读取失败单独报告诊断，不能将其解释为“没有历史绑定”。

`main` 实际工作区是 `/Users/apple/.openclaw/workspace-main`，与旧的 `/Users/apple/.openclaw/workspace`、`/Users/apple/.openclaw/workspace/agents/main/workspace` 分开。未迁移或合并这些目录。

已上线 `GET /api/v3/agents/{agent_id}/runtime-manifest`，复用现有管理员角色认证，只返回白名单元数据。为保持现有v2 Agent接口前缀，路由放在独立的 `routers/agent_runtime_router.py` 并由 `main_slim_v2.py` 挂载。未认证401；非管理员403；未知Agent404；原生解析不可用503。生产验证了路由存在及未认证401，管理员成功和错误分支由隔离HTTP测试验证，未伪造生产管理员身份。

记忆文件访问保留原有用户/项目范围检查，并补齐路径包含和软链接检查：memory根目录不能跳出已解析工作区；树、搜索和直接读取均不能借软链接读到其他Agent。

| Agent | 当前工作区 | 原生会话库 |
|---|---|---|
| bumblebee | `/Users/apple/.openclaw/workspace/agents/bumblebee/workspace` | `/Users/apple/.openclaw/agents/bumblebee/agent/openclaw-agent.sqlite` |
| donatello | `/Users/apple/.openclaw/workspace/agents/donatello/workspace` | `/Users/apple/.openclaw/agents/donatello/agent/openclaw-agent.sqlite` |
| inspector | `/Users/apple/.openclaw/workspace/agents/inspector/workspace` | `/Users/apple/.openclaw/agents/inspector/agent/openclaw-agent.sqlite` |
| ironhide | `/Users/apple/.openclaw/workspace/agents/ironhide/workspace` | `/Users/apple/.openclaw/agents/ironhide/agent/openclaw-agent.sqlite` |
| jazz | `/Users/apple/.openclaw/workspace/agents/jazz/workspace` | `/Users/apple/.openclaw/agents/jazz/agent/openclaw-agent.sqlite` |
| leonardo | `/Users/apple/.openclaw/workspace/agents/leonardo/workspace` | `/Users/apple/.openclaw/agents/leonardo/agent/openclaw-agent.sqlite` |
| main | `/Users/apple/.openclaw/workspace-main` | `/Users/apple/.openclaw/agents/main/agent/openclaw-agent.sqlite` |
| michelangelo | `/Users/apple/.openclaw/workspace/agents/michelangelo/workspace` | `/Users/apple/.openclaw/agents/michelangelo/agent/openclaw-agent.sqlite` |
| optimus | `/Users/apple/.openclaw/workspace/agents/optimus/workspace` | `/Users/apple/.openclaw/agents/optimus/agent/openclaw-agent.sqlite` |
| perceptor | `/Users/apple/.openclaw/workspace/agents/perceptor/workspace` | `/Users/apple/.openclaw/agents/perceptor/agent/openclaw-agent.sqlite` |
| raphael | `/Users/apple/.openclaw/workspace/agents/raphael/workspace` | `/Users/apple/.openclaw/agents/raphael/agent/openclaw-agent.sqlite` |
| ratchet | `/Users/apple/.openclaw/workspace/agents/ratchet/workspace` | `/Users/apple/.openclaw/agents/ratchet/agent/openclaw-agent.sqlite` |
| shockwave | `/Users/apple/.openclaw/workspace/agents/shockwave/workspace` | `/Users/apple/.openclaw/agents/shockwave/agent/openclaw-agent.sqlite` |
| soundwave | `/Users/apple/.openclaw/workspace/agents/soundwave/workspace` | `/Users/apple/.openclaw/agents/soundwave/agent/openclaw-agent.sqlite` |
| ultra-magnus | `/Users/apple/.openclaw/workspace/agents/ultra-magnus/workspace` | `/Users/apple/.openclaw/agents/ultra-magnus/agent/openclaw-agent.sqlite` |
| wheeljack | `/Users/apple/.openclaw/workspace/agents/wheeljack/workspace` | `/Users/apple/.openclaw/agents/wheeljack/agent/openclaw-agent.sqlite` |

上述清单来自最终验收时重新读取的原生数据，配置指纹均为 `sha256:62e3fecb15da46b008bb7216fe2e2f505c4f61da3f79596aa49a2012624d1b39`。当前工作区与历史会话绑定分别保存。

## T02 原生会话读取、写入和恢复

读取仍由OpenClaw原生命令负责，使用 `sessions` 列表和 `sessions export-trajectory`。部署适配器不自行写原生SQLite。来源协议为 `openclaw-trajectory.events.v1/<CLI版本>`。

现场发现 `session-branch.json` 某些节点会被原生诊断脱敏为字符串，不能作为稳定增量源。因此采用导出的 `events.jsonl` 中 `sourceSeq/entryId/parentEntryId/data.message` 事件封套；结构化branch只在可验证时辅助提供来源标记。校验manifest版本、文件字节数、事件总数、会话身份、序号唯一性、父链、叶节点和分页完整性；缺记录、重复ID、未知schema或窗口换代均报告degraded/gap并保留游标。

受控导出暂存在 `H/tmp/memory-extract` 的私有临时目录，读取后清理。只有经过筛选的用户/助手文本进入辅助摘录；工具、控制事件、内部提示及其后续内部助手回复仅用于推进位置，不携带正文。摘录不等于审核记忆，不自动发布长期Memory。

首次接入每个既有会话采用尾部80个源事件，明确记录 `bootstrap_omitted`；本次合计跳过较早的 1259 个源事件，**没有宣称完成全部历史回填**。接入后新会话从头读；单Agent每轮最多写30条，延后的会话也保留固定起点，下一轮继续。重写/压缩导致旧锚点不可验证时需人工对账，不猜测游标，也不强制压缩真实会话来验收。

沿用 `H/cron/memory-extract-state.json`，从v2显式升级到v3；保留旧files/seen_ids及 `.json.v2.bak`。损坏、缺字段、缺锚点的状态不自动重置。全局非阻塞锁防止重入。成功写入后才提交对应Agent游标；其他Agent失败不丢失已成功的进度。

辅助笔记追加到各自实际工作区的 `memory/short-term/YYYY-MM-DD.md`。使用追加、独占创建、软链接拒绝、完整起止事件标记和fsync；不重写整份日记。已落盘但状态未提交可重试去重；不完整片段保留现场并报告错误。索引失败保存在 `pending_indexes`，后续重试只刷新索引，不重复笔记。

## 部署中修复的两个运行依赖

1. 原launchd任务使用系统Python，复用后端模块时触发既有 `services/__init__.py` 的SQLAlchemy依赖缺失。已备份plist，将其 `ProgramArguments[0]` 改为既有 `B/venv/bin/python`；未安装全局依赖。`H/scripts/auto-memory-extract.py` 现为指向 `B/scripts/openclaw_memory_extract.py` 的软链接，源和部署共用同一实现。WorkingDirectory、日志和1800秒间隔保留。
2. 首轮写入成功，但10个索引刷新都返回 `Unknown memory embedding provider: ollama`。原配置已选择本机 `ollama/nomic-embed-text`，新版bundled provider却被旧 `plugins.allow` 排除。先用私有候选配置通过原生配置校验和一次索引（ultra-magnus，52文件），再仅增加 `plugins.allow += ollama` 及 `plugins.entries.ollama.enabled=true`，并显式设 `discovery.enabled=false`、`nodeInference.enabled=false`。其他解析后的配置字段与原配置完全一致；模型、端点、凭据、Agent权限和Skills配置未调整，没有下载模型或发起Agent对话。

原配置哈希 `b299858d0b4516a3e5c298a30e0073db8089d6d2b1d8475d3d3b78cd084e76c5`；部署后 `62e3fecb15da46b008bb7216fe2e2f505c4f61da3f79596aa49a2012624d1b39`。本轮包含上述可审查配置变更，不能继续引用早期只读检查的“配置未变化”作为当前部署结论。补丁和原配置备份路径见部署回执。未执行OpenClaw安装升级、doctor修复或强制gateway重启命令。

## 验收证据

| 检查 | 实际结果 |
|---|---|
| 专项回归，提交前/提交后/部署目录 | 77 passed；覆盖路径、权限、原生事件、游标、内部消息过滤、写失败和恢复 |
| 真实安装版本CLI + 隔离合成原生库 | 连续写入计数2、0；加入一条合成消息后1、0；原生转录内容/数量未变 |
| 16 Agent真实数据dry-run | ready，94条可摘录；未写状态、配置、MEMORY或会话 |
| 生产原生会话 | 16个库的原有转录行完整保留；后台追加记录单独核验，不以数据库文件字节相同替代业务历史核验 |
| 生产长期MEMORY | 16个当前工作区的MEMORY文件哈希/缺失状态不变 |
| 生产辅助笔记 | 首轮94条、10个Agent；恢复及最终轮各0条；所有事件标记无重复 |
| 调度和状态升级 | launchd正常退出0；1800秒间隔；v3游标可读；v2备份与部署前状态一致；pending_indexes最终为空 |
| API与worker | /health/live、/health/ready、/health均200；2个worker运行；新接口未认证401 |
| 全量维护测试 `pytest tests -q` | 1194 passed，8 failed，5 errors，228 skipped，2 xfailed；13项失败/错误全部在基线复现，无新增失败 |

生产三轮均通过原有launchd任务执行：第一轮RunAtLoad，第二轮kickstart恢复索引，第三轮由原有1800秒间隔自然触发并被观测。未等待两个完整30分钟间隔，也没有将其描述为长期稳定性浸泡测试。

| 轮次 | 状态记录时间（Mac本地） | 状态 | 新笔记 | 更新Agent数 | 待重试索引数 |
|---|---|---|---:|---:|---:|
| 1 | 2026-11-08T18:16:26.312326 | degraded | 94 | 10 | 10 |
| 2 | 2026-11-08T18:27:57.856683 | idle | 0 | 0 | 0 |
| 3 | 2026-11-08T18:59:02.259744 | idle | 0 | 0 | 0 |

首轮degraded是已记录并恢复的索引依赖失败；随后两轮分别证明索引恢复、去重及idle。无正文进入验收JSON、日志摘要或设计文档。

核验期间后台新增原生记录：`{"bumblebee": 82}`。按创建时间分离新增行后，既有记录的数量和内容摘要与初始基线完全一致；未将外部追加视为摘录器改写历史。因有正常追加，不宣称整库转录总量完全不变。

基线全量结果为1140 passed、9 failed、5 errors、228 skipped、2 xfailed；其中一个旧测试将显式关闭的向量通道期望为not_configured，本次按现有隔离配置修正为disabled。其余失败涉及computer-use规划、旧context管理回填、graph部署和旧tasks路由fixture，未扩展到本批修复。全量套件**未全绿**，清单如下：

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

独立审查提出的7组边界问题和历史绑定诊断问题均有失败复现后修复：会话消失/父链缺口、新会话和延后会话起点、记忆浏览越界、摘录写入软链接、内部轮次正文泄漏、不完整v3状态、并发创建/追加覆盖。原生诊断branch字符串问题另有专门失败回归。生产未运行旧根目录中的live-API测试脚本，数据库测试使用隔离数据。

## 文件与证据索引

运行文件：`services/openclaw_runtime_inventory_service.py`、`services/openclaw_cli.py`、`services/memory_service.py`、`services/context_retrieval_service.py`、`services/memory_awareness_service.py`、`routers/agent_runtime_router.py`、`main_slim_v2.py`、`services/openclaw_memory_policy.py`、`services/openclaw_session_reader.py`、`scripts/openclaw_memory_extract.py`。

本地审核包的 `implementation-p1a/` 保存关键记录：27在线dry-run、28/29合成增量、30代码候选和全量基线对照、31逐文件部署、32c解释器调整、32d实际部署环境测试、33服务恢复、37—43索引故障诊断与兼容修复、36最终验收。`bundle-manifest.json` 校验文档、任务和关键JSON。Mac私有证据目录另保留完整日志、分轮回执、源文件及状态备份。

## 回滚与后续

停止新增摘录时，仅卸载 `ai.openclaw.memory-extract` 原任务并保存当前v3状态、日记标记、pending_indexes和诊断。不要删除会话、重置游标，或回退到“sessions.json不存在但报告成功”的旧行为。原文件、plist和配置均在备份目录，部署回执记录每个文件原始/部署哈希；恢复前核对当前哈希并处理并发修改，逐文件恢复，随后复核API和worker。不要重置生产Git分支或覆盖其他开发工作。

恢复旧provider配置会重新触发索引缺失，需显式保持摘录告警/暂停；恢复旧代码前保留v3状态与新笔记，不用旧v2覆盖当前进度。无需回滚3021业务状态、审核Memory或原生历史。

任务进度更新的是本次已批准实施计划及现有系统设计，没有捏造3021项目/mission ID或创建另一条可重复执行的任务。T03规则分层、T04证据强制、T05提炼来源与跨库恢复继续按原优先级待实施。
