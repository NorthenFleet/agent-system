# 本地 AI 工作台 · 设计规格

- 日期：2026-11-29
- 状态：待评审
- 作者：与用户共同设计

---

## 1. 背景与目标

现有系统是一个「团队状态看板 + 多智能体调度后台」（FastAPI + Vue3），核心资产是任务编排（Command Center）、上下文检索、记忆与知识库，但交互形态是"看板"，AI 不是主入口。

目标是把系统演进为一个 **本地 AI 工作台**：对话是主入口，能读写本机文件、感知上下文、端到端完成复杂任务。对标 Tree / WorkBuddy。

### 第一版聚焦场景

**代码与仓库**：在一个或多个项目目录里，接收自然语言目标，自主读取代码、修改文件、运行命令与测试、报告结果，并允许用户审阅 diff 与回滚。

### 成功标准（v1 = B 档）

1. 单个目录内完成"跑测试并修复失败用例"的端到端闭环
2. 支持多工作区随时添加/切换
3. 会话历史可按工作区分组查看与续聊
4. 提供可交互终端，且命令受同一套约束
5. 所有写操作可回滚

---

## 2. 范围

### 包含

- 工作区（目录）注册、切换、文件树浏览
- 会话与消息、步骤流实时推送
- AI 任务执行（读、写、跑命令、跑测试）
- 写前快照、diff 展示、一键回滚
- 交互式终端（受白名单约束）
- 会话历史与续聊

### 不包含（v1 明确不做）

- 多智能体并行拆分任务、审批流、产物归档（C 档能力）
- 对外多租户、团队共享工作区
- 非代码类文档/数据流水线（保留后续扩展）
- 移动端

---

## 3. 关键决策

| # | 决策 | 依据 |
|---|------|------|
| D1 | 定位为**本地 AI 工作台**，管本机文件 | 用户选定 A 档形态 |
| D2 | 第一版聚焦**代码与仓库**场景 | 场景收敛，避免功能摊薄 |
| D3 | AI 引擎走**薄 `AgentRuntime` 接口**，第一版挂 OpenClaw，目标架构可切 DeepSeek Harness | 避免焊死在黑盒；DSH 为嵌入式库，OpenClaw 为跨进程网关 |
| D4 | 文件/命令权限采用**分级 + 快照兜底**（B 方案） | 读自由、写可回滚、命令白名单；比逐步弹窗更顺 |
| D5 | **多工作区**模型，随时添加/切换目录 | 用户明确要求 |
| D6 | 前端在现有 `frontend-v2` 内新增 `/workspace` 独立布局 | 复用登录、权限守卫、API client、构建与测试链；老看板保留 |
| D7 | 步骤流用 **SSE**（单向），终端用 **WebSocket** | SSE 简单够用；PTY 必须双向 |
| D8 | 快照目录 `.wbsnap/`，文件树默认隐藏 | 非 git 目录也需要安全网 |

### 与现有系统的关系

- 现状：本系统与 OpenClaw 是**跨进程、单向依赖**（CLI 派活 + 读会话文件 + 部署插件）。存在"双份真相"（两套会话/记忆）、"跨进程断裂"、"版本脆弱"三个代价。
- 演进：新工作台把 OpenClaw 作为**可替换的执行引擎**，自身持有会话、任务、快照与产物的唯一真相。
- 不改变：老看板、任务编排、记忆与知识库模块保持原状，继续服务"团队模式"。

---

## 4. 架构

```
┌─────────────────────────────────────────────────────────────┐
│ Vue3  /workspace  （三栏布局：文件树 | 对话步骤流 | 改动面板）    │
└───────────────┬─────────────────────────────────────────────┘
                │ REST + SSE + WS
┌───────────────▼─────────────────────────────────────────────┐
│ FastAPI backend                                             │
│  Routers ─▶ Services ─▶ Repositories ─▶ SQLite              │
│                                                             │
│  workspace_file_service   路径闸门 / 文件树 / 读写            │
│  workspace_session_service 会话 / 消息 / 步骤流               │
│  snapshot_service         快照 / diff / 还原                 │
│  command_guard            白名单 / 审计                      │
│  agent_runtime            base(Protocol) + openclaw + mock   │
└───────────────┬─────────────────────────────────────────────┘
                │ 子进程 CLI / HTTP
┌───────────────▼─────────────────────────────────────────────┐
│ OpenClaw 网关（16 agents，可替换为 DeepSeek Harness）          │
└─────────────────────────────────────────────────────────────┘
```

---

## 5. 后端模块

