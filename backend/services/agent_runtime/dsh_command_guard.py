"""DSH bash 命令闸门：在命令真正执行**之前**介入的宿主侧策略层。

为什么需要它
------------
DSH 的 ``bash`` 工具不经过宿主的 ``command_guard`` / ``workspace_file_service``
路径闸门：它直接在 runtime 子进程里 spawn shell。要让宿主能拦，必须在
**执行前**拿到命令文本，而 SDK 没有提供这样的钩子：

* ``approval/request`` 只在需要提权（sandbox 升级）时触发；``danger-full-access``
  模式下没有任何操作需要提权，因此一次也不会发（实测 2026-12-05）。
* 没有 per-turn cancel，无法"看到危险调用再中止"——那是执行后补救。

可用的前置拦截点是 PATH：DSH 通过 PATH 解析 ``bash``（实测 ``bash -c <cmd>``，
见 ``tests/test_dsh_command_guard.py``）。本模块在 ``$DSH_HOME/guard`` 下生成一个
``bash`` 包装脚本，并把该目录前置到 runtime 子进程的 PATH，于是每一次 bash 调用
都会先经过包装脚本：记录审计日志，按需拒绝，然后才 exec 真正的 ``/bin/bash``。

能力边界（务必如实理解）
------------------------
* 拒绝规则是**正则黑名单**，属于减速带，不是安全边界。模型可以改写命令绕过。
  真正的隔离只能靠 OS 沙箱（``sandbox-exec`` / bubblewrap），而当前宿主上
  ``sandbox-exec`` 因进程已处于 seatbelt 沙箱内而不可用（嵌套 ``sandbox_apply``
  被拒），这也是 ``dsh_adapter`` 不得不退回 ``danger-full-access`` 的原因。
* 只拦 ``bash``（DSH bash 工具使用的 shell）。命令内部再起的 ``sh``/``zsh``
  仍被覆盖，因为黑名单匹配的是**整条命令文本**。
* 默认 ``audit`` 模式只记录不拦截，避免与"把 bash 能执行的命令都开起来"的目标
  冲突；需要拦截时显式设 ``WORKSPACE_DSH_COMMAND_GUARD=enforce``。
"""

from __future__ import annotations

import logging
import os
import re
import stat
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

logger = logging.getLogger(__name__)

GUARD_MODES = ("off", "audit", "enforce")
DEFAULT_GUARD_MODE = (os.getenv("WORKSPACE_DSH_COMMAND_GUARD", "audit") or "audit").strip().lower()

# 灾难性操作的 ERE 黑名单。每行一条，写入 deny.patterns 后由 `grep -E -f` 使用。
# 刻意保持很短：命中即拒绝，未命中即放行。注释不能写进该文件（grep -f 会把
# `#` 行当模式），说明放在这里。
DEFAULT_DENY_PATTERNS: tuple[str, ...] = (
    # 递归删除根目录 / 家目录
    r"rm\s+(-[a-zA-Z-]+\s+)*-[a-zA-Z-]*[rR][a-zA-Z-]*\s+(-[a-zA-Z-]+\s+)*(/|~|\$HOME)(/\*)?(\s|$)",
    # 覆盖磁盘 / 分区
    r"dd\s+.*of=/dev/(disk|rdisk|sd|nvme)",
    r">\s*/dev/(disk|rdisk|sd[a-z])",
    r"mkfs(\.[a-z0-9]+)?\s",
    r"diskutil\s+(erase|partition|reformat)",
    # 关机 / 重启
    r"(^|[;&|]\s*)(shutdown|reboot|halt|poweroff)\s",
    # fork 炸弹
    r":\s*\(\s*\)\s*\{\s*:\s*\|\s*:\s*&\s*\}\s*;\s*:",
    # 全局放开权限
    r"chmod\s+(-[a-zA-Z-]+\s+)*(777|a\+rwx)\s+/(\s|$)",
)

# 包装脚本。POSIX sh + grep -E：不引入解释器启动开销，也不依赖 venv 路径。
_SHIM_TEMPLATE = """#!/bin/sh
# 由 agent-system 后端生成，请勿手改。
# DSH 通过 PATH 解析 bash，本脚本因此在命令执行前介入。
set -u

MODE="${WORKSPACE_DSH_GUARD_MODE:-audit}"
DENY_FILE="${WORKSPACE_DSH_GUARD_DENY_FILE:-}"
LOG_FILE="${WORKSPACE_DSH_GUARD_LOG:-}"

# DSH 以 `bash -c <cmd>` 调用；取出 -c 之后的命令文本。
cmd=""
prev=""
for arg in "$@"; do
  if [ "$prev" = "-c" ]; then
    cmd="$arg"
    break
  fi
  prev="$arg"
done

decision="allow"
reason=""
if [ -n "$cmd" ] && [ -n "$DENY_FILE" ] && [ -f "$DENY_FILE" ]; then
  matched="$(printf '%s' "$cmd" | grep -E -o -f "$DENY_FILE" 2>/dev/null | head -n 1)"
  if [ -n "$matched" ]; then
    decision="deny"
    reason="$matched"
  fi
fi

if [ -n "$LOG_FILE" ]; then
  flat="$(printf '%s' "$cmd" | tr '\\n\\t' '  ')"
  # 整个写入放进子 shell 并丢弃其 stderr：OS 沙箱下 LOG_FILE 可能不可写，
  # 而重定向失败的消息由 shell 打印，外层 2>/dev/null 拦不住，会污染每次工具输出。
  (
    printf '%s\\t%s\\t%s\\t%s\\t%s\\n' \\
      "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$$" "$MODE" "$decision" "$flat" \\
      >> "$LOG_FILE"
  ) 2>/dev/null || true
fi

if [ "$decision" = "deny" ] && [ "$MODE" = "enforce" ]; then
  printf 'blocked by workspace command guard: %s\\n' "$reason" >&2
  exit 126
fi

exec /bin/bash "$@"
"""


