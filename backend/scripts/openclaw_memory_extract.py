#!/usr/bin/env python3
"""Write auxiliary notes from native trajectory exports, without publishing memory.

No legacy registry fallback, session truncation or model invocation occurs here.
"""
from __future__ import annotations

import argparse
import copy
import fcntl
import hashlib
import json
import os
import re
import subprocess
import stat
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Callable

# Resolve the deployed symlink to find the canonical backend helpers.
if __package__ in {None, ''}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from services.openclaw_cli import openclaw_command
from services.openclaw_runtime_inventory_service import OpenClawRuntimeInventoryService, RuntimeInventoryError
from services.openclaw_session_reader import NativeSessionReader
from services.openclaw_memory_policy import BLOCKED_PROMPT_MARKERS, extract_text, clean_text, is_meaningful, is_internal


DEFAULT_AGENTS = ('main','optimus','bumblebee','perceptor','wheeljack','shockwave','ultra-magnus',
                  'ironhide','ratchet','leonardo','donatello','raphael','michelangelo','soundwave','jazz','inspector')
MARKER_START = re.compile(r'^<!-- openclaw-excerpt:([a-f0-9]{24}) -->$', re.MULTILINE)
MARKER = re.compile(r'^<!-- openclaw-excerpt:([a-f0-9]{24}) -->\n.*?^<!-- /openclaw-excerpt:\1 -->$', re.MULTILINE|re.DOTALL)


def _default_state():
    return {'version':3,'files':{},'seen_ids':[],'cursors':{},'pending_indexes':[],
            'last_run':None,'agents_updated':0,'total_entries':0}


class ExtractionStateError(RuntimeError):
    pass


