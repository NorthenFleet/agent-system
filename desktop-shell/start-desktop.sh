#!/bin/bash
# 启动 agent-system 桌面壳。
#
# 为什么要这个包装脚本：WorkBuddy（以及其它基于 Electron 的宿主）会在子进程环境里
# 注入 ELECTRON_RUN_AS_NODE=1。该变量让 Electron 以纯 Node 模式启动，于是
# main.js 里的 require('electron') 只返回二进制路径字符串，ipcMain / app /
# BrowserWindow 全部是 undefined，进程在第一行 ipcMain.handle 就崩溃。
#
# 这里显式 unset 该变量，并用 env -i 之外的方式只清理这一项，保留其余环境
# （用户 PATH、AGENT_SYSTEM_URL 等）。
set -euo pipefail

cd "$(dirname "$0")"

# 找到可用的 node（仅用于定位 electron 的 cli.js；electron 自己会带运行时）。
NODE_BIN=""
for candidate in \
  /opt/homebrew/opt/node@26/bin/node \
  /opt/homebrew/opt/node@24/bin/node \
  /opt/homebrew/opt/node@22/bin/node \
  "$(command -v node 2>/dev/null || true)"; do
  if [ -n "$candidate" ] && [ -x "$candidate" ]; then
    NODE_BIN="$candidate"
    break
  fi
done

if [ -z "$NODE_BIN" ]; then
  echo "错误：找不到可用的 node" >&2
  exit 1
fi

ELECTRON_BIN="node_modules/electron/dist/Electron.app/Contents/MacOS/Electron"
if [ ! -x "$ELECTRON_BIN" ]; then
  echo "错误：Electron 二进制缺失 ($ELECTRON_BIN)" >&2
  echo "请先执行：cd node_modules/electron && node install.js" >&2
  exit 1
fi

# 关键：清掉 ELECTRON_RUN_AS_NODE，否则壳会以 Node 模式启动并立刻崩溃。
unset ELECTRON_RUN_AS_NODE

# 在受限环境里（嵌套在另一个 Electron/Chromium 宿主内，例如 WorkBuddy 终端、
# CI 容器）Chromium 无法初始化自己的 GPU 与网络进程，会以
# "GPU process isn't usable. Goodbye." 退出。检测到这类宿主时自动降级：
# 关掉 GPU 硬件加速并禁用嵌套沙箱，壳仍能正常显示界面。
#
# 用 AGENT_SYSTEM_DESKTOP_SAFE=1 可强制开启；AGENT_SYSTEM_DESKTOP_SAFE=0 强制关闭。
SAFE_MODE="${AGENT_SYSTEM_DESKTOP_SAFE:-auto}"
if [ "$SAFE_MODE" = "auto" ]; then
  # WorkBuddy 会在子进程里注入 WORKBUDDY_* 变量；其它 Electron 宿主通常留下
  # ELECTRON_* 或 *_CLIENT_USER_AGENT 痕迹。
  if [ -n "${WORKBUDDY_CLIENT_USER_AGENT:-}" ] || [ -n "${ELECTRON_RUN_AS_NODE:-}" ]; then
    SAFE_MODE=1
  else
    SAFE_MODE=0
  fi
fi

EXTRA_ARGS=()
if [ "$SAFE_MODE" = "1" ]; then
  EXTRA_ARGS+=(--disable-gpu --no-sandbox --disable-software-rasterizer)
  echo "提示：检测到受限宿主环境，已启用兼容模式（--disable-gpu --no-sandbox）" >&2
fi

exec "$ELECTRON_BIN" . "${EXTRA_ARGS[@]}"
