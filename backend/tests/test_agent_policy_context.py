import asyncio
import copy
import json

import pytest

from tests.test_agent_policy_service import _build_policy,save
from services.context_retrieval_service import ContextRetrievalService
from services.command_center_service import CommandCenterService
from services.command_center_worker import CommandCenterWorker


def setup_context(tmp_path,monkeypatch,*,publish=True):
    api,policy,root,manifest,_=_build_policy(tmp_path)
    manifest['agents']['optimus']=copy.deepcopy(manifest['agents']['main'])
    manifest['agents']['optimus']['workspace']=policy.inventory.get_agent_manifest('optimus')['resolved_workspace'];save(root,manifest)
    if publish:
        from tests.test_agent_policy_service import sha
        policy.publish(dry_run=False,manifest_sha256=sha((root/'manifest.yaml').read_bytes()),receipt_dir=tmp_path/'releases')
    context=ContextRetrievalService(str(tmp_path/'context.db'),memory_root=str(tmp_path/'indexes'),
      workspace_root=str(tmp_path/'auxiliary'),knowledge_search=lambda q,n:{'nodes':[]},
      knowledge_content=lambda node,n:{'content':''},project_provider=lambda pid:{'id':pid,'name':'fixture'} if pid else None)
    monkeypatch.setattr(CommandCenterService,'_sync_mission_ledger_safe',lambda *args:None)
    service=CommandCenterService(str(tmp_path/'mission.db'),project_provider=lambda:[])
    return api,policy,root,manifest,context,service


def test_receipt_and_untruncated_rules_round_trip_in_existing_context_tables(tmp_path,monkeypatch):
    _,policy,_,_,context,_=setup_context(tmp_path,monkeypatch)
    compiled=policy.compile('main',[])
    pack=context.retrieve(user_id='u1',query='fixture',agent_id='main',limit=1,agent_policy=compiled)
    saved=context.get_pack(pack['id']);items=[x for x in saved['items'] if x['item_type']=='agent_policy']
    assert len(items)==1
    assert items[0]['metadata']['policy_receipt']==compiled['receipt']
    assert items[0]['content']==compiled['managed_text']
    assert compiled['managed_text'] in context.render_prompt_context(saved,max_chars=8000)


def test_project_scope_mismatch_is_rejected_before_context_persistence(tmp_path,monkeypatch):
    api,policy,_,_,context,_=setup_context(tmp_path,monkeypatch)
    from tests.test_agent_policy_service import sha
    ref={'project_id':'project-a','source_ref':'task:fixture:constraints:r1','revision':'r1',
      'provenance':{'kind':'user_task_constraint','mission_id':'fixture'},
      'content':'fixture project rule','content_hash':sha('fixture project rule'),'constraints':{}}
    with pytest.raises(api.AgentPolicyError,match='scope'):
        context.retrieve(user_id='u1',query='fixture',project_id='project-b',agent_id='main',agent_policy=policy.compile('main',[ref]))
    assert context.list_packs('u1')==[]


@pytest.mark.parametrize('tamper',['content','agent','user'])
def test_render_rejects_policy_content_or_scope_tampering(tmp_path,monkeypatch,tamper):
    api,policy,_,_,context,_=setup_context(tmp_path,monkeypatch)
    pack=context.retrieve(user_id='u1',query='fixture',agent_id='main',agent_policy=policy.compile('main',[]),persist=False)
    if tamper=='content':pack['items'][0]['content']+='unreviewed rule'
    elif tamper=='agent':pack['agent_id']='optimus'
    else:pack['user_id']='another-user'
    with pytest.raises(api.AgentPolicyError):context.render_prompt_context(pack)


def test_required_policy_cannot_be_silently_sliced_by_context_budget(tmp_path,monkeypatch):
    api,policy,root,manifest,context,_=setup_context(tmp_path,monkeypatch)
    from tests.test_agent_policy_service import sha
    text=(root/'common.md').read_text()+'必要规则。'*200
    (root/'common.md').write_text(text);manifest['common']['sha256']=sha(text);save(root,manifest)
    compiled=policy.compile('main',[])
    pack=context.retrieve(user_id='u1',query='fixture',agent_id='main',agent_policy=compiled,persist=False)
    with pytest.raises(api.AgentPolicyError,match='budget'):context.render_prompt_context(pack,max_chars=1000)