class MemoryExtractor:
    def __init__(self, openclaw_home: str | Path = '~/.openclaw', *, agents: tuple[str,...] | None = None,
                 now: Callable[[],datetime] = datetime.now, backfill_lines: int = 80,
                 max_entries_per_agent: int = 30, runtime_inventory=None, session_reader=None):
        self.home = Path(openclaw_home).expanduser().resolve()
        self.agents = agents
        self.now = now
        self.max_entries_per_agent = max(1,max_entries_per_agent)
        self.state_path = self.home/'cron/memory-extract-state.json'
        self.lock_path = self.state_path.with_suffix('.lock')
        self.inventory = runtime_inventory or OpenClawRuntimeInventoryService(self.home)
        self.reader = session_reader or NativeSessionReader(self.inventory,bootstrap_limit=max(1,backfill_lines))

    def load_state(self):
        if not self.state_path.exists():
            return _default_state()
        try:
            payload = json.loads(self.state_path.read_text(encoding='utf-8'))
        except (OSError,ValueError) as exc:
            raise ExtractionStateError('extract_state_unreadable') from exc
        if not isinstance(payload,dict) or payload.get('version') not in {2,3}:
            raise ExtractionStateError('unsupported_extract_state')
        if payload['version']==3 and not set(_default_state()).issubset(payload):
            raise ExtractionStateError('incomplete_v3_extract_state')
        for key,kind in [('files',dict),('seen_ids',list),('cursors',dict),('pending_indexes',list)]:
            if key in payload and not isinstance(payload[key],kind):
                raise ExtractionStateError('invalid_extract_state')
        if any(not isinstance(item,str) for item in payload.get('seen_ids',[]) + payload.get('pending_indexes',[])):
            raise ExtractionStateError('invalid_extract_state_items')
        state = _default_state()
        state.update(payload)
        return state

    @staticmethod
    def _atomic_write(path: Path, data: bytes, expected: bytes | None = None):
        path.parent.mkdir(parents=True,exist_ok=True)
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(dir=path.parent,prefix='.'+path.name+'.',delete=False) as handle:
                temporary = Path(handle.name)
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            if expected is not None and (not path.exists() or path.read_bytes()!=expected):
                raise OSError('concurrent_output_change')
            os.replace(temporary,path)
            temporary = None
            directory = os.open(path.parent,os.O_RDONLY)
            try:os.fsync(directory)
            finally:os.close(directory)
        finally:
            if temporary is not None:temporary.unlink(missing_ok=True)

    def save_state(self,state):
        if self.state_path.exists():
            raw = self.state_path.read_bytes()
            prior = json.loads(raw)
            if prior.get('version') == 2:
                backup = self.state_path.with_suffix('.json.v2.bak')
                if backup.exists() and backup.read_bytes()!=raw:
                    raise ExtractionStateError('v2_backup_conflict')
                if not backup.exists():self._atomic_write(backup,raw)
        self._atomic_write(self.state_path,(json.dumps(state,ensure_ascii=False,indent=2)+'\n').encode())

    def run(self, *, dry_run=False,index=True):
        result = {'status':'idle','agents_updated':0,'total_entries':0,'alerts':[],
                  'index_results':{},'dry_run':dry_run,'agents':{},'errors':[]}
        if dry_run:
            return self._run(result,index=False)
        self.lock_path.parent.mkdir(parents=True,exist_ok=True)
        with self.lock_path.open('a') as lock:
            try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:
                return {**result,'status':'busy','errors':['extractor_already_running']}
            try:return self._run(result,index=index)
            finally:fcntl.flock(lock,fcntl.LOCK_UN)

    def _run(self,result,index):
        try:
            state = self.load_state()
            agents = self.agents if self.agents is not None else tuple(
                manifest['agent_id'] for manifest in self.inventory.list_agent_manifests())
            seen = set(str(value) for value in state['seen_ids'])
            pending = set(state['pending_indexes'])
            for agent in agents:
                batch = self.reader.read_since(agent,state['cursors'].get(agent))
                report = {'status':batch['status'],'source_version':batch['source_version'],
                          'coverage':batch['coverage'],'gaps':batch['gaps'],'written':0}
                result['agents'][agent] = report
                result['alerts'].extend(batch.get('token_alerts',[]))
                if batch['status']=='degraded':
                    result['status']='degraded'
                    continue
                cursor = copy.deepcopy(batch['base_cursor'])
                entries = []
                complete = True
                for record in batch['events']:
                    if len(entries)>=self.max_entries_per_agent:
                        complete = False
                        break
                    cursor['sessions'][record['_session_key']] = record['_cursor_after']
                    entry = self.record_to_entry(record,record['_session_key'])
                    if entry and entry['event_id'] not in seen and entry['legacy_event_id'] not in seen:
                        entries.append(entry)
                if complete:cursor = batch['next_cursor']
                try:
                    written = len(entries) if result['dry_run'] else self.write_entries(agent,entries) if entries else 0
                except (OSError,RuntimeInventoryError):
                    report.update(status='degraded',gaps=['auxiliary_output_write_failed'])
                    result['status']='degraded'
                    continue
                report['written'] = written
                result['total_entries'] += written
                result['agents_updated'] += int(written>0)
                if written and result['status']!='degraded':result['status']='ready'
                state['cursors'][agent] = cursor
                for entry in entries:
                    if entry['event_id'] not in seen:
                        state['seen_ids'].append(entry['event_id'])
                        seen.add(entry['event_id'])
                if entries and index:pending.add(agent)
            if not result['dry_run']:
                if index:
                    for agent in sorted(pending.intersection(agents)):
                        status = self.refresh_index(agent)
                        result['index_results'][agent] = status
                        if status.get('success'):pending.discard(agent)
                        else:result['status']='degraded'
                state.update(version=3,pending_indexes=sorted(pending),seen_ids=state['seen_ids'][-5000:],
                             last_run=self.now().isoformat(),agents_updated=result['agents_updated'],
                             total_entries=result['total_entries'],last_status=result['status'],agent_reports=result['agents'])
                self.save_state(state)
            return result
        except (ExtractionStateError,RuntimeInventoryError,OSError,ValueError) as exc:
            result['status']='degraded'
            result['errors'].append(str(exc) if isinstance(exc,(ExtractionStateError,RuntimeInventoryError)) else 'extract_state_commit_failed')
            return result

    def write_entries(self,agent,entries):
        workspace = Path(self.inventory.get_agent_manifest(agent)['resolved_workspace']).resolve()
        root = workspace/'memory/short-term'
        target = root/f'{self.now():%Y-%m-%d}.md'
        if any(path.is_symlink() for path in [workspace/'memory',root,target]) or root.resolve()!=root:
            raise OSError('redirected_auxiliary_output')
        existing_ids = set()
        if root.exists():
            for path in root.rglob('*.md'):
                if not path.is_symlink() and path.resolve().is_relative_to(root):
                    text = path.read_text(encoding='utf-8')
                    complete = MARKER.findall(text)
                    if len(MARKER_START.findall(text)) != len(complete):
                        raise OSError('incomplete_auxiliary_excerpt')
                    existing_ids.update(complete)
        selected = [entry for entry in entries if entry['event_id'] not in existing_ids]
        if not selected:return 0
        before = target.read_bytes() if target.exists() else None
        text = '' if before is not None else f'# {self.now():%Y-%m-%d} 辅助会话摘录\n\n未经长期记忆审核；任务状态和权威记忆以3021为准。\n'
        text += f'\n## 会话摘录 {self.now():%H:%M}\n\n'
        for entry in selected:
            label = '用户' if entry['role']=='user' else '智能体'
            text += (f"<!-- openclaw-excerpt:{entry['event_id']} -->\n"
                     f"- **{label}** `{entry['timestamp']}` ({entry['session_key']}): {entry['text']}\n"
                     f"<!-- /openclaw-excerpt:{entry['event_id']} -->\n")
        root.mkdir(parents=True,exist_ok=True)
        flags = os.O_WRONLY|os.O_APPEND|getattr(os,'O_NOFOLLOW',0)|getattr(os,'O_NONBLOCK',0)
        if before is None:flags |= os.O_CREAT|os.O_EXCL
        descriptor = os.open(target,flags,0o600)
        try:
            identity = os.fstat(descriptor)
            if not stat.S_ISREG(identity.st_mode):raise OSError('auxiliary_output_not_regular')
            data = text.encode('utf-8')
            if os.write(descriptor,data)!=len(data):raise OSError('incomplete_auxiliary_append')
            os.fsync(descriptor)
            current = os.stat(target,follow_symlinks=False)
            if (current.st_dev,current.st_ino)!=(identity.st_dev,identity.st_ino):
                raise OSError('auxiliary_output_replaced_during_append')
        finally:os.close(descriptor)
        directory = os.open(root,os.O_RDONLY)
        try:os.fsync(directory)
        finally:os.close(directory)
        return len(selected)

    def record_to_entry(self,record,session_key):
        if record.get('type')!='message' or not isinstance(record.get('message'),dict):return None
        message = record['message']
        role = message.get('role')
        if role not in {'user','assistant'}:return None
        text = self.clean_text(self.extract_text(message.get('content')))
        if is_internal(record,text) or not self.is_meaningful(text):return None
        identifier = str(record.get('id') or '')
        legacy = record.get('_legacy_event_id') or hashlib.sha256(f"{session_key}|{identifier}|{record.get('timestamp')}|{role}|{text}".encode()).hexdigest()[:24]
        stable = hashlib.sha256(f"{session_key}|{record['_source_session_id']}|{identifier}".encode()).hexdigest()[:24]
        return {'event_id':stable,'legacy_event_id':legacy,'role':role,'text':text[:800],
                'timestamp':str(record.get('timestamp') or ''),'session_key':session_key}

    extract_text = staticmethod(extract_text)
    clean_text = staticmethod(clean_text)
    is_meaningful = staticmethod(is_meaningful)

    @staticmethod
    def find_openclaw_command():
        return openclaw_command()

    def refresh_index(self,agent):
        env = dict(os.environ,OPENCLAW_STATE_DIR=str(self.home),
                   OPENCLAW_CONFIG_PATH=str(getattr(self.inventory,'config_path',self.home/'openclaw.json')))
        try:
            result = subprocess.run(openclaw_command('memory','index','--agent',agent),
                                    capture_output=True,text=True,timeout=300,env=env,shell=False)
            return {'success':result.returncode==0,'returncode':result.returncode,
                    **({} if result.returncode==0 else {'error':'native_memory_index_failed'})}
        except (OSError,subprocess.SubprocessError):return {'success':False,'error':'native_memory_index_unavailable'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--home',default=os.getenv('OPENCLAW_STATE_DIR',os.getenv('OPENCLAW_HOME','~/.openclaw')))
    parser.add_argument('--dry-run',action='store_true')
    parser.add_argument('--no-index',action='store_true')
    parser.add_argument('--backfill-lines',type=int,default=80)
    parser.add_argument('--agent',action='append',help='Explicit registered Agent IDs; default is the native inventory')
    args = parser.parse_args()
    instance = MemoryExtractor(args.home,agents=tuple(args.agent) if args.agent else None,backfill_lines=args.backfill_lines)
    result = instance.run(dry_run=args.dry_run,index=not args.no_index)
    print(json.dumps(result,ensure_ascii=False,indent=2))
    return 0 if result['status'] in {'ready','idle'} else 75 if result['status']=='busy' else 2


if __name__=='__main__':raise SystemExit(main())
