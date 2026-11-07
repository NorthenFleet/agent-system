# Mac mini 智能体运行闭环修复计划

> **For agentic workers:** Use superpowers:executing-plans to implement task-by-task, with tests and visible browser verification.

**Goal:** 执行用户批准的四项方案，修复健康统计和监控来源，核对积压，验证真实任务交付。
**Architecture:** 保留现有 CommandCenter / WorkRun / 知识库权威；区分机器执行和人工等待。监控只投影真实注册、心跳和执行状态，不把角色列表冒充在线实例。
**Tech Stack:** Python/FastAPI/PostgreSQL，Vue3/Element Plus，OpenClaw，Chrome/macOS。
**Spec:** 本会话 2026-11-08 系统评估及用户“同意，按照方案执行”指令。

## Global Constraints
- 用户可见浏览器操作，先验证问题，修复后复测。
- 使用已有开发会话；测试任务只写专用验收目录，不外发消息。
- 历史任务、补偿和知识条目依据实际证据处理；未知副作用不得自动重试。
- 不改写历史 SLO 样本，不虚构 Agent 心跳或交付证据。

## Review Focus
- 待人工审核不应被执行租约判定为失联；真实运行中的 review 仍需租约。
- 角色已配置但没有心跳必须显示未知/未上报，而不是在线或从列表消失。
- 知识审核与发布不混为一步；重复审核、来源缺失、跨空间访问保持门禁。
- 多 Worker、旧租约、重复提交不能造成任务重复执行。
- 浏览器正常显示不能代替实际文件、哈希、独立审核和交付门禁。

## Tasks

### 1. 健康统计语义
Files: backend/services/work_run_service.py, backend/services/knowledge/worker.py, backend/tests/test_work_run_service.py
- [x] RED：人工等待的知识作业不计入执行失联；普通 review/运行租约过期仍告警。
- [x] GREEN：通过 WorkRun 服务记录人工等待并释放执行租约，兼容已有知识 review 记录。
- [x] 回归现有 claim/at-most-once/知识 Worker 与生产健康接口。

### 2. 统一监控投影
Files: backend/services/agent_monitoring_projection.py, backend/routers/monitoring_router.py, frontend-v2/src/views/Monitoring.vue, tests
- [x] RED：心跳为空但角色已配置时有名单，未知状态不计入在线；旧心跳不被刷新。
- [x] GREEN：合并既有角色名单、真实心跳、执行活动；标明来源及更新时间。
- [x] 通过测试、构建后部署并在浏览器核对。

### 3. 积压核对与处理
Evidence: docs/review/system-runtime-20261108/backlog-review.json
- [x] 核对 30 个知识候选的来源、空间、内容、重复性，按既有审核入口处理有效项，异常项记录原因。
- [x] 核对 6 项等待反馈、2 项补偿，依据真实文件/回执处理可安全收尾项，未知项保留阻塞。
- [x] 浏览器展示处理前后数量及持久化事件。

### 4. 真实端到端验收
Evidence: docs/review/system-runtime-20261108/e2e/
- [x] 浏览器创建专用纯文档任务，规划→审批→真实执行→独立审核→交付。
- [x] 验证实际文件、SHA256、WorkRun、证据和下载，不接受模型口头成功。
- [x] 发现缺陷即时定位修复，重复验收直到通过或记录外部阻塞。

### 5. 收尾
- [x] 相关回归、构建、线上接口与浏览器复核。
- [x] 更新实施记录，完成独立代码评审，记录限制与待办。

## 执行记录

- Tasks 1–2: 109 项相关后端测试及 165 项前端测试通过（3 项预期失败）；线上 PostgreSQL 和 Chrome 复测通过。
- Task 3: 29 发布、1 退回，两个旧删除补偿拒绝；六项历史任务保留阻塞并给出处置说明。知识域按用户授权临时启用后已恢复关闭。
- Task 4: mission-0f1020fc4157 completed，两个真实文件及浏览器下载哈希一致，交付门禁100/无警告。
- Final review: 独立只读评审完成，无剩余 Critical/Important。
- Final: minor (deferred): 同一 Agent 多个运行步骤仅展示其中一项，显示顺序未固定；不影响权威任务列表。
- 实施与边界：[运行闭环验收](../../SYSTEM-RUNTIME-RECOVERY-20261108.md)。
