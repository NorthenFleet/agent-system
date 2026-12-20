from __future__ import annotations
import importlib,json,sqlite3,subprocess
from datetime import datetime,timezone
from pathlib import Path
import pytest

NOW=1794819600.0

@pytest.fixture
def fixture(tmp_path):
    home=tmp_path/'openclaw';workspace=home/'workspace-main';agent=home/'agents/main/agent'
    workspace.mkdir(parents=True);agent.mkdir(parents=True);(home/'state').mkdir()
    config={'agents':{'entries':{'main':{'skills':['ready','disabled','missing','drift']}}},'skills':{'entries':{'disabled':{'enabled':False}}}}
    (home/'openclaw.json').write_text(json.dumps(config))
    store=agent/'openclaw-agent.sqlite'
    with sqlite3.connect(store) as c:
        c.execute('create table session_nodes(entry_json text, updated_at integer)')
        entry={'skillsSnapshot':{'skills':[{'name':'ready'}],'skillFilter':['old'],'version':1},'systemPromptReport':{'workspaceDir':str(home/'old-workspace'),'generatedAt':int((NOW-172800)*1000),'skills':{'entries':[{'name':'ready'}]}}}
        c.execute('insert into session_nodes values(?,?)',(json.dumps(entry),int(NOW*1000)))
    with sqlite3.connect(home/'state/openclaw.sqlite') as c:
        c.executescript('create table skill_usage(skill_file text,skill_key text,skill_name text,skill_source text,last_agent_id text,last_used_at_ms integer,use_count integer);create table cron_run_receipts(receipt_id text,store_key text,job_id text,config_revision text,agent_id text,status text,started_at_ms integer,finished_at_ms integer);create table cron_jobs(store_key text,job_id text,owner_agent_id text,agent_id text,payload_kind text);create table config_machine_state(state_key text,value_json text,updated_at_ms integer);')
        c.execute('insert into skill_usage values(?,?,?,?,?,?,?)',('/private/SKILL.md','ready','ready','workspace','main',int(NOW*1000),3))
        c.execute('insert into cron_jobs values(?,?,?,?,?)',('current','job-1','main','main','agentTurn'))
        c.executemany('insert into cron_run_receipts values(?,?,?,?,?,?,?,?)', [('err','current','job-1','v1','main','error',int((NOW-4000)*1000),int((NOW-3990)*1000)),('ok','current','job-1','v1','main','ok',int((NOW-600)*1000),int((NOW-590)*1000))])
    for root,body in [(home/'skills','new'),(home/'workspace/skills','old')]:
        p=root/'drift/SKILL.md';p.parent.mkdir(parents=True);p.write_text('---\nname: drift\ndescription: test\n---\n'+body)
    rows=[{'name':n,'source':'openclaw-managed','eligible':n not in ['disabled','missing'],'disabled':n=='disabled','blockedByAgentFilter':False,'blockedByAllowlist':False,'modelVisible':n not in ['disabled','missing'],'missing':{'bins':['no-bin'] if n=='missing' else []}} for n in ['ready','disabled','missing','drift']]
    calls=[]
    def runner(cmd,**kw):
        calls.append(cmd)
        if 'skills' in cmd:data={'workspaceDir':str(workspace),'managedSkillsDir':str(home/'skills'),'skills':rows}
        elif 'hooks' in cmd:data={'workspaceDir':str(workspace),'hooks':[{'name':'session-memory','eligible':True,'enabledByConfig':True,'loadable':True,'events':['command:reset']}]}
        elif 'status' in cmd:data={'enabled':True,'jobs':1}
        elif 'cron' in cmd:data={'total':1,'hasMore':False,'snapshotRevision':'fixture','jobs':[{'id':'job-1','agentId':'main','enabled':True,'state':{'lastRunAtMs':int((NOW-600)*1000),'lastRunStatus':'ok','nextRunAtMs':int((NOW+600)*1000)},'schedule':{'kind':'every','everyMs':1200000}}]}
        else:raise AssertionError(cmd)
        return subprocess.CompletedProcess(cmd,0,json.dumps(data),'')
    class Inventory:
        def get_agent_manifest(self,aid):
            from services.openclaw_runtime_inventory_service import RuntimeInventoryError
            if aid!='main':raise RuntimeInventoryError('unknown_agent',not_found=True)
            return {'agent_id':aid,'resolved_workspace':str(workspace),'session_store':str(store),'openclaw_version':'2026.8.2-zh.1','config_fingerprint':'sha256:'+__import__('hashlib').sha256((home/'openclaw.json').read_bytes()).hexdigest(),'observed_at':'now','status':'ready'}
        def list_agent_manifests(self):return [self.get_agent_manifest('main')]
    return {'home':home,'workspace':workspace,'store':store,'rows':rows,'runner':runner,'inventory':Inventory(),'calls':calls,'tmp':tmp_path}

