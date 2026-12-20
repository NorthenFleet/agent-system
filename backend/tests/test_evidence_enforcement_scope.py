"""T04: real state transitions and durable receipts, with no model/network calls."""
import asyncio
import copy
import hashlib
import json
from pathlib import Path

import pytest

from services.command_center_service import CommandCenterService, InvalidMissionTransition
from services.command_center_worker import CommandCenterWorker, normalize_plan
from services.execution_contract_ids import contract_items
from services.openclaw_task_executor import ExecutionResult
from services.work_run_service import WorkRunService


PROJECT = {'id': 'verified-pilot-project', 'name': 'Controlled project',
           'project_type': 'software', 'status': 'active'}
VERSION = 't04-test.v1'


class ControlledContext:
    def __init__(self, pack):
        self.pack = pack
    def get_pack(self, pack_id):
        return copy.deepcopy(self.pack) if pack_id == self.pack['id'] else None
    def render_prompt_context(self, value, **kwargs):
        return 'Synthetic controlled context'
    def record_memory_effect(self, **kwargs):
        return {}


def policy_file(tmp_path, monkeypatch, *, enabled=True):
    policy = {'schema_version': 'execution-evidence-policy.v1', 'version': VERSION,
              'enabled': enabled, 'projects': [{'project_id': PROJECT['id'],
              'task_types': ['analysis', 'testing'], 'artifact_root': str(tmp_path / 'artifacts')}]}
    path = tmp_path / 'policy.json'
    path.write_text(json.dumps(policy))
    monkeypatch.setenv('COMMAND_CENTER_EVIDENCE_POLICY_PATH', str(path))
    monkeypatch.setenv('COMMAND_CENTER_EVIDENCE_ENFORCEMENT', 'shadow')
    return path, policy


def prepare(tmp_path, monkeypatch, *, outside=False, enabled=True, steps=None, max_attempts=1):
    path, policy = policy_file(tmp_path, monkeypatch, enabled=enabled)
    service = CommandCenterService(str(tmp_path / 'missions.db'),
        project_provider=lambda: [PROJECT, {**PROJECT, 'id': 'other-project'}])
    mission = service.create_mission(objective='Controlled evidence acceptance', requested_by='audit',
        project_id='other-project' if outside else PROJECT['id'], context={'business_flow_key': 'general'})
    service.claim_planning_mission('planner')
    raw = {'order_index': 1, 'title': 'Read-only verification', 'description': 'Inspect synthetic input',
           'task_type': 'analysis', 'agent_id': 'optimus', 'risk_class': 'L1', 'side_effect': False,
           'required_tools': ['test_runner'], 'evidence_required': ['test_output'],
           'acceptance_criteria': ['Controlled check passed'],
           'output_contract': {'artifact_types': ['test_report'], 'required_fields': ['summary', 'evidence_refs']},
           'max_attempts': max_attempts, 'depends_on': []}
    planning_pack = {'id': 'planning-controlled', 'version': 1, 'status': 'ready', 'items': [], 'citations': [],
        'retrieval_health': {'agent_policy': {'status': 'ready', 'receipt': {
            'policy_version': 'controlled-rule.v1', 'policy_hash': 'a' * 64,
            'manifest_sha256': 'b' * 64, 'runtime_config_fingerprint': 'c' * 64}}}}
    planning_binding = service.bind_context_pack(mission['id'], plan_version=1, purpose='planning', agent_id='optimus', pack=planning_pack)
    planned = service.save_plan(mission['id'], {'summary': 'Controlled plan', 'risk_level': 'low',
                                              'steps': steps or [raw]}, _planning_binding=planning_binding)
    service.approve(mission['id'], decided_by='audit')
    service.activate_approved_missions()
    step = service.claim_ready_steps('controlled-runner', limit=1)[0]
    pack = {'id': 'context-controlled', 'version': 1, 'status': 'ready', 'items': [], 'citations': [],
            'retrieval_health': {'agent_policy': {'status': 'ready', 'receipt': {
                'policy_version': 'controlled-rule.v1', 'policy_hash': 'a' * 64,
                'manifest_sha256': 'b' * 64, 'runtime_config_fingerprint': 'c' * 64}}}}
    binding = service.bind_context_pack(mission['id'], plan_version=1, purpose='execution',
        step_id=step['id'], agent_id=step['agent_id'], pack=pack)
    report = tmp_path / 'artifacts' / mission['id'] / 'v1' / step['id'] / 'report.txt'
    report.parent.mkdir(parents=True)
    report.write_text('1 passed\n', encoding='utf-8')
    evidence_id = contract_items(step, 'evidence_required')[0]['id']
    criterion_id = contract_items(step, 'acceptance_criteria')[0]['id']
    receipt_binding = {'mission_id': mission['id'], 'project_id': mission['project_id'], 'plan_version': 1,
        'step_id': step['id'], 'work_run_id': step.get('work_run_id'), 'binding_id': binding['id'],
        'context_pack_id': pack['id'], 'context_pack_version': 1,
        'policy_version': 'controlled-rule.v1', 'policy_hash': 'a' * 64}
    result = {'success': True, 'outcome': 'succeeded', 'summary': 'Controlled check passed',
        'tools_used': ['exec'], 'risk_notes': 'none', 'receipt_binding': receipt_binding,
        'artifacts': [{'artifact_key': 'report', 'artifact_type': 'test_report', 'title': 'Controlled output',
                       'uri': str(report), 'content_hash': hashlib.sha256(report.read_bytes()).hexdigest()}],
        'evidence': [{'requirement_id': evidence_id, 'evidence_type': 'test_output',
                      'source_ref': str(report), 'summary': '1 passed', 'artifact_key': 'report'}],
        'acceptance_results': [{'criterion_id': criterion_id, 'criterion': 'Controlled check passed',
                               'status': 'pass', 'evidence_refs': [str(report)]}]}
    return service, mission, step, result, report, path, policy, planned


