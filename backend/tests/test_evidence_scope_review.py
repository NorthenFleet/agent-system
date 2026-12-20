"""Reproductions of the independent T04 review findings; isolated real state."""
import asyncio
import copy
import hashlib
import json
import threading
from pathlib import Path

import pytest

from tests.test_evidence_enforcement_scope import PROJECT, ControlledContext, policy_file, prepare, finish
from services.command_center_service import CommandCenterService, CommandCenterError
from services.command_center_worker import CommandCenterWorker, normalize_plan
from services.openclaw_task_executor import ExecutionResult
from services.work_run_service import WorkRunService


def pack(name='context-controlled', version=1):
    return {'id': name, 'version': version, 'status': 'ready', 'items': [], 'citations': [],
        'retrieval_health': {'agent_policy': {'status': 'ready', 'receipt': {
            'policy_version': 'controlled-rule.v1', 'policy_hash': 'a' * 64,
            'manifest_sha256': 'b' * 64, 'runtime_config_fingerprint': 'c' * 64}}}}


def raw_plan(agent='optimus', task_type='analysis'):
    return {'summary': 'Controlled plan', 'risk_level': 'low', 'steps': [{
        'title': 'Verify synthetic source', 'description': 'Read and verify', 'agent_id': agent,
        'task_type': task_type, 'required_tools': ['test_runner'], 'evidence_required': ['test_output'],
        'acceptance_criteria': ['Controlled check passed'], 'risk_class': 'L1', 'side_effect': False,
        'output_contract': {'artifact_types': ['test_report']}, 'max_attempts': 1}]}


@pytest.mark.parametrize('component', ['step', 'version', 'mission'])
def test_prior_directory_cannot_be_aliased_as_current_report(tmp_path, monkeypatch, component):
    service, _, step, result, report, *_ = prepare(tmp_path, monkeypatch)
    target = report.parent if component == 'step' else report.parent.parent if component == 'version' else report.parent.parent.parent
    old = tmp_path / ('old-' + component)
    target.rename(old)
    target.symlink_to(old, target_is_directory=True)
    completed = finish(service, step, result)
    assert completed['status'] == 'failed'


def test_delivery_rejects_step_directory_redirect_after_success(tmp_path, monkeypatch):
    service, mission, step, result, report, *_ = prepare(tmp_path, monkeypatch)
    assert finish(service, step, result)['status'] == 'completed'
    old = tmp_path / 'prior-step'
    report.parent.rename(old)
    report.parent.symlink_to(old, target_is_directory=True)
    assert service.complete_mission(mission['id'], summary='No new proof', success=True)['status'] == 'waiting_feedback'


def expire(service, step):
    with service.connect() as conn:
        conn.execute("UPDATE mission_steps SET lease_expires_at='2000-01-01T00:00:00+00:00' WHERE id=?", (step['id'],))


def test_interrupted_reserved_execution_does_not_autorun_another_attempt(tmp_path, monkeypatch):
    service, mission, step, result, *_ = prepare(tmp_path, monkeypatch, max_attempts=2)
    counter = tmp_path / 'launched.log'
    work_runs = WorkRunService(service.db_path)

    async def scenario():
        started = asyncio.Event()
        class Executor:
            async def execute(self, *args, **kwargs):
                counter.write_text('launched\n')
                started.set()
                await asyncio.Event().wait()
        worker = CommandCenterWorker(service=service, work_runs=work_runs, executor=Executor(), context_service=ControlledContext(pack()))
        task = asyncio.create_task(worker._execute_step(step))
        await asyncio.wait_for(started.wait(), 3)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    asyncio.run(scenario())
    expire(service, step)
    assert service.requeue_stale_steps() == 1
    assert service.claim_ready_steps('replacement', limit=1) == []
    current = service.get_mission(mission['id'])['steps'][0]
    assert current['status'] == 'failed'
    assert current['result']['recovery_control']['requires_replan']
    assert counter.read_text().splitlines() == ['launched']


def test_orphaned_reservation_is_detected_before_attach(tmp_path, monkeypatch):
    service, mission, step, *_ = prepare(tmp_path, monkeypatch, max_attempts=2)
    work_runs = WorkRunService(service.db_path)
    def crash(*args, **kwargs):
        raise asyncio.CancelledError()
    monkeypatch.setattr(service, 'attach_work_run', crash)
    worker = CommandCenterWorker(service=service, work_runs=work_runs, context_service=ControlledContext(pack()))
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(worker._execute_step(step))
    assert not service.get_mission(mission['id'])['steps'][0]['work_run_id']
    expire(service, step)
    service.requeue_stale_steps()
    assert service.claim_ready_steps('replacement', limit=1) == []
    assert service.get_mission(mission['id'])['steps'][0]['result']['recovery_control']['requires_replan']


