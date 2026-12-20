"""Versioned enrollment at plan creation; completion consumes only approved pins."""
from __future__ import annotations

import hashlib
import json
import os
import stat
from pathlib import Path
from services.execution_contract_ids import contract_items
from services.agent_capability_registry import agent_capability_registry


def context_binding_snapshot(binding):
    if not binding:
        return None
    binding = dict(binding)
    health = json.loads(binding['retrieval_health_json']) if binding.get('retrieval_health_json') else (binding.get('retrieval_health') or {})
    receipt = (health.get('agent_policy') or {}).get('receipt') or {}
    keys = ('policy_version', 'policy_hash', 'manifest_sha256', 'common_sha256',
            'native_projection_hashes', 'runtime_config_fingerprint')
    return {'binding_id': binding['id'], 'context_pack_id': binding.get('context_pack_id'),
            'context_pack_version': int(binding.get('context_pack_version') or 0),
            'agent_id': binding.get('agent_id'), 'status': binding.get('status'),
            'policy': {key: receipt[key] for key in keys if key in receipt}}


def load_evidence_policy():
    explicit = os.getenv('COMMAND_CENTER_EVIDENCE_POLICY_PATH', '').strip()
    path = Path(explicit) if explicit else Path(__file__).resolve().parents[1] / 'config/execution_evidence_policy.json'
    if not path.exists():
        raise ValueError('mandatory evidence scope policy is missing; disable new enrollment explicitly in a reviewed policy')
    raw = path.read_bytes()
    if len(raw) > 65536:
        raise ValueError('evidence scope policy is too large')
    policy = json.loads(raw)
    if not isinstance(policy, dict) or policy.get('schema_version') != 'execution-evidence-policy.v1':
        raise ValueError('invalid evidence scope policy schema')
    if not isinstance(policy.get('enabled'), bool) or not isinstance(policy.get('version'), str) or not policy['version'].strip():
        raise ValueError('evidence scope policy requires enabled and version')
    projects = policy.get('projects')
    if not isinstance(projects, list):
        raise ValueError('evidence scope policy requires explicit projects')
    seen = set()
    for entry in projects:
        if not isinstance(entry, dict) or not isinstance(entry.get('project_id'), str) or not entry['project_id'] or entry['project_id'] in seen:
            raise ValueError('invalid or duplicate evidence scope project')
        seen.add(entry['project_id'])
        task_types = entry.get('task_types')
        if not isinstance(task_types, list) or not task_types or any(t not in {'analysis', 'testing', 'test', 'read'} for t in task_types):
            raise ValueError('evidence scope permits only read/analysis/test steps')
        root = Path(str(entry.get('artifact_root') or ''))
        if not root.is_absolute() or len(root.parts) < 3:
            raise ValueError('evidence scope requires a bounded absolute artifact_root')
        if 'agent_ids' in entry and (not isinstance(entry['agent_ids'], list) or not entry['agent_ids'] or
                                     any(not isinstance(a, str) or not a for a in entry['agent_ids'])):
            raise ValueError('invalid evidence scope agent allowlist')
        if any(not agent_capability_registry.known_agent(agent) for agent in entry.get('agent_ids', [])):
            raise ValueError('evidence scope agent is not registered for canonical dispatch')
    return {**policy, 'sha256': hashlib.sha256(raw).hexdigest()}


def pin_evidence_scope(step, mission, project, policy, *, step_id, plan_version):
    """Called only on server-enriched steps, before the plan is approved."""
    project_id = str(mission['project_id'] or '')
    entries = [p for p in policy['projects'] if p['project_id'] == project_id]
    entry = entries[0] if entries else None
    if policy['enabled'] and entry and (not project or str(project.get('id')) != project_id or
                                       project.get('status') in {'archived', 'deleted', 'inactive'}):
        raise ValueError('evidence scope project is not a verified active project')
    selected = bool(policy['enabled'] and entry and step.get('task_type') in entry['task_types'] and
                    step.get('risk_class') in {'L0', 'L1'} and step.get('side_effect') is False and
                    (not entry.get('agent_ids') or step.get('agent_id') in entry['agent_ids']))
    pin = {'schema_version': 'evidence-scope.v1', 'policy_version': policy['version'],
           'policy_sha256': policy['sha256'], 'enforced': selected, 'project_id': project_id,
           'reason': 'selected_project_step' if selected else 'outside_project_step_scope'}
    if selected:
        root = Path(entry['artifact_root']) / str(mission['id']) / f'v{plan_version}' / step_id
        pin['artifact_dir'] = str(root)
    return pin