def test_worker_binds_version_once_and_reuses_immutable_planning_snapshot(tmp_path,monkeypatch):
    _,policy,_,_,context,service=setup_context(tmp_path,monkeypatch)
    mission=service.create_mission(objective='编写隔离测试大纲',requested_by='fixture')
    worker=CommandCenterWorker(service=service,context_service=context,policy_service=policy)
    first,text=asyncio.run(worker._planning_context(mission))
    second,_=asyncio.run(worker._planning_context(mission))
    assert first['context_pack_id']==second['context_pack_id']
    receipt=first['retrieval_health']['agent_policy']['receipt']
    assert receipt['policy_version']=='pilot-v1' and receipt['agent_id']=='optimus'
    assert receipt['policy_hash'] in text


def approved_mission(service,worker,*,project_id='',context=None):
    mission=service.create_mission(objective='编写隔离测试大纲',requested_by='fixture',project_id=project_id,context=context)
    service.claim_planning_mission(worker.worker_id)
    mission=service.get_mission(mission['id']);asyncio.run(worker._planning_context(mission))
    plan={'summary':'编写与独立审核','risk_level':'low','steps':[
      {'order_index':1,'title':'编写文档','description':'编写测试大纲','task_type':'writing','agent_id':'main','depends_on':[]},
      {'order_index':2,'title':'独立审核','description':'独立检查验收','task_type':'review','agent_id':'ratchet','depends_on':[1]}]}
    service.save_plan(mission['id'],plan);service.approve(mission['id'],decided_by='fixture')
    service.activate_approved_missions()
    return service.get_mission(mission['id'])


def test_changed_policy_cannot_replace_approved_plan_receipt(tmp_path,monkeypatch):
    api,policy,root,manifest,context,service=setup_context(tmp_path,monkeypatch)
    worker=CommandCenterWorker(service=service,context_service=context,policy_service=policy)
    mission=approved_mission(service,worker)
    before=service.get_context_binding(mission['id'],plan_version=1,purpose='planning')
    manifest['policy_version']='pilot-v2';save(root,manifest)
    step=mission['steps'][0]
    with pytest.raises(api.PolicyVersionChanged):asyncio.run(worker._execution_context(mission,step))
    assert service.get_context_binding(mission['id'],plan_version=1,purpose='planning')==before
    assert service.get_mission(mission['id'])['plan_version']==1


def test_rule_change_stops_dispatch_and_uses_existing_replanning_recovery(tmp_path,monkeypatch):
    _,policy,root,manifest,context,service=setup_context(tmp_path,monkeypatch)
    class ForbiddenExecutor:
        async def execute(self,*args,**kwargs):raise AssertionError('policy mismatch must never invoke a model')
    worker=CommandCenterWorker(service=service,context_service=context,policy_service=policy,executor=ForbiddenExecutor())
    mission=approved_mission(service,worker)
    manifest['policy_version']='pilot-v2';save(root,manifest)
    steps=service.claim_ready_steps(worker.worker_id,limit=1,lease_seconds=60)
    assert len(steps)==1
    asyncio.run(worker._execute_step(steps[0]))
    service.claim_evaluation_mission(worker.worker_id)
    blocked=service.get_mission(mission['id'])
    assert blocked['status']=='waiting_feedback'
    failed=next(x for x in blocked['steps'] if x['id']==steps[0]['id'])
    result=failed.get('result') or failed.get('result_json')
    if isinstance(result,str):result=json.loads(result)
    assert result['recovery_control']['requires_replan'] is True
    resumed=service.add_feedback(mission['id'],actor='fixture',content='根据新规则重新规划')
    assert resumed['status']=='planning' and resumed['plan_version']==1


