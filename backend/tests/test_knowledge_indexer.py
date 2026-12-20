import json
import os

from services.knowledge_indexer import build_index
from services.knowledge_manager import KnowledgeManager


def _write(root, relative, text):
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_build_index_collects_notes_and_relations(tmp_path):
    vault = tmp_path / "vault"
    _write(
        vault,
        "03-概念库-Concepts/上下文检索.md",
        "---\ntype: concept\naliases: [Context Retrieval]\n---\n# 上下文检索\n\n[[任务上下文]]\n",
    )
    _write(vault, "06-项目库-Projects/3021/架构.md", "# 架构设计\n\n- 关联 [[上下文检索]]\n- 链接 [索引](../索引.md)\n")
    _write(vault, "索引.md", "# 索引\n")
    _write(vault, "node_modules/忽略.md", "# 忽略\n")

    index_path = tmp_path / "graph-index.json"
    stats = build_index(str(vault), str(index_path))

    assert index_path.exists()
    payload = json.loads(index_path.read_text(encoding="utf-8"))
    assert stats["notes_indexed"] == 3
    assert "node_modules/忽略.md" not in {entity["id"] for entity in payload["entities"].values()}
    assert payload["stats"]["nodes"] == 4  # 3 篇笔记 + 1 个未链接引用
    assert payload["entities"]["上下文检索"]["type"] == "概念"
    assert payload["entities"]["架构设计"]["type"] == "项目"

    relations = {(item["source"], item["target"]) for item in payload["relations"]}
    assert ("06-项目库-Projects/3021/架构.md", "03-概念库-Concepts/上下文检索.md") in relations
    assert ("06-项目库-Projects/3021/架构.md", "索引.md") in relations
    assert ("03-概念库-Concepts/上下文检索.md", "_unlinked/任务上下文") in relations


def test_build_index_disambiguates_duplicate_titles(tmp_path):
    vault = tmp_path / "vault"
    _write(vault, "04-笔记库-Notes/README.md", "# README\n")
    _write(vault, "05-模型库-Models/README.md", "# README\n")

    payload_path = tmp_path / "graph-index.json"
    build_index(str(vault), str(payload_path))
    payload = json.loads(payload_path.read_text(encoding="utf-8"))

    assert len(payload["entities"]) == 2
    assert {entity["title"] for entity in payload["entities"].values()} == {"README"}
    assert {entity["id"] for entity in payload["entities"].values()} == {
        "04-笔记库-Notes/README.md",
        "05-模型库-Models/README.md",
    }


def test_index_freshness_reports_missing_and_stale(tmp_path):
    vault = tmp_path / "vault"
    _write(vault, "note.md", "# note\n")
    index_path = tmp_path / "graph-index.json"

    manager = KnowledgeManager(vault_path=str(vault), index_path=str(index_path))
    assert manager.index_freshness()["status"] == "missing"

    index_path.write_text(
        json.dumps({"build_time": "2020-01-01T00:00:00", "stats": {}, "entities": {}, "relations": []}),
        encoding="utf-8",
    )
    freshness = manager.index_freshness(force=True)
    assert freshness["status"] == "stale"
    assert freshness["reason"] == "vault_newer_than_index"
    assert freshness["note_count"] == 1


def test_index_freshness_fresh_after_rebuild(tmp_path):
    vault = tmp_path / "vault"
    _write(vault, "note.md", "# note\n")
    index_path = tmp_path / "graph-index.json"
    os.utime(vault / "note.md", (1_600_000_000, 1_600_000_000))

    manager = KnowledgeManager(vault_path=str(vault), index_path=str(index_path))
    build_index(str(vault), str(index_path))

    freshness = manager.index_freshness(force=True)
    assert freshness["status"] == "fresh"
    assert freshness["reason"] is None
    assert freshness["note_count"] == 1
