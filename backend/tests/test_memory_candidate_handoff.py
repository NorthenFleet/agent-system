"""T05: real canonical mission and separate memory SQLite stores; no model or business messages."""
import asyncio
import copy
import hashlib
import json
import sqlite3
from types import SimpleNamespace

import pytest

from services.command_center_service import CommandCenterService
from services.command_center_worker import CommandCenterWorker, normalize_plan
from services.context_retrieval_service import ContextRetrievalService
from services.execution_contract_ids import contract_items
from services.memory_feedback_service import MemoryFeedbackError, MemoryFeedbackService


def case(tmp_path, *, terminal=True, failed=False, service=None, project_id='project-a', agents=None, artifact_root=None):
    service=service or CommandCenterService(str(tmp_path/'missions.db'))
    mission=service.create_mission(objective='Controlled source verification',requested_by='user-a',
        profile_user_id='user-a',project_id=project_id,context={'business_flow_key':'general'})
    service.claim_planning_mission('test-planner')
    specs=[{'title':'Controlled report '+str(index),'description':'Generate a synthetic local verification report',
        'task_type':'testing','agent_id':agent,'risk_class':'L1','side_effect':False,'max_attempts':1,
        'required_tools':['test_runner'],'evidence_required':['test_output'],'acceptance_criteria':['Probe passed'],
        'output_contract':{'artifact_types':['test_report'],'required_fields':['summary','evidence_refs']}}
        for index,agent in enumerate(agents or ['inspector'])]
    plan=normalize_plan({'summary':'Verify a physical report','risk_level':'low','steps':specs},mission['objective'])
    service.save_plan(mission['id'],plan);service.approve(mission['id'],decided_by='test-admin');service.activate_approved_missions()
    steps=service.claim_ready_steps('test-runner',limit=10)
    root=artifact_root or tmp_path/'artifacts';reports=[]
    for step in steps:
        folder=root/mission['id']/'v1'/step['id'];folder.mkdir(parents=True)
        report=folder/'probe.txt';report.write_text('Controlled provenance probe: 1 passed',encoding='utf-8');reports.append(report)
        payload={'success':not failed,'outcome':'failed' if failed else 'succeeded',
            'summary':'Controlled provenance probe failed' if failed else 'Controlled provenance probe passed','tools_used':['exec'],
            'artifacts':[{'artifact_key':'probe','artifact_type':'test_report','uri':str(report),'content_hash':hashlib.sha256(report.read_bytes()).hexdigest()}],
            'evidence':[{'requirement_id':contract_items(step,'evidence_required')[0]['id'],'evidence_type':'test_output',
                'source_ref':str(report),'summary':'1 passed','artifact_key':'probe','metadata':{'requirement_id':contract_items(step,'evidence_required')[0]['id']}}],
            'acceptance_results':[{'criterion_id':contract_items(step,'acceptance_criteria')[0]['id'],'criterion':'Probe passed',
                'status':'fail' if failed else 'pass','evidence_refs':[str(report)]}]}
        completed=service.complete_step(step['id'],result=payload,success=not failed,actor=step['agent_id'],lease_token=step['lease_token'])
        assert completed['status']==('failed' if failed else 'completed')
    if terminal:service.complete_mission(mission['id'],summary='Controlled delivery failed' if failed else 'Controlled delivery accepted',success=not failed)
    step=steps[0];report=reports[0]
    proposal={'target_scope':'project' if project_id else 'profile','memory_type':'lesson','memory_key':'controlled.provenance',
        'title':'Controlled provenance','content':'Controlled provenance probe requires a physical verified report.',
        'importance':'high','confidence':0.9,'step_id':step['id'],'agent_id':step['agent_id'],'evidence_refs':[str(report)]}
    return SimpleNamespace(service=service,mission=mission,step=step,steps=steps,report=report,reports=reports,root=root,proposal=proposal)