def test_scoped_attempt_budget_applies_without_generic_recovery(tmp_path, monkeypatch):
    service, mission, step, *_ = prepare(tmp_path, monkeypatch, max_attempts=1)
    monkeypatch.setattr(service, '_recovery_enabled', lambda: False)
    expire(service, step)
    service.requeue_stale_steps()
    assert service.claim_ready_steps('replacement', limit=1) == []
    assert service.get_mission(mission['id'])['steps'][0]['result']['recovery_control']['requires_replan']


def test_unreserved_expiry_with_budget_can_retry(tmp_path, monkeypatch):
    service, _, step, *_ = prepare(tmp_path, monkeypatch, max_attempts=2)
    expire(service, step)
    service.requeue_stale_steps()
    second = service.claim_ready_steps('replacement', limit=1)
    assert len(second) == 1 and second[0]['attempt_count'] == 2


def test_recorded_safe_evidence_retry_still_executes_next_attempt(tmp_path, monkeypatch):
    service, mission, step, result, *_ = prepare(tmp_path, monkeypatch, max_attempts=2)
    count = tmp_path / 'safe-attempts.log'
    class Executor:
        async def execute(self, *args, **kwargs):
            with count.open('a') as handle:
                handle.write('executed\n')
            reply = copy.deepcopy(result)
            if len(count.read_text().splitlines()) == 1:
                reply['acceptance_results'] = []
            return ExecutionResult(success=True, output=json.dumps(reply))
    runs = WorkRunService(service.db_path)
    worker = CommandCenterWorker(service=service, work_runs=runs, executor=Executor(), context_service=ControlledContext(pack()))
    asyncio.run(worker._execute_step(step))
    assert service.get_mission(mission['id'])['steps'][0]['status'] == 'ready'
    second = service.claim_ready_steps('replacement', limit=1)[0]
    asyncio.run(worker._execute_step(second))
    assert service.get_mission(mission['id'])['steps'][0]['status'] == 'completed'
    assert count.read_text().splitlines() == ['executed', 'executed']


def test_cold_duplicate_has_one_context_binding_and_one_accepted_execution(tmp_path, monkeypatch):
    service, mission, step, result, *_ = prepare(tmp_path, monkeypatch)
    with service.connect() as conn:
        conn.execute("DELETE FROM mission_context_bindings WHERE step_id=? AND purpose='execution'", (step['id'],))
    entered, release = threading.Event(), threading.Event()
    lock = threading.Lock()
    packs = {}
    retrievals = tmp_path / 'retrieved.log'
    executions = tmp_path / 'executed.log'
    class Context(ControlledContext):
        def retrieve(self, **kwargs):
            with lock:
                index = len(packs) + 1
                value = pack('cold-pack-' + str(index))
                packs[value['id']] = value
                with retrievals.open('a') as handle:
                    handle.write(value['id'] + '\n')
            if index == 1:
                entered.set()
                assert release.wait(10)
            return copy.deepcopy(value)
        def get_pack(self, name):
            return copy.deepcopy(packs.get(name))
    class Executor:
        async def execute(self, *args, **kwargs):
            with executions.open('a') as handle:
                handle.write('executed\n')
            return ExecutionResult(success=True, output=json.dumps(result))
    worker = CommandCenterWorker(service=service, work_runs=WorkRunService(service.db_path),
        executor=Executor(), context_service=Context({}))
    async def scenario():
        first = asyncio.create_task(worker._execute_step(step))
        assert await asyncio.to_thread(entered.wait, 3)
        try:
            await asyncio.wait_for(worker._execute_step(step), 3)
        finally:
            release.set()
            await first
    asyncio.run(scenario())
    current = service.get_mission(mission['id'])['steps'][0]
    binding = service.get_context_binding(mission['id'], plan_version=1, purpose='execution', step_id=step['id'])
    assert current['status'] == 'completed'
    assert binding['context_pack_id'] == current['result']['receipt_binding']['context_pack_id']
    assert len(retrievals.read_text().splitlines()) == 1
    assert executions.read_text().splitlines() == ['executed']
    assert service.claim_evaluation_mission('evaluator')['id'] == mission['id']


