"""Mock 运行时 — 回放脚本化事件，用于前端联调、CI 与 OpenClaw 不可用时降级。"""
from __future__ import annotations

import logging
import os
import threading
import time
import uuid
from pathlib import Path
from typing import Iterator

from services.agent_runtime.base import EventCallback

logger = logging.getLogger(__name__)

DEFAULT_DELAY_MS = 250


class MockRunHandle:
    def __init__(self, run_id: str):
        self.run_id = run_id
        self._cancelled = threading.Event()

    @property
    def cancelled(self) -> bool:
        return self._cancelled.is_set()

    def cancel(self) -> None:
        self._cancelled.set()

    def wait(self, timeout: float | None = None) -> bool:
        return self._cancelled.wait(timeout)


class MockAgentRuntime:
    """按固定脚本产生步骤、工具调用、助手消息与结束事件。"""

    def __init__(self, delay_ms: int | None = None):
        self._delay_ms = delay_ms
        self._handles: dict[str, MockRunHandle] = {}
        self._lock = threading.Lock()

    def _resolve_delay(self) -> float:
        if self._delay_ms is not None:
            return max(self._delay_ms, 0) / 1000
        try:
            configured = int(os.getenv("WORKSPACE_MOCK_DELAY_MS", str(DEFAULT_DELAY_MS)))
        except ValueError:
            configured = DEFAULT_DELAY_MS
        return max(configured, 0) / 1000

    def run(self, goal: str, workspace: Path, tools: list[str], on_event: EventCallback) -> MockRunHandle:
        run_id = uuid.uuid4().hex
        handle = MockRunHandle(run_id)
        with self._lock:
            self._handles[run_id] = handle

        thread = threading.Thread(
            target=self._execute,
            args=(handle, goal, workspace, tools, on_event),
            name=f"workspace-mock-{run_id[:8]}",
            daemon=True,
        )
        thread.start()
        return handle

    def cancel(self, run_id: str) -> None:
        with self._lock:
            handle = self._handles.get(run_id)
        if handle is not None:
            handle.cancel()

    def _execute(self, handle: MockRunHandle, goal: str, workspace: Path, tools: list[str], on_event: EventCallback) -> None:
        delay = self._resolve_delay()
        try:
            for event in self._script(goal, workspace, tools):
                if handle.cancelled:
                    on_event({"type": "finished", "status": "cancelled"})
                    return
                on_event(event)
                if delay:
                    time.sleep(delay)
            if handle.cancelled:
                on_event({"type": "finished", "status": "cancelled"})
        except Exception as exc:  # pragma: no cover - 防御性兜底
            logger.exception("mock runtime failed")
            on_event({"type": "error", "message": str(exc)})
            on_event({"type": "finished", "status": "failed"})
        finally:
            with self._lock:
                self._handles.pop(handle.run_id, None)

    def _script(self, goal: str, workspace: Path, tools: list[str]) -> Iterator[dict]:
        workspace_name = workspace.name or str(workspace)
        yield {"type": "step_started", "step": "读取工作区结构"}
        yield {"type": "tool_call", "name": "list_directory", "args": {"path": "."}}
        yield {"type": "step_finished", "step": "读取工作区结构"}
        yield {"type": "step_started", "step": "分析目标"}
        yield {
            "type": "message",
            "role": "assistant",
            "content": (
                f"已收到目标：{goal.strip()}\n"
                f"当前工作在目录「{workspace_name}」，可用工具：{', '.join(tools) or '无'}。\n"
                "当前为模拟运行时，以上步骤仅用于演示流式过程。"
            ),
        }
        yield {"type": "step_finished", "step": "分析目标"}
        yield {"type": "finished", "status": "succeeded"}
