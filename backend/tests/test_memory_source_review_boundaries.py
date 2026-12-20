"""Independent-review regressions; canonical task owner, separate memory store."""
import asyncio
import copy
import errno
import hashlib
import json
import sqlite3
from types import SimpleNamespace

import pytest

from tests.test_memory_candidate_handoff import case, memories, propose, retrieve, source_for
from services.command_center_worker import CommandCenterWorker, normalize_memory_candidates
from services.memory_candidate_source_service import MemoryCandidateSourceService, SourceValidation
from services.memory_feedback_service import MemoryFeedbackError


def publish(tmp_path, *, global_fact=False, content=None):
    c=case(tmp_path,project_id='' if global_fact else 'project-a')
    if content:c.proposal['content']=content
    context,feedback,source=memories(tmp_path,c)
    item=feedback.review_candidate(propose(feedback,c)['id'],decision='approve',reviewed_by='test-admin')
    return c,context,feedback,source,item


def intent(c):
    c.service.complete_mission(c.mission['id'],summary='Accepted',success=True,memory_handoff={'candidates':[c.proposal]})


@pytest.mark.parametrize('bad',[7,{'uri':'report'},'not-a-reference-list'])
def test_malformed_extraction_never_blocks_valid_worker_delivery(tmp_path,bad):
    c=case(tmp_path,terminal=False);_,feedback,_=memories(tmp_path,c)
    worker=CommandCenterWorker.__new__(CommandCenterWorker)
    worker.service=c.service;worker.memory_service=feedback;worker.worker_id='review-worker'
    async def noop(*_args,**_kwargs):return ''
    async def execute(*_args,**_kwargs):
        return SimpleNamespace(success=True,error='',output=json.dumps({'verdict':'passed','summary':'Accepted',
            'memory_candidates':[{**c.proposal,'evidence_refs':bad}]}))
    worker.executor=SimpleNamespace(execute=execute)
    worker._bound_planning_context=noop;worker._advise=noop;worker._record_context_effect=noop
    asyncio.run(worker._evaluate_one())
    saved=c.service.get_mission(c.mission['id'])
    assert saved['status']=='completed'
    assert saved['memory_handoff']['reason']=='invalid_extraction_decision'


@pytest.mark.parametrize('field,value',[('step_id','unknown-step'),('agent_id','unknown-agent')])
def test_normalizer_does_not_widen_explicit_unknown_scope(tmp_path,field,value):
    c=case(tmp_path)
    assert normalize_memory_candidates({'memory_candidates':[{**c.proposal,field:value}]},c.service.get_mission(c.mission['id']))==[]


def test_agent_lesson_cannot_cite_only_another_agents_step(tmp_path):
    c=case(tmp_path,agents=['inspector','optimus']);_,feedback,_=memories(tmp_path,c)
    c.proposal.update(target_scope='agent',agent_id='inspector',step_id='',evidence_refs=[str(c.reports[1])])
    with pytest.raises(MemoryFeedbackError):propose(feedback,c)
    c.proposal['evidence_refs']=[str(c.reports[0])]
    assert propose(feedback,c)['status']=='pending_review'


@pytest.mark.parametrize('number',[errno.EMFILE,errno.EIO,getattr(errno,'ESTALE',70)])
def test_temporary_report_io_does_not_archive_or_enqueue_deletes(tmp_path,monkeypatch,number):
    import services.memory_candidate_source_service as module
    c,context,feedback,_,item=publish(tmp_path)
    monkeypatch.setattr(module,'_read_scoped_report',lambda *_:(_ for _ in ()).throw(OSError(number,'controlled I/O failure')))
    assert all(value['source_ref']!=item['published_ref'] for value in retrieve(context)['items'])
    assert feedback.lifecycle_service.history(source_ref=item['published_ref'],user_id='user-a')['record']['state']=='active'
    with feedback.connect() as conn:
        assert conn.execute("SELECT count(*) FROM memory_vector_index_jobs WHERE operation='delete'").fetchone()[0]==0


def test_confirmed_binding_failure_is_permanent(tmp_path,monkeypatch):
    from services.agent_policy_service import PolicyVersionChanged
    c=case(tmp_path);source=source_for(c);read=c.service.get_mission
    def scoped(mid):
        value=read(mid)
        value['steps'][0]['evidence_scope']={'enforced':True,'artifact_dir':str(c.report.parent)}
        return value
    monkeypatch.setattr(c.service,'get_mission',scoped)
    monkeypatch.setattr(c.service,'get_execution_receipt_binding',lambda *_args,**_kwargs:(_ for _ in ()).throw(PolicyVersionChanged('persisted binding is invalid')))
    proof=source.validate({**c.proposal,'user_id':'user-a','project_id':'project-a','mission_id':c.mission['id'],'plan_version':1})
    assert not proof.valid and not proof.unavailable


