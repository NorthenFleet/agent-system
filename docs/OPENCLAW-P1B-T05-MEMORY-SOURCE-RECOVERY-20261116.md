# P1-B T05：提炼来源、审核与跨库恢复

状态：**T05 completed**。验收时间：2026-11-16T07:21:37.427031+00:00。代码 `fdb1ed82a7746ca35e1e4dcec0890d206e5b3c0a`。T01—T05 completed，T06—T11 保持 proposed。

## 复用现有所有者

任务、批准计划、步骤、当前成果和证据继续由指挥中心规范仓储管理；Mac mini 现网任务所有者为 PostgreSQL。审核候选、context pack、正式记忆与生命周期继续使用现有记忆 SQLite。图谱和向量为可重建投影，不取得任务或审核所有权。

新增 `MemoryCandidateSourceService.validate(candidate) -> SourceValidation`，返回 `valid / reason / source_snapshot / dependency_refs / unavailable`。默认访问现有 `command_center_service`，不会在 PostgreSQL 不可用时改查旧任务 SQLite 镜像。候选来源固定为 `mission-memory-source.v1`，包含用户、项目、Agent 适用范围、mission/plan/step、稳定证据要求和验收标准 ID、当前物理成果 SHA-256、执行回执绑定、验收门禁及依赖修订指纹。

文件验证复用 T04 的目录和文件描述符读取方式，只接受可信根目录内当前 mission/vN/step 的普通本地文件，拒绝路径穿越和符号链接。未知远程 URI 继续拒绝。字节、身份、版本和引用一致不等于自然语言结论自动真实；审核仍需判断结论、有效边界和反例。

## 审核与实际使用

任务派生候选入队和生成时校验来源；管理员批准前、发布事务中和提交后复核。`pending_review` 不生成权威上下文，重复批准沿用原候选和正式引用。公开接口沿用既有管理员权限依赖。

检索排序前、选中后以及历史 context pack 实际渲染前再次准入，原历史快照保持不变。来源暂时不可验证时省略该记忆并给出依据不足提示，不因连接故障永久撤回正常记录；确认来源失效则沿现有生命周期 archive，保留审核记录并排队清理图谱/向量。图谱和向量写入及图谱历史回填也复核来源，来源在外部写入期间失效时撤回投影。

任务派生的 profile 候选受来源项目范围约束，并复用 project_context_memories，不能覆盖全局偏好或其他项目相同键；真正全局反馈仍存 profile_facts。Agent 候选只能引用该 Agent 的实际步骤，未知 Agent/step 明确拒绝。用户通过原档案 API 直接填写或修订偏好，按直接反馈的新修订处理，不继承历史任务已失效的来源限制。经审核的 `failure_lesson` 可以来自真实失败步骤，但任务仍保持失败，不能伪写成功交付。

## 交付与提炼分开恢复

worker 先完成任务和交付门禁。在同一个规范任务库事务中写入 `memory_handoff_decided`，再交给既有 `memory_candidate_jobs`，避免队列故障阻断业务收尾。沿用 mission/plan 幂等键及候选 fingerprint，不新建队列、状态表或另一套任务状态机。

`memory_handoff` 是任务详情中的独立状态解释：pending、queued、completed、skipped、unrecorded、attention；另附 job_status 和最近尝试。候选生成 completed 只表示已交给审核，不表示记忆已发布。空候选明确记 skipped 和原因。queued/completed 回执单调合并，迟到 queued 不回退已完成记录；完成回执丢失可由既有持久作业补回，即使原文件后来撤回也不会伪称候选尚未生成。

`reconcile_handoffs` 和 worker 定期对账只重放持久提炼决定，不重新调用模型或执行业务。升级前完成但没有可恢复提炼决定的旧任务，报告 unrecorded/manual_review_only，不猜测当时没有经验，也不强迫补生成记忆。旧 skipped/completed 记录不会挡住后续待处理决定。

运维入口为 `backend/scripts/reconcile_memory_handoffs.py`：默认只预览状态；`--apply` 交给既有队列；`--apply --process` 同时处理候选并补写回执；`--mission-id` 用于核对指定任务。该入口不自动批准记忆或回放业务。

两库不构成原子事务。实现依靠持久决定、幂等重放、版本复核、生命周期撤回和实际使用准入实现可恢复的一致性；不宣称跨库原子提交，也不把基础设施健康替代 T08 的检索效果验收。

## 部署后验证与现有记录

