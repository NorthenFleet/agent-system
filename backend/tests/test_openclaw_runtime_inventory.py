"""Runtime locations must come from the configured native agent, never an ID template."""
import importlib
import json
import subprocess
from pathlib import Path

import pytest


class NativeCli:
    def __init__(self, root):
        self.root = root
        self.workspace = root / "workspace-main"
        self.calls = []
        self.fail = False

    def __call__(self, command, **kwargs):
        self.calls.append(command)
        if self.fail:
            raise subprocess.TimeoutExpired(command, 1)
        if command[-1] == "--version":
            data = "2026.8.2-zh.1\n"
        elif command[-3:] == ["agents", "list", "--json"]:
            data = json.dumps([{"id": "main", "workspace": str(self.workspace),
                                "agentDir": str(self.root / "custom-state/main-agent")}])
        elif command[-5:] == ["sessions", "--agent", "main", "--json", "--limit"]:
            raise AssertionError("invalid native invocation")
        elif command[-4:] == ["sessions", "--agent", "main", "--json"]:
            data = json.dumps({"path": str(self.root / "physical-store.sqlite"), "sessions": [], "count": 0})
        else:
            raise AssertionError(f"unexpected CLI arguments: {command}")
        return subprocess.CompletedProcess(command, 0, data, "")


@pytest.fixture
def inventory(tmp_path, monkeypatch):
    def build():
        try:
            module = importlib.import_module("services.openclaw_runtime_inventory_service")
        except ModuleNotFoundError:
            pytest.fail("unified native runtime inventory is not implemented")
        home = tmp_path / "state"
        home.mkdir()
        config = home / "openclaw.json"
        config.write_text(json.dumps({"agents": {"entries": {"main": {}}},
                                      "credentials": {"secret": "must-not-leak"}}))
        cli = NativeCli(home)
        monkeypatch.setattr(module, "openclaw_command", lambda *args: ["/fake runtime/openclaw", *args])
        service = module.OpenClawRuntimeInventoryService(home, runner=cli, cache_seconds=60)
        return service, cli, config, module
    return build


def test_main_uses_cli_resolved_workspace_and_physical_session_store(inventory):
    service, cli, _, _ = inventory()
    manifest = service.get_agent_manifest("main")
    assert manifest["resolved_workspace"] == str(cli.root / "workspace-main")
    assert manifest["session_store"] == str(cli.root / "physical-store.sqlite")
    assert manifest["agent_dir"] == str(cli.root / "custom-state/main-agent")
    assert manifest["configured_workspace"] is None
    assert manifest["openclaw_version"] == "2026.8.2-zh.1"
    assert manifest["status"] == "ready"
    assert "must-not-leak" not in json.dumps(manifest)


def test_unknown_agent_and_traversal_cannot_resolve_to_a_directory(inventory):
    service, _, _, module = inventory()
    for agent in ["missing", "../main", "main/../../", ""]:
        with pytest.raises(module.RuntimeInventoryError):
            service.get_agent_manifest(agent)


def test_configuration_change_invalidates_cached_locations(inventory):
    service, cli, config, _ = inventory()
    assert service.get_agent_manifest("main")["resolved_workspace"].endswith("workspace-main")
    before = service.get_agent_manifest("main")["config_fingerprint"]
    cli.workspace = cli.root / "moved-main"
    config.write_text(json.dumps({"agents": {"entries": {"main": {"workspace": str(cli.workspace)}}}}))
    after = service.get_agent_manifest("main")
    assert after["resolved_workspace"] == str(cli.workspace)
    assert after["config_fingerprint"] != before


def test_cached_metadata_is_not_returned_after_configuration_read_failure(inventory):
    service, _, config, module = inventory()
    service.get_agent_manifest("main")
    config.write_text("{invalid")
    with pytest.raises(module.RuntimeInventoryError):
        service.get_agent_manifest("main")


def test_cli_failure_does_not_invent_workspace_or_session_paths(inventory):
    service, cli, _, module = inventory()
    cli.fail = True
    with pytest.raises(module.RuntimeInventoryError):
        service.get_agent_manifest("main")


def test_cached_manifests_are_detached_from_callers(inventory):
    service, cli, _, _ = inventory()
    first = service.get_agent_manifest("main")
    first["resolved_workspace"] = "/wrong"
    assert service.get_agent_manifest("main")["resolved_workspace"] == str(cli.workspace)


