"""
OpenClaw 任务执行器 — 与 OpenClaw Gateway / CLI 通信
负责触发 Agent 执行定时任务，捕获执行结果。

支持两种执行模式：
  1. CLI 模式（推荐）：通过 `openclaw agent` CLI 命令触发
  2. HTTP API 模式：通过 OpenClaw Gateway REST API 触发

Dev Spec: DEV-SCHEDULED-TASKS v2.0
"""

import asyncio
import json
import logging
import os
import re
import shlex
import time
from typing import Optional

import httpx
from services.openclaw_cli import openclaw_command
from services.agent_execution_profile_service import resolve_profile

logger = logging.getLogger(__name__)

# ── 配置 ──
OPENCLAW_GATEWAY_URL = os.getenv("OPENCLAW_GATEWAY_URL", "http://localhost:18789")
# Verified 2026-12-04: this gateway serves only /health; all /api/v1/* are 404.
# Kept false so a CLI outage surfaces as an honest failure, not a fake fallback.
OPENCLAW_GATEWAY_HTTP_AGENT = os.getenv("OPENCLAW_GATEWAY_HTTP_AGENT", "false").lower() == "true"
ALLOW_SCHEDULED_SHELL = os.getenv("ALLOW_SCHEDULED_SHELL", "false").lower() == "true"
SCHEDULED_SHELL_ALLOWLIST = {
    item.strip()
    for item in os.getenv("SCHEDULED_SHELL_ALLOWLIST", "").split(",")
    if item.strip()
}
SHELL_CONTROL_TOKENS = {"|", "&", ";", "&&", "||", ">", ">>", "<", "$(", "`"}


def _agent_output_candidates(stdout: str) -> list[tuple[str, str]]:
    """Return agent response candidates in gateway reliability order."""
    try:
        payload = json.loads(stdout)
    except (TypeError, json.JSONDecodeError):
        return [("stdout", stdout)] if stdout else []

    candidates: list[tuple[str, str]] = []
    result = payload.get("result") if isinstance(payload, dict) else None
    if isinstance(result, dict):
        for key in ("finalAssistantVisibleText", "finalAssistantRawText"):
            value = result.get(key)
            if isinstance(value, str) and value.strip():
                candidates.append((key, value.strip()))
        payloads = result.get("payloads")
        if isinstance(payloads, list):
            for index, item in enumerate(payloads):
                text = item.get("text") if isinstance(item, dict) else ""
                if isinstance(text, str) and text.strip():
                    candidates.append((f"payloads[{index}]", text.strip()))
    if stdout:
        candidates.append(("stdout", stdout))

    unique: list[tuple[str, str]] = []
    seen: set[str] = set()
    for source, text in candidates:
        if text and text not in seen:
            unique.append((source, text))
            seen.add(text)
    return unique


def _agent_visible_output(stdout: str) -> str:
    candidates = _agent_output_candidates(stdout)
    if not candidates:
        return ""
    # The gateway may expose a compacted visible message while retaining the
    # actual structured handoff in a payload. Preserve that handoff.
    for _, text in candidates:
        try:
            value = json.loads(text)
        except (TypeError, json.JSONDecodeError):
            continue
        if isinstance(value, dict) and any(
            key in value for key in ("outcome", "verdict", "steps", "memory_candidates")
        ):
            return text
    return candidates[0][1]


class ExecutionResult:
    """结构化执行结果"""

    def __init__(
        self,
        success: bool,
        output: str = "",
        error: str = "",
        duration_ms: int = 0,
        exit_code: Optional[int] = None,
        output_source: str = "",
        output_candidates: Optional[list[dict[str, str]]] = None,
    ):
        self.execution_profile = None
        self.success = success
        self.output = output
        self.error = error
        self.duration_ms = duration_ms
        self.exit_code = exit_code
        self.output_source = output_source
        self.output_candidates = output_candidates or []

    def to_dict(self) -> dict:
        return {
            **({"execution_profile": self.execution_profile} if self.execution_profile else {}),
            "success": self.success,
            "output": self.output,
            "error": self.error,
            "duration_ms": self.duration_ms,
            "exit_code": self.exit_code,
            "output_source": self.output_source,
            "output_candidates": self.output_candidates,
        }

    def __repr__(self) -> str:
        status = "✓" if self.success else "✗"
        return f"ExecutionResult({status} {self.duration_ms}ms)"


def _agent_args(agent_id, session_key, model=None, thinking=None):
    params = ["agent", "--agent", agent_id]
    if model:
        params.extend(["--model", model])
    if thinking:
        params.extend(["--thinking", thinking])
    if session_key:
        params.extend(["--session-key", session_key])
    return params


