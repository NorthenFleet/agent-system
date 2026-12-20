"""Reproductions for the independent T03 review's failure boundaries."""
import asyncio
import base64
import copy
import json
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from tests.test_agent_policy_service import _build_policy,Inventory,save,sha
from tests.test_agent_policy_context import setup_context,approved_mission


def test_required_policy_is_not_dropped_when_context_storage_fails(tmp_path,monkeypatch):
    api,policy,_,_,context,service=setup_context(tmp_path,monkeypatch)
    from services.command_center_worker import CommandCenterWorker
    worker=CommandCenterWorker(service=service,context_service=context,policy_service=policy)
    mission=approved_mission(service,worker)
    monkeypatch.setattr(context,'retrieve',lambda **kwargs:(_ for _ in ()).throw(sqlite3.OperationalError('fixture unavailable')))
    with pytest.raises(api.AgentPolicyError):asyncio.run(worker._execution_context(mission,mission['steps'][0]))


def test_rollback_restores_absence_of_a_previously_missing_agents_file(tmp_path):
    _,policy,root,manifest,_=_build_policy(tmp_path)
    manifest['agents']['optimus']=copy.deepcopy(manifest['agents']['main'])
    manifest['agents']['optimus']['workspace']=policy.inventory.get_agent_manifest('optimus')['resolved_workspace'];save(root,manifest)
    target=Path(manifest['agents']['optimus']['workspace'])/'AGENTS.md'
    result=policy.publish(dry_run=False,manifest_sha256=sha((root/'manifest.yaml').read_bytes()),receipt_dir=tmp_path/'releases')
    assert target.exists();policy.rollback(result['receipt_path']);assert not target.exists()


def test_process_death_after_first_projection_has_a_recoverable_journal(tmp_path):
    _,policy,root,manifest,workspace=_build_policy(tmp_path);before=(workspace/'AGENTS.md').read_bytes()
    manifest['agents']['optimus']=copy.deepcopy(manifest['agents']['main'])
    manifest['agents']['optimus']['workspace']=policy.inventory.get_agent_manifest('optimus')['resolved_workspace'];save(root,manifest)
    release=tmp_path/'releases'
    code='''import os,sys
from pathlib import Path
from services.agent_policy_service import AgentPolicyService
from tests.test_agent_policy_service import Inventory,sha
root=Path(sys.argv[1]);service=AgentPolicyService(root,inventory=Inventory(Path(sys.argv[2])))
original=service._atomic
def die_after_replace(path,data,expected):
 original(path,data,expected)
 if path.name=='AGENTS.md':os._exit(91)
service._atomic=die_after_replace
service.publish(dry_run=False,manifest_sha256=sha((root/'manifest.yaml').read_bytes()),receipt_dir=Path(sys.argv[3]))
'''
    run=subprocess.run([sys.executable,'-B','-c',code,str(root),str(policy.inventory.home),str(release)],capture_output=True,text=True,timeout=25)
    assert run.returncode==91,run.stderr
    records=list(release.glob('*/publish.json'));assert len(records)==1
    policy.rollback(records[0]);assert (workspace/'AGENTS.md').read_bytes()==before


def test_partial_rollback_can_be_retried_without_overwriting_restored_targets(tmp_path,monkeypatch):
    _,policy,root,manifest,workspace=_build_policy(tmp_path);before=(workspace/'AGENTS.md').read_bytes()
    manifest['agents']['optimus']=copy.deepcopy(manifest['agents']['main'])
    manifest['agents']['optimus']['workspace']=policy.inventory.get_agent_manifest('optimus')['resolved_workspace'];save(root,manifest)
    other=Path(manifest['agents']['optimus']['workspace'])/'AGENTS.md';other.parent.mkdir(parents=True);other.write_text('other prior rules')
    release=policy.publish(dry_run=False,manifest_sha256=sha((root/'manifest.yaml').read_bytes()),receipt_dir=tmp_path/'releases')
    original=policy._atomic
    def fail_second(path,data,expected):
        if path==other:raise OSError('fixture temporary write failure')
        return original(path,data,expected)
    monkeypatch.setattr(policy,'_atomic',fail_second)
    with pytest.raises((OSError,ValueError)):policy.rollback(release['receipt_path'])
    assert (workspace/'AGENTS.md').read_bytes()==before
    (workspace/'AGENTS.md').write_bytes(before+b'\nnew unmanaged note\n')
    monkeypatch.setattr(policy,'_atomic',original);policy.rollback(release['receipt_path'])
    assert other.read_text()=='other prior rules' and (workspace/'AGENTS.md').read_bytes().endswith(b'new unmanaged note\n')