def source_for(c):
    # Import inside the test path so absence is a feature failure, not a collection error.
    from services.memory_candidate_source_service import MemoryCandidateSourceService
    return MemoryCandidateSourceService(command_center=c.service, artifact_root=c.root)


def memories(tmp_path, c):
    source = source_for(c)
    context = ContextRetrievalService(str(tmp_path/'memory.db'), memory_root=str(tmp_path/'empty-memory'),
        workspace_root=str(tmp_path/'empty-workspaces'), knowledge_search=lambda *_:{'nodes':[],'total':0}, source_service=source)
    context.upsert_profile(user_id='user-a', display_name='Controlled user')
    return context, MemoryFeedbackService(context.db_path, source_service=source), source


def propose(feedback, c, **overrides):
    kwargs = {'user_id':'user-a','mission_id':c.mission['id'],'plan_version':1,'project_id':c.mission.get('project_id') or '', 'candidates':[copy.deepcopy(c.proposal)]}
    kwargs.update(overrides)
    return feedback.create_candidates(**kwargs)[0]


def retrieve(context, **scope):
    return context.retrieve(user_id='user-a',project_id='project-a',agent_id='inspector',query='controlled provenance physical report',persist=False,graph_mode='disabled',**scope)


def test_valid_delivery_is_pending_until_admin_approves(tmp_path):
    c=case(tmp_path);context,feedback,source=memories(tmp_path,c);candidate=propose(feedback,c)
    assert candidate['status']=='pending_review'
    assert not any(item['source_ref'].startswith('project-memory:') for item in retrieve(context)['items'])
    approved=feedback.review_candidate(candidate['id'],decision='approve',reviewed_by='test-admin')
    assert approved['status']=='published'
    assert source.validate(approved).valid
    assert approved['source_snapshot']['schema_version']=='mission-memory-source.v1'
    assert any(item['source_ref']==approved['published_ref'] for item in retrieve(context)['items'])


@pytest.mark.parametrize('mutation',['missing_evidence','missing_source','hash','plan','cross_user','cross_project','cross_agent','missing_mission'])
def test_invalid_or_out_of_scope_sources_cannot_create_candidates(tmp_path,mutation):
    c=case(tmp_path);_,feedback,_=memories(tmp_path,c);overrides={}
    if mutation=='missing_evidence':c.proposal['evidence_refs']=[]
    elif mutation=='missing_source':c.report.unlink()
    elif mutation=='hash':c.report.write_text('Changed after approval',encoding='utf-8')
    elif mutation=='plan':overrides['plan_version']=0
    elif mutation=='cross_user':overrides['user_id']='user-b'
    elif mutation=='cross_project':overrides['project_id']='project-b'
    elif mutation=='cross_agent':c.proposal.update(target_scope='agent',agent_id='unrelated-agent')
    elif mutation=='missing_mission':overrides['mission_id']='mission-does-not-exist'
    with pytest.raises(MemoryFeedbackError):propose(feedback,c,**overrides)
    assert feedback.list_candidates(user_id='user-a')==[]


def test_changed_source_blocks_review_and_does_not_publish(tmp_path):
    c=case(tmp_path);context,feedback,_=memories(tmp_path,c);candidate=propose(feedback,c)
    c.report.write_text('Changed before review',encoding='utf-8')
    with pytest.raises(MemoryFeedbackError):feedback.review_candidate(candidate['id'],decision='approve',reviewed_by='test-admin')
    assert feedback.get_candidate(candidate['id'])['status']=='pending_review'
    assert not any(item['source_ref'].startswith('project-memory:') for item in retrieve(context)['items'])


