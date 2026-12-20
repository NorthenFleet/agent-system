"""构建 Obsidian 笔记库的图谱索引（graph-index.json）。

索引产物 schema 与既有 `14-映射库-Maps/graph-index.json` 保持兼容：
`build_time / stats / entities / relations / top_concepts`，额外写入构建元信息，
供前端与上下文检索直接复用。
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

try:  # 环境已安装 PyYAML 时使用完整解析，否则回退到最小解析
    import yaml
except Exception:  # pragma: no cover - 依赖缺失时的降级路径
    yaml = None


INDEX_VERSION = 1
DEFAULT_VAULT_PATH = "~/工作桌面/knowledge"
DEFAULT_INDEX_RELATIVE_PATH = "14-映射库-Maps/graph-index.json"
MAX_FILE_BYTES = 2 * 1024 * 1024
SKIP_DIR_NAMES = {
    ".agents",
    ".claude",
    ".cursor",
    ".git",
    ".obsidian",
    ".playwright-cli",
    ".smart-env",
    ".smtcmp_json_db",
    ".stfolder",
    ".trash",
    ".trae",
    ".uploads",
    ".vault-meta",
    "__pycache__",
    "backups",
    "node_modules",
    "output",
    "outputs",
    "tmp",
}
SKIP_DIR_PREFIXES = (".venv",)

DIR_TYPE_MAP = {
    "00-Inbox": "笔记",
    "01-资源库-Assets": "文档",
    "02-文献库-Literature": "文献",
    "03-概念库-Concepts": "概念",
    "04-笔记库-Notes": "笔记",
    "05-模型库-Models": "模型",
    "06-项目库-Projects": "项目",
    "07-规范库-Specs": "规范",
    "07-本地知识库-LocalKB": "文档",
    "08-教学库-Teaching": "教学",
    "09-工具库-Tools": "工具",
    "10-成果库-Outputs": "成果",
    "11-财务库-Finance": "文档",
    "12-商品库-Products": "文档",
    "13-索引库-Indexes": "映射",
    "14-映射库-Maps": "映射",
    "15-数据联动库-Linkage": "映射",
    "16-智能体记忆库-Agents": "笔记",
    "90-Templates": "模板",
    "99-Governance": "规范",
}
FRONTMATTER_TYPE_MAP = {
    "project": "项目",
    "concept": "概念",
    "literature": "文献",
    "note": "笔记",
    "spec": "规范",
    "teaching": "教学",
    "model": "模型",
    "output": "成果",
    "tool": "工具",
    "mapping": "映射",
    "template": "模板",
}
WIKILINK_RE = re.compile(r"!?\[\[([^\]\n]+)\]\]")
MDLINK_RE = re.compile(r"\[[^\]\n]*\]\(([^)\s]+?\.md)(?:#[^)]*)?\)")
HEADING_RE = re.compile(r"^#\s+(.+?)\s*$", re.MULTILINE)


def resolve_paths(vault_path: str | None = None, index_path: str | None = None) -> tuple[Path, Path]:
    vault = Path(os.path.expanduser(vault_path or os.getenv("KNOWLEDGE_VAULT_PATH", DEFAULT_VAULT_PATH)))
    configured = index_path or os.getenv("KNOWLEDGE_GRAPH_INDEX")
    index = (
        Path(os.path.expanduser(configured))
        if configured
        else vault / DEFAULT_INDEX_RELATIVE_PATH
    )
    return vault, index


def iter_note_paths(vault: Path) -> Iterable[Path]:
    """遍历笔记文件，跳过工具目录与运行时目录。"""
    if not vault.exists():
        return
    for root, dirnames, filenames in os.walk(vault):
        dirnames[:] = [
            name
            for name in dirnames
            if name not in SKIP_DIR_NAMES and not name.startswith(SKIP_DIR_PREFIXES)
        ]
        for filename in filenames:
            if not filename.lower().endswith((".md", ".markdown")):
                continue
            path = Path(root) / filename
            try:
                if path.stat().st_size > MAX_FILE_BYTES:
                    continue
            except OSError:
                continue
            yield path


def _split_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    if not text.startswith("---"):
        return {}, text
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, text
    for index in range(1, min(len(lines), 200)):
        if lines[index].strip() in {"---", "..."}:
            raw = "\n".join(lines[1:index])
            return _parse_frontmatter(raw), "\n".join(lines[index + 1 :])
    return {}, text


def _parse_frontmatter(raw: str) -> dict[str, Any]:
    if yaml is not None:
        try:
            data = yaml.safe_load(raw)
            if isinstance(data, dict):
                return data
        except Exception:
            return _parse_frontmatter_minimal(raw)
        return {}
    return _parse_frontmatter_minimal(raw)


def _parse_frontmatter_minimal(raw: str) -> dict[str, Any]:
    data: dict[str, Any] = {}
    current_list: str | None = None
    for line in raw.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if line.startswith((" ", "\t")) and current_list:
            item = line.strip().lstrip("-").strip().strip("'\"")
            if item:
                data.setdefault(current_list, []).append(item)
            continue
        current_list = None
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        key = key.strip()
        value = value.strip()
        if not value:
            current_list = key
            data[key] = []
            continue
        if value.startswith("[") and value.endswith("]"):
            items = [part.strip().strip("'\"") for part in value[1:-1].split(",")]
            data[key] = [item for item in items if item]
        else:
            data[key] = value.strip("'\"")
    return data


def _as_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        return [str(item).strip() for item in value if str(item).strip()]
    return [str(value).strip()] if str(value).strip() else []


def _infer_type(relative: Path, frontmatter: dict[str, Any]) -> str:
    raw_type = str(frontmatter.get("type") or "").strip().lower()
    if raw_type:
        return FRONTMATTER_TYPE_MAP.get(raw_type, raw_type if raw_type in set(DIR_TYPE_MAP.values()) else "文档")
    if relative.parts:
        mapped = DIR_TYPE_MAP.get(relative.parts[0])
        if mapped:
            return mapped
    return "文档"


def _extract_links(body: str) -> list[str]:
    targets: list[str] = []
    for match in WIKILINK_RE.finditer(body):
        raw = match.group(1).split("|")[0].split("#")[0].strip()
        if raw:
            targets.append(raw)
    for match in MDLINK_RE.finditer(body):
        raw = match.group(1).strip()
        if raw and not raw.lower().startswith(("http://", "https://", "mailto:")):
            targets.append(raw)
    return targets


def _normalize_link(raw: str) -> str:
    target = raw.strip().replace("\\", "/")
    while target.startswith("./"):
        target = target[2:]
    if "%20" in target:
        from urllib.parse import unquote

        target = unquote(target)
    return target


def _build_lookup(entities: dict[str, dict[str, Any]]) -> dict[str, Any]:
    by_relative: dict[str, str] = {}
    by_stem: dict[str, list[str]] = {}
    by_title: dict[str, str] = {}
    for title, entity in entities.items():
        node_id = entity["id"]
        relative = node_id.lower()
        by_relative[relative] = node_id
        if not relative.endswith(".md"):
            by_relative[f"{relative}.md"] = node_id
        stem = Path(node_id).stem.lower()
        by_stem.setdefault(stem, []).append(node_id)
        by_title.setdefault(title.lower(), node_id)
        for alias in entity.get("_aliases", []):
            by_title.setdefault(alias.lower(), node_id)
    return {"relative": by_relative, "stem": by_stem, "title": by_title}


def _resolve_target(raw: str, source_relative: str, lookup: dict[str, Any]) -> str | None:
    from posixpath import dirname, normpath

    target = _normalize_link(raw)
    if not target:
        return None
    candidates = [target, f"{target}.md"]
    joined = normpath(f"{dirname(source_relative)}/{target}")
    candidates.extend([joined, f"{joined}.md"])
    for candidate in candidates:
        hit = lookup["relative"].get(candidate.lower())
        if hit:
            return hit
    stem = Path(target).stem.lower()
    if stem in lookup["stem"]:
        return lookup["stem"][stem][0]
    if target.lower() in lookup["title"]:
        return lookup["title"][target.lower()]
    return None


def build_index(
    vault_path: str | None = None,
    index_path: str | None = None,
) -> dict[str, Any]:
    """全量重建索引并原子写回，返回构建统计。"""
    started = time.time()
    vault, index = resolve_paths(vault_path, index_path)
    entities: dict[str, dict[str, Any]] = {}
    links_by_node: dict[str, list[str]] = {}
    paths_by_id: dict[str, str] = {}
    type_counts: dict[str, int] = {}
    scanned = 0

    for path in iter_note_paths(vault):
        try:
            relative = path.relative_to(vault).as_posix()
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        scanned += 1
        frontmatter, body = _split_frontmatter(text)
        heading = HEADING_RE.search(body)
        title = str(frontmatter.get("title") or "").strip()
        if not title and heading:
            title = heading.group(1).strip()
        if not title:
            title = path.stem
        node_type = _infer_type(Path(relative), frontmatter)
        aliases = _as_list(frontmatter.get("aliases")) or _as_list(frontmatter.get("alias"))

        key = title
        if key in entities:
            key = f"{title} ({relative})"
        entities[key] = {
            "id": relative,
            "type": node_type,
            "path": str(path),
            "title": title,
        }
        if aliases:
            entities[key]["_aliases"] = aliases
        links_by_node[relative] = _extract_links(body)
        paths_by_id[relative] = str(path)
        type_counts[node_type] = type_counts.get(node_type, 0) + 1

    lookup = _build_lookup(entities)
    relations: list[dict[str, Any]] = []
    unlinked: set[str] = set()
    seen: set[tuple[str, str]] = set()
    for node_id, raw_links in links_by_node.items():
        source_file = paths_by_id.get(node_id, "")
        for raw in raw_links:
            target = _resolve_target(raw, node_id, lookup)
            if not target:
                target = f"_unlinked/{_normalize_link(raw)}"
                unlinked.add(target)
            if target == node_id:
                continue
            pair = (node_id, target)
            if pair in seen:
                continue
            seen.add(pair)
            relations.append(
                {
                    "source": node_id,
                    "target": target,
                    "relation": "关联",
                    "source_file": source_file,
                }
            )

    for entity in entities.values():
        entity.pop("_aliases", None)
    if unlinked:
        type_counts["引用"] = type_counts.get("引用", 0) + len(unlinked)

    degree: dict[str, int] = {}
    for relation in relations:
        for key in ("source", "target"):
            node_id = relation[key]
            degree[node_id] = degree.get(node_id, 0) + 1
    titles = {entity["id"]: entity.get("title", entity["id"]) for entity in entities.values()}
    top_concepts = [
        {
            "id": node_id,
            "title": titles.get(node_id, node_id.removeprefix("_unlinked/")),
            "connections": count,
        }
        for node_id, count in sorted(degree.items(), key=lambda item: -item[1])[:50]
    ]

    payload = {
        "build_time": datetime.now().astimezone().isoformat(timespec="seconds"),
        "index_version": INDEX_VERSION,
        "vault_path": str(vault),
        "stats": {
            "nodes": len(entities) + len(unlinked),
            "edges": len(relations),
            "entity_types": dict(sorted(type_counts.items(), key=lambda item: -item[1])),
            "notes_indexed": len(entities),
            "files_scanned": scanned,
            "unlinked_refs": len(unlinked),
            "duration_ms": int((time.time() - started) * 1000),
        },
        "entities": entities,
        "relations": relations,
        "top_concepts": top_concepts,
    }

    index.parent.mkdir(parents=True, exist_ok=True)
    handle, temp_name = tempfile.mkstemp(prefix=".graph-index-", dir=str(index.parent))
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            json.dump(payload, stream, ensure_ascii=False, separators=(",", ":"))
        os.replace(temp_name, index)
    except BaseException:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise
    return payload["stats"] | {"build_time": payload["build_time"], "index_path": str(index)}
