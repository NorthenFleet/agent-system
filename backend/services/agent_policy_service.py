"""Versioned rule sources and controlled projections; never a permission service."""
from __future__ import annotations

import base64
import copy
import hashlib
import hmac
import json
import os
import re
import secrets
import stat
import tempfile
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

import yaml

BEGIN='<!-- openclaw-agent-policy:begin -->'
END='<!-- openclaw-agent-policy:end -->'
INVARIANTS={'task_state_owner':'3021','permission_source':'runtime',
            'internal_calls':'no_recursive_mission','memory_publish':'reviewed'}
LIMITS={'common':3000,'role':3000,'project':4000}


class AgentPolicyError(ValueError):
    """A policy must be repaired or explicitly replanned, never silently omitted."""


class PolicyVersionChanged(AgentPolicyError):
    pass


def _sha(data):
    return hashlib.sha256(data.encode('utf-8') if isinstance(data,str) else data).hexdigest()


def _json(data):
    return json.dumps(data,ensure_ascii=False,sort_keys=True,separators=(',',':'))


class AgentPolicyService:
    def __init__(self,root=None,*,inventory=None):
        self.root=Path(root or Path(__file__).resolve().parents[2]/'agent-policies').resolve()
        self.manifest_path=self.root/'manifest.yaml'
        self.inventory=inventory

    def _runtime(self,agent):
        if self.inventory is None:
            from services.openclaw_runtime_inventory_service import OpenClawRuntimeInventoryService
            self.inventory=OpenClawRuntimeInventoryService()
        try:result=self.inventory.get_agent_manifest(agent)
        except Exception as exc:raise AgentPolicyError('policy_runtime_unavailable') from exc
        if result.get('status')!='ready':raise AgentPolicyError('policy_runtime_not_ready')
        workspace=Path(result['resolved_workspace'])
        if not workspace.is_absolute() or workspace.resolve()!=workspace:raise AgentPolicyError('policy_workspace_not_canonical')
        return result

    def _manifest(self):
        if not self.manifest_path.exists():raise AgentPolicyError('policy_manifest_missing')
        try:
            if self.manifest_path.is_symlink() or self.manifest_path.stat().st_size>1_000_000:raise ValueError()
            raw=self.manifest_path.read_bytes();manifest=yaml.safe_load(raw)
            if not isinstance(manifest,dict) or manifest.get('schema_version')!='agent-policies.v1':raise ValueError()
            if not isinstance(manifest.get('policy_version'),str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,100}',manifest['policy_version']):raise ValueError()
            if not isinstance(manifest.get('agents'),dict) or not manifest['agents']:raise ValueError()
            if not isinstance(manifest.get('budgets'),dict) or not isinstance(manifest.get('common'),dict):raise ValueError()
            for key,maximum in LIMITS.items():
                value=manifest.get('budgets',{}).get(key)
                if type(value) is not int or not 0<value<=maximum:raise ValueError()
            for agent,target in manifest['agents'].items():
                if not isinstance(agent,str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,127}',agent) or not isinstance(target,dict):raise ValueError()
                if not isinstance(target.get('workspace'),str) or not Path(target['workspace']).is_absolute():raise ValueError()
                if not isinstance(target.get('role'),dict) or not isinstance(target.get('skills'),list):raise ValueError()
            return manifest,_sha(raw)
        except (OSError,ValueError,TypeError,yaml.YAMLError) as exc:raise AgentPolicyError('invalid_policy_manifest') from exc

    def _source(self,item):
        try:
            if not isinstance(item,dict) or not isinstance(item.get('path'),str):raise ValueError()
            path=self.root/item['path']
            if path.is_symlink() or not path.resolve().is_relative_to(self.root) or path.resolve()!=path:raise ValueError()
            raw=path.read_bytes()
            if len(raw)>100_000 or _sha(raw)!=item.get('sha256'):raise ValueError()
            text=raw.decode('utf-8')
            if BEGIN in text or END in text:raise ValueError()
            return text
        except (OSError,ValueError,TypeError,UnicodeError) as exc:raise AgentPolicyError('missing_unreviewed_or_redirected_policy_source') from exc

    @staticmethod
    def _claims(claims,*,common=False):
        if not isinstance(claims,dict) or (common and claims!=INVARIANTS):raise AgentPolicyError('policy_constraint_conflict')
        if any(k not in INVARIANTS or INVARIANTS[k]!=v for k,v in claims.items()):raise AgentPolicyError('policy_constraint_conflict')

    def compile(self,agent_id,project_refs):
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,127}',str(agent_id)):raise AgentPolicyError('invalid_policy_agent')
        manifest,fingerprint=self._manifest()
        if manifest is None or agent_id not in manifest['agents']:return None
        try:
            target=manifest['agents'][agent_id];common=self._source(manifest['common']);role=self._source(target['role'])
            self._claims(manifest['common'].get('constraints'),common=True);self._claims(target.get('constraints',{}))
            budgets=manifest['budgets'];used={'common':len(common),'role':len(role),'project':0}
            projects=[];project_text=[]
            if not isinstance(project_refs,list):raise AgentPolicyError('invalid_project_policy_refs')
            for ref in project_refs:
                if not isinstance(ref,dict):raise AgentPolicyError('invalid_project_policy_ref')
                pid=ref.get('project_id');revision=ref.get('revision');text=ref.get('content')
                if not isinstance(pid,str) or not pid or not isinstance(revision,str) or not revision or not isinstance(text,str):raise AgentPolicyError('unversioned_project_policy')
                provenance=ref.get('provenance')
                if (not isinstance(provenance,dict) or provenance.get('kind')!='user_task_constraint'
                    or not isinstance(provenance.get('mission_id'),str) or not provenance['mission_id']
                    or not str(ref.get('source_ref','')).startswith(f"task:{provenance['mission_id']}:constraints:")
                    or ref.get('content_hash')!=_sha(text)):
                    raise AgentPolicyError('unverified_project_policy_origin')
                self._claims(ref.get('constraints',{}))
                if BEGIN in text or END in text:raise AgentPolicyError('invalid_project_policy_marker')
                projects.append({**{k:ref[k] for k in ['project_id','source_ref','revision','content_hash']},'provenance':copy.deepcopy(provenance)})
                project_text.append((ref['source_ref'],text));used['project']+=len(text)
            if len({ref['project_id'] for ref in projects})>1:raise AgentPolicyError('project_policy_scope_conflict')
            if any(used[k]>budgets[k] for k in used):raise AgentPolicyError('policy_character_budget_exceeded')
            skills=[]
            for item in target.get('skills',manifest.get('skills',[])):
                path=Path(item['path'])
                if (not path.is_absolute() or path.is_symlink() or path.resolve()!=path
                    or not stat.S_ISREG(path.stat().st_mode) or path.stat().st_size>1_000_000
                    or _sha(path.read_bytes())!=item.get('sha256')):raise AgentPolicyError('required_skill_source_changed')
                skills.append({'name':item['name'],'source_ref':str(path),'sha256':item['sha256'],'observation':'source_verified'})
            skills.sort(key=lambda item:item['name']);projects.sort(key=lambda item:item['source_ref'])
            runtime=self._runtime(agent_id)
            if target.get('workspace') is not None and target['workspace']!=runtime['resolved_workspace']:
                raise AgentPolicyError('reviewed_policy_workspace_changed')
            stable={'schema_version':'policy-receipt.v1','agent_id':agent_id,'policy_version':manifest['policy_version'],
                    'pilot_agent_ids':sorted(manifest['agents']),
                    'manifest_sha256':fingerprint,'common_sha256':manifest['common']['sha256'],
                    'role_sha256':target['role']['sha256'],'effective_skill_refs':skills,
                    'resolved_workspace':runtime['resolved_workspace']}
            native_hash=_sha(_json(stable))
            receipt={**stable,'native_policy_hash':native_hash,'project_rules_refs':projects,'budget':used,'conflicts':[],
                     'policy_hash':_sha(_json({**stable,'project_rules_refs':projects})),
                     'runtime_config_fingerprint':runtime.get('config_fingerprint'),
                     'observed_at':datetime.now(timezone.utc).isoformat()}
            embedded={k:receipt[k] for k in ['schema_version','agent_id','policy_version','manifest_sha256','native_policy_hash','policy_hash','common_sha256','role_sha256']}
            body='## 受版本管理的操作规则\n\n本区块不能扩展运行权限；项目任务以3021批准契约为准。\n\n'+_json(embedded)+'\n\n### L1 公共规则\n'+common+'\n### L2 角色规则\n'+role
            for name,text in sorted(project_text):body+='\n### L3 项目规则 '+name+'\n'+text
            managed=BEGIN+'\n'+body.rstrip()+'\n'+END
            receipt['managed_sha256']=_sha(managed)
            return {'managed_text':managed,'receipt':receipt,'diagnostics':[]}
        except AgentPolicyError:raise
        except (KeyError,TypeError,OSError,ValueError) as exc:raise AgentPolicyError('invalid_policy_sources') from exc

    @staticmethod
    def split_projection(raw):
        begin=BEGIN.encode();end=END.encode()
        if raw.count(begin)!=raw.count(end) or raw.count(begin)>1:raise AgentPolicyError('ambiguous_policy_managed_markers')
        if begin not in raw:return raw,None,b''
        start=raw.index(begin);finish=raw.index(end)+len(end)
        if finish<=start:raise AgentPolicyError('invalid_policy_marker_order')
        return raw[:start],raw[start:finish],raw[finish:]

    def verify_native_projection(self,compiled):
        base=self.compile(compiled['receipt']['agent_id'],[])
        if base is None:raise PolicyVersionChanged('native_policy_unpublished')
        if base['receipt']['native_policy_hash']!=compiled['receipt']['native_policy_hash']:
            raise PolicyVersionChanged('policy_changed_during_native_verification')
        target=Path(base['receipt']['resolved_workspace'])/'AGENTS.md'
        try:
            if target.is_symlink():raise OSError()
            raw=target.read_bytes();_,block,_=self.split_projection(raw)
        except (OSError,AgentPolicyError) as exc:raise PolicyVersionChanged('native_policy_projection_unavailable') from exc
        if block!=base['managed_text'].encode():raise PolicyVersionChanged('native_policy_projection_requires_publish')
        return _sha(raw)

    def native_inputs(self,compiled):
        bindings={}
        for agent in compiled['receipt']['pilot_agent_ids']:
            base=self.compile(agent,[])
            if base is None or base['receipt']['manifest_sha256']!=compiled['receipt']['manifest_sha256']:
                raise PolicyVersionChanged('policy_changed_during_native_sampling')
            bindings[agent]=self.verify_native_projection(base)
            if base['receipt']['runtime_config_fingerprint']!=compiled['receipt']['runtime_config_fingerprint']:
                raise PolicyVersionChanged('runtime_changed_during_native_sampling')
        return bindings

    @staticmethod
    def _atomic(path,data,expected):
        if path.is_symlink():raise AgentPolicyError('redirected_policy_target')
        path.parent.mkdir(parents=True,exist_ok=True)
        temporary=None
        try:
            with tempfile.NamedTemporaryFile(dir=path.parent,prefix='.agent-policy-',delete=False) as f:
                temporary=Path(f.name);f.write(data);f.flush();os.fsync(f.fileno())
            current=path.read_bytes() if path.exists() else None
            if current!=expected or path.is_symlink():raise AgentPolicyError('concurrent_policy_target_change')
            os.chmod(temporary,path.stat().st_mode & 0o777 if path.exists() else 0o600)
            os.replace(temporary,path);temporary=None
            descriptor=os.open(path.parent,os.O_RDONLY)
            try:os.fsync(descriptor)
            finally:os.close(descriptor)
        finally:
            if temporary is not None:temporary.unlink(missing_ok=True)

    @contextmanager
    def _publish_lock(self):
        import fcntl
        path=Path(self.inventory.home if self.inventory else Path.home()/'.openclaw')/'agent-policy-publish.lock'
        path.parent.mkdir(parents=True,exist_ok=True)
        with path.open('a') as handle:
            try:fcntl.flock(handle,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError as exc:raise AgentPolicyError('policy_publish_busy') from exc
            try:yield
            finally:fcntl.flock(handle,fcntl.LOCK_UN)

    def _targets(self):
        manifest,hash_value=self._manifest()
        if manifest is None:raise AgentPolicyError('policy_manifest_missing')
        result=[]
        for agent in sorted(manifest['agents']):
            compiled=self.compile(agent,[]);target=Path(compiled['receipt']['resolved_workspace'])/'AGENTS.md'
            if target.is_symlink():raise AgentPolicyError('redirected_policy_target')
            raw=target.read_bytes() if target.exists() else None
            prefix,block,suffix=self.split_projection(raw or b'')
            new_block=compiled['managed_text'].encode()
            updated=prefix+new_block+suffix if block is not None else (raw or b'')+(b'\n\n' if raw else b'')+new_block+b'\n'
            result.append({'agent':agent,'target':target,'before':raw,'after':updated,'before_block':block,
                           'after_block':new_block,'receipt':compiled['receipt']})
        if self._manifest()[1]!=hash_value:raise AgentPolicyError('policy_manifest_changed_during_compile')
        return hash_value,result

    def _journal_key(self,*,create=False):
        home=Path(self.inventory.home if self.inventory else Path.home()/'.openclaw')
        path=home/'agent-policy-journal.key';home.mkdir(parents=True,exist_ok=True)
        if create and not path.exists():
            try:
                fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|getattr(os,'O_NOFOLLOW',0),0o600)
                with os.fdopen(fd,'wb') as handle:handle.write(secrets.token_bytes(32));handle.flush();os.fsync(handle.fileno())
                directory=os.open(home,os.O_RDONLY)
                try:os.fsync(directory)
                finally:os.close(directory)
            except FileExistsError:pass
        try:
            info=path.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077 or info.st_uid!=os.getuid():raise ValueError()
            raw=path.read_bytes()
            if len(raw)!=32:raise ValueError()
            return raw
        except (OSError,ValueError) as exc:raise AgentPolicyError('policy_journal_key_unavailable') from exc

    def _write_journal(self,path,record):
        signed=copy.deepcopy(record);signed.pop('journal_hmac',None)
        signed['journal_hmac']=hmac.new(self._journal_key(),_json(signed).encode(),hashlib.sha256).hexdigest()
        self._atomic(path,(_json(signed)+'\n').encode(),path.read_bytes() if path.exists() else None)

    def _read_journal(self,receipt_path):
        try:
            path=Path(receipt_path).expanduser().absolute()
            if path.is_symlink() or path.resolve()!=path or not stat.S_ISREG(path.stat().st_mode) or path.stat().st_size>2_000_000:raise ValueError()
            record=json.loads(path.read_text());signature=record.pop('journal_hmac',None)
            expected=hmac.new(self._journal_key(),_json(record).encode(),hashlib.sha256).hexdigest()
            if not isinstance(signature,str) or not hmac.compare_digest(signature,expected):raise ValueError()
            if (record.get('schema_version')!='policy-publish.v1' or record.get('source_root')!=str(self.root)
                or record.get('release_dir')!=str(path.parent) or record.get('release_id')!=path.parent.name
                or path.name!='publish.json' or not isinstance(record.get('recovery'),list)):
                raise ValueError()
            return path,record
        except (OSError,ValueError,TypeError,KeyError) as exc:raise AgentPolicyError('unverified_policy_rollback_record') from exc

    def publish(self,*,dry_run=True,manifest_sha256=None,receipt_dir=None):
        with self._publish_lock():
            fingerprint,targets=self._targets()
            if not dry_run and manifest_sha256!=fingerprint:raise AgentPolicyError('policy_manifest_approval_mismatch')
            result={'schema_version':'policy-publish.v1','manifest_sha256':fingerprint,'dry_run':dry_run,
                    'agents':{item['agent']:{'path':str(item['target']),'changed':item['before']!=item['after'],
                     'before_sha256':_sha(item['before']) if item['before'] is not None else None,
                     'after_sha256':_sha(item['after']),'receipt':item['receipt']} for item in targets}}
            if dry_run:return result
            destination=Path(receipt_dir or Path.home()/'.openclaw/agent-policy-releases').absolute()
            if destination.is_symlink() or destination.resolve()!=destination:raise AgentPolicyError('redirected_policy_receipts')
            destination.mkdir(parents=True,exist_ok=True,mode=0o700);os.chmod(destination,0o700)
            release=destination/uuid.uuid4().hex;release.mkdir(mode=0o700)
            directory=os.open(destination,os.O_RDONLY)
            try:os.fsync(directory)
            finally:os.close(directory)
            self._journal_key(create=True)
            recovery=[]
            for item in targets:
                backup=release/(item['agent']+'.before')
                if item['before'] is not None:self._atomic(backup,item['before'],None)
                recovery.append({'agent_id':item['agent'],'path':str(item['target']),'backup':str(backup),
                 'changed':item['before']!=item['after'],'restored':False,
                 'before_sha256':_sha(item['before']) if item['before'] is not None else None,
                 'before_block':base64.b64encode(item['before_block']).decode() if item['before_block'] is not None else None,
                 'after_block':base64.b64encode(item['after_block']).decode(),'after_sha256':_sha(item['after'])})
            record={**result,'source_root':str(self.root),'release_dir':str(release),'release_id':release.name,
                    'recovery':recovery,'status':'prepared'};record_path=release/'publish.json'
            self._write_journal(record_path,record)
            try:
                for item in targets:
                    if item['before']!=item['after']:self._atomic(item['target'],item['after'],item['before'])
                record['status']='published';self._write_journal(record_path,record)
            except BaseException:
                # Infer actual file state from the durable prepared journal; a
                # replace may have succeeded even when its final fsync raised.
                self._rollback_locked(record_path)
                raise
            result['receipt_path']=str(record_path);return result

    @staticmethod
    def _remove_created(path,expected):
        if path.is_symlink() or path.read_bytes()!=expected:raise AgentPolicyError('concurrent_policy_target_change')
        path.unlink();directory=os.open(path.parent,os.O_RDONLY)
        try:os.fsync(directory)
        finally:os.close(directory)

    def _rollback_locked(self,receipt_path):
        record_path,record=self._read_journal(receipt_path)
        if record.get('status')=='rolled_back':return {'status':'rolled_back','agents':len(record['recovery'])}
        if record.get('status') not in {'prepared','published','rolling_back'}:raise AgentPolicyError('invalid_policy_rollback_state')
        prepared=[]
        for item in record['recovery']:
            workspace=Path(self._runtime(item['agent_id'])['resolved_workspace']);target=workspace/'AGENTS.md'
            backup=Path(item['backup'])
            if str(target)!=item['path'] or target.is_symlink() or backup!=record_path.parent/(item['agent_id']+'.before') or backup.is_symlink():
                raise AgentPolicyError('policy_rollback_target_changed')
            before=None
            if item['before_sha256'] is not None:
                if not stat.S_ISREG(backup.stat().st_mode) or backup.stat().st_size>1_000_000:raise AgentPolicyError('policy_backup_invalid')
                before=backup.read_bytes()
                if _sha(before)!=item['before_sha256']:raise AgentPolicyError('policy_backup_changed')
            before_block=base64.b64decode(item['before_block'],validate=True) if item['before_block'] is not None else None
            if self.split_projection(before or b'')[1]!=before_block:raise AgentPolicyError('policy_backup_block_mismatch')
            prepared.append((item,target,before,before_block))
        record['status']='rolling_back';self._write_journal(record_path,record)
        for item,target,before,before_block in prepared:
            if item['changed']:
                raw=target.read_bytes() if target.exists() else None
                prefix,block,suffix=self.split_projection(raw or b'')
                after=base64.b64decode(item['after_block'],validate=True)
                if block==before_block:
                    pass  # Not installed, or already restored; keep outside edits.
                elif block!=after:raise AgentPolicyError('policy_managed_block_changed_since_publish')
                elif _sha(raw)==item['after_sha256']:
                    if before is None:self._remove_created(target,raw)
                    else:self._atomic(target,before,raw)
                else:self._atomic(target,prefix+(before_block or b'')+suffix,raw)
            item['restored']=True;self._write_journal(record_path,record)
        record['status']='rolled_back';self._write_journal(record_path,record)
        return {'status':'rolled_back','agents':len(prepared)}

    def rollback(self,receipt_path):
        with self._publish_lock():
            try:return self._rollback_locked(receipt_path)
            except AgentPolicyError:raise
            except (OSError,ValueError,TypeError,KeyError) as exc:raise AgentPolicyError('policy_rollback_incomplete_retry_same_journal') from exc
