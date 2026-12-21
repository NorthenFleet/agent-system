"""Versioned before/after observations for owner-reviewed Zhixing project rules."""
from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import datetime, timezone
from fractions import Fraction

SCHEMA = """
CREATE TABLE IF NOT EXISTS rule_effects (
    rule_id TEXT PRIMARY KEY REFERENCES rule_candidates(id) ON DELETE CASCADE,
    report TEXT NOT NULL, digest TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS effect_samples (
    rule_id TEXT NOT NULL REFERENCES rule_candidates(id) ON DELETE CASCADE,
    side TEXT NOT NULL CHECK(side IN ('before','after')),
    mission TEXT NOT NULL, version INTEGER NOT NULL, receipt_digest TEXT NOT NULL,
    PRIMARY KEY(rule_id,mission)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS effect_decisions (
    seq INTEGER PRIMARY KEY, actor TEXT NOT NULL, rule_id TEXT NOT NULL REFERENCES rule_candidates(id),
    action TEXT NOT NULL CHECK(action IN ('optimize','retire','dismiss')),
    token TEXT NOT NULL, revision INTEGER NOT NULL, decided_at TEXT NOT NULL,
    successor TEXT NOT NULL, report TEXT NOT NULL, UNIQUE(rule_id,token)
);
CREATE UNIQUE INDEX IF NOT EXISTS by_successor ON effect_decisions(successor) WHERE successor<>'';
"""

# Also support the standalone receipt worker, which imports services by filename.
if __package__:
    from . import zhixing_rules as rules
else:
    import zhixing_rules as rules

WINDOW=20
ACTIONS=("optimize","retire","dismiss")
FOCUS={"missing_proof":"完成但有步骤缺证的任务占比", "unbound":"证据未匹配当前批次的任务占比", "failure_chain":"失败后仍有待处理步骤的任务占比",
       "video/general":"参考指标 · 核验通过任务占比",
       "video/followup":"参考指标 · 受阻任务占比", "video/weekly":"参考指标 · 核验通过任务占比",
       "video/review":"参考指标 · 重试任务占比", "video/milestone":"参考指标 · 已完成且有步骤缺证的任务占全部样本比例",
       "compensation":"补偿未完成率", "gate_block":"验收阻断率","retry":"发生重试的任务比例",
       "independent_check":"多角色强制核验通过占比"}
CHECKS={
    "video/followup":"逐项列出当前阶段、责任角色、下一步和复查时间。先列受阻项，写明解除条件和复查依据。未知项标待核实，不自行派工。",
    "video/weekly":"按周初计划逐项关联本周验收回执，列出计划内通过数及分母。新增、缺证和跨周验收分列。无计划基线时不算达成率。",
    "video/review":"复盘时为每个未解决问题记录原因、改进动作、复验条件和复查时间。下次引用原问题及复验结果，缺证则继续跟踪。",
    "video/milestone":"里程碑并列原计划日、变更记录和实际验收日。偏差列出影响的后续节点，缺少同版验收回执时保留待验收。",
    "missing_proof":"开始前列出每步的验收项和取证方式，完成后逐项附上对应证据。缺证时标明缺失项、补验人和补验时间。",
    "unbound":"每次执行生成一张交付清单，逐项记录产物编号、版本、内容摘要值和执行批次。验收前按编号核对证据与清单，不一致时重新取证。",
    "failure_chain":"计划中逐步列出直接前置条件。失败时列出受影响的步骤、可独立继续的步骤和恢复所需的复验证据，复验通过后再恢复依赖项。",
    "compensation":"发生部分交付时，先核实外部操作的实际状态，逐项记录已完成、已补偿和待处理的事项。重试前复查待处理项，避免重复操作。",
    "gate_block":"将每项强制验收条件对应到具体步骤，执行前预检输入和证据来源。在交付前重新核对，列出失败项、负责人及复验结果。",
    "retry":"重试前先用最小样例复现上一次失败，明确本次调整和通过条件。每次尝试单独记录输入差异、结果和证据，不混用批次。",
    "independent_check":"交付与复核分工到不同角色，复核者按原始验收项独立核对产物指纹、批次和证据。交付清单中记录双方结论及差异。"
}


def _time(value):
    try:
        stamp=datetime.fromisoformat(value)
        return stamp.astimezone(timezone.utc) if stamp.tzinfo else None
    except (ValueError,TypeError,OverflowError):
        return None


def _eligible(r):
    return (r["current"] and r["approval_status"]=="approved"
            and (r["status"] in ("completed","failed") or
                 (r["status"]=="waiting_feedback" and r["verdict"]=="blocked"))
            and r["verdict"] in ("verified","pending","blocked"))


