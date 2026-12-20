"""Resolve native agent locations without a parallel workspace naming convention.

Construction is lazy. Only whitelisted metadata leaves this service; native CLI
errors never copy configuration, messages or credential-bearing diagnostics.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import sqlite3
import subprocess
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, TypedDict

from services.openclaw_cli import openclaw_command


class RuntimeInventoryError(RuntimeError):
    def __init__(self, code: str, *, not_found: bool = False):
        super().__init__(code)
        self.code = code
        self.not_found = not_found


class AgentRuntimeManifest(TypedDict):
    schema_version: str
    agent_id: str
    configured_workspace: str | None
    resolved_workspace: str
    agent_dir: str
    session_store: str
    openclaw_version: str
    config_fingerprint: str
    observed_at: str
    status: str
    diagnostics: list[str]
    session_workspace_bindings: list[dict[str, Any]]


class OpenClawRuntimeInventoryService:
    def __init__(self, openclaw_home: str | Path | None = None, *,
                 runner: Callable = subprocess.run, cache_seconds: float = 60,
                 timeout: float = 20):
        self.home = Path(openclaw_home or os.getenv("OPENCLAW_STATE_DIR") or
                         os.getenv("OPENCLAW_HOME") or "~/.openclaw").expanduser().resolve()
        configured = os.getenv("OPENCLAW_CONFIG_PATH") if openclaw_home is None else None
        self.config_path = Path(configured).expanduser().resolve() if configured else self.home / "openclaw.json"
        self.runner = runner
        self.cache_seconds = max(0, cache_seconds)
        self.timeout = timeout
        self._lock = threading.RLock()
        self._inventory: dict[str, Any] = {}
        self._manifests: dict[str, AgentRuntimeManifest] = {}
        self._fingerprint = ""
        self._expires = 0.0

    def _cli(self, *args: str, json_output: bool = True) -> Any:
        env = dict(os.environ, OPENCLAW_STATE_DIR=str(self.home),
                   OPENCLAW_CONFIG_PATH=str(self.config_path))
        try:
            result = self.runner(openclaw_command(*args), capture_output=True,
                                 text=True, timeout=self.timeout, env=env, shell=False)
            if result.returncode:
                raise RuntimeInventoryError("native_cli_failed")
            return json.loads(result.stdout) if json_output else result.stdout
        except (OSError, subprocess.SubprocessError) as exc:
            raise RuntimeInventoryError("native_cli_unavailable") from exc
        except (ValueError, TypeError) as exc:
            raise RuntimeInventoryError("native_cli_invalid_response") from exc

    def _refresh(self) -> None:
        try:
            raw = self.config_path.read_bytes()
            config = json.loads(raw)
            if not isinstance(config, dict):
                raise ValueError("configuration must be an object")
        except (OSError, ValueError) as exc:
            raise RuntimeInventoryError("native_configuration_unavailable") from exc
        fingerprint = "sha256:" + hashlib.sha256(raw).hexdigest()
        if fingerprint == self._fingerprint and time.monotonic() < self._expires:
            return
        agents = self._cli("agents", "list", "--json")
        version = self._cli("--version", json_output=False)
        match = re.search(r"\b\d{4}\.\d+\.\d+(?:[-+][A-Za-z0-9_.-]+)?", version)
        if not isinstance(agents, list) or not match:
            raise RuntimeInventoryError("native_inventory_invalid")
        inventory = {}
        for agent in agents:
            if not isinstance(agent, dict) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", str(agent.get("id", ""))):
                raise RuntimeInventoryError("native_inventory_invalid")
            aid = agent["id"]
            if aid in inventory:
                raise RuntimeInventoryError("native_inventory_duplicate_agent")
            inventory[aid] = agent
        self._inventory = inventory
        self._configured_entries = (config.get("agents") or {}).get("entries") or {}
        self._version = match.group(0)
        self._fingerprint = fingerprint
        self._expires = time.monotonic() + self.cache_seconds
        self._manifests.clear()

    @staticmethod
    def _absolute(value: Any) -> str:
        if not isinstance(value, str) or not value or not Path(value).expanduser().is_absolute():
            raise RuntimeInventoryError("native_location_missing")
        return str(Path(value).expanduser().resolve())

    @staticmethod
    def _session_workspaces(store: str) -> tuple[list[dict[str, Any]], list[str]]:
        path = Path(store)
        if not path.is_file():
            return [], []
        try:
            conn = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=2)
            try:
                conn.execute("PRAGMA query_only=ON")
                rows = conn.execute("SELECT entry_json FROM session_nodes ORDER BY updated_at DESC LIMIT 3").fetchall()
            finally:
                conn.close()
            result = []
            for (raw,) in rows:
                entry = json.loads(raw)
                report = entry.get("systemPromptReport") or {}
                workspace = report.get("workspaceDir") or entry.get("workspaceDir")
                if isinstance(workspace, str) and Path(workspace).is_absolute():
                    result.append({"workspace": workspace, "report_generated_at": report.get("generatedAt"),
                                   "source": "historical_session_report"})
            return result, []
        except (sqlite3.Error, ValueError, OSError, TypeError):
            return [], ["history_metadata_unavailable"]

    def get_agent_manifest(self, agent_id: str) -> AgentRuntimeManifest:
        if not isinstance(agent_id, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", agent_id):
            raise RuntimeInventoryError("unknown_agent", not_found=True)
        with self._lock:
            self._refresh()
            if agent_id not in self._inventory:
                raise RuntimeInventoryError("unknown_agent", not_found=True)
            if agent_id not in self._manifests:
                native = self._inventory[agent_id]
                sessions = self._cli("sessions", "--agent", agent_id, "--json")
                if not isinstance(sessions, dict):
                    raise RuntimeInventoryError("native_session_inventory_invalid")
                workspace = self._absolute(native.get("workspace"))
                agent_dir = self._absolute(native.get("agentDir"))
                store = self._absolute(sessions.get("path"))
                configured = self._configured_entries.get(agent_id) or {}
                bindings, history_diagnostics = self._session_workspaces(store)
                self._manifests[agent_id] = {
                    "schema_version": "agent-runtime-manifest.v1", "agent_id": agent_id,
                    "configured_workspace": configured.get("workspace"),
                    "resolved_workspace": workspace, "agent_dir": agent_dir, "session_store": store,
                    "openclaw_version": self._version, "config_fingerprint": self._fingerprint,
                    "observed_at": datetime.now(timezone.utc).isoformat(), "status": "ready",
                    "diagnostics": history_diagnostics + ([] if Path(store).is_file() else ["native_session_store_not_created"]),
                    "session_workspace_bindings": bindings,
                }
            return copy.deepcopy(self._manifests[agent_id])

    def list_agent_manifests(self) -> list[AgentRuntimeManifest | dict[str, Any]]:
        with self._lock:
            self._refresh()
            result = []
            for agent_id in sorted(self._inventory):
                try:
                    result.append(self.get_agent_manifest(agent_id))
                except RuntimeInventoryError as exc:
                    result.append({"agent_id": agent_id, "status": "degraded", "diagnostics": [exc.code]})
            return result


runtime_inventory_service = OpenClawRuntimeInventoryService()