| 验证 | 结果 |
|---|---|
| T05来源、范围、竞争与恢复专项 | 72 passed |
| 候选与实际部署源码的聚焦回归 | 各246 passed |
| 现网shadow下的来源专项 | 72 passed |
| 维护套件 | 1433 passed、9 failed、228 skipped、2 xfailed |
| 新鲜基线比较 | 基线1361 passed、同9项失败；新增失败0 |
| 规范隔离PostgreSQL + 独立记忆SQLite | 4个Agent、9类新合成任务全部通过 |
| 根目录配置 + 旧SQLite诱饵镜像 | 干净子进程正确选中PostgreSQL |
| 真实签名图谱桥 | 项目/全局范围、撤回、恢复通过；源码与已安装桥一致 |
| 运行回读 | 25文件哈希相同，三项健康200、两个Worker、未登录manifest401 |
| 原生配置与规则 | OpenClaw配置及四AGENTS前后哈希相同 |

9类演练为有效来源审核、缺证据、未审不检索、来源撤回、重复审批、跨范围、队列中断恢复、无需提炼、项目profile。覆盖main、optimus、ironhide、inspector，使用当前T03规则/T04 scope、规范PG任务与work_run、真实文件和独立记忆SQLite。队列中断恢复时业务断言一次，候选最终一条；真实业务/模型调用和正式记忆发布为0。测试PG在结果保存后删除，隔离证据保留。

现场1条项目来源记忆被旧实现放入全局档案，已按现有生命周期归档，候选和审核历史保留，图谱撤回送达；没有自动发布替代记忆。私有SQLite备份仅留Mac，不进入本地审核包。旧的未知发布pin拒绝权威引用，需要管理员重新审核/提案；无提炼决定的历史任务继续manual_review_only，不补造旧决定。

部署后首次扩大回归的两个排序断言读取了现网shadow配置，而隔离基线默认weighted_rrf。测试启动器明确基线配置后246项通过；另外以shadow单独运行72项并通过。没有修改现网融合策略或据此晋级检索效果。

独立审查后完成单轮修复，原42项与新增30项均通过。修复覆盖根配置/镜像拒绝、Agent引用、临时I/O与绑定错误分类、人工新修订竞争、可选提炼容错、公平/死信恢复、同计划失败尝试幂等、真实图谱事件去重、规范标题及来源pin、CLI任务范围、历史读取和旧范围兼容。两个真实客户端夹具另对审查版复现了正确断言失败。见[审查决议](review/openclaw-t05-20261116/review-decisions.md)、[最终验证](review/openclaw-t05-20261116/final-verification.json)。

## 审查后的接口细节

临时PG或EMFILE/EIO/ESTALE等检查失败只阻断引用；确认缺失、哈希错误或执行绑定失效才撤回。撤回前在SQLite写事务中比较当前候选、来源、状态和修订，旧证明不能归档检查期间的新用户反馈。畸形/缺失的可选提炼有独立原因和诊断，不阻断有效交付；失败尝试的审计键不会占用同计划最终交付的提炼决定。

来源永久失效和dead作业进入attention；临时来源故障不因普通重试预算耗尽误判永久失败。对账按最近尝试公平调度，CLI --mission-id只处理指定作业，attention或处理/回执失败返回非零。未知旧pin只能在显式管理员审核中固定或重新提案，不能在检索时自动补成可信来源。

graph/vector项必须解析到审核后的规范记录，未知namespace不能冒充知识；标题从规范记录获取，真实图谱4000字符摘录按对应修订验证。项目派生项使用project可见性，客户端对任何带project_id的项执行范围上限。撤回使用独立稳定event_id，临时故障后的回填恢复复用原graph outbox。

GET /api/v3/context/profile/me复核当前事实；GET /api/v3/context/packs/{pack_id}保留存储原快照，响应区分historical_snapshot与current_eligibility，当前items、引用和支持判定只保留可用项。原content_hash仍标识历史快照，不把过滤视图当成新的持久版本；损坏引用逐项降级。

## 保留事项与实现取舍

空库Alembic upgrade head仍遇到旧财务迁移payments.confirmed_by_user_id重复列；本轮PG演练仅复制现网结构，不复制业务行，不宣称已解决冷安装迁移。基线9项失败、T04远程提示Minor和缓存/扫描效率优化分别保留。

T01—T04的原生摘录、发现、规则刷新及业务回执所有者保持；仅修复其与T05提炼的连接。历史无决定仍需人工核对；失败教训的语义真实性由管理员负责。T06—T11、语义质量和知识域晋级依后续任务验收。隔离分支/工作树与证据保留，未合并、重置或推送共享分支。两库一致性由持久决定、版本准入和撤回恢复保证，不宣称原子提交。

## 回退

保留持久提炼决定和现有候选作业，不删除审核历史，不回滚已完成业务。部署前保存逐文件源码备份与哈希；原生 OpenClaw 配置、4 个试点 AGENTS、权限、Skills 和路由均不在本次修改范围。若需要暂停提炼，停用相应处理入口并保留队列，已经发布的新记录通过既有生命周期撤回和投影清理；不能以旧的无校验代码绕过准入。
