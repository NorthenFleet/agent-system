from datetime import datetime,timezone,timedelta
from services.agent_monitoring_projection import merge_configured_agents


def test_configured_roles_without_heartbeat_remain_visible_and_unknown():
    result=merge_configured_agents([], [{'agent_id':'optimus','name':'擎天柱','title':'总指挥'}])
    assert len(result)==1
    assert result[0]['status']=='unknown'
    assert result[0]['last_heartbeat'] is None
    assert result[0]['status_source']=='not_reported'


def test_real_offline_heartbeat_wins_over_configuration():
    heartbeat={'agent_id':'optimus','agent_name':'擎天柱','status':'offline','last_heartbeat':'2000-01-01T00:00:00+00:00','seconds_ago':500}
    result=merge_configured_agents([heartbeat],[{'agent_id':'optimus','name':'configured'}])
    assert len(result)==1
    assert result[0]['status']=='offline'
    assert result[0]['last_heartbeat']==heartbeat['last_heartbeat']
    assert result[0]['status_source']=='heartbeat'


def test_duplicate_configuration_and_non_agent_nodes_are_ignored():
    result=merge_configured_agents([], [{'agent_id':'one','name':'One'}, {'agent_id':'one','name':'duplicate'}, {'node_type':'team','id':'team'}])
    assert [a['agent_id'] for a in result]==['one']


def test_running_step_is_visible_without_inventing_connectivity():
    result=merge_configured_agents([], [{'agent_id':'optimus','name':'擎天柱'}],
        activities=[{'agent_id':'optimus','title':'验收任务','status':'running','step_id':'step-1','updated_at':'2026-11-08T00:00:00+00:00'}])
    assert result[0]['status']=='unknown'
    assert result[0]['execution_status']=='running'
    assert result[0]['current_task']=='验收任务'
    assert result[0]['last_heartbeat'] is None


def test_execution_activity_enforces_owner_plan_and_lease(tmp_path, monkeypatch):
    import sqlite3
    from contextlib import contextmanager
    from services.command_center_service import command_center_service
    from services.agent_monitoring_projection import execution_activities
    path=tmp_path/'activities.db'
    with sqlite3.connect(path) as db:
        db.executescript('''CREATE TABLE orchestration_missions (id TEXT, owner_user_id TEXT, status TEXT, plan_version INTEGER);
            CREATE TABLE mission_steps (id TEXT, mission_id TEXT, agent_id TEXT, title TEXT, status TEXT, plan_version INTEGER, lease_expires_at TEXT, updated_at TEXT);''')
        for name,owner,state,plan in [('alice','alice','running',1),('bob','bob','running',1),('ended','alice','completed',1)]:
            db.execute('INSERT INTO orchestration_missions VALUES (?,?,?,?)',(name,owner,state,plan))
            db.execute('INSERT INTO mission_steps VALUES (?,?,?,?,?,?,?,?)',(name,name,'optimus',name,'running',1,'2999-01-01','2026-11-08'))
        db.execute("INSERT INTO mission_steps VALUES ('stale','alice','optimus','stale','running',0,'2999-01-01','2026-11-08')")
        db.execute("INSERT INTO mission_steps VALUES ('expired','alice','optimus','expired','running',1,'2000-01-01','2026-11-08')")
    @contextmanager
    def connect():
        db=sqlite3.connect(path);db.row_factory=sqlite3.Row
        try:yield db
        finally:db.close()
    monkeypatch.setattr(command_center_service,'connect',connect)
    assert [a['step_id'] for a in execution_activities({'sub':'alice','role':'user'})]==['alice']
    assert {a['step_id'] for a in execution_activities({'sub':'admin','role':'admin'})}=={'alice','bob'}
    assert execution_activities({})==[]
