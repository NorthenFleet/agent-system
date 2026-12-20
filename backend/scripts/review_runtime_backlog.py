"""Classify private read-only snapshots. This CLI has no mutation mode."""
import argparse
from collections import Counter
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from services.system_runtime_snapshot import record_version
from scripts.system_runtime_snapshot import write_private_report, read_private_report


def classify_backlog(snapshot):
    if snapshot.get('format') != 'system-runtime-snapshot-v1':
        raise ValueError('runtime snapshot v1 required')
    results = []
    for original in snapshot.get('backlog', []):
        row = {k:original.get(k) for k in ('object_type','object_id','owner_user_id','project_id',
            'observed_state','observed_version','observed_at','evidence_refs')}
        facts = original.get('facts', {})
        owner = row['owner_user_id']
        row.update(reason_code='operator_review_required', next_actor='operator',
                   proposed_action='inspect_authority_records', requires_decision=True,
                   automatic_action=False)
        consistent = (facts.get('id') == row['object_id'] and
            facts.get('owner_user_id') == row['owner_user_id'] and
            facts.get('project_id') == row['project_id'] and
            facts.get('status', facts.get('stage')) == row['observed_state'])
        if record_version(facts) != row['observed_version'] or not consistent:
            row['reason_code'] = 'snapshot_integrity_invalid'
        elif not owner or not row['project_id']:
            row['reason_code'] = 'scope_requires_review'
        elif row['object_type'] == 'compensation':
            row.update(reason_code='effect_requires_review', proposed_action='review_effects_and_authorization')
        elif row['object_type'] == 'knowledge_job':
            if row['observed_state'] == 'awaiting_review' and facts.get('binding_verified'):
                row.update(reason_code='content_review_required', next_actor='user:'+str(owner),
                           proposed_action='review_fixed_candidate')
            elif row['observed_state'] == 'awaiting_review':
                row.update(reason_code='binding_unverified', proposed_action='inspect_job_change_workrun_links')
            else:
                row.update(reason_code='ingest_requires_review', proposed_action='inspect_ingest_state')
        elif row['object_type'] == 'mission':
            if row['observed_state'] == 'waiting_feedback':
                row.update(reason_code='user_feedback_required', next_actor='user:'+str(owner),
                           proposed_action='provide_feedback_or_keep_blocked')
            elif row['observed_state'] in ('planning','running','queued'):
                row.update(reason_code='execution_observation_required', next_actor='runtime',
                           proposed_action='observe_current_execution', requires_decision=False)
            elif row['observed_state'] in ('waiting_approval','awaiting_approval'):
                row.update(reason_code='plan_approval_required', next_actor='user:'+str(owner),
                           proposed_action='review_current_plan')
        results.append(row)
    return results


def compare_versions(previous, current):
    old = {(r['object_type'], r['object_id']):r['observed_version'] for r in previous}
    new = {(r['object_type'], r['object_id']):r['observed_version'] for r in current}
    rows = []
    for kind, identity in sorted(old.keys() | new.keys()):
        key = (kind, identity)
        change = ('new' if key not in old else 'no_longer_in_snapshot' if key not in new else
                  'unchanged' if old[key] == new[key] else 'changed_recheck_required')
        rows.append({'object_type':kind,'object_id':identity,'change':change})
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--snapshot', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--previous', type=Path)
    args = parser.parse_args()
    snapshot = read_private_report(args.snapshot)
    items = classify_backlog(snapshot)
    report = {'format':'system-runtime-backlog-v1', 'captured_at':datetime.now(timezone.utc).isoformat(),
        'source_captured_at':snapshot['captured_at'], 'source_data_health':snapshot['data_health'],
        'automatic_actions_performed':0, 'count':len(items),
        'by_reason':dict(Counter(r['reason_code'] for r in items)), 'items':items,
        'inventory_complete': all(h == 'ok' for h in snapshot['data_health'].values()) and
            not any('truncated' in limit for value in snapshot['stores'].values() for limit in value.get('limitations', [])),
        'limitations':['reports do not approve actions; recheck live authority before acting',
                       'leaving a snapshot is not proof of successful completion']}
    if args.previous:
        previous = read_private_report(args.previous)
        if previous.get('format') != report['format']: parser.error('previous backlog report v1 required')
        report['comparison'] = compare_versions(previous['items'], items)
    write_private_report(args.output, report)
    print(json.dumps({k:report[k] for k in ('format','count','by_reason','inventory_complete','automatic_actions_performed')}))
    return 0 if report['inventory_complete'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