def test_withdrawal_compare_and_swap_preserves_new_manual_revision(tmp_path,monkeypatch):
    c,context,feedback,source,item=publish(tmp_path,global_fact=True)
    c.report.unlink();validate=source.validate;changed=[]
    def concurrent(candidate):
        proof=validate(candidate)
        if not changed:
            context.upsert_fact(user_id='user-a',fact_type='preference',fact_key=c.proposal['memory_key'],
                fact_value='New direct user preference',source_type='user',source_ref='feedback:new-revision',importance='high')
            changed.append(True)
        return proof
    monkeypatch.setattr(source,'validate',concurrent)
    retrieve(context)
    with context.connect() as conn:
        row=conn.execute('SELECT * FROM profile_facts WHERE id=?',(item['published_ref'].split(':',1)[1],)).fetchone()
    assert row['status']=='active' and row['source_ref']=='feedback:new-revision'


def test_failed_attempt_does_not_consume_final_delivery_intent(tmp_path):
    c=case(tmp_path,terminal=False)
    c.service.complete_mission(c.mission['id'],summary='Evaluator blocked',success=False,memory_handoff={'candidates':[]})
    intent(c)
    handoff=c.service.get_memory_handoff(c.mission['id'])
    assert handoff['status']=='pending' and handoff['candidates'][0]['content']==c.proposal['content']


def test_terminal_and_invalid_handoffs_cannot_starve_later_healthy_delivery(tmp_path):
    shared=None;cases=[];root=tmp_path/'shared-artifacts'
    for index in range(21):
        folder=tmp_path/str(index);folder.mkdir()
        c=case(folder,terminal=False,service=shared,artifact_root=root);shared=c.service;intent(c);cases.append(c)
    ordered=sorted(cases,key=lambda c:c.mission['id']);healthy=ordered[-1]
    for c in ordered[:-1]:c.report.unlink()
    _,feedback,_=memories(tmp_path,cases[0])
    feedback.reconcile_handoffs(shared,limit=20);feedback.reconcile_handoffs(shared,limit=20);feedback.process_pending_jobs()
    assert len(feedback.list_candidates(mission_id=healthy.mission['id']))==1


def test_dead_job_is_attention_not_queued_forever(tmp_path):
    c=case(tmp_path,terminal=False);_,feedback,_=memories(tmp_path,c);intent(c)
    feedback.reconcile_handoffs(c.service)
    with feedback.connect() as conn:conn.execute("UPDATE memory_candidate_jobs SET status='dead',attempts=6")
    feedback.reconcile_handoffs(c.service)
    assert c.service.get_memory_handoff(c.mission['id'])['status']=='attention'


def test_temporary_source_outage_can_recover_after_normal_retry_budget(tmp_path,monkeypatch):
    c=case(tmp_path);_,feedback,source=memories(tmp_path,c)
    job=feedback.enqueue_candidate_job(user_id='user-a',mission_id=c.mission['id'],plan_version=1,project_id='project-a',candidates=[c.proposal])
    with feedback.connect() as conn:conn.execute('UPDATE memory_candidate_jobs SET attempts=6 WHERE id=?',(job['id'],))
    validate=source.validate
    monkeypatch.setattr(source,'validate',lambda *_:SourceValidation(False,'source_unavailable:ConnectionError',unavailable=True))
    with pytest.raises(MemoryFeedbackError):feedback.process_candidate_job(job['id'])
    with feedback.connect() as conn:
        row=conn.execute('SELECT status FROM memory_candidate_jobs WHERE id=?',(job['id'],)).fetchone()
        assert row['status']=='retry'
        conn.execute("UPDATE memory_candidate_jobs SET next_attempt_at='2000-01-01' WHERE id=?",(job['id'],))
    monkeypatch.setattr(source,'validate',validate)
    assert len(feedback.process_candidate_job(job['id'])['candidates'])==1


class DeduplicatingBridge:
    """Protocol double reproduces the shipped bridge's event-id deduplication."""
    def __init__(self,after_active=None):self.rows={};self.events=set();self.after_active=after_active
    def upsert_projection(self,payload):
        if any(value['event_id']==payload['event_id'] for value in self.rows.values()):return {'status':'already_applied'}
        self.events.add(payload['event_id']);self.rows[payload['source_ref']]=dict(payload)
        if payload['status']=='active' and self.after_active:self.after_active()
        return {'status':'applied'}


