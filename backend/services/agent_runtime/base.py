"""AgentRuntime 薄接口与统一事件约定。

第一版挂 Mock 运行时（P1），P2 增加 OpenClaw 适配器；未来切换 DeepSeek Harness
只需新增一个实现，不影响会话/快照/前端。
"""
from __future__ import annotations

from pathlib import Path
from typing import Callable, Protocol, runtime_checkable

EventCallback = Callable[[dict], None]

TERMINAL_STATUSES = {"succeeded", "failed", "cancelled"}


@runtime_checkable
class RunHandle(Protocol):
    """一次运行的句柄，用于取消。"""

    run_id: str

    def cancel(self) -> None: ...


@runtime_checkable
class AgentRuntime(Protocol):
    def run(self, goal: str, workspace: Path, tools: list[str], on_event: EventCallback) -> RunHandle:
        """启动一次运行并立即返回句柄；事件通过 on_event 异步回调。"""

    def cancel(self, run_id: str) -> None: ...


def sse_channel(event_type: str) -> str:
    """把事件类型映射为 SSE 的 event 名称。"""
    if event_type.startswith("step"):
        return "step"
    # tool_result rides the tool channel alongside tool_call so a frontend can
    # pair a call with its outcome without guessing.
    if event_type in ("tool_call", "tool_result"):
        return "tool"
    if event_type == "message":
        return "message"
    if event_type == "finished":
        return "done"
    if event_type == "error":
        return "error"
    if event_type == "confirm":
        return "confirm"
    return "message"
