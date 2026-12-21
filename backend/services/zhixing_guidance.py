"""Project-scoped advice from the owner-local 知行图谱. Never a tool or grant."""
from __future__ import annotations

import base64
import hashlib
import json
import re
import zlib
from http.client import HTTPConnection, HTTPException
from pathlib import Path
from typing import Any

SNAPSHOT = Path(__file__).resolve().parents[1] / "config" / "zhixing_reviewed.json"
MODES = {
    "document": ["project", "planning", "person"],
    "software": ["software", "project", "planning"],
}
DOMAIN_IDS = {"project", "planning", "person", "software", "tactics"}


def _sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _read(path: str, limit: int) -> bytes:
    # Fixed loopback origin. No redirect, environment proxy or caller-supplied URL.
    conn = HTTPConnection("127.0.0.1", 9116, timeout=0.45)
    try:
        conn.request("GET", path)
        response = conn.getresponse()
        if response.status != 200 or not 0 < int(response.getheader("Content-Length", "0")) <= limit:
            raise ValueError("invalid graph response")
        data = response.read(limit + 1)
        if len(data) != int(response.getheader("Content-Length")):
            raise ValueError("incomplete graph response")
        return data
    finally:
        conn.close()


def _strict_json(raw: bytes) -> Any:
    def unique(pairs):
        obj = dict(pairs)
        if len(obj) != len(pairs):
            raise ValueError("ambiguous graph fields")
        return obj
    def invalid(_):
        raise ValueError("invalid graph number")
    return json.loads(raw.decode("utf-8"), object_pairs_hook=unique, parse_constant=invalid)


def _json_block(html: bytes, key: str) -> Any:
    tag = f'<script id="{key}" type="application/json">'.encode()
    if html.count(tag) != 1 or html.count(f'id="{key}"'.encode()) != 1:
        raise ValueError("ambiguous graph model")
    raw, end, _ = html.split(tag, 1)[1].partition(b"</script>")
    if not end:
        raise ValueError("incomplete graph model")
    return _strict_json(raw)


PACKED_BLOCKS = {"architecture", "facet-data", "graph-data", "trace-fixture", "candidate-proof"}
CONTRACT_BLOCKS = {"contracts", "contract-rules", "case-data"}
PACKED_BLOCKS_310 = PACKED_BLOCKS | CONTRACT_BLOCKS
CONTRACT_VERSIONS = frozenset({"3.1.0", "3.1.1", "3.2.0"})
DIAGRAM_FIELDS = {"nodes","links","steps","routes","focus","outcomes","feedback","staticGuide","dynamicGuide"}
WORKFLOW_FIELDS = {"steps","routes","focus","outcomes","feedback","dynamicGuide"}


def _archive(page):
    """2.7+ stores domain diagrams as a single bounded JSON gzip member."""
    version = _json_block(page, "model")["version"]
    packed_310 = version in CONTRACT_VERSIONS
    # The extra examples in 3.1.1 and 3.2.0 increase the envelope to ~295 and ~302 kB.
    limit = (320 if version in {"3.1.1","3.2.0"} else 256) * 1024
    value = _json_block(page, "diagram-archive")
    if not isinstance(value, str) or not 0 < len(value) <= 128 * 1024:
        raise ValueError("invalid diagram archive")
    stream = zlib.decompressobj(16 + zlib.MAX_WBITS)
    try:
        data = stream.decompress(base64.b64decode(value, validate=True), limit + 1)
    except zlib.error as exc:
        raise ValueError("invalid compressed diagrams") from exc
    if len(data) > limit or not stream.eof or stream.unused_data or stream.unconsumed_tail:
        raise ValueError("incomplete, oversized or ambiguous diagrams")
    payload = _strict_json(data)
    # 2.8 adds a walkthrough. 2.9 packs the existing JSON tables beside it.
    # Never parse markup, CSS, executable scripts or synthetic examples as definitions.
    if not isinstance(payload, dict) or not isinstance(payload.get("css"), str):
        raise ValueError("unknown diagram archive")
    if not packed_310 and set(payload) in ({"css","diagrams"}, {"css","diagrams","overview"}):
        return payload["diagrams"], None
    if (set(payload) != {"css","diagrams","overview","markup","datasets"}
            or not isinstance(payload["markup"], str) or not isinstance(payload["overview"], dict)):
        raise ValueError("unknown diagram archive")
    datasets = payload["datasets"]
    expected = PACKED_BLOCKS_310 if packed_310 else PACKED_BLOCKS
    if not isinstance(datasets, dict) or set(datasets) != expected:
        raise ValueError("unexpected packed datasets")
    if packed_310 and not all(isinstance(datasets[k], dict) and datasets[k] for k in CONTRACT_BLOCKS):
        raise ValueError("missing contract or case definitions")
    if any(f'id="{name}"'.encode() in page for name in PACKED_BLOCKS_310):
        raise ValueError("ambiguous packed and inline tables")
    return payload["diagrams"], datasets


