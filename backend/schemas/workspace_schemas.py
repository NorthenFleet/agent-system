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
