"""Canonical mission provenance for review and serving; never reads a mission SQLite mirror."""
from __future__ import annotations

import hashlib
import json
import errno
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from services.evidence_scope_policy import _read_scoped_report, load_evidence_policy
from services.execution_contract_ids import contract_items


SOURCE_SCHEMA = 'mission-memory-source.v1'


def archived_projection(payload):
    """Use a distinct stable event identity for compensating withdrawal."""
    identity=_digest(['source-archive',payload.get('event_id'),payload.get('source_ref')])
    return {**payload,'event_id':'source-archive-'+identity[:32],
            'event_type':'memory.archived','status':'archived'}


def _digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, default=str,
                                     separators=(',', ':')).encode()).hexdigest()


def _object(raw):
    if isinstance(raw, dict):return raw
    try:
        parsed=json.loads(raw or '{}')
        return parsed if isinstance(parsed,dict) else {}
    except (TypeError, ValueError):return {}


@dataclass(frozen=True)
class SourceValidation:
    valid: bool
    reason: str
    source_snapshot: dict = field(default_factory=dict)
    dependency_refs: list = field(default_factory=list)
    unavailable: bool = False

    def as_dict(self):
        return {'valid':self.valid,'reason':self.reason,'source_snapshot':self.source_snapshot,
                'dependency_refs':self.dependency_refs,'unavailable':self.unavailable}


class SourceRejectedError(RuntimeError):
    def __init__(self, proof: SourceValidation):
        super().__init__('mission memory source rejected: '+proof.reason)
        self.permanent=not proof.unavailable
        self.proof=proof