async def _run_orca_if_enabled(args: list[str], prompt: str, timeout_seconds: int):
    """Only an explicit disabled switch permits the caller to use its local path."""
    try:
        from services import orca_runtime

        if not orca_runtime.enabled():
            return None
        response = await orca_runtime.run(args, prompt.encode("utf-8"), timeout_seconds)
        if not isinstance(response.receipt, dict) or not isinstance(response.returncode, int):
            raise ValueError("Invalid Orca receipt")
        return response
    except asyncio.TimeoutError:
        raise asyncio.TimeoutError() from None
    except Exception:
        # The transport's exception may contain argv, a path, or private IPC data.
        raise RuntimeError("Orca 执行失败，未切换到其他执行方式") from None


def _orca_failure(response, profile):
    result = ExecutionResult(success=False, error="Orca 执行失败，未切换到其他执行方式",
                             exit_code=response.returncode)
    result.execution_profile = {**profile, "orca": response.receipt}
    return result


def _verified_agent_reply(response):
    if response.returncode != 0:
        return False
    try:
        envelope = json.loads(response.stdout)
    except (ValueError, UnicodeError):
        return False
    if not isinstance(envelope,dict) or envelope.get("error") or envelope.get("ok") is False:
        return False
    if envelope.get("status") not in (None,"ok","success","completed"):
        return False
    result = envelope.get("result")
    if not isinstance(result,dict) or result.get("error") or result.get("aborted"):
        return False
    meta = result.get("meta") or {}
    if not isinstance(meta,dict) or meta.get("aborted") or meta.get("error"):
        return False
    payloads = result.get("payloads") or []
    if not isinstance(payloads,list) or any(not isinstance(p,dict) or p.get("isError") for p in payloads):
        return False
    return any(source != "stdout" for source,_ in _agent_output_candidates(response.stdout.decode()))