def _source(r):
    return dict(mission_id=r["mission_id"],plan_version=r["plan_version"],verdict=r["verdict"],
                evidence_count=sum(len(s["evidence"]) for s in r["steps"]),
                artifact_count=sum(len(s["artifacts"]) for s in r["steps"]),receipt_digest=rules._hash(r))


def _target(pattern, r):
    if pattern=="video/followup":
        return r["verdict"]=="blocked"
    if pattern in ("video/weekly","video/general"):
        return r["verdict"]=="verified"
    if pattern=="video/review":
        return any((s["attempt"] or 0)>1 for s in r["steps"])
    if pattern=="video/milestone":
        return "missing_proof" in rules._signals(r)
    if pattern.startswith("pair/"):
        return tuple(pattern.split("/")[1:]) in rules._pairs(r)
    return pattern in rules._signals(r)


def metrics(group,pattern):
    sources=[_source(r) for r in group]
    gates=[r["delivery"] for r in group if r["delivery"] and r["delivery"]["enforced"]
           and r["delivery"]["mode"] in ("strict","pilot") and r["delivery"]["status"] in ("pass","blocked","warning","fail","failed")]
    return dict(n=len(group),completed=sum(r["status"]=="completed" for r in group),
                verified=sum(r["verdict"]=="verified" for r in group),
                blocked=sum(r["verdict"]=="blocked" for r in group),
                retried=sum(any((s["attempt"] or 0)>1 for s in r["steps"]) for r in group),
                issue=sum(_target(pattern,r) for r in group),comparable=len(gates),
                pass_count=sum(g["accepted"] and g["status"]=="pass" and not g["blockers"] for g in gates),
                sources=sources)


def _proposal(body):
    pattern=body["pattern"]
    if pattern=="video/general":
        detail="执行前注明适用条件，交付时逐项记录本条的复核结果和例外依据。"
        return "" if detail in body["content"] or len(body["content"]+detail)>120 else body["content"]+detail
    first=CHECKS.get(pattern)
    if not first and pattern.startswith("pair/"):
        _,product,proof=pattern.split("/")
        first=f"为每份{product}逐项标明需要复核的内容，验收前核对{proof}与产物版本和批次。无法复现时列出未覆盖项并重新验证。"
    if not first:
        return ""
    if body["content"]==first:
        return first+"先在一个最小交付单元试行，确认复验记录可追溯后再用于其余单元。"
    return first


def assess(before,after,positive,overlap=0):
    """Review thresholds, not causal inference. Fractions avoid rounding at exact cutoffs."""
    if before["n"]<3 or after["n"]<5:
        return "observe",f"生效前有 {before['n']} 项，生效后有 {after['n']} 项。前期至少 3 项、后期至少 5 项后再提出调整建议。"
    def delta(field,base="n"):
        return Fraction(after[field],after[base])-Fraction(before[field],before[base])
    target=delta("issue")*(1 if positive else -1)
    finished,blocked,retry=delta("completed"),delta("blocked"),delta("retried")
    checked=min(before["comparable"],after["comparable"])
    passed=delta("pass_count","comparable") if checked else None
    execution_worse=finished<=Fraction(-1,5) or blocked>=Fraction(1,5)
    if (checked>=10 and execution_worse and passed<=Fraction(-1,5) and target<=0 and not overlap):
        return "retire","前后各有至少 10 项强制验收，验收通过率下降至少 20 个百分点，完成率下降或受阻率上升也达到 20 个百分点，规则目标未改善。建议核查是否淘汰。"
    reasons=[]
    if finished<=Fraction(-3,20):
        reasons.append("完成率下降至少 15 个百分点")
    if blocked>=Fraction(3,20):
        reasons.append("受阻率上升至少 15 个百分点")
    if retry>=Fraction(3,20):
        reasons.append("重试率上升至少 15 个百分点")
    if checked>=5 and passed<=Fraction(-3,20):
        reasons.append("强制验收通过率下降至少 15 个百分点")
    if target<0 or (target==0 and (after["n"]-after["issue"] if positive else after["issue"])>=2):
        reasons.append("规则目标未改善，仍有任务未达到预期")
    if reasons:
        return "optimize","，".join(reasons)+"。建议复核以下调整。"
    return "keep","现有对比没有达到优化或淘汰的条件，建议保留并持续跟踪。"


def _history(db,rid):
    start=db.execute("SELECT decided_at,revision FROM rule_decisions WHERE rule_id=? AND actor=? AND action='approve'",
                     (rid,rules.OWNER)).fetchone()
    prior=db.execute("SELECT rule_id FROM effect_decisions WHERE successor=? AND actor=?",(rid,rules.OWNER)).fetchone()
    return (start[0],start[1],prior[0] if prior else "") if start else ("",0,"")


