"""P0 工作台 API：工作区 CRUD、目录树、只读预览与路径闸门。"""
from __future__ import annotations

import pytest

from models.workspace_models import Workspace  # noqa: F401 - register metadata before create_all

API = "/api/v1/workspace"


def _write_file(root, rel_path: str, content: str):
    target = root / rel_path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    return target


@pytest.fixture
def repo_root(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    _write_file(root, "README.md", "# demo\n")
    _write_file(root, "src/main.py", "print('hi')\n")
    _write_file(root, ".wbsnap/snapshot.txt", "snapshot")
    _write_file(root, "node_modules/pkg/index.js", "module.exports = 1\n")
    (root / ".git").mkdir()
    return root


def _create_workspace(client, headers, root, name="demo"):
    return client.post(
        f"{API}/workspaces",
        json={"name": name, "root_path": str(root)},
        headers=headers,
    )


def test_create_list_and_delete_workspace(test_client, auth_headers, repo_root):
    created = _create_workspace(test_client, auth_headers, repo_root)
    assert created.status_code == 201, created.text
    payload = created.json()
    assert payload["name"] == "demo"
    assert payload["root_path"] == str(repo_root.resolve())
    assert payload["is_git"] is True

    listed = test_client.get(f"{API}/workspaces", headers=auth_headers)
    assert listed.status_code == 200
    assert any(item["id"] == payload["id"] for item in listed.json())

    deleted = test_client.delete(f"{API}/workspaces/{payload['id']}", headers=auth_headers)
    assert deleted.status_code == 204

    after = test_client.get(f"{API}/workspaces", headers=auth_headers).json()
    assert all(item["id"] != payload["id"] for item in after)


def test_create_rejects_duplicate_relative_and_missing_paths(test_client, auth_headers, repo_root, tmp_path):
    first = _create_workspace(test_client, auth_headers, repo_root)
    assert first.status_code == 201

    duplicate = _create_workspace(test_client, auth_headers, repo_root, name="again")
    assert duplicate.status_code == 409

    relative = test_client.post(
        f"{API}/workspaces",
        json={"name": "relative", "root_path": "repo"},
        headers=auth_headers,
    )
    assert relative.status_code == 400

    missing = _create_workspace(test_client, auth_headers, tmp_path / "not-exists", name="missing")
    assert missing.status_code == 400


def test_workspace_requires_auth(test_client):
    assert test_client.get(f"{API}/workspaces").status_code == 401


def test_tree_lists_dirs_first_and_hides_internal_entries(test_client, auth_headers, repo_root):
    workspace_id = _create_workspace(test_client, auth_headers, repo_root).json()["id"]

    response = test_client.get(f"{API}/workspaces/{workspace_id}/tree", headers=auth_headers)
    assert response.status_code == 200
    data = response.json()
    assert data["path"] == ""
    assert data["truncated"] is False
    assert [entry["name"] for entry in data["entries"]] == ["src", "README.md"]
    assert data["entries"][0]["is_dir"] is True

    nested = test_client.get(
        f"{API}/workspaces/{workspace_id}/tree",
        params={"path": "src"},
        headers=auth_headers,
    )
    assert nested.status_code == 200
    assert [entry["path"] for entry in nested.json()["entries"]] == ["src/main.py"]


def test_read_text_file(test_client, auth_headers, repo_root):
    workspace_id = _create_workspace(test_client, auth_headers, repo_root).json()["id"]

    response = test_client.get(
        f"{API}/workspaces/{workspace_id}/file",
        params={"path": "src/main.py"},
        headers=auth_headers,
    )
    assert response.status_code == 200
    data = response.json()
    assert data["content"] == "print('hi')\n"
    assert data["name"] == "main.py"
    assert data["ext"] == "py"
    assert data["encoding"] == "utf-8"


@pytest.mark.parametrize("escape_path", ["../secret.txt", "/etc/passwd"])
def test_path_escape_is_rejected(test_client, auth_headers, repo_root, escape_path):
    workspace_id = _create_workspace(test_client, auth_headers, repo_root).json()["id"]

    response = test_client.get(
        f"{API}/workspaces/{workspace_id}/file",
        params={"path": escape_path},
        headers=auth_headers,
    )
    assert response.status_code == 403


def test_symlink_escape_is_rejected(test_client, auth_headers, repo_root, tmp_path):
    outside = tmp_path / "outside.txt"
    outside.write_text("secret", encoding="utf-8")
    try:
        (repo_root / "leak.txt").symlink_to(outside)
    except OSError:
        pytest.skip("当前文件系统不支持创建符号链接")

    workspace_id = _create_workspace(test_client, auth_headers, repo_root).json()["id"]
    response = test_client.get(
        f"{API}/workspaces/{workspace_id}/file",
        params={"path": "leak.txt"},
        headers=auth_headers,
    )
    assert response.status_code == 403


def test_binary_and_oversized_files_are_rejected(test_client, auth_headers, repo_root):
    (repo_root / "blob.bin").write_bytes(b"\x00\x01\x02")
    (repo_root / "big.txt").write_bytes(b"a" * (1024 * 1024 + 1))

    workspace_id = _create_workspace(test_client, auth_headers, repo_root).json()["id"]

    binary = test_client.get(
        f"{API}/workspaces/{workspace_id}/file",
        params={"path": "blob.bin"},
        headers=auth_headers,
    )
    assert binary.status_code == 415

    oversized = test_client.get(
        f"{API}/workspaces/{workspace_id}/file",
        params={"path": "big.txt"},
        headers=auth_headers,
    )
    assert oversized.status_code == 413