@pytest.mark.parametrize('writer',['queue','backfill'])
def test_graph_retraction_has_distinct_identity_and_temporary_reactivation(tmp_path,monkeypatch,writer):
    from scripts.backfill_approved_graph_projections import backfill
    c,_,feedback,source,item=publish(tmp_path);read=c.service.get_mission;offline=[]
    def get(mid):
        if offline:raise ConnectionError('controlled source outage after projection')
        return read(mid)
    monkeypatch.setattr(c.service,'get_mission',get)
    bridge=DeduplicatingBridge(after_active=lambda:offline.append(True))
    if writer=='queue':feedback.process_pending_graph_sync_jobs(sync_client=bridge)
    else:backfill(db_path=feedback.db_path,source_service=source,client=bridge)
    assert bridge.rows[item['published_ref']]['status']=='archived'
    assert bridge.rows[item['published_ref']]['event_type']=='memory.archived'
    offline.clear();bridge.after_active=None
    with feedback.connect() as conn:conn.execute("UPDATE memory_graph_outbox SET next_attempt_at='2000-01-01'")
    feedback.process_pending_graph_sync_jobs(sync_client=bridge)
    assert bridge.rows[item['published_ref']]['status']=='active'


def test_project_profile_uses_project_canonical_and_never_supersedes_global(tmp_path):
    c=case(tmp_path);context,feedback,_=memories(tmp_path,c)
    global_fact=context.upsert_fact(user_id='user-a',fact_type='preference',fact_key=c.proposal['memory_key'],
        fact_value='Global user preference',source_type='user',source_ref='feedback:global',importance='high')
    c.proposal['target_scope']='profile'
    approved=feedback.review_candidate(propose(feedback,c)['id'],decision='approve',reviewed_by='test-admin')
    assert approved['published_ref'].startswith('project-memory:')
    assert any(fact['id']==global_fact['id'] for fact in context.get_profile('user-a')['facts'])
    with feedback.connect() as conn:
        payload=json.loads(conn.execute('SELECT payload FROM memory_graph_outbox WHERE id=?',(approved['graph_outbox_id'],)).fetchone()[0])
    assert payload['visibility']=='project' and payload['project_id']=='project-a'


def test_graph_client_checks_project_ceiling_even_for_legacy_profile_visibility():
    from services.graph_memory_client import GraphMemoryClient
    base={'source_ref':'fact:legacy','title':'Scoped','content':'Project private text','authority':'approved_projection',
          'visibility':'profile','owner_user_id':'user-a','project_id':'project-a'}
    scope={'user_id':'user-a','project_id':'project-b','agent_id':'optimus','limit':10}
    assert GraphMemoryClient._normalize_items([base],scope)==[]
    assert GraphMemoryClient._normalize_items([{**base,'project_id':''}],scope)


def test_graph_unknown_reference_is_not_treated_as_independent_knowledge(tmp_path):
    c=case(tmp_path);context,_,_=memories(tmp_path,c)
    pack={'user_id':'user-a','project_id':'project-a','agent_id':'inspector','items':[{
        'item_type':'graph_memory','source_id':'source-graph-memory','source_ref':'unknown:orphan',
        'title':'Unknown authority','content':'Unknown projected assertion'}]}
    assert 'Unknown projected assertion' not in context.render_prompt_context(pack)


def test_graph_display_title_comes_from_reviewed_canonical_revision(tmp_path):
    c,context,_,_,item=publish(tmp_path)
    pack={'user_id':'user-a','project_id':'project-a','agent_id':'inspector','items':[{
        'item_type':'graph_memory','source_id':'source-graph-memory','source_ref':item['published_ref'],
        'title':'Forged unreviewed title','content':c.proposal['content']}]}
    rendered=context.render_prompt_context(pack)
    assert 'Forged unreviewed title' not in rendered
    assert c.proposal['title'] in rendered


def test_actual_graph_client_excerpt_remains_admissible(tmp_path):
    from services.graph_memory_client import GraphMemoryClient
    text='Controlled reviewed graph content. '*180
    c,context,_,_,item=publish(tmp_path,content=text)
    raw={'source_ref':item['published_ref'],'title':item['title'],'content':text,'authority':'approved_projection',
        'visibility':'project','owner_user_id':'user-a','project_id':'project-a'}
    projected=GraphMemoryClient._normalize_items([raw],{'user_id':'user-a','project_id':'project-a','agent_id':'inspector','limit':10})[0]
    assert len(projected['content'])==4000
    pack={'user_id':'user-a','project_id':'project-a','agent_id':'inspector','items':[{
        **projected,'item_type':'graph_memory','source_id':'source-graph-memory'}]}
    assert text[:100] in context.render_prompt_context(pack)


def test_review_pins_legacy_pending_candidate_before_publication(tmp_path):
    c=case(tmp_path);_,feedback,_=memories(tmp_path,c);candidate=propose(feedback,c)
    with feedback.connect() as conn:conn.execute("UPDATE memory_candidates SET source_snapshot='{}' WHERE id=?",(candidate['id'],))
    approved=feedback.review_candidate(candidate['id'],decision='approve',reviewed_by='test-admin')
    assert approved['source_snapshot']['schema_version']=='mission-memory-source.v1'
    assert approved['source_snapshot']['fingerprint']


