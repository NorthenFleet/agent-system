import importlib
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest
import sqlalchemy as sa


def collect(**kwargs):
    return importlib.import_module('services.system_runtime_snapshot').collect_runtime_snapshot(
        captured_at=datetime(2026, 11, 8, tzinfo=timezone.utc), **kwargs)


def test_snapshot_distinguishes_failed_store_from_zero(tmp_path):
    engine = sa.create_engine('sqlite:///' + str(tmp_path/'runtime.db'))
    with engine.begin() as c:
        c.exec_driver_sql('CREATE TABLE orchestration_missions (id TEXT, status TEXT)')
    result = collect(command_engine=engine, knowledge_engine=None, sqlite_paths={})
    assert result['counts']['command']['orchestration_missions']['total'] == 0
    assert result['counts']['knowledge']['kb_sources'] is None
    assert result['data_health']['knowledge'] == 'unavailable'
    engine.dispose()


def test_snapshot_keeps_unclassified_and_sampling_times(tmp_path):
    engine = sa.create_engine('sqlite:///' + str(tmp_path/'runtime.db'))
    with engine.begin() as c:
        c.exec_driver_sql('CREATE TABLE orchestration_missions (id TEXT, status TEXT, owner_user_id TEXT, project_id TEXT, plan_version INTEGER, updated_at TEXT)')
        c.exec_driver_sql("INSERT INTO orchestration_missions VALUES ('m1','waiting_feedback','1','p1',2,'2026-11-07T00:00:00Z')")
    result = collect(command_engine=engine, knowledge_engine=None, sqlite_paths={})
    assert result['classification']['unclassified_missions'] == 1
    assert result['stores']['command']['captured_at']
    row = result['backlog'][0]
    assert row['object_id'] == 'm1' and row['owner_user_id'] == '1'
    assert row['observed_version'] and row['observed_state'] == 'waiting_feedback'
    engine.dispose()


def test_snapshot_redacts_secrets_and_opens_sqlite_readonly(tmp_path):
    missing = tmp_path/'does-not-exist.db'
    result = collect(command_engine=None, knowledge_engine=None, sqlite_paths={'unified': missing})
    assert not missing.exists()
    assert result['data_health']['sqlite:unified'] == 'unavailable'
    text = json.dumps(result)
    assert str(tmp_path) not in text and 'Traceback' not in text


def test_snapshot_does_not_report_failed_tables_as_zero(tmp_path):
    engine = sa.create_engine('sqlite:///' + str(tmp_path/'empty.db'))
    result = collect(command_engine=engine, knowledge_engine=None, sqlite_paths={})
    assert result['counts']['command']['work_runs'] is None
    assert result['data_health']['command'] == 'partial'
    engine.dispose()


def test_snapshot_rejects_naive_capture_time():
    with pytest.raises(ValueError, match='timezone'):
        importlib.import_module('services.system_runtime_snapshot').collect_runtime_snapshot(
            command_engine=None, knowledge_engine=None, sqlite_paths={}, captured_at=datetime(2026,11,8))


def test_read_errors_never_export_raw_connection_values():
    class Broken:
        dialect = type('Dialect', (), {'name':'postgresql'})()
        def connect(self):
            raise RuntimeError('postgresql://admin:SECRET@private-host/prod')
    result = collect(command_engine=Broken(), knowledge_engine=None, sqlite_paths={})
    assert result['data_health']['command'] == 'unavailable'
    assert 'SECRET' not in json.dumps(result) and 'private-host' not in json.dumps(result)


def test_private_report_rejects_shared_parent(tmp_path):
    from scripts.system_runtime_snapshot import write_private_report
    shared = tmp_path/'shared'; shared.mkdir(mode=0o755)
    with pytest.raises(ValueError, match='private'):
        write_private_report(shared/'report.json', {})


def test_wrong_work_run_binding_cannot_be_verified():
    from services.system_runtime_snapshot import verify_work_run_binding
    job = {'id':'job','space_id':'space','source_version_id':'version','fence':1,
           'project_id':'project','work_run_id':'run','change_set_id':'change','knowledge_binding_verified':True}
    run = {'id':'run','dispatch_id':'different-job','project_id':'project',
           'executor':'knowledge-extractive-v1','status':'review','result_summary':'knowledge:awaiting_review:change',
           'input_context':{'knowledge_job_id':'job','space_id':'space','source_version_id':'version','knowledge_fence':1}}
    assert verify_work_run_binding(job, run) is False
    run['dispatch_id'] = 'job'
    assert verify_work_run_binding(job, run) is True
    # Existing worker claims a run with empty project_id. Its exact input and
    # candidate/source authority bindings must still identify the scope.
    run['project_id'] = ''
    assert verify_work_run_binding(job, run) is True
    run['project_id'] = 'other-project'
    assert verify_work_run_binding(job, run) is False


