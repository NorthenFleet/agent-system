from copy import deepcopy
import importlib
from services.system_runtime_snapshot import record_version


def item(kind, state, **facts):
    facts = {'id':'one', 'status':state, 'owner_user_id':'1', 'project_id':'p', **facts}
    return {'object_type':kind,'object_id':'one','owner_user_id':'1','project_id':'p',
            'observed_state':state,'observed_version':record_version(facts),
            'facts':facts,'evidence_refs':[]}


def classify(rows):
    return importlib.import_module('scripts.review_runtime_backlog').classify_backlog(
        {'format':'system-runtime-snapshot-v1','backlog':rows})


def test_unknown_effects_remain_blocked():
    row = classify([item('compensation','pending_approval',effect_id='e')])[0]
    assert row['reason_code'] == 'effect_requires_review'
    assert row['requires_decision'] is True and row['automatic_action'] is False
    assert 'retry' not in row['proposed_action']


def test_history_is_not_auto_cancelled():
    row = classify([item('mission','waiting_feedback',updated_at='2020-01-01')])[0]
    assert row['next_actor'] == 'user:1'
    assert row['proposed_action'] == 'provide_feedback_or_keep_blocked'
    assert row['automatic_action'] is False


def test_changed_version_requires_recheck():
    old = classify([item('mission','waiting_feedback',plan_version=1)])[0]
    new = classify([item('mission','waiting_feedback',plan_version=2)])[0]
    compare = importlib.import_module('scripts.review_runtime_backlog').compare_versions
    assert compare([old],[new]) == [{'object_type':'mission','object_id':'one','change':'changed_recheck_required'}]


def test_wrong_work_run_binding_is_not_a_repair_candidate():
    row = classify([item('knowledge_job','awaiting_review',binding_verified=False)])[0]
    assert row['reason_code'] == 'binding_unverified'
    assert row['next_actor'] == 'operator'


def test_tampered_observed_facts_fail_closed():
    record = item('mission','waiting_feedback')
    record['facts']['project_id'] = 'other'
    row = classify([record])[0]
    assert row['reason_code'] == 'snapshot_integrity_invalid'
    assert row['automatic_action'] is False


def test_pending_candidate_requires_content_decision_even_with_valid_binding():
    row = classify([item('knowledge_job','awaiting_review',binding_verified=True)])[0]
    assert row['reason_code'] == 'content_review_required'
    assert row['next_actor'] == 'user:1' and row['requires_decision']


def test_tampered_scope_summary_is_not_trusted():
    record = item('mission','waiting_feedback')
    record['owner_user_id'] = 'other'
    row = classify([record])[0]
    assert row['reason_code'] == 'snapshot_integrity_invalid'