def finish(service, step, result):
    return service.complete_step(step['id'], result=result, success=True,
        actor=step['agent_id'], lease_token=step['lease_token'])


@pytest.mark.parametrize('case,want', [
    ('complete', 'completed'), ('missing', 'failed'), ('hash', 'failed'), ('source', 'failed'),
    ('old_plan', 'failed'), ('duplicate', 'completed'), ('ack', 'failed'),
    ('explicit_fail', 'failed'), ('expired', 'running'), ('outside', 'completed'),
])
def test_ten_controlled_evidence_cases(tmp_path, monkeypatch, case, want):
    service, mission, step, result, report, *_ = prepare(tmp_path, monkeypatch, outside=case == 'outside')
    if case in {'missing', 'outside'}:
        result['evidence'] = []
        result['acceptance_results'] = []
    elif case == 'hash':
        result['artifacts'][0]['content_hash'] = '0' * 64
    elif case == 'source':
        report.unlink()
    elif case == 'old_plan':
        result['receipt_binding']['plan_version'] = 0
        result['evidence'][0]['requirement_id'] = 'ev-from-old-plan'
    elif case == 'ack':
        result = {'success': True, 'outcome': 'succeeded', 'summary': 'Delegation ACK accepted'}
    elif case == 'explicit_fail':
        result['acceptance_results'][0]['status'] = 'fail'
    elif case == 'expired':
        with service.connect() as conn:
            conn.execute("UPDATE mission_steps SET lease_expires_at='2000-01-01T00:00:00+00:00' WHERE id=?", (step['id'],))
    if case == 'expired':
        with pytest.raises(InvalidMissionTransition):
            finish(service, step, result)
        delivery = service.get_delivery_evidence(mission['id'])
        assert delivery['artifacts'] == [] and delivery['evidence'] == [] and delivery['acceptance_gates'] == []
    else:
        completed = finish(service, step, result)
        assert completed['status'] == want
        quality = completed['result']['execution_quality']
        assert quality['accepted'] is (want == 'completed')
        assert quality['enforced'] is (case != 'outside')
        if case == 'duplicate':
            before = service.get_delivery_evidence(mission['id'])
            with pytest.raises(InvalidMissionTransition):
                finish(service, step, result)
            assert service.get_delivery_evidence(mission['id']) == before
        if want == 'failed':
            assert service.claim_evaluation_mission('evaluator') is None
            assert service.get_mission(mission['id'])['status'] == 'waiting_feedback'
        else:
            evaluating = service.claim_evaluation_mission('evaluator')
            assert evaluating['id'] == mission['id']
            gates = service.get_delivery_evidence(mission['id'])['acceptance_gates']
            delivery_gate = next(g for g in gates if g['gate_type'] == 'delivery_evidence')
            assert delivery_gate['accepted']
            assert bool(delivery_gate['enforced']) is (case != 'outside')
    assert service.get_mission(mission['id'])['steps'][0]['status'] == want
    assert service.get_mission_run_ledger(mission['id'])['run']['id']