def test_existing_empty_sqlite_is_partial_not_healthy(tmp_path):
    path = tmp_path/'empty.db'
    import sqlite3
    with sqlite3.connect(path): pass
    result = collect(command_engine=None, knowledge_engine=None, sqlite_paths={'unified': path})
    assert result['data_health']['sqlite:unified'] == 'partial'


def test_report_reader_does_not_accept_shared_or_symlink_files(tmp_path):
    from scripts.system_runtime_snapshot import read_private_report
    shared = tmp_path/'shared.json'; shared.write_text('{}'); shared.chmod(0o644)
    with pytest.raises(ValueError, match='private'):
        read_private_report(shared)
    link = tmp_path/'link.json'; link.symlink_to(shared)
    with pytest.raises(ValueError): read_private_report(link)


def test_cli_resolves_actual_core_and_default_unified_paths(tmp_path):
    from scripts.system_runtime_snapshot import configured_sqlite_paths
    paths = configured_sqlite_paths({'DATABASE_URL':'sqlite:////private/custom-core.db'}, tmp_path)
    assert paths['core'] == Path('/private/custom-core.db')
    assert paths['unified'] == tmp_path/'backend/data/unified_dashboard.db'
    # A PostgreSQL core must be reported unsupported/unavailable, not sampled
    # from a stale default SQLite database.
    assert configured_sqlite_paths({'DATABASE_URL':'postgresql:///production'}, tmp_path)['core'] is None


@pytest.mark.parametrize('mismatch', ['candidate_source', 'work_run_change'])
def test_snapshot_rejects_wrong_candidate_or_work_run_change(tmp_path, mismatch):
    from services.system_runtime_snapshot import record_version
    command = sa.create_engine('sqlite:///' + str(tmp_path/'command.db'))
    knowledge = sa.create_engine('sqlite:///' + str(tmp_path/'knowledge.db'))
    with command.begin() as c:
        c.exec_driver_sql('CREATE TABLE work_runs (id TEXT, dispatch_id TEXT, project_id TEXT, executor TEXT, status TEXT, input_context JSON, result_summary TEXT)')
        context = json.dumps({'knowledge_job_id':'job','space_id':'space','source_version_id':'a','knowledge_fence':1})
        summary = 'knowledge:awaiting_review:' + ('other' if mismatch=='work_run_change' else 'change')
        c.exec_driver_sql('INSERT INTO work_runs VALUES (?,?,?,?,?,?,?)', ('run','job','project','knowledge-extractive-v1','review',context,summary))
    with knowledge.begin() as c:
        c.exec_driver_sql('CREATE TABLE kb_spaces (id TEXT, owner_user_id TEXT, project_id TEXT, access_epoch INTEGER, status TEXT)')
        c.exec_driver_sql("INSERT INTO kb_spaces VALUES ('space','1','project',1,'active')")
        c.exec_driver_sql('CREATE TABLE kb_sources (id TEXT, status TEXT)')
        c.exec_driver_sql("INSERT INTO kb_sources VALUES ('source','active')")
        c.exec_driver_sql('CREATE TABLE kb_source_versions (id TEXT, space_id TEXT, source_id TEXT)')
        c.exec_driver_sql("INSERT INTO kb_source_versions VALUES ('a','space','source'),('b','space','source')")
        c.exec_driver_sql('CREATE TABLE kb_change_sets (id TEXT, space_id TEXT, status TEXT, payload_hash TEXT, payload JSON)')
        payload = {'source_version_ids':['b' if mismatch=='candidate_source' else 'a'], 'space_epoch':1}
        c.exec_driver_sql('INSERT INTO kb_change_sets VALUES (?,?,?,?,?)', ('change','space','awaiting_review',record_version(payload),json.dumps(payload)))
        c.exec_driver_sql('CREATE TABLE kb_ingest_jobs (id TEXT, space_id TEXT, source_version_id TEXT, stage TEXT, change_set_id TEXT, work_run_id TEXT, fence INTEGER)')
        c.exec_driver_sql("INSERT INTO kb_ingest_jobs VALUES ('job','space','a','awaiting_review','change','run',1)")
    result = collect(command_engine=command, knowledge_engine=knowledge, sqlite_paths={})
    job = next(r for r in result['backlog'] if r['object_type']=='knowledge_job')
    assert job['facts']['binding_verified'] is False
    command.dispose(); knowledge.dispose()