| 文件 | 职责 |
|---|---|
| `routers/workspace_router.py` | 工作区 CRUD、文件树、文件读、文件写、搜索 |
| `routers/workspace_session_router.py` | 会话列表/详情/消息、SSE 步骤流、取消执行 |
| `routers/terminal_router.py` | PTY WebSocket |
| `services/workspace_service.py` | 工作区注册、校验、切换 |
| `services/workspace_file_service.py` | 路径闸门、目录树、读、写、全文搜索 |
| `services/workspace_session_service.py` | 会话与消息持久化、把 runtime 事件落库 |
| `services/snapshot_service.py` | 快照创建/差异计算/还原/清理 |
| `services/command_guard.py` | 命令解析、白名单判定、审计写入 |
| `services/agent_runtime/base.py` | `AgentRuntime` Protocol + 事件类型定义 |
| `services/agent_runtime/openclaw_adapter.py` | 调用 `openclaw agent` 子进程，解析流式输出 |
| `services/agent_runtime/mock_adapter.py` | 测试与降级用假运行时 |
| `models/workspace_models.py` | 4 张表 ORM |
| `schemas/workspace_schemas.py` | 请求/响应 Pydantic 模型 |

---

## 6. 数据模型

```sql
workspaces(
  id INTEGER PK, name TEXT, root_path TEXT UNIQUE,
  is_git INTEGER, created_at TEXT, last_opened_at TEXT
)

sessions(
  id TEXT PK, workspace_id INTEGER FK, title TEXT,
  status TEXT,              -- active | archived
  created_at TEXT, updated_at TEXT
)

task_runs(
  id TEXT PK, session_id TEXT FK, goal TEXT,
  status TEXT,              -- pending | running | succeeded | failed | cancelled
  snapshot_ref TEXT,        -- 快照标识，用于回滚
  started_at TEXT, finished_at TEXT, error TEXT
)

artifacts(
  id INTEGER PK, run_id TEXT FK, path TEXT, kind TEXT, created_at TEXT
)
```

索引：`sessions(workspace_id, updated_at desc)`、`task_runs(session_id, started_at)`。

---

## 7. 接口设计

### 工作区

- `GET /api/v1/workspace/workspaces` — 列表
- `POST /api/v1/workspace/workspaces` — 添加目录 `{name, root_path}`
- `DELETE /api/v1/workspace/workspaces/{id}`
- `GET /api/v1/workspace/workspaces/{id}/tree?path=` — 目录树（惰性展开）

### 文件

- `GET /api/v1/workspace/workspaces/{id}/file?path=` — 读文件（含编码探测、大小上限 1MB）
- `PUT /api/v1/workspace/workspaces/{id}/file` — 写文件 `{path, content}`（需快照已存在）
- `GET /api/v1/workspace/workspaces/{id}/search?q=` — 文件名/内容搜索

### 会话与执行

- `GET /api/v1/workspace/sessions?workspace_id=` — 历史列表（按 updated_at 倒序）
- `POST /api/v1/workspace/sessions` — 创建会话 `{workspace_id, title?}`
- `GET /api/v1/workspace/sessions/{id}/messages`
- `POST /api/v1/workspace/sessions/{id}/runs` — 提交目标 `{goal}` → 返回 `run_id`
- `GET /api/v1/workspace/runs/{run_id}/events` — **SSE** 步骤流
- `POST /api/v1/workspace/runs/{run_id}/cancel`
- `GET /api/v1/workspace/runs/{run_id}/diff` — 本次改动 diff
- `POST /api/v1/workspace/runs/{run_id}/rollback` — 回滚

### 终端

- `WS /api/v1/workspace/terminal?workspace_id=` — PTY 双向通道

### SSE 事件格式

```
event: step
data: {"type":"step_started","step":"读取相关文件","seq":1}

event: tool
data: {"type":"tool_call","name":"read_file","args":{"path":"a.py"}}

event: message
data: {"type":"message","role":"assistant","content":"..."}

event: done
data: {"type":"finished","status":"succeeded"}
```

心跳：每 15s 发送 `event: ping`，防止中间层断流。

---

## 8. AgentRuntime 接口

```python
class AgentRuntime(Protocol):
    def run(self, goal: str, workspace: Path, tools: list[str],
            on_event: Callable[[dict], None]) -> RunHandle: ...
    def cancel(self, run_id: str) -> None: ...
```

- `OpenClawAdapter`：拼装 `openclaw agent --agent <id> "<goal>"`，以 `cwd=workspace` 启动子进程，逐行解析输出并转成统一事件；超时与退出码映射为 `failed`。
- `MockAdapter`：按脚本回放事件，用于前端联调、CI 与 OpenClaw 不可用时降级。
- 选择逻辑：配置项 `WORKSPACE_RUNTIME=openclaw|mock`，默认 openclaw，连接健康检查失败时自动降级为 mock 并在 UI 显示"降级模式"。

---

## 9. 安全模型

| 风险 | 控制 |
|---|---|
| 路径逃逸 | 所有路径经 `Path.resolve()` 后必须 `is_relative_to(root_path)`；拒绝符号链接指向外部 |
| 越权写 | 写操作要求存在快照；快照失败则 **fail closed**（拒绝执行） |
| 危险命令 | `command_guard` 白名单：`git/npm/pnpm/yarn/pytest/tsc/ls/cat/rg`；非白名单发 `confirm` 事件，前端弹窗，超时 120s 视为拒绝 |
| 终端滥用 | PTY 会话同样过 `command_guard`，全部命令写审计表 `command_audit` |
| 磁盘膨胀 | `.wbsnap/` 单工作区上限 500MB，超出按最旧清理；任务成功后保留最近 10 次 |
| 编码/大文件 | 读取上限 1MB，二进制文件拒绝读入编辑器，仅给下载链接 |

