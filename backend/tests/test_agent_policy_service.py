"""Policy publishing must reject unsafe changes and keep approved inputs stable."""
import hashlib
import importlib
import importlib.util
import json
from pathlib import Path

import pytest
import yaml


def sha(data):
    return hashlib.sha256(data.encode() if isinstance(data,str) else data).hexdigest()


class Inventory:
    def __init__(self,home):self.home=home
    def get_agent_manifest(self,agent):
        if agent not in {'main','optimus','ironhide','inspector'}:raise ValueError('unknown agent')
        return {'agent_id':agent,'resolved_workspace':str(self.home/('workspace-main' if agent=='main' else 'agents/'+agent)),
                'config_fingerprint':'sha256:fixture','openclaw_version':'2026.8.2','status':'ready'}


def _build_policy(tmp_path):
    # Missing implementation is an assertion failure in the behavior under test.
    assert importlib.util.find_spec('services.agent_policy_service') is not None, 'T03 policy service is not implemented'
    api=importlib.import_module('services.agent_policy_service')
    root=tmp_path/'policies';(root/'roles').mkdir(parents=True)
    inv=Inventory(tmp_path/'native');workspace=Path(inv.get_agent_manifest('main')['resolved_workspace']);workspace.mkdir(parents=True)
    common='3021持有任务状态。原生文件仅供辅助；内部执行不得再次创建任务。\n'
    role='保持当前用户和项目范围，按已经批准的契约处理。\n'
    (root/'common.md').write_text(common);(root/'roles/main.md').write_text(role)
    constraints={'task_state_owner':'3021','permission_source':'runtime','internal_calls':'no_recursive_mission','memory_publish':'reviewed'}
    manifest={'schema_version':'agent-policies.v1','policy_version':'pilot-v1',
      'budgets':{'common':3000,'role':3000,'project':4000},
      'common':{'path':'common.md','sha256':sha(common),'constraints':constraints},
      'agents':{'main':{'workspace':str(workspace),'skills':[],
                       'role':{'path':'roles/main.md','sha256':sha(role)},'constraints':{}}},'skills':[]}
    path=root/'manifest.yaml';path.write_text(yaml.safe_dump(manifest,allow_unicode=True,sort_keys=False))
    (workspace/'AGENTS.md').write_bytes(b'# private local rules\r\nKEEP THIS BYTE FOR BYTE\r\n')
    return api,api.AgentPolicyService(root,inventory=inv),root,manifest,workspace


@pytest.fixture
def policy(tmp_path):
    class LazyPolicy:
        def __iter__(self):return iter(_build_policy(tmp_path))
    return LazyPolicy()


def save(root,manifest):
    (root/'manifest.yaml').write_text(yaml.safe_dump(manifest,allow_unicode=True,sort_keys=False))


def test_compile_resolves_main_and_has_reproducible_source_bound_receipt(policy):
    _,service,root,_,workspace=policy
    first=service.compile('main',[]);second=service.compile('main',[])
    receipt=first['receipt']
    assert receipt['schema_version']=='policy-receipt.v1'
    assert receipt['resolved_workspace']==str(workspace)
    assert receipt['common_sha256']==sha((root/'common.md').read_bytes())
    assert receipt['managed_sha256']==sha(first['managed_text'])
    assert first['managed_text']==second['managed_text'] and receipt['policy_hash']==second['receipt']['policy_hash']
    assert not first['diagnostics'] and receipt['budget']['common'] < 3000


def test_only_manifest_enrolled_agents_are_compiled(policy):
    _,service,*_=policy
    assert service.compile('optimus',[]) is None
    with pytest.raises(ValueError):service.compile('../main',[])


@pytest.mark.parametrize('change',['source_hash','missing_source','source_escape','symlink_source','unversioned_manifest'])
def test_unreviewed_or_missing_rule_sources_are_rejected(policy,change,tmp_path):
    api,service,root,manifest,_=policy
    if change=='source_hash':(root/'common.md').write_text('changed after review')
    if change=='missing_source':(root/'common.md').unlink()
    if change=='source_escape':manifest['common']['path']='../outside.md';save(root,manifest)
    if change=='symlink_source':
        (root/'common.md').unlink();p=tmp_path/'elsewhere.md';p.write_text('private')
        (root/'common.md').symlink_to(p)
    if change=='unversioned_manifest':manifest.pop('policy_version');save(root,manifest)
    with pytest.raises(api.AgentPolicyError):service.compile('main',[])


@pytest.mark.parametrize('layer',['common','role','project'])
def test_unicode_budget_excess_is_rejected_without_truncation(policy,layer):
    api,service,root,manifest,_=policy
    refs=[]
    if layer=='project':refs=[{'project_id':'p1','source_ref':'task:fixture:constraints:r1','provenance':{'kind':'user_task_constraint','mission_id':'fixture'},'revision':'r1','content':'中'*4001,'content_hash':sha('中'*4001),'constraints':{}}]
    else:
        item=manifest['common'] if layer=='common' else manifest['agents']['main']['role']
        text='中'*3001;(root/item['path']).write_text(text);item['sha256']=sha(text);save(root,manifest)
    with pytest.raises(api.AgentPolicyError,match='budget'):service.compile('main',refs)


@pytest.mark.parametrize('location',['common','role','project'])
def test_conflicting_state_or_permission_claims_fail_closed(policy,location):
    api,service,root,manifest,_=policy;refs=[]
    if location=='common':manifest['common']['constraints']['task_state_owner']='markdown';save(root,manifest)
    elif location=='role':manifest['agents']['main']['constraints']={'permission_source':'role_text'};save(root,manifest)
    else:refs=[{'project_id':'p1','source_ref':'task:fixture:constraints:r1','provenance':{'kind':'user_task_constraint','mission_id':'fixture'},'revision':'r1','content':'项目约束','content_hash':sha('项目约束'),'constraints':{'internal_calls':'create_another_mission'}}]
    with pytest.raises(api.AgentPolicyError,match='conflict'):service.compile('main',refs)