def _texts(*fields):
    if any(not isinstance(v, str) or not v.strip() or re.search(r"[\x00-\x1f\x7f\ud800-\udfff]", v)
           for v in fields):
        raise ValueError("invalid guidance field")


STEP_IDS = {"event","rule","policy","action","state","evidence","verify","write","skip","wait"}
TASK_STEPS = {"rule","policy","evidence","verify","write"}


def _diagram_objects(diagram, definitions, domain):
    """Project only rule definitions, never node[6], step[5] or the illustrative outcomes."""
    if not isinstance(diagram, dict) or set(diagram) != DIAGRAM_FIELDS or not isinstance(definitions, dict):
        raise ValueError("unsupported diagram")
    if not all(isinstance(diagram[k],list) and diagram[k] for k in ("nodes","links","steps","routes")):
        raise ValueError("missing diagram rows")
    ids, labels, entities, checks = set(), set(), set(), []
    for row in diagram["nodes"]:
        if not isinstance(row,list) or len(row) not in (8,10):
            raise ValueError("invalid node")
        key, name, _, _, _, kind, _, note, *details = row
        _texts(key, name, kind, note, *details)
        if key in ids or name in labels or kind not in {"semantic","property","governance","execution"}:
            raise ValueError("ambiguous node")
        ids.add(key)
        labels.add(name)
        if (kind == "semantic") != (len(row) == 8):
            raise ValueError("unknown definition layout")
        if kind == "semantic":
            entities.add(name)
        if kind == "governance":
            checks.append((key, name, row[8]))
    if not checks or not entities or entities != set(definitions):
        raise ValueError("missing governance or inconsistent entity definitions")
    steps = {}
    for row in diagram["steps"]:
        if not isinstance(row,list) or len(row) != 6:
            raise ValueError("unknown step layout")
        key, title, _, refs, definition, _ = row
        _texts(key, title, refs, definition)
        if key in steps or not set(refs.split()) <= ids:
            raise ValueError("ambiguous or unbound step")
        steps[key] = definition.rstrip("。")
    if set(steps) != STEP_IDS:
        raise ValueError("incomplete workflow")
    for collection, sizes, valid in (("links",(4,),ids), ("routes",(3,4,5),STEP_IDS)):
        for edge in diagram[collection]:
            if not isinstance(edge,list) or len(edge) not in sizes or edge[0] not in valid or edge[2] not in valid:
                raise ValueError("invalid diagram reference")
            _texts(*edge[:4])
    checks = "。".join(f"{name}：{text.rstrip('。')}" for _,name,text in sorted(checks))
    objects = [
        dict(name="治理与授权", constraint=checks+"。"+steps["rule"], permission=steps["policy"]),
        dict(name="核验与回写", constraint=steps["evidence"]+"。"+steps["verify"], permission=steps["write"]),
    ]
    if domain == "person":
        # Keep the owner-only 2.6.1 privacy restriction even after the old card disappears.
        objects.append(dict(name="长期画像条目", constraint="更正时新增版本，保留历史记录",
                            permission="本人决定是否确认、纠正或删除"))
    return objects


