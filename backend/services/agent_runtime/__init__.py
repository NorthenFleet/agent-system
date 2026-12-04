"""运行时选择：P1 提供 Mock；P2 增加 OpenClaw 并在健康检查失败时降级。"""
from __future__ import annotations

import logging
import os

from services.agent_runtime.base import AgentRuntime
from services.agent_runtime.mock_adapter import MockAgentRuntime

logger = logging.getLogger(__name__)

_runtime: AgentRuntime | None = None
_runtime_name: str = "mock"


def get_workspace_runtime() -> AgentRuntime:
    """返回进程内单例运行时。

    P1 仅实现 Mock；即使配置为 openclaw 也会降级并记录告警，P2 接入真实适配器后
    默认值将切换为 openclaw。
    """
    global _runtime, _runtime_name
    if _runtime is not None:
        return _runtime

    configured = os.getenv("WORKSPACE_RUNTIME", "mock").strip().lower() or "mock"
    if configured == "openclaw":
        logger.warning("WORKSPACE_RUNTIME=openclaw 尚未接入，P1 降级为 mock 运行时")
        _runtime_name = "mock"
    else:
        _runtime_name = "mock"
    _runtime = MockAgentRuntime()
    return _runtime


def runtime_name() -> str:
    return _runtime_name


def reset_runtime() -> None:
    """测试用：清空单例。"""
    global _runtime
    _runtime = None
