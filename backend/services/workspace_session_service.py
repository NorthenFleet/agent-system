"""工作台会话服务 — 会话/消息持久化、任务执行编排与步骤流事件落库。"""
from __future__ import annotations

import json
import logging
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy.orm import Session

from database import SessionLocal
from models.workspace_models import (
    WorkspaceMessage,
    WorkspaceRunEvent,
    WorkspaceSession,
    WorkspaceTaskRun,
)
from repositories.workspace_repository import WorkspaceRepository
from repositories.workspace_session_repository import (
    WorkspaceMessageRepository,
    WorkspaceRunEventRepository,
    WorkspaceSessionRepository,
    WorkspaceTaskRunRepository,
)
from services.agent_runtime import get_workspace_runtime
from services.agent_runtime.base import TERMINAL_STATUSES, RunHandle
from services.workspace_errors import WorkspaceNotFoundError, WorkspaceValidationError

logger = logging.getLogger(__name__)

DEFAULT_SESSION_TITLE = "新会话"
WORKSPACE_TOOLS = ["read_file", "write_file", "list_directory", "run_command"]

_active_handles: dict[str, RunHandle] = {}
_handles_lock = threading.Lock()


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class WorkspaceSessionService:
    def __init__(self, db: Session):
        self.db = db
        self.workspaces = WorkspaceRepository()
        self.sessions = WorkspaceSessionRepository()
        self.runs = WorkspaceTaskRunRepository()
        self.messages = WorkspaceMessageRepository()

    # ─── 会话 ───

    def _workspace_or_raise(self, workspace_id: int):
        workspace = self.workspaces.get_by_id(self.db, workspace_id)
        if workspace is None:
            raise WorkspaceNotFoundError("工作区不存在")
        return workspace

    def list_sessions(self, workspace_id: int) -> list[dict]:
        self._workspace_or_raise(workspace_id)
        return [session.to_dict() for session in self.sessions.list_by_workspace(self.db, workspace_id)]

    def create_session(self, workspace_id: int, title: str | None = None) -> dict:
        self._workspace_or_raise(workspace_id)
        now = _utcnow()
        session = WorkspaceSession(
            id=uuid.uuid4().hex,
            workspace_id=workspace_id,
            title=(title or "").strip() or DEFAULT_SESSION_TITLE,
            status="active",
            created_at=now,
            updated_at=now,
        )
        self.db.add(session)
        self.db.commit()
        self.db.refresh(session)
        return session.to_dict()

    def get_session_or_raise(self, session_id: str) -> WorkspaceSession:
        session = self.sessions.get_by_id(self.db, session_id)
        if session is None:
            raise WorkspaceNotFoundError("会话不存在")
        return session

    def list_messages(self, session_id: str) -> list[dict]:
        self.get_session_or_raise(session_id)
        return [message.to_dict() for message in self.messages.list_by_session(self.db, session_id)]

    # ─── 执行 ───

    def create_run(self, session_id: str, goal: str) -> dict:
        cleaned_goal = (goal or "").strip()
        if not cleaned_goal:
            raise WorkspaceValidationError("目标不能为空")

        session = self.get_session_or_raise(session_id)
        workspace = self._workspace_or_raise(session.workspace_id)
        root_path = Path(workspace.root_path)
        if not root_path.is_dir():
            raise WorkspaceValidationError("工作区目录已不存在，无法执行任务")

        now = _utcnow()
        run_id = uuid.uuid4().hex
        run = WorkspaceTaskRun(
            id=run_id,
            session_id=session_id,
            goal=cleaned_goal,
            status="running",
            started_at=now,
        )
        self.db.add(run)
        self.db.add(WorkspaceMessage(
            session_id=session_id,
            run_id=run_id,
            role="user",
            content=cleaned_goal,
            created_at=now,
        ))
        if session.title == DEFAULT_SESSION_TITLE:
            session.title = cleaned_goal[:40]
        session.updated_at = now
        self.db.commit()

        runtime = get_workspace_runtime()
        handle = runtime.run(
            cleaned_goal,
            root_path,
            WORKSPACE_TOOLS,
            lambda event: _record_event(run_id, session_id, event),
        )
        with _handles_lock:
            _active_handles[run_id] = handle

        return run.to_dict()

    def cancel_run(self, run_id: str) -> dict:
        run = self.runs.get_by_id(self.db, run_id)
        if run is None:
            raise WorkspaceNotFoundError("任务执行不存在")
        if run.status in TERMINAL_STATUSES:
            return run.to_dict()

        with _handles_lock:
            handle = _active_handles.get(run_id)
        if handle is not None:
            handle.cancel()
        else:
            run.status = "cancelled"
            run.finished_at = _utcnow()
            self.db.commit()
            self.db.refresh(run)
        return run.to_dict()


def _touch_session(db: Session, session_id: str) -> None:
    session = db.get(WorkspaceSession, session_id)
    if session is not None:
        session.updated_at = _utcnow()


def _record_event(run_id: str, session_id: str, event: dict) -> None:
    """把运行时事件落库；每条事件分配单调递增 seq，支持断线重连补齐。"""
    payload = dict(event or {})
    event_type = str(payload.get("type") or "message")
    terminal = event_type in ("finished", "error")

    try:
        with SessionLocal() as db:
            seq = WorkspaceRunEventRepository().max_seq(db, run_id) + 1
            payload["seq"] = seq
            db.add(WorkspaceRunEvent(
                run_id=run_id,
                seq=seq,
                event_type=event_type,
                payload=json.dumps(payload, ensure_ascii=False),
            ))

            if event_type == "message":
                db.add(WorkspaceMessage(
                    session_id=session_id,
                    run_id=run_id,
                    role=str(payload.get("role") or "assistant"),
                    content=str(payload.get("content") or ""),
                ))
                _touch_session(db, session_id)
            elif terminal:
                run = db.get(WorkspaceTaskRun, run_id)
                if run is not None:
                    if event_type == "finished":
                        status = str(payload.get("status") or "failed")
                        run.status = status if status in TERMINAL_STATUSES else "failed"
                    else:
                        run.status = "failed"
                        run.error = str(payload.get("message") or "")
                    run.finished_at = _utcnow()
                _touch_session(db, session_id)

            db.commit()
    except Exception:  # pragma: no cover - 事件落库失败不应中断运行时
        logger.exception("failed to persist workspace run event run_id=%s", run_id)

    if terminal:
        with _handles_lock:
            _active_handles.pop(run_id, None)


# ─── SSE 读取辅助（独立短事务，避免与执行线程争用同一 Session） ───

def fetch_events_after(run_id: str, after_seq: int, limit: int = 200) -> list[tuple[int, str, str]]:
    with SessionLocal() as db:
        rows = WorkspaceRunEventRepository().list_after(db, run_id, after_seq, limit)
        return [(row.seq, row.event_type, row.payload) for row in rows]


def fetch_run_status(run_id: str) -> str | None:
    with SessionLocal() as db:
        run = db.get(WorkspaceTaskRun, run_id)
        return run.status if run is not None else None