def _packed_objects(diagrams, datasets, model):
    """Validate packed flows against the same entity, concept and cross-domain IDs."""
    packed_310 = model["version"] in CONTRACT_VERSIONS
    entity_fields = {"id","definition","attributes","relations"}
    if packed_310:
        entity_fields.update(("draw", "slot"))
    facets = datasets["facet-data"]
    layers = datasets["architecture"]
    if not isinstance(facets, list) or not isinstance(layers, list):
        raise ValueError("invalid packed tables")
    for entries, keys in ((facets, ("id","title","definition","fields","example","group")),
                          (layers, ("id","name","question","text","scope","path","action"))):
        for item in entries:
            if not isinstance(item, dict) or set(item) != set(keys):
                raise ValueError("unexpected definition layout")
            _texts(*item.values())
        if len(entries) != len({item["id"] for item in entries}):
            raise ValueError("duplicate definition")
    concept_ids = {x["id"] for x in facets}
    if (concept_ids != {"ObjectType","Object","Property","LinkType","Constraint","Rule","Evidence",
                        "Event","ActionType","Policy","Migration","View","State"}
            or {x["id"] for x in layers} != {"record","ontology","agent"}):
        raise ValueError("missing or unknown portable definitions")

    graph = datasets["graph-data"]
    if not all(isinstance(items,dict) for items in graph.values()):
        raise ValueError("invalid entity table")
    entities = {name for items in graph.values() for name in items}
    projected = {}
    references = []
    ids = set()
    for family in model["families"]:
        domain = family["id"]
        table, diagram = graph[domain], diagrams[domain]
        if (not isinstance(diagram,dict) or set(diagram) != DIAGRAM_FIELDS | {"concepts","origins","shared","samples"}
                or any(not isinstance(diagram[k],dict) for k in ("concepts","origins","shared","samples"))
                or set(diagram["shared"]) != WORKFLOW_FIELDS
                or set(family["objects"].split("、")) != set(table)):
            raise ValueError("inconsistent packed domain")
        base = {k: diagram[k] for k in DIAGRAM_FIELDS}
        shared = {**base, **diagram["shared"]}
        _diagram_objects(base, table, domain)
        objects = _diagram_objects(shared, table, domain)
        nodes = {row[0]:row for row in base["nodes"]}
        concepts = diagram["concepts"]
        if (set(concepts) != set(nodes) or not set(concepts.values()) <= concept_ids
                or not diagram["origins"].keys() <= nodes.keys()
                or not diagram["samples"].keys() <= nodes.keys()):
            raise ValueError("unknown concept or node reference")
        ids.update(f"{domain}.{name}" for name in nodes)
        references.extend(diagram["origins"].values())
        slots = set()
        for key,row in nodes.items():
            if row[5] == "governance" and concepts[key] not in {"Rule","Constraint","Policy"}:
                raise ValueError("invalid governance concept")
            if row[5] != "semantic":
                continue
            entity = table[row[1]]
            if (not isinstance(entity,dict) or set(entity) != entity_fields
                    or entity["id"] != key or not isinstance(entity["attributes"],list) or not entity["attributes"]
                    or not isinstance(entity["relations"],list)):
                raise ValueError("invalid entity ID or definition")
            _texts(entity["definition"], *entity["attributes"])
            for edge in entity["relations"]:
                if not isinstance(edge,list) or len(edge) != 2 or edge[1] not in entities:
                    raise ValueError("invalid entity relationship")
                _texts(*edge)
            if packed_310:
                # The overview shows a subset of the relations on a 3x3 grid.
                # Projection and review always use the full relation table.
                slot, draw = entity["slot"], entity["draw"]
                if (type(slot) is not int or not 0 <= slot < 9 or slot in slots
                        or not isinstance(draw, list) or not all(isinstance(target,str) for target in draw)
                        or len(set(draw)) != len(draw)
                        or not set(draw) <= {edge[1] for edge in entity["relations"]}):
                    raise ValueError("invalid overview layout")
                slots.add(slot)
        for workflow in (base,shared):
            focus = workflow["focus"]
            if not isinstance(focus,dict) or not focus.keys() <= nodes.keys() or not set(focus.values()) <= STEP_IDS:
                raise ValueError("invalid workflow reference")
        # The shared flow is the new default. Preserve the independent approval
        # and verification requirements too, without copying either one's samples.
        independent = {row[0]:row[4].rstrip("。") for row in base["steps"]}
        for obj,key,step in ((objects[0],"permission","policy"), (objects[1],"constraint","verify")):
            if independent[step] not in obj[key].split("。"):
                obj[key] += "。" + independent[step]
        projected[domain] = objects
    if not all(isinstance(ref,str) and ref in ids for ref in references):
        raise ValueError("missing cross-domain source")
    return projected


