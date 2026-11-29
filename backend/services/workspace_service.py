"""工作区服务 — 目录注册、列表、切换（最近打开）与删除。"""
from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy.orm import Session

from repositories.workspace_repository import WorkspaceRepository
from services.workspace_errors import (
    WorkspaceConflictError,
    WorkspaceNotFoundError,
    WorkspaceValidationError,
)

MAX_NAME_LENGTH = 120


class WorkspaceService:
    def __init__(self, db: Session):
        self.db = db
        self.repo = WorkspaceRepository()

    def list_workspaces(self) -> list[dict]:
        return [workspace.to_dict() for workspace in self.repo.list_ordered(self.db)]

    def get_workspace(self, workspace_id: int):
        workspace = self.repo.get_by_id(self.db, workspace_id)
        if workspace is None:
            raise WorkspaceNotFoundError("工作区不存在")
        return workspace

    def create_workspace(self, name: str, root_path: str) -> dict:
        display_name = (name or "").strip()
        if not display_name:
            raise WorkspaceValidationError("工作区名称不能为空")
        if len(display_name) > MAX_NAME_LENGTH:
            raise WorkspaceValidationError(f"工作区名称不能超过 {MAX_NAME_LENGTH} 个字符")

        raw_path = (root_path or "").strip()
        if not raw_path:
            raise WorkspaceValidationError("目录路径不能为空")
        candidate = Path(os.path.expanduser(raw_path))
        if not candidate.is_absolute():
            raise WorkspaceValidationError("目录路径必须是绝对路径")
        try:
            resolved = candidate.resolve(strict=True)
        except OSError as exc:
            raise WorkspaceValidationError("目录不存在或无法访问") from exc
        if not resolved.is_dir():
            raise WorkspaceValidationError("目标路径不是目录")

        canonical = str(resolved)
        if self.repo.get_by_root_path(self.db, canonical) is not None:
            raise WorkspaceConflictError("该目录已注册为工作区")

        now = datetime.now(timezone.utc)
        workspace = self.repo.create(self.db, {
            "name": display_name,
            "root_path": canonical,
            "is_git": (resolved / ".git").exists(),
            "created_at": now,
            "last_opened_at": now,
        })
        self.db.commit()
        self.db.refresh(workspace)
        return workspace.to_dict()

    def touch_workspace(self, workspace_id: int) -> None:
        """记录一次打开行为；最近打开时间用于列表排序。"""
        workspace = self.get_workspace(workspace_id)
        workspace.last_opened_at = datetime.now(timezone.utc)
        self.db.commit()

    def delete_workspace(self, workspace_id: int) -> None:
        workspace = self.get_workspace(workspace_id)
        self.db.delete(workspace)
        self.db.commit()