def test_memory_browser_uses_resolved_workspace(inventory, monkeypatch):
    service, cli, _, _ = inventory()
    from services import memory_service
    memory = cli.workspace / "memory"
    memory.mkdir(parents=True)
    (memory / "note.md").write_text("correct main auxiliary memory", encoding="utf-8")
    monkeypatch.setattr(memory_service, "runtime_inventory_service", service, raising=False)
    assert memory_service.read_file("main", "note.md")["content"] == "correct main auxiliary memory"


def test_context_and_awareness_use_same_main_workspace(inventory, tmp_path):
    service, cli, _, _ = inventory()
    from services.context_retrieval_service import ContextRetrievalService
    from services.memory_awareness_service import MemoryAwarenessService
    cli.workspace.mkdir()
    (cli.workspace / "MEMORY.md").write_text("# Current main facts", encoding="utf-8")
    context = ContextRetrievalService(str(tmp_path / "context.db"), runtime_inventory=service)
    health = context._agent_memory_health("main")
    assert health["source_files"] == 1
    assert MemoryAwarenessService(context)._local_file_health("main")["files"] == 1


def test_configured_cli_prefix_survives_empty_path(monkeypatch):
    from services.openclaw_cli import openclaw_command
    monkeypatch.setenv("PATH", "")
    monkeypatch.setenv("OPENCLAW_BIN", '"/runtime with spaces/node" /native/openclaw.mjs')
    assert openclaw_command("agents", "list", "--json") == [
        "/runtime with spaces/node", "/native/openclaw.mjs", "agents", "list", "--json"]


def test_explicit_node_and_entry_work_without_interactive_path(tmp_path, monkeypatch):
    from services.openclaw_cli import openclaw_command
    node = tmp_path / "node"
    entry = tmp_path / "openclaw.mjs"
    node.touch()
    entry.touch()
    monkeypatch.delenv("OPENCLAW_BIN", raising=False)
    monkeypatch.setenv("PATH", "")
    monkeypatch.setenv("OPENCLAW_NODE", str(node))
    monkeypatch.setenv("OPENCLAW_ENTRY", str(entry))
    assert openclaw_command("agents", "list", "--json") == [str(node), str(entry), "agents", "list", "--json"]


def test_memory_browser_rejects_symlink_outside_memory_root(inventory, monkeypatch):
    service, cli, _, _ = inventory()
    from fastapi import HTTPException
    from services import memory_service
    memory = cli.workspace / "memory"
    memory.mkdir(parents=True)
    sibling = cli.workspace / "memory-private"
    sibling.mkdir()
    (sibling / "hidden.txt").write_text("outside memory scope")
    (memory / "alias.txt").symlink_to(sibling / "hidden.txt")
    monkeypatch.setattr(memory_service, "runtime_inventory_service", service)
    with pytest.raises(HTTPException) as error:
        memory_service.read_file("main", "alias.txt")
    assert error.value.status_code == 403


def test_runtime_manifest_http_authentication_and_error_status(inventory, monkeypatch):
    service, cli, config, _ = inventory()
    try:
        module = importlib.import_module("routers.agent_runtime_router")
    except ModuleNotFoundError:
        pytest.fail("authenticated runtime manifest resource is not implemented")
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from routers.auth_router import get_current_user
    app = FastAPI()
    app.include_router(module.router)
    monkeypatch.setattr(module, "runtime_inventory_service", service)
    with TestClient(app) as client:
        assert client.get("/api/v3/agents/main/runtime-manifest").status_code == 401
        app.dependency_overrides[get_current_user] = lambda: {"role": "viewer", "sub": "2"}
        assert client.get("/api/v3/agents/main/runtime-manifest").status_code == 403
        app.dependency_overrides[get_current_user] = lambda: {"role": "admin", "sub": "1"}
        response = client.get("/api/v3/agents/main/runtime-manifest")
        assert response.status_code == 200
        assert response.json()["resolved_workspace"] == str(cli.workspace)
        assert "must-not-leak" not in response.text
        assert client.get("/api/v3/agents/missing/runtime-manifest").status_code == 404
        config.write_text("invalid configuration")
        assert client.get("/api/v3/agents/main/runtime-manifest").status_code == 503


def test_unreadable_historical_metadata_has_an_explicit_diagnostic(inventory):
    service,cli,_,_=inventory()
    (cli.root/'physical-store.sqlite').touch()
    manifest=service.get_agent_manifest('main')
    assert manifest['status']=='ready'
    assert 'history_metadata_unavailable' in manifest['diagnostics']
