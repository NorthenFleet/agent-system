"""运行时选择：mock / openclaw / dsh 三选一，健康检查失败自动降级。

配置项 `WORKSPACE_RUNTIME=dsh|openclaw|mock`（默认 dsh）。

降级策略：首选运行时不可用时自动降级到 mock，并在 `runtime_status()` 中
暴露 `degraded` 与原因，供前端显示「降级模式」。降级只发生在进程启动阶段；
运行期失败由各适配器自行发 `error` + `finished{failed}` 事件，不做静默切换。

openclaw 适配器目前尚未实现（设计文档 P2）。选择它会探测失败并降级为 mock，
而不是假装可用。
"""

from __future__ import annotations

import logging
import os
import threading

from services.agent_runtime.base import AgentRuntime
from services.agent_runtime.mock_adapter import MockAgentRuntime

logger = logging.getLogger(__name__)

SUPPORTED = ("dsh", "openclaw", "mock")
DEFAULT_RUNTIME = "dsh"

_runtime: AgentRuntime | None = None
_runtime_name: str = "mock"
_runtime_status: dict = {
    "configured": DEFAULT_RUNTIME,
    "active": "mock",
    "degraded": False,
    "reason": "",
}
_init_lock = threading.Lock()


def _probe_openclaw() -> tuple[bool, str]:
    """Check that the OpenClaw CLI resolves and actually runs.

    Verified 2026-12-04: the gateway exposes only /health and every /api/v1/*
    path returns 404, so the CLI is the sole working transport. A resolved
    command that cannot execute means the runtime is unusable.
    """
    import subprocess

    try:
        from services.openclaw_cli import openclaw_command
    except Exception as exc:  # pragma: no cover - import guard
        return False, f"openclaw_cli unavailable: {exc}"

    try:
        result = subprocess.run(
            openclaw_command("--version"),
            capture_output=True,
            text=True,
            timeout=30,
            shell=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return False, f"openclaw CLI failed to run: {exc}"

    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip().splitlines()
        return False, f"openclaw CLI exited {result.returncode}: {detail[0] if detail else 'no output'}"

    # The adapter itself is still pending; do not claim the runtime is usable.
    try:
        from services.agent_runtime.openclaw_adapter import OpenClawAgentRuntime  # noqa: F401
    except ImportError:
        return False, "openclaw_adapter.py 尚未实现（设计文档 P2 待做）"
    return True, "ok"


def _probe_dsh() -> tuple[bool, str]:
    from services.agent_runtime.dsh_adapter import DshAgentRuntime

    return DshAgentRuntime.is_available()


_PROBES = {
    "dsh": _probe_dsh,
    "openclaw": _probe_openclaw,
}


def _construct(name: str) -> AgentRuntime:
    if name == "dsh":
        from services.agent_runtime.dsh_adapter import DshAgentRuntime

        return DshAgentRuntime()
    if name == "openclaw":
        from services.agent_runtime.openclaw_adapter import OpenClawAgentRuntime

        return OpenClawAgentRuntime()
    return MockAgentRuntime()


def get_workspace_runtime() -> AgentRuntime:
    """Return the process-wide runtime singleton, degrading to mock if needed."""
    global _runtime, _runtime_name, _runtime_status

    if _runtime is not None:
        return _runtime

    with _init_lock:
        if _runtime is not None:
            return _runtime

        configured = (os.getenv("WORKSPACE_RUNTIME", DEFAULT_RUNTIME) or DEFAULT_RUNTIME).strip().lower()
        if configured not in SUPPORTED:
            logger.warning("WORKSPACE_RUNTIME=%s 不受支持，回退为 mock", configured)
            configured = "mock"

        status = {"configured": configured, "active": configured, "degraded": False, "reason": ""}

        if configured != "mock":
            probe = _PROBES.get(configured)
            ok, reason = probe() if probe else (False, "no probe registered")
            if not ok:
                logger.warning("运行时 %s 不可用，降级为 mock：%s", configured, reason)
                status.update(active="mock", degraded=True, reason=reason)
                configured = "mock"

        try:
            _runtime = _construct(configured)
        except Exception as exc:
            logger.exception("运行时 %s 构造失败，降级为 mock", configured)
            _runtime = MockAgentRuntime()
            status.update(active="mock", degraded=True, reason=f"{configured} 构造失败: {exc}")
            configured = "mock"

        if configured == "dsh":
            # bash 的执行策略必须可见：danger-full-access 意味着没有 OS 级隔离，
            # 只有宿主侧命令闸门（黑名单减速带）在起作用。
            try:
                from services.agent_runtime.dsh_adapter import describe_bash_policy

                status["bash"] = describe_bash_policy()
            except Exception as exc:  # pragma: no cover - 状态展示失败不应影响运行
                logger.warning("读取 DSH bash 策略失败: %s", exc)

        _runtime_name = configured
        _runtime_status = status
        return _runtime


def runtime_name() -> str:
    return _runtime_name


def runtime_status() -> dict:
    """Full runtime selection state, including degradation details."""
    return dict(_runtime_status)


def reset_runtime() -> None:
    """测试用：清空单例。"""
    global _runtime, _runtime_name, _runtime_status
    with _init_lock:
        _runtime = None
        _runtime_name = "mock"
        _runtime_status = {
            "configured": DEFAULT_RUNTIME,
            "active": "mock",
            "degraded": False,
            "reason": "",
        }