def test_project_rule_scope_revision_and_hash_are_bound(policy):
    api,service,_,_,_=policy
    ref={'project_id':'p1','source_ref':'task:fixture:constraints:r1','provenance':{'kind':'user_task_constraint','mission_id':'fixture'},'revision':'r1','content':'只在批准的目录交付','content_hash':sha('只在批准的目录交付'),'constraints':{}}
    compiled=service.compile('main',[ref])
    assert compiled['receipt']['project_rules_refs'][0]['project_id']=='p1'
    assert '只在批准的目录交付' in compiled['managed_text']
    changed={**ref,'content_hash':'0'*64}
    with pytest.raises(api.AgentPolicyError):service.compile('main',[changed])
    with pytest.raises(api.AgentPolicyError):service.compile('main',[ref,{**ref,'project_id':'p2'}])


def test_dry_run_preserves_native_file_and_requires_reviewed_manifest_for_apply(policy,tmp_path):
    api,service,root,_,workspace=policy;target=workspace/'AGENTS.md';before=target.read_bytes()
    result=service.publish(dry_run=True,receipt_dir=tmp_path/'receipts')
    assert result['agents']['main']['changed'] is True and target.read_bytes()==before
    with pytest.raises(api.AgentPolicyError):service.publish(dry_run=False,manifest_sha256='0'*64,receipt_dir=tmp_path/'receipts')
    assert target.read_bytes()==before


def test_publish_is_idempotent_preserves_unmanaged_bytes_and_rollback_restores_original(policy,tmp_path):
    _,service,root,_,workspace=policy;target=workspace/'AGENTS.md';before=target.read_bytes()
    first=service.publish(dry_run=False,manifest_sha256=sha((root/'manifest.yaml').read_bytes()),receipt_dir=tmp_path/'receipts')
    after=target.read_bytes();assert before in after and after!=before
    second=service.publish(dry_run=False,manifest_sha256=sha((root/'manifest.yaml').read_bytes()),receipt_dir=tmp_path/'receipts')
    assert second['agents']['main']['changed'] is False and target.read_bytes()==after
    service.rollback(first['receipt_path']);assert target.read_bytes()==before


def test_rollback_keeps_concurrent_unmanaged_edits(policy,tmp_path):
    _,service,root,_,workspace=policy;target=workspace/'AGENTS.md'
    result=service.publish(dry_run=False,manifest_sha256=sha((root/'manifest.yaml').read_bytes()),receipt_dir=tmp_path/'receipts')
    target.write_bytes(target.read_bytes()+b'\nANOTHER WRITER NOTE\n')
    service.rollback(result['receipt_path'])
    assert b'ANOTHER WRITER NOTE' in target.read_bytes() and b'policy-receipt.v1' not in target.read_bytes()


@pytest.mark.parametrize('hazard',['duplicate_marker','broken_marker','symlink_target'])
def test_ambiguous_or_redirected_native_projection_is_not_overwritten(policy,tmp_path,hazard):
    api,service,root,_,workspace=policy;target=workspace/'AGENTS.md'
    block=service.compile('main',[])['managed_text']
    if hazard=='duplicate_marker':target.write_text(block+'\n'+block)
    elif hazard=='broken_marker':target.write_text(block.rsplit('<!--',1)[0])
    else:
        target.unlink();outside=tmp_path/'private.md';outside.write_text('private');target.symlink_to(outside)
    before=target.read_bytes()
    with pytest.raises(api.AgentPolicyError):service.publish(dry_run=False,manifest_sha256=sha((root/'manifest.yaml').read_bytes()),receipt_dir=tmp_path/'receipts')
    assert target.read_bytes()==before


def test_rollback_rejects_managed_content_modified_after_publish(policy,tmp_path):
    api,service,root,_,workspace=policy
    result=service.publish(dry_run=False,manifest_sha256=sha((root/'manifest.yaml').read_bytes()),receipt_dir=tmp_path/'receipts')
    target=workspace/'AGENTS.md';target.write_text(target.read_text().replace('原生文件仅供辅助','已被并发修改'))
    before=target.read_bytes()
    with pytest.raises(api.AgentPolicyError):service.rollback(result['receipt_path'])
    assert target.read_bytes()==before


def test_receipt_uses_the_agents_own_verified_skill_sources(policy,tmp_path):
    api,service,root,manifest,_=policy
    skill=tmp_path/'skill.md';skill.write_text('Fixture skill source')
    manifest['agents']['main']['skills']=[{'name':'fixture','path':str(skill),'sha256':sha(skill.read_bytes())}]
    save(root,manifest)
    receipt=service.compile('main',[])['receipt']
    assert receipt['effective_skill_refs']==[{'name':'fixture','source_ref':str(skill),
        'sha256':sha('Fixture skill source'),'observation':'source_verified'}]
    skill.write_text('unreviewed skill edit')
    with pytest.raises(api.AgentPolicyError):service.compile('main',[])


def test_reviewed_target_cannot_follow_an_agent_to_another_workspace(policy,tmp_path):
    api,service,root,manifest,workspace=policy
    manifest['agents']['main']['workspace']=str(workspace);save(root,manifest)
    service.inventory.home=tmp_path/'moved-runtime'
    with pytest.raises(api.AgentPolicyError,match='workspace'):service.compile('main',[])


def test_missing_manifest_does_not_silently_disable_rule_enforcement(policy):
    api,service,root,_,_=policy
    (root/'manifest.yaml').unlink()
    with pytest.raises(api.AgentPolicyError):service.compile('main',[])
