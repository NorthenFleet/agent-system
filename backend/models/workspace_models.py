"""本地 AI 工作台 ORM 模型。

P0：workspaces。
P1：sessions / task_runs / workspace_messages / workspace_run_events。
P2：artifacts 与快照相关字段随后续阶段补充。
"""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)

from database import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


class Workspace(Base):
    """一个可被工作台读写的本地目录。"""

    __tablename__ = "workspaces"

    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(120), nullable=False)
    root_path = Column(String(1024), nullable=False, unique=True, index=True)
    is_git = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime, nullable=False, default=_utcnow)
    last_opened_at = Column(DateTime, nullable=True, index=True)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "root_path": self.root_path,
            "is_git": bool(self.is_git),
            "created_at": _iso(self.created_at),
            "last_opened_at": _iso(self.last_opened_at),
        }


class WorkspaceSession(Base):
    """工作区内的一个会话；一个会话可包含多次任务执行。"""

    __tablename__ = "sessions"
    __table_args__ = (Index("ix_sessions_workspace_updated", "workspace_id", "updated_at"),)

    id = Column(String(32), primary_key=True)
    workspace_id = Column(Integer, ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False, index=True)
    title = Column(String(200), nullable=False, default="新会话")
    status = Column(String(20), nullable=False, default="active")  # active | archived
    created_at = Column(DateTime, nullable=False, default=_utcnow)
    updated_at = Column(DateTime, nullable=False, default=_utcnow)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "workspace_id": self.workspace_id,
            "title": self.title,
            "status": self.status,
            "created_at": _iso(self.created_at),
            "updated_at": _iso(self.updated_at),
        }


class WorkspaceTaskRun(Base):
    """一次任务执行。"""

    __tablename__ = "task_runs"
    __table_args__ = (Index("ix_task_runs_session_started", "session_id", "started_at"),)

    id = Column(String(32), primary_key=True)
    session_id = Column(String(32), ForeignKey("sessions.id", ondelete="CASCADE"), nullable=False, index=True)
    goal = Column(Text, nullable=False)
    status = Column(String(20), nullable=False, default="pending", index=True)
    snapshot_ref = Column(String(255), nullable=True)
    started_at = Column(DateTime, nullable=True)
    finished_at = Column(DateTime, nullable=True)
    error = Column(Text, nullable=True)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "session_id": self.session_id,
            "goal": self.goal,
            "status": self.status,
            "snapshot_ref": self.snapshot_ref,
            "started_at": _iso(self.started_at),
            "finished_at": _iso(self.finished_at),
            "error": self.error,
        }


class WorkspaceMessage(Base):
    """会话消息（用户目标与助手回复）。"""

    __tablename__ = "workspace_messages"
    __table_args__ = (Index("ix_workspace_messages_session", "session_id", "id"),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    session_id = Column(String(32), ForeignKey("sessions.id", ondelete="CASCADE"), nullable=False)
    run_id = Column(String(32), nullable=True)
    role = Column(String(20), nullable=False)  # user | assistant | system
    content = Column(Text, nullable=False, default="")
    created_at = Column(DateTime, nullable=False, default=_utcnow)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "session_id": self.session_id,
            "run_id": self.run_id,
            "role": self.role,
            "content": self.content,
            "created_at": _iso(self.created_at),
        }


class WorkspaceRunEvent(Base):
    """任务执行步骤流事件，供 SSE 推送与断线重连补齐。"""

    __tablename__ = "workspace_run_events"
    __table_args__ = (
        UniqueConstraint("run_id", "seq", name="uq_workspace_run_events_seq"),
        Index("ix_workspace_run_events_run_seq", "run_id", "seq"),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    run_id = Column(String(32), ForeignKey("task_runs.id", ondelete="CASCADE"), nullable=False)
    seq = Column(Integer, nullable=False)
    event_type = Column(String(40), nullable=False)
    payload = Column(Text, nullable=False, default="{}")
    created_at = Column(DateTime, nullable=False, default=_utcnow)
