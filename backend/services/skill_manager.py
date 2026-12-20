"""
Skill registry for OpenClaw/team-dashboard.

The registry is intentionally file-backed: skills are discovered from known
workspace directories, while lightweight management state such as agent bindings
is stored under backend/data.
"""

from __future__ import annotations

import json
import os
import re
import hashlib
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


DATA_DIR = Path(__file__).resolve().parent.parent / "data"  # P2 重构锚点：迁移至 services/ 后保持 backend/data 语义
BINDINGS_FILE = DATA_DIR / "skill-bindings.json"


def registry_semantics() -> dict[str, Any]:
    """Dashboard assignment is independent of native Agent permission."""
    return {"binding_authority": "dashboard_annotation",
            "availability_semantics": "file_discovered_and_dashboard_override",
            "proves_native_execution": False,
            "native_capability_endpoint": "/api/v2/agents/{agent_id}/capability-audit"}


def audit_skill_sources(home: Path, workspace: Path, package_root: Path,
                        load_config: dict[str, Any]) -> dict[str, Any]:
    """Hash source documents; retain shadow copies without treating them active.

    Native CLI owns effective discovery/precedence. This bounded filesystem
    audit supplies copy identities only, including the retired shared workspace.
    """
    roots = [
        ("openclaw-managed", home / "skills", True),
        ("openclaw-extra", home / "plugin-skills", True),
        ("openclaw-workspace", workspace / "skills", True),
        ("legacy-workspace-copy", home / "workspace/skills", False),
        ("openclaw-bundled", package_root / "skills", True),
        ("openclaw-bundled", package_root / "dist/skills", True),
        ("openclaw-custodian", package_root / "custodian-skills", True),
        ("agents-skills-personal", home.parent / ".agents/skills", True),
        ("agents-skills-project", workspace / ".agents/skills", True),
    ]
    for raw in load_config.get("extraDirs", []):
        if isinstance(raw, str) and Path(raw).expanduser().is_absolute():
            roots.append(("openclaw-extra", Path(raw).expanduser(), True))
    extensions = package_root / "extensions"
    if extensions.is_dir():
        roots.extend(("openclaw-extensions", p, True) for p in sorted(extensions.glob("*/skills")))
    trusted_roots = {p.resolve() for _, p, _ in roots if p.is_dir() and not p.is_symlink()}
    trusted_roots.update({package_root.resolve(), (home / "extensions").resolve()})
    plugin_manifests = []
    # Native npm generation packages are reached through an installed plugin
    # alias. Trust only declared Skill directories, not the whole npm store.
    for alias in sorted((home / "extensions").glob("*"))[:128]:
        if not alias.is_symlink():
            continue
        installed = alias.resolve()
        manifest = installed / "openclaw.plugin.json"
        try:
            if (not installed.is_relative_to((home / "npm/projects").resolve())
                    or not manifest.is_file() or manifest.is_symlink() or manifest.stat().st_size > 128_000):
                continue
            raw_manifest = manifest.read_bytes()
            declared = json.loads(raw_manifest)
            if declared.get("id") != alias.name or not isinstance(declared.get("skills"), list):
                continue
            declared_roots = []
            for item in declared["skills"]:
                if not isinstance(item, str) or Path(item).is_absolute():
                    continue
                target = (installed / item).resolve()
                if target.is_relative_to(installed) and target.is_dir():
                    trusted_roots.add(target)
                    declared_roots.append(str(target))
            if declared_roots:
                plugin_manifests.append({"plugin_id": alias.name, "alias": str(alias),
                                         "manifest": str(manifest),
                                         "sha256": hashlib.sha256(raw_manifest).hexdigest(),
                                         "skill_roots": declared_roots})
        except (OSError, ValueError, TypeError, AttributeError):
            continue
    # New native installs may publish only per-Skill managed links, without an
    # extensions/<plugin> alias. Bind those links to a bounded npm package and
    # its exact plugin manifest; retain only declared roots containing the link.
    manifest_ids = {m["manifest"] for m in plugin_manifests}
    npm_root = (home / "npm/projects").resolve()
    for link in sorted((home / "plugin-skills").glob("*/SKILL.md"))[:1000]:
        resolved = link.resolve()
        if not resolved.is_relative_to(npm_root):
            continue
        for installed in list(resolved.parents)[:12]:
            if not installed.is_relative_to(npm_root):
                break
            manifest = installed / "openclaw.plugin.json"
            try:
                if (not manifest.is_file() or manifest.is_symlink()
                        or manifest.stat().st_size > 128_000):
                    continue
                raw_manifest = manifest.read_bytes()
                declared = json.loads(raw_manifest)
                plugin_id = declared.get("id")
                if (not isinstance(plugin_id, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", plugin_id)
                        or not isinstance(declared.get("skills"), list)):
                    break
                matched = []
                for item in declared["skills"]:
                    if not isinstance(item, str) or Path(item).is_absolute():
                        continue
                    root = (installed / item).resolve()
                    if root.is_relative_to(installed) and root.is_dir() and resolved.is_relative_to(root):
                        trusted_roots.add(root)
                        matched.append(str(root))
                if matched and str(manifest) not in manifest_ids:
                    manifest_ids.add(str(manifest))
                    plugin_manifests.append({"plugin_id": plugin_id, "alias": str(link),
                                             "binding_kind": "native_managed_skill_link",
                                             "manifest": str(manifest),
                                             "sha256": hashlib.sha256(raw_manifest).hexdigest(),
                                             "skill_roots": matched})
                break
            except (OSError, ValueError, TypeError, AttributeError):
                break
    result, seen, diagnostics = [], set(), []
    truncated = False
    for source, root, active in roots:
        # No arbitrary recursive traversal, private bodies or symlink escape.
        if not root.is_dir():
            continue
        for doc in sorted(root.glob("*/SKILL.md")):
            if len(result) >= 1000:
                truncated = True
                break
            try:
                resolved = doc.resolve()
                identity = (source, str(resolved))
                if identity in seen:
                    continue
                seen.add(identity)
                if (not any(resolved.is_relative_to(p) for p in trusted_roots)
                        or not resolved.is_file() or resolved.stat().st_size > 1_000_000):
                    diagnostics.append("skill_source_boundary_rejected")
                    result.append({"name": doc.parent.name, "path": str(doc), "source": source,
                                   "active_root": active, "sha256": None, "version": "unknown",
                                   "verification_reason": "source_outside_verified_roots_or_size"})
                    continue
                raw = resolved.read_bytes()
                meta = _parse_skill_doc(doc, text=raw.decode("utf-8", errors="replace"))
                name = meta.get("name") or doc.parent.name
                result.append({"name": name, "path": str(doc), "source": source,
                               "active_root": active, "sha256": hashlib.sha256(raw).hexdigest(),
                               "bytes": len(raw), "version": meta.get("version") or "unknown",
                               "resolved_path": str(resolved), "verification_reason": "verified_root"})
            except (OSError, UnicodeError):
                diagnostics.append("skill_source_unreadable")
    return {"sources": result, "scan_limit": 1000, "truncated": truncated,
            "verified_roots": sorted(str(p) for p in trusted_roots),
            "verified_plugin_manifests": plugin_manifests,
            "diagnostics": sorted(set(diagnostics)),
            "semantics": "source_copy_inventory_native_cli_owns_effectiveness"}


def _now_utc() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _slug(value: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9_.-]+", "-", (value or "").strip().lower()).strip("-")
    return slug or "skill"


def _read_bindings() -> dict[str, Any]:
    if not BINDINGS_FILE.exists():
        return {"version": 1, "agent_skills": {}, "skill_overrides": {}}
    try:
        with BINDINGS_FILE.open("r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        data = {}
    return {
        "version": data.get("version", 1),
        "agent_skills": data.get("agent_skills", {}),
        "skill_overrides": data.get("skill_overrides", {}),
    }


def _write_bindings(data: dict[str, Any]) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    with BINDINGS_FILE.open("w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def _parse_skill_doc(path: Path, *, text: str | None = None) -> dict[str, Any]:
    if text is None:
        text = path.read_text(encoding="utf-8", errors="ignore")
    meta: dict[str, Any] = {}
    body = text
    if text.startswith("---"):
        end = text.find("\n---", 3)
        if end != -1:
            header = text[3:end].strip()
            body = text[end + 4 :]
            lines = header.splitlines()
            index = 0
            while index < len(lines):
                raw = lines[index]
                if ":" not in raw:
                    index += 1
                    continue
                key, value = raw.split(":", 1)
                key = key.strip().lower()
                value = value.strip()
                if value in {"|", ">"}:
                    block: list[str] = []
                    index += 1
                    while index < len(lines):
                        candidate = lines[index]
                        if candidate and not candidate[0].isspace():
                            break
                        block.append(candidate.strip())
                        index += 1
                    separator = "\n" if value == "|" else " "
                    meta[key] = separator.join(block).strip()
                    continue
                meta[key] = value.strip("'\"")
                index += 1
    if not meta.get("name"):
        heading = re.search(r"^#\s+(.+)$", body, re.M)
        if heading:
            meta["name"] = heading.group(1).strip()
    if not meta.get("description"):
        for line in body.splitlines():
            line = line.strip()
            if line and not line.startswith("#") and not line.startswith("---"):
                meta["description"] = line[:300]
                break
    meta["_body"] = body
    return meta


def _infer_category(name: str, description: str, source: str) -> str:
    haystack = f"{name} {description}".lower()
    checks = [
        ("frontend", ("frontend", "browser", "ui", "playwright", "screenshot")),
        ("backend", ("api", "backend", "database", "python", "server")),
        ("documents", ("doc", "pdf", "spreadsheet", "presentation", "word")),
        ("cloud", ("cloud", "aliyun", "ecs", "deploy")),
        ("communication", ("gmail", "mail", "lark", "calendar", "im")),
        ("automation", ("automation", "workflow", "agent", "tool")),
    ]
    for category, keywords in checks:
        if any(keyword in haystack for keyword in keywords):
            return category
    return "openclaw" if source.startswith("openclaw-") else "general"


def _extract_triggers(name: str, description: str, body: str) -> list[str]:
    text = f"{name} {description} {body[:2000]}".lower()
    candidates = [
        "api", "backend", "frontend", "browser", "playwright", "screenshot",
        "pdf", "docx", "spreadsheet", "gmail", "lark", "calendar", "cloud",
        "github", "search", "skill", "agent", "workflow", "test", "security",
    ]
    triggers = [word for word in candidates if word in text]
    return triggers[:10]


def _extract_required_tools(body: str) -> list[str]:
    tools = []
    for tool in ("playwright", "node", "python", "lark-cli", "gh", "git", "curl"):
        if re.search(rf"\b{re.escape(tool)}\b", body, re.I):
            tools.append(tool)
    return tools


def _skill_roots() -> list[tuple[str, Path]]:
    configured = os.getenv("SKILL_ROOTS", "")
    roots: list[tuple[str, Path]] = []
    if configured:
        for item in configured.split(","):
            if not item.strip():
                continue
            if "=" in item:
                source, raw_path = item.split("=", 1)
            else:
                source, raw_path = "custom", item
            roots.append((source.strip() or "custom", Path(os.path.expanduser(raw_path.strip()))))
    roots.extend([
        ("openclaw-workspace", Path(os.path.expanduser("~/.openclaw/workspace/skills"))),
        ("openclaw-managed", Path(os.path.expanduser("~/.openclaw/skills"))),
        ("codex", Path(os.path.expanduser("~/.codex/skills"))),
        ("local-agents", Path(os.path.expanduser("~/.agents/skills"))),
        ("repo-agents", Path.cwd() / ".agents" / "skills"),
    ])
    return roots


def scan_skills() -> list[dict[str, Any]]:
    bindings = _read_bindings()
    assigned_by_skill: dict[str, list[str]] = {}
    for agent_id, skill_ids in bindings["agent_skills"].items():
        for skill_id in skill_ids:
            assigned_by_skill.setdefault(skill_id, []).append(agent_id)

    observed_at = _now_utc()
    rows: list[dict[str, Any]] = []
    used_ids: set[str] = set()
    for source, root in _skill_roots():
        if not root.exists() or not root.is_dir():
            continue
        for doc in sorted(root.glob("*/SKILL.md")):
            meta = _parse_skill_doc(doc)
            name = meta.get("name") or doc.parent.name
            base_id = _slug(name or doc.parent.name)
            skill_id = base_id
            if skill_id in used_ids:
                skill_id = _slug(f"{source}-{base_id}")
            used_ids.add(skill_id)
            description = meta.get("description", "")
            body = meta.get("_body", "")
            override = bindings["skill_overrides"].get(skill_id, {})
            enabled = bool(override.get("enabled", True))
            status = "available" if enabled else "disabled"
            rows.append({
                "id": skill_id,
                "name": name,
                "description": description,
                "category": override.get("category") or _infer_category(name, description, source),
                "source": source,
                "path": str(doc.parent),
                "version": meta.get("version") or override.get("version") or "unknown",
                "enabled": enabled,
                "status": status,
                "triggers": _extract_triggers(name, description, body),
                "required_tools": _extract_required_tools(body),
                "assigned_agents": sorted(assigned_by_skill.get(skill_id, [])),
                "last_checked_at": observed_at,
            })
    rows.sort(key=lambda item: (item["source"], item["category"], item["name"].lower()))
    return rows


def list_skills(query: str = "", category: str = "", source: str = "", status: str = "") -> list[dict[str, Any]]:
    rows = scan_skills()
    if query:
        q = query.lower()
        rows = [
            row for row in rows
            if q in row["id"].lower()
            or q in row["name"].lower()
            or q in row.get("description", "").lower()
            or any(q in trigger.lower() for trigger in row.get("triggers", []))
        ]
    if category:
        rows = [row for row in rows if row.get("category") == category]
    if source:
        rows = [row for row in rows if row.get("source") == source]
    if status:
        rows = [row for row in rows if row.get("status") == status]
    return rows


def get_skill(skill_id: str) -> dict[str, Any] | None:
    for skill in scan_skills():
        if skill["id"] == skill_id:
            return skill
    return None


def get_agent_skills(agent_id: str) -> list[dict[str, Any]]:
    bindings = _read_bindings()
    selected = set(bindings["agent_skills"].get(agent_id, []))
    return [skill for skill in scan_skills() if skill["id"] in selected]


def set_agent_skills(agent_id: str, skill_ids: list[str]) -> list[dict[str, Any]]:
    known = {skill["id"] for skill in scan_skills()}
    clean = []
    for skill_id in skill_ids:
        sid = _slug(skill_id)
        if sid in known and sid not in clean:
            clean.append(sid)
    bindings = _read_bindings()
    bindings["agent_skills"][agent_id] = clean
    _write_bindings(bindings)
    return get_agent_skills(agent_id)


def skill_summary_by_agent() -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for skill in scan_skills():
        for agent_id in skill.get("assigned_agents", []):
            row = result.setdefault(agent_id, {"total": 0, "skills": [], "issues": 0})
            row["total"] += 1
            row["skills"].append({
                "id": skill["id"],
                "name": skill["name"],
                "category": skill["category"],
                "status": skill["status"],
            })
            if skill["status"] != "available":
                row["issues"] += 1
    return result
