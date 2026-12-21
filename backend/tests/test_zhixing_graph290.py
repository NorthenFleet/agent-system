"""Local packed graph fixtures. No active graph, user records or network requests."""
import base64
import copy
import gzip
import json
import sqlite3
import unittest
from pathlib import Path
from unittest.mock import patch

from services import zhixing_guidance as guide
from services import zhixing_sync as sync
from tests.test_zhixing_graph270 import DEMO, NAMES, diagram, page, serve


def packed(edit=None):
    model = guide._json_block(page("2.8.0"), "model")
    model["version"] = "2.9.0"
    for item in model["families"]:
        item["objects"] = "对象"
    concepts = ("ObjectType", "Object", "Property", "LinkType", "Constraint", "Rule",
                "Evidence", "Event", "ActionType", "Policy", "Migration", "View", "State")
    tables = {
        "architecture": [dict(id=k, name=k, question="目标", text="结构", scope="范围", path=k, action="进入")
                         for k in ("record", "ontology", "agent")],
        "facet-data": [dict(id=k, title=k, fields="字段", definition="定义", example="要点", group="semantic")
                       for k in concepts],
        "graph-data": {k: {"对象": dict(id="item", definition="定义", attributes=["版本"], relations=[])}
                       for k in NAMES},
        "trace-fixture": {"memo": DEMO},
        "candidate-proof": {"notes": DEMO},
    }
    diagrams = {k: diagram(k) for k in NAMES}
    for data in diagrams.values():
        flow = {k: copy.deepcopy(data[k]) for k in guide.WORKFLOW_FIELDS}
        for step in flow["steps"]:
            step[4] = "跨域" + step[4]
        data.update(concepts={"item": "ObjectType", "check": "Rule"}, origins={},
                    shared=flow, samples={"item": DEMO})
    diagrams["software"]["origins"]["item"] = "project.item"
    payload = dict(css=DEMO, overview={"steps": [DEMO]}, markup="<script>"+DEMO+"</script>",
                   diagrams=diagrams, datasets=tables)
    if edit:
        edit(payload)
    packed_data = gzip.compress(json.dumps(payload, ensure_ascii=False).encode(), mtime=0)
    values = {"model": model, "diagram-archive": base64.b64encode(packed_data).decode()}
    return "".join(f'<script id="{k}" type="application/json">{json.dumps(v, ensure_ascii=False)}</script>'
                   for k,v in values.items()).encode()


class Graph290(unittest.TestCase):
    def test_projected_rules_and_four_confirmed_items(self):
        with serve(packed()):
            catalog, guards = sync._source()
        self.assertNotIn(DEMO, json.dumps([catalog, guards], ensure_ascii=False))
        self.assertIn("software-rule。", guards.values())
        rules = {"revision": 5, "items": [{"content": f"规则{i}" + "字"*37} for i in range(4)]}
        for mode in guide.MODES:
            for focus in [None, *NAMES]:
                binding = guide.bind_guidance({"zhixing_focus": focus}, "p", mode,
                    {**catalog, "status": "live"}, rules=rules)["zhixing"]
                self.assertEqual("live", binding["status"])
                text = binding["content"]
                self.assertLessEqual(len(text), 1900)
                self.assertNotIn(DEMO, text)
                for rule in rules["items"]:
                    self.assertIn(rule["content"], text)
                for domain in binding["domains"]:
                    for step in ("rule","policy","evidence","verify","write"):
                        self.assertIn("跨域"+domain+"-"+step, text)
                    for step in ("policy", "verify"):
                        self.assertIn("。"+domain+"-"+step, text)
                self.assertEqual("person" in binding["domains"], "本人决定是否确认、纠正或删除" in text)

    def test_ambiguous_or_incomplete_tables_never_accepted(self):
        for edit in (lambda p: p.update(unknown={}),
                     lambda p: p["datasets"].update(unknown={}),
                     lambda p: p["datasets"].pop("facet-data"),
                     lambda p: p["datasets"]["facet-data"].pop(),
                     lambda p: p["datasets"]["graph-data"]["person"]["对象"].update(id="wrong"),
                     lambda p: p["datasets"]["architecture"][0].update(id="ontology"),
                     lambda p: p["datasets"]["graph-data"]["person"]["对象"].update(relations=[["来自","不存在"]])):
            with self.assertRaises(ValueError):
                guide.project_definitions(packed(edit))
        for key in guide.PACKED_BLOCKS:
            with self.assertRaises(ValueError):
                guide.project_definitions(packed()+f'<script id="{key}" type="application/json">[]</script>'.encode())
        with self.assertRaises(ValueError):
            guide.project_definitions(page("2.9.0"))

    def test_both_flows_and_references_must_resolve(self):
        for edit in (lambda p: p.pop("shared"),
                     lambda p: p["concepts"].update(check="unknown"),
                     lambda p: p["origins"].update(item="project.absent"),
                     lambda p: p["samples"].update(unbound="sample"),
                     lambda p: p["steps"].pop(),
                     lambda p: p["shared"]["steps"].pop(),
                     lambda p: p["shared"]["focus"].update(item="absent"),
                     lambda p: p["shared"]["routes"].append(["rule","检查","absent"])):
            with self.assertRaises(ValueError):
                guide.project_definitions(packed(lambda a: edit(a["diagrams"]["software"])))

    def test_rule_and_supplement_changes_are_reviewed_but_examples_are_not_rules(self):
        with serve(packed()):
            before, guards = sync._source()
        for edit, marker in (
            (lambda a: a["datasets"]["architecture"][1].update(scope="审批范围变化"), "审批范围变化"),
            (lambda a: a["diagrams"]["person"]["concepts"].update(check="Policy"), "Policy"),
            (lambda a: a["diagrams"]["software"]["origins"].update(item="person.item"), "人 · 对象"),
            (lambda a: a["diagrams"]["planning"]["steps"][0].__setitem__(4, "独立定义变化"), "独立定义变化"),
        ):
            with serve(packed(edit)):
                after, extras = sync._source()
            changes = sync.compare(before, after, guards, extras)
            self.assertTrue(any(c["category"] != "info" and marker in c["after"] for c in changes))
        with serve(packed(lambda a: a["diagrams"]["project"]["samples"].update(item="另一个样例"))):
            after, extras = sync._source()
        self.assertEqual(["info"], [c["category"] for c in sync.compare(before, after, guards, extras)])

    def test_pending_owner_review_never_replaces_last_approved_catalog(self):
        uri = f"file:graph290-{id(self)}?mode=memory&cache=shared"
        def connect(write=False):
            db = sqlite3.connect(uri, uri=True)
            db.row_factory = sqlite3.Row
            return db
        self.addCleanup(connect().close)
        with serve(page("2.6.1", legacy=True)):
            old, prior = sync._source()
        seed = dict(catalog=old, guards=prior, guards_checksum=guide._fingerprint(prior))
        with patch.object(sync, "_open", connect), patch.object(sync, "_seed", return_value=seed), \
             patch.object(sync, "_store", return_value=Path(__file__)):
            with serve(packed()):
                self.assertEqual("pending", sync.reconcile())
                first = sync.view()
                self.assertEqual("2.9.0", first["latest"]["version"])
                self.assertTrue(first["token"])
                self.assertFalse(first["history"])
                self.assertEqual("2.6.1", sync.execution_catalog()["version"])
            with serve(packed(lambda a: a["diagrams"]["person"]["shared"]["steps"].pop())):
                self.assertEqual("unavailable", sync.reconcile())
                self.assertFalse(sync.view()["token"])
                self.assertEqual("2.6.1", sync.execution_catalog()["version"])