def service(f,**kw):
    try:m=importlib.import_module('services.agent_capability_audit_service')
    except ModuleNotFoundError:pytest.fail('T06 capability audit owner is not implemented')
    return m.AgentCapabilityAuditService(openclaw_home=f['home'],inventory=f['inventory'],runner=f['runner'],package_root=f['tmp']/'package',launch_agents_dir=f['tmp']/'launch',clock=lambda:NOW,**kw)

def skill(result,name):return next(s for s in result['skills'] if s['name']==name)

def test_global_disabled_does_not_become_effective_from_declaration(fixture):
    r=service(fixture).inspect('main');s=skill(r,'disabled')
    assert s['declared'] is True and s['agent_allowed'] is True
    assert s['config_enabled'] is False and s['eligible'] is False
    assert 'globally_disabled' in s['blocked_reasons']

def test_dependency_reason_kept_separate_from_permission(fixture):
    s=skill(service(fixture).inspect('main'),'missing')
    assert s['agent_allowed'] is True and s['eligible'] is False
    assert 'missing_bins:no-bin' in s['blocked_reasons']

def test_same_name_different_hash_copies_are_not_arbitrarily_merged(fixture):
    s=skill(service(fixture).inspect('main'),'drift')
    assert len(s['sources'])==2 and len({x['sha256'] for x in s['sources']})==2
    assert s['source_drift'] is True
    assert s['selected_source']['source']=='openclaw-managed'

def test_old_workspace_and_filter_snapshot_stays_historical(fixture):
    r=service(fixture).inspect('main');s=skill(r,'ready')
    assert s['session_snapshot']['loaded'] is True
    assert s['session_snapshot']['freshness']=='stale'
    assert set(r['session_snapshot']['stale_reasons'])>={'workspace_changed','agent_filter_changed','snapshot_age_exceeded'}
    assert r['summary']['session_loaded']==1 and r['summary']['model_visible']==2

def test_skill_usage_is_not_verified_execution(fixture):
    s=skill(service(fixture).inspect('main'),'ready')
    assert s['last_observed_use']['use_count']==3
    assert s['last_verified_invocation']['status']=='unknown'
    assert s['last_verified_invocation']['reason']=='native_usage_has_no_execution_outcome'

def test_eligible_hooks_do_not_imply_registered_or_triggered(fixture):
    h=service(fixture).inspect('main')['hooks'][0]
    assert h['eligible'] is True and h['registration_observed'] is None
    assert h['recent_trigger']['status']=='unknown'
    assert h['registration_policy']=='not_configured'

def test_recent_cron_success_after_failure_is_recovered(fixture):
    r=service(fixture).inspect('main');j=r['scheduling']['jobs'][0]
    assert j['owner']=='openclaw.cron' and j['agent_id']=='main'
    assert j['health']=='recovered' and j['recent_counts']=={'error':1,'ok':1}
    assert j['latest_receipt']['status']=='ok'

def test_old_failures_outside_window_do_not_poison_current_health(fixture):
    with sqlite3.connect(fixture['home']/'state/openclaw.sqlite') as c:c.execute("update cron_run_receipts set started_at_ms=? where status='error'",(int((NOW-900000)*1000),))
    j=service(fixture).inspect('main')['scheduling']['jobs'][0]
    assert j['health']=='healthy' and j['recent_counts']=={'ok':1}

def test_missing_metadata_stays_unknown_and_reads_never_create_db(fixture):
    fixture['store'].unlink();(fixture['home']/'state/openclaw.sqlite').unlink()
    r=service(fixture).inspect('main')
    assert r['session_snapshot']['status']=='unknown'
    assert skill(r,'ready')['session_snapshot']['loaded'] is None
    assert r['scheduling']['receipt_status']=='unknown'
    assert not fixture['store'].exists() and not (fixture['home']/'state/openclaw.sqlite').exists()