class OpenClawTaskExecutor:
    """
    OpenClaw 任务执行器

    职责：
      - 解析 task 的 command / command_args
      - 通过 CLI 或 HTTP 触发 Agent 执行
      - 捕获输出/错误/耗时
      - 返回结构化 ExecutionResult
    """

    def __init__(
        self,
        gateway_url: str = OPENCLAW_GATEWAY_URL,
        default_timeout: int = 300,
    ):
        self.gateway_url = gateway_url.rstrip("/")
        self.default_timeout = default_timeout

    async def execute(
        self,
        command: str,
        command_args: Optional[dict] = None,
        timeout_seconds: int = 300,
    ) -> ExecutionResult:
        """
        执行一个任务命令

        Args:
            command: 命令类型，如 "agent_run", "shell", "http_request" 等
            command_args: 命令参数
            timeout_seconds: 超时时间（秒）

        Returns:
            ExecutionResult 结构化结果
        """
        command_args = command_args or {}
        start_time = time.monotonic()

        try:
            if command == "agent_run":
                result = await self._execute_agent_run(command_args, timeout_seconds)
            elif command == "shell":
                result = await self._execute_shell(command_args, timeout_seconds)
            elif command == "http_request":
                result = await self._execute_http_request(command_args, timeout_seconds)
            elif command == "echo":
                result = ExecutionResult(
                    success=True,
                    output=str(command_args.get("message", "echo")),
                    duration_ms=int((time.monotonic() - start_time) * 1000),
                )
            elif command == "":
                # 空命令视为模拟执行
                result = ExecutionResult(
                    success=True,
                    output="模拟执行：command 为空",
                    duration_ms=int((time.monotonic() - start_time) * 1000),
                )
            else:
                result = ExecutionResult(
                    success=False,
                    error=f"未知命令类型: {command}",
                    duration_ms=int((time.monotonic() - start_time) * 1000),
                )

        except asyncio.TimeoutError:
            elapsed = int((time.monotonic() - start_time) * 1000)
            result = ExecutionResult(
                success=False,
                error=f"任务执行超时（{timeout_seconds}s）",
                duration_ms=elapsed,
            )
        except Exception as e:
            elapsed = int((time.monotonic() - start_time) * 1000)
            logger.error(f"任务执行异常: {e}", exc_info=True)
            result = ExecutionResult(
                success=False,
                error=f"执行异常: {str(e)}",
                duration_ms=elapsed,
            )

        return result

    # ── Agent 执行 ──

    async def _execute_agent_run(
        self, args: dict, timeout_seconds: int
    ) -> ExecutionResult:
        """通过 OpenClaw CLI 触发 Agent 执行"""
        agent_id = args.get("agent_id", "")
        message = args.get("message", "")
        session_key = str(args.get("session_key") or "").strip()

        if not agent_id:
            return ExecutionResult(
                success=False, error="agent_run 缺少 agent_id 参数"
            )
        if not message:
            return ExecutionResult(
                success=False, error="agent_run 缺少 message 参数"
            )

        profile = resolve_profile(args["execution_role"]) if args.get("execution_role") else None
        overrides = {"model": profile["requested_model"], "thinking": profile["requested_thinking"]} if profile and (profile["requested_model"] or profile["requested_thinking"]) else {}
        if (args.get("execution_role") in ("planner", "worker")
                and re.fullmatch(r"command-center-[a-zA-Z0-9._-]{1,165}", session_key)):
            params = _agent_args(agent_id, session_key, **overrides)
            params += ["--message-file", "-", "--json", "--timeout", str(max(30, timeout_seconds))]
            response = await _run_orca_if_enabled(params, message, timeout_seconds)
            if response is not None:
                if not _verified_agent_reply(response):
                    return _orca_failure(response, profile)
                result = self._agent_response(response.returncode, response.stdout, b"")
                result.execution_profile = {**profile, "orca": response.receipt}
                return result
        # Explicit profiles never silently fall back to an incompatible HTTP path.
        try:
            result = await self._execute_via_cli(
                agent_id,
                message,
                timeout_seconds,
                session_key=session_key,
                **overrides,
            )
            result.execution_profile = profile
            return result
        except FileNotFoundError:
            if overrides:
                return ExecutionResult(success=False, error="Configured model profile requires the OpenClaw CLI")
            logger.warning("openclaw CLI 不可用，回退到 HTTP API")

        # 回退到 HTTP API 方式
        return await self._execute_via_http_api(agent_id, message, timeout_seconds)

    async def _execute_via_cli(
        self,
        agent_id: str,
        message: str,
        timeout_seconds: int,
        *,
        session_key: str = "",
        model: str | None = None,
        thinking: str | None = None,
    ) -> ExecutionResult:
        """
        使用 `openclaw agent` CLI 命令触发 Agent

        命令格式: openclaw agent --agent <id> "<message>"
        """
        cmd = openclaw_command(*_agent_args(agent_id, session_key, model, thinking))
        cmd.extend(
            [
                "--message",
                message,
                "--json",
                "--timeout",
                str(max(30, timeout_seconds)),
            ]
        )
        logger.info("执行 OpenClaw 智能体任务")

        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )

        try:
            stdout_bytes, stderr_bytes = await asyncio.wait_for(
                proc.communicate(), timeout=timeout_seconds
            )
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            raise

        return self._agent_response(proc.returncode, stdout_bytes, stderr_bytes)

    @staticmethod
    def _agent_response(returncode: int, stdout_bytes: bytes, stderr_bytes: bytes) -> ExecutionResult:
        stdout = stdout_bytes.decode("utf-8", errors="replace").strip()
        stderr = stderr_bytes.decode("utf-8", errors="replace").strip()

        success = returncode == 0
        candidates = _agent_output_candidates(stdout)
        output = _agent_visible_output(stdout) if stdout else stderr
        output_source = next(
            (source for source, text in candidates if text == output),
            "stderr" if stderr and not stdout else "",
        )

        return ExecutionResult(
            success=success,
            output=output,
            error=stderr if not success else "",
            exit_code=returncode,
            output_source=output_source,
            output_candidates=[
                {"source": source, "text": text[:12000]}
                for source, text in candidates[:4]
            ],
        )

    async def _execute_via_http_api(
        self, agent_id: str, message: str, timeout_seconds: int
    ) -> ExecutionResult:
        """HTTP fallback for agent execution.

        Verified 2026-12-04 against OpenClaw 2026.8.2-zh.1 on this host: the
        gateway exposes only `/health` (200). Every `/api/v1/*` path returns
        404, including `/api/v1/sessions/send` and `/api/v1/agents/{id}/run`.
        The CLI is therefore the only working transport, and this method must
        not pretend to be a viable fallback.

        Set OPENCLAW_GATEWAY_HTTP_AGENT=true only after confirming a gateway
        build that actually serves these endpoints; otherwise a CLI outage is
        reported as an honest failure instead of a misleading HTTP error.
        """
        if not OPENCLAW_GATEWAY_HTTP_AGENT:
            return ExecutionResult(
                success=False,
                error=(
                    "OpenClaw CLI 不可用，且 HTTP 回退已禁用："
                    f"网关 {self.gateway_url} 当前仅暴露 /health，/api/v1/* 均为 404。"
                    "请修复 CLI 解析（见 services/openclaw_cli.py），"
                    "或确认网关版本支持 agent HTTP 端点后设置 OPENCLAW_GATEWAY_HTTP_AGENT=true。"
                ),
            )

        logger.info(
            f"HTTP API 执行: agent={agent_id}, message={message[:100]}..."
        )

        errors = []

        async with httpx.AsyncClient(timeout=timeout_seconds) as client:
            # 尝试多种方式触发 Agent
            # 方式 1: 通过 sessions send
            try:
                resp = await client.post(
                    f"{self.gateway_url}/api/v1/sessions/send",
                    json={
                        "agent_id": agent_id,
                        "message": message,
                    },
                )
                if resp.status_code in (200, 201):
                    return ExecutionResult(
                        success=True,
                        output=resp.text[:2000],
                    )
                errors.append(f"/api/v1/sessions/send HTTP {resp.status_code}: {resp.text[:500]}")
            except httpx.RequestError as exc:
                errors.append(f"/api/v1/sessions/send request error: {exc}")

            # 方式 2: 通过 agent 端点
            try:
                resp = await client.post(
                    f"{self.gateway_url}/api/v1/agents/{agent_id}/run",
                    json={"message": message},
                )
                if resp.status_code in (200, 201):
                    return ExecutionResult(
                        success=True,
                        output=resp.text[:2000],
                    )
                errors.append(f"/api/v1/agents/{agent_id}/run HTTP {resp.status_code}: {resp.text[:500]}")
            except httpx.RequestError as exc:
                errors.append(f"/api/v1/agents/{agent_id}/run request error: {exc}")

        return ExecutionResult(
            success=False,
            error=f"无法通过 HTTP API 连接到 Gateway ({self.gateway_url}): " + " | ".join(errors),
        )

    # ── Shell 执行 ──

    async def _execute_shell(
        self, args: dict, timeout_seconds: int
    ) -> ExecutionResult:
        """执行显式允许的命令，不经过 shell 解释器。"""
        shell_cmd = args.get("command", "")
        if not shell_cmd:
            return ExecutionResult(
                success=False, error="shell 命令不能为空"
            )

        if not ALLOW_SCHEDULED_SHELL:
            return ExecutionResult(
                success=False,
                error="shell 命令执行已禁用；如确需启用，请设置 ALLOW_SCHEDULED_SHELL=true 并配置 SCHEDULED_SHELL_ALLOWLIST",
            )

        try:
            cmd = shlex.split(shell_cmd)
        except ValueError as exc:
            return ExecutionResult(success=False, error=f"shell 命令解析失败: {exc}")

        if not cmd:
            return ExecutionResult(success=False, error="shell 命令不能为空")

        if any(token in shell_cmd for token in SHELL_CONTROL_TOKENS):
            return ExecutionResult(
                success=False,
                error="shell 命令包含控制符，已拒绝执行；请改用单一可执行文件和参数",
            )

        if not SCHEDULED_SHELL_ALLOWLIST or cmd[0] not in SCHEDULED_SHELL_ALLOWLIST:
            return ExecutionResult(
                success=False,
                error=f"shell 命令 '{cmd[0]}' 未在 SCHEDULED_SHELL_ALLOWLIST 中，已拒绝执行",
            )

        logger.info("Shell 执行: %s", " ".join(cmd))

        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )

        try:
            stdout_bytes, stderr_bytes = await asyncio.wait_for(
                proc.communicate(), timeout=timeout_seconds
            )
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            raise

        stdout = stdout_bytes.decode("utf-8", errors="replace").strip()
        stderr = stderr_bytes.decode("utf-8", errors="replace").strip()
        success = proc.returncode == 0

        return ExecutionResult(
            success=success,
            output=stdout if success else stderr,
            error=stderr if not success else "",
            exit_code=proc.returncode,
        )

    # ── HTTP 请求执行 ──

    async def _execute_http_request(
        self, args: dict, timeout_seconds: int
    ) -> ExecutionResult:
        """执行 HTTP 请求"""
        url = args.get("url", "")
        method = args.get("method", "GET").upper()
        headers = args.get("headers", {})
        body = args.get("body")

        if not url:
            return ExecutionResult(
                success=False, error="http_request 缺少 url 参数"
            )

        logger.info(f"HTTP 请求: {method} {url}")

        async with httpx.AsyncClient(timeout=timeout_seconds) as client:
            kwargs: dict = {"url": url, "headers": headers}
            if body:
                kwargs["json"] = body if isinstance(body, dict) else body
                kwargs["content"] = body if isinstance(body, str) else None

            try:
                resp = await client.request(method, **{k: v for k, v in kwargs.items() if v is not None or k in ("url", "headers")})
                return ExecutionResult(
                    success=resp.status_code < 400,
                    output=resp.text[:2000],
                    error=f"HTTP {resp.status_code}" if resp.status_code >= 400 else "",
                )
            except httpx.RequestError as e:
                return ExecutionResult(
                    success=False,
                    error=f"HTTP 请求失败: {str(e)}",
                )


# ── 全局单例 ──
openclaw_task_executor = OpenClawTaskExecutor()