def test_source_change_during_publication_rolls_back_canonical_and_outboxes(tmp_path,monkeypatch):
    c=case(tmp_path);context,feedback,_=memories(tmp_path,c);candidate=propose(feedback,c);publish=feedback._publish
    def changed(*args,**kwargs):
        result=publish(*args,**kwargs);c.report.write_text('Changed after initial source check',encoding='utf-8');return result
    monkeypatch.setattr(feedback,'_publish',changed)
    with pytest.raises(MemoryFeedbackError):feedback.review_candidate(candidate['id'],decision='approve',reviewed_by='test-admin')
    assert feedback.get_candidate(candidate['id'])['status']=='pending_review'
    with feedback.connect() as conn:
        assert conn.execute('SELECT count(*) FROM project_context_memories').fetchone()[0]==0
        assert conn.execute('SELECT count(*) FROM memory_graph_outbox').fetchone()[0]==0


def test_published_source_invalidation_withdraws_but_keeps_review_history(tmp_path):
    c=case(tmp_path);context,feedback,_=memories(tmp_path,c);candidate=propose(feedback,c)
    published=feedback.review_candidate(candidate['id'],decision='approve',reviewed_by='test-admin')
    c.report.write_text('Withdrawn source revision',encoding='utf-8')
    assert not any(item['source_ref']==published['published_ref'] for item in retrieve(context)['items'])
    history=feedback.lifecycle_service.history(source_ref=published['published_ref'],user_id='user-a')
    assert history['record']['state']=='archived'
    assert feedback.get_candidate(candidate['id'])['status']=='published'


def test_source_unavailable_never_serves_or_irreversibly_withdraws_valid_memory(tmp_path,monkeypatch):
    c=case(tmp_path);context,feedback,source=memories(tmp_path,c);candidate=propose(feedback,c)
    published=feedback.review_candidate(candidate['id'],decision='approve',reviewed_by='test-admin')
    def unavailable(*_args,**_kwargs):raise ConnectionError('controlled source offline')
    monkeypatch.setattr(c.service,'get_mission',unavailable)
    pack=retrieve(context)
    assert not any(item['source_ref']==published['published_ref'] for item in pack['items'])
    assert pack['retrieval_health']['mission_sources']['status']=='degraded'
    assert feedback.lifecycle_service.history(source_ref=published['published_ref'],user_id='user-a')['record']['state']=='active'


def test_saved_pack_is_revalidated_before_prompt_injection(tmp_path):
    c=case(tmp_path);context,feedback,_=memories(tmp_path,c);candidate=propose(feedback,c)
    feedback.review_candidate(candidate['id'],decision='approve',reviewed_by='test-admin')
    pack=retrieve(context);assert any(item['source_ref'].startswith('project-memory:') for item in pack['items'])
    c.report.unlink()
    assert c.proposal['content'] not in context.render_prompt_context(pack)


def test_repeated_enqueue_and_review_create_one_candidate_and_publication(tmp_path):
    c=case(tmp_path);context,feedback,_=memories(tmp_path,c)
    kwargs={'user_id':'user-a','mission_id':c.mission['id'],'plan_version':1,'project_id':'project-a','candidates':[c.proposal]}
    first=feedback.enqueue_candidate_job(**kwargs);second=feedback.enqueue_candidate_job(**kwargs);assert first['id']==second['id']
    feedback.process_candidate_job(first['id']);feedback.process_candidate_job(first['id'])
    candidates=feedback.list_candidates(user_id='user-a');assert len(candidates)==1
    one=feedback.review_candidate(candidates[0]['id'],decision='approve',reviewed_by='test-admin')
    two=feedback.review_candidate(candidates[0]['id'],decision='approve',reviewed_by='test-admin')
    assert one['published_ref']==two['published_ref'] and two['review_changed'] is False
    with feedback.connect() as conn:assert conn.execute('SELECT count(*) FROM project_context_memories').fetchone()[0]==1


