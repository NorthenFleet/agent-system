"""工作区 Repository。"""
from __future__ import annotations

from sqlalchemy import desc

from models.workspace_models import Workspace
from repositories.base import BaseRepository


class WorkspaceRepository(BaseRepository):
    def __init__(self):
        super().__init__(Workspace)

    def list_ordered(self, db) -> list[Workspace]:
        """按最近打开时间倒序；从未打开的按创建顺序靠后。"""
        return (
            db.query(Workspace)
            .order_by(desc(Workspace.last_opened_at), desc(Workspace.id))
            .all()
        )

    def get_by_root_path(self, db, root_path: str) -> Workspace | None:
        return db.query(Workspace).filter(Workspace.root_path == root_path).first()
