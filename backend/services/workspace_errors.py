"""工作台领域错误 — 统一携带 HTTP 状态码，供路由层直接映射。"""
from __future__ import annotations


class WorkspaceError(Exception):
    """工作台业务错误基类。"""

    status_code = 400

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


class WorkspaceValidationError(WorkspaceError):
    status_code = 400


class WorkspacePathError(WorkspaceError):
    """路径越界（``..``、绝对路径、符号链接逃逸）。"""

    status_code = 403


class WorkspaceNotFoundError(WorkspaceError):
    status_code = 404


class WorkspaceConflictError(WorkspaceError):
    status_code = 409


class WorkspaceFileTooLargeError(WorkspaceError):
    status_code = 413


class WorkspaceBinaryFileError(WorkspaceError):
    status_code = 415