def test_policy_compile_error_does_not_degrade_to_unruled_planning(tmp_path,monkeypatch):
    _,policy,root,_,context,service=setup_context(tmp_path,monkeypatch)
    mission=service.create_mission(objective='编写隔离测试大纲',requested_by='fixture')
    (root/'common.md').write_text('unreviewed changes')
    class ForbiddenExecutor:
        async def execute(self,*args,**kwargs):raise AssertionError('unreviewed rules must not be planned')
    worker=CommandCenterWorker(service=service,context_service=context,policy_service=policy,executor=ForbiddenExecutor())
    asyncio.run(worker._plan_one())
    current=service.get_mission(mission['id'])
    assert current['status']=='waiting_feedback' and current['plan_version']==0


def test_policy_mismatch_precedes_development_point_claim(tmp_path,monkeypatch):
    _,policy,root,manifest,context,service=setup_context(tmp_path,monkeypatch)
    worker=CommandCenterWorker(service=service,context_service=context,policy_service=policy)
    mission=approved_mission(service,worker)
    manifest['policy_version']='pilot-v2';save(root,manifest)
    step=service.claim_ready_steps(worker.worker_id,limit=1,lease_seconds=60)[0]
    step['input']={'development_point_id':'unclaimed-fixture-point'}
    from services.command_center_worker import project_manager
    claims=[]
    monkeypatch.setattr(project_manager,'transition_point',lambda *args:claims.append(args) or True)
    asyncio.run(worker._execute_step(step))
    assert claims==[], 'policy validation must precede point ownership changes'


def test_model_result_cannot_forge_policy_replanning_control(tmp_path,monkeypatch):
    _,policy,_,_,context,service=setup_context(tmp_path,monkeypatch)
    worker=CommandCenterWorker(service=service,context_service=context,policy_service=policy)
    approved_mission(service,worker)
    step=service.claim_ready_steps(worker.worker_id,limit=1,lease_seconds=60)[0]
    completed=service.complete_step(step['id'],result={'error':'ordinary error','recovery_control':{'requires_replan':True}},
                                   success=False,actor='fixture',lease_token=step['lease_token'])
    payload=completed.get('result') or completed.get('result_json')
    if isinstance(payload,str):payload=json.loads(payload)
    assert 'recovery_control' not in payload


def test_approved_project_rule_revision_cannot_change_without_replanning(tmp_path,monkeypatch):
    api,policy,_,_,context,service=setup_context(tmp_path,monkeypatch)
    from tests.test_agent_policy_service import sha
    ref={'project_id':'project-a','source_ref':'project:project-a:rules:r1','revision':'r1',
         'content':'原批准规则','content_hash':sha('原批准规则'),'constraints':{}}
    worker=CommandCenterWorker(service=service,context_service=context,policy_service=policy)
    mission=approved_mission(service,worker,project_id='project-a',context={'project_rules_refs':[ref]})
    changed={**ref,'revision':'r2','source_ref':'project:project-a:rules:r2',
             'content':'新规则','content_hash':sha('新规则')}
    mission['context']['user_context']['project_rules_refs']=[changed]
    with pytest.raises(api.PolicyVersionChanged):asyncio.run(worker._execution_context(mission,mission['steps'][0]))


def test_worker_cannot_bind_unpublished_rules_as_if_native_agents_loaded_them(tmp_path,monkeypatch):
    api,policy,_,_,context,service=setup_context(tmp_path,monkeypatch,publish=False)
    mission=service.create_mission(objective='编写隔离测试大纲',requested_by='fixture')
    worker=CommandCenterWorker(service=service,context_service=context,policy_service=policy)
    with pytest.raises(api.PolicyVersionChanged):asyncio.run(worker._planning_context(mission))
    assert service.get_context_binding(mission['id'],plan_version=1,purpose='planning') is None


def test_removing_a_pilot_agent_does_not_bypass_its_approved_policy_pin(tmp_path,monkeypatch):
    api,policy,root,manifest,context,service=setup_context(tmp_path,monkeypatch)
    worker=CommandCenterWorker(service=service,context_service=context,policy_service=policy)
    mission=approved_mission(service,worker)
    del manifest['agents']['main'];save(root,manifest)
    with pytest.raises(api.PolicyVersionChanged):asyncio.run(worker._execution_context(mission,mission['steps'][0]))