def test_scope_is_pinned_before_approval_and_configuration_cannot_weaken_it(tmp_path, monkeypatch):
    service, _, step, result, _, path, policy, planned = prepare(tmp_path, monkeypatch)
    assert planned['plan']['raw_plan']['steps'][0]['evidence_scope']['policy_version'] == VERSION
    policy['enabled'] = False
    path.write_text(json.dumps(policy))
    result['evidence'] = []
    assert finish(service, step, result)['status'] == 'failed'


def test_missing_packaged_policy_cannot_turn_off_enrollment(tmp_path, monkeypatch):
    import services.evidence_scope_policy as module
    monkeypatch.delenv('COMMAND_CENTER_EVIDENCE_POLICY_PATH', raising=False)
    monkeypatch.setattr(module, '__file__', str(tmp_path / 'services/evidence_scope_policy.py'))
    with pytest.raises((ValueError, FileNotFoundError)):
        module.load_evidence_policy()


def test_old_plan_is_not_retroactively_enrolled(tmp_path, monkeypatch):
    service, _, step, result, _, path, policy, _ = prepare(tmp_path, monkeypatch, enabled=False)
    policy['enabled'] = True
    path.write_text(json.dumps(policy))
    result['evidence'] = []
    assert finish(service, step, result)['status'] == 'completed'


@pytest.mark.parametrize('field,value', [('project_id', 'other-project'), ('mission_id', 'other-mission'),
    ('step_id', 'other-step'), ('plan_version', 2), ('context_pack_id', 'old-context'),
    ('context_pack_version', 2), ('policy_version', 'old-rule'), ('policy_hash', 'b' * 64),
    ('binding_id', 'other-binding'), ('work_run_id', 'other-run')])
def test_receipt_binding_must_match_server_context(tmp_path, monkeypatch, field, value):
    service, _, step, result, *_ = prepare(tmp_path, monkeypatch)
    result['receipt_binding'][field] = value
    completed = finish(service, step, result)
    assert completed['status'] == 'failed'
    assert any('binding' in blocker for blocker in completed['result']['execution_quality']['blockers'])


def test_missing_context_does_not_accept_self_asserted_receipt(tmp_path, monkeypatch):
    service, _, step, result, *_ = prepare(tmp_path, monkeypatch)
    with service.connect() as conn:
        conn.execute('DELETE FROM mission_context_bindings WHERE step_id=?', (step['id'],))
    assert finish(service, step, result)['status'] == 'failed'


