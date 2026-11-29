"""本地 AI 工作台 — 工作区与只读文件浏览 API。

P0 范围：工作区 CRUD、目录树、文件只读预览。写操作、会话与终端在后续阶段接入。
"""
from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy.orm import Session

from database import get_db
from schemas.workspace_schemas import (
    FileContentResponse,
    FileTreeResponse,
    WorkspaceCreateRequest,
    WorkspaceResponse,
)
from services.auth_service import get_current_user
from services.workspace_errors import WorkspaceError
from services.workspace_file_service import list_directory, read_text_file
from services.workspace_service import WorkspaceService

router = APIRouter(
    prefix="/api/v1/workspace",
    tags=["workspace"],
    dependencies=[Depends(get_current_user)],
    responses={
        401: {"description": "未登录或 Token 无效"},
        403: {"description": "路径不在允许范围"},
        404: {"description": "工作区或文件不存在"},
    },
)


def _fail(exc: WorkspaceError) -> None:
    raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


def _workspace_root(service: WorkspaceService, workspace_id: int) -> Path:
    workspace = service.get_workspace(workspace_id)
    return Path(workspace.root_path)


@router.get("/workspaces", response_model=list[WorkspaceResponse])
def list_workspaces(db: Session = Depends(get_db)):
    return WorkspaceService(db).list_workspaces()


@router.post("/workspaces", response_model=WorkspaceResponse, status_code=201)
def create_workspace(payload: WorkspaceCreateRequest, db: Session = Depends(get_db)):
    try:
        return WorkspaceService(db).create_workspace(payload.name, payload.root_path)
    except WorkspaceError as exc:
        _fail(exc)


@router.delete("/workspaces/{workspace_id}", status_code=204)
def delete_workspace(workspace_id: int, db: Session = Depends(get_db)):
    try:
        WorkspaceService(db).delete_workspace(workspace_id)
    except WorkspaceError as exc:
        _fail(exc)
    return Response(status_code=204)


@router.get("/workspaces/{workspace_id}/tree", response_model=FileTreeResponse)
def get_workspace_tree(
    workspace_id: int,
    path: str = Query("", description="相对工作区根目录的目录路径"),
    db: Session = Depends(get_db),
):
    service = WorkspaceService(db)
    try:
        root = _workspace_root(service, workspace_id)
        if not path.strip():
            service.touch_workspace(workspace_id)
        return list_directory(root, path)
    except WorkspaceError as exc:
        _fail(exc)


@router.get("/workspaces/{workspace_id}/file", response_model=FileContentResponse)
def get_workspace_file(
    workspace_id: int,
    path: str = Query(..., min_length=1, description="相对工作区根目录的文件路径"),
    db: Session = Depends(get_db),
):
    service = WorkspaceService(db)
    try:
        root = _workspace_root(service, workspace_id)
        return read_text_file(root, path)
    except WorkspaceError as exc:
        _fail(exc)
