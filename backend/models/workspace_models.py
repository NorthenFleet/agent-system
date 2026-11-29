"""本地 AI 工作台 ORM 模型。

P0 阶段仅落地 workspaces 表；sessions / task_runs / artifacts 随后续阶段补充。
"""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import Boolean, Column, DateTime, Integer, String

from database import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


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
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "last_opened_at": self.last_opened_at.isoformat() if self.last_opened_at else None,
        }