@pytest.mark.parametrize('mutation', ['unresolved_ref', 'cross_step_file', 'legacy_ids', 'wrong_type'])
def test_scope_requires_current_resolvable_sources(tmp_path, monkeypatch, mutation):
    service, _, step, result, report, *_ = prepare(tmp_path, monkeypatch)
    if mutation == 'unresolved_ref':
        result['evidence'][0]['source_ref'] = 'https://unverified.invalid/report'
        result['acceptance_results'][0]['evidence_refs'] = ['https://unverified.invalid/report']
    elif mutation == 'cross_step_file':
        other = tmp_path / 'artifacts' / 'other-mission' / 'v1' / 'other-step' / 'report.txt'
        other.parent.mkdir(parents=True);other.write_bytes(report.read_bytes())
        result['artifacts'][0]['uri'] = str(other)
        result['evidence'][0]['source_ref'] = str(other)
        result['acceptance_results'][0]['evidence_refs'] = [str(other)]
    elif mutation == 'legacy_ids':
        result['evidence'][0].pop('requirement_id')
        result['acceptance_results'][0].pop('criterion_id')
    else:
        result['evidence'][0]['evidence_type'] = 'context_pack'
    assert finish(service, step, result)['status'] == 'failed'


def test_existing_strict_mode_is_preserved_outside_scope(tmp_path, monkeypatch):
    service, _, step, result, *_ = prepare(tmp_path, monkeypatch, outside=True)
    monkeypatch.setenv('COMMAND_CENTER_EVIDENCE_ENFORCEMENT', 'strict')
    result['evidence'] = []
    assert finish(service, step, result)['status'] == 'failed'


def test_model_cannot_opt_out_of_server_selected_scope(tmp_path, monkeypatch):
    service, mission, step, _, *_ = prepare(tmp_path, monkeypatch)
    assert step.get('evidence_scope', {}).get('enforced') is True
    assert service.get_mission(mission['id'])['plan']['raw_plan']['steps'][0]['evidence_scope']['project_id'] == PROJECT['id']


def test_required_evidence_alias_is_normalized_before_default_requirements():
    plan = normalize_plan({'steps': [{'title': 'Verify', 'task_type': 'analysis', 'agent_id': 'optimus',
        'required_evidence': ['test_output']}]} , 'Controlled check')
    assert plan['steps'][0]['evidence_required'] == ['test_output']
    assert 'required_evidence' not in plan['steps'][0]


@pytest.mark.parametrize('mutation', ['deleted', 'changed'])
def test_delivery_rechecks_the_current_source_after_step_completion(tmp_path, monkeypatch, mutation):
    service, mission, step, result, report, *_ = prepare(tmp_path, monkeypatch)
    assert finish(service, step, result)['status'] == 'completed'
    if mutation == 'deleted':
        report.unlink()
    else:
        report.write_text('changed after receipt')
    completed = service.complete_mission(mission['id'], summary='Evaluator says passed', success=True)
    assert completed['status'] == 'waiting_feedback'
    gate = next(g for g in service.get_delivery_evidence(mission['id'])['acceptance_gates'] if g['gate_type'] == 'delivery_evidence')
    assert gate['enforced'] and not gate['accepted']


def test_delivery_does_not_choose_only_the_first_outside_scope_step(tmp_path, monkeypatch):
    steps = [{'order_index': i, 'title': f'Controlled step {i}', 'task_type': task_type,
              'agent_id': 'optimus', 'risk_class': 'L1', 'side_effect': False,
              'required_tools': ['test_runner'], 'evidence_required': ['test_output'],
              'acceptance_criteria': ['Controlled check passed'], 'depends_on': [], 'max_attempts': 1}
             for i, task_type in [(1, 'coordination'), (2, 'analysis')]]
    service, mission, *_ = prepare(tmp_path, monkeypatch, steps=steps)
    result = service.complete_mission(mission['id'], summary='ACK is not delivery', success=True)
    assert result['status'] == 'waiting_feedback'