def _projection(html: bytes):
    model = _json_block(html, "model")
    if (model["name"] != "知行图谱" or (model["version"] not in CONTRACT_VERSIONS
            and not re.fullmatch(r"2\.\d+\.\d+", model["version"]))
            or model["approval_policy"] != "No new execution authority; portable view excludes private data."):
        raise ValueError("unsupported graph model")
    datasets = None
    legacy = b'id="domain-data"' in html
    if legacy == (b'id="diagram-archive"' in html):
        raise ValueError("missing or ambiguous guidance format")
    if legacy:
        rows, diagrams = _json_block(html, "domain-data"), None
    else:
        diagrams, datasets = _archive(html)
        definitions = datasets["graph-data"] if datasets is not None else _json_block(html, "graph-data")
        if (not isinstance(diagrams, dict) or set(diagrams) != DOMAIN_IDS
                or not isinstance(definitions, dict) or set(definitions) != DOMAIN_IDS):
            raise ValueError("incomplete diagrams")
        rows = {domain: [] for domain in DOMAIN_IDS}
    if (model["version"].startswith("2.9.") or model["version"] in CONTRACT_VERSIONS) and datasets is None:
        raise ValueError("missing packed definitions")
    packed = _packed_objects(diagrams, datasets, model) if datasets is not None else None
    families = []
    for family in model["families"]:
        item = {key: family[key] for key in ("id", "title", "focus", "question", "boundary")}
        domain = item["id"]
        if packed is not None:
            item["objects"] = packed[domain]
        elif diagrams is not None:
            item["objects"] = _diagram_objects(diagrams[domain], definitions[domain], domain)
        else:
            if not isinstance(rows[domain], list) or any(not isinstance(r,list) or len(r) != 8 for r in rows[domain]):
                raise ValueError("invalid domain rows")
            item["objects"] = [
                {"name": row[0], "constraint": row[5], "permission": row[6]} for row in rows[domain]
            ]
        families.append(item)
    if len(families) != 5 or {f["id"] for f in families} != DOMAIN_IDS or set(rows)!=DOMAIN_IDS:
        raise ValueError("incomplete ontology")
    if not isinstance(model["governance"],list) or not model["governance"]:
        raise ValueError("invalid governance")
    _texts(*model["governance"])
    for family in families:
        objects=family["objects"]
        if not objects or len({o["name"] for o in objects})!=len(objects):
            raise ValueError("invalid scope")
        _texts(*(family[key] for key in ("title","focus","question","boundary")))
        _texts(*(value for o in objects for value in o.values()))
    catalog = {"version": model["version"], "sha256": _sha(html),
               "families": families, "governance": model["governance"]}
    return catalog, model, rows, diagrams, datasets


def project_definitions(html: bytes) -> dict:
    """Only portable ontology fields. Never export graph examples or instance data."""
    return _projection(html)[0]


def _reviewed_data(catalog: dict) -> dict:
    return {key: catalog[key] for key in ("families", "governance")}


def _fingerprint(data: dict) -> str:
    return _sha(json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode())


def guidance_catalog() -> dict:
    """Only the last checked, effective version may become planning guidance."""
    if __package__:
        from . import zhixing_sync
    else:
        import zhixing_sync
    return zhixing_sync.execution_catalog()