def resolve_evidence_scope(step: dict, workflow: dict, policy: dict) -> dict:
    """Compose current legacy strictness with immutable approved scope enrollment."""
    mode = str(policy.get('mode') or 'shadow').lower()
    if mode not in {'shadow', 'pilot', 'strict'}:
        mode = 'shadow'
    eligible = bool(workflow.get('runtime') == 'langgraph' and
                    workflow.get('flow_key') in {'document', 'research'} and
                    workflow.get('highest_risk') in {'L0', 'L1'})
    pin = step.get('evidence_scope') or {}
    scoped = pin.get('enforced') is True
    forced = bool(policy.get('deterministic_enforced'))
    enforced = mode == 'strict' or (mode == 'pilot' and eligible) or scoped or forced
    return {'mode': 'strict' if forced else 'pilot' if scoped and mode == 'shadow' else mode, 'enforced': enforced,
            'reason': 'deterministic_executor' if forced else 'strict_mode' if mode == 'strict' else
                      'approved_project_scope' if scoped else 'eligible_langgraph_pilot' if eligible and mode == 'pilot' else 'shadow_observation',
            'scope_enforced': scoped, 'policy_version': pin.get('policy_version'),
            'policy_sha256': pin.get('policy_sha256'), 'artifact_dir': pin.get('artifact_dir'),
            'flow_key': str(workflow.get('flow_key') or 'general'),
            'highest_risk': str(workflow.get('highest_risk') or 'L1'),
            'runtime': str(workflow.get('runtime') or 'legacy')}


def _read_scoped_report(uri, artifact_dir):
    """Keep every directory and the final regular file open without following links."""
    path, root = Path(uri), Path(artifact_dir)
    if not path.is_absolute() or not root.is_absolute() or '..' in path.parts or '..' in root.parts:
        raise ValueError('noncanonical report path')
    relative = path.relative_to(root)
    if not relative.parts or not hasattr(os, 'O_NOFOLLOW') or os.open not in os.supports_dir_fd:
        raise ValueError('no safe scoped file resolver')
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    directory = os.open(root.anchor, flags)
    descriptor = None
    try:
        for component in (*root.parts[1:], *relative.parts[:-1]):
            next_directory = os.open(component, flags, dir_fd=directory)
            os.close(directory)
            directory = next_directory
        descriptor = os.open(relative.parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode) or info.st_size > 64 * 1024 * 1024:
            raise ValueError('report is not a bounded regular file')
        with os.fdopen(descriptor, 'rb') as handle:
            descriptor = None
            content = handle.read(64 * 1024 * 1024 + 1)
        if len(content) > 64 * 1024 * 1024:
            raise ValueError('report grew beyond the bound')
        return content
    finally:
        if descriptor is not None:
            os.close(descriptor)
        os.close(directory)


def scoped_receipt_blockers(step, result, expected_binding, binding_errors=()):
    """No network resolution or model-provided validity flag is authoritative."""
    blockers = list(binding_errors)
    supplied = result.get('receipt_binding')
    if not expected_binding or not isinstance(supplied, dict) or supplied != expected_binding:
        blockers.append('receipt binding does not match current project/plan/step/context/policy')
    scope = step.get('evidence_scope') or {}
    root = str(scope.get('artifact_dir') or '/__unbound_evidence_scope__')
    valid_sources = set()
    artifact_keys = {}
    for artifact in result.get('artifacts') or []:
        uri = str(artifact.get('uri') or '')
        key = str(artifact.get('artifact_key') or '')
        identity = (uri, artifact.get('content_hash'), artifact.get('artifact_type'))
        if key in artifact_keys and artifact_keys[key] != identity:
            blockers.append('scoped artifact_key identifies conflicting artifacts: ' + key)
            continue
        try:
            content = _read_scoped_report(uri, root)
            digest = hashlib.sha256(content).hexdigest()
            if digest != artifact.get('content_hash'):
                raise ValueError('hash mismatch')
        except (OSError, ValueError, RuntimeError):
            blockers.append('scoped artifact source is missing, outside approved step directory, or hash-invalid: ' + uri)
            continue
        valid_sources.add(uri)
        artifact_keys[key] = identity
    current_ids = {item['id'] for item in contract_items(step, 'evidence_required')}
    for entry in result.get('evidence') or []:
        if entry.get('requirement_id') not in current_ids:
            continue
        identity = artifact_keys.get(str(entry.get('artifact_key') or ''))
        if not identity or identity[0] != entry.get('source_ref') or identity[0] not in valid_sources:
            blockers.append('scoped evidence artifact_key/source_ref does not resolve to its verified artifact')
    return blockers, valid_sources
