"""Worker registry for the command-center package."""

from __future__ import annotations

import os
from datetime import timedelta
from typing import Any

from services.command_center.common import (
    _iso,
    _json,
    _loads,
    _now,
)


class WorkerRegistryMixin:
    def register_worker(
        self,
        worker_id: str,
        *,
        role: str = "orchestrator",
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        now = _iso()
        with self.connect(immediate=True) as conn:
            conn.execute(
                """
                INSERT INTO command_center_workers
                (id, role, state, started_at, last_seen_at, stopped_at, metadata_json)
                VALUES (?, ?, 'running', ?, ?, NULL, ?)
                ON CONFLICT(id) DO UPDATE SET
                    role=excluded.role,
                    state='running',
                    started_at=excluded.started_at,
                    last_seen_at=excluded.last_seen_at,
                    stopped_at=NULL,
                    metadata_json=excluded.metadata_json
                """,
                (worker_id, role, now, now, _json(metadata or {})),
            )
        return {"id": worker_id, "role": role, "state": "running", "last_seen_at": now}

    def heartbeat_worker(self, worker_id: str) -> bool:
        now = _iso()
        with self.connect(immediate=True) as conn:
            cursor = conn.execute(
                """
                UPDATE command_center_workers
                SET state='running', last_seen_at=?, stopped_at=NULL
                WHERE id=?
                """,
                (now, worker_id),
            )
            return int(cursor.rowcount or 0) == 1

    def stop_worker(self, worker_id: str) -> bool:
        now = _iso()
        with self.connect(immediate=True) as conn:
            cursor = conn.execute(
                """
                UPDATE command_center_workers
                SET state='stopped', last_seen_at=?, stopped_at=?
                WHERE id=?
                """,
                (now, now, worker_id),
            )
            return int(cursor.rowcount or 0) == 1

    def worker_runtime_status(
        self,
        *,
        required_workers: int | None = None,
        stale_after_seconds: int | None = None,
    ) -> dict[str, Any]:
        required = max(
            1,
            int(
                required_workers
                if required_workers is not None
                else os.getenv("COMMAND_CENTER_REQUIRED_WORKERS", "1")
            ),
        )
        stale_after = max(
            5,
            int(
                stale_after_seconds
                if stale_after_seconds is not None
                else os.getenv("COMMAND_CENTER_WORKER_STALE_SECONDS", "20")
            ),
        )
        cutoff = _iso(_now() - timedelta(seconds=stale_after))
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT id, role, state, started_at, last_seen_at, stopped_at, metadata_json
                FROM command_center_workers
                ORDER BY id
                """
            ).fetchall()
        workers = []
        for row in rows:
            item = dict(row)
            item["metadata"] = _loads(item.pop("metadata_json", "{}"), {})
            item["live"] = bool(
                item.get("state") == "running"
                and str(item.get("last_seen_at") or "") >= cutoff
            )
            workers.append(item)
        live = [item for item in workers if item["live"]]
        stale = [
            item
            for item in workers
            if item.get("state") == "running" and not item["live"]
        ]
        return {
            "status": "ready" if len(live) >= required else "degraded",
            "required": required,
            "live": len(live),
            "stale": len(stale),
            "stale_after_seconds": stale_after,
            "workers": workers,
        }

