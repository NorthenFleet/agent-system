"""DSH (DeepSeek Harness) runtime adapter — real ReAct loop behind AgentRuntime.

Verified against deepseek-harness-sdk 0.2.3a3 on macOS 26.5.2 / arm64 /
Python 3.14, driving a local vLLM endpoint (Anthropic Messages protocol).

Observed event sequence for one turn (via `session.event` notifications):

    turn/start -> step/start -> assistant/message -> tool/call -> tool/result
               -> step/end -> ... (repeat per step) ... -> turn/end

Mapping onto the AgentRuntime event contract in `base.py`:

    step/start        -> step_started
    step/end          -> step_finished
    tool/call         -> tool_call
    assistant/message -> message (role=assistant)
    turn/end          -> finished (status from reason.kind)

Two SDK gaps this adapter has to cover itself:

1. No public per-turn cancel. `DeepSeekHarness` only exposes `close()`, which
   tears down the whole runtime. `DshRunHandle.cancel()` therefore terminates
   the run by closing the harness and emitting a `cancelled` terminal event.
   This is coarse: cancelling one run kills the shared runtime process, so the
   adapter relaunches on the next `run()`. Runs are never shared concurrently
   for that reason (see `_lock`).
2. No pre-execution hook for the `bash` tool. `approval/request` only fires for
   sandbox escalation, and `danger-full-access` never escalates, so it is not a
   usable gate. The host-side gate is a PATH shim; see `dsh_command_guard`.

Why the permission mode has to be resolved here (verified 2026-12-05 on
macOS 26.5.2 / arm64, DSH 0.2.3a3):

* The `sdk` profile's `bash` tool does **not** allocate a PTY (`isatty` is false
  for stdin and stdout), so the earlier `sdk-minimal` failure — BSD `script`
  lacking GNU `-c` — does not apply to this profile. Pipes, redirects, network,
  git, background promotion and non-zero exit codes all work.
* The real blocker is the sandbox backend. In the default `workspace-write`
  mode DSH refuses to run anything when no OS sandbox is usable:
  "sandbox mode "workspace-write" is requested but no sandbox backend is usable
  on this host; refusing to run the command unconfined". On a host whose
  driving process already sits inside a seatbelt sandbox, nested
  `sandbox_apply` is denied (`sandbox-exec: sandbox_apply: Operation not
  permitted`), so the probe fails and the adapter falls back to
  `danger-full-access`.
* `danger-full-access` also sets the approval policy to `never`, which is what
  makes bash usable without an approval channel.

Tool policy note: DSH's own tools are NOT a substitute for the host's
`command_guard` / `workspace_file_service` path gate. The shell tool does not
confine itself to the workspace directory, so confinement must stay on the
host side — `dsh_command_guard` is the only pre-execution lever the host has,
and it is a denylist speed bump, not a security boundary.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import uuid
from pathlib import Path
from typing import Any

from services.agent_runtime.base import EventCallback
from services.agent_runtime.dsh_command_guard import describe_guard, prepare_guard

logger = logging.getLogger(__name__)

# ── Configuration ──
# DSH_HOME must be explicit: the SDK deliberately never discovers ~/.dsh.
DEFAULT_DSH_HOME = os.getenv("WORKSPACE_DSH_HOME", "").strip()
DEFAULT_PROFILE = os.getenv("WORKSPACE_DSH_PROFILE", "sdk").strip() or "sdk"
DEFAULT_PROVIDER = os.getenv("WORKSPACE_DSH_PROVIDER", "deepseek-official").strip() or "deepseek-official"
DEFAULT_MODEL = os.getenv("WORKSPACE_DSH_MODEL", "").strip()
DEFAULT_BASE_URL = os.getenv("WORKSPACE_DSH_BASE_URL", "").strip()
DEFAULT_API_KEY = os.getenv("WORKSPACE_DSH_API_KEY", "EMPTY").strip() or "EMPTY"
# Must match what the endpoint accepts. Local vLLM rejects the SDK default
# ("high") with: Unexpected reasoning effort high. Supported: xhigh, medium, low.
DEFAULT_REASONING_EFFORT = os.getenv("WORKSPACE_DSH_REASONING_EFFORT", "low").strip()
DEFAULT_MAX_TOKENS = int(os.getenv("WORKSPACE_DSH_MAX_TOKENS", "8192") or 8192)
DEFAULT_INIT_TIMEOUT = float(os.getenv("WORKSPACE_DSH_INIT_TIMEOUT", "90") or 90)

# ── bash 权限模式 ──
# auto：有可用 OS 沙箱就用 workspace-write，否则退回 danger-full-access。
# 显式取值：read-only / workspace-write / danger-full-access。
PERMISSION_MODES = ("read-only", "workspace-write", "danger-full-access")
DEFAULT_PERMISSION_MODE = (os.getenv("WORKSPACE_DSH_PERMISSION_MODE", "auto") or "auto").strip().lower()

_probe_lock = threading.Lock()
_probe_cache: tuple[bool, str] | None = None


def _probe_sandbox_backend() -> tuple[bool, str]:
    """探测 DSH 可用的 OS 级沙箱后端。

    必须真的跑一次：只判断可执行文件存在会误判——本机上 `/usr/bin/sandbox-exec`
    存在，但进程已处于 seatbelt 沙箱内，嵌套 `sandbox_apply` 直接被拒。
    """
    if sys.platform == "darwin":
        runner = shutil.which("sandbox-exec") or "/usr/bin/sandbox-exec"
        argv = [runner, "-p", "(version 1)(allow default)", "/usr/bin/true"]
    elif sys.platform.startswith("linux"):
        runner = shutil.which("bwrap")
        if not runner:
            return False, "bubblewrap 未安装"
        argv = [runner, "--ro-bind", "/", "/", "--", "/bin/true"]
    else:
        return False, f"未在 {sys.platform} 上实现沙箱后端探测"

    try:
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError) as exc:
        return False, f"{runner} 无法执行: {exc}"
    if proc.returncode == 0:
        return True, "ok"
    detail = (proc.stderr or proc.stdout or "").strip().splitlines()
    return False, f"{runner} 退出码 {proc.returncode}: {detail[0] if detail else 'no output'}"


def probe_sandbox_backend() -> tuple[bool, str]:
    """带缓存的探测结果；沙箱可用性不会在进程生命周期内变化。"""
    global _probe_cache
    with _probe_lock:
        if _probe_cache is None:
            _probe_cache = _probe_sandbox_backend()
        return _probe_cache


def resolve_permission_mode() -> tuple[str, str]:
    """返回 ``(mode, reason)``。

    ``auto`` 会在沙箱后端不可用时退回 ``danger-full-access``：DSH 在
    ``workspace-write`` 下找不到可用沙箱会**拒绝执行任何命令**，此时 bash 等于
    完全不可用，与"把 bash 开起来"的目标相反。
    """
    configured = DEFAULT_PERMISSION_MODE
    if configured in PERMISSION_MODES:
        return configured, f"由 WORKSPACE_DSH_PERMISSION_MODE={configured} 显式指定"

    prefix = ""
    if configured != "auto":
        prefix = f"WORKSPACE_DSH_PERMISSION_MODE={configured} 无效，按 auto 处理；"

    ok, detail = probe_sandbox_backend()
    if ok:
        return "workspace-write", f"{prefix}沙箱后端可用，使用 workspace-write"
    return "danger-full-access", f"{prefix}沙箱后端不可用（{detail}），bash 以无系统沙箱方式执行"


def reset_permission_mode_cache() -> None:
    """测试用：清空沙箱探测缓存。"""
    global _probe_cache
    with _probe_lock:
        _probe_cache = None


def describe_bash_policy() -> dict:
    """供 ``/api/v1/workspace/runtime`` 暴露的 bash 执行策略。"""
    mode, reason = resolve_permission_mode()
    usable, detail = probe_sandbox_backend()
    os_sandbox = mode != "danger-full-access" and usable
    return {
        "permission_mode": mode,
        "permission_reason": reason,
        "sandbox_backend_usable": usable,
        "sandbox_backend_detail": detail,
        "os_sandbox": os_sandbox,
        "guard": describe_guard(DEFAULT_DSH_HOME or None, os_sandbox=os_sandbox),
    }


# turn/end reason.kind -> AgentRuntime terminal status
_FINISH_STATUS = {
    "completed": "succeeded",
    "max-tokens": "failed",
    "error": "failed",
    "cancelled": "cancelled",
    "aborted": "cancelled",
}

# Session ids are reused so a conversation can be resumed; keep them filesystem safe.
_SESSION_PREFIX = "wb-"

# DSH 把非零退出码写进结果文本（`[exit code: 3]`），但 message.isError 仍为 false。
# 不修正的话，被闸门拦下的命令、失败的构建在前端都显示成"成功"。
# 只认结尾的裸退出码标记：job_output 结尾是 `[status: ..., exit code: N]`，不匹配。
_EXIT_CODE_RE = re.compile(r"\[exit code:\s*(-?\d+)\]\s*$")


def _has_nonzero_exit(text: str) -> bool:
    match = _EXIT_CODE_RE.search(text or "")
    return bool(match) and match.group(1) != "0"


def _text_from_content(content: Any) -> str:
    """Flatten an Anthropic-style content block array into plain text."""
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    parts: list[str] = []
    for block in content:
        if not isinstance(block, dict):
            continue
        if block.get("type") == "text" and block.get("text"):
            parts.append(str(block["text"]))
    return "".join(parts)


def _reasoning_from_content(content: Any) -> str:
    if not isinstance(content, list):
        return ""
    return "".join(
        str(block.get("text") or "")
        for block in content
        if isinstance(block, dict) and block.get("type") == "reasoning"
    )


def _tool_calls_from_content(content: Any) -> list[dict]:
    if not isinstance(content, list):
        return []
    calls: list[dict] = []
    for block in content:
        if isinstance(block, dict) and block.get("type") == "tool-call":
            calls.append(
                {
                    "id": block.get("id"),
                    "name": block.get("name"),
                    "arguments": block.get("arguments"),
                }
            )
    return calls


def _parse_arguments(raw: Any) -> dict:
    """Tool arguments arrive as a JSON string; normalise to a dict."""
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
        except (ValueError, TypeError):
            return {"raw": raw[:2000]}
        return parsed if isinstance(parsed, dict) else {"value": parsed}
    return {}


class DshUnavailableError(RuntimeError):
    """Raised when DSH cannot be launched; callers should fall back to mock."""


class DshRunHandle:
    """Handle for one DSH run.

    The SDK has no per-turn cancel, so `cancel()` closes the harness process
    and lets `_execute` emit the `cancelled` terminal event.
    """

    def __init__(self, run_id: str, harness: Any):
        self.run_id = run_id
        self._harness = harness
        self._cancelled = threading.Event()

    @property
    def cancelled(self) -> bool:
        return self._cancelled.is_set()

    def cancel(self) -> None:
        if self._cancelled.is_set():
            return
        self._cancelled.set()
        harness = self._harness
        if harness is None:
            return
        try:
            harness.close()
        except Exception:  # pragma: no cover - shutdown races are not fatal
            logger.warning("dsh harness close failed during cancel run_id=%s", self.run_id, exc_info=True)


class DshAgentRuntime:
    """AgentRuntime backed by DeepSeek Harness.

    One harness process is reused across runs for latency, but DSH runs are
    serialised: cancelling a run closes the shared process, so overlapping
    runs would let one cancel kill another.
    """

    def __init__(self) -> None:
        self._handles: dict[str, DshRunHandle] = {}
        self._lock = threading.Lock()
        # Serialises runs; see class docstring for why concurrency is unsafe.
        self._run_lock = threading.Lock()

    # ── Availability ──

    @staticmethod
    def is_available() -> tuple[bool, str]:
        """Report whether DSH can be launched, with a reason when it cannot."""
        try:
            import deepseek_harness  # noqa: F401
        except ImportError as exc:
            return False, f"deepseek_harness not importable: {exc}"

        if not DEFAULT_MODEL:
            return False, "WORKSPACE_DSH_MODEL is not set"
        if not DEFAULT_BASE_URL:
            return False, "WORKSPACE_DSH_BASE_URL is not set"
        if not DEFAULT_DSH_HOME:
            return False, "WORKSPACE_DSH_HOME is not set (the SDK never discovers ~/.dsh)"
        if shutil.which("dsh") is None:
            # The bundled runtime wheel installs `dsh` beside the interpreter.
            # Deliberately avoid Path.resolve(): in a venv, sys.executable is a
            # symlink into the base interpreter, and resolving it would look for
            # dsh in the Homebrew Cellar instead of the venv bin.
            candidates = (
                Path(sys.executable).parent / "dsh",
                Path(sys.prefix) / "bin" / "dsh",
            )
            if not any(candidate.is_file() for candidate in candidates):
                return False, "dsh executable not found on PATH or beside the interpreter"
        return True, "ok"

    # ── AgentRuntime protocol ──

    def run(self, goal: str, workspace: Path, tools: list[str], on_event: EventCallback) -> DshRunHandle:
        run_id = uuid.uuid4().hex
        handle = DshRunHandle(run_id, None)
        with self._lock:
            self._handles[run_id] = handle

        thread = threading.Thread(
            target=self._execute,
            args=(handle, goal, workspace, on_event),
            name=f"workspace-dsh-{run_id[:8]}",
            daemon=True,
        )
        thread.start()
        return handle

    def cancel(self, run_id: str) -> None:
        with self._lock:
            handle = self._handles.get(run_id)
        if handle is not None:
            handle.cancel()

    # ── Execution ──

    def _build_harness(self, workspace: Path) -> Any:
        from deepseek_harness import DeepSeekHarness

        dsh_home = Path(DEFAULT_DSH_HOME).expanduser()
        dsh_home.mkdir(parents=True, exist_ok=True)

        kwargs: dict[str, Any] = {
            "dsh_home": str(dsh_home),
            "cwd": str(workspace),
            "provider": DEFAULT_PROVIDER,
            "model": DEFAULT_MODEL,
            "base_url": DEFAULT_BASE_URL,
            "api_key": DEFAULT_API_KEY,
            "profile": DEFAULT_PROFILE,
            "max_tokens": DEFAULT_MAX_TOKENS,
            "initialize_timeout_seconds": DEFAULT_INIT_TIMEOUT,
        }
        if DEFAULT_REASONING_EFFORT:
            kwargs["reasoning_effort"] = DEFAULT_REASONING_EFFORT

        # bash 是否可用取决于权限模式：workspace-write 在没有可用 OS 沙箱时
        # 会拒绝执行任何命令，因此这里显式注入解析结果。
        mode, reason = resolve_permission_mode()
        env: dict[str, str] = {"DSH_PERMISSION_MODE": mode}
        logger.info("dsh bash 权限模式=%s（%s）", mode, reason)

        # 宿主侧命令闸门：把 shim 目录前置到 PATH，DSH 解析 bash 时即被拦截。
        # 开启 OS 沙箱时审计日志必须放到沙箱可写的位置，否则每次调用都会失败。
        os_sandbox = mode != "danger-full-access"
        guard = prepare_guard(dsh_home, os_sandbox=os_sandbox)
        if guard is not None:
            env.update(guard.env())
            env["PATH"] = f"{guard.shim_dir}{os.pathsep}{os.environ.get('PATH', '')}"
            logger.info("dsh 命令闸门=%s，审计日志=%s", guard.mode, guard.audit_log)

        kwargs["env"] = env
        return DeepSeekHarness(**kwargs)

    def _execute(self, handle: DshRunHandle, goal: str, workspace: Path, on_event: EventCallback) -> None:
        """Drive one DSH turn, translating its event stream into runtime events."""
        emitted_terminal = False
        try:
            with self._run_lock:
                if handle.cancelled:
                    on_event({"type": "finished", "status": "cancelled"})
                    emitted_terminal = True
                    return

                try:
                    harness = self._build_harness(workspace)
                except Exception as exc:
                    logger.exception("dsh harness launch failed")
                    on_event({"type": "error", "message": f"DSH 启动失败: {exc}"})
                    on_event({"type": "finished", "status": "failed"})
                    emitted_terminal = True
                    return

                handle._harness = harness
                session_id = f"{_SESSION_PREFIX}{handle.run_id[:16]}"
                steps_open: set[tuple[Any, Any]] = set()
                call_names: dict[str, str] = {}

                def on_notification(notification: Any) -> None:
                    if handle.cancelled:
                        return
                    try:
                        self._translate(notification, steps_open, on_event, call_names)
                    except Exception:  # pragma: no cover - never break the run
                        logger.exception("failed to translate dsh notification")

                try:
                    with harness:
                        result = harness.run(goal, session_id=session_id, on_notification=on_notification)

                    if handle.cancelled:
                        on_event({"type": "finished", "status": "cancelled"})
                        emitted_terminal = True
                        return

                    # Close any step left open by an aborted stream.
                    for turn, step in sorted(steps_open):
                        on_event({"type": "step_finished", "step": f"第 {step} 步", "turn": turn})
                    steps_open.clear()

                    status = _FINISH_STATUS.get(str(result.finish_reason or ""), "failed")
                    if status == "failed" and result.finish_reason:
                        on_event(
                            {
                                "type": "error",
                                "message": f"DSH 运行未完成: {result.finish_reason}",
                            }
                        )
                    on_event({"type": "finished", "status": status})
                    emitted_terminal = True
                except Exception as exc:
                    if handle.cancelled:
                        on_event({"type": "finished", "status": "cancelled"})
                    else:
                        logger.exception("dsh run failed")
                        on_event({"type": "error", "message": str(exc)})
                        on_event({"type": "finished", "status": "failed"})
                    emitted_terminal = True
                finally:
                    handle._harness = None
        finally:
            if not emitted_terminal:
                # Defensive: the contract requires exactly one terminal event.
                on_event({"type": "finished", "status": "cancelled" if handle.cancelled else "failed"})
            with self._lock:
                self._handles.pop(handle.run_id, None)

    @staticmethod
    def _translate(
        notification: Any,
        steps_open: set[tuple[Any, Any]],
        on_event: EventCallback,
        call_names: dict[str, str] | None = None,
    ) -> None:
        """Map one DSH notification onto AgentRuntime events.

        `call_names` backfills the tool name on results: DSH's `tool/result`
        payload carries no `name`, so without it the UI can only show the id.
        """
        method = getattr(notification, "method", "")
        payload = getattr(notification, "payload", None) or {}

        if method == "session.status":
            status = payload.get("status")
            if status:
                on_event({"type": "status", "status": status})
            return

        if method != "session.event":
            return

        event = payload.get("event") or {}
        event_type = event.get("type")
        data = event.get("data") or {}
        turn = data.get("turn")
        step = data.get("step")
        step_key = (turn, step)

        if event_type == "step/start":
            steps_open.add(step_key)
            on_event({"type": "step_started", "step": f"第 {step} 步", "turn": turn})
            return

        if event_type == "step/end":
            steps_open.discard(step_key)
            on_event({"type": "step_finished", "step": f"第 {step} 步", "turn": turn})
            return

        if event_type == "tool/call":
            call_id = data.get("callId")
            name = data.get("name")
            if call_names is not None and call_id and name:
                call_names[str(call_id)] = str(name)
            on_event(
                {
                    "type": "tool_call",
                    "name": name,
                    "args": _parse_arguments(data.get("arguments")),
                    "call_id": call_id,
                    "turn": turn,
                    "step": step,
                }
            )
            return

        if event_type == "tool/result":
            message = data.get("message") or {}
            content = message.get("content")
            call_id = data.get("callId") or message.get("toolCallId")
            name = data.get("name") or (call_names or {}).get(str(call_id))
            output = _text_from_content(content)
            on_event(
                {
                    "type": "tool_result",
                    "name": name,
                    "call_id": call_id,
                    "output": output[:4000],
                    "is_error": bool(message.get("isError")) or _has_nonzero_exit(output),
                    "turn": turn,
                    "step": step,
                }
            )
            return

        if event_type == "assistant/message":
            message = data.get("message") or {}
            content = message.get("content")
            text = _text_from_content(content)
            reasoning = _reasoning_from_content(content)
            tool_calls = _tool_calls_from_content(content)
            # Emit a message only when there is visible text; tool-call-only
            # assistant turns are already covered by their tool_call events.
            if text.strip():
                event_payload: dict[str, Any] = {
                    "type": "message",
                    "role": "assistant",
                    "content": text,
                    "turn": turn,
                    "step": step,
                }
                if reasoning.strip():
                    event_payload["reasoning"] = reasoning
                if tool_calls:
                    event_payload["tool_calls"] = tool_calls
                on_event(event_payload)
            return

        if event_type == "llm/retry":
            failure = data.get("failure") or {}
            on_event(
                {
                    "type": "retry",
                    "attempt": data.get("retry"),
                    "max_retries": data.get("maxRetries"),
                    "message": failure.get("message"),
                    "turn": turn,
                    "step": step,
                }
            )
            return
