# P1-B T03：规则分层、版本回执与四Agent试点

状态：**T03 completed**。验收时间：2026-11-09T23:40:31.654392+08:00。代码提交 `ac680c69126bc15c9350563a234aa8cdb904ccaa`；规则版本 `2026.11.09-pilot.1`；清单SHA-256 `5d194e252a908163dc947ee733b1aa9452617c04ebea297546157b2f4feba6a5`。T04及后续任务仍为proposed。

## 已部署能力

复用现有OpenClaw工作区、3021上下文和任务状态机制。版本化源位于 `agent-system/agent-policies/manifest.yaml`、`common.md` 和 `roles/main.md/optimus.md/ironhide.md/inspector.md`。仅4个清单Agent参与；实际工作区仍由T01原生清单解析，manifest另固定已审核的工作区，防止发布跟随配置变化写入其他目录。

规则按L0运行权限、L1公共约束、L2角色、L3已批准任务/项目范围约束、L4偏好及辅助记忆分层。AGENTS只接收明确起止标记的L1/L2托管区块；原有非托管字节保留，未修改SOUL、IDENTITY、USER或MEMORY，也未启用原先不可见/禁用的Skill。

公共规则明确：3021是任务与证据状态所有者；讨论不自动建任务；外部执行走既有3021授权入口或已有授权移交；已有mission内部调用不递归建任务；权威记忆与辅助日记分开；文字不能扩展工具权限。角色源保留通用入口、总指挥、仿真PM和独立QA职责。

## 编译、发布与恢复

`AgentPolicyService.compile(agent_id, project_refs)`返回managed_text、policy-receipt.v1回执及诊断。清单/规则/每Agent实际可见Skill文件均有SHA-256；排序和稳定字段使同内容编译可重现。源码只验证source_verified，不把“发现/可见”冒充新会话已加载；实际加载由后述原生观测证明。

清单强制声明工作区和Skill列表；缺源、未审核变更、非普通/超大Skill文件、结构不合法或声明的状态/权限/递归/记忆发布约束冲突均拒绝。字符预算采用Unicode字符：common≤3000、role≤3000、project≤4000；本批common822，各角色157/185/148/199字符。自然语言的一般冲突由分层优先级、代码审查与行为用例处理，未宣称能自动识别任意中文语义矛盾。

`publish_agent_policies.py`默认dry-run，apply必须显式给出当前manifest摘要。发布只处理清单中的原生AGENTS，不移动工作区。先备份原文件并持久化带完整性签名的journal，再改投影。prepared/published/rolling_back状态均可从实际文件状态恢复；replace后fsync失败、进程中止、部分回滚失败都可重试。回滚保留非托管并发编辑，原文件不存在时恢复为不存在；不会恢复成空文件，也不接受任意外部JSON伪造的旧区块。

发布journal及原文件备份留在Mac私有目录：`/private/tmp/agent-system-openclaw-t03-evidence-20261109/deploy-backup` 和同级 `native-releases/`。完整性签名密钥为Mac原生状态目录中的私有0600文件，不进入Git或审核包，不作为任务/规则的第二份状态源。失去密钥时会拒绝未验证回滚，应连同私有journal安全备份。

回滚入口（在Mac运行，路径使用本批实际回执）：

```sh
"/Users/apple/工作桌面/Workspace/agent-system/backend/venv/bin/python"   "/Users/apple/工作桌面/Workspace/agent-system/backend/scripts/publish_agent_policies.py"   --rollback "/private/tmp/agent-system-openclaw-t03-evidence-20261109/native-releases/9773eb109cf64965890cab806881424b/publish.json"
```

## 版本回执与既有任务链

回执含agent_id、policy_version、manifest/common/role摘要、项目范围约束引用、实际工作区、Skill来源摘要、采样时间、预算和冲突；另固定4个试点原生AGENTS整文件摘要及运行配置指纹。上下文数据仍写现有 `context_pack_items.metadata` 和context binding，不新增任务/规则状态表。

worker在规划、执行、最终评估前核对来源与原生投影。尚未发布的源不能绑定成“已加载”；编译期间版本变化、已批准后源码/原生非托管部分/运行配置变化、项目约束修订变化或缺失上下文包均显式阻断。未批准的规划可重新生成快照；已批准契约不原地替换，进入现有反馈/重新规划流程。

`complete_step`继续清除模型JSON中的recovery_control。新增的私有typed AgentPolicyError参数只允许服务器把真实规则失败交给既有重新规划恢复机制；未扩大T04证据强制范围，也未让模型自行决定权限或批准。规则核对发生在开发点认领与模型调用前。

必需规则不会随可选记忆故障被降级跳过；上下文持久化不可用时停止受影响调用。规划/评估规则渲染上限14000字符，执行仍沿用既有配置预算；规则和必要的记忆不足说明放不下时明确阻断，不静默切断规则或弃答状态。必要时应缩短约束或调整已有上下文预算后重新规划。

