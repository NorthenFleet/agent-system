"""工作区文件服务 — 路径闸门、目录树、只读文件访问。

安全约定：所有相对路径都必须落在工作区根目录内。任何解析后逃逸根目录的
访问（``..``、绝对路径、指向外部的符号链接）一律拒绝。
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path

from services.workspace_errors import (
    WorkspaceBinaryFileError,
    WorkspaceFileTooLargeError,
    WorkspaceNotFoundError,
    WorkspacePathError,
)

# 目录树里不展示的内容（快照目录与体积巨大的第三方目录）
IGNORED_ENTRIES = {".wbsnap", ".git", "node_modules"}

MAX_TREE_ENTRIES = 500
MAX_FILE_BYTES = 1024 * 1024
_BINARY_PROBE_BYTES = 8192
_WINDOWS_DRIVE = re.compile(r"^[A-Za-z]:")


def resolve_workspace_root(root_path: str) -> Path:
    """校验并返回规范化后的工作区根目录。"""
    return Path(root_path).expanduser().resolve()


def _clean_relative(rel_path: str | None) -> str:
    raw = (rel_path or "").strip().replace("\\", "/")
    if not raw:
        return ""
    if raw.startswith("/") or _WINDOWS_DRIVE.match(raw):
        raise WorkspacePathError("不允许使用绝对路径")
    parts = [part for part in raw.split("/") if part not in ("", ".")]
    if any(part == ".." for part in parts):
        raise WorkspacePathError("路径不在允许范围内")
    return "/".join(parts)


def resolve_in_workspace(root: Path, rel_path: str | None) -> Path:
    """把相对路径解析为工作区内的绝对路径，越界即拒绝。"""
    cleaned = _clean_relative(rel_path)
    resolved_root = root.resolve()
    candidate = resolved_root if not cleaned else resolved_root / cleaned
    try:
        resolved = candidate.resolve()
    except OSError as exc:  # pragma: no cover - 文件系统异常极少出现
        raise WorkspacePathError(f"无法解析路径：{exc}") from exc
    if resolved != resolved_root and not resolved.is_relative_to(resolved_root):
        raise WorkspacePathError("路径不在允许范围内")
    return resolved


def _entry_payload(root: Path, child: Path, resolved_child: Path) -> dict | None:
    try:
        stat = resolved_child.stat()
    except OSError:
        return None
    is_dir = resolved_child.is_dir()
    return {
        "name": child.name,
        "path": child.relative_to(root).as_posix(),
        "is_dir": is_dir,
        "size": None if is_dir else stat.st_size,
        "mtime": datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).isoformat(),
    }


def list_directory(root: Path, rel_path: str | None = None) -> dict:
    """列出指定目录的一级子项，供前端惰性展开目录树。"""
    target = resolve_in_workspace(root, rel_path)
    if not target.exists():
        raise WorkspaceNotFoundError("目录不存在")
    if not target.is_dir():
        raise WorkspaceNotFoundError("目标不是目录")

    root_resolved = root.resolve()
    entries: list[dict] = []
    for child in target.iterdir():
        if child.name in IGNORED_ENTRIES:
            continue
        try:
            resolved_child = resolve_in_workspace(root_resolved, child.relative_to(root_resolved).as_posix())
        except WorkspacePathError:
            # 指向工作区外部的符号链接不展示，避免泄漏外部路径
            continue
        payload = _entry_payload(root_resolved, child, resolved_child)
        if payload is not None:
            entries.append(payload)

    entries.sort(key=lambda item: (not item["is_dir"], item["name"].lower()))
    truncated = len(entries) > MAX_TREE_ENTRIES
    return {
        "path": _clean_relative(rel_path),
        "entries": entries[:MAX_TREE_ENTRIES],
        "truncated": truncated,
    }


def read_text_file(root: Path, rel_path: str | None) -> dict:
    """读取工作区内的文本文件（上限 1MB，二进制拒绝）。"""
    if not (rel_path or "").strip():
        raise WorkspaceNotFoundError("缺少文件路径")
    target = resolve_in_workspace(root, rel_path)
    if not target.exists():
        raise WorkspaceNotFoundError("文件不存在")
    if not target.is_file():
        raise WorkspaceNotFoundError("目标不是文件")

    stat = target.stat()
    if stat.st_size > MAX_FILE_BYTES:
        raise WorkspaceFileTooLargeError("文件超过 1MB 上限，请改用下载方式查看")

    data = target.read_bytes()
    if b"\x00" in data[:_BINARY_PROBE_BYTES]:
        raise WorkspaceBinaryFileError("二进制文件无法在编辑器中打开")

    encoding = "utf-8"
    try:
        content = data.decode("utf-8")
    except UnicodeDecodeError:
        try:
            content = data.decode("gbk")
            encoding = "gbk"
        except UnicodeDecodeError as exc:
            raise WorkspaceBinaryFileError("无法识别的文本编码") from exc

    return {
        "path": _clean_relative(rel_path),
        "name": target.name,
        "ext": target.suffix.lstrip("."),
        "size": stat.st_size,
        "mtime": datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).isoformat(),
        "encoding": encoding,
        "content": content,
    }
