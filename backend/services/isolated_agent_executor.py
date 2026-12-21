"""One-shot OpenClaw exec with operator-owned, non-inherited tool policies."""
import asyncio
import json
import tempfile
from pathlib import Path

from services.openclaw_cli import openclaw_command
from services.openclaw_task_executor import ExecutionResult, _orca_failure, _run_orca_if_enabled
from services.agent_execution_profile_service import resolve_profile


def tool_config(role: str) -> dict:
    tools = {"profile": "coding", "fs": {"workspaceOnly": True}}
    if role == "advisor":
        tools["deny"] = ["*"]
    elif role == "worker":
        tools["allow"] = ["read", "write", "edit"]
        tools["deny"] = ["apply_patch"]
    else:
        raise ValueError("Unsupported isolated role")
    return {"tools": tools, "plugins": {"enabled": False},
            "skills": {"allowBundled": [], "load": {"watch": False}},
            "agents": {"defaults": {"skipBootstrap": True}},
            "env": {"shellEnv": {"enabled": False}}}


async def execute_isolated(role: str, prompt: str, *, cwd: str | None = None, timeout: int = 120, tool_control=None) -> ExecutionResult:
    profile = resolve_profile(role, required=True)
    provider = profile["requested_model"].split("/", 1)[0]
    if "/" not in profile["requested_model"] or provider.endswith("-cli"):
        raise ValueError("Isolated roles require a provider/model inference backend, not a CLI agent backend")
    if len(prompt.encode()) > 100_000:
        raise ValueError("Isolated prompt exceeds budget")
    with tempfile.TemporaryDirectory(prefix="command-isolated-") as directory:
        config = Path(directory) / "config.json"
        policy = tool_config(role)
        if tool_control is not None:
            if role != "worker":
                raise ValueError("Tool control is only available to isolated workers")
            policy = tool_control.config(policy)
        config.write_text(json.dumps(policy), encoding="utf-8")
        workspace = cwd if role == "worker" else directory
        if not workspace:
            raise ValueError("Worker requires an isolated worktree")
        args = ["agent", "exec", "--config", str(config), "--cwd", str(workspace),
                "--model", profile["requested_model"], "--message-file", "-", "--json",
                "--timeout", str(timeout), "--code-mode", "direct"]
        if profile["requested_thinking"]:
            args += ["--thinking", profile["requested_thinking"]]
        remote = await _run_orca_if_enabled(args, prompt, timeout) if role == "worker" else None
        if remote is not None:
            if remote.returncode != 0:
                return _orca_failure(remote, profile)
            profile["orca"] = remote.receipt
            stdout, returncode = remote.stdout, remote.returncode
        else:
            process = await asyncio.create_subprocess_exec(*openclaw_command(*args), stdin=asyncio.subprocess.PIPE,
                                                           stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
            try:
                stdout, _stderr = await asyncio.wait_for(process.communicate(prompt.encode()), timeout=timeout)
            except BaseException:
                if process.returncode is None:
                    process.kill()
                await process.wait()
                raise
            returncode = process.returncode
        if len(stdout) > 2_000_000:
            if remote is not None:
                return _orca_failure(remote, profile)
            raise ValueError("Isolated result exceeds budget")
        try:
            envelope = json.loads(stdout)
        except (ValueError, UnicodeError):
            if remote is not None:
                return _orca_failure(remote, profile)
            raise ValueError("OpenClaw exec did not return a JSON envelope") from None
        if not isinstance(envelope, dict) or not isinstance(envelope.get("final", ""), str):
            if remote is not None:
                return _orca_failure(remote, profile)
            raise ValueError("Invalid OpenClaw exec envelope")
        profile.update(actual_model=envelope.get("model"), actual_provider=envelope.get("provider"),
                       usage=envelope.get("usage"), cost_usd=envelope.get("costUsd"))
        result = ExecutionResult(success=returncode == 0 and envelope.get("ok") is True,
                                 output=envelope.get("final", ""), error="" if envelope.get("ok") is True else "Isolated agent execution failed")
        result.execution_profile = profile
        return result