def test_cross_database_enqueue_failure_recovers_without_repeating_business(tmp_path,monkeypatch):
    c=case(tmp_path,terminal=False);_,feedback,_=memories(tmp_path,c)
    final=c.service.complete_mission(c.mission['id'],summary='Accepted delivery',success=True,memory_handoff={'candidates':[c.proposal]})
    assert final['status']=='completed'
    def forbidden(*_args,**_kwargs):raise AssertionError('completed business must never run again')
    monkeypatch.setattr(c.service,'complete_step',forbidden)
    enqueue=feedback.enqueue_candidate_job
    monkeypatch.setattr(feedback,'enqueue_candidate_job',lambda **_kwargs:(_ for _ in ()).throw(sqlite3.OperationalError('controlled memory queue offline')))
    failed=feedback.reconcile_handoffs(c.service);assert failed['failed']==1
    assert c.service.get_mission(c.mission['id'])['status']=='completed'
    monkeypatch.setattr(feedback,'enqueue_candidate_job',enqueue)
    feedback.reconcile_handoffs(c.service);feedback.process_pending_jobs();feedback.reconcile_handoffs(c.service)
    assert len(feedback.list_candidates(user_id='user-a'))==1
    assert c.service.get_mission(c.mission['id'])['status']=='completed'
    assert c.service.get_memory_handoff(c.mission['id'])['status'] in {'queued','completed'}


def test_explicit_no_extraction_decision_is_durable_without_forcing_candidate(tmp_path):
    c=case(tmp_path,terminal=False);_,feedback,_=memories(tmp_path,c)
    c.service.complete_mission(c.mission['id'],summary='No reusable material',success=True,memory_handoff={'candidates':[],'reason':'no_reusable_memory'})
    feedback.reconcile_handoffs(c.service)
    assert c.service.get_memory_handoff(c.mission['id'])['status']=='skipped'
    assert feedback.list_candidates(user_id='user-a')==[]


def test_direct_user_feedback_remains_usable_without_mission_source(tmp_path):
    c=case(tmp_path);context,_,_=memories(tmp_path,c)
    context.upsert_fact(user_id='user-a',fact_type='preference',fact_key='feedback.preference',fact_value='Controlled provenance uses readable reports',source_type='user',source_ref='feedback:manual',importance='high')
    assert any(item['source_ref'].startswith('fact:') for item in retrieve(context)['items'])


@pytest.mark.parametrize('queue_offline',[False,True])
def test_worker_finishes_business_before_candidate_queue_and_recovers(tmp_path,monkeypatch,queue_offline):
    c=case(tmp_path,terminal=False);_,feedback,_=memories(tmp_path,c)
    worker=CommandCenterWorker.__new__(CommandCenterWorker)
    worker.service=c.service;worker.memory_service=feedback;worker.worker_id='controlled-worker'
    calls=[]
    async def execute(*_args,**_kwargs):
        calls.append('evaluation')
        return SimpleNamespace(success=True,error='',output=json.dumps({'verdict':'passed','summary':'Accepted delivery','memory_candidates':[c.proposal]}))
    async def noop(*_args,**_kwargs):return ''
    worker.executor=SimpleNamespace(execute=execute)
    worker._bound_planning_context=noop;worker._advise=noop;worker._record_context_effect=noop
    enqueue=feedback.enqueue_candidate_job
    def guarded(**kwargs):
        assert c.service.get_mission(c.mission['id'])['status']=='completed'
        if queue_offline:raise sqlite3.OperationalError('controlled queue interruption')
        return enqueue(**kwargs)
    monkeypatch.setattr(feedback,'enqueue_candidate_job',guarded)
    asyncio.run(worker._evaluate_one())
    assert c.service.get_mission(c.mission['id'])['status']=='completed'
    assert c.service.get_memory_handoff(c.mission['id'])['status'] in {'pending','completed','queued'}
    monkeypatch.setattr(feedback,'enqueue_candidate_job',enqueue)
    asyncio.run(worker._drain_memory_jobs());asyncio.run(worker._drain_memory_jobs())
    assert len(feedback.list_candidates(user_id='user-a'))==1
    assert c.service.get_memory_handoff(c.mission['id'])['status']=='completed'
    assert calls==['evaluation']