class MemoryCandidateSourceService:
    def __init__(self, *, command_center=None, artifact_root: str | Path | None=None):
        self._command_center=command_center
        self._artifact_root=Path(artifact_root) if artifact_root is not None else None

    @property
    def command_center(self):
        if self._command_center is not None:return self._command_center
        from services.command_center_service import command_center_service
        if getattr(getattr(command_center_service,'repository',None),'backend',None)!='postgresql':
            raise RuntimeError('implicit mission provenance requires the canonical PostgreSQL owner')
        return command_center_service

    def _root(self):
        if self._artifact_root is not None:return self._artifact_root
        roots={str(p.get('artifact_root') or '') for p in load_evidence_policy()['projects']}
        if len(roots)!=1 or not next(iter(roots)):raise ValueError('ambiguous trusted artifact root')
        return Path(next(iter(roots)))

    def validate(self, candidate: dict) -> SourceValidation:
        try:
            mid=str(candidate.get('mission_id') or '')
            if not mid:return SourceValidation(False,'mission_id_missing')
            service=self.command_center
            before=service.get_mission(mid)
            if not before:return SourceValidation(False,'mission_not_found')
            delivery=service.get_delivery_evidence(mid)
            after=service.get_mission(mid)
            if self._mission_identity(before)!=self._mission_identity(after):
                return SourceValidation(False,'mission_changed_during_source_read',unavailable=True)
            return self._validate(candidate,after,delivery)
        except Exception as exc:
            if type(exc).__name__=='MissionNotFound':return SourceValidation(False,'mission_not_found')
            if type(exc).__name__ in {'PolicyVersionChanged','AgentPolicyError'}:
                return SourceValidation(False,'execution_binding_invalid')
            # Do not echo database URLs, credentials, private context, or report bytes.
            return SourceValidation(False,'source_unavailable:'+type(exc).__name__,unavailable=True)

    @staticmethod
    def _mission_identity(mission):
        return _digest({k:mission.get(k) for k in ['id','plan_version','project_id','status','completed_at','steps','planning_context','context']})

    def _validate(self,candidate,mission,delivery):
        user=str(candidate.get('user_id') or '')
        owner=str((mission.get('context') or {}).get('profile_user_id') or '')
        if not owner or user!=owner:return SourceValidation(False,'mission_user_mismatch')
        project=str(mission.get('project_id') or '')
        if str(candidate.get('project_id') or '')!=project:return SourceValidation(False,'mission_project_mismatch')
        version=candidate.get('plan_version')
        if isinstance(version,bool) or not isinstance(version,int) or version<=0 or version!=int(mission.get('plan_version') or 0):
            return SourceValidation(False,'mission_plan_mismatch')
        failed_lesson=candidate.get('memory_type')=='failure_lesson'
        if mission.get('status')!='completed':
            if not failed_lesson or mission.get('status') not in {'waiting_feedback','failed'}:
                return SourceValidation(False,'delivery_not_completed')
        elif failed_lesson:return SourceValidation(False,'failure_lesson_requires_actual_failure')
        if delivery.get('mission_id')!=mission['id'] or int(delivery.get('plan_version') or 0)!=version:
            return SourceValidation(False,'delivery_version_mismatch')
        gates=delivery.get('acceptance_gates') or []
        delivery_gates=[g for g in gates if g.get('gate_type')=='delivery_evidence']
        if not failed_lesson and (not delivery_gates or any(not g.get('accepted') for g in delivery_gates)):
            return SourceValidation(False,'delivery_gate_not_accepted')
        if not failed_lesson and any(x.get('status')!='completed' for x in delivery.get('compensations') or []):
            return SourceValidation(False,'unresolved_compensation')
        steps=mission.get('steps') or []
        step_id=str(candidate.get('step_id') or '')
        if step_id and not any(s.get('id')==step_id for s in steps):return SourceValidation(False,'step_scope_mismatch')
        selected=[s for s in steps if not step_id or s['id']==step_id]
        if not selected:return SourceValidation(False,'source_steps_missing')
        if candidate.get('target_scope')=='project' and not project:return SourceValidation(False,'project_scope_missing')
        if candidate.get('target_scope')=='agent':
            selected=[s for s in selected if s.get('agent_id')==candidate.get('agent_id')]
            if not selected:return SourceValidation(False,'agent_scope_mismatch')
        if failed_lesson and not any(s.get('status')=='failed' for s in selected):
            return SourceValidation(False,'failure_evidence_missing')
        refs=candidate.get('evidence_refs')
        if not isinstance(refs,list) or not refs or any(not isinstance(r,str) or not r for r in refs):
            return SourceValidation(False,'evidence_refs_missing')
        artifacts={a['id']:a for a in delivery.get('artifacts') or []}
        verified=[];allowed=set();step_snapshots=[]
        for step in selected:
            if not failed_lesson and step.get('status')!='completed':return SourceValidation(False,'source_step_not_completed')
            step_gates=[g for g in gates if g.get('step_id')==step['id'] and g.get('gate_type')=='execution_evidence']
            if not failed_lesson and (not step_gates or any(not g.get('accepted') for g in step_gates)):
                return SourceValidation(False,'execution_gate_not_accepted')
            scope=step.get('evidence_scope') or {}
            expected_dir=self._root()/mission['id']/('v'+str(version))/step['id']
            if scope.get('enforced') and str(scope.get('artifact_dir') or '')!=str(expected_dir):
                return SourceValidation(False,'artifact_scope_mismatch')
            expected_binding=None
            if scope.get('enforced'):
                expected_binding=self.command_center.get_execution_receipt_binding(step['id'],context_binding=step.get('context_binding'))
                if not expected_binding:return SourceValidation(False,'execution_binding_missing')
            requirements={item['id'] for item in contract_items(step,'evidence_required')}
            found=set();evidence_snapshots=[]
            for evidence in delivery.get('evidence') or []:
                if evidence.get('step_id')!=step['id']:continue
                requirement=(_object(evidence.get('metadata'))).get('requirement_id')
                if requirement not in requirements:continue
                artifact=artifacts.get(evidence.get('artifact_id'))
                if not artifact or artifact.get('step_id')!=step['id'] or int(artifact.get('plan_version') or 0)!=version:continue
                uri=str(artifact.get('uri') or '')
                if evidence.get('source_ref')!=uri:continue
                try:
                    actual=hashlib.sha256(_read_scoped_report(uri,str(expected_dir))).hexdigest()
                except OSError as exc:
                    permanent=exc.errno in {errno.ENOENT,errno.ENOTDIR,errno.ELOOP}
                    return SourceValidation(False,'artifact_source_invalid' if permanent else 'artifact_temporarily_unreadable',unavailable=not permanent)
                except ValueError:return SourceValidation(False,'artifact_source_invalid')
                except RuntimeError:return SourceValidation(False,'artifact_inspection_unavailable',unavailable=True)
                if actual!=artifact.get('content_hash'):return SourceValidation(False,'artifact_hash_mismatch')
                binding=_object(artifact.get('metadata')).get('execution_binding') or {}
                if expected_binding and (binding!=expected_binding or _object(evidence.get('metadata')).get('execution_binding')!=expected_binding):
                    return SourceValidation(False,'execution_binding_changed')
                item={'id':artifact['id'],'uri':uri,'content_hash':actual,'step_id':step['id'],'execution_binding':binding}
                if item not in verified:verified.append(item)
                found.add(requirement);allowed.update([uri,artifact['id'],evidence['id']])
                evidence_snapshots.append({'id':evidence['id'],'requirement_id':requirement,'artifact_id':artifact['id'],
                                           'source_ref':uri,'fingerprint':evidence.get('fingerprint')})
            if not requirements or found!=requirements:return SourceValidation(False,'required_evidence_not_verified')
            result=step.get('result') or {};result=result.get('structured_output') or result
            acceptance=result.get('acceptance_results') or []
            passed={str(a.get('criterion_id') or '') for a in acceptance if isinstance(a,dict) and str(a.get('status') or '').lower() in {'pass','passed'}}
            criteria={item['id'] for item in contract_items(step,'acceptance_criteria')}
            if not failed_lesson and (not criteria or not criteria<=passed):return SourceValidation(False,'acceptance_not_verified')
            step_snapshots.append({'id':step['id'],'agent_id':step.get('agent_id'),'status':step.get('status'),
                                   'scope':scope,'requirements':sorted(requirements),'criteria':sorted(criteria),'evidence':evidence_snapshots})
        if not set(refs)<=allowed:return SourceValidation(False,'evidence_reference_not_current')
        snapshot={'schema_version':SOURCE_SCHEMA,'mission_id':mission['id'],'plan_version':version,'user_id':user,'project_id':project,
                  'outcome':'failure' if failed_lesson else 'success','mission_status':mission['status'],
                  'completed_at':mission.get('completed_at'),'steps':step_snapshots,'artifacts':sorted(verified,key=lambda x:x['id']),
                  'gates':[{'id':g['id'],'type':g.get('gate_type'),'accepted':g.get('accepted'),'status':g.get('status')} for g in gates],
                  'evidence_refs':sorted(refs),'target_scope':candidate.get('target_scope'),'agent_id':candidate.get('agent_id') if candidate.get('target_scope')=='agent' else ''}
        dependencies=[{'kind':'mission','id':mission['id'],'revision':version},
                      {'kind':'plan','id':mission['id']+':v'+str(version),'revision':_digest(step_snapshots)}]
        dependencies.extend({'kind':'step','id':step['id'],'revision':_digest(step)} for step in step_snapshots)
        dependencies.extend({'kind':'artifact','id':a['id'],'revision':a['content_hash']} for a in snapshot['artifacts'])
        dependencies.extend({'kind':'evidence','id':e['id'],'revision':e['fingerprint']} for step in step_snapshots for e in step['evidence'])
        dependencies.extend({'kind':'gate','id':g['id'],'revision':_digest(g)} for g in snapshot['gates'])
        snapshot['dependency_refs']=dependencies
        snapshot['fingerprint']=_digest(snapshot)
        expected=_object(candidate.get('source_snapshot'))
        if expected.get('schema_version')==SOURCE_SCHEMA and expected.get('fingerprint')!=snapshot['fingerprint']:
            return SourceValidation(False,'source_revision_changed',snapshot)
        return SourceValidation(True,'verified',snapshot,dependencies)

    @staticmethod
    def _canonical(conn,ref):
        prefix,_,key=str(ref).partition(':')
        table,content,origin={'fact':('profile_facts','fact_value','source_ref'),
                              'project-memory':('project_context_memories','content','source_ref'),
                              'agent-memory':('agent_memories','content','source')}.get(prefix,('','',''))
        if not table:return None
        exists=conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(table,)).fetchone()
        if not exists:return None
        row=conn.execute(f'SELECT * FROM {table} WHERE id=?',(key,)).fetchone()
        if not row:return None
        value=dict(row)
        if table=='profile_facts':
            profile=conn.execute('SELECT user_id FROM user_context_profiles WHERE id=?',(value['profile_id'],)).fetchone()
            value['user_id']=str(profile['user_id']) if profile else ''
        return value,content,origin

    def filter_context_items(self,conn,items,*,user_id,project_id='',agent_id=''):
        accepted=[];reasons=[]
        for item in items:
            ref=str(item.get('source_ref') or '')
            projected=item.get('source_id') in {'source-graph-memory','source-approved-memory-vector'} or item.get('item_type')=='graph_memory'
            try:
                proof=self.admit_reference(conn,ref,user_id=user_id,project_id=project_id,
                    agent_id=agent_id,content=item.get('content'),require_reviewed=projected,
                    excerpt_limit=4000 if item.get('source_id')=='source-graph-memory' else 8000)
            except Exception as exc:
                proof=SourceValidation(False,'source_inspection_failed:'+type(exc).__name__,unavailable=True)
            if proof.valid:
                canonical=self._canonical(conn,ref)
                if canonical and projected:
                    value=canonical[0]
                    title=value.get('fact_key') if ref.startswith('fact:') else value.get('title') or value.get('memory_key')
                    item={**item,'title':str(title or ref)[:300]}
                accepted.append(item)
            else:reasons.append(proof.reason)
        return accepted,{'status':'degraded' if reasons else 'ready','blocked':len(reasons),'reasons':sorted(set(reasons))}

    def admit_reference(self,conn,ref,*,user_id='',project_id='',agent_id='',content=None,require_reviewed=False,excerpt_limit=8000):
        canonical=self._canonical(conn,ref)
        table=conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='memory_candidates'").fetchone()
        row=conn.execute('SELECT * FROM memory_candidates WHERE published_ref=? OR source_ref=?',(ref,ref)).fetchone() if table else None
        # Direct user feedback may create a new canonical revision in place;
        # its historical candidate must not impose the old source on that edit.
        origin=str(canonical[0].get(canonical[2]) or '') if canonical else ''
        if row is not None and canonical and not origin.startswith('mission:'):
            if require_reviewed:return SourceValidation(False,'candidate_reference_replaced')
            row=None
        if row is None:
            if require_reviewed or str(ref).startswith('mission:') or origin.startswith('mission:'):
                return SourceValidation(False,'published_candidate_missing')
            if canonical is None and ref.partition(':')[0] in {'fact','project-memory','agent-memory'}:
                return SourceValidation(False,'canonical_memory_missing')
            if canonical:
                value=canonical[0]
                if value.get('user_id') and str(value['user_id'])!=str(user_id):return SourceValidation(False,'retrieval_user_mismatch')
                if value.get('project_id') and str(value['project_id'])!=str(project_id):return SourceValidation(False,'retrieval_project_mismatch')
                if value.get('status')!='active':return SourceValidation(False,'canonical_retired')
                actual=str(value.get(canonical[1]) or '')
                if content is not None and str(content) not in {actual,actual[:8000]}:
                    return SourceValidation(False,'projection_content_mismatch')
            return SourceValidation(True,'not_mission_derived')
        candidate=dict(row)
        candidate_revision=_digest(candidate)
        if candidate.get('status')!='published' or candidate.get('published_ref')!=ref or not canonical:
            return SourceValidation(False,'candidate_not_published')
        if str(candidate['user_id'])!=str(user_id):return SourceValidation(False,'retrieval_user_mismatch')
        if candidate.get('project_id') and str(candidate['project_id'])!=str(project_id):return SourceValidation(False,'retrieval_project_mismatch')
        if candidate.get('target_scope')=='agent' and str(candidate.get('agent_id') or '')!=str(agent_id):
            return SourceValidation(False,'retrieval_agent_mismatch')
        value=canonical[0]
        if value.get('status')!='active':return SourceValidation(False,'canonical_retired')
        expected_prefix={'profile':'fact','project':'project-memory','agent':'agent-memory'}[candidate['target_scope']]
        if candidate['target_scope']=='profile' and candidate.get('project_id'):expected_prefix='project-memory'
        legacy_scope=bool(candidate['target_scope']=='profile' and candidate.get('project_id') and ref.startswith('fact:'))
        if (ref.partition(':')[0]!=expected_prefix and not legacy_scope) or origin!=candidate['source_ref']:
            return SourceValidation(False,'canonical_candidate_mismatch')
        metadata=_object(value.get('metadata'))
        stored_project=str(value.get('project_id',metadata.get('project_id')) or '')
        if str(value.get('user_id') or '')!=str(candidate['user_id']) or stored_project!=str(candidate.get('project_id') or ''):
            return SourceValidation(False,'canonical_scope_mismatch')
        if candidate['target_scope']=='agent' and str(value.get('agent_id') or '')!=str(candidate.get('agent_id') or ''):
            return SourceValidation(False,'canonical_scope_mismatch')
        actual=str(value.get(canonical[1]) or '')
        if actual!=str(candidate.get('content') or '') or metadata.get('candidate_id')!=candidate['id']:
            return SourceValidation(False,'canonical_review_revision_mismatch')
        if content is not None and str(content) not in {actual,actual[:excerpt_limit]}:
            return SourceValidation(False,'projection_content_mismatch')
        if legacy_scope:
            return self._withdraw_if_current(conn,ref,candidate,value,candidate_revision,
                SourceValidation(False,'legacy_profile_scope_requires_review'))
        try:
            candidate['evidence_refs']=json.loads(candidate.get('evidence_refs') or '[]')
        except (TypeError,ValueError):return SourceValidation(False,'candidate_evidence_refs_invalid')
        if not isinstance(candidate['evidence_refs'],list):return SourceValidation(False,'candidate_evidence_refs_invalid')
        candidate['source_snapshot']=_object(candidate.get('source_snapshot'))
        if candidate['source_snapshot'].get('schema_version')!=SOURCE_SCHEMA or not re.fullmatch('[0-9a-f]{64}',str(candidate['source_snapshot'].get('fingerprint') or '')):
            return SourceValidation(False,'candidate_source_pin_missing')
        proof=self.validate(candidate)
        if not proof.valid and not proof.unavailable:
            return self._withdraw_if_current(conn,ref,candidate,value,candidate_revision,proof)
        return proof

    def _withdraw_if_current(self,conn,ref,candidate,value,candidate_revision,proof):
        # Protect a newer direct user edit from a stale task-source proof.
        if not conn.in_transaction:conn.execute('BEGIN IMMEDIATE')
        latest=self._canonical(conn,ref)
        current=conn.execute('SELECT * FROM memory_candidates WHERE id=?',(candidate['id'],)).fetchone()
        if not latest or not current or _digest(latest[0])!=_digest(value) or _digest(dict(current))!=candidate_revision:
            return SourceValidation(False,'canonical_changed_during_source_check',unavailable=True)
        from services.memory_lifecycle_service import transition_canonical_memory
        transition_canonical_memory(conn,source_ref=ref,user_id=candidate['user_id'],to_state='archived',actor='memory-source-guard',
            reason_code='mission_source_invalid',metadata={'reason':proof.reason})
        return proof