def _matches(r,body,revision):
    graph=r["graph"]
    expected=dict(id=body["id"],revision=revision,content_hash=hashlib.sha256(body["content"].encode()).hexdigest())
    return graph["bound"] and body["id"] in graph.get("rules",[]) and expected in graph.get("rule_bindings",[])


def _cohorts(db,body,records,start,revision,prior):
    boundary=_time(start)
    if start and not boundary:
        raise rules.RulesUnavailable()
    if prior:
        old=db.execute("""SELECT snapshot,revision FROM rule_decisions
                          WHERE actor=? AND rule_id=? AND action='approve'""",(rules.OWNER,prior)).fetchone()
        if not old:
            raise rules.RulesUnavailable()
        old_body=json.loads(old[0])
    groups=[[],[]]
    excluded=0
    by_mission={r["mission_id"]:r for r in records if _eligible(r) and r["project_id"]==body["project_id"]
                and r["mission_type"]==body["mission_type"]}
    for r in by_mission.values():
        created=_time(r.get("created_at"))
        observed=_time(r.get("updated_at"))
        if not created or not observed or observed<created:
            excluded+=1
            continue
        last=max(created,observed,_time(r.get("plan_created_at")) or observed,
                 _time(r["source_stamp"][4]) or observed)
        if not boundary or last<boundary:
            if body["id"] in r["graph"].get("rules",[]) or (prior and not _matches(r,old_body,old[1])):
                excluded+=1
                continue
            groups[0].append((last,r))
        elif created>=boundary and _matches(r,body,revision):
            groups[1].append((last,r))
        else:
            excluded+=1
    return tuple([r for _,r in sorted(group,key=lambda x:(x[0],x[1]["mission_id"]),reverse=True)[:WINDOW]]
                 for group in groups)+(excluded,)


def _build(db,body,records):
    rid=body["id"]
    start,revision,prior=_history(db,rid)
    before,after,excluded=_cohorts(db,body,records,start,revision,prior)
    pattern=body["pattern"]
    positive=pattern.startswith("pair/") or pattern in ("independent_check","video/weekly","video/general")
    pre,post=metrics(before,pattern),metrics(after,pattern)
    focus=FOCUS.get(pattern,"同批次产物与证据配对通过占比")+("（越高越好）" if positive else "（越低越好）")
    proposed=""
    if not start:
        status,recommendation,reason="preview","observe","规则尚未生效。这里预览可对照的历史任务，生效后才计算实际采用的效果。"
    else:
        overlap=sum(len(r["graph"].get("rules",[]))>1 for r in after)
        recommendation,reason=assess(pre,post,positive,overlap)
        status="observing" if recommendation=="observe" else "sufficient"
        if overlap:
            reason+=f"其中 {overlap} 项同时采用其他项目规则，暂不建议淘汰。"
        if recommendation=="optimize":
            proposed=_proposal(body)
            if not proposed or db.execute("""SELECT 1 FROM rule_candidates WHERE owner=? AND project=?
                    AND mode=? AND id=?""",(rules.OWNER,body["project_id"],body["mission_type"],new_id(body,proposed))).fetchone():
                proposed=""
                recommendation,reason="observe","已尝试过同样的调整，继续收集结果，暂不重复提出。"
    if pattern.startswith("video/"):
        reason+=" 参考指标来自同项目同类任务回执，不能证明因果。请结合视频提案的验证方法复核。"
    report=dict(status=status,started_at=start,started_revision=revision,ended_at="",before=pre,after=post,excluded=excluded,
                recommendation=recommendation,reason=reason,proposed_content=proposed,prior_id=prior,
                successor_id="",change="由上一版规则优化而来，前期仅统计采用上一版的任务。" if prior else "",focus=focus)
    report["token"]=rules._hash([rid,revision,{k:v for k,v in report.items() if k!="excluded"}])
    if db.execute("SELECT 1 FROM effect_decisions WHERE rule_id=? AND token=? AND action='dismiss'",
                  (rid,report["token"])).fetchone():
        report.update(recommendation="dismissed",proposed_content="",reason="本批建议已暂不采纳，样本发生变化后会重新评估。")
    return report


def new_id(body,content):
    return rules._hash([rules.OWNER,body["project_id"],body["mission_type"],body["pattern"],body["domain"],content])