def test_scope_receipts_persist_stable_requirement_and_version_provenance(tmp_path, monkeypatch):
    service, mission, step, result, *_ = prepare(tmp_path, monkeypatch)
    assert finish(service, step, result)['status'] == 'completed'
    delivery = service.get_delivery_evidence(mission['id'])
    evidence = delivery['evidence'][0]
    assert evidence['metadata']['requirement_id'] == result['evidence'][0]['requirement_id']
    assert evidence['metadata']['execution_binding'] == result['receipt_binding']
    assert delivery['artifacts'][0]['metadata']['execution_binding'] == result['receipt_binding']


@pytest.mark.parametrize('mutation', ['planning_replaced', 'planning_missing', 'execution_rule', 'execution_manifest'])
def test_completion_must_use_the_approved_planning_snapshot(tmp_path, monkeypatch, mutation):
    service, mission, step, result, *_ = prepare(tmp_path, monkeypatch)
    with service.connect() as conn:
        if mutation == 'planning_replaced':
            conn.execute("UPDATE mission_context_bindings SET context_pack_id='new-unapproved-context' WHERE mission_id=? AND purpose='planning'", (mission['id'],))
        elif mutation == 'planning_missing':
            conn.execute("DELETE FROM mission_context_bindings WHERE mission_id=? AND purpose='planning'", (mission['id'],))
        else:
            row = conn.execute("SELECT retrieval_health_json FROM mission_context_bindings WHERE step_id=?", (step['id'],)).fetchone()
            health = json.loads(row['retrieval_health_json'])
            if mutation == 'execution_rule':
                health['agent_policy']['receipt']['policy_version'] = 'unapproved-rule.v2'
                result['receipt_binding']['policy_version'] = 'unapproved-rule.v2'
            else:
                health['agent_policy']['receipt']['manifest_sha256'] = 'd' * 64
            conn.execute('UPDATE mission_context_bindings SET retrieval_health_json=? WHERE step_id=?', (json.dumps(health), step['id']))
    completed = finish(service, step, result)
    assert completed['status'] == 'failed'
    assert completed['result']['recovery_control']['requires_replan'] is True


def test_stable_requirement_ids_do_not_collapse_in_persisted_evidence(tmp_path, monkeypatch):
    raw = {'order_index': 1, 'title': 'Verify twice', 'task_type': 'analysis', 'agent_id': 'optimus',
           'risk_class': 'L1', 'side_effect': False, 'required_tools': ['test_runner'],
           'evidence_required': ['test_output', 'test_report'], 'acceptance_criteria': ['Controlled check passed'],
           'output_contract': {'artifact_types': ['test_report']}, 'max_attempts': 1}
    service, mission, step, result, *_ = prepare(tmp_path, monkeypatch, steps=[raw])
    items = contract_items(step, 'evidence_required')
    result['evidence'][0]['evidence_type'] = 'test_report'
    result['evidence'].append({**result['evidence'][0], 'requirement_id': items[1]['id']})
    assert finish(service, step, result)['status'] == 'completed'
    evidence = service.get_delivery_evidence(mission['id'])['evidence']
    assert len(evidence) == 2
    assert {e['metadata']['requirement_id'] for e in evidence} == {i['id'] for i in items}


