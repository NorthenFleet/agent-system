"""Run with python -m unittest discover -s tests -p test_project_delivery.py."""
from contextlib import nullcontext
from datetime import date, datetime
import json
import sqlite3
import unittest
from unittest.mock import patch

from services import project_delivery as svc


class DeliveryTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 21, 9, tzinfo=svc.BJ)
        clock = patch.object(svc, "_today", return_value=self.now)
        clock.start()
        self.addCleanup(clock.stop)
        self.db = db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        source = patch.object(svc, "_mission_connection", side_effect=lambda: nullcontext(db))
        source.start()
        self.addCleanup(source.stop)
        db.executescript("""
        CREATE TABLE projects(id TEXT PRIMARY KEY,updated_at TEXT);
        CREATE TABLE project_tasks(id TEXT PRIMARY KEY,project_id TEXT,title TEXT,status TEXT,
              created_at TEXT,updated_at TEXT,context TEXT,dependencies TEXT);
        CREATE TABLE orchestration_missions(id TEXT PRIMARY KEY,owner_user_id TEXT,project_id TEXT,
              title TEXT,status TEXT,plan_version INTEGER,current_step_id TEXT,updated_at TEXT,context_json TEXT);
        CREATE TABLE mission_steps(id TEXT,mission_id TEXT,title TEXT,agent_id TEXT,plan_version INTEGER);
        INSERT INTO projects VALUES('p',''),('q','');
        INSERT INTO orchestration_missions VALUES ('mine','u','p','same','active',1,'s','','{}'),
            ('other','v','p','same','active',2,NULL,'','{}'),
            ('foreign','u','q','same','done',1,NULL,'','{}');
        INSERT INTO mission_steps VALUES('s','mine','step','executor',1);
        """)
        self.task("a")
        self.task("b")
        self.task("c", project="q")
        svc.ensure_schema(db)

    def task(self, key, project="p", status="todo", created="2026-12-10", **ctx):
        self.db.execute("INSERT OR REPLACE INTO project_tasks VALUES (?,?,?,?,?,?,?,?)",
                        (key, project, "same", status, created, "", json.dumps(ctx), "[]"))

    def report(self, actor="u", week="2026-12-21"):
        return svc.report(self.db, "p", actor, date.fromisoformat(week))

    def edit(self, task_id, **data):
        return svc.update_task(self.db, "p", task_id, "u", data)

    def test_links_restrict_owner_and_project_and_preserve_versions(self):
        self.assertEqual([m["mission_id"] for m in self.report()["missions"]], ["mine"])
        self.assertFalse(self.report()["tasks"]["a"]["missions"])
        self.edit("a", owner="人", mission_ids=["mine"])
        a = self.report()["tasks"]["a"]
        self.assertEqual((a["owner"], a["missions"][0]["agent"]), ("人", "executor"))
        self.assertEqual(a["missions"][0]["plan_version"], 1)
        self.assertFalse(self.report("v")["tasks"]["a"]["missions"])
        for mid in ("other", "foreign", "missing"):
            with self.assertRaises(svc.DeliveryError):
                self.edit("a", mission_ids=[mid])
        with self.assertRaises(svc.DeliveryError):
            self.edit("b", mission_ids=["mine"])
        self.assertEqual(svc.summary(self.db, "u")["tasks"][0]["mission_ids"], ["mine"])
        self.edit("a", mission_ids=[])
        self.assertFalse(self.report()["tasks"]["a"]["missions"])

    def test_runtime_repository_takes_priority_over_legacy_mirror(self):
        live = sqlite3.connect(":memory:")
        self.addCleanup(live.close)
        live.row_factory = sqlite3.Row
        self.db.commit()
        self.db.backup(live)
        live.execute("UPDATE orchestration_missions SET title='live' WHERE id='mine'")
        with patch.object(svc, "_mission_connection", side_effect=lambda: nullcontext(live)):
            self.assertEqual(self.report()["missions"][0]["title"], "live")

    def test_direct_metadata_mapping_requires_consistency(self):
        self.db.execute("UPDATE orchestration_missions SET context_json=? WHERE id='mine'",
                        ('{"metadata":{"project_task_id":"a"}}',))
        self.assertEqual(self.report()["tasks"]["a"]["missions"][0]["mission_id"], "mine")
        self.task("b", mission_id="mine")
        self.assertFalse(self.report()["tasks"]["b"]["missions"])
        self.assertFalse(self.report()["tasks"]["a"]["missions"])

    def test_baseline_revisions_followup_and_dependency_propagation(self):
        self.task("a", goal="preserve", planned_start_on="2026-12-21", planned_end_on="2026-12-22")
        self.edit("a", start_on="2026-12-21", end_on="2026-12-24", reason="补录样本",
                  next="复核", next_follow_up_on="2026-12-23")
        self.edit("b", start_on="2026-12-23", end_on="2026-12-24", depends_on=["a"])
        a, b = self.report()["tasks"].values()
        self.assertEqual(a["baseline_end_on"], "2026-12-22")
        self.assertEqual(a["revisions"][0]["reason"], "补录样本")
        self.assertEqual(a["next_follow_up_on"], "2026-12-23")
        self.assertEqual(a["affects"], ["b"])
        self.assertEqual(b["forecast_end_on"], "2026-12-26")
        self.assertEqual(b["delay_days"], 2)
        self.assertEqual(svc._tasks(self.db, "p")["a"]["ctx"]["goal"], "preserve")
        for bad in [["b"], ["a"], ["c"], ["missing"]]:
            with self.assertRaises(svc.DeliveryError):
                self.edit("a", depends_on=bad)
        with self.assertRaises(svc.DeliveryError):
            self.edit("c", next="wrong")
        with self.assertRaises(svc.DeliveryError):
            self.edit("a", start_on="2026-02-30", end_on="2026-12-25")

    def test_unknown_dependency_and_legacy_cycle_do_not_invent_dates(self):
        self.edit("b", start_on="2026-12-22", end_on="2026-12-25", depends_on=["a"])
        self.assertFalse(self.report()["tasks"]["b"]["forecast_end_on"])
        self.db.execute("""UPDATE project_tasks SET dependencies='["b"]' WHERE id='a'""")
        self.assertIn("循环", self.report()["tasks"]["b"]["forecast_reason"])

    def test_week_and_revisions_and_missing_data(self):
        self.task("a", planned_end_on="2026-12-23", plan_version=2)
        self.task("b", deadline="2026-12-25")
        self.task("d", status="done")
        self.task("e", created="2026-12-20T16:00:00Z", deadline="2026-12-23")
        self.task("f", status="accepted", accepted_on="2026-12-21", acceptance_evidence="R-1")
        svc.capture_week(self.db, datetime(2026, 12, 22, tzinfo=svc.BJ))
        self.assertIsNone(self.report()["weekly"]["rate"])
        svc.capture_week(self.db, self.now)
        self.task("a", status="accepted", plan_version=2, acceptance_plan_version=1,
                  acceptance_evidence="wrong", accepted_on="2026-12-22")
        self.task("b", status="accepted", acceptance_evidence="ok", accepted_on="2026-12-21")
        self.task("e", status="accepted", created="2026-12-20T16:00:00Z",
                  acceptance_evidence="ok extra", accepted_on="2026-12-21")
        svc.capture_week(self.db, self.now)
        w = self.report()["weekly"]
        self.assertEqual(w["planned"], ["a", "b"])
        self.assertEqual(w["planned_accepted"], ["b"])
        self.assertEqual(w["added"], ["e"])
        self.assertEqual(w["carryover"], ["f"])
        self.assertEqual(w["missing_evidence"], ["a", "d"])
        self.assertEqual(w["rate"], 50)
        self.assertEqual(w["baseline_kind"], "late")
        self.assertIsNone(self.report(week="2026-12-14")["weekly"]["rate"])
        with self.assertRaises(svc.DeliveryError):
            svc.monday("2026-12-22")

    def test_review_is_audited_and_not_task_acceptance(self):
        item = dict(task_id="a", issue="数据缺失", action="补样本", owner="张", reviewer="李", due_on="2026-12-27")
        aid = svc.create_action(self.db, "p", "u", item)["id"]
        for project, evidence in [("q", "wrong"), ("p", "  ")]:
            with self.assertRaises(svc.DeliveryError):
                svc.verify_action(self.db, project, aid, "u", True, evidence)
        svc.verify_action(self.db, "p", aid, "u", False, "case-1 failed")
        self.assertEqual(svc.summary(self.db, "u")["open_actions"]["p"], 1)
        self.assertEqual(self.report(week="2026-12-28")["actions"][0]["status"], "failed")
        svc.verify_action(self.db, "p", aid, "u", True, "case-1 passed")
        self.assertEqual(len(self.report()["actions"][0]["reviews"]), 2)
        self.assertFalse(self.report()["tasks"]["a"]["actual_on"])
        self.assertEqual(svc.summary(self.db, "u")["open_actions"]["p"], 0)
        with self.assertRaises(svc.DeliveryError):
            svc.verify_action(self.db, "p", aid, "u", True, "duplicate")