def _save(db,rid,report):
    digest=rules._hash(report)
    db.execute("""INSERT INTO rule_effects(rule_id,report,digest) VALUES(?,?,?) ON CONFLICT(rule_id)
                  DO UPDATE SET report=excluded.report,digest=excluded.digest WHERE rule_effects.digest<>excluded.digest""",
               (rid,rules._pack(report),digest))
    db.execute("DELETE FROM effect_samples WHERE rule_id=?",(rid,))
    db.executemany("INSERT INTO effect_samples VALUES(?,?,?,?,?)",
                    ((rid,side,s["mission_id"],s["plan_version"],s["receipt_digest"])
                     for side in ("before","after") for s in report[side]["sources"]))


def _load(db,rid):
    row=db.execute("SELECT report,digest FROM rule_effects WHERE rule_id=?",(rid,)).fetchone()
    if row:
        report=json.loads(row[0])
        if rules._hash(report)!=row[1]:
            raise rules.RulesUnavailable()
        return report


def public_report(db,rid):
    report=_load(db,rid)
    if report:
        for key in ("before","after"):
            for s in report[key]["sources"]:
                s.pop("receipt_digest",None)
    return report


def archive(db,rid,now,action,successor=""):
    report=_load(db,rid)
    if report:
        change={"optimize":"已确认优化，旧版停止用于新任务。","retire":"已确认淘汰，保留历史效果与审核记录。",
                "revoke":"已手动撤回，保留当时的效果对比。","reject":"候选已驳回，没有生效。"}[action]
        report.update(status="archived",ended_at=now,recommendation="archived",proposed_content="",
                      reason=report["reason"],change=change,successor_id=successor)
        _save(db,rid,report)


def reconcile(db):
    """Atomically materialize only owner-scoped, currently applicable comparisons."""
    grouped={}
    for project,raw in db.execute("SELECT project,body FROM receipts WHERE owner=?",(rules.OWNER,)):
        grouped.setdefault(project,[]).append(json.loads(raw))
    cur=db.cursor()
    cur.row_factory=sqlite3.Row
    for row in cur.execute("SELECT * FROM rule_candidates WHERE owner=? AND state IN ('pending','active')",(rules.OWNER,)):
        body=rules._read(row)
        report=_build(db,body,grouped.get(row["project"],[]))
        if _load(db,row["id"])!=report:
            _save(db,row["id"],report)


def decide(db,source,row,body,action,token,revision):
    """All mutations share the graph's existing BEGIN IMMEDIATE and single reviewer check."""
    if rules._stamp(db)[0]!="ready":
        raise rules.RulesUnavailable()
    rid=body["id"]
    report=_load(db,rid)
    if (not report or report["token"]!=token or report["recommendation"] not in ("optimize","retire")
            or action not in ("dismiss",report["recommendation"])):
        raise rules.ReviewConflict()
    current=[r for _,r in rules._source(source,row)]
    fresh=_build(db,body,current)
    if fresh["token"]!=token or fresh["recommendation"]!=report["recommendation"]:
        raise rules.ReviewConflict()
    now=datetime.now(timezone.utc).isoformat()
    successor=""
    if action=="optimize":
        successor=new_id(body,report["proposed_content"])
        if not report["proposed_content"] or db.execute("SELECT 1 FROM rule_candidates WHERE id=?",(successor,)).fetchone():
            raise rules.ReviewConflict()
    revision+=int(action!="dismiss")
    db.execute("""INSERT INTO effect_decisions(actor,rule_id,action,token,revision,decided_at,successor,report)
                  VALUES(?,?,?,?,?,?,?,?)""",(rules.OWNER,rid,action,token,revision,now,successor,rules._pack(report)))
    if action=="dismiss":
        _save(db,rid,_build(db,body,current))
        return dict(state="active",id=rid,revision=revision)
    rules._record(db,body,"revoke",revision,now)
    archive(db,rid,now,action,successor)
    if successor:
        post=report["after"]
        replacement={**body,"id":successor,"content":report["proposed_content"],
                     "reason":report["reason"],"count":post["n"],"total":post["n"],"sources":post["sources"]}
        if body.get("video"):
            # Keep the source clip separate. The decision stores the observed cohort in full.
            replacement.update(sources=[], count=0, total=0)
        db.execute("""INSERT INTO rule_candidates(id,owner,project,mode,state,created_at,token,body)
                      VALUES(?,?,?,?,'pending',?,?,?)""",(successor,rules.OWNER,row["project"],row["mode"],
                                                         now,rules._hash(replacement),rules._pack(replacement)))
        rules._record(db,replacement,"approve",revision,now)
        db.execute("INSERT INTO ontology_edges VALUES(?,?,?)",(successor,"supersedes","rule:"+rid))
        _save(db,successor,_build(db,replacement,current))
    return dict(state="active" if successor else "revoked",id=successor or rid,revision=revision)
