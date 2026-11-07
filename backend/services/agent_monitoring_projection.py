"""Shared agent inventory projection: configured identity is not connectivity."""
import logging

logger = logging.getLogger(__name__)


def configured_agents():
    from unified_data_manager import unified_data_manager
    try:
        doc = unified_data_manager.get_agent_organization_document()
        return [n for n in [doc.get('root'), *doc.get('nodes', [])]
                if isinstance(n, dict) and n.get('node_type') in {'agent', 'assistant'}]
    except Exception:
        logger.warning('Agent organization unavailable; keeping observed heartbeats')
        return []


def execution_activities(user):
    is_admin = user.get('role') == 'admin'
    owner = str(user.get('sub') or '')
    if not is_admin and not owner:
        return []
    from services.command_center_service import command_center_service
    from services.command_center.common import _iso
    try:
        with command_center_service.connect() as conn:
            sql = """SELECT s.agent_id, s.id AS step_id, s.title, s.status, s.updated_at
                FROM mission_steps s JOIN orchestration_missions m ON m.id=s.mission_id
                WHERE m.status='running' AND s.plan_version=m.plan_version
                  AND s.status='running' AND s.lease_expires_at>?"""
            params = [_iso()]
            if not is_admin:
                sql += ' AND m.owner_user_id=?'
                params.append(owner)
            rows = conn.execute(sql, params).fetchall()
        return [dict(row) for row in rows]
    except Exception:
        logger.warning('Agent execution activity unavailable')
        return []


def merge_configured_agents(observed, catalog=None, activities=None):
    catalog = configured_agents() if catalog is None else catalog
    merged = {a['agent_id']: {**a, 'status_source': 'heartbeat' if a.get('last_heartbeat') else 'not_reported'}
              for a in observed}
    for agent in merged.values():
        if not agent.get('last_heartbeat'):
            agent['status'] = 'unknown'
    for node in catalog:
        if node.get('node_type') not in {None, 'agent', 'assistant'}:
            continue
        aid = node.get('agent_id') or node.get('id')
        if not aid:
            continue
        if aid in merged:
            merged[aid]['configured'] = True
            if not merged[aid].get('last_heartbeat'):
                merged[aid]['status'] = 'unknown'
            continue
        merged[aid] = {
            'agent_id': aid, 'agent_name': node.get('name') or aid,
            'status': 'unknown', 'raw_status': 'unknown', 'current_task': None,
            'cpu_usage': None, 'memory_usage': None, 'task_queue_len': 0,
            'last_heartbeat': None, 'seconds_ago': None,
            'role': node.get('title'), 'team': node.get('parent_id'),
            'avatar_url': None, 'metadata': {}, 'configured': True,
            'status_source': 'not_reported',
        }
    for activity in activities or []:
        if activity['agent_id'] in merged:
            agent = merged[activity['agent_id']]
            agent['current_task'] = activity['title']
            agent['execution_status'] = activity['status']
            agent['execution_observed_at'] = activity['updated_at']
            agent['execution_step_id'] = activity['step_id']
    return list(merged.values())