---

## 10. 前端结构

```
src/views/workspace/
├── WorkspaceView.vue          三栏布局容器
├── components/
│   ├── WorkspaceSwitcher.vue  顶部工作区切换 + 添加目录
│   ├── SidePanel.vue          左栏：文件 / 历史 双标签
│   ├── FileTree.vue           惰性加载目录树，隐藏 .wbsnap
│   ├── HistoryPanel.vue       按工作区分组的会话历史
│   ├── ChatStream.vue         消息 + 步骤流
│   ├── StepTimeline.vue       步骤状态（等待/进行/完成/失败）
│   ├── DiffDrawer.vue         默认收起，右上角「本次改动 N 处」入口
│   ├── TerminalPane.vue       xterm.js + WebSocket
│   └── ConfirmDialog.vue      白名单外命令确认
├── stores/workspace.ts        工作区与会话状态（Pinia）
└── api/workspace.ts           请求封装（复用现有 client 拦截器）
```

路由：`/workspace/:workspaceId?`，挂在现有鉴权守卫之下；老看板入口保留在导航中，标注「团队模式」。

---

## 11. 数据流（一次任务）

1. 用户在中栏输入目标 → `POST /runs`
2. 后端创建 `task_run`，调用 `snapshot_service.create()`
3. 快照成功 → `runtime.run(goal, workspace, tools, on_event)`
4. 事件经 `on_event` 落库并通过 SSE 推给前端
5. 前端渲染步骤流；白名单外命令触发 `confirm` 事件 → 弹窗 → 回传决策
6. 结束：计算 diff，写 `artifacts`，状态置终态
7. 用户点「接受」→ 清理该 run 快照；点「回滚」→ `snapshot_service.restore()`

---

## 12. 错误处理

| 场景 | 行为 |
|---|---|
| 快照创建失败 | 拒绝执行，返回 409，提示"无法建立安全快照" |
| Runtime 启动失败/断连 | run 置 `failed`，SSE 发 `error` 事件，UI 提供重试 |
| 命令超时 | kill 整个进程组，返回 124 语义，记审计 |
| 路径越界 | 403 + 审计日志，UI 显示"不在允许范围" |
| 文件过大/二进制 | 415/413，提示改用下载 |
| SSE 客户端断开 | 后端继续执行但停止推送，事件已落库，可重连补齐（`?after_seq=`） |

---

## 13. 测试策略

### 后端（pytest）

- 路径闸门：`..`、绝对路径、符号链接逃逸均被拒
- 命令白名单：命中/未命中/超时/进程组回收
- 快照：git 与非 git 目录各自创建、diff、还原、清理
- SSE：事件顺序、断线重连补发
- Adapter：mock 回放事件；openclaw 适配器用假二进制脚本验证解析
- 接口：workspace CRUD、文件读写、会话列表

### 前端（vitest）

- `FileTree` 惰性展开与 `.wbsnap` 隐藏
- `DiffDrawer` 默认收起、计数徽标
- `StepTimeline` 四种状态渲染
- `ConfirmDialog` 超时拒绝
- `TerminalPane` 连接/断开降级提示

---

## 14. 交付计划

| 阶段 | 内容 | 验收标准 |
|---|---|---|
| P0 | 工作区 CRUD + 文件树 + 只读预览 | 能添加两个目录、切换、浏览文件 |
| P1 | 会话 + SSE + Mock runtime | 能对话并看到模拟步骤流 |
| P2 | OpenClaw 适配器 + 快照 + diff + 回滚 | 单任务闭环跑通，可回滚 |
| P3 | 交互终端 + 白名单 + 审计 | 手敲命令受限并可审计 |
| P4 | 历史分组 + 续聊 | B 档能力齐备 |

每阶段独立提交、独立验收，不合并。

---

## 15. 风险与开放问题

| 风险 | 影响 | 应对 |
|---|---|---|
| OpenClaw 版本漂移导致 CLI 输出格式变化 | 适配器解析失配 | 解析层单独测试；失败自动降级 mock 并告警 |
| 0.1.x 的 DeepSeek Harness 不稳定 | 未来切换成本 | 薄接口隔离；切换只需新增适配器 |
| Web 前端打开本机终端的安全边界 | 本机暴露面 | 默认仅 `127.0.0.1` 监听；PTY 需登录态 |
| 大仓库目录树性能 | 首屏卡顿 | 惰性展开 + 服务端分页 + 忽略 `node_modules/.git` |
| 非 git 目录快照占空间 | 磁盘膨胀 | 上限 + 定时清理 |

### 开放问题

1. 工作区是否需要"最近打开"排序与快捷入口？（建议 v1 做简单倒序）
2. 产物（artifacts）v1 是否只登记、不做预览？（建议只登记）
3. 终端是否允许多标签页？（建议 v1 单会话）
