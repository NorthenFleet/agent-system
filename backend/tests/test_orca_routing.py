"""Orca dispatch selection, bounded isolated-worker policy and receipt propagation."""
import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

import services
from services import isolated_agent_executor as isolated
from services.openclaw_task_executor import ExecutionResult, OpenClawTaskExecutor


PROMPT = "保密正文 $(never-run)\nwith spaces"
SESSION = "command-center-mission-123-v1-step-step-42-a1"
PLANNING = "command-center-mission-123-v0-planning-invocation-a0b1c2d3e4f5"


def reply(code=0, stdout=b""):
    return SimpleNamespace(returncode=code, stdout=stdout, stderr=b"private-stderr",
                           receipt={"runtime": "orca", "attempt": 1, "returncode": code})


@pytest.fixture
def runtime(monkeypatch):
    api = SimpleNamespace(enabled=lambda: True, run=AsyncMock())
    monkeypatch.setattr(services, "orca_runtime", api, raising=False)
    for role in ("PLANNER", "WORKER", "ADVISOR"):
        monkeypatch.setenv(f"COMMAND_CENTER_{role}_MODEL", "provider/chosen")
        monkeypatch.setenv(f"COMMAND_CENTER_{role}_THINKING", "high")
    api.local = AsyncMock(side_effect=AssertionError("unexpected local subprocess"))
    api.http = AsyncMock(side_effect=AssertionError("unexpected fallback"))
    monkeypatch.setattr(asyncio, "create_subprocess_exec", api.local)
    monkeypatch.setattr(OpenClawTaskExecutor, "_execute_via_http_api", api.http)
    return api


def dispatch(role="worker", key=SESSION):
    args = {"agent_id": "optimus", "message": PROMPT, "session_key": key, "execution_role": role}
    return asyncio.run(OpenClawTaskExecutor().execute("agent_run", args, timeout_seconds=45))


@pytest.mark.parametrize("role,key", [("worker", SESSION), ("planner", PLANNING)])
def test_scoped_command_center_roles_send_private_stdin(runtime, role, key, caplog):
    caplog.set_level("INFO")
    response = reply(stdout=b'{"result":{"finalAssistantVisibleText":"short","payloads":[{"text":"{\\"steps\\":[]}" }]}}')
    runtime.run.return_value = response
    result = dispatch(role, key)
    assert result.success and json.loads(result.output) == {"steps": []}
    assert result.output_source == "payloads[0]"
    runtime.run.assert_awaited_once_with(
        ["agent", "--agent", "optimus", "--model", "provider/chosen", "--thinking", "high",
         "--session-key", key, "--message-file", "-", "--json", "--timeout", "45"], PROMPT.encode(), 45)
    assert result.to_dict()["execution_profile"]["orca"] == response.receipt
    assert result.execution_profile["role"] == role
    assert result.execution_profile["requested_model"] == "provider/chosen"
    assert "never-run" not in caplog.text
    runtime.local.assert_not_awaited()
    runtime.http.assert_not_awaited()


@pytest.mark.parametrize("role,key,enabled", [
    ("worker", SESSION, False), ("worker", "other-command-center-job", True),
    ("worker", "", True), ("advisor", SESSION, True), (None, SESSION, True),
])
def test_unspecified_roles_other_sessions_and_default_off_keep_cli(runtime, monkeypatch, role, key, enabled):
    runtime.enabled = lambda: enabled
    cli = AsyncMock(return_value=ExecutionResult(success=True, output="local"))
    monkeypatch.setattr(OpenClawTaskExecutor, "_execute_via_cli", cli)
    assert dispatch(role, key).output == "local"
    cli.assert_awaited_once()
    runtime.run.assert_not_awaited()


def test_error_and_nonzero_cannot_downgrade_or_log_sensitive_details(runtime, monkeypatch, caplog):
    monkeypatch.delenv("COMMAND_CENTER_WORKER_MODEL")
    monkeypatch.delenv("COMMAND_CENTER_WORKER_THINKING")
    caplog.set_level("INFO")
    response = reply(19, PROMPT.encode())
    runtime.run.side_effect = [FileNotFoundError(PROMPT), response]
    first = dispatch()
    second = dispatch()
    assert not first.success and not second.success
    assert second.exit_code == 19 and second.execution_profile["orca"] == response.receipt
    assert runtime.run.await_count == 2
    runtime.local.assert_not_awaited()
    runtime.http.assert_not_awaited()
    exposed = caplog.text + repr(first.to_dict()) + repr(second.to_dict())
    assert "never-run" not in exposed and "private-stderr" not in exposed


@pytest.mark.parametrize("code", [0, 17])
def test_isolated_worker_keeps_config_and_receipt_even_on_nonzero(runtime, tmp_path, code):
    seen = {}

    class Controller:
        def config(self, policy):
            policy["controlled"] = True
            return policy

    data = b'{"ok":true,"final":"done","model":"actual","usage":{"input":3}}'
    response = reply(code, data if not code else b"not-json private-stderr")

    async def run(args, prompt, timeout_seconds):
        assert args[:3] == ["agent", "exec", "--config"]
        assert args[4:] == ["--cwd", str(tmp_path), "--model", "provider/chosen", "--message-file", "-",
                            "--json", "--timeout", "65", "--code-mode", "direct", "--thinking", "high"]
        assert prompt == PROMPT.encode() and timeout_seconds == 65
        seen["config"] = Path(args[3])
        policy = json.loads(seen["config"].read_text())
        assert policy["controlled"] and policy["tools"]["fs"]["workspaceOnly"]
        assert policy["tools"]["allow"] == ["read", "write", "edit"]
        return response

    runtime.run.side_effect = run
    result = asyncio.run(isolated.execute_isolated("worker", PROMPT, cwd=str(tmp_path), timeout=65,
                                                   tool_control=Controller()))
    assert result.success is (code == 0)
    assert result.execution_profile["orca"] == response.receipt
    assert not seen["config"].exists()
    if not code:
        assert result.execution_profile["actual_model"] == "actual"
        assert result.execution_profile["usage"]["input"] == 3
    else:
        assert result.exit_code == code and "private-stderr" not in repr(result.to_dict())
    runtime.local.assert_not_awaited()


def test_advisor_bypasses_orca_and_never_logs_cli_command(runtime, caplog):
    caplog.set_level("INFO")
    runtime.local.side_effect = None
    runtime.local.return_value = SimpleNamespace(
        returncode=0, communicate=AsyncMock(return_value=(b'{"ok":true,"final":"ok"}', b"")))
    assert asyncio.run(isolated.execute_isolated("advisor", PROMPT)).success
    assert dispatch("worker", "outside").success
    assert "never-run" not in caplog.text and "--session-key" not in caplog.text
    runtime.run.assert_not_awaited()


@pytest.mark.parametrize("payload", [
    b"", b"private-stdout", b'{"ok":false,"error":"private-stdout"}',
    b'{"status":"error","result":{"payloads":[{"text":"private-stdout"}]}}',
    b'{"status":"ok","result":{"payloads":[]}}',
    b'{"status":"ok","result":{"payloads":[{"text":"private-stdout","isError":true}]}}'
])
def test_zero_exit_requires_actual_agent_result(runtime, payload):
    runtime.run.return_value = reply(0,payload)
    result = dispatch()
    assert not result.success and result.execution_profile["orca"]
    assert "private-stdout" not in repr(result.to_dict())