def test_failure_after_replace_restores_the_already_replaced_target(tmp_path,monkeypatch):
    _,policy,root,_,workspace=_build_policy(tmp_path);target=workspace/'AGENTS.md';before=target.read_bytes();original=policy._atomic
    failed=False
    def fail_after_replace(path,data,expected):
        nonlocal failed
        original(path,data,expected)
        if path==target and not failed:failed=True;raise OSError('fixture directory fsync failure')
    monkeypatch.setattr(policy,'_atomic',fail_after_replace)
    with pytest.raises((OSError,ValueError)):policy.publish(dry_run=False,manifest_sha256=sha((root/'manifest.yaml').read_bytes()),receipt_dir=tmp_path/'releases')
    assert target.read_bytes()==before


def test_native_verifier_cannot_attach_v2_projection_hash_to_a_v1_receipt(tmp_path):
    api,policy,root,manifest,_=_build_policy(tmp_path)
    compiled=policy.compile('main',[]);manifest['policy_version']='pilot-v2';save(root,manifest)
    policy.publish(dry_run=False,manifest_sha256=sha((root/'manifest.yaml').read_bytes()),receipt_dir=tmp_path/'releases')
    with pytest.raises(api.PolicyVersionChanged):policy.verify_native_projection(compiled)


@pytest.mark.parametrize('change',['unmanaged_native','runtime_config'])
def test_cached_execution_context_rejects_changed_native_inputs(tmp_path,monkeypatch,change):
    api,policy,_,_,context,service=setup_context(tmp_path,monkeypatch)
    from services.command_center_worker import CommandCenterWorker
    worker=CommandCenterWorker(service=service,context_service=context,policy_service=policy);mission=approved_mission(service,worker)
    step=mission['steps'][0];binding,_=asyncio.run(worker._execution_context(mission,step))
    if change=='unmanaged_native':
        p=Path(policy.inventory.get_agent_manifest('main')['resolved_workspace'])/'AGENTS.md';p.write_bytes(p.read_bytes()+b'\nchanged unmanaged rule\n')
    else:
        original=policy.inventory.get_agent_manifest
        monkeypatch.setattr(policy.inventory,'get_agent_manifest',lambda agent:{**original(agent),'config_fingerprint':'sha256:new-config'})
    with pytest.raises(api.PolicyVersionChanged):asyncio.run(worker._execution_context(mission,step))
    assert context.get_pack(binding['context_pack_id']) is not None


@pytest.mark.parametrize('bad',['workspace_missing','skills_missing','budgets_list','skill_is_directory','oversized_skill'])
def test_manifest_shapes_and_skill_files_fail_in_the_typed_policy_lane(tmp_path,bad):
    api,policy,root,manifest,_=_build_policy(tmp_path)
    if bad=='workspace_missing':manifest['agents']['main'].pop('workspace',None)
    elif bad=='skills_missing':manifest['agents']['main'].pop('skills',None)
    elif bad=='budgets_list':manifest['budgets']=[]
    else:
        p=tmp_path/'skill'
        if bad=='skill_is_directory':p.mkdir();digest='0'*64
        else:p.write_bytes(b'x'*1_000_001);digest=sha(p.read_bytes())
        manifest['agents']['main']['skills']=[{'name':'fixture','path':str(p),'sha256':digest}]
    save(root,manifest)
    with pytest.raises(api.AgentPolicyError):policy.compile('main',[])


def test_a_forged_external_rollback_receipt_cannot_install_unpublished_text(tmp_path):
    api,policy,root,_,workspace=_build_policy(tmp_path)
    result=policy.publish(dry_run=False,manifest_sha256=sha((root/'manifest.yaml').read_bytes()),receipt_dir=tmp_path/'releases')
    record=json.loads(Path(result['receipt_path']).read_text());record['recovery'][0]['after_sha256']='0'*64
    record['recovery'][0]['before_block']=base64.b64encode(b'UNREVIEWED REPLACEMENT').decode()
    forged=tmp_path/'external.json';forged.write_text(json.dumps(record));before=(workspace/'AGENTS.md').read_bytes()
    with pytest.raises(api.AgentPolicyError):policy.rollback(forged)
    assert (workspace/'AGENTS.md').read_bytes()==before


