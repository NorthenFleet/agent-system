# Command Center Layout Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 保留指挥中心全部内容和功能，改善任务阅读与操作顺序。

**Architecture:** 原组件保持接口与业务处理，重排模板分区；五页通过 v-show 切换，表单状态持续保留。双栏宽度自适应，正文取消内部滚动。

**Tech Stack:** Vue 3、Element Plus、scoped CSS、Vitest。

**Spec:** docs/superpowers/specs/2026-11-08-command-center-layout-design.md

## Global Constraints

- 不删除原有信息、操作和审批确认，不更改后端、运行开关与数据。
- 保留现有工作区中的其他修改，仅修改本布局涉及的文件。

## Review Focus

- 切页后草稿与下载错误仍在；新建表单不被重新挂载。
- 重新交付和选择任务进入正确分区；自动刷新不切页。
- 管理员审批、反馈及补偿仍可访问。
- 长任务名、路径、执行链和团队表不撑宽页面。
- 当前 Chrome 窗口及较窄窗口下内容、导航与操作可用。

### Task 1: 分区与状态保留

**Files:** frontend-v2/src/views/CommandCenter.vue；frontend-v2/src/test/CommandCenterGovernance.spec.ts。

- [x] 扩展现有交互测试：分区切换、草稿保留、选择任务返回执行页、重新交付进入新建页；先确认失败。
- [x] 原有模板块按设计迁移至对应分区，增加导航和必要切换，不改变 API 调用及权限判断。
- [x] 运行相关测试并检查原有内容块仍完整。

### Task 2: 响应布局与现场验证

**Files:** frontend-v2/src/views/CommandCenter.vue。

- [x] 调整双栏、吸顶列表、自然滚动、产物卡片、执行链及表格响应样式。
- [x] 运行前端完整测试与类型检查/构建，备份后替换本机静态产物。
- [x] 使用可见浏览器检查五个入口、搜索、任务选择、草稿、反馈入口、团队节点和窄屏，修正发现的问题并记录结果。

## 验证结果（2026-11-08）

- 完整前端套件：32 个文件通过，165 项通过，3 项原有 expected fail；类型检查和生产构建通过。构建保留原有大包体提示。
- 原模板静态核对：全部原有业务文本、绑定及操作保留，调整的是分区和排列。原有信息截断规则未扩大。
- 可见 Chrome：五个分区、搜索与任务选择、智能体节点、草稿跨页保留/清理、待反馈表单、长目标全文展开、统计与运行健康入口均验证。缩放到 150% 检查窄视口后恢复 100%。审批及补偿行为沿用既有确认流程，自动测试覆盖；现场未改变真实任务的审批、反馈或记忆审核状态。
- 独立代码复核发现并修复“创建成功但刷新失败时提示被切页隐藏”：先写回归用例复现，再将切页延后至刷新成功；修复后完整套件通过，复核无剩余问题。
- 已更新本机 http://127.0.0.1:3021/command-center 静态页面；备份位于 backups/command-center-layout-20261108-005856/frontend-dist，旧哈希资源保留以兼容已打开的页面，无需重启后端。
