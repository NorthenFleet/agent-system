"""P1 工作台会话 API：会话、消息、任务执行、SSE 步骤流与取消。"""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path

import pytest

from models.workspace_models import Workspace  # noqa: F401 - register metadata before create_all
from services.agent_runtime.mock_adapter import MockAgentRuntime

API = "/api/v1/workspace"


@pytest.fixture(autouse=True)
def fast_runtime(monkeypatch):
    monkeypatch.setenv("WORKSPACE_MOCK_DELAY_MS", "0")
    from services.agent_runtime import reset_runtime
    reset_runtime()
    yield
    reset_runtime()


@pytest.fixture
def workspace_id(test_client, auth_headers, tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "a.py").write_text("print(1)\n", encoding="utf-8")
    response = test_client.post(
        f"{API}/workspaces",
        json={"name": "demo", "root_path": str(root)},
        headers=auth_headers,
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _create_session(client, headers, workspace_id, title=None):
    payload = {"workspace_id": workspace_id}
    if title:
        payload["title"] = title
    return client.post(f"{API}/sessions", json=payload, headers=headers)


def _parse_sse(body: str) -> list[dict]:
    events = []
    for block in body.strip().split("\n\n"):
        data_lines = [line[len("data: "):] for line in block.splitlines() if line.startswith("data: ")]
        if data_lines:
            events.append(json.loads("\n".join(data_lines)))
    return events


def test_create_and_list_sessions(test_client, auth_headers, workspace_id):
    first = _create_session(test_client, auth_headers, workspace_id)
    second = _create_session(test_client, auth_headers, workspace_id, title="第二次")
    assert first.status_code == 201
    assert second.status_code == 201
    assert second.json()["title"] == "第二次"

    listed = test_client.get(f"{API}/sessions", params={"workspace_id": workspace_id}, headers=auth_headers)
    assert listed.status_code == 200
    ids = [item["id"] for item in listed.json()]
    assert ids[0] == second.json()["id"]
    assert first.json()["id"] in ids

    missing = test_client.get(f"{API}/sessions", params={"workspace_id": 999999}, headers=auth_headers)
    assert missing.status_code == 404


def test_run_streams_steps_and_persists_messages(test_client, auth_headers, workspace_id):
    session_id = _create_session(test_client, auth_headers, workspace_id).json()["id"]
    goal = "跑测试并修复失败用例"

    created = test_client.post(
        f"{API}/sessions/{session_id}/runs",
        json={"goal": goal},
        headers=auth_headers,
    )
    assert created.status_code == 202, created.text
    run = created.json()
    assert run["status"] == "running"

    stream = test_client.get(f"{API}/runs/{run['id']}/events", headers=auth_headers)
    assert stream.status_code == 200
    body = stream.text
    assert "event: step" in body
    assert "event: tool" in body
    assert "event: message" in body
    assert "event: done" in body

    events = _parse_sse(body)
    assert [item["seq"] for item in events] == sorted(item["seq"] for item in events)
    assert events[-1]["type"] == "finished"
    assert events[-1]["status"] == "succeeded"

    messages = test_client.get(f"{API}/sessions/{session_id}/messages", headers=auth_headers)
    assert messages.status_code == 200
    payload = messages.json()
    assert [item["role"] for item in payload] == ["user", "assistant"]
    assert payload[0]["content"] == goal

    sessions = test_client.get(f"{API}/sessions", params={"workspace_id": workspace_id}, headers=auth_headers).json()
    assert sessions[0]["title"] == goal[:40]


def test_stream_reconnect_with_after_seq(test_client, auth_headers, workspace_id):
    session_id = _create_session(test_client, auth_headers, workspace_id).json()["id"]
    run = test_client.post(
        f"{API}/sessions/{session_id}/runs",
        json={"goal": "检查依赖"},
        headers=auth_headers,
    ).json()

    full = _parse_sse(test_client.get(f"{API}/runs/{run['id']}/events", headers=auth_headers).text)
    assert len(full) >= 4
    resume_after = full[1]["seq"]

    resumed_body = test_client.get(
        f"{API}/runs/{run['id']}/events",
        params={"after_seq": resume_after},
        headers=auth_headers,
    ).text
    resumed = _parse_sse(resumed_body)
    assert resumed
    assert all(item["seq"] > resume_after for item in resumed)
    assert resumed[-1]["type"] == "finished"


def test_cancel_run_marks_cancelled(test_client, auth_headers, workspace_id, monkeypatch):
    monkeypatch.setenv("WORKSPACE_MOCK_DELAY_MS", "300")
    from services.agent_runtime import reset_runtime
    reset_runtime()

    session_id = _create_session(test_client, auth_headers, workspace_id).json()["id"]
    run = test_client.post(
        f"{API}/sessions/{session_id}/runs",
        json={"goal": "执行一个较长任务"},
        headers=auth_headers,
    ).json()

    cancelled = test_client.post(f"{API}/runs/{run['id']}/cancel", headers=auth_headers)
    assert cancelled.status_code == 200

    body = test_client.get(f"{API}/runs/{run['id']}/events", headers=auth_headers).text
    events = _parse_sse(body)
    assert events[-1]["type"] == "finished"
    assert events[-1]["status"] == "cancelled"

    messages = test_client.get(f"{API}/sessions/{session_id}/messages", headers=auth_headers).json()
    assert messages[0]["role"] == "user"


def test_run_requires_existing_session_and_non_empty_goal(test_client, auth_headers, workspace_id):
    missing = test_client.post(
        f"{API}/sessions/not-exists/runs",
        json={"goal": "x"},
        headers=auth_headers,
    )
    assert missing.status_code == 404

    session_id = _create_session(test_client, auth_headers, workspace_id).json()["id"]
    empty = test_client.post(
        f"{API}/sessions/{session_id}/runs",
        json={"goal": ""},
        headers=auth_headers,
    )
    assert empty.status_code == 422


def test_mock_runtime_cancel_emits_terminal_event():
    runtime = MockAgentRuntime(delay_ms=80)
    events: list[dict] = []
    finished = threading.Event()

    def on_event(event: dict) -> None:
        events.append(event)
        if event.get("type") == "finished":
            finished.set()

    handle = runtime.run("目标", Path("."), ["read_file"], on_event)
    time.sleep(0.1)
    handle.cancel()

    assert finished.wait(3), "取消后应尽快产生终态事件"
    assert events[-1]["type"] == "finished"
    assert events[-1]["status"] == "cancelled"
    assert not any(event.get("type") == "finished" and event.get("status") == "succeeded" for event in events)