@pytest.mark.parametrize('bad',['version_changed','missing_pack','larger_valid_policy'])
def test_final_evaluation_does_not_execute_against_stale_or_missing_rules(tmp_path,monkeypatch,bad):
    api,policy,root,manifest,context,service=setup_context(tmp_path,monkeypatch)
    if bad=='larger_valid_policy':
        text='有效的已批准规则。'*250
        (root/'common.md').write_text(text);manifest['common']['sha256']=sha(text)
        role='独立角色规则。'*300;(root/'roles/main.md').write_text(role);manifest['agents']['main']['role']['sha256']=sha(role)
        manifest['agents']['optimus']['role']['sha256']=sha(role)
        save(root,manifest);policy.publish(dry_run=False,manifest_sha256=sha((root/'manifest.yaml').read_bytes()),receipt_dir=tmp_path/'larger-releases')
    from services.command_center_worker import CommandCenterWorker
    worker=CommandCenterWorker(service=service,context_service=context,policy_service=policy)
    project_context=None;pid=''
    if bad=='larger_valid_policy':
        pid='project-a';content='项目的已批准约束。'*350
        project_context={'project_rules_refs':[{'project_id':pid,'source_ref':'project:project-a:rules:r1','revision':'r1','content':content,'content_hash':sha(content),'constraints':{}}]}
    mission=approved_mission(service,worker,project_id=pid,context=project_context)
    if bad=='larger_valid_policy':
        text=asyncio.run(worker._bound_planning_context(mission));assert '有效的已批准规则' in text and '项目的已批准约束' in text;return
    if bad=='version_changed':
        manifest['policy_version']='pilot-v2';save(root,manifest);policy.publish(dry_run=False,manifest_sha256=sha((root/'manifest.yaml').read_bytes()),receipt_dir=tmp_path/'releases-v2')
    else:monkeypatch.setattr(context,'get_pack',lambda pack_id:None)
    with pytest.raises(api.AgentPolicyError):asyncio.run(worker._bound_planning_context(mission))


def test_evaluation_policy_failure_exits_evaluating_without_model_or_advisor(tmp_path,monkeypatch):
    api,policy,_,_,context,service=setup_context(tmp_path,monkeypatch)
    from services.command_center_worker import CommandCenterWorker
    class ForbiddenExecutor:
        async def execute(self,*args,**kwargs):raise AssertionError('must not call evaluator')
    worker=CommandCenterWorker(service=service,context_service=context,policy_service=policy,executor=ForbiddenExecutor())
    mission=approved_mission(service,worker)
    monkeypatch.setattr(service,'claim_evaluation_mission',lambda owner:service.get_mission(mission['id']))
    async def fail_context(mission):raise api.AgentPolicyError('policy_context_character_budget_exceeded')
    monkeypatch.setattr(worker,'_bound_planning_context',fail_context)
    async def forbidden_advisor(*args):raise AssertionError('must validate before advisor')
    monkeypatch.setattr(worker,'_advise',forbidden_advisor)
    asyncio.run(worker._evaluate_one());assert service.get_mission(mission['id'])['status']=='waiting_feedback'


def test_submitted_project_uri_is_not_misrepresented_as_verified_project_registry(tmp_path,monkeypatch):
    _,policy,_,_,context,service=setup_context(tmp_path,monkeypatch)
    from services.command_center_worker import CommandCenterWorker
    ref={'project_id':'project-a','source_ref':'project:project-a:rules:nonexistent','revision':'invented',
         'content':'用户提交的任务约束','content_hash':sha('用户提交的任务约束'),'constraints':{}}
    mission=service.create_mission(objective='编写隔离大纲',requested_by='fixture',project_id='project-a',context={'project_rules_refs':[ref]})
    worker=CommandCenterWorker(service=service,context_service=context,policy_service=policy)
    binding,_=asyncio.run(worker._planning_context(mission));receipt=binding['retrieval_health']['agent_policy']['receipt']
    recorded=receipt['project_rules_refs'][0]
    assert recorded['provenance']['kind']=='user_task_constraint'
    assert recorded['provenance']['mission_id']==mission['id'] and recorded['source_ref'].startswith('task:'+mission['id']+':')


@pytest.mark.parametrize('has_memory',[False,True])
def test_memory_abstention_survives_policy_only_or_budget_squeezed_context(tmp_path,monkeypatch,has_memory):
    api,policy,_,_,context,_=setup_context(tmp_path,monkeypatch)
    pack=context.retrieve(user_id='u1',query='fixture',agent_id='main',agent_policy=policy.compile('main',[]),persist=False)
    pack['retrieval_decision']={'status':'abstain'}
    if has_memory:pack['items'].append({'item_type':'agent_memory','content':'x'*2500,'title':'fixture','source_ref':'fixture','rank_index':1})
    budget=len(pack['items'][0]['content'])+80
    try:text=context.render_prompt_context(pack,max_chars=budget)
    except api.AgentPolicyError:return
    assert pack['items'][0]['content'] in text and '依据不足' in text


def test_adjacent_reversed_managed_markers_are_rejected_before_writing(tmp_path):
    api,policy,root,_,workspace=_build_policy(tmp_path)
    target=workspace/'AGENTS.md';target.write_text(api.END+api.BEGIN);before=target.read_bytes()
    with pytest.raises(api.AgentPolicyError):policy.publish(dry_run=False,manifest_sha256=sha((root/'manifest.yaml').read_bytes()),receipt_dir=tmp_path/'releases')
    assert target.read_bytes()==before