@dataclass(frozen=True)
class GuardSetup:
    """一次 ``prepare_guard`` 的结果，供适配器注入 runtime 子进程环境。"""

    mode: str
    shim_dir: Path
    shim_path: Path
    deny_file: Path
    audit_log: Path
    deny_patterns: tuple[str, ...] = field(default=())

    def env(self) -> dict[str, str]:
        return {
            "WORKSPACE_DSH_GUARD_MODE": self.mode,
            "WORKSPACE_DSH_GUARD_DENY_FILE": str(self.deny_file),
            "WORKSPACE_DSH_GUARD_LOG": str(self.audit_log),
        }


def _extra_deny_patterns() -> tuple[str, ...]:
    """允许用环境变量追加黑名单，JSON 数组或 ``||`` 分隔均可。"""
    raw = (os.getenv("WORKSPACE_DSH_COMMAND_DENY", "") or "").strip()
    if not raw:
        return ()
    if raw.startswith("["):
        import json

        try:
            parsed = json.loads(raw)
        except ValueError:
            logger.warning("WORKSPACE_DSH_COMMAND_DENY 不是合法 JSON，已忽略")
            return ()
        return tuple(str(item) for item in parsed if str(item).strip())
    return tuple(part.strip() for part in raw.split("||") if part.strip())


def resolve_deny_patterns() -> tuple[str, ...]:
    """合并默认黑名单与环境变量追加项，并剔除空行。

    空行必须剔除：``grep -f`` 会把空模式当作"匹配空串"，等于匹配一切。
    """
    merged: list[str] = []
    for pattern in (*DEFAULT_DENY_PATTERNS, *_extra_deny_patterns()):
        candidate = pattern.strip()
        if not candidate or candidate in merged:
            continue
        try:
            re.compile(candidate)
        except re.error:
            # Python re 与 grep ERE 语法不完全一致，但语法错误在两边都该剔除，
            # 否则 grep 报错会被 2>/dev/null 吞掉，等于静默放行。
            logger.warning("命令闸门黑名单含非法正则，已跳过: %s", candidate)
            continue
        merged.append(candidate)
    return tuple(merged)


def _write_if_changed(path: Path, content: str, *, executable: bool = False) -> None:
    if path.is_file():
        try:
            if path.read_text(encoding="utf-8") == content:
                if executable and not os.access(path, os.X_OK):
                    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
                return
        except OSError:
            pass
    path.write_text(content, encoding="utf-8")
    if executable:
        path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def _audit_log_path(dsh_home: Path, os_sandbox: bool) -> Path:
    """审计日志路径。

    OS 沙箱（workspace-write / read-only）只允许写 workspace 与临时目录，
    ``$DSH_HOME`` 在可写集合之外——实测 2026-12-05：审计写入被拒，每次 bash
    都会往工具输出里吐一行 `Operation not permitted`。因此沙箱开启时审计日志
    改放临时目录；shim 与策略文件仍留在 ``$DSH_HOME/guard``（只需读与执行）。
    """
    if os_sandbox:
        return Path(tempfile.gettempdir()) / "agent-system-dsh-guard" / "commands.audit.tsv"
    return Path(dsh_home).expanduser() / "guard" / "commands.audit.tsv"


def prepare_guard(dsh_home: Path, mode: str | None = None, *, os_sandbox: bool = False) -> GuardSetup | None:
    """在 ``$DSH_HOME/guard`` 下生成 shim 与策略文件。

    返回 ``None`` 表示闸门关闭（``off``）或生成失败——生成失败只记日志并放行，
    不能因为写不出策略文件就让 bash 整体不可用。
    """
    effective = (mode or DEFAULT_GUARD_MODE or "audit").strip().lower()
    if effective not in GUARD_MODES:
        logger.warning("WORKSPACE_DSH_COMMAND_GUARD=%s 无效，按 audit 处理", effective)
        effective = "audit"
    if effective == "off":
        return None

    guard_dir = Path(dsh_home).expanduser() / "guard"
    audit_log = _audit_log_path(dsh_home, os_sandbox)
    try:
        guard_dir.mkdir(parents=True, exist_ok=True)
        audit_log.parent.mkdir(parents=True, exist_ok=True)
        patterns = resolve_deny_patterns()
        shim_path = guard_dir / "bash"
        deny_file = guard_dir / "deny.patterns"
        _write_if_changed(shim_path, _SHIM_TEMPLATE, executable=True)
        # 末尾必须带换行，且绝不能出现空行（见 resolve_deny_patterns）。
        _write_if_changed(deny_file, "".join(f"{p}\n" for p in patterns))
        audit_log.touch(exist_ok=True)
    except OSError:
        logger.exception("命令闸门生成失败，本次运行不启用闸门")
        return None

    return GuardSetup(
        mode=effective,
        shim_dir=guard_dir,
        shim_path=shim_path,
        deny_file=deny_file,
        audit_log=audit_log,
        deny_patterns=patterns,
    )


def describe_guard(dsh_home: Path | None = None, *, os_sandbox: bool = False) -> dict:
    """供 ``/api/v1/workspace/runtime`` 暴露的闸门状态。"""
    effective = (DEFAULT_GUARD_MODE or "audit").strip().lower()
    if effective not in GUARD_MODES:
        effective = "audit"
    payload: dict = {
        "mode": effective,
        "deny_patterns": len(resolve_deny_patterns()),
    }
    if dsh_home:
        payload["audit_log"] = str(_audit_log_path(Path(dsh_home), os_sandbox))
    return payload