@pytest.mark.parametrize('changed_context,want', [(False, 'completed'), (True, 'failed'), ('before_render', 'failed')])
def test_worker_captures_binding_before_execution_and_work_run_is_not_repeated(tmp_path, monkeypatch, changed_context, want):
    service, mission, step, result, _, *_ = prepare(tmp_path, monkeypatch)
    pack = {'id': 'context-controlled', 'version': 1, 'status': 'ready', 'items': [], 'citations': [],
            'retrieval_health': {'agent_policy': {'status': 'ready', 'receipt': {
                'policy_version': 'controlled-rule.v1', 'policy_hash': 'a' * 64,
                'manifest_sha256': 'b' * 64, 'runtime_config_fingerprint': 'c' * 64}}}}
    counter = tmp_path / 'actual-executions.log'

    class ContextDuringRender(ControlledContext):
        def get_pack(self, pack_id):
            value = super().get_pack(pack_id)
            if changed_context == 'before_render':
                service.bind_context_pack(mission['id'], plan_version=1, purpose='execution', step_id=step['id'],
                    agent_id=step['agent_id'], pack={**pack, 'id': 'replaced-during-render', 'version': 2})
            return value

    class Executor:
        async def execute(self, command, command_args=None, timeout_seconds=300):
            with counter.open('a') as handle:
                handle.write('executed\n')
            if changed_context is True:
                service.bind_context_pack(mission['id'], plan_version=1, purpose='execution', step_id=step['id'],
                    agent_id=step['agent_id'], pack={**pack, 'id': 'unapproved-execution-context', 'version': 2})
            reply = {**result, 'receipt_binding': {'forged': 'model claim must not replace server capture'}}
            return ExecutionResult(success=True, output=json.dumps(reply))

    work_runs = WorkRunService(service.db_path)
    worker = CommandCenterWorker(service=service, work_runs=work_runs, executor=Executor(), context_service=ContextDuringRender(pack))
    asyncio.run(worker._execute_step(step))
    completed = service.get_mission(mission['id'])['steps'][0]
    assert completed['status'] == want
    if changed_context == 'before_render':
        assert not counter.exists()
        assert completed['result']['recovery_control']['requires_replan']
        with work_runs.connect() as conn:
            assert conn.execute('SELECT count(*) FROM work_runs').fetchone()[0] == 1
            assert conn.execute('SELECT status FROM work_runs').fetchone()[0] == 'failed'
        return
    assert completed['result']['receipt_binding']['context_pack_id'] == 'context-controlled'
    assert completed['result']['receipt_binding']['work_run_id'] == completed['work_run_id']
    if changed_context:
        assert completed['result']['recovery_control']['requires_replan']
    else:
        before = service.get_delivery_evidence(mission['id'])
        asyncio.run(worker._execute_step(step))
        assert service.get_delivery_evidence(mission['id']) == before
    assert counter.read_text().splitlines() == ['executed']
    with work_runs.connect() as conn:
        assert conn.execute('SELECT count(*) FROM work_runs').fetchone()[0] == 1


def test_same_scoped_attempt_cannot_execute_twice_concurrently(tmp_path, monkeypatch):
    service, mission, step, result, *_ = prepare(tmp_path, monkeypatch)
    pack = {'id': 'context-controlled', 'version': 1, 'status': 'ready', 'items': [], 'citations': []}
    counter = tmp_path / 'concurrent-executions.log'
    work_runs = WorkRunService(service.db_path)

    async def scenario():
        started, release = asyncio.Event(), asyncio.Event()

        class Executor:
            async def execute(self, command, command_args=None, timeout_seconds=300):
                with counter.open('a') as handle:
                    handle.write('executed\n')
                if len(counter.read_text().splitlines()) == 1:
                    started.set()
                    await release.wait()
                return ExecutionResult(success=True, output=json.dumps(result))

        worker = CommandCenterWorker(service=service, work_runs=work_runs, executor=Executor(), context_service=ControlledContext(pack))
        first = asyncio.create_task(worker._execute_step(step))
        await asyncio.wait_for(started.wait(), timeout=3)
        try:
            await asyncio.wait_for(worker._execute_step(step), timeout=3)
            middle_status = service.get_mission(mission['id'])['steps'][0]['status']
        finally:
            release.set()
            await first
        assert middle_status == 'running'

    asyncio.run(scenario())
    assert counter.read_text().splitlines() == ['executed']
    assert service.get_mission(mission['id'])['steps'][0]['status'] == 'completed'
    with work_runs.connect() as conn:
        assert conn.execute('SELECT count(*) FROM work_runs').fetchone()[0] == 1


