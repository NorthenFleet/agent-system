"""Canonical work execution records for Company OS.

The OpenClaw queue is a delivery mechanism.  This service stores the durable
execution truth in ``unified_dashboard.db`` so a task can be resumed, audited,
retried, and verified without depending on queue JSON snapshots.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import sqlite3
import uuid
from collections.abc import Mapping
from contextlib import nullcontext
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from typing import Any, Iterator, Optional

from repositories.command_center_repository import (
    CommandCenterRepository,
    create_command_center_repository,
)
from unified_data_manager import UNIFIED_DB_PATH


CANONICAL_WORK_STATUSES = (
    "draft",
    "ready",
    "claimed",
    "running",
    "review",
    "verifying",
    "completed",
    "blocked",
    "failed",
    "cancelled",
)

STATUS_ALIASES = {
    "pending": "ready",
    "todo": "ready",
    "assigned": "ready",
    "in_progress": "running",
    "in-progress": "running",
    "done": "completed",
    "released": "cancelled",
    "skipped": "blocked",
}

ALLOWED_TRANSITIONS = {
    "draft": {"ready", "cancelled"},
    "ready": {"claimed", "blocked", "cancelled"},
    "claimed": {"running", "blocked", "failed", "cancelled"},
    "running": {"review", "blocked", "failed", "cancelled"},
    "review": {"verifying", "completed", "blocked", "failed", "cancelled"},
    "verifying": {"completed", "blocked", "failed", "cancelled"},
    "blocked": {"ready", "cancelled"},
    "failed": {"ready", "cancelled"},
    "completed": set(),
    "cancelled": set(),
}

ACTIVE_STATUSES = {"claimed", "running", "review", "verifying"}
ENDED_STATUSES = {"completed", "blocked", "failed", "cancelled"}


class WorkRunError(RuntimeError):
    """Base error for canonical execution records."""


class WorkRunNotFound(WorkRunError):
    pass


class WorkRunLeaseConflict(WorkRunError):
    pass


class WorkRunIdempotencyConflict(WorkRunError):
    pass


class InvalidWorkTransition(WorkRunError):
    pass


def normalize_work_status(value: str | None, default: str = "draft") -> str:
    status = str(value or default).strip().lower()
    status = STATUS_ALIASES.get(status, status)
    if status not in CANONICAL_WORK_STATUSES:
        raise InvalidWorkTransition(f"unknown work status: {value}")
    return status


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime | None = None) -> str:
    return (value or _now()).isoformat()


def _json(value: Any) -> str:
    return json.dumps(value if value is not None else {}, ensure_ascii=False, default=str)


def _loads(value: str | None, fallback: Any) -> Any:
    if not value:
        return fallback
    try:
        return json.loads(value)
    except (TypeError, json.JSONDecodeError):
        return fallback


AT_MOST_ONCE_CONTEXT_KEY = "_at_most_once"
AT_MOST_ONCE_SCHEMA_VERSION = "work-run-at-most-once.v1"


def public_work_run(run: dict[str, Any] | None) -> dict[str, Any] | None:
    """HTTP-only projection; internal services retain the complete execution fence.

    Generic runners keep their existing DTO. The dormant host.info executor has
    a closed public contract: no workspace, lease, arbitrary metadata or files.
    Extend this projection explicitly before adding another cluster operation.
    """
    if run is None:
        return None
    context = run.get("input_context") or {}
    if run.get("executor") != "cluster-readonly-v1" and "_cluster_step_fence" not in context:
        return deepcopy(run)

    def pick(source: dict, fields: str) -> dict:
        return {key: deepcopy(source[key]) for key in fields.split() if key in source}

    view = pick(run, "id dispatch_id mission_id mission_run_id correlation_id project_id task_id "
                "development_point_id agent_id executor status attempt idempotency_key "
                "result_summary failure_code created_at started_at updated_at ended_at")
    view["input_context"] = {"request": pick(context.get("request") or {},
        "schema_version request_id node_id tailscale_id operation timeout_seconds")}
    receipt = run.get("execution_result") or {}
    view["execution_result"] = pick(receipt,
        "schema_version run_id request_id node_id tailscale_id operation started_at ended_at "
        "status remote_outcome exit_code log replayed mission_id plan_version step_id "
        "approval_id contract_hash step_idempotency_key previous_approval_id acceptance")
    if "parameters_summary" in receipt:
        # host.info accepts no remote command parameters.
        view["execution_result"]["parameters_summary"] = {}
    if "events" in run:
        view["events"] = [
            {**pick(event, "id run_id event_type from_status to_status actor detail created_at"),
             "metadata": pick(event.get("metadata") or {},
                              "dispatch_id attempt execution_semantics failure_code")}
            for event in run["events"]
        ]
    if "metrics" in run:
        view["metrics"] = {}
    if "artifacts" in run:
        view["artifacts"] = []
    return view


def _canonical_json(value: Any) -> str:
    def validate(item: Any, path: str) -> None:
        if item is None or isinstance(item, (str, bool, int)):
            return
        if isinstance(item, float):
            if not math.isfinite(item):
                raise WorkRunError(f"non-finite value in {path}")
            return
        if isinstance(item, list):
            for index, child in enumerate(item):
                validate(child, f"{path}[{index}]")
            return
        if isinstance(item, dict):
            for key, child in item.items():
                if not isinstance(key, str):
                    raise WorkRunError(f"non-string JSON key in {path}")
                validate(child, f"{path}.{key}")
            return
        raise WorkRunError(f"non-JSON value in {path}")

    validate(value, "payload")
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


class WorkRunService:
    def __init__(
        self,
        db_path: str | None = None,
        *,
        database_url: str = "",
        repository: CommandCenterRepository | None = None,
    ):
        configured_url = str(
            database_url
            or (os.getenv("WORK_RUN_DATABASE_URL", "") if db_path is None and repository is None else "")
        ).strip()
        if repository is not None and (db_path is not None or configured_url):
            raise ValueError("Pass repository, db_path, or database_url, not multiple stores")
        self.repository = repository or create_command_center_repository(
            db_path=db_path or UNIFIED_DB_PATH,
            database_url=configured_url or None,
        )
        self.db_path = self.repository.source_of_truth
        self.ensure_schema()

    def connect(self, *, immediate: bool = False) -> Iterator[Any]:
        return self.repository.transaction(immediate=immediate)

    def ensure_schema(self) -> None:
        if not self.repository.capabilities.runtime_schema_management:
            with self.connect() as conn:
                missing = [
                    table
                    for table in ("work_runs", "work_run_events", "work_artifacts")
                    if not self.repository.table_exists(conn, table)
                ]
            if missing:
                raise WorkRunError(
                    "Work Run schema is not migrated; missing tables: "
                    + ", ".join(missing)
                    + ". Run Alembic upgrade head before starting workers."
                )
            return
        with self.connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS work_runs (
                    id TEXT PRIMARY KEY,
                    dispatch_id TEXT NOT NULL,
                    mission_id TEXT,
                    mission_run_id TEXT,
                    project_id TEXT,
                    task_id TEXT,
                    development_point_id TEXT,
                    agent_id TEXT,
                    executor TEXT,
                    status TEXT NOT NULL,
                    attempt INTEGER NOT NULL DEFAULT 1,
                    idempotency_key TEXT NOT NULL,
                    lease_owner TEXT,
                    lease_expires_at TEXT,
                    correlation_id TEXT NOT NULL,
                    workspace TEXT,
                    prompt_path TEXT,
                    result_summary TEXT,
                    failure_code TEXT,
                    failure_detail TEXT,
                    input_context TEXT NOT NULL DEFAULT '{}',
                    execution_result TEXT NOT NULL DEFAULT '{}',
                    metrics TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL,
                    started_at TEXT,
                    updated_at TEXT NOT NULL,
                    ended_at TEXT,
                    UNIQUE(idempotency_key, attempt)
                );

                CREATE INDEX IF NOT EXISTS idx_work_runs_dispatch
                    ON work_runs(dispatch_id, attempt DESC);
                CREATE INDEX IF NOT EXISTS idx_work_runs_task
                    ON work_runs(project_id, task_id, created_at DESC);
                CREATE INDEX IF NOT EXISTS idx_work_runs_status_lease
                    ON work_runs(status, lease_expires_at);

                CREATE TABLE IF NOT EXISTS work_run_events (
                    id TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    from_status TEXT,
                    to_status TEXT,
                    actor TEXT,
                    detail TEXT,
                    metadata TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(run_id) REFERENCES work_runs(id) ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_work_run_events_run
                    ON work_run_events(run_id, created_at);

                CREATE TABLE IF NOT EXISTS work_artifacts (
                    id TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL,
                    project_id TEXT,
                    task_id TEXT,
                    artifact_type TEXT NOT NULL,
                    title TEXT NOT NULL,
                    uri TEXT,
                    checksum TEXT,
                    metadata TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(run_id) REFERENCES work_runs(id) ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_work_artifacts_run
                    ON work_artifacts(run_id, created_at);

                CREATE TABLE IF NOT EXISTS schema_migrations (
                    id TEXT PRIMARY KEY,
                    description TEXT NOT NULL,
                    applied_at TEXT NOT NULL
                );
                """
            )
            self._ensure_column(conn, "work_runs", "mission_id", "TEXT")
            self._ensure_column(conn, "work_runs", "mission_run_id", "TEXT")
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_work_runs_mission
                ON work_runs(mission_run_id, created_at, attempt)
                """
            )
            conn.execute(
                """
                INSERT OR IGNORE INTO schema_migrations (id, description, applied_at)
                VALUES (?, ?, ?)
                """,
                (
                    "005_canonical_work_runs",
                    "Create canonical work runs, events, artifacts, leases, and attempts",
                    _iso(),
                ),
            )

    def _ensure_column(
        self,
        conn: sqlite3.Connection,
        table: str,
        column: str,
        definition: str,
    ) -> None:
        columns = self.repository.table_columns(conn, table)
        if column not in columns:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")

    def claim(
        self,
        *,
        dispatch_id: str,
        agent_id: str,
        executor: str,
        mission_id: str = "",
        mission_run_id: str = "",
        correlation_id: str = "",
        project_id: str = "",
        task_id: str = "",
        development_point_id: str = "",
        workspace: str = "",
        input_context: Optional[dict[str, Any]] = None,
        lease_seconds: int = 900,
        idempotency_key: str = "",
    ) -> dict[str, Any]:
        if not dispatch_id:
            raise WorkRunError("dispatch_id is required")
        owner = agent_id or "runner"
        key = idempotency_key or dispatch_id
        now = _now()
        lease_expires = now + timedelta(seconds=max(lease_seconds, 30))
        with self.connect(immediate=True) as conn:
            self.repository.lock_key(conn, f"work-run:{key}")
            latest = conn.execute(
                """
                SELECT * FROM work_runs
                WHERE idempotency_key=?
                ORDER BY attempt DESC LIMIT 1
                """,
                (key,),
            ).fetchone()
            if latest:
                latest_context = _loads(latest["input_context"], {})
                if (
                    isinstance(latest_context, dict)
                    and AT_MOST_ONCE_CONTEXT_KEY in latest_context
                ):
                    raise WorkRunIdempotencyConflict(
                        "idempotency key is reserved for at-most-once execution"
                    )
            if latest and latest["status"] in ACTIVE_STATUSES:
                expires_at = self._parse_iso(latest["lease_expires_at"])
                if latest["lease_owner"] not in {None, "", owner} and expires_at and expires_at > now:
                    raise WorkRunLeaseConflict(
                        f"dispatch {dispatch_id} is leased by {latest['lease_owner']} until {latest['lease_expires_at']}"
                    )
                conn.execute(
                    """
                    UPDATE work_runs
                    SET lease_owner=?, lease_expires_at=?,
                        mission_id=COALESCE(NULLIF(mission_id, ''), ?),
                        mission_run_id=COALESCE(NULLIF(mission_run_id, ''), ?),
                        correlation_id=CASE
                            WHEN ?!='' THEN ? ELSE correlation_id END,
                        updated_at=?
                    WHERE id=?
                    """,
                    (
                        owner,
                        _iso(lease_expires),
                        mission_id or None,
                        mission_run_id or None,
                        correlation_id,
                        correlation_id,
                        _iso(now),
                        latest["id"],
                    ),
                )
                self._insert_event(
                    conn,
                    latest["id"],
                    "lease_reclaimed" if expires_at and expires_at <= now else "lease_renewed",
                    latest["status"],
                    latest["status"],
                    owner,
                    "Runner claimed an existing active run",
                    {"lease_expires_at": _iso(lease_expires)},
                )
                return self._get_run(conn, latest["id"])

            attempt = int(latest["attempt"] or 0) + 1 if latest else 1
            run_id = f"wrun-{uuid.uuid4().hex[:16]}"
            run_correlation_id = correlation_id or f"work-{uuid.uuid4().hex[:16]}"
            conn.execute(
                """
                INSERT INTO work_runs
                (id, dispatch_id, mission_id, mission_run_id,
                 project_id, task_id, development_point_id,
                 agent_id, executor, status, attempt, idempotency_key,
                 lease_owner, lease_expires_at, correlation_id, workspace,
                 input_context, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'claimed', ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    dispatch_id,
                    mission_id or None,
                    mission_run_id or None,
                    project_id or None,
                    task_id or None,
                    development_point_id or None,
                    owner,
                    executor,
                    attempt,
                    key,
                    owner,
                    _iso(lease_expires),
                    run_correlation_id,
                    workspace or None,
                    _json(input_context or {}),
                    _iso(now),
                    _iso(now),
                ),
            )
            self._insert_event(
                conn,
                run_id,
                "claimed",
                "ready",
                "claimed",
                owner,
                "Runner claimed the delivery queue item",
                {"dispatch_id": dispatch_id, "attempt": attempt},
            )
            self._sync_task_status(conn, task_id, "claimed", _iso(now))
            return self._get_run(conn, run_id)

    def claim_at_most_once(
        self,
        *,
        dispatch_id: str,
        idempotency_key: str,
        request_binding: Mapping[str, Any],
        agent_id: str,
        executor: str,
        mission_id: str = "",
        mission_run_id: str = "",
        correlation_id: str = "",
        project_id: str = "",
        task_id: str = "",
        development_point_id: str = "",
        workspace: str = "",
        input_context: Optional[dict[str, Any]] = None,
        lease_seconds: int = 900,
        _connection=None,
    ) -> tuple[dict[str, Any], bool]:
        """Create one durable execution attempt or replay its original record.

        Unlike :meth:`claim`, this method never renews, reclaims, or retries an
        existing key. It is intended for operations whose effects cannot be
        safely repeated after an ambiguous timeout or worker loss.
        """

        dispatch = str(dispatch_id or "").strip()
        key = str(idempotency_key or "").strip()
        owner = str(agent_id or "").strip()
        executor_name = str(executor or "").strip()
        if not dispatch:
            raise WorkRunError("dispatch_id is required")
        if not key:
            raise WorkRunError("idempotency_key is required")
        if not owner:
            raise WorkRunError("agent_id is required")
        if not executor_name:
            raise WorkRunError("executor is required")
        if not isinstance(request_binding, Mapping):
            raise WorkRunError("request_binding must be a JSON object")
        if input_context is not None and not isinstance(input_context, dict):
            raise WorkRunError("input_context must be a JSON object")

        context = dict(input_context or {})
        if AT_MOST_ONCE_CONTEXT_KEY in context:
            raise WorkRunError(
                f"input_context key {AT_MOST_ONCE_CONTEXT_KEY!r} is reserved"
            )
        binding_payload = {
            "dispatch_id": dispatch,
            "executor": executor_name,
            "request": dict(request_binding),
        }
        binding_hash = hashlib.sha256(
            _canonical_json(binding_payload).encode("utf-8")
        ).hexdigest()
        context[AT_MOST_ONCE_CONTEXT_KEY] = {
            "schema_version": AT_MOST_ONCE_SCHEMA_VERSION,
            "binding_sha256": binding_hash,
        }
        context_json = _canonical_json(context)
        now = _now()
        lease_expires = now + timedelta(seconds=max(lease_seconds, 30))

        # Internal composition seam: the caller owns commit/rollback when supplied.
        with nullcontext(_connection) if _connection is not None else self.connect(immediate=True) as conn:
            self.repository.lock_key(conn, f"work-run:{key}")
            existing = conn.execute(
                """
                SELECT * FROM work_runs
                WHERE idempotency_key=?
                ORDER BY attempt DESC LIMIT 1
                """,
                (key,),
            ).fetchone()
            if existing:
                if str(existing["dispatch_id"] or "") != dispatch:
                    raise WorkRunIdempotencyConflict(
                        "idempotency key is bound to a different dispatch_id"
                    )
                if str(existing["executor"] or "") != executor_name:
                    raise WorkRunIdempotencyConflict(
                        "idempotency key is bound to a different executor"
                    )
                stored_context = _loads(existing["input_context"], {})
                marker = (
                    stored_context.get(AT_MOST_ONCE_CONTEXT_KEY)
                    if isinstance(stored_context, dict)
                    else None
                )
                if not isinstance(marker, dict):
                    raise WorkRunIdempotencyConflict(
                        "existing work run has no at-most-once binding marker"
                    )
                if marker.get("schema_version") != AT_MOST_ONCE_SCHEMA_VERSION:
                    raise WorkRunIdempotencyConflict(
                        "existing work run has an incompatible binding marker"
                    )
                if marker.get("binding_sha256") != binding_hash:
                    raise WorkRunIdempotencyConflict(
                        "idempotency key is bound to a different request binding"
                    )
                if int(existing["attempt"] or 0) != 1:
                    raise WorkRunIdempotencyConflict(
                        "at-most-once work run has unexpected retry attempts"
                    )
                return self._serialize_run(conn, existing), False

            run_id = f"wrun-{uuid.uuid4().hex[:16]}"
            run_correlation_id = correlation_id or f"work-{uuid.uuid4().hex[:16]}"
            conn.execute(
                """
                INSERT INTO work_runs
                (id, dispatch_id, mission_id, mission_run_id,
                 project_id, task_id, development_point_id,
                 agent_id, executor, status, attempt, idempotency_key,
                 lease_owner, lease_expires_at, correlation_id, workspace,
                 input_context, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'claimed', 1, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    dispatch,
                    mission_id or None,
                    mission_run_id or None,
                    project_id or None,
                    task_id or None,
                    development_point_id or None,
                    owner,
                    executor_name,
                    key,
                    owner,
                    _iso(lease_expires),
                    run_correlation_id,
                    workspace or None,
                    context_json,
                    _iso(now),
                    _iso(now),
                ),
            )
            self._insert_event(
                conn,
                run_id,
                "claimed",
                "ready",
                "claimed",
                owner,
                "Runner claimed an at-most-once operation",
                {
                    "dispatch_id": dispatch,
                    "attempt": 1,
                    "execution_semantics": "at_most_once",
                    "binding_sha256": binding_hash,
                },
            )
            self._sync_task_status(conn, task_id, "claimed", _iso(now))
            return self._get_run(conn, run_id), True

    def bind_execution_context_once(self, run_id: str, binding: dict, *, actor: str) -> dict:
        """Pin the winning producer's execution context before an enrolled run starts."""
        if not isinstance(binding, dict):
            raise WorkRunError('execution context must be a binding object')
        with self.connect(immediate=True) as conn:
            row = conn.execute('SELECT * FROM work_runs WHERE id=?', (run_id,)).fetchone()
            if not row:
                raise WorkRunNotFound(run_id)
            body = _loads(row['input_context'], {})
            if (row['status'] != 'claimed' or row['lease_owner'] != actor or
                not row['lease_expires_at'] or self._parse_iso(row['lease_expires_at']) <= _now() or
                AT_MOST_ONCE_CONTEXT_KEY not in body):
                raise WorkRunLeaseConflict('only the reserved producer may bind execution context')
            step = body.get('step') or {}
            if (binding.get('mission_id') != row['mission_id'] or binding.get('step_id') != step.get('id') or
                int(binding.get('plan_version') or 0) != int(body.get('plan_version') or 0) or
                binding.get('agent_id') != row['agent_id'] or binding.get('purpose') != 'execution' or
                not binding.get('context_pack_id')):
                raise WorkRunIdempotencyConflict('execution context does not belong to the reserved step')
            prior = body.get('context_binding')
            if prior:
                if prior != binding:
                    raise WorkRunIdempotencyConflict('execution context was already frozen')
                return self._get_run(conn, run_id)
            body['context_binding'] = binding
            body['step'] = {**step, 'work_run_id': run_id}
            cursor = conn.execute(
                "UPDATE work_runs SET input_context=?, updated_at=? WHERE id=? AND status='claimed' AND input_context=?",
                (_canonical_json(body), _iso(), run_id, row['input_context']))
            if cursor.rowcount != 1:
                raise WorkRunLeaseConflict('execution context binding lost a concurrent race')
            self._insert_event(conn, run_id, 'execution_context_bound', 'claimed', 'claimed', actor,
                               'Pinned the reserved execution context', {'binding_id': binding['id'],
                               'context_pack_id': binding['context_pack_id']})
            return self._get_run(conn, run_id)

    def transition(
        self,
        run_id: str,
        status: str,
        *,
        actor: str = "runner",
        detail: str = "",
        prompt_path: str | None = None,
        workspace: str | None = None,
        result_summary: str | None = None,
        failure_code: str | None = None,
        failure_detail: str | None = None,
        execution_result: Optional[dict[str, Any]] = None,
        metrics: Optional[dict[str, Any]] = None,
        lease_seconds: int = 900,
        _connection=None,
        _step_fence: str = "",
    ) -> dict[str, Any]:
        next_status = normalize_work_status(status)
        now = _now()
        with nullcontext(_connection) if _connection is not None else self.connect(immediate=True) as conn:
            current = conn.execute("SELECT * FROM work_runs WHERE id=?", (run_id,)).fetchone()
            if not current:
                raise WorkRunNotFound(run_id)
            fence = _loads(current["input_context"], {}).get("_cluster_step_fence")
            if fence and (_connection is None or _step_fence != fence.get("lease_sha256")):
                raise WorkRunLeaseConflict("cluster step requires a fenced transaction")
            previous = normalize_work_status(current["status"])
            if next_status != previous and next_status not in ALLOWED_TRANSITIONS[previous]:
                raise InvalidWorkTransition(f"invalid work transition: {previous} -> {next_status}")

            values: dict[str, Any] = {
                "status": next_status,
                "updated_at": _iso(now),
            }
            if next_status == "running":
                values["started_at"] = current["started_at"] or _iso(now)
            if next_status in ACTIVE_STATUSES:
                values["lease_expires_at"] = _iso(now + timedelta(seconds=max(lease_seconds, 30)))
            # Knowledge compilation has finished; the next actor is a human
            # reviewer, not an executor that should keep renewing a lease.
            review_summary = result_summary if result_summary is not None else current["result_summary"]
            if (next_status == "review" and current["executor"] == "knowledge-extractive-v1"
                    and str(review_summary or "").startswith("knowledge:awaiting_review:")):
                values["lease_expires_at"] = None
            if next_status in ENDED_STATUSES:
                values["ended_at"] = _iso(now)
                values["lease_expires_at"] = None
            optional = {
                "prompt_path": prompt_path,
                "workspace": workspace,
                "result_summary": result_summary,
                "failure_code": failure_code,
                "failure_detail": failure_detail,
                "execution_result": _json(execution_result) if execution_result is not None else None,
                "metrics": _json(metrics) if metrics is not None else None,
            }
            values.update({key: value for key, value in optional.items() if value is not None})
            assignments = ", ".join(f"{key}=?" for key in values)
            conn.execute(
                f"UPDATE work_runs SET {assignments} WHERE id=?",
                (*values.values(), run_id),
            )
            self._insert_event(
                conn,
                run_id,
                "status_changed" if previous != next_status else "status_refreshed",
                previous,
                next_status,
                actor,
                detail,
                {"failure_code": failure_code} if failure_code else {},
            )
            self._sync_task_status(conn, current["task_id"], next_status, _iso(now), result_summary)
            return self._get_run(conn, run_id)

    def heartbeat(self, run_id: str, *, actor: str, lease_seconds: int = 900) -> dict[str, Any]:
        now = _now()
        with self.connect(immediate=True) as conn:
            current = conn.execute("SELECT * FROM work_runs WHERE id=?", (run_id,)).fetchone()
            if not current:
                raise WorkRunNotFound(run_id)
            if _loads(current["input_context"], {}).get("_cluster_step_fence"):
                raise WorkRunLeaseConflict("cluster step lease belongs to Command Center")
            if current["status"] not in ACTIVE_STATUSES:
                raise WorkRunLeaseConflict(f"run {run_id} is not active")
            if current["lease_owner"] not in {None, "", actor}:
                raise WorkRunLeaseConflict(f"run {run_id} is leased by {current['lease_owner']}")
            expires = now + timedelta(seconds=max(lease_seconds, 30))
            conn.execute(
                "UPDATE work_runs SET lease_owner=?, lease_expires_at=?, updated_at=? WHERE id=?",
                (actor, _iso(expires), _iso(now), run_id),
            )
            return self._get_run(conn, run_id)

    def add_artifact(
        self,
        run_id: str,
        *,
        artifact_type: str,
        title: str,
        uri: str = "",
        checksum: str = "",
        metadata: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        with self.connect(immediate=True) as conn:
            run = conn.execute("SELECT * FROM work_runs WHERE id=?", (run_id,)).fetchone()
            if not run:
                raise WorkRunNotFound(run_id)
            if _loads(run["input_context"], {}).get("_cluster_step_fence"):
                raise WorkRunLeaseConflict("cluster artifacts belong to canonical step completion")
            artifact_id = f"wart-{uuid.uuid4().hex[:16]}"
            created_at = _iso()
            conn.execute(
                """
                INSERT INTO work_artifacts
                (id, run_id, project_id, task_id, artifact_type, title, uri, checksum, metadata, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    artifact_id,
                    run_id,
                    run["project_id"],
                    run["task_id"],
                    artifact_type,
                    title,
                    uri or None,
                    checksum or None,
                    _json(metadata or {}),
                    created_at,
                ),
            )
            self._insert_event(
                conn,
                run_id,
                "artifact_added",
                run["status"],
                run["status"],
                "runner",
                title,
                {"artifact_id": artifact_id, "artifact_type": artifact_type},
            )
            return {
                "id": artifact_id,
                "run_id": run_id,
                "artifact_type": artifact_type,
                "title": title,
                "uri": uri,
                "checksum": checksum,
                "metadata": metadata or {},
                "created_at": created_at,
            }

    def get(self, run_id: str) -> dict[str, Any]:
        with self.connect() as conn:
            return self._get_run(conn, run_id)

    def latest_for_dispatch(self, dispatch_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM work_runs WHERE dispatch_id=? ORDER BY attempt DESC LIMIT 1",
                (dispatch_id,),
            ).fetchone()
            return self._serialize_run(conn, row) if row else None

    def list(
        self,
        *,
        project_id: str = "",
        task_id: str = "",
        status: str = "",
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if project_id:
            clauses.append("project_id=?")
            params.append(project_id)
        if task_id:
            clauses.append("task_id=?")
            params.append(task_id)
        if status:
            clauses.append("status=?")
            params.append(normalize_work_status(status))
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(max(1, min(int(limit), 500)))
        with self.connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM work_runs {where} ORDER BY created_at DESC LIMIT ?",
                params,
            ).fetchall()
            return [self._serialize_run(conn, row) for row in rows]

    def summary(self, *, limit: int = 200) -> dict[str, Any]:
        runs = self.list(limit=limit)
        counts = {status: 0 for status in CANONICAL_WORK_STATUSES}
        with self.connect() as conn:
            for row in conn.execute("SELECT status, COUNT(*) AS count FROM work_runs GROUP BY status"):
                counts[row["status"]] = int(row["count"])
        return {
            "runs": runs,
            "total": sum(counts.values()),
            "counts": counts,
            "source": f"{self.repository.backend}:work_runs",
            "updated_at": _iso(),
        }

    def operational_metrics(self) -> dict[str, Any]:
        now = _iso()
        human_wait = "(status='review' AND executor='knowledge-extractive-v1' AND substr(COALESCE(result_summary, ''), 1, 26) = 'knowledge:awaiting_review:')"
        with self.connect() as conn:
            row = conn.execute(
                f"""
                SELECT
                    COUNT(*) AS total,
                    SUM(CASE WHEN status IN ('claimed', 'running', 'review', 'verifying')
                                  AND NOT {human_wait}
                              THEN 1 ELSE 0 END) AS active,
                    SUM(CASE WHEN {human_wait} THEN 1 ELSE 0 END) AS waiting_for_review,
                    SUM(CASE WHEN status IN ('claimed', 'running', 'review', 'verifying')
                                  AND NOT {human_wait}
                                  AND lease_expires_at IS NOT NULL
                                  AND lease_expires_at <= ?
                              THEN 1 ELSE 0 END) AS expired_active_leases,
                    SUM(CASE WHEN attempt > 1 THEN 1 ELSE 0 END) AS retry_attempts,
                    SUM(CASE WHEN status = 'failed' THEN 1 ELSE 0 END) AS failed
                FROM work_runs
                """,
                (now,),
            ).fetchone()
            event_row = conn.execute(
                """
                SELECT
                    SUM(CASE WHEN event_type='lease_reclaimed' THEN 1 ELSE 0 END)
                        AS lease_reclaims,
                    SUM(CASE WHEN event_type='status_changed' AND to_status='completed'
                             THEN 1 ELSE 0 END) AS completed_transitions
                FROM work_run_events
                """
            ).fetchone()
        return {
            "backend": self.repository.backend,
            "total": int(row["total"] or 0),
            "active": int(row["active"] or 0),
            "waiting_for_review": int(row["waiting_for_review"] or 0),
            "expired_active_leases": int(row["expired_active_leases"] or 0),
            "retry_attempts": int(row["retry_attempts"] or 0),
            "failed": int(row["failed"] or 0),
            "lease_reclaims": int(event_row["lease_reclaims"] or 0),
            "completed_transitions": int(event_row["completed_transitions"] or 0),
            "storage_runtime": self.repository.runtime_metrics(),
            "observed_at": now,
        }

    def _get_run(self, conn: Any, run_id: str) -> dict[str, Any]:
        row = conn.execute("SELECT * FROM work_runs WHERE id=?", (run_id,)).fetchone()
        if not row:
            raise WorkRunNotFound(run_id)
        return self._serialize_run(conn, row)

    def _serialize_run(self, conn: Any, row: Any) -> dict[str, Any]:
        data = dict(row)
        data["input_context"] = _loads(data.get("input_context"), {})
        data["execution_result"] = _loads(data.get("execution_result"), {})
        data["metrics"] = _loads(data.get("metrics"), {})
        data["events"] = [
            {
                **dict(event),
                "metadata": _loads(event["metadata"], {}),
            }
            for event in conn.execute(
                "SELECT * FROM work_run_events WHERE run_id=? ORDER BY created_at, id",
                (row["id"],),
            ).fetchall()
        ]
        data["artifacts"] = [
            {
                **dict(artifact),
                "metadata": _loads(artifact["metadata"], {}),
            }
            for artifact in conn.execute(
                "SELECT * FROM work_artifacts WHERE run_id=? ORDER BY created_at, id",
                (row["id"],),
            ).fetchall()
        ]
        return data

    def _insert_event(
        self,
        conn: Any,
        run_id: str,
        event_type: str,
        from_status: str,
        to_status: str,
        actor: str,
        detail: str,
        metadata: dict[str, Any],
    ) -> None:
        conn.execute(
            """
            INSERT INTO work_run_events
            (id, run_id, event_type, from_status, to_status, actor, detail, metadata, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                f"wrev-{uuid.uuid4().hex[:16]}",
                run_id,
                event_type,
                from_status,
                to_status,
                actor,
                detail[:1000],
                _json(metadata),
                _iso(),
            ),
        )

    def _sync_task_status(
        self,
        conn: Any,
        task_id: str | None,
        status: str,
        updated_at: str,
        result_summary: str | None = None,
    ) -> None:
        if not task_id:
            return
        if not self.repository.table_exists(conn, "project_tasks"):
            return
        columns = self.repository.table_columns(conn, "project_tasks")
        if not {"id", "status", "updated_at"}.issubset(columns):
            return
        exists = conn.execute("SELECT 1 FROM project_tasks WHERE id=?", (task_id,)).fetchone()
        if not exists:
            return
        if result_summary is None or "result_summary" not in columns:
            conn.execute(
                "UPDATE project_tasks SET status=?, updated_at=? WHERE id=?",
                (status, updated_at, task_id),
            )
        else:
            conn.execute(
                "UPDATE project_tasks SET status=?, result_summary=?, updated_at=? WHERE id=?",
                (status, result_summary, updated_at, task_id),
            )

    @staticmethod
    def _parse_iso(value: str | None) -> datetime | None:
        if not value:
            return None
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
        except ValueError:
            return None


work_run_service = WorkRunService()