def test_native_failure_does_not_mean_no_skills(fixture):
    def fail(cmd,**kw):return subprocess.CompletedProcess(cmd,1,'SECRET private error','SECRET')
    fixture['runner']=fail
    r=service(fixture).inspect('main')
    assert r['status']=='degraded'
    assert skill(r,'ready')['discovered'] is None
    assert 'SECRET' not in json.dumps(r)

def test_unknown_agent_refused_before_any_capability_cli(fixture):
    from services.openclaw_runtime_inventory_service import RuntimeInventoryError
    with pytest.raises(RuntimeInventoryError):service(fixture).inspect('../bad')
    assert not fixture['calls']

def test_every_native_query_has_explicit_agent_and_is_read_only(fixture):
    service(fixture).inspect('main')
    for c in fixture['calls']:
        if 'skills' in c or 'hooks' in c:assert c[c.index('--agent')+1]=='main'
        assert not set(c)&{'run','enable','disable','update','install','edit','add'}

def test_output_is_versioned_and_omits_private_payloads(fixture):
    r=service(fixture).inspect('main')
    assert r['schema_version']=='agent-capability-audit.v1'
    assert r['config_fingerprint']=='sha256:'+__import__('hashlib').sha256((fixture['home']/'openclaw.json').read_bytes()).hexdigest()
    assert r['observed_at'] and r['openclaw_version']
    assert not set(r)&{'entry_json','prompt','payload','environment','credentials'}

def test_matrix_coverage_uses_manifest_and_shared_owners(fixture):
    r=service(fixture).inspect_all()
    assert r['coverage']=={'expected':1,'observed':1,'degraded':0}
    assert r['agents'][0]['agent_id']=='main'
    assert r['shared_scheduling']['owner']=='launchd'

def test_invalid_launchd_plist_is_diagnostic_not_global_failure(fixture):
    p=fixture['tmp']/'launch';p.mkdir();(p/'ai.openclaw.old.plist').write_text('broken')
    r=service(fixture).inspect_all()
    assert r['shared_scheduling']['jobs'][0]['health']=='invalid_plist'
    assert r['coverage']['observed']==1

def test_registry_bindings_explicitly_are_not_native_permissions(tmp_path,monkeypatch):
    import services.skill_manager as sm
    monkeypatch.setattr(sm,'_skill_roots',lambda:[])
    assert sm.registry_semantics()['binding_authority']=='dashboard_annotation'
    assert sm.registry_semantics()['proves_native_execution'] is False