def bind_guidance(context: Any, project_id: str, mode: str, catalog: dict, *, feedback=None, rules=None) -> dict:
    """Store the exact guidance once, after idempotency checks, alongside existing rules."""
    result = dict(context) if isinstance(context, dict) else {}
    result.pop("zhixing", None)
    # A copied task must rebind this namespace. It may reference a withdrawn rule or another scope.
    supplied = result.get("project_rules_refs")
    if isinstance(supplied,list):
        result["project_rules_refs"] = [ref for ref in supplied if not (
            isinstance(ref,dict) and str(ref.get("source_ref") or "").strip().lower().startswith("zhixing:"))]
    focus = result.pop("zhixing_focus", None)
    if not project_id or mode not in MODES:
        return result
    domains = list(MODES[mode])
    if isinstance(focus, str) and focus in DOMAIN_IDS:
        result["zhixing_focus"] = focus
        if focus not in domains:
            domains.append(focus)
    unavailable = {"status": "unavailable", "version": "", "sha256": "", "domains": [], "content": ""}
    if catalog["status"] == "unavailable":
        result["zhixing"] = unavailable
        return result
    families = {item["id"]: item for item in catalog["families"]}
    lines = [
        f"知行图谱 v{catalog['version']} · 任务指导。图谱只提供定义和约束，不代表项目事实或授权。",
        "规划时将适用的约束分配到各步骤的验收标准和证据要求。执行时记录版本和回执，评估时逐项核对并列明缺证。",
    ]
    for domain in domains:
        family = families[domain]
        lines.append(f"【{family['title']}】{family['question']}{family['boundary']}")
        lines.extend(f"{obj['name']}：{obj['constraint']}。{obj['permission']}。" for obj in family["objects"])
    lines.extend(catalog["governance"])
    if rules:
        lines.append(f"【知行图谱 · 已确认项目规则 第 {rules['revision']} 版】")
        lines.extend(item["content"] for item in rules["items"])
    if feedback:
        lines.append("【历史回执】" + feedback["note"])
    content = "\n".join(lines)
    refs = result.get("project_rules_refs", [])
    if feedback and isinstance(refs,list) and sum(
            len(str(ref.get("content") or ""))+140 for ref in refs if isinstance(ref,dict)
    ) + len(content) > 1900:
        content = "\n".join(lines[:-1])
        feedback = None
    # Existing caller rules retain priority and the original scope/hash checks.
    if not isinstance(refs, list) or sum(len(str(ref.get("content") or "")) + 140
                                         for ref in refs if isinstance(ref, dict)) + len(content) > 1900:
        result["zhixing"] = {**unavailable, "reason": "existing_rule_budget"}
        return result
    ref = {"project_id": project_id, "source_ref": f"zhixing:sha256:{catalog['sha256']}#{','.join(domains)}",
           "revision": catalog["version"], "content": content, "content_hash": _sha(content.encode())}
    result["project_rules_refs"] = [*refs, ref]
    result["zhixing"] = {key: catalog[key] for key in ("version", "sha256", "status")}
    result["zhixing"].update(domains=domains, content=content, content_hash=ref["content_hash"])
    if rules:
        result["zhixing"]["project_rules"] = rules
    if feedback:
        result["zhixing"]["feedback"] = feedback
    return result


def retrieval_metadata(user_context: Any) -> Any:
    """Keep the two copies of the guidance out of the free-text memory query."""
    if not isinstance(user_context, dict) or not isinstance(user_context.get("zhixing"), dict):
        return user_context
    metadata = dict(user_context)
    digest = metadata.pop("zhixing").get("content_hash")
    refs = metadata.get("project_rules_refs")
    if digest and isinstance(refs, list) and refs and isinstance(refs[-1], dict) and refs[-1].get("content_hash") == digest:
        if len(refs) == 1:
            metadata.pop("project_rules_refs")
        else:
            metadata["project_rules_refs"] = refs[:-1]
    return metadata


def approved_step_guidance(mission: dict, context_text: str) -> str:
    """Non-pilot steps may reuse only the matching planning receipt, never a fresh graph."""
    binding = mission.get("planning_context") or {}
    if not binding or binding.get("plan_version") != mission.get("plan_version"):
        return ""
    receipt = ((binding.get("retrieval_health") or {}).get("agent_policy") or {}).get("receipt") or {}
    user = (mission.get("context") or {}).get("user_context") or {}
    snapshot = user.get("zhixing") if isinstance(user, dict) else None
    if not isinstance(snapshot, dict) or snapshot.get("status") not in ("live", "snapshot"):
        return ""
    content = snapshot.get("content")
    if not isinstance(content, str) or not content or content in context_text:
        return ""
    digest = _sha(content.encode())
    if digest != snapshot.get("content_hash"):
        return ""
    for ref in receipt.get("project_rules_refs", []):
        origin = ref.get("provenance") or {}
        if (ref.get("project_id") == mission.get("project_id") and ref.get("content_hash") == digest
                and origin.get("mission_id") == mission.get("id")
                and origin.get("submitted_revision") == snapshot.get("version")
                and str(origin.get("submitted_source_ref", "")).startswith(f"zhixing:sha256:{snapshot.get('sha256')}#")):
            return f"<PLANNING_GUIDANCE>\n{content}\n</PLANNING_GUIDANCE>\n"
    return ""
