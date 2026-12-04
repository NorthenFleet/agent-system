"""工作台 API 请求/响应模型。"""
from __future__ import annotations

from pydantic import BaseModel, Field


class WorkspaceCreateRequest(BaseModel):
    name: str = Field(..., description="工作区显示名称")
    root_path: str = Field(..., description="本机目录绝对路径")


class WorkspaceResponse(BaseModel):
    id: int
    name: str
    root_path: str
    is_git: bool
    created_at: str | None = None
    last_opened_at: str | None = None


class FileTreeEntry(BaseModel):
    name: str
    path: str
    is_dir: bool
    size: int | None = None
    mtime: str | None = None


class FileTreeResponse(BaseModel):
    path: str
    entries: list[FileTreeEntry]
    truncated: bool


class FileContentResponse(BaseModel):
    path: str
    name: str
    ext: str
    size: int
    mtime: str | None = None
    encoding: str
    content: str


# ─── 会话与执行（P1） ───

class SessionCreateRequest(BaseModel):
    workspace_id: int = Field(..., description="所属工作区")
    title: str | None = Field(None, description="会话标题，缺省为新会话")


class SessionResponse(BaseModel):
    id: str
    workspace_id: int
    title: str
    status: str
    created_at: str | None = None
    updated_at: str | None = None


class MessageResponse(BaseModel):
    id: int
    session_id: str
    run_id: str | None = None
    role: str
    content: str
    created_at: str | None = None


class RunCreateRequest(BaseModel):
    goal: str = Field(..., min_length=1, description="自然语言目标")


class RunResponse(BaseModel):
    id: str
    session_id: str
    goal: str
    status: str
    snapshot_ref: str | None = None
    started_at: str | None = None
    finished_at: str | None = None
    error: str | None = None