def test_handoff_scan_does_not_starve_pending_behind_old_skips(tmp_path):
    c=case(tmp_path,terminal=False)
    c.service.complete_mission(c.mission['id'],summary='Skip',success=True,memory_handoff={'candidates':[]})
    other=tmp_path/'other';other.mkdir();pending=case(other,terminal=False,service=c.service)
    c.service.complete_mission(pending.mission['id'],summary='Accepted',success=True,memory_handoff={'candidates':[pending.proposal]})
    rows=c.service.list_memory_handoffs(limit=1)
    assert rows and rows[0]['mission_id']==pending.mission['id']


def test_completed_handoff_cannot_regress_on_late_queued_ack(tmp_path):
    c=case(tmp_path,terminal=False)
    c.service.complete_mission(c.mission['id'],summary='Accepted',success=True,memory_handoff={'candidates':[c.proposal]})
    handoff=c.service.get_memory_handoff(c.mission['id'])
    metadata={'plan_version':1,'job_id':'controlled-job','handoff_key':handoff['handoff_key']}
    for event in ['memory_handoff_completed','memory_handoff_queued']:
        c.service.record_memory_event(c.mission['id'],event_type=event,actor='test',detail=event,metadata=metadata)
    assert c.service.get_memory_handoff(c.mission['id'])['status']=='completed'


def test_failed_delivery_only_allows_explicit_reviewed_failure_lesson(tmp_path):
    c=case(tmp_path,failed=True);context,feedback,_=memories(tmp_path,c)
    with pytest.raises(MemoryFeedbackError):propose(feedback,c)
    c.proposal.update(memory_type='failure_lesson',content='Controlled failed probe shows that reports must be checked before declaring success.')
    candidate=propose(feedback,c);assert candidate['source_snapshot']['outcome']=='failure'
    assert not any(item['source_ref'].startswith('project-memory:') for item in retrieve(context)['items'])
    approved=feedback.review_candidate(candidate['id'],decision='approve',reviewed_by='test-admin')
    assert approved['status']=='published'
    assert any(item['source_ref']==approved['published_ref'] for item in retrieve(context)['items'])
    assert c.service.get_mission(c.mission['id'])['status']=='waiting_feedback'


def test_profile_extraction_keeps_source_project_scope(tmp_path):
    c=case(tmp_path);context,feedback,_=memories(tmp_path,c);c.proposal['target_scope']='profile'
    published=feedback.review_candidate(propose(feedback,c)['id'],decision='approve',reviewed_by='test-admin')
    other=context.retrieve(user_id='user-a',project_id='project-b',agent_id='inspector',query='controlled provenance',persist=False,graph_mode='disabled')
    assert all(item['source_ref']!=published['published_ref'] for item in other['items'])


@pytest.mark.parametrize('backend',['graph','vector'])
def test_projection_outboxes_recheck_revoked_source_before_external_write(tmp_path,backend):
    c=case(tmp_path);_,feedback,source=memories(tmp_path,c)
    published=feedback.review_candidate(propose(feedback,c)['id'],decision='approve',reviewed_by='test-admin')
    c.report.unlink();writes=[]
    if backend=='graph':
        client=SimpleNamespace(upsert_projection=lambda payload:writes.append(payload))
        feedback.process_pending_graph_sync_jobs(sync_client=client)
    else:
        from services.memory_vector_service import ApprovedMemoryVectorService
        provider=SimpleNamespace(model='controlled',dimension=3,embed=lambda texts:[[1.0,0.0,0.0] for _ in texts])
        store=SimpleNamespace(upsert=lambda *args,**kwargs:writes.append(args),delete=lambda *args,**kwargs:None)
        vector=ApprovedMemoryVectorService(feedback.db_path,source_service=source,provider=provider,store=store,enabled=True)
        vector.process_pending_jobs()
    assert not any((item.get('status')=='active') if isinstance(item,dict) else True for item in writes)
    assert feedback.lifecycle_service.history(source_ref=published['published_ref'],user_id='user-a')['record']['state']=='archived'