@pytest.mark.parametrize('change', [False, True])
def test_planner_must_approve_the_snapshot_it_actually_rendered(tmp_path, monkeypatch, change):
    policy_file(tmp_path, monkeypatch)
    service = CommandCenterService(str(tmp_path / 'planning.db'), project_provider=lambda: [PROJECT])
    mission = service.create_mission(objective='Controlled plan source', requested_by='audit',
        project_id=PROJECT['id'], context={'business_flow_key': 'general'})
    class Context(ControlledContext):
        def retrieve(self, **kwargs):
            return pack('planning-A')
    class Executor:
        async def execute(self, *args, **kwargs):
            if change:
                service.bind_context_pack(mission['id'], plan_version=1, purpose='planning', agent_id='optimus', pack=pack('planning-B', 2))
            return ExecutionResult(success=True, output=json.dumps(raw_plan()))
    worker = CommandCenterWorker(service=service, work_runs=WorkRunService(service.db_path), executor=Executor(), context_service=Context({}))
    asyncio.run(worker._plan_one())
    current = service.get_mission(mission['id'])
    if change:
        assert current['status'] == 'waiting_feedback'
        assert current['plan'] is None
        with service.connect() as conn:
            assert conn.execute('SELECT count(*) FROM mission_approvals').fetchone()[0] == 0
    else:
        assert current['status'] == 'awaiting_approval'
        assert current['plan']['raw_plan']['steps'][0]['evidence_scope']['planning_context']['context_pack_id'] == 'planning-A'


@pytest.mark.parametrize('agent', ['main', 'optimus', 'ironhide', 'inspector'])
@pytest.mark.parametrize('task_type', ['analysis', 'testing'])
def test_every_advertised_agent_survives_normalize_and_plan_save(tmp_path, monkeypatch, agent, task_type):
    normalized = normalize_plan(raw_plan(agent, task_type), 'Controlled verification')
    assert normalized['steps'][0]['agent_id'] == agent
    service, mission, *_ = prepare(tmp_path, monkeypatch, steps=normalized['steps'])
    current = service.get_mission(mission['id'])['steps'][0]
    assert current['agent_id'] == agent and current['evidence_scope']['enforced']


@pytest.mark.parametrize('value', [None, 'test_output', [{'type': 'test_output'}]])
def test_malformed_alias_never_reaches_approval(tmp_path, monkeypatch, value):
    policy_file(tmp_path, monkeypatch)
    service = CommandCenterService(str(tmp_path / 'bad-alias.db'), project_provider=lambda: [PROJECT])
    mission = service.create_mission(objective='Controlled malformed alias', requested_by='audit',
        project_id=PROJECT['id'], context={'business_flow_key': 'general'})
    class Context(ControlledContext):
        def retrieve(self, **kwargs):
            return pack('planning-A')
    class Executor:
        async def execute(self, *args, **kwargs):
            value_plan = raw_plan()
            value_plan['steps'][0]['required_evidence'] = value
            return ExecutionResult(success=True, output=json.dumps(value_plan))
    worker = CommandCenterWorker(service=service, work_runs=WorkRunService(service.db_path), executor=Executor(), context_service=Context({}))
    asyncio.run(worker._plan_one())
    assert service.get_mission(mission['id'])['status'] == 'waiting_feedback'
    assert service.get_mission(mission['id'])['plan'] is None


def test_direct_normalization_rejects_malformed_alias():
    value = raw_plan()
    value['steps'][0]['required_evidence'] = [{'type': 'test_output'}]
    with pytest.raises(ValueError):
        normalize_plan(value, 'Controlled alias')


def test_scope_configuration_cannot_advertise_unknown_agents(tmp_path, monkeypatch):
    from services.evidence_scope_policy import load_evidence_policy
    path, value = policy_file(tmp_path, monkeypatch)
    value['projects'][0]['agent_ids'] = ['not-a-registered-agent']
    path.write_text(json.dumps(value))
    with pytest.raises(ValueError):
        load_evidence_policy()


def test_direct_plan_quality_rejects_malformed_alias():
    from services.plan_quality_service import PlanQualityService
    value = raw_plan()
    value['steps'][0]['required_evidence'] = [{'type': 'test_output'}]
    with pytest.raises(ValueError):
        PlanQualityService().enrich_plan(value)


def test_scoped_worker_cannot_execute_with_a_separate_work_run_store(tmp_path, monkeypatch):
    service, mission, step, result, *_ = prepare(tmp_path, monkeypatch)
    marker = tmp_path / 'wrong-store-executed'
    class Executor:
        async def execute(self, *args, **kwargs):
            marker.write_text('executed')
            return ExecutionResult(success=True, output=json.dumps(result))
    runs = WorkRunService(str(tmp_path / 'separate-runs.db'))
    worker = CommandCenterWorker(service=service, work_runs=runs, executor=Executor(), context_service=ControlledContext(pack()))
    asyncio.run(worker._execute_step(step))
    assert not marker.exists()
    assert service.get_mission(mission['id'])['steps'][0]['status'] == 'running'
