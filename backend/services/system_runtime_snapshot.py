"""Read-only runtime evidence; never imports application singletons or repairs state."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sqlite3

import sqlalchemy as sa

COMMAND_TABLES = ('orchestration_missions', 'mission_steps', 'work_runs',
                  'mission_artifacts', 'mission_acceptance_gates', 'mission_compensations',
                  'command_center_workers')
KNOWLEDGE_TABLES = ('kb_sources', 'kb_source_versions', 'kb_pages', 'kb_change_sets',
                    'kb_ingest_jobs', 'kb_releases')
SQLITE_TABLES = ('projects', 'agent_heartbeats', 'agent_teams', 'context_packs',
                 'memory_retrieval_eval_runs', 'graph_memory_evaluation_runs')
ROW_LIMIT = 1000


def _utc():
    return datetime.now(timezone.utc).isoformat()


def record_version(record):
    """Identity of the observed state, not an authority for approving mutations."""
    return hashlib.sha256(json.dumps(record, sort_keys=True, default=str,
                                    separators=(',', ':')).encode()).hexdigest()


def _record(kind, row, *, evidence=()):
    source = dict(row)
    return {'object_type': kind, 'object_id': source.get('id'),
            'owner_user_id': source.get('owner_user_id'), 'project_id': source.get('project_id'),
            'observed_state': source.get('status', source.get('stage')),
            'observed_version': record_version(source), 'observed_at': _utc(),
            'evidence_refs': list(evidence), 'facts': source}


def verify_work_run_binding(job, run):
    if not run or not job.get('knowledge_binding_verified'):
        return False
    context = run.get('input_context') or {}
    try:
        if isinstance(context, str): context = json.loads(context)
    except (ValueError, TypeError):
        return False
    if not isinstance(context, dict): return False
    return (run.get('id') == job.get('work_run_id') and
            run.get('dispatch_id') == job.get('id') and
            run.get('project_id') in (None, '', job.get('project_id')) and
            run.get('executor') == 'knowledge-extractive-v1' and
            run.get('status') == 'review' and
            run.get('result_summary') == 'knowledge:awaiting_review:' + str(job.get('change_set_id')) and
            context.get('knowledge_job_id') == job.get('id') and
            context.get('space_id') == job.get('space_id') and
            context.get('source_version_id') == job.get('source_version_id') and
            context.get('knowledge_fence') == job.get('fence'))


def _table(conn, name):
    return sa.Table(name, sa.MetaData(), autoload_with=conn)


def _rows(conn, table, fields, predicate=None):
    selected = [table.c[name] for name in fields if name in table.c]
    query = sa.select(*selected)
    if predicate is not None:
        query = query.where(predicate)
    if 'id' in table.c:
        query = query.order_by(table.c.id)
    rows = [dict(r) for r in conn.execute(query.limit(ROW_LIMIT + 1)).mappings()]
    return rows[:ROW_LIMIT], len(rows) > ROW_LIMIT


def _read_engine(engine, role, names):
    result = {'captured_at': _utc(), 'backend': None, 'health': 'unavailable',
              'counts': {name: None for name in names}, 'backlog': [], 'limitations': [],
              'unclassified_missions': None}
    if engine is None:
        result['error_code'] = 'not_configured'
        return result
    try:
        result['backend'] = engine.dialect.name
        with engine.connect() as conn:
            if engine.dialect.name == 'postgresql':
                conn.exec_driver_sql('SET TRANSACTION READ ONLY')
                conn.exec_driver_sql("SET LOCAL statement_timeout = '5000ms'")
            elif engine.dialect.name == 'sqlite':
                conn.exec_driver_sql('PRAGMA query_only=ON')
            else:
                raise ValueError('unsupported backend')
            existing = set(sa.inspect(conn).get_table_names())
            for name in names:
                if name not in existing:
                    continue
                table = _table(conn, name)
                count = conn.execute(sa.select(sa.func.count()).select_from(table)).scalar_one()
                state = next((k for k in ('status', 'stage') if k in table.c), None)
                groups = {str(k): n for k, n in conn.execute(
                    sa.select(table.c[state], sa.func.count()).group_by(table.c[state]))} if state else {}
                result['counts'][name] = {'total': count, 'by_status': groups}
            if role == 'command':
                if 'orchestration_missions' in existing:
                    table = _table(conn, 'orchestration_missions')
                    result['unclassified_missions'] = result['counts']['orchestration_missions']['total']
                    rows, truncated = _rows(conn, table,
                        ('id', 'status', 'owner_user_id', 'project_id', 'plan_version', 'updated_at'),
                        table.c.status.not_in(('completed', 'cancelled', 'failed')))
                    result['backlog'].extend(_record('mission', r) for r in rows)
                    if truncated: result['limitations'].append('mission_backlog_truncated_at_1000')
                if {'mission_compensations', 'orchestration_missions'} <= existing:
                    table = _table(conn, 'mission_compensations')
                    rows, truncated = _rows(conn, table,
                        ('id', 'mission_id', 'status', 'plan_version', 'step_id', 'effect_id',
                         'contract_hash', 'attempts', 'approved_at', 'updated_at', 'requested_at'),
                        table.c.status.not_in(('completed', 'cancelled', 'rejected')))
                    missions = _table(conn, 'orchestration_missions')
                    for row in rows:
                        owner_fields = [missions.c[f] for f in ('owner_user_id','project_id') if f in missions.c]
                        if owner_fields:
                            scope = conn.execute(sa.select(*owner_fields).where(missions.c.id == row['mission_id'])).mappings().first()
                            row.update(dict(scope) if scope else {})
                        result['backlog'].append(_record('compensation', row, evidence=[row.get('effect_id')]))
                    if truncated: result['limitations'].append('compensation_backlog_truncated_at_1000')
                if 'command_center_workers' in existing:
                    table = _table(conn, 'command_center_workers')
                    result['workers'], truncated = _rows(conn, table,
                        ('id', 'role', 'state', 'last_seen_at', 'stopped_at'))
                    if truncated: result['limitations'].append('worker_list_truncated_at_1000')
                if 'work_runs' in existing:
                    table = _table(conn, 'work_runs')
                    result['_review_runs'], truncated = _rows(conn, table,
                        ('id', 'dispatch_id', 'project_id', 'executor', 'status', 'input_context', 'result_summary'),
                        table.c.status == 'review')
                    if truncated: result['limitations'].append('review_runs_truncated_at_1000')
            elif role == 'knowledge' and 'kb_ingest_jobs' in existing:
                table = _table(conn, 'kb_ingest_jobs')
                rows, truncated = _rows(conn, table,
                    ('id', 'space_id', 'source_version_id', 'stage', 'change_set_id', 'work_run_id',
                     'error_code', 'attempt', 'fence', 'lease_until'),
                    table.c.stage.not_in(('completed', 'cancelled')))
                for row in rows:
                    row['knowledge_binding_verified'] = False
                    if {'kb_change_sets', 'kb_spaces'} <= existing:
                        change = _table(conn, 'kb_change_sets'); spaces = _table(conn, 'kb_spaces')
                        current = conn.execute(sa.select(change.c.space_id, change.c.status, change.c.payload_hash, change.c.payload)
                            .where(change.c.id == row.get('change_set_id'))).mappings().first()
                        scope = conn.execute(sa.select(spaces.c.owner_user_id, spaces.c.project_id,
                            spaces.c.access_epoch, spaces.c.status)
                            .where(spaces.c.id == row['space_id'])).mappings().first()
                        if scope:
                            row.update(owner_user_id=scope['owner_user_id'], project_id=scope['project_id'])
                        if current:
                            row['candidate_status'] = current['status']
                            row['payload_hash'] = current['payload_hash']
                            try:
                                payload = current['payload']
                                if isinstance(payload, str): payload = json.loads(payload)
                                vids = payload.get('source_version_ids', [])
                                valid_sources = (isinstance(vids, list) and 0 < len(vids) <= 100 and
                                    row['source_version_id'] in vids and all(isinstance(v,str) and v for v in vids))
                                if valid_sources and {'kb_source_versions', 'kb_sources'} <= existing:
                                    versions = _table(conn, 'kb_source_versions'); sources = _table(conn, 'kb_sources')
                                    found = list(conn.execute(sa.select(versions.c.id).select_from(versions.join(
                                        sources, versions.c.source_id == sources.c.id)).where(
                                            versions.c.id.in_(vids), versions.c.space_id == row['space_id'],
                                            sources.c.status == 'active')).scalars())
                                    valid_sources = set(found) == set(vids)
                                else:
                                    valid_sources = False
                                row['knowledge_binding_verified'] = bool(scope and valid_sources and
                                    scope['status'] == 'active' and payload.get('space_epoch') == scope['access_epoch'] and
                                    record_version(payload) == current['payload_hash'] and
                                    current['space_id'] == row['space_id'] and row['stage'] == 'awaiting_review' and
                                    current['status'] == 'awaiting_review')
                            except (ValueError, TypeError, AttributeError):
                                row['knowledge_binding_verified'] = False
                    result['backlog'].append(_record('knowledge_job', row,
                        evidence=[x for x in (row.get('source_version_id'), row.get('change_set_id'), row.get('work_run_id')) if x]))
                if truncated: result['limitations'].append('knowledge_backlog_truncated_at_1000')
            result['health'] = 'ok' if all(v is not None for v in result['counts'].values()) else 'partial'
    except Exception:
        # A partial transaction is not evidence of zero or a complete inventory.
        result.update(health='unavailable', error_code='read_unavailable',
                      counts={name: None for name in names}, backlog=[], unclassified_missions=None)
        result.pop('workers', None)
    return result


def _read_sqlite(path, role):
    result = {'captured_at': _utc(), 'health': 'unavailable', 'counts': {n: None for n in SQLITE_TABLES}}
    try:
        path = Path(path)
        if not path.is_absolute() or not path.is_file() or any(p.is_symlink() for p in (path, *path.parents)):
            raise ValueError('existing absolute database required')
        with sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=3) as conn:
            conn.execute('PRAGMA query_only=ON')
            conn.execute('BEGIN')
            existing = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            for name in SQLITE_TABLES:
                if name in existing:
                    result['counts'][name] = conn.execute('SELECT count(*) FROM "'+name+'"').fetchone()[0]
        required = ('agent_heartbeats',) if role == 'core' else ('projects', 'context_packs', 'agent_teams',
            'memory_retrieval_eval_runs', 'graph_memory_evaluation_runs')
        result['health'] = 'ok' if set(required) <= existing else 'partial'
    except Exception:
        result['error_code'] = 'read_unavailable'
    return result


def collect_runtime_snapshot(*, command_engine, knowledge_engine, sqlite_paths, captured_at):
    if captured_at.tzinfo is None or captured_at.utcoffset() is None:
        raise ValueError('captured_at requires a timezone')
    command = _read_engine(command_engine, 'command', COMMAND_TABLES)
    knowledge = _read_engine(knowledge_engine, 'knowledge', KNOWLEDGE_TABLES)
    runs = {r['id']:r for r in command.pop('_review_runs', [])}
    for record in knowledge['backlog']:
        job = record['facts']
        job['binding_verified'] = verify_work_run_binding(job, runs.get(job.get('work_run_id')))
        record['observed_version'] = record_version(job)
    stores = {'command': command, 'knowledge': knowledge}
    for name, path in sqlite_paths.items():
        stores['sqlite:'+name] = _read_sqlite(path, name)
    return {'format': 'system-runtime-snapshot-v1', 'captured_at': captured_at.isoformat(),
            'scope': 'operator read-only inventory; no production/test inference',
            'stores': {k: {field: value for field, value in v.items() if field not in ('counts','backlog')}
                       for k,v in stores.items()},
            'counts': {k:v['counts'] for k,v in stores.items()},
            'classification': {'unclassified_missions': command['unclassified_missions']},
            'data_health': {k:v['health'] for k,v in stores.items()},
            'backlog': command['backlog'] + knowledge['backlog'],
            'limitations': ['cross-store sampling is not atomic', 'historical records are not production success samples']}