def test_source_owner_unavailable_never_falls_back_to_sqlite_mirror(tmp_path,monkeypatch):
    c=case(tmp_path)
    from services.memory_candidate_source_service import MemoryCandidateSourceService
    import services.command_center_service as module
    def offline(*_args,**_kwargs):raise ConnectionError('controlled PostgreSQL owner outage')
    monkeypatch.setattr(module,'command_center_service',SimpleNamespace(get_mission=offline))
    candidate={**c.proposal,'mission_id':c.mission['id'],'plan_version':1,'user_id':'user-a','project_id':'project-a'}
    proof=MemoryCandidateSourceService(artifact_root=c.root).validate(candidate)
    assert not proof.valid and proof.unavailable


def test_unavailable_source_before_review_leaves_pending_and_can_retry(tmp_path,monkeypatch):
    c=case(tmp_path);_,feedback,_=memories(tmp_path,c);candidate=propose(feedback,c)
    read=c.service.get_delivery_evidence
    def offline(*_args,**_kwargs):raise ConnectionError('controlled owner read outage')
    monkeypatch.setattr(c.service,'get_delivery_evidence',offline)
    with pytest.raises(MemoryFeedbackError):feedback.review_candidate(candidate['id'],decision='approve',reviewed_by='test-admin')
    assert feedback.get_candidate(candidate['id'])['status']=='pending_review'
    monkeypatch.setattr(c.service,'get_delivery_evidence',read)
    assert feedback.review_candidate(candidate['id'],decision='approve',reviewed_by='test-admin')['status']=='published'


def test_source_changes_after_publication_commit_never_serves(tmp_path,monkeypatch):
    c=case(tmp_path);context,feedback,_=memories(tmp_path,c);candidate=propose(feedback,c);review=feedback._review_candidate
    def committed(*args,**kwargs):
        result=review(*args,**kwargs);c.report.unlink();return result
    monkeypatch.setattr(feedback,'_review_candidate',committed)
    with pytest.raises(MemoryFeedbackError):feedback.review_candidate(candidate['id'],decision='approve',reviewed_by='test-admin')
    saved=feedback.get_candidate(candidate['id']);assert saved['status']=='published'
    assert all(item['source_ref']!=saved['published_ref'] for item in retrieve(context)['items'])
    assert feedback.lifecycle_service.history(source_ref=saved['published_ref'],user_id='user-a')['record']['state']=='archived'


def test_changed_payload_cannot_replace_existing_handoff_job(tmp_path):
    c=case(tmp_path);_,feedback,_=memories(tmp_path,c)
    kwargs={'user_id':'user-a','mission_id':c.mission['id'],'plan_version':1,'project_id':'project-a','candidates':[c.proposal]}
    job=feedback.enqueue_candidate_job(**kwargs)
    changed=copy.deepcopy(c.proposal);changed['content']='Controlled different extraction decision'
    with pytest.raises(MemoryFeedbackError):feedback.enqueue_candidate_job(**{**kwargs,'candidates':[changed]})
    with feedback.connect() as conn:
        stored=json.loads(conn.execute('SELECT candidates_json FROM memory_candidate_jobs WHERE id=?',(job['id'],)).fetchone()[0])
    assert stored[0]['content']==c.proposal['content']


def test_unrecorded_historical_extraction_is_reported_without_inventing_decision(tmp_path):
    c=case(tmp_path);_,feedback,_=memories(tmp_path,c)
    assert c.service.get_memory_handoff(c.mission['id'])['status']=='unrecorded'
    feedback.reconcile_handoffs(c.service)
    assert c.service.memory_handoff_inventory()['by_status']['unrecorded']==1
    assert feedback.list_candidates(user_id='user-a')==[]