def test_corrected_receipt_links_the_current_artifact_revision(tmp_path, monkeypatch):
    service, mission, step, result, report, *_ = prepare(tmp_path, monkeypatch, max_attempts=2)
    incomplete = copy.deepcopy(result)
    incomplete['acceptance_results'] = []
    assert finish(service, step, incomplete)['status'] == 'ready'
    second = service.claim_ready_steps('controlled-runner', limit=1)[0]
    report.write_text('2 passed\n', encoding='utf-8')
    digest = hashlib.sha256(report.read_bytes()).hexdigest()
    result['artifacts'][0]['content_hash'] = digest
    assert finish(service, second, result)['status'] == 'completed'
    delivery = service.get_delivery_evidence(mission['id'])
    current = next(a for a in delivery['artifacts'] if a['content_hash'] == digest)
    assert any(e['artifact_id'] == current['id'] for e in delivery['evidence'])


def test_user_step_input_cannot_replace_canonical_work_run_context(tmp_path, monkeypatch):
    raw = {'order_index': 1, 'title': 'Verify input binding', 'task_type': 'analysis', 'agent_id': 'optimus',
           'risk_class': 'L1', 'side_effect': False, 'required_tools': ['test_runner'],
           'evidence_required': ['test_output'], 'acceptance_criteria': ['Controlled check passed'],
           'output_contract': {'artifact_types': ['test_report']}, 'max_attempts': 1,
           'input': {'mission_id': 'forged-mission', 'plan_version': 999, 'step': 'forged-step',
                     'context_binding': {'context_pack_id': 'forged-context'}}}
    service, mission, step, result, *_ = prepare(tmp_path, monkeypatch, steps=[raw])

    class Executor:
        async def execute(self, command, command_args=None, timeout_seconds=300):
            return ExecutionResult(success=True, output=json.dumps(result))

    work_runs = WorkRunService(service.db_path)
    worker = CommandCenterWorker(service=service, work_runs=work_runs, executor=Executor(),
        context_service=ControlledContext({'id': 'context-controlled', 'version': 1, 'status': 'ready', 'items': []}))
    asyncio.run(worker._execute_step(step))
    completed = service.get_mission(mission['id'])['steps'][0]
    assert completed['status'] == 'completed'
    with work_runs.connect() as conn:
        context = json.loads(conn.execute('SELECT input_context FROM work_runs WHERE id=?', (completed['work_run_id'],)).fetchone()[0])
    assert context['mission_id'] == mission['id']
    assert context['plan_version'] == 1
    assert context['step']['id'] == step['id']
    assert context['context_binding']['context_pack_id'] == 'context-controlled'


@pytest.mark.parametrize('mutation', ['missing_key', 'wrong_key', 'ambiguous_key'])
def test_scoped_evidence_must_link_its_actual_artifact(tmp_path, monkeypatch, mutation):
    service, _, step, result, report, *_ = prepare(tmp_path, monkeypatch)
    if mutation == 'missing_key':
        result['evidence'][0].pop('artifact_key')
    else:
        other = report.with_name('other-report.txt')
        other.write_text('another valid source', encoding='utf-8')
        result['artifacts'].append({'artifact_key': 'other' if mutation == 'wrong_key' else 'report',
            'artifact_type': 'test_report', 'title': 'Other report', 'uri': str(other),
            'content_hash': hashlib.sha256(other.read_bytes()).hexdigest()})
        if mutation == 'wrong_key':
            result['evidence'][0]['artifact_key'] = 'other'
    assert finish(service, step, result)['status'] == 'failed'


def test_duplicate_identical_artifact_items_remain_idempotent(tmp_path, monkeypatch):
    service, mission, step, result, *_ = prepare(tmp_path, monkeypatch)
    result['artifacts'].append(copy.deepcopy(result['artifacts'][0]))
    assert finish(service, step, result)['status'] == 'completed'
    assert len(service.get_delivery_evidence(mission['id'])['artifacts']) == 1
