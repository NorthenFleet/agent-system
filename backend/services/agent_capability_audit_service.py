"""Read-only capability observations, never a permission or scheduling owner.

Native discovery, configured filters, historical prompts and runtime outcomes
are separate facts. Missing evidence is unknown. No private prompt, job payload,
command arguments, credentials or free-form error text leave this service.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import plistlib
import re
import sqlite3
import subprocess
import threading
import time
from collections import Counter
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from xml.parsers.expat import ExpatError

from services.openclaw_cli import DEFAULT_OPENCLAW_SCRIPT, openclaw_command
from services.openclaw_runtime_inventory_service import (
    OpenClawRuntimeInventoryService, RuntimeInventoryError, runtime_inventory_service,
)
from services.skill_manager import audit_skill_sources, registry_semantics, _parse_skill_doc, _parse_skill_doc


def _stamp(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc).isoformat()


def _bool(value):
    return value if isinstance(value, bool) else None


def _millis(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0 else None


def _observed_count(rows, field):
    values = [_bool(row.get(field)) for row in rows]
    return sum(value is True for value in values) if all(value is not None for value in values) else None


class AgentCapabilityAuditService:
    def __init__(self, openclaw_home=None, *, inventory=None, runner=subprocess.run,
                 package_root=None, launch_agents_dir=None, clock=time.time,
                 window_seconds=7 * 86400, cache_seconds=45):
        self.inventory = inventory or (runtime_inventory_service if openclaw_home is None
                                      else OpenClawRuntimeInventoryService(openclaw_home))
        self.home = Path(openclaw_home or getattr(self.inventory, 'home', '~/.openclaw')).expanduser().resolve()
        self.config_path = Path(getattr(self.inventory, 'config_path', self.home / 'openclaw.json'))
        installed = DEFAULT_OPENCLAW_SCRIPT.parent.parent
        self.package_root = Path(package_root or (installed if installed.is_dir() else
                                   '/opt/homebrew/lib/node_modules/@qingchencloud/openclaw-zh'))
        self.launch_dir = Path(launch_agents_dir or Path.home() / 'Library/LaunchAgents')
        self.runner, self.clock = runner, clock
        self.window_seconds = max(3600, min(window_seconds, 30 * 86400))
        self.cache_seconds = max(0, min(cache_seconds, 60))
        self._cache, self._lock = {}, threading.RLock()

    def _cli(self, args, fingerprint):
        key = (tuple(args), fingerprint)
        with self._lock:
            old = self._cache.get(key)
            if old and self.clock() - old[0] < self.cache_seconds:
                return copy.deepcopy(old[1])
        env = dict(os.environ, OPENCLAW_STATE_DIR=str(self.home), OPENCLAW_CONFIG_PATH=str(self.config_path))
        try:
            r = self.runner(openclaw_command(*args), capture_output=True, text=True,
                            timeout=20, env=env, shell=False)
            if r.returncode or len(r.stdout) > 4_000_000:
                raise ValueError()
            data = json.loads(r.stdout)
            if hashlib.sha256(self.config_path.read_bytes()).hexdigest() != fingerprint:
                raise ValueError()
            if not isinstance(data, dict):
                raise ValueError()
            if hashlib.sha256(self.config_path.read_bytes()).hexdigest() != fingerprint:
                raise ValueError('native configuration changed during sampling')
            result = {'status': 'observed', 'data': data, 'observed_at': _stamp(self.clock()),
                      'source': 'native_cli:' + ' '.join(args), 'config_sha256': fingerprint}
        except (OSError, subprocess.SubprocessError, ValueError, TypeError):
            result = {'status': 'unknown', 'data': {}, 'observed_at': _stamp(self.clock()),
                      'source': 'native_cli:' + ' '.join(args), 'reason': 'native_query_unavailable'}
        with self._lock:
            # Bound cache growth across edited configurations and new Agents.
            if len(self._cache) >= 128:
                self._cache.clear()
            self._cache[key] = (self.clock(), copy.deepcopy(result))
        return result

    @staticmethod
    def _read_rows(path, sql, args=()):
        path = Path(path)
        if not path.is_file():
            return None
        try:
            with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True, timeout=2)) as conn:
                conn.execute('PRAGMA query_only=ON')
                # Guard unexpectedly large/unindexed native stores.
                deadline = time.monotonic() + 2
                conn.set_progress_handler(lambda: int(time.monotonic() > deadline), 10000)
                conn.row_factory = sqlite3.Row
                return [dict(r) for r in conn.execute(sql, args).fetchall()]
        except (sqlite3.Error, OSError, ValueError):
            return None

    def _session(self, manifest, declared):
        source = manifest['session_store'] + '#session_nodes'
        base = {'status': 'unknown', 'source': source, 'observed_at': _stamp(self.clock()),
                'loaded_names': None, 'freshness': 'unknown', 'stale_reasons': [],
                'reason': 'session_snapshot_unobserved'}
        rows = self._read_rows(manifest['session_store'],
                               'SELECT entry_json,updated_at FROM session_nodes ORDER BY updated_at DESC LIMIT 20')
        if rows is None:
            base['reason'] = 'session_metadata_unavailable'
            return base
        for index, row in enumerate(rows):
            try:
                if len(row['entry_json']) > 2_000_000:
                    raise ValueError()
                entry = json.loads(row['entry_json'])
                snapshot, report = entry.get('skillsSnapshot'), entry.get('systemPromptReport') or {}
                if not isinstance(snapshot, dict):
                    continue
                skills = snapshot.get('skills')
                if not isinstance(skills, list) or any(not isinstance(s, dict) or not isinstance(s.get('name'), str) for s in skills):
                    raise ValueError()
                names = sorted({s['name'] for s in skills})
                generated = _millis(report.get('generatedAt'))
                reasons = []
                if report.get('workspaceDir') != manifest['resolved_workspace']:
                    reasons.append('workspace_changed' if report.get('workspaceDir') else 'workspace_unobserved')
                saved_filter = snapshot.get('skillFilter')
                if saved_filter is not None and declared is not None and set(saved_filter) != set(declared):
                    reasons.append('agent_filter_changed')
                if generated is not None and self.clock() - generated / 1000 > 86400:
                    reasons.append('snapshot_age_exceeded')
                report_skills = report.get('skills') or {}
                report_entries = report_skills.get('entries')
                if isinstance(report_entries, list) and set(names) != {s.get('name') for s in report_entries if isinstance(s, dict)}:
                    reasons.append('prompt_snapshot_mismatch')
                if generated is not None and generated > (self.clock() + 300) * 1000:
                    reasons.append('snapshot_time_in_future')
                # Absence of a content/config pin prevents claiming current.
                freshness = 'stale' if reasons else 'unverified_current'
                return {**base, 'status': 'observed', 'reason': None, 'loaded_names': names,
                        'freshness': freshness, 'stale_reasons': reasons,
                        'report_generated_at_ms': generated, 'snapshot_version': snapshot.get('version'),
                        'snapshot_workspace': report.get('workspaceDir'),
                        'session_updated_at_ms': row['updated_at'], 'rows_scanned': index + 1,
                        'history_scan_limit': 20, 'newer_sessions_without_snapshot': index,
                        'snapshot_hash': hashlib.sha256(json.dumps(snapshot, sort_keys=True).encode()).hexdigest(),
                        'config_match': 'unknown_no_native_config_pin'}
            except (ValueError, TypeError, AttributeError):
                base['reason'] = 'session_snapshot_invalid'
                return base
        return {**base, 'rows_scanned': len(rows), 'history_scan_limit': 20}

    def _usage(self, agent_id):
        rows = self._read_rows(self.home / 'state/openclaw.sqlite',
                              'SELECT skill_name,skill_file,last_used_at_ms,use_count FROM skill_usage '
                              'WHERE last_agent_id=? ORDER BY last_used_at_ms DESC LIMIT 250', (agent_id,))
        result = {}
        for r in rows or []:
            result.setdefault(r['skill_name'], {'used_at_ms': r['last_used_at_ms'], 'use_count': r['use_count'],
                              'source': 'native_state:skill_usage', 'skill_file': r['skill_file'],
                              'attribution': 'last_agent_only', 'proves_execution_success': False,
                              'use_count_scope': 'native_file_lifetime_all_agents'})
        return result

    def _verify_source(self, agent_id, name, native, copies, source_audit, fingerprint, pin_reason):
        if pin_reason:
            return None, {'status': 'unknown', 'reason': pin_reason}
        candidates = [c for c in copies if c['active_root'] and c['source'] == native.get('source') and c.get('sha256')]
        if len(candidates) == 1:
            return candidates[0], {'status': 'verified', 'reason': 'native_source_category_unique_verified_file'}
        if not native:
            return None, {'status': 'unknown', 'reason': 'not_native_discovered'}
        info = self._cli(('skills', '--agent', agent_id, 'info', name, '--json'), fingerprint)
        data = info['data']
        if data.get('name') != name or data.get('source') != native.get('source') or not isinstance(data.get('filePath'), str):
            return None, {'status': 'unknown', 'reason': 'native_selected_source_unobserved'}
        path = Path(data['filePath']).expanduser()
        if not path.is_absolute():
            return None, {'status': 'unknown', 'reason': 'native_source_outside_verified_roots'}
        try:
            resolved = path.resolve()
            if not any(resolved.is_relative_to(Path(root)) for root in source_audit['verified_roots']):
                return None, {'status': 'unknown', 'reason': 'native_source_outside_verified_roots'}
            if not resolved.is_file() or resolved.stat().st_size > 1_000_000:
                raise OSError()
            raw = resolved.read_bytes()
            meta = _parse_skill_doc(resolved, text=raw.decode('utf-8', errors='replace'))
            if meta.get('name', resolved.parent.name) != name:
                return None, {'status': 'unknown', 'reason': 'native_source_identity_mismatch'}
            row = {'name': name, 'path': str(path), 'resolved_path': str(resolved), 'source': native.get('source'),
                   'sha256': hashlib.sha256(raw).hexdigest(), 'bytes': len(raw), 'active_root': True,
                   'version': meta.get('version') or 'unknown', 'verification_reason': 'native_info_verified_root'}
            copies[:] = [c for c in copies if c.get('path') != str(path)] + [row]
            return row, {'status': 'verified', 'reason': 'native_info_verified_root'}
        except (OSError, ValueError):
            return None, {'status': 'unknown', 'reason': 'native_selected_source_unreadable'}

    def _hooks(self, native, config):
        rows = native['data'].get('hooks')
        if (not isinstance(rows, list) or any(not isinstance(r, dict) or not isinstance(r.get('name'), str)
                or not isinstance(r.get('events', []), list) for r in rows)):
            return [], ['hooks_unobserved']
        internal = (config.get('hooks') or {}).get('internal') or {}
        machine = self._read_rows(self.home / 'state/openclaw.sqlite',
                                  'SELECT value_json FROM config_machine_state WHERE state_key=? LIMIT 1',
                                  ('hooks.internal.installs',))
        installs = {}
        machine_known = machine is not None
        try:
            installs = json.loads(machine[0]['value_json']) if machine else {}
            if not isinstance(installs, dict):
                raise ValueError()
        except (ValueError, TypeError):
            machine_known = False
            installs = {}
        entries = internal.get('entries') or {}
        extra = (internal.get('load') or {}).get('extraDirs') or []
        names = {n for n, v in entries.items() if isinstance(v, dict) and v.get('enabled') is not False}
        all_names = bool(extra)
        for install in installs.values():
            if not isinstance(install, dict) or not isinstance(install.get('hooks', []), list):
                machine_known = False
                continue
            hooks = install.get('hooks') or []
            if not hooks:
                all_names = True
            names.update(n for n in hooks if isinstance(n, str))
        configured = internal.get('enabled') is True or bool(names) or bool(extra) or bool(installs)
        if not entries and not names and internal.get('enabled') is True:
            all_names = True
        result = []
        for row in rows:
            name = row['name']
            if internal.get('enabled') is False or (isinstance(entries.get(name), dict) and entries[name].get('enabled') is False):
                policy = 'disabled'
            elif not machine_known:
                policy = 'unknown'
            elif not configured:
                policy = 'not_configured'
            elif all_names or name in names:
                policy = 'configured'
            else:
                policy = 'not_selected'
            result.append({'name': name, 'eligible': _bool(row.get('eligible')),
                           'config_enabled': _bool(row.get('enabledByConfig')), 'loadable': _bool(row.get('loadable')),
                           'events': row.get('events', []), 'source': row.get('source'),
                           'observed_at': native['observed_at'], 'registration_policy': policy,
                           'registration_observed': None, 'registration_reason': 'no_supported_live_registration_receipt',
                           'recent_trigger': {'status': 'unknown', 'reason': 'no_agent_scoped_trigger_receipt',
                                              'window_seconds': self.window_seconds}})
        return result, []

    def _scheduling(self, agent_id, fingerprint):
        status = self._cli(('cron', 'status', '--json'), fingerprint)
        listing = self._cli(('cron', 'list', '--all', '--json'), fingerprint)
        data = listing['data']
        rows = data.get('jobs')
        base = {'owner': 'openclaw.cron', 'status': 'unknown', 'jobs': [], 'shared_jobs': [],
                'receipt_status': 'unknown', 'known_assigned_jobs': 0, 'listing_truncated': None,
                'scheduler_enabled': _bool(status['data'].get('enabled')),
                'triggers_enabled': _bool(status['data'].get('triggersEnabled')),
                'scheduler_observed_at': status['observed_at'], 'snapshot_revision': data.get('snapshotRevision')}
        if (not isinstance(rows, list) or any(not isinstance(r, dict) or not isinstance(r.get('id'), str)
                or not isinstance(r.get('state') or {}, dict) or not isinstance(r.get('schedule') or {}, dict)
                or r.get('agentId') is not None and not isinstance(r['agentId'], str) for r in rows)):
            return {**base, 'reason': 'native_schedule_unavailable_or_unsupported'}
        has_more = _bool(data.get('hasMore'))
        total = data.get('total')
        total = total if isinstance(total, int) and not isinstance(total, bool) and total >= 0 else None
        partial = has_more is True or (total is not None and total != len(rows)) or len(rows) > 500
        complete = not partial and (has_more is False or total == len(rows))
        # Installed cron CLI has no page-offset flags. Expose partial coverage,
        # never manufacture zero from a page or introduce a second scheduler.
        owners = self._read_rows(self.home / 'state/openclaw.sqlite',
                                 'SELECT store_key,job_id,owner_agent_id,agent_id FROM cron_jobs LIMIT 501')
        owners_by_id = {}
        for r in owners or []:
            owners_by_id.setdefault(r['job_id'], []).append(r)
        jobs, shared = [], []
        receipt_status = 'observed'
        now_ms, lower_ms = int(self.clock() * 1000), int((self.clock() - self.window_seconds) * 1000)
        allowed_status = {'running', 'ok', 'error', 'skipped', 'interrupted', 'superseded'}
        for native in rows[:500]:
            matches = owners_by_id.get(native['id'], [])
            owner = matches[0] if len(matches) == 1 else {}
            target = native.get('agentId') or owner.get('agent_id')
            if target and target != agent_id:
                continue
            reason = ('ambiguous_native_store' if len(matches) > 1 else
                      'native_store_unattributed' if not owner else
                      'execution_agent_unattributed' if not target else None)
            owner_conflict = bool(native.get('agentId') and owner.get('agent_id') and native['agentId'] != owner['agent_id'])
            if owner_conflict:
                reason = 'native_agent_owner_mismatch'
            history = None
            if owner:
                history = self._read_rows(self.home / 'state/openclaw.sqlite',
                          'SELECT receipt_id,store_key,config_revision,agent_id,status,started_at_ms,finished_at_ms '
                          'FROM cron_run_receipts WHERE job_id=? AND store_key=? AND started_at_ms>=? AND started_at_ms<=? '
                          'ORDER BY started_at_ms DESC,receipt_id DESC LIMIT 201',
                          (native['id'], owner['store_key'], lower_ms, now_ms))
            if history is None:
                receipt_status = 'unknown'
                reason = reason or 'receipt_store_unavailable'
            valid, excluded = [], Counter()
            for r in (history or [])[:200]:
                started, finished = _millis(r['started_at_ms']), _millis(r['finished_at_ms'])
                if r['status'] not in allowed_status:
                    excluded['unsupported_receipt_status'] += 1
                elif not target or r['agent_id'] != target:
                    excluded['receipt_agent_mismatch_or_missing'] += 1
                elif started is None or started > now_ms or (r['status'] != 'running' and
                        (finished is None or finished < started or finished > now_ms)) or (r['status'] == 'running' and finished is not None):
                    excluded['invalid_receipt_time'] += 1
                else:
                    valid.append(r)
            if reason:
                valid = []
            latest = valid[0] if valid else None
            ns = native.get('state') or {}
            reported_time = _millis(ns.get('lastRunAtMs'))
            reported_status = ns.get('lastRunStatus') or ns.get('lastStatus')
            reported_status = reported_status if reported_status in allowed_status else None
            state_match = 'unknown'
            if latest and latest['status'] == 'running':
                state_match = 'matched' if _millis(ns.get('runningAtMs')) == latest['started_at_ms'] else 'unknown'
            elif latest and reported_time is not None and reported_status is not None:
                state_match = 'matched' if reported_time == latest['started_at_ms'] and reported_status == latest['status'] else 'mismatch'
            current_revision = native.get('configRevision')
            revision_match = ('matched' if current_revision == latest['config_revision'] else 'mismatch') if current_revision and latest else 'unknown'
            enabled, scheduler = _bool(native.get('enabled')), base['scheduler_enabled']
            if enabled is False:
                health = 'disabled'
            elif scheduler is False or base['triggers_enabled'] is False:
                health = 'scheduler_disabled'
            elif (enabled is None or scheduler is None or not latest or state_match != 'matched'
                    or revision_match == 'mismatch'):
                health = 'unknown'
            else:
                health = latest['status']
                if health == 'ok':
                    health = 'recovered' if any(r['status'] in ('error', 'interrupted') for r in valid[1:]) else 'healthy'
            if not reason and not valid:
                reason = next(iter(excluded), 'no_receipt_in_window')
            if not reason and state_match == 'mismatch':
                reason = 'native_state_receipt_conflict'
            if not reason and revision_match == 'mismatch':
                reason = 'native_config_revision_conflict'
            job = {'id': native['id'], 'owner': 'openclaw.cron', 'agent_id': target,
                   'configured_agent_id': native.get('agentId'), 'declaration_owner': owner.get('owner_agent_id'),
                   'attribution': 'native_agent' if target else 'shared_unassigned',
                   'enabled': enabled, 'health': health, 'recent_counts': dict(Counter(r['status'] for r in valid)),
                   'history_counts': dict(Counter(r['status'] for r in history or [])),
                   'excluded_receipt_reasons': dict(excluded), 'latest_receipt': latest,
                   'receipt_reason': reason, 'current_state_match': state_match,
                   'config_revision_match': revision_match, 'native_config_revision': current_revision,
                   'config_revision_reason': 'native_cli_has_no_current_revision_pin' if not current_revision else None,
                   'health_basis': 'attributed_receipt_consistent_with_native_last_state',
                   'receipt_scan_limit': 200, 'receipts_truncated': len(history or []) > 200,
                   'window_started_at': _stamp(self.clock() - self.window_seconds),
                   'observed_at': listing['observed_at'], 'source': 'native_cli:cron list; native_state:cron_run_receipts',
                   'next_run_at_ms': _millis(ns.get('nextRunAtMs')), 'reported_last_status': reported_status,
                   'reported_last_run_at_ms': reported_time,
                   'schedule': {k: v for k, v in (native.get('schedule') or {}).items()
                                if k in ('kind', 'expr', 'tz', 'everyMs', 'anchorMs', 'at')},
                   'business_result': 'unknown_scheduler_receipt_is_not_business_acceptance'}
            (jobs if target else shared).append(job)
        return {**base, 'status': 'observed' if complete else 'partial', 'jobs': jobs, 'shared_jobs': shared,
                'receipt_status': receipt_status, 'window_seconds': self.window_seconds,
                'listed_jobs': len(rows), 'total_jobs': total, 'listing_truncated': not complete,
                'next_offset': data.get('nextOffset'), 'known_assigned_jobs': len(jobs),
                'coverage_reason': None if complete else 'native_cli_page_or_coverage_incomplete',
                'pagination_support': 'installed_cli_has_no_offset_flag'}

    def _launchd(self):
        result = []
        for path in sorted(self.launch_dir.glob('*.plist')):
            if not any(t in path.name for t in ('openclaw', 'memory', 'dashboard', 'agent-system')):
                continue
            base = {'owner': 'launchd', 'source': str(path), 'observed_at': _stamp(self.clock()),
                    'agent_scope': 'shared_service', 'last_run_at': None}
            try:
                if path.stat().st_size > 500_000:
                    raise ValueError()
                d = plistlib.loads(path.read_bytes())
                label = d['Label']
                if not re.fullmatch(r'[A-Za-z0-9_.-]{1,200}', label):
                    raise ValueError()
                run = self.runner(['launchctl', 'print', f'gui/{os.getuid()}/{label}'],
                                  capture_output=True, text=True, timeout=3, shell=False)
                fields = {m.group(1): m.group(2) for m in re.finditer(
                    r'^\s*(state|pid|runs|last exit code) = ([^\r\n]{1,100})$', run.stdout, re.M)}
                registered = True if run.returncode == 0 else (False if re.search(r'could not find service|service not found', run.stderr or '', re.I) and label in (run.stderr or '') else None)
                code = fields.get('last exit code')
                health = ('last_exit_error' if code and code.isdigit() and int(code) != 0 else
                          'registered') if registered else ('not_registered' if registered is False else 'unknown')
                result.append({**base, 'label': label, 'registered': registered, 'health': health,
                               'runtime': fields, 'schedule': {k: d[k] for k in (
                                   'KeepAlive', 'RunAtLoad', 'StartInterval', 'StartCalendarInterval') if k in d},
                               'recent_outcome': 'unknown_no_timestamp_in_launchctl',
                               'registration_reason': 'launchctl_query_unavailable' if registered is None else None})
            except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError, ExpatError) as exc:
                # plistlib can raise expat errors; never echo its private body.
                result.append({**base, 'health': 'invalid_plist' if not isinstance(exc, (OSError, subprocess.SubprocessError)) else 'unobserved',
                               'registered': None})
        return {'owner': 'launchd', 'jobs': result, 'observed_at': _stamp(self.clock())}

    @staticmethod
    def _valid_skill_rows(rows):
        if not isinstance(rows, list):
            return False
        names = set()
        for row in rows:
            if not isinstance(row, dict) or not isinstance(row.get('name'), str) or row['name'] in names:
                return False
            names.add(row['name'])
            for flag in ('eligible', 'disabled', 'blockedByAgentFilter', 'blockedByAllowlist', 'modelVisible'):
                if flag in row and row[flag] is not None and not isinstance(row[flag], bool):
                    return False
            if 'missing' in row:
                if not isinstance(row['missing'], dict):
                    return False
                if any(not isinstance(v, list) or any(not isinstance(x, str) for x in v) for v in row['missing'].values()):
                    return False
        return True

    def inspect(self, agent_id: str) -> dict:
        manifest = self.inventory.get_agent_manifest(agent_id)
        now = _stamp(self.clock())
        try:
            raw = self.config_path.read_bytes()
            if len(raw) > 4_000_000:
                raise ValueError()
            config = json.loads(raw)
            entries = (config.get('agents') or {}).get('entries') or {}
            entry = entries.get(agent_id) or {}
            skill_config = (config.get('skills') or {}).get('entries') or {}
            if not isinstance(entries, dict) or not isinstance(entry, dict) or not isinstance(skill_config, dict):
                raise ValueError()
        except (OSError, ValueError, AttributeError, TypeError) as exc:
            raise RuntimeInventoryError('native_configuration_unavailable') from exc
        declared = entry.get('skills')
        if declared is not None and (not isinstance(declared, list) or any(not isinstance(x, str) for x in declared)):
            raise RuntimeInventoryError('native_skill_filter_invalid')
        fingerprint = hashlib.sha256(raw).hexdigest()
        native = self._cli(('skills', '--agent', agent_id, 'list', '--json'), fingerprint)
        hook_native = self._cli(('hooks', '--agent', agent_id, 'list', '--json'), fingerprint)
        native_rows = native['data'].get('skills')
        valid = self._valid_skill_rows(native_rows)
        if not valid:
            native_rows = []
        by_name = {r['name']: r for r in native_rows}
        snapshot = self._session(manifest, declared)
        usage = self._usage(agent_id)
        sources = audit_skill_sources(self.home, Path(manifest['resolved_workspace']), self.package_root,
                                      (config.get('skills') or {}).get('load') or {})
        source_map = {}
        for row in sources['sources']:
            source_map.setdefault(row['name'], []).append(row)
        pin_reason = None
        workspace = native['data'].get('workspaceDir')
        if workspace != manifest['resolved_workspace']:
            pin_reason = 'native_workspace_mismatch' if workspace is not None else 'native_workspace_unobserved'
        if manifest.get('config_fingerprint') != 'sha256:' + fingerprint:
            pin_reason = 'runtime_config_pin_mismatch'
        names = sorted(set(by_name) | set(declared or []) | set(snapshot['loaded_names'] or []) |
                       set(source_map) | set(skill_config) | set(usage))
        rows = []
        for name in names:
            n = by_name.get(name, {})
            copies = list(source_map.get(name, []))
            selected_source, verification = self._verify_source(agent_id, name, n, copies, sources, fingerprint, pin_reason)
            cfg = skill_config.get(name) or {}
            explicit_enabled = _bool(cfg.get('enabled')) if isinstance(cfg, dict) else None
            disabled = _bool(n.get('disabled'))
            enabled = explicit_enabled if explicit_enabled is not None else (not disabled if disabled is not None else None)
            allowed = not n['blockedByAgentFilter'] if isinstance(n.get('blockedByAgentFilter'), bool) else (name in declared if declared is not None else None)
            reasons = []
            if valid and name not in by_name:
                reasons.append('not_discovered')
            if enabled is False:
                reasons.append('globally_disabled')
            if allowed is False:
                reasons.append('agent_filter_denied')
            if n.get('blockedByAllowlist') is True:
                reasons.append('native_bundled_allowlist_denied')
            for kind, values in n.get('missing', {}).items():
                for value in values:
                    reasons.append('missing_' + kind + ':' + value)
            if not valid:
                reasons.append('native_discovery_unknown')
            if n.get('eligible') is False and not reasons:
                reasons.append('native_ineligible_reason_unreported')
            if n.get('modelVisible') is False and not reasons:
                reasons.append('native_model_visibility_denied')
            loaded = name in snapshot['loaded_names'] if snapshot['loaded_names'] is not None else None
            hashes = {c['sha256'] for c in copies if c.get('sha256')}
            drift = True if len(hashes) > 1 else False if hashes and all(c.get('sha256') for c in copies) else None
            rows.append({'name': name, 'declared': name in declared if declared is not None else None,
                         'discovered': name in by_name if valid else None, 'config_enabled': enabled,
                         'eligible': _bool(n.get('eligible')), 'agent_allowed': allowed,
                         'model_visible': _bool(n.get('modelVisible')), 'native_source': n.get('source'),
                         'discovery_workspace': workspace, 'discovery_observed_at': native['observed_at'],
                         'sources': copies, 'selected_source': selected_source, 'source_verification': verification,
                         'source_drift': drift, 'source_hash_semantics': 'current_file_sample_not_session_content_pin',
                         'session_snapshot': {'loaded': loaded, 'freshness': snapshot['freshness'],
                                              'report_generated_at_ms': snapshot.get('report_generated_at_ms')},
                         'last_observed_use': usage.get(name),
                         'last_verified_invocation': {'status': 'unknown', 'reason': 'native_usage_has_no_execution_outcome' if name in usage else 'no_verified_invocation_receipt'},
                         'blocked_reasons': reasons, 'observed_at': native['observed_at']})
        hooks, diagnostics = self._hooks(hook_native, config)
        if not valid:
            diagnostics.append('skills_unobserved_or_unsupported')
        if pin_reason:
            diagnostics.append(pin_reason)
        if hook_native['data'].get('workspaceDir') not in (None, manifest['resolved_workspace']):
            diagnostics.append('native_workspace_mismatch')
        scheduling = self._scheduling(agent_id, fingerprint)
        if scheduling['status'] != 'observed':
            diagnostics.append('scheduling_incomplete_or_unobserved')
        return {'schema_version': 'agent-capability-audit.v1', 'agent_id': agent_id,
                'observed_at': now, 'openclaw_version': manifest.get('openclaw_version'),
                'config_fingerprint': manifest.get('config_fingerprint'), 'sampled_config_sha256': fingerprint,
                'resolved_workspace': manifest['resolved_workspace'], 'discovery_workspace': workspace,
                'runtime_manifest_observed_at': manifest.get('observed_at'),
                'status': 'degraded' if diagnostics else 'observed', 'diagnostics': sorted(set(diagnostics)),
                'declared_filter': declared, 'registry_semantics': registry_semantics(), 'skills': rows,
                'skill_source_audit': {k: v for k, v in sources.items() if k != 'sources'},
                'session_snapshot': snapshot, 'hooks': hooks, 'scheduling': scheduling,
                'summary': {'declared': len(declared) if declared is not None else None,
                            'discovered': len(native_rows) if valid else None,
                            'eligible': _observed_count(native_rows, 'eligible') if valid else None,
                            'model_visible': _observed_count(native_rows, 'modelVisible') if valid else None,
                            'session_loaded': len(snapshot['loaded_names']) if snapshot['loaded_names'] is not None else None,
                            'verified_invocations': None,
                            'eligible_hooks': _observed_count(hooks, 'eligible') if not any(d.startswith('hooks_') for d in diagnostics) else None,
                            'assigned_cron_jobs': len(scheduling['jobs']) if scheduling['status'] == 'observed' else None}}

    def inspect_all(self) -> dict:
        manifests = self.inventory.list_agent_manifests()
        rows = []
        for manifest in manifests:
            try:
                rows.append(self.inspect(manifest['agent_id']))
            except RuntimeInventoryError as exc:
                rows.append({'agent_id': manifest['agent_id'], 'status': 'degraded', 'diagnostics': [exc.code]})
            except Exception:
                # One upgraded/unsupported native record cannot hide the other
                # Agents. Never include exception text that may carry secrets.
                rows.append({'agent_id': manifest['agent_id'], 'status': 'degraded',
                             'diagnostics': ['capability_inspection_unavailable']})
        return {'schema_version': 'agent-capability-matrix.v1', 'observed_at': _stamp(self.clock()),
                'coverage': {'expected': len(manifests), 'observed': sum(r['status'] == 'observed' for r in rows),
                             'degraded': sum(r['status'] == 'degraded' for r in rows)},
                'coverage_semantics': 'complete_inventory_observations_not_proven_runtime_execution',
                'agents': rows, 'shared_scheduling': self._launchd()}


capability_audit_service = AgentCapabilityAuditService()