def test_backfill_cannot_bypass_invalid_mission_source(tmp_path):
    from scripts.backfill_approved_graph_projections import backfill
    c=case(tmp_path);_,feedback,source=memories(tmp_path,c)
    feedback.review_candidate(propose(feedback,c)['id'],decision='approve',reviewed_by='test-admin')
    c.report.unlink();writes=[]
    result=backfill(db_path=feedback.db_path,source_service=source,client=SimpleNamespace(upsert_projection=lambda payload:writes.append(payload)))
    assert result['failed']==1 and not writes


def test_graph_source_revoked_during_external_upsert_is_retracted(tmp_path):
    c=case(tmp_path);_,feedback,_=memories(tmp_path,c)
    published=feedback.review_candidate(propose(feedback,c)['id'],decision='approve',reviewed_by='test-admin')
    writes=[]
    def upsert(payload):
        writes.append(payload)
        if payload.get('status')=='active':c.report.unlink()
        return {'ok':True}
    feedback.process_pending_graph_sync_jobs(sync_client=SimpleNamespace(upsert_projection=upsert))
    assert [item['status'] for item in writes]==['active','archived']
    assert feedback.lifecycle_service.history(source_ref=published['published_ref'],user_id='user-a')['record']['state']=='archived'


def test_pending_job_completion_ack_does_not_need_source_to_still_exist(tmp_path):
    c=case(tmp_path,terminal=False);_,feedback,_=memories(tmp_path,c)
    c.service.complete_mission(c.mission['id'],summary='Accepted',success=True,memory_handoff={'candidates':[c.proposal]})
    feedback.reconcile_handoffs(c.service);feedback.process_pending_jobs();c.report.unlink()
    feedback.reconcile_handoffs(c.service)
    assert c.service.get_memory_handoff(c.mission['id'])['status']=='completed'
    assert len(feedback.list_candidates(user_id='user-a'))==1


def test_user_can_replace_old_mission_fact_without_inheriting_its_source_failure(tmp_path):
    c=case(tmp_path);context,feedback,_=memories(tmp_path,c);c.proposal['target_scope']='profile'
    published=feedback.review_candidate(propose(feedback,c)['id'],decision='approve',reviewed_by='test-admin')
    context.upsert_fact(user_id='user-a',fact_type='preference',fact_key=c.proposal['memory_key'],
        fact_value='Controlled provenance reports are preferred in Chinese.',source_type='user',source_ref='feedback:revision',importance='high')
    c.report.unlink()
    pack=context.retrieve(user_id='user-a',project_id='project-b',query='controlled provenance reports',persist=False,graph_mode='disabled')
    assert any(item['content']=='Controlled provenance reports are preferred in Chinese.' for item in pack['items'])
    assert feedback.lifecycle_service.history(source_ref=published['published_ref'],user_id='user-a')['record']['state']=='active'


def test_long_reviewed_content_can_be_projected_without_truncation_false_rejection(tmp_path):
    c=case(tmp_path);_,feedback,_=memories(tmp_path,c);c.proposal['content']='Controlled verified content. '*350
    feedback.review_candidate(propose(feedback,c)['id'],decision='approve',reviewed_by='test-admin')
    writes=[]
    feedback.process_pending_graph_sync_jobs(sync_client=SimpleNamespace(upsert_projection=lambda payload:(writes.append(payload) or {'ok':True})))
    assert len(writes)==1 and writes[0]['content']==c.proposal['content'].strip()