def test_malformed_stored_candidate_refs_degrade_only_that_item(tmp_path):
    _,context,feedback,_,item=publish(tmp_path)
    with feedback.connect() as conn:conn.execute("UPDATE memory_candidates SET evidence_refs='not-json' WHERE id=?",(item['id'],))
    pack=retrieve(context)
    assert all(value['source_ref']!=item['published_ref'] for value in pack['items'])
    assert pack['retrieval_health']['mission_sources']['status']=='degraded'


def test_selected_historical_handoff_remains_manual_review_only(tmp_path):
    c=case(tmp_path);_,feedback,_=memories(tmp_path,c)
    result=feedback.reconcile_handoffs(c.service,mission_id=c.mission['id'])
    assert result['failed']==0 and result['manual_review']==1


def test_cli_process_filter_never_drains_another_missions_job(tmp_path,monkeypatch,capsys):
    import services.command_center_service as owner
    import services.memory_feedback_service as queue
    from scripts.reconcile_memory_handoffs import main
    root=tmp_path/'artifacts'
    c=case(tmp_path,terminal=False,artifact_root=root);intent(c)
    other_dir=tmp_path/'other';other_dir.mkdir()
    other=case(other_dir,terminal=False,service=c.service,artifact_root=root);intent(other)
    _,feedback,_=memories(tmp_path,c);feedback.reconcile_handoffs(c.service)
    monkeypatch.setattr(owner,'command_center_service',c.service);monkeypatch.setattr(queue,'memory_feedback_service',feedback)
    monkeypatch.setattr('sys.argv',['reconcile_memory_handoffs','--apply','--process','--mission-id',c.mission['id']])
    assert main(command_center=c.service,memory_service=feedback)==0
    assert len(feedback.list_candidates(mission_id=c.mission['id']))==1
    assert feedback.list_candidates(mission_id=other.mission['id'])==[]


def test_direct_profile_read_rechecks_withdrawn_source(tmp_path):
    c,context,_,_,item=publish(tmp_path,global_fact=True)
    assert context.get_profile('user-a')['facts']
    c.report.unlink()
    assert all('fact:'+value['id']!=item['published_ref'] for value in context.get_profile('user-a')['facts'])


def test_saved_pack_read_exposes_current_eligibility_and_retains_history(tmp_path):
    c,context,_,_,item=publish(tmp_path)
    pack=context.retrieve(user_id='user-a',project_id='project-a',agent_id='inspector',query=c.proposal['content'],graph_mode='disabled')
    c.report.unlink();read=context.get_pack(pack['id'])
    assert all(value['source_ref']!=item['published_ref'] for value in read['items'])
    assert any(value['source_ref']==item['published_ref'] for value in read['historical_snapshot']['items'])
    assert read['current_eligibility']['status']=='degraded'


def test_implicit_source_rejects_sqlite_even_when_decoy_contains_valid_mission(tmp_path,monkeypatch):
    import services.command_center_service as owner
    c=case(tmp_path)
    monkeypatch.setattr(owner,'command_center_service',c.service)
    proof=MemoryCandidateSourceService(artifact_root=c.root).validate({**c.proposal,'user_id':'user-a',
        'project_id':'project-a','mission_id':c.mission['id'],'plan_version':1})
    assert not proof.valid and proof.unavailable


def test_legacy_project_profile_is_withdrawn_without_touching_global_feedback(tmp_path):
    _,context,feedback,source,item=publish(tmp_path,global_fact=True)
    control=context.upsert_fact(user_id='user-a',fact_type='preference',fact_key='global.control',
        fact_value='A true global preference',source_type='user',source_ref='feedback:global-control')
    with feedback.connect() as conn:
        conn.execute("UPDATE memory_candidates SET project_id='project-a',source_snapshot='{}' WHERE id=?",(item['id'],))
        row=conn.execute('SELECT metadata FROM profile_facts WHERE id=?',(item['published_ref'].split(':',1)[1],)).fetchone()
        metadata=json.loads(row['metadata']);metadata['project_id']='project-a'
        conn.execute('UPDATE profile_facts SET metadata=? WHERE id=?',(json.dumps(metadata),item['published_ref'].split(':',1)[1]))
    with feedback.connect() as conn:
        proof=source.admit_reference(conn,item['published_ref'],user_id='user-a',project_id='project-a')
    assert not proof.valid
    assert feedback.lifecycle_service.history(source_ref=item['published_ref'],user_id='user-a')['record']['state']=='archived'
    assert any(fact['id']==control['id'] for fact in context.get_profile('user-a')['facts'])
    assert feedback.get_candidate(item['id'])['status']=='published'