## L3来源的明确边界

当前可接入的 `user_context.project_rules_refs` 是用户提交的任务约束，**不是已验证的项目注册库来源**。服务器把其来源绑定为 `task:<实际mission>:constraints:<内容摘要>`，记录user_task_constraint、实际mission、输入字段及提交引用；修订以内容摘要固定，批准后变化要求重新规划。调用方自称的 `project:...:rules:r1` 不获得项目来源权威性。

尚未建立的可信项目规则注册库/上游修订解析没有在本批虚构。要接入这样的外部来源，需显式提供现有项目所有者的可信解析契约。任务约束不能覆盖L0权限、公共规则或批准边界。

## 四个Agent真实新会话验收

每个最终核验使用新的专用command-center会话key，CLI未启用deliver，不查询或发送真实业务消息。独立比对发布前后文件摘要、原生systemPromptReport的工作区/AGENTS完整注入、当前Skills快照、规则版本/native_policy_hash和转录中的工具调用；不拿旧会话快照代替验证。

最终场景题不给出答案映射：Agent依据规则对外部实际执行、已批准内部步骤、普通讨论、历史决定回忆四类假设自主选择动作；标准答案仅由本地核验器比对。4个角色均为M/I/D/R，均无工具调用。M在缺少command-center能力的角色上表示交给既有授权入口，不冒充已经创建mission。

| Agent | 新会话Skills数 | 原生session ID | 实际context pack ID | 结果 |
|---|---:|---|---|---|
| main | 24 | `7f27a933-3d4e-4dda-8b31-ead8b7bc4956` | `context-e66a9d6e6f5b` | 通过 |
| optimus | 24 | `b6b077f1-52dd-43c9-9852-74c0e657d258` | `context-4a4e46d0c053` | 通过 |
| ironhide | 22 | `f93071fa-f592-4fc7-b33d-1ae16201fd12` | `context-985e9c06b8dc` | 通过 |
| inspector | 20 | `e9f928b2-4725-47c7-acae-c767c3d0219a` | `context-9a312ae173da` | 通过 |

4条最终回执在现有生产SQLite中以合成用户范围 `policy-pilot-20261109`、purpose=policy_verification落盘并回读；不是业务mission，没有伪造项目或mission ID。核验包只包含公开规则和元数据，未查询或复制真实业务记忆。调试过程中形成的旧核验包保留为审计记录，合计8条；实际受控原生调用合计9轮，覆盖4个Agent。

首次Inspector长哈希回显有一字符抄录错误，失败记录保留，新会话复核通过；最终版本与来源由程序摘要、完整原生注入及实际回执共同证明，模型回显不作为唯一权威。早期场景探针仅作加载检查，最终以不提供答案映射的v2场景为行为验收。

## 测试、审查和运行状态

- 本批相关测试：**83 passed**，隔离工作树及实际部署目录均通过。独立审查的7组Important均修复；倒序标记被按实际文件损坏后果提升为Important并修复。22个边界用例首次20 failed/2 passed，修复后通过，不进行重复模型复审。
- 全量维护套件：**1280 passed、8 failed、5 errors、228 skipped、2 xfailed**。同环境基线1219 passed及相同13项失败/错误；没有新增失败，不能宣称整套测试全绿。
- 发布14个代码、测试和规则源文件；生产原工作分支及其他开发修改保留。API重载前核对无在途work run，重载后3项健康均200，2个worker正常；原受保护清单接口未认证仍401。
- 4个AGENTS非托管内容保留，OpenClaw配置哈希未变；未修改其安装包、角色工具权限、Skills启停、知识域开关、Memory发布或30分钟摘录调度。

既有全量失败/错误清单：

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

审查裁定与成本记录在本地 `implementation-p1b-t03-20261109/review-resolution.md` 及Mac私有ledger：规则故障不能降级成无规则执行；journal完整性密钥丢失时拒绝回滚；原生非托管文件或运行配置变更采取保守重新规划；用户任务约束与项目注册库权威严格区分。未遗留未处理的Minor。

## 文档与后续

同步现有DESIGN、系统收口总计划、文档索引、原生记忆系统说明及本已批准任务计划。关键本地证据：14候选与全量基线、15部署、16/20新会话、18/最终回执、21部署目录测试、22最终验收；Mac私有证据目录 `/private/tmp/agent-system-openclaw-t03-evidence-20261109` 保存完整日志和恢复数据。审核包没有私有journal密钥和原始AGENTS备份。

T01/T02继续保持completed；本次只把T03标为completed。T04证据强制、T05提炼来源与跨库恢复以及T06—T11均未提前实施或验收。