def test_capability_endpoint_requires_admin(fixture,monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    import routers.agents_router as routes
    from routers.auth_router import get_current_user
    app=FastAPI();app.include_router(routes.router);client=TestClient(app)
    assert client.get('/api/v2/agents/main/capability-audit').status_code==401
    app.dependency_overrides[get_current_user]=lambda:{'role':'user','username':'u'}
    assert client.get('/api/v2/agents/main/capability-audit').status_code==403
    app.dependency_overrides[get_current_user]=lambda:{'role':'admin','username':'admin'}
    monkeypatch.setattr(routes,'capability_audit_service',service(fixture))
    assert client.get('/api/v2/agents/main/capability-audit').status_code==200
    assert client.get('/api/v2/agents/no-such/capability-audit').status_code==404


def test_hook_machine_installs_are_read_using_native_schema(fixture):
    with sqlite3.connect(fixture['home']/'state/openclaw.sqlite') as c:
        c.execute('insert into config_machine_state values(?,?,?)',('hooks.internal.installs',json.dumps({'pack':{'hooks':['session-memory']}}),int(NOW*1000)))
    h=service(fixture).inspect('main')['hooks'][0]
    assert h['registration_policy']=='configured'
    assert h['registration_observed'] is None

def test_unknown_hook_machine_schema_cannot_mean_not_configured(fixture):
    with sqlite3.connect(fixture['home']/'state/openclaw.sqlite') as c:c.execute('drop table config_machine_state')
    assert service(fixture).inspect('main')['hooks'][0]['registration_policy']=='unknown'

def test_scheduler_query_unavailable_cannot_report_healthy(fixture):
    original=fixture['runner']
    def run(cmd,**kwargs):
        if 'cron' in cmd and 'status' in cmd:return subprocess.CompletedProcess(cmd,1,'','')
        return original(cmd,**kwargs)
    fixture['runner']=run
    r=service(fixture).inspect('main')['scheduling']
    assert r['jobs'][0]['health']=='unknown'
    assert r['jobs'][0]['latest_receipt']['status']=='ok'

def test_ambiguous_cron_store_does_not_merge_receipts(fixture):
    with sqlite3.connect(fixture['home']/'state/openclaw.sqlite') as c:
        c.execute('insert into cron_jobs values(?,?,?,?,?)',('retired','job-1','main','main','agentTurn'))
    j=service(fixture).inspect('main')['scheduling']['jobs'][0]
    assert j['health']=='unknown' and j['latest_receipt'] is None
    assert j['receipt_reason']=='ambiguous_native_store'

def test_future_receipt_cannot_be_current_success(fixture):
    with sqlite3.connect(fixture['home']/'state/openclaw.sqlite') as c:c.execute("update cron_run_receipts set started_at_ms=? where status='ok'",(int((NOW+99999)*1000),))
    j=service(fixture).inspect('main')['scheduling']['jobs'][0]
    assert j['health']=='unknown' and j['latest_receipt']['status']=='error'

def test_native_skill_workspace_mismatch_is_reported(fixture):
    original=fixture['runner']
    def run(cmd,**kwargs):
        r=original(cmd,**kwargs)
        if 'skills' in cmd:
            d=json.loads(r.stdout);d['workspaceDir']='/old/workspace';r.stdout=json.dumps(d)
        return r
    fixture['runner']=run
    r=service(fixture).inspect('main')
    assert r['status']=='degraded' and 'native_workspace_mismatch' in r['diagnostics']

def test_native_read_connections_are_closed_after_each_query(fixture,monkeypatch):
    import services.agent_capability_audit_service as m
    connections=[];real=sqlite3.connect
    class Connection(sqlite3.Connection):
        closed=False
        def close(self):self.closed=True;return super().close()
    def connect(*a,**kw):
        c=real(*a,**kw,factory=Connection);connections.append(c);return c
    monkeypatch.setattr(m.sqlite3,'connect',connect)
    s=service(fixture)
    for _ in range(5):s.inspect('main')
    assert connections and all(c.closed for c in connections)

def test_native_plugin_and_custodian_source_hashes_are_available(fixture):
    for root,name in [(fixture['home']/'plugin-skills','plugin'),(fixture['tmp']/'package/custodian-skills','custodian')]:
        p=root/name/'SKILL.md';p.parent.mkdir(parents=True);p.write_text('---\nname: '+name+'\n---\ntest')
    fixture['rows'].extend([{'name':'plugin','source':'openclaw-extra','eligible':True},{'name':'custodian','source':'openclaw-custodian','eligible':True}])
    r=service(fixture).inspect('main')
    for name in ['plugin','custodian']:assert skill(r,name)['selected_source']['sha256']

def test_review_receipts_require_positive_store_attribution(fixture):
    with sqlite3.connect(fixture['home']/'state/openclaw.sqlite') as c:c.execute('delete from cron_jobs')
    j=service(fixture).inspect('main')['scheduling']['jobs'][0]
    assert j['health']=='unknown' and j['latest_receipt'] is None
    assert j['receipt_reason']=='native_store_unattributed'

def test_review_receipts_from_previous_agent_are_not_current_health(fixture):
    with sqlite3.connect(fixture['home']/'state/openclaw.sqlite') as c:c.execute("update cron_run_receipts set agent_id='old-owner'")
    j=service(fixture).inspect('main')['scheduling']['jobs'][0]
    assert j['health']=='unknown' and j['latest_receipt'] is None
    assert j['history_counts']=={'error':1,'ok':1}

def test_review_future_finished_success_is_not_accepted(fixture):
    with sqlite3.connect(fixture['home']/'state/openclaw.sqlite') as c:c.execute("update cron_run_receipts set finished_at_ms=? where status='ok'",(int((NOW+500)*1000),))
    j=service(fixture).inspect('main')['scheduling']['jobs'][0]
    assert j['health']=='unknown' and j['latest_receipt']['status']=='error'
    assert j['excluded_receipt_reasons']['invalid_receipt_time']==1

def _change_native(f,kind,update):
    original=f['runner']
    def run(cmd,**kwargs):
        r=original(cmd,**kwargs)
        if kind in cmd and (kind!='cron' or 'list' in cmd):
            d=json.loads(r.stdout);update(d);r.stdout=json.dumps(d)
        return r
    f['runner']=run

def test_review_newer_cli_failure_invalidates_older_success_health(fixture):
    _change_native(fixture,'cron',lambda d:d['jobs'][0]['state'].update(lastRunStatus='error',lastRunAtMs=int(NOW*1000)))
    j=service(fixture).inspect('main')['scheduling']['jobs'][0]
    assert j['health']=='unknown' and j['latest_receipt']['status']=='ok'
    assert j['current_state_match']=='mismatch'

def test_review_current_revision_conflict_is_not_healthy(fixture):
    _change_native(fixture,'cron',lambda d:d['jobs'][0].update(configRevision='v2'))
    j=service(fixture).inspect('main')['scheduling']['jobs'][0]
    assert j['health']=='unknown' and j['config_revision_match']=='mismatch'

def test_review_cli_pagination_marks_counts_incomplete(fixture):
    _change_native(fixture,'cron',lambda d:d.update(jobs=[],total=201,hasMore=True,nextOffset=200,snapshotRevision='rev1'))
    r=service(fixture).inspect('main')
    assert r['scheduling']['listing_truncated'] is True
    assert r['scheduling']['snapshot_revision']=='rev1'
    assert r['summary']['assigned_cron_jobs'] is None
    assert r['scheduling']['known_assigned_jobs']==0 and r['status']=='degraded'

def test_review_workspace_mismatch_cannot_pin_current_skill(fixture):
    _change_native(fixture,'skills',lambda d:d.update(workspaceDir='/retired'))
    s=skill(service(fixture).inspect('main'),'drift')
    assert s['selected_source'] is None
    assert s['source_verification']['reason']=='native_workspace_mismatch'
    assert s['discovery_workspace']=='/retired'

def test_review_configuration_mismatch_cannot_pin_current_skill(fixture):
    original=fixture['inventory'].get_agent_manifest
    def get(aid):return {**original(aid),'config_fingerprint':'sha256:'+'a'*64}
    fixture['inventory'].get_agent_manifest=get
    s=skill(service(fixture).inspect('main'),'drift')
    assert s['selected_source'] is None
    assert s['source_verification']['reason']=='runtime_config_pin_mismatch'

def test_review_copy_config_and_usage_only_names_stay_visible(fixture):
    p=fixture['home']/'workspace/skills/retired/SKILL.md';p.parent.mkdir(parents=True);p.write_text('---\nname: retired\n---\nold')
    c=json.loads((fixture['home']/'openclaw.json').read_text());c['skills']['entries']['config-only']={'enabled':False};(fixture['home']/'openclaw.json').write_text(json.dumps(c))
    with sqlite3.connect(fixture['home']/'state/openclaw.sqlite') as con:con.execute('insert into skill_usage values(?,?,?,?,?,?,?)',('/old/use/SKILL.md','use-only','use-only','old','main',int(NOW*1000),1))
    r=service(fixture).inspect('main')
    assert skill(r,'retired')['discovered'] is False
    assert skill(r,'retired')['sources'][0]['sha256']
    assert skill(r,'config-only')['config_enabled'] is False
    assert skill(r,'use-only')['last_observed_use']

def test_review_native_selected_symlink_is_hashed_inside_verified_root(fixture):
    target=fixture['home']/'extensions/plugin/skills/plugin/SKILL.md';target.parent.mkdir(parents=True);target.write_text('---\nname: plugin\nversion: 2\n---\nnew')
    parent=fixture['home']/'plugin-skills';parent.mkdir();(parent/'plugin').symlink_to(target.parent,target_is_directory=True)
    fixture['rows'].append({'name':'plugin','source':'openclaw-extra','eligible':True})
    original=fixture['runner']
    def run(cmd,**kw):
        if 'info' in cmd:return subprocess.CompletedProcess(cmd,0,json.dumps({'name':'plugin','source':'openclaw-extra','filePath':str(parent/'plugin/SKILL.md')}),'')
        return original(cmd,**kw)
    fixture['runner']=run
    s=skill(service(fixture).inspect('main'),'plugin')
    assert s['selected_source']['sha256']==__import__('hashlib').sha256(target.read_bytes()).hexdigest()
    assert s['selected_source']['resolved_path']==str(target.resolve())
    assert s['source_verification']['status']=='verified'

def test_review_native_info_outside_roots_is_unverified(fixture):
    p=fixture['tmp']/'private/SKILL.md';p.parent.mkdir();p.write_text('---\nname: unmapped\n---\nprivate')
    fixture['rows'].append({'name':'unmapped','source':'openclaw-extra','eligible':True})
    original=fixture['runner']
    def run(cmd,**kw):
        if 'info' in cmd:return subprocess.CompletedProcess(cmd,0,json.dumps({'name':'unmapped','source':'openclaw-extra','filePath':str(p)}),'')
        return original(cmd,**kw)
    fixture['runner']=run
    s=skill(service(fixture).inspect('main'),'unmapped')
    assert s['selected_source'] is None and s['source_drift'] is None
    assert s['source_verification']['reason']=='native_source_outside_verified_roots'

def test_review_hook_policy_selects_individual_names(fixture):
    p=fixture['home']/'openclaw.json';c=json.loads(p.read_text());c['hooks']={'internal':{'entries':{'another':{'enabled':True}}}};p.write_text(json.dumps(c))
    assert service(fixture).inspect('main')['hooks'][0]['registration_policy']=='not_selected'

def test_review_all_cli_failure_has_unknown_counts_and_coverage(fixture):
    fixture['runner']=lambda cmd,**kw:subprocess.CompletedProcess(cmd,1,'','')
    r=service(fixture).inspect_all()
    assert r['coverage']['observed']==0
    assert r['agents'][0]['summary']['eligible_hooks'] is None
    assert r['agents'][0]['summary']['assigned_cron_jobs'] is None

@pytest.mark.parametrize('explicit,expected',[(True,True),(None,None)])
def test_review_null_native_disabled_keeps_configuration_tristate(fixture,explicit,expected):
    fixture['rows'][0]['disabled']=None
    if explicit is not None:
        p=fixture['home']/'openclaw.json';c=json.loads(p.read_text());c['skills']['entries']['ready']={'enabled':explicit};p.write_text(json.dumps(c))
    s=skill(service(fixture).inspect('main'),'ready')
    assert s['config_enabled'] is expected and 'globally_disabled' not in s['blocked_reasons']

@pytest.mark.parametrize('bad',[[],None,'unsupported'])
def test_review_malformed_missing_shape_degrades_one_agent(fixture,bad):
    fixture['rows'][0]['missing']=bad
    r=service(fixture).inspect_all()
    assert r['coverage']['observed']==0 and r['coverage']['degraded']==1
    assert r['agents'][0]['summary']['discovered'] is None

def test_review_latest_usage_per_file_does_not_get_overwritten(fixture):
    with sqlite3.connect(fixture['home']/'state/openclaw.sqlite') as c:
        c.execute('insert into skill_usage values(?,?,?,?,?,?,?)',('/older/SKILL.md','ready','ready','old','main',int((NOW-600)*1000),999))
    u=skill(service(fixture).inspect('main'),'ready')['last_observed_use']
    assert u['used_at_ms']==int(NOW*1000) and u['use_count']==3
    assert u['use_count_scope']=='native_file_lifetime_all_agents'

@pytest.mark.parametrize('stderr,expected',[('Could not access GUI bootstrap domain: denied',None),('Could not find service "ai.openclaw.test" in domain for user gui: 501',False)])
def test_review_launchd_unknown_domain_is_not_absence(fixture,stderr,expected):
    import plistlib
    p=fixture['tmp']/'launch';p.mkdir();(p/'ai.openclaw.test.plist').write_bytes(plistlib.dumps({'Label':'ai.openclaw.test'}))
    original=fixture['runner']
    def run(cmd,**kw):
        if cmd[0]=='launchctl':return subprocess.CompletedProcess(cmd,113,'',stderr)
        return original(cmd,**kw)
    fixture['runner']=run
    row=service(fixture).inspect_all()['shared_scheduling']['jobs'][0]
    assert row['registered'] is expected
    assert row['health']==('unknown' if expected is None else 'not_registered')

def test_review_hash_and_metadata_are_from_one_read(fixture,monkeypatch):
    import services.skill_manager as sm
    original=Path.read_text
    def read(p,*a,**kw):
        if p.name=='SKILL.md' and p.parent.name=='drift':return '---\nname: changed-between-reads\nversion: 999\n---\nnew'
        return original(p,*a,**kw)
    monkeypatch.setattr(Path,'read_text',read)
    rows=sm.audit_skill_sources(fixture['home'],fixture['workspace'],fixture['tmp']/'package',{})['sources']
    assert any(r['name']=='drift' for r in rows)
    assert not any(r['name']=='changed-between-reads' for r in rows)

def test_review_native_npm_plugin_alias_is_a_manifest_verified_skill_root(fixture):
    import hashlib
    pkg=fixture['home']/'npm/projects/feishu-generation/node_modules/@openclaw/feishu';pkg.mkdir(parents=True)
    (pkg/'openclaw.plugin.json').write_text(json.dumps({'id':'feishu','skills':['./skills']}))
    target=pkg/'skills/plugin/SKILL.md';target.parent.mkdir(parents=True);target.write_text('---\nname: plugin\n---\ncurrent')
    aliases=fixture['home']/'extensions';aliases.mkdir();(aliases/'feishu').symlink_to(pkg,target_is_directory=True)
    links=fixture['home']/'plugin-skills';links.mkdir();(links/'plugin').symlink_to(target.parent,target_is_directory=True)
    fixture['rows'].append({'name':'plugin','source':'openclaw-extra','eligible':True})
    r=service(fixture).inspect('main');s=skill(r,'plugin')
    assert s['selected_source']['sha256']==hashlib.sha256(target.read_bytes()).hexdigest()
    assert r['skill_source_audit']['verified_plugin_manifests'][0]['plugin_id']=='feishu'

def test_review_administrator_route_is_mounted_in_production_app(fixture,monkeypatch):
    from fastapi.testclient import TestClient
    from main_slim_v2 import app
    from routers.auth_router import get_current_user
    import routers.agents_router as routes
    old=dict(app.dependency_overrides)
    try:
        app.dependency_overrides.pop(get_current_user,None)
        client=TestClient(app)
        path='/api/v2/agents/main/capability-audit'
        assert client.get(path).status_code==401
        app.dependency_overrides[get_current_user]=lambda:{'role':'user','username':'u'}
        assert client.get(path).status_code==403
        app.dependency_overrides[get_current_user]=lambda:{'role':'admin','username':'admin'}
        monkeypatch.setattr(routes,'capability_audit_service',service(fixture))
        response=client.get(path)
        assert response.status_code==200
        assert response.json()['agent_id']=='main'
    finally:
        app.dependency_overrides.clear();app.dependency_overrides.update(old)

def test_review_native_npm_managed_link_without_extension_alias_is_verified(fixture):
    import hashlib
    pkg=fixture['home']/'npm/projects/feishu-generation/node_modules/@openclaw/feishu';pkg.mkdir(parents=True)
    (pkg/'openclaw.plugin.json').write_text(json.dumps({'id':'feishu','skills':['./skills']}))
    target=pkg/'skills/plugin/SKILL.md';target.parent.mkdir(parents=True);target.write_text('---\nname: plugin\n---\ncurrent')
    links=fixture['home']/'plugin-skills';links.mkdir();(links/'plugin').symlink_to(target.parent,target_is_directory=True)
    fixture['rows'].append({'name':'plugin','source':'openclaw-extra','eligible':True})
    s=skill(service(fixture).inspect('main'),'plugin')
    assert s['selected_source']['sha256']==hashlib.sha256(target.read_bytes()).hexdigest()

def test_review_npm_plugin_manifest_cannot_authorize_undeclared_source_root(fixture):
    pkg=fixture['home']/'npm/projects/feishu-generation/node_modules/@openclaw/feishu';pkg.mkdir(parents=True)
    (pkg/'openclaw.plugin.json').write_text(json.dumps({'id':'feishu','skills':['./declared-skills']}));(pkg/'declared-skills').mkdir()
    target=pkg/'private/plugin/SKILL.md';target.parent.mkdir(parents=True);target.write_text('---\nname: plugin\n---\nprivate')
    links=fixture['home']/'plugin-skills';links.mkdir();(links/'plugin').symlink_to(target.parent,target_is_directory=True)
    fixture['rows'].append({'name':'plugin','source':'openclaw-extra','eligible':True})
    assert skill(service(fixture).inspect('main'),'plugin')['selected_source'] is None

@pytest.mark.parametrize('stage,field,summary_key',[('skills','eligible','eligible'),('skills','modelVisible','model_visible'),('hooks','eligible','eligible_hooks')])
def test_review_unknown_stage_flag_is_not_a_zero_count(fixture,stage,field,summary_key):
    if stage=='skills':fixture['rows'][0][field]=None
    else:_change_native(fixture,'hooks',lambda d:d['hooks'][0].update({field:None}))
    r=service(fixture).inspect('main')
    assert r['summary'][summary_key] is None
