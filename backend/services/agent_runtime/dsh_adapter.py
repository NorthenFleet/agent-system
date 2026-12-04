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
2. `sdk-minimal` exposes only a `bash` tool whose PTY backend fails on macOS
   (BSD `script` lacks the GNU `-c` flag). The `sdk` profile provides `read`
   and file tools that do not depend on PTY, so it is the default here.

Tool policy note: DSH's own tools are NOT a substitute for the host's
`command_guard` / `workspace_file_service` path gate. The shell tool does not
confine itself to the workspace directory, so confinement must stay on the
host side.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import sys
import threading
import uuid
from pathlib import Path
from typing import Any

from services.agent_runtime.base import EventCallback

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

                def on_notification(notification: Any) -> None:
                    if handle.cancelled:
                        return
                    try:
                        self._translate(notification, steps_open, on_event)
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
    def _translate(notification: Any, steps_open: set[tuple[Any, Any]], on_event: EventCallback) -> None:
        """Map one DSH notification onto AgentRuntime events."""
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
            on_event(
                {
                    "type": "tool_call",
                    "name": data.get("name"),
                    "args": _parse_arguments(data.get("arguments")),
                    "call_id": data.get("callId"),
                    "turn": turn,
                    "step": step,
                }
            )
            return

        if event_type == "tool/result":
            message = data.get("message") or {}
            content = message.get("content")
            on_event(
                {
                    "type": "tool_result",
                    "name": data.get("name"),
                    "call_id": data.get("callId") or message.get("toolCallId"),
                    "output": _text_from_content(content)[:4000],
                    "is_error": bool(message.get("isError")),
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
