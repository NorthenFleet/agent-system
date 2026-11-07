import sqlite3
from services.work_run_service import WorkRunService


def claim_review(service, executor='knowledge-extractive-v1', summary='knowledge:awaiting_review:change-1'):
    run = service.claim(dispatch_id='job-1', agent_id='knowledge-ingestor', executor=executor,
                        input_context={'knowledge_job_id':'job-1'})
    service.transition(run['id'], 'running')
    return service.transition(run['id'], 'review', result_summary=summary)


def test_knowledge_human_wait_releases_execution_lease(tmp_path):
    service = WorkRunService(str(tmp_path/'runs.db'))
    run = claim_review(service)
    assert run['lease_expires_at'] is None
    assert service.operational_metrics()['waiting_for_review'] == 1
    assert service.operational_metrics()['active'] == 0


def test_existing_knowledge_wait_is_not_expired_execution(tmp_path):
    path = str(tmp_path/'runs.db')
    service = WorkRunService(path)
    run = claim_review(service)
    with sqlite3.connect(path) as db:
        db.execute('UPDATE work_runs SET lease_expires_at=? WHERE id=?',('2000-01-01T00:00:00+00:00',run['id']))
    assert service.operational_metrics()['expired_active_leases'] == 0


def test_regular_review_with_expired_lease_remains_a_fault(tmp_path):
    path = str(tmp_path/'runs.db')
    service = WorkRunService(path)
    run = claim_review(service, executor='openclaw', summary='knowledge:awaiting_review:change-1')
    with sqlite3.connect(path) as db:
        db.execute('UPDATE work_runs SET lease_expires_at=? WHERE id=?',('2000-01-01T00:00:00+00:00',run['id']))
    assert service.operational_metrics()['expired_active_leases'] == 1
    assert service.operational_metrics()['active'] == 1
