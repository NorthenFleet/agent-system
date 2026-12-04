"""会话、任务执行、消息与步骤流事件的数据访问。"""
from __future__ import annotations

from sqlalchemy import desc, func

from models.workspace_models import (
    WorkspaceMessage,
    WorkspaceRunEvent,
    WorkspaceSession,
    WorkspaceTaskRun,
)
from repositories.base import BaseRepository


class WorkspaceSessionRepository(BaseRepository):
    def __init__(self):
        super().__init__(WorkspaceSession)

    def list_by_workspace(self, db, workspace_id: int) -> list[WorkspaceSession]:
        return (
            db.query(WorkspaceSession)
            .filter(WorkspaceSession.workspace_id == workspace_id)
            .order_by(desc(WorkspaceSession.updated_at), desc(WorkspaceSession.created_at))
            .all()
        )


class WorkspaceTaskRunRepository(BaseRepository):
    def __init__(self):
        super().__init__(WorkspaceTaskRun)


class WorkspaceMessageRepository(BaseRepository):
    def __init__(self):
        super().__init__(WorkspaceMessage)

    def list_by_session(self, db, session_id: str) -> list[WorkspaceMessage]:
        return (
            db.query(WorkspaceMessage)
            .filter(WorkspaceMessage.session_id == session_id)
            .order_by(WorkspaceMessage.id.asc())
            .all()
        )


class WorkspaceRunEventRepository(BaseRepository):
    def __init__(self):
        super().__init__(WorkspaceRunEvent)

    def max_seq(self, db, run_id: str) -> int:
        value = db.query(func.max(WorkspaceRunEvent.seq)).filter(WorkspaceRunEvent.run_id == run_id).scalar()
        return int(value or 0)

    def list_after(self, db, run_id: str, after_seq: int, limit: int = 200) -> list[WorkspaceRunEvent]:
        return (
            db.query(WorkspaceRunEvent)
            .filter(WorkspaceRunEvent.run_id == run_id, WorkspaceRunEvent.seq > after_seq)
            .order_by(WorkspaceRunEvent.seq.asc())
            .limit(limit)
            .all()
        )
