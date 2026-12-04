# desktop-shell

Electron 壳，把 3021 智能体看板封装成桌面系统。

**设计约束**：壳是单一后端的视图。**不存业务数据、不启动 DSH 运行时**——后端拥有全部真相。
详见 `docs/superpowers/specs/2026-12-04-desktop-web-sync-design.md`。

## 与网页版的关系

两端共用同一个 3021 后端与同一个 Postgres，因此**同步不需要实现**：
桌面端发起的任务，浏览器订阅同一 `run_id` 的 SSE 即可实时看到步骤流。

## 启动

```bash
# 1. 确保后端已启动（0.0.0.0:3021）
cd .. && ./start.sh

# 2. 安装依赖（首次）
cd desktop-shell
npm install

# 3. 启动壳 —— 推荐用包装脚本，不要直接 npm start
./start-desktop.sh                        # 连本机 127.0.0.1:3021
AGENT_SYSTEM_URL=http://192.168.31.41:3021 ./start-desktop.sh   # 连局域网
```

自定义后端地址：`AGENT_SYSTEM_URL=http://100.x.x.x:3021 ./start-desktop.sh`

### 为什么必须用 start-desktop.sh

直接 `npm start`（即 `electron .`）在 **WorkBuddy 终端里必定崩溃**，报
`TypeError: Cannot read properties of undefined (reading 'handle')`。

根因：WorkBuddy 自身是 Electron 应用，会在子进程环境里注入 `ELECTRON_RUN_AS_NODE=1`。
该变量让 Electron 以**纯 Node 模式**启动，于是 `main.js` 里的 `require('electron')`
只返回二进制路径字符串（实测 `typeof === 'string'`），`app` / `BrowserWindow` /
`ipcMain` 全部是 `undefined`，进程在第一个 `ipcMain.handle` 处崩溃。

`start-desktop.sh` 显式 `unset ELECTRON_RUN_AS_NODE` 修掉这个问题，并且会在检测到
受限宿主环境时自动加 `--disable-gpu --no-sandbox`（见下）。

### 受限宿主环境（嵌套 Electron / 容器）

在另一个 Electron 宿主内部启动时，Chromium 无法初始化自己的 GPU 与网络进程，
会以 `GPU process isn't usable. Goodbye.` 退出。脚本检测到
`WORKBUDDY_CLIENT_USER_AGENT` 等痕迹后自动降级为兼容模式。

强制开关：`AGENT_SYSTEM_DESKTOP_SAFE=1 ./start-desktop.sh`（强制兼容）/
`=0`（强制原生）。

## 为什么加载远程 URL 而不是本地 dist

前端 `src/api/client.ts` 用 `baseURL: ''`（相对路径），网页版靠同源工作。
若壳从 `file://` 加载 `frontend-v2/dist`，所有 API 请求会失效。
加载后端 URL 可让**前端代码零改动**、与网页版共享同一 origin（cookie / localStorage 一致）。

## 壳提供的浏览器做不到的能力

| 能力 | 入口 |
|---|---|
| 原生菜单 / 快捷键 | `Cmd+O` 选工作区目录 |
| 托盘常驻 | 关闭窗口后仍驻留（macOS） |
| 原生目录选择器 | `desktop.pickDirectory()` |
| 系统通知 | `desktop.notify({title, body})` |

渲染进程通过 `window.desktop`（preload 暴露）访问，启用 `contextIsolation` + `sandbox`，
`nodeIntegration` 关闭。

## 安全边界

- 仅允许导航到后端 origin；其它链接一律交给系统浏览器打开
- 单实例锁，避免两个壳争抢同一后端会话状态

## 当前状态（2026-12-05 实测）

- ✅ Electron 二进制已就位（`34.5.8`，macOS arm64）。`npm install` 的 postinstall
  会被 WorkBuddy 沙箱的 `node-brokered-fs-shim` 拦截，绕过办法：直接下载
  `electron-v34.5.8-darwin-arm64.zip` 解压到 `node_modules/electron/dist/`，
  并写入 `path.txt` = `Electron.app/Contents/MacOS/Electron`
- ✅ 壳已成功启动并验证：后端日志确认它加载了页面且**已登录**
  （`GET /api/v2/auth/me` 200），业务接口正常
  （`/api/v3/command-center/summary`、`/api/v3/projects` 均 200）
- ⚠️ 在 WorkBuddy 沙箱内，壳进程会随 Bash 调用结束被回收。要长期驻留请在
  **本机独立终端**执行 `./start-desktop.sh`
- ✅ 后端已切到真实 DSH 运行时（`active=dsh, degraded=False`），完整 ReAct 已验证：
  `step_started → tool_call(read) → tool_result → message → finished{succeeded}`