def test_modified_canonical_text_cannot_masquerade_as_reviewed_candidate(tmp_path):
    c=case(tmp_path);context,feedback,_=memories(tmp_path,c)
    published=feedback.review_candidate(propose(feedback,c)['id'],decision='approve',reviewed_by='test-admin')
    with feedback.connect(immediate=True) as conn:
        conn.execute('UPDATE project_context_memories SET content=? WHERE id=?',('Controlled forged provenance lesson',published['published_ref'].split(':',1)[1]))
    assert all(item['source_ref']!=published['published_ref'] for item in retrieve(context)['items'])


def test_scope_must_match_canonical_record_as_well_as_candidate(tmp_path):
    c=case(tmp_path);context,feedback,_=memories(tmp_path,c)
    published=feedback.review_candidate(propose(feedback,c)['id'],decision='approve',reviewed_by='test-admin')
    with feedback.connect(immediate=True) as conn:
        conn.execute('UPDATE project_context_memories SET user_id=? WHERE id=?',('user-b',published['published_ref'].split(':',1)[1]))
    pack={'user_id':'user-a','project_id':'project-a','agent_id':'inspector','query':'controlled provenance',
          'items':[{'item_type':'graph_memory','source_ref':published['published_ref'],'content':c.proposal['content']}], 'retrieval_decision':{'status':'supported'}}
    assert c.proposal['content'] not in context.render_prompt_context(pack)


def test_orphan_projection_without_canonical_or_review_cannot_be_injected(tmp_path):
    c=case(tmp_path);context,_,_=memories(tmp_path,c)
    pack={'user_id':'user-a','project_id':'project-a','agent_id':'inspector','items':[{
        'item_type':'graph_memory','source_id':'source-graph-memory','source_ref':'project-memory:orphan',
        'title':'Orphan','content':'Controlled orphan must not be used','score':0.99}]}
    assert 'Controlled orphan must not be used' not in context.render_prompt_context(pack)


def test_source_unavailable_keeps_review_pending(tmp_path,monkeypatch):
    c=case(tmp_path);_,feedback,_=memories(tmp_path,c);candidate=propose(feedback,c)
    monkeypatch.setattr(c.service,'get_mission',lambda *_:(_ for _ in ()).throw(ConnectionError('controlled source offline')))
    with pytest.raises(MemoryFeedbackError):feedback.review_candidate(candidate['id'],decision='approve',reviewed_by='test-admin')
    assert feedback.get_candidate(candidate['id'])['status']=='pending_review'


def test_default_source_owner_never_falls_back_to_existing_sqlite_mission(tmp_path,monkeypatch):
    import services.command_center_service as owner
    from services.memory_candidate_source_service import MemoryCandidateSourceService
    c=case(tmp_path)
    monkeypatch.setattr(owner,'command_center_service',SimpleNamespace(get_mission=lambda *_:(_ for _ in ()).throw(ConnectionError('canonical task owner offline'))))
    proof=MemoryCandidateSourceService(artifact_root=c.root).validate({**c.proposal,'mission_id':c.mission['id'],
        'user_id':'user-a','plan_version':1,'project_id':'project-a'})
    assert not proof.valid and proof.unavailable


def test_reconciliation_cli_defaults_to_read_only_preview(tmp_path,monkeypatch,capsys):
    import services.command_center_service as owner
    import services.memory_feedback_service as queue
    from scripts.reconcile_memory_handoffs import main
    c=case(tmp_path,terminal=False)
    c.service.complete_mission(c.mission['id'],summary='Accepted',success=True,memory_handoff={'candidates':[c.proposal]})
    monkeypatch.setattr(owner,'command_center_service',c.service)
    monkeypatch.setattr(queue,'MemoryFeedbackService',lambda:(_ for _ in ()).throw(AssertionError('preview must not open or migrate memory store')))
    monkeypatch.setattr('sys.argv',['reconcile_memory_handoffs'])
    assert main(command_center=c.service)==0
    result=json.loads(capsys.readouterr().out)
    assert result['dry_run'] and result['handoffs'][0]['status']=='pending'
    assert c.service.get_memory_handoff(c.mission['id'])['status']=='pending'
