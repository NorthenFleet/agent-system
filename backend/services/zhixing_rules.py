"""Private Zhixing ontology extension. Observations propose rules, decisions alone publish them."""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from collections import defaultdict
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

if __package__:
    from . import zhixing_impact as impact
else:
    import zhixing_impact as impact

# This is the configured owner's numeric dashboard identity, not the "admin" role in general.
OWNER = "1"
MIN_SUPPORT = 2
# Canonical labels only. Never interpolate arbitrary labels from user content into guidance.
ARTIFACTS = {"source_code":"源代码","build_artifact":"构建产物","document":"文稿",
             "markdown_file":"文稿","review_report":"审校报告","screenshot":"界面截图"}
PROOFS = {"test_output":"测试输出","test_report":"测试报告","测试报告":"测试报告",
          "review_report":"复核报告","document_diff":"文稿差异","build_verification":"构建验证",
          "automated_regression":"回归结果","accessibility_audit":"可访问性检查",
          "hash_verification":"内容指纹校验","content_verification":"内容核验"}
SCHEMA = """
CREATE TABLE IF NOT EXISTS rule_candidates (
    id TEXT PRIMARY KEY, owner TEXT NOT NULL, project TEXT NOT NULL, mode TEXT NOT NULL,
    state TEXT NOT NULL CHECK(state IN ('pending','active','rejected','revoked')),
    created_at TEXT NOT NULL, decided_at TEXT NOT NULL DEFAULT '',
    revision INTEGER NOT NULL DEFAULT 0, token TEXT NOT NULL, body TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_rule_scope ON rule_candidates(owner, project, mode, state);
CREATE TABLE IF NOT EXISTS video_sources (
    id TEXT PRIMARY KEY, owner TEXT NOT NULL, project TEXT NOT NULL, mode TEXT NOT NULL,
    token TEXT NOT NULL, body TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS rule_decisions (
    seq INTEGER PRIMARY KEY, actor TEXT NOT NULL, rule_id TEXT NOT NULL REFERENCES rule_candidates(id),
    action TEXT NOT NULL CHECK(action IN ('approve','reject','revoke')),
    revision INTEGER NOT NULL, decided_at TEXT NOT NULL, token TEXT NOT NULL, snapshot TEXT NOT NULL,
    UNIQUE (rule_id, action)
);
CREATE TABLE IF NOT EXISTS ontology_edges (
    rule_id TEXT NOT NULL REFERENCES rule_candidates(id) ON DELETE CASCADE,
    relation TEXT NOT NULL, target TEXT NOT NULL,
    PRIMARY KEY(rule_id, relation, target)
) WITHOUT ROWID;
""" + impact.SCHEMA


class ReviewConflict(Exception):
    pass


class RulesUnavailable(Exception):
    pass


