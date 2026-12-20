"""Retirement, guardrail and sample definitions. No live credentials or service calls."""
from contextlib import closing
import sqlite3
import pytest
from services import zhixing_receipts as zx
from services import zhixing_impact as fx
from tests.test_zhixing_rules import _candidate, _decide, _guidance, _mission, sandbox
from tests.test_zhixing_impact import _complete, _sync, _review, _now


def _gated(service, i, *, blocked=False):
    mid=_complete(service,key=f"impact-example-{i}")
    with service.connect() as db:
        db.execute("""INSERT INTO mission_acceptance_gates
            (id,mission_id,plan_version,step_id,gate_type,mode,enforced,status,accepted,score,evaluated_by,evaluated_at)
            VALUES(?,?,1,'','delivery_evidence','strict',1,?,?,?,'verifier',?)""",
            (f"delivery-{mid}",mid,"blocked" if blocked else "pass",int(not blocked),0 if blocked else 100,_now().isoformat()))


def test_retirement_is_owner_decided_and_traceable(sandbox):
    client,service=sandbox
    for i in range(10):
        _gated(service,i)
    _sync(service)
    rule,v=_candidate(client)
    assert _decide(client,rule,v).status_code==200
    for i in range(10,20):
        _gated(service,i,blocked=i<13)
    _sync(service)
    rule,v=_candidate(client)
    report=rule["impact"]
    assert report["recommendation"]=="retire" and report["proposed_content"]==""
    assert report["before"]["pass_count"]==10 and report["after"]["pass_count"]==7
    assert report["after"]["blocked"]==3 and report["after"]["verified"]==0
    assert rule["content"] in _guidance(_mission(service))
    assert _review(client,rule,v,"optimize").status_code==409
    assert _review(client,rule,v,"retire").status_code==200
    assert _review(client,rule,v,"retire").status_code==409
    assert rule["content"] not in _guidance(_mission(service))
    old,rev=_candidate(client)
    assert old["state"]=="revoked" and old["impact"]["status"]=="archived" and rev==v+1
    _sync(service)
    assert _candidate(client)[0]["impact"]==old["impact"]
    with closing(sqlite3.connect(zx.STORE)) as db:
        assert db.execute("select count(*) from effect_samples where rule_id=?", (rule["id"],)).fetchone()[0]==20
        assert db.execute("select action from effect_decisions where rule_id=?",(rule["id"],)).fetchone()==("retire",)
        assert db.execute("pragma foreign_key_check").fetchall()==[]


def test_observation_without_enforcement_not_counted():
    row=dict(mission_id="test",plan_version=1,verdict="pending",status="completed",steps=[],
             delivery=dict(mode="pilot",status="pass",accepted=True,enforced=False,blockers=[]))
    m=fx.metrics([row],"gate_block")
    assert (m["n"],m["completed"],m["comparable"],m["pass_count"])==(1,1,0,0)


def test_direction_and_retirement_thresholds():
    base=dict(n=10,completed=10,blocked=0,retried=0,issue=5,comparable=10,pass_count=10)
    worse=dict(base,blocked=2,pass_count=8)
    assert fx.assess(base,worse,False)[0]=="retire"
    assert fx.assess(base,worse,False,1)[0]=="optimize"
    for change in (dict(comparable=0,pass_count=0),dict(blocked=1),dict(pass_count=9),dict(issue=0)):
        assert fx.assess(base,{**worse,**change},False)[0]!="retire"
    assert fx.assess(base,dict(base,issue=8),True)[0]=="keep"
    assert fx.assess(base,dict(base,issue=8),False)[0]=="optimize"
    assert fx.assess(base,dict(base,n=4),False)[0]=="observe"


def test_window_keeps_only_latest_distinct_eligible_missions(sandbox):
    client,service=sandbox
    for i in range(22):
        _complete(service,key="baseline-"+str(i))
    _sync(service)
    rule,_=_candidate(client)
    sources=rule["impact"]["before"]["sources"]
    assert len(sources)==20 and len({s["mission_id"] for s in sources})==20
    assert rule["impact"]["after"]["n"]==0
