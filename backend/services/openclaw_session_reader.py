"""Read versioned, redacted native trajectory exports, never legacy registry backups."""
from __future__ import annotations

import copy
import hashlib
import json
import os
import subprocess
import tempfile
from pathlib import Path
from typing import Any, TypedDict

from services.openclaw_cli import openclaw_command
from services.openclaw_runtime_inventory_service import RuntimeInventoryError
from services.openclaw_memory_policy import extract_text, clean_text, is_internal, is_meaningful


class SessionReadError(RuntimeError):
    pass


class SessionBatch(TypedDict):
    events: list[dict[str, Any]]
    next_cursor: dict[str, Any] | None
    status: str
    gaps: list[str]
    source_version: str
    coverage: dict[str, int]
    token_alerts: list[dict[str, Any]]
    base_cursor: dict[str, Any] | None


class NativeSessionReader:
    def __init__(self, inventory, *, runner=subprocess.run, bootstrap_limit: int = 80,
                 timeout: float = 60, max_export_bytes: int = 16 * 1024 * 1024):
        self.inventory = inventory
        self.runner = runner
        self.bootstrap_limit = max(1, bootstrap_limit)
        self.timeout = timeout
        self.max_export_bytes = max_export_bytes

    def _json(self, *args):
        env = dict(os.environ, OPENCLAW_STATE_DIR=str(self.inventory.home),
                   OPENCLAW_CONFIG_PATH=str(getattr(self.inventory, 'config_path', self.inventory.home/'openclaw.json')))
        try:
            result = self.runner(openclaw_command(*args), capture_output=True, text=True,
                                 timeout=self.timeout, shell=False, env=env)
            if result.returncode:
                raise SessionReadError('native_cli_failed')
            body = json.loads(result.stdout)
            if not isinstance(body, dict) or body.get('ok') is False:
                raise SessionReadError('native_cli_invalid_response')
            return body
        except (OSError, subprocess.SubprocessError, ValueError, TypeError) as exc:
            raise SessionReadError('native_cli_unavailable_or_invalid') from exc

    @staticmethod
    def is_user_session(agent_id: str, key: str) -> bool:
        if not key.startswith(f'agent:{agent_id}:'):
            return False
        if any(part in key for part in [':subagent:', ':cron:', ':hook:', ':command-center:', ':group:']):
            return False
        return key == f'agent:{agent_id}:main' or ':direct:' in key

    def _export(self, agent_id, session, manifest):
        scratch = self.inventory.home/'tmp/memory-extract'
        scratch.mkdir(parents=True, exist_ok=True, mode=0o700)
        with tempfile.TemporaryDirectory(prefix='native-export-', dir=scratch) as directory:
            root = Path(directory).resolve()
            summary = self._json('sessions','export-trajectory','--agent',agent_id,
                                 '--store',manifest['session_store'],'--session-key',session['key'],
                                 '--workspace',str(root),'--output','excerpt','--json')
            folder = Path(str(summary.get('outputDir') or '')).resolve()
            allowed = root/'.openclaw/trajectory-exports'
            if not folder.is_relative_to(allowed) or not folder.is_dir():
                raise SessionReadError('export_outside_owned_scratch')
            manifest_path = folder/'manifest.json'
            branch_path = folder/'session-branch.json'
            events_path = folder/'events.jsonl'
            if any(not p.resolve().is_relative_to(root) or p.is_symlink() for p in [manifest_path,branch_path,events_path]):
                raise SessionReadError('export_file_outside_owned_scratch')
            if max(branch_path.stat().st_size,events_path.stat().st_size) > self.max_export_bytes or manifest_path.stat().st_size > 1_000_000:
                raise SessionReadError('export_exceeds_budget')
            exported = json.loads(manifest_path.read_text(encoding='utf-8'))
            raw = branch_path.read_bytes()
            branch = json.loads(raw)
            if not isinstance(exported,dict) or not isinstance(branch,dict):
                raise SessionReadError('invalid_trajectory_document')
            if exported.get('traceSchema') != 'openclaw-trajectory' or exported.get('schemaVersion') != 1:
                raise SessionReadError('unsupported_trajectory_schema')
            if exported.get('sessionId') != session['sessionId'] or summary.get('sessionId') != session['sessionId']:
                raise SessionReadError('session_changed_during_export')
            exported_key = exported.get('sessionKey')
            if exported_key != session['key'] and not (isinstance(exported_key,str) and '***' in exported_key):
                raise SessionReadError('export_session_mismatch')
            if exported.get('warnings'):
                raise SessionReadError('native_export_has_source_warnings')
            sizes = {p.get('path'):p.get('bytes') for p in exported.get('contents',[]) if isinstance(p,dict)}
            if sizes.get('session-branch.json') != len(raw):
                raise SessionReadError('incomplete_trajectory_export')
            event_bytes = events_path.read_bytes()
            if sizes.get('events.jsonl') != len(event_bytes):
                raise SessionReadError('incomplete_trajectory_events')
            raw_events = [json.loads(line) for line in event_bytes.splitlines() if line.strip()]
            if len(raw_events) != exported.get('eventCount'):
                raise SessionReadError('trajectory_event_count_mismatch')
            if any(not isinstance(event,dict) or event.get('traceSchema')!='openclaw-trajectory' or event.get('schemaVersion')!=1 for event in raw_events):
                raise SessionReadError('unsupported_trajectory_event')
            transcript = [event for event in raw_events if event.get('source')=='transcript']
            if len(transcript) != exported.get('transcriptEventCount'):
                raise SessionReadError('trajectory_transcript_count_mismatch')
            sequences = [event.get('sourceSeq') for event in transcript]
            if any(not isinstance(seq,int) or seq<1 for seq in sequences) or len(set(sequences))!=len(sequences):
                raise SessionReadError('unstable_transcript_sequence')
            # Branch diagnostics may contain opaque sanitized values. Identity and
            # permitted messages come from the independently versioned event envelope.
            branches = branch.get('entries')
            if not isinstance(branches,list):
                raise SessionReadError('invalid_trajectory_branch')
            branch_records = {record.get('id'):record for record in branches if isinstance(record,dict) and isinstance(record.get('id'),str)}
            entries = []
            seen = set()
            for event in sorted(transcript,key=lambda event:event['sourceSeq']):
                identifier = event.get('entryId')
                if not isinstance(identifier,str) or not identifier or '***' in identifier:
                    raise SessionReadError('unstable_native_event_identity')
                if event.get('type')=='tool.call':
                    if identifier not in seen:raise SessionReadError('orphan_transcript_tool_call')
                    continue
                if identifier in seen:raise SessionReadError('duplicate_transcript_entry')
                seen.add(identifier)
                record = {'type':'position','id':identifier,'parentId':event.get('parentEntryId'),'timestamp':event.get('ts')}
                if event.get('type') in {'user.message','assistant.message'}:
                    data = event.get('data')
                    message = data.get('message') if isinstance(data,dict) else None
                    expected_role = 'user' if event['type']=='user.message' else 'assistant'
                    if not isinstance(message,dict) or message.get('role')!=expected_role:
                        raise SessionReadError('unreadable_public_transcript_message')
                    record.update(type='message',message=message)
                original = branch_records.get(identifier)
                if original is not None:
                    if original.get('parentId')!=record['parentId']:raise SessionReadError('branch_event_parent_mismatch')
                    for field in ['inputProvenance','provenance']:
                        if field in original:record[field]=original[field]
                    record['timestamp'] = original.get('timestamp',record['timestamp'])
                entries.append(record)
            ids = []
            for entry in entries:
                if not isinstance(entry,dict) or not isinstance(entry.get('id'),str) or not entry['id'] or '***' in entry['id']:
                    raise SessionReadError('unstable_native_event_identity')
                ids.append(entry['id'])
            if len(ids) != len(set(ids)) or branch.get('leafId') != (ids[-1] if ids else None) or exported.get('leafId') != branch.get('leafId'):
                raise SessionReadError('invalid_trajectory_identity_or_leaf')
            for index,entry in enumerate(entries):
                if entry.get('parentId') != (ids[index-1] if index else None):
                    raise SessionReadError('trajectory_parent_chain_gap')
            return entries

    def read_since(self, agent_id: str, cursor: dict | None) -> SessionBatch:
        original = copy.deepcopy(cursor)
        source_version = 'openclaw-trajectory.events.v1'
        try:
            if cursor is not None and (not isinstance(cursor,dict) or cursor.get('schema_version') != 1 or not isinstance(cursor.get('sessions'),dict)):
                raise SessionReadError('unsupported_session_cursor')
            for key,position in (cursor or {}).get('sessions',{}).items():
                if (not isinstance(key,str) or not self.is_user_session(agent_id,key)
                    or not isinstance(position,dict) or not isinstance(position.get('session_id'),str)
                    or not position['session_id'] or 'last_entry_id' not in position
                    or (position['last_entry_id'] is not None and not isinstance(position['last_entry_id'],str))):
                    raise SessionReadError('invalid_session_cursor')
            manifest = self.inventory.get_agent_manifest(agent_id)
            source_version += '/' + manifest['openclaw_version']
            listing = self._json('sessions','--agent',agent_id,'--store',manifest['session_store'],'--json')
            if listing.get('hasMore'):
                raise SessionReadError('native_session_inventory_truncated')
            sessions = listing.get('sessions')
            if not isinstance(sessions,list):
                raise SessionReadError('invalid_session_inventory')
            if any(key in listing and listing[key] != len(sessions) for key in ['count','totalCount']):
                raise SessionReadError('native_session_inventory_count_mismatch')
            if Path(str(listing.get('path') or '')).resolve() != Path(manifest['session_store']).resolve():
                raise SessionReadError('session_store_changed')
            next_cursor = copy.deepcopy(cursor or {'schema_version':1,'sessions':{}})
            base_cursor = copy.deepcopy(next_cursor)
            listed_keys = {s.get('key') for s in sessions if isinstance(s,dict)}
            if set(next_cursor['sessions']) - listed_keys:
                raise SessionReadError('previous_session_missing_requires_reconciliation')
            events = []
            alerts = []
            omitted = 0
            for session in sorted(sessions, key=lambda s: str(s.get('key','')) if isinstance(s,dict) else ''):
                if not isinstance(session,dict) or not isinstance(session.get('key'),str):
                    raise SessionReadError('invalid_session_identity')
                key = session['key']
                if not self.is_user_session(agent_id,key):
                    continue
                tokens = int(session.get('inputTokens') or 0)
                if tokens >= 200_000:
                    alerts.append({'agent_id':agent_id,'tokens':tokens,
                                   'level':'critical' if tokens>=500_000 else 'warning','action':'alert_only'})
                if not isinstance(session.get('sessionId'),str) or not session['sessionId']:
                    raise SessionReadError('missing_native_session_identity')
                previous = next_cursor['sessions'].get(key)
                if previous and previous.get('session_id') != session['sessionId']:
                    raise SessionReadError('session_window_changed_requires_reconciliation')
                entries = self._export(agent_id,session,manifest)
                ids = [entry['id'] for entry in entries]
                if previous and previous.get('last_entry_id'):
                    try: start = ids.index(previous['last_entry_id']) + 1
                    except ValueError as exc: raise SessionReadError('session_branch_gap_requires_reconciliation') from exc
                elif previous:
                    start = 0
                elif cursor is None:
                    start = max(0,len(entries)-self.bootstrap_limit)
                    omitted += start
                else:
                    start = 0
                base_cursor['sessions'][key] = previous or {'session_id':session['sessionId'],
                    'last_entry_id':ids[start-1] if start else None}
                public_turn = False
                for index,entry in enumerate(entries):
                    message = entry.get('message') if isinstance(entry.get('message'),dict) else {}
                    role = message.get('role')
                    text = clean_text(extract_text(message.get('content')))
                    if entry.get('type')=='message' and role=='user':
                        public_turn = not is_internal(entry,text)
                    if index < start:
                        continue
                    position = {'session_id':session['sessionId'],'last_entry_id':entry['id']}
                    event = {'type':'position','id':entry['id'],'parentId':entry.get('parentId'),
                             'timestamp':entry.get('timestamp'),'_session_key':key,
                             '_source_session_id':session['sessionId'],'_cursor_after':position}
                    if entry.get('type')=='message' and role in {'user','assistant'} and public_turn and not is_internal(entry,text) and is_meaningful(text):
                        legacy = hashlib.sha256(f"{key}|{entry['id']}|{entry.get('timestamp')}|{role}|{text}".encode()).hexdigest()[:24]
                        event.update(type='message',message={'role':role,'content':[{'type':'text','text':text[:800]}]},
                                     _legacy_event_id=legacy)
                    events.append(event)
                next_cursor['sessions'][key] = {'session_id':session['sessionId'],
                                               'last_entry_id':ids[-1] if ids else None}
            return {'events':events,'next_cursor':next_cursor,'status':'ready' if events else 'idle',
                    'gaps':[],'source_version':source_version,'coverage':{'bootstrap_omitted':omitted},'token_alerts':alerts,
                    'base_cursor':base_cursor}
        except (SessionReadError,RuntimeInventoryError,OSError,ValueError,TypeError,KeyError) as exc:
            reason = str(exc) if isinstance(exc,(SessionReadError,RuntimeInventoryError)) else 'native_export_unreadable'
            return {'events':[],'next_cursor':original,'status':'degraded','gaps':[reason],
                    'source_version':source_version,'coverage':{'bootstrap_omitted':0},'token_alerts':[],
                    'base_cursor':original}