def _pack(x):
    return json.dumps(x, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def _hash(x):
    return hashlib.sha256(_pack(x).encode()).hexdigest()


# Declarative, reviewed rule templates. Only facts select templates; model prose never enters a rule.
# Each tuple contains the domain, label, observed condition and proposed instruction.
PATTERNS = {
    "missing_proof": ("project", "交付前逐步补齐验收证据", "已完成的任务中存在没有证据的步骤",
        "交付前逐步核对验收要求与证据。缺证时列出缺口及补验方式，保留待核验状态。"),
    "unbound": ("project", "把证据绑定到实际交付版本", "有产物和证据，但没有证据能匹配当前执行批次",
        "交付时为每个产物记录版本、内容摘要值与执行批次。验收时逐项关联对应证据，不用旧批次材料代替。"),
    "failure_chain": ("planning", "失败后先核对后续依赖", "步骤失败时仍有后续步骤待处理",
        "计划中写明步骤依赖和恢复条件。步骤失败后先区分可独立继续的工作与受影响的工作，复验通过后再恢复依赖项。"),
    "compensation": ("planning", "恢复前先核对未完成的补偿", "任务受阻并留有未完成的补偿处理",
        "重试前核对已产生的外部影响与未完成的补偿，记录恢复凭据，避免重复交付或重复操作。"),
    "gate_block": ("project", "执行前核对容易阻断验收的条件", "执行或交付验收有阻断项",
        "执行前将验收条件拆成可检查项，列出所需证据和复核人。交付时逐项标明通过、未通过或缺证及对应依据。"),
    "retry": ("planning", "重试时保留各次尝试的差异", "同一步骤经过多次尝试",
        "重试前记录上次失败原因和本次调整。为每次尝试保留独立的结果与证据，说明本次修正是否有效。"),
    "independent_check": ("project", "保留多角色交付与复核记录", "由多个执行角色参与且通过了强制核验",
        "区分产出与复核步骤，分别记录执行角色、产物版本和复核证据，汇总到同一份交付清单。"),
}


def _signals(r):
    steps = r["steps"]
    if r["status"] == "completed":
        proofs = [e for s in steps for e in s["evidence"]]
        if any(s["status"] == "completed" and not s["evidence"] for s in steps):
            yield "missing_proof"
        elif proofs and any(s["artifacts"] for s in steps) and not any(e["matched"] for e in proofs):
            yield "unbound"
    if any(s["status"] == "failed" and any(t["status"] == "ready" for t in steps[i+1:])
           for i,s in enumerate(steps)):
        yield "failure_chain"
    if r.get("unsettled"):
        yield "compensation"
    if any(g and (g["status"]=="blocked" or (g["enforced"] and not g["accepted"]))
           for g in [r["delivery"],*(s["gate"] for s in steps)]):
        yield "gate_block"
    if any((s["attempt"] or 0)>1 for s in steps):
        yield "retry"
    if r["verdict"] == "verified" and len({s["agent_id"] for s in steps if s["agent_id"]}) >= 2:
        yield "independent_check"


def _pairs(r):
    if r["verdict"] != "verified":
        return set()
    pairs=set()
    for step in r["steps"]:
        products={a["id"]:ARTIFACTS.get(a["artifact_type"]) for a in step["artifacts"] if a["matched"]}
        for proof in step["evidence"]:
            product=products.get(proof["artifact_id"])
            check=PROOFS.get(proof["evidence_type"])
            if proof["matched"] and product and check:
                pairs.add((product,check))
    return pairs


def proposals(records):
    """One vote per current mission. Never mix accounts, projects, modes, attempts or retired plans."""
    groups = defaultdict(dict)
    for actor, r in records:
        if (actor != OWNER or not r["current"] or not r["project_id"]
                or r["mission_type"] not in ("document","software")
                or r["status"] not in ("completed","failed","waiting_feedback")
                or r["verdict"] not in ("verified","blocked","pending")):
            continue
        groups[r["project_id"], r["mission_type"]][r["mission_id"]] = r
    result = {}
    for (project, mode), tasks in sorted(groups.items()):
        votes = defaultdict(list)
        associations = defaultdict(list)
        templates = dict(PATTERNS)
        for r in sorted(tasks.values(), key=lambda it:(it["updated_at"],it["mission_id"]), reverse=True):
            for pattern in _signals(r):
                votes[pattern].append(r)
            for pair in _pairs(r):
                associations[pair].append(r)
        # Mine the most recurrent successful artifact/evidence pairs, one vote per task.
        for (product,check), hits in sorted(associations.items(),key=lambda item:(-len(item[1]),item[0]))[:3]:
            key=f"pair/{product}/{check}"
            templates[key]=("software" if mode=="software" else "project",
                            f"用{check}复核{product}",f"已通过强制验收，且{product}关联了同批次的{check}",
                            f"交付{product}时，附上可追溯至同一版本的{check}，列出复核结论和未覆盖项。")
            votes[key]=hits
        for pattern, hits in votes.items():
            if len(hits)<MIN_SUPPORT:
                continue
            domain,title,fact,content = templates[pattern]
            rule_id = _hash([OWNER,project,mode,pattern,domain,content])
            sources = [{"mission_id":r["mission_id"],"plan_version":r["plan_version"],"verdict":r["verdict"],
                        "evidence_count":sum(len(s["evidence"]) for s in r["steps"]),
                        "artifact_count":sum(len(s["artifacts"]) for s in r["steps"]),
                        "receipt_digest":_hash(r)} for r in hits]
            total,count = len(tasks),len(hits)
            result[rule_id] = dict(id=rule_id,pattern=pattern,domain=domain,title=title,content=content,
                reason=f"同项目同类任务共 {total} 项，其中 {count} 项有相同记录。{fact}。",
                project_id=project,mission_type=mode,total=total,count=count,sources=sources)
    return result


VIDEO_KINDS = {"video/followup", "video/weekly", "video/review", "video/milestone", "video/general"}


def _video_body(entry):
    """Curated offline input only. No URL, credentials, model prompts or receipt claims."""
    fields = {"project_id", "mission_type", "pattern", "domain", "title", "content", "reason"}
    evidence = {"title", "sha256", "span", "quote", "basis", "check", "project_name"}
    video = entry.get("video")
    if (set(entry) != fields | {"video"} or not isinstance(video, dict) or set(video) != evidence
            or not all(isinstance(s, str) and s.strip() and len(s) <= 400
                       and "://" not in s and all(ch.isprintable() for ch in s)
                       for s in [*(entry[k] for k in fields), *video.values()])
            or not re.fullmatch("[0-9a-f]{64}", video["sha256"])
            or entry["pattern"] not in VIDEO_KINDS
            or entry["domain"] not in {"project", "planning", "person", "software", "tactics"}
            or entry["mission_type"] not in {"software", "document"} or len(entry["content"]) > 120):
        raise ValueError("invalid video evidence")
    rid = _hash([OWNER,entry["project_id"],entry["mission_type"],entry["pattern"],entry["domain"],entry["content"]])
    return dict(entry, id=rid, sources=[], count=0, total=0)


def _videos(db):
    cur = db.cursor()
    cur.row_factory = sqlite3.Row
    for row in cur.execute("SELECT * FROM video_sources WHERE owner=?", (OWNER,)):
        body = _read(row)
        if body != _video_body({k:v for k,v in body.items() if k not in ("id","sources","count","total")}):
            raise RulesUnavailable()
        yield body["id"], body


def stage_video(db, entries, now):
    """Stage reviewed source notes in the caller's transaction. Never replace any decision."""
    bodies = [_video_body(entry) for entry in entries]
    for body in bodies:
        rid, token = body["id"], _hash(body)
        db.execute("""INSERT INTO video_sources(id,owner,project,mode,token,body) VALUES(?,?,?,?,?,?)
                      ON CONFLICT(id) DO NOTHING""",
                   (rid,OWNER,body["project_id"],body["mission_type"],token,_pack(body)))
        if db.execute("SELECT token FROM video_sources WHERE id=? AND owner=?", (rid,OWNER)).fetchone()[0] != token:
            raise ReviewConflict()
    _store_pending(db, now, dict(_videos(db)), prune=False)
    impact.reconcile(db)


def update_candidates(db, now):
    """Run in the same transaction as the receipt checkpoint. Never change a decision."""
    records = ((OWNER,json.loads(row[0])) for row in db.execute("SELECT body FROM receipts WHERE owner=?", (OWNER,)))
    pending = proposals(records)
    pending.update(_videos(db))
    _store_pending(db, now, pending, prune=True)
    impact.reconcile(db)


def _store_pending(db, now, pending, *, prune):
    known = {rid:(state,token) for rid,state,token in db.execute(
        "SELECT id,state,token FROM rule_candidates WHERE owner=?", (OWNER,))}
    for rid, body in pending.items():
        token = _hash(body)
        if rid in known and (known[rid][0]!="pending" or known[rid][1]==token):
            continue
        db.execute("""INSERT INTO rule_candidates(id,owner,project,mode,state,created_at,token,body)
                      VALUES(?,?,?,?,'pending',?,?,?) ON CONFLICT(id) DO UPDATE SET
                      token=excluded.token,body=excluded.body WHERE rule_candidates.state='pending'""",
                   (rid,OWNER,body["project_id"],body["mission_type"],now,token,_pack(body)))
    if prune:
        db.executemany("DELETE FROM rule_candidates WHERE id=? AND state='pending'",
                       ((rid,) for rid,(state,_) in known.items() if state=="pending" and rid not in pending))


def _open(path, *, write=False):
    path = Path(path)
    if (not path.is_file() or path.is_symlink() or path.parent.is_symlink()
            or path.stat().st_mode & 0o077 or path.parent.stat().st_mode & 0o077):
        raise RulesUnavailable()
    db=sqlite3.connect(path.as_uri()+("?mode=rw" if write else "?mode=ro"),uri=True,timeout=2 if write else .3)
    db.row_factory=sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    return db


def _revision(db):
    return db.execute("SELECT COALESCE(max(revision),0) FROM rule_decisions WHERE actor=?", (OWNER,)).fetchone()[0]


def _stamp(db):
    row=db.execute("SELECT synced_at FROM sync_state WHERE id=1").fetchone()
    if not row:
        return "unavailable",""
    age=(datetime.now(timezone.utc)-datetime.fromisoformat(row[0])).total_seconds()
    return ("ready" if 0 <= age <= 180 else "stale"),row[0]


def _read(row):
    body=json.loads(row["body"])
    if (body["id"]!=row["id"] or body["project_id"]!=row["project"] or body["mission_type"]!=row["mode"]
            or _hash(body)!=row["token"] or row["owner"]!=OWNER
            or _hash([OWNER,row["project"],row["mode"],body["pattern"],body["domain"],body["content"]])!=row["id"]):
        raise RulesUnavailable()
    return body


def list_rules(path, actor):
    if actor!=OWNER:
        raise RulesUnavailable()
    with closing(_open(path)) as db:
        db.execute("BEGIN")
        status,stamp=_stamp(db)
        items=[]
        for row in db.execute("SELECT * FROM rule_candidates WHERE owner=? ORDER BY created_at DESC, id", (actor,)):
            body=_read(row)
            body["kind"]=body.pop("pattern")
            for s in body["sources"]:
                s.pop("receipt_digest")
            items.append({**body, "impact":impact.public_report(db,row["id"]),
                          **{k:row[k] for k in ("state","created_at","decided_at","token","revision")}})
        return dict(status=status,synced_at=stamp,revision=_revision(db),items=items)


def _source(source,row):
    from .zhixing_receipts import project_records
    ids=[r["id"] for r in source.execute("""SELECT id FROM orchestration_missions
            WHERE owner_user_id=? AND project_id=? AND mission_type=? ORDER BY id""",
            (OWNER,row["project"],row["mode"])).fetchall()]
    return [(a,r) for n in range(0,len(ids),200) for a,r in project_records(source,ids[n:n+200])
            if a==OWNER and r["project_id"]==row["project"] and r["mission_type"]==row["mode"]]


def _record(db,body,action,revision,now):
    rid=body["id"]
    if action=="approve":
        edges=[("guides_domain",body["domain"]),("applies_to_project",body["project_id"]),
               ("applies_to_mode",body["mission_type"])]
        edges.extend(("derived_from",f"plan:{s['mission_id']}:{s['plan_version']}") for s in body["sources"])
        if body.get("video"):
            edges.append(("derived_from",f"video:sha256:{body['video']['sha256']}#{body['video']['span']}"))
        db.executemany("INSERT INTO ontology_edges VALUES(?,?,?)",((rid,*pair) for pair in edges))
    elif action=="revoke":
        db.execute("DELETE FROM ontology_edges WHERE rule_id=?", (rid,))
    state={"approve":"active","reject":"rejected","revoke":"revoked"}[action]
    db.execute("INSERT INTO rule_decisions(actor,rule_id,action,revision,decided_at,token,snapshot) VALUES(?,?,?,?,?,?,?)",
               (OWNER,rid,action,revision,now,_hash(body),_pack(body)))
    db.execute("UPDATE rule_candidates SET state=?,decided_at=?,revision=? WHERE id=?",
               (state,now,revision,rid))
    return state


def decide(path, source, actor, rid, action, token, revision):
    """Recheck the user's exact preview and its live sources. Publish or withdraw atomically."""
    if actor!=OWNER or action not in ("approve","reject","revoke",*impact.ACTIONS):
        raise ReviewConflict()
    with closing(_open(path,write=True)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        row=db.execute("SELECT * FROM rule_candidates WHERE owner=? AND id=?", (actor,rid)).fetchone()
        if (not row or row["state"]!=("pending" if action in ("approve","reject") else "active")
                or _revision(db)!=revision):
            raise ReviewConflict()
        body=_read(row)
        if action in impact.ACTIONS:
            return impact.decide(db,source,row,body,action,token,revision)
        if token!=row["token"]:
            raise ReviewConflict()
        if action=="approve":
            if _stamp(db)[0]!="ready":
                raise RulesUnavailable()
            records=_source(source,row)
            current=(dict(_videos(db)).get(rid) if body["pattern"] in VIDEO_KINDS else proposals(records).get(rid))
            if not current or _hash(current)!=token:
                raise ReviewConflict()
        now=datetime.now(timezone.utc).isoformat()
        revision+=int(action!="reject")
        state=_record(db,body,action,revision,now)
        if action=="approve":
            impact._save(db,rid,impact._build(db,body,[r for _,r in records]))
        else:
            impact.archive(db,rid,now,action)
        return {"state":state,"revision":revision,"id":rid}


def active_rules(path, actor, project, mode):
    """Read the private graph layer, never the candidates list. No fallback to unconfirmed text."""
    if actor!=OWNER or not project or mode not in ("document","software"):
        return None
    try:
        with closing(_open(path)) as db:
            db.execute("BEGIN")
            rows=db.execute("""SELECT c.* FROM rule_candidates c JOIN rule_decisions d ON d.rule_id=c.id
                       AND d.action='approve' AND d.token=c.token AND d.snapshot=c.body AND d.actor=c.owner
                       AND d.revision=c.revision
                       WHERE c.owner=? AND c.project=? AND c.mode=? AND c.state='active'
                       AND NOT EXISTS (SELECT 1 FROM rule_decisions x WHERE x.rule_id=c.id AND x.action='revoke')
                       AND EXISTS (SELECT 1 FROM ontology_edges e WHERE e.rule_id=c.id
                                      AND e.relation='applies_to_project' AND e.target=c.project)
                       ORDER BY c.revision""",(actor,project,mode))
            items=[]
            for row in rows:
                body=_read(row)
                items.append({"id":row["id"],"revision":row["revision"],"domain":body["domain"],"content":body["content"]})
            if items:
                return {"revision":_revision(db),"items":items}
    except (RulesUnavailable,OSError,sqlite3.Error,ValueError,KeyError,TypeError):
        return None
    return None
