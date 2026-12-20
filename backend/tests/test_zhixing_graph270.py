"""Exercise the portable 2.6 cards, 2.7 diagrams and 2.8 overview without contacting 9116."""
import base64
import gzip
import json
import sqlite3
import unittest
from pathlib import Path
from unittest.mock import patch

from services import zhixing_guidance as guide
from services import zhixing_sync as sync


DEMO = "隔离示例不可用于指导"
NAMES = {"person": "人", "software": "程序", "project": "项目", "planning": "筹划", "tactics": "战术"}


def diagram(domain):
    return {
        "staticGuide": DEMO, "dynamicGuide": DEMO, "outcomes": {}, "focus": {}, "feedback": DEMO,
        "nodes": [
            ["item", "对象", 0, 0, "project", "semantic", DEMO, "按标识区分对象"],
            ["check", "核验条件", 1, 1, "tactics", "governance", DEMO,
             "仅供审核的要点", domain+"需核对版本。", "对象标识、版本"],
        ],
        "links": [["check", "检查", "item", "逐项核对"]],
        "steps": [[step, step, DEMO, "item check", domain+"-"+step+"。", DEMO]
                  for step in sorted(guide.STEP_IDS)],
        "routes": [["rule", "进入", "policy"], ["policy", "允许", "action"]],
    }


def page(version="2.7.0", *, edit=None, raw=None, legacy=False):
    model = {
        "name": "知行图谱", "version": version,
        "approval_policy": "No new execution authority; portable view excludes private data.",
        "governance": ["身份不授予权限。"],
        "families": [dict(id=k, title=v, question="如何核对？", focus="范围", boundary="独立授权。")
                     for k, v in NAMES.items()],
    }
    blocks = {"model": model, "graph-data": {k: {"对象": {"definition": "对象定义",
                "attributes": ["名称"], "relations": []}} for k in NAMES}, "trace-fixture": [DEMO]}
    if legacy:
        blocks["domain-data"] = {k: [["对象", "定义", "字段", "关系", "动作", "旧约束", "旧权限", DEMO]]
                                 for k in NAMES}
    else:
        payload = {"css": DEMO, "diagrams": {k: diagram(k) for k in NAMES}}
        if version == "2.8.0":
            payload["overview"] = {"steps": [DEMO], "routes": [], "returns": {}}
        if edit:
            edit(payload)
        if raw is None:
            raw = gzip.compress(json.dumps(payload, ensure_ascii=False).encode(), mtime=0)
        blocks["diagram-archive"] = base64.b64encode(raw).decode()
    return "".join(f'<script id="{k}" type="application/json">{json.dumps(v,ensure_ascii=False)}</script>'
                   for k,v in blocks.items()).encode()


def serve(data):
    model = guide._json_block(data, "model")
    health = dict(site="zhixing-graph", readonly=True, version=model["version"], sha256=guide._sha(data))

    def read(path, limit):
        result = {"/health": json.dumps(health).encode(), "/": data}[path]
        assert len(result) <= limit
        return result
    return patch.object(guide, "_read", read)


class Graph270(unittest.TestCase):
    def test_old_card_and_new_diagrams(self):
        with serve(page("2.6.1", legacy=True)):
            old, prior = sync._source()
        with serve(page()):
            new, guards = sync._source()
        changes = sync.compare(old, new, prior, guards)
        self.assertTrue(any(c["before"] == "旧权限" and c["category"] == "permission" for c in changes))
        self.assertTrue(any("project-policy" in c["after"] for c in changes))
        self.assertNotIn(DEMO, json.dumps(changes, ensure_ascii=False))
        self.assertFalse(any(c["path"].startswith("领域 ·") for c in changes))

    def test_new_overview_illustration_does_not_change_guidance(self):
        with serve(page()):
            old, prior = sync._source()
        with serve(page("2.8.0")):
            new, guards = sync._source()
        self.assertEqual(prior, guards)
        self.assertEqual(guide._reviewed_data(new), guide._reviewed_data(old))
        self.assertEqual(["info"], [c["category"] for c in sync.compare(old, new, prior, guards)])
        self.assertIn("版本回退", [c["path"] for c in sync.compare(new, old, guards, prior)])

    def test_scoped_rule_delivery_and_three_confirmed_rules(self):
        with serve(page("2.8.0")):
            catalog, _ = sync._source()
        rules = {"revision": 4, "items": [{"content": f"已确认{i}"+"核对"*24} for i in range(3)]}
        for mode in guide.MODES:
            for focus in [None, *NAMES]:
                binding = guide.bind_guidance({"zhixing_focus": focus}, "p", mode,
                    {**catalog, "status": "live"}, rules=rules)["zhixing"]
                content = binding["content"]
                self.assertEqual("live", binding["status"])
                self.assertLessEqual(len(content), 1900)
                self.assertNotIn(DEMO, content)
                self.assertNotIn("仅供审核", content)
                self.assertEqual("person" in binding["domains"], "本人决定是否确认、纠正或删除" in content)
                for domain in binding["domains"]:
                    self.assertIn(domain+"需核对版本", content)
                    for step in ("rule", "policy", "evidence", "verify", "write"):
                        self.assertIn(domain+"-"+step, content)
                self.assertTrue(all(r["content"] in content for r in rules["items"]))

    def test_invalid_compressed_or_ambiguous_source(self):
        raw = gzip.compress(b'{"diagrams":{}, "diagrams":{}}')
        for invalid in [raw, raw[:-1], raw+raw, b"invalid", gzip.compress(b"x"*262145)]:
            with self.assertRaises(ValueError):
                guide.project_definitions(page(raw=invalid))
        for block in ("diagram-archive", "domain-data"):
            with self.assertRaises(ValueError):
                guide.project_definitions(page()+f'<script id="{block}" type="application/json">[]</script>'.encode())

    def test_unknown_or_missing_scope(self):
        for edit in (lambda p: p.pop("diagrams"), lambda p: p.update(new_rules=[]),
                     lambda p: p["diagrams"].pop("person"),
                     lambda p: p["diagrams"]["person"]["nodes"].pop(),
                     lambda p: p["diagrams"]["person"]["steps"].pop(),
                     lambda p: p["diagrams"]["person"]["steps"].append(p["diagrams"]["person"]["steps"][0]),
                     lambda p: p["diagrams"]["project"]["nodes"][1].append("extra")):
            with self.assertRaises(ValueError):
                guide.project_definitions(page(edit=edit))

    def test_changed_relationships_group_only_the_affected_lines(self):
        def edit(payload):
            payload["diagrams"]["person"]["links"][0][3] = "核对原件"
        with serve(page()):
            old, prior = sync._source()
        with serve(page(edit=edit)):
            new, guards = sync._source()
        changes = sync.compare(old, new, prior, guards)
        self.assertEqual(1, len(changes))
        self.assertIn("逐项核对", changes[0]["before"])
        self.assertIn("核对原件", changes[0]["after"])

    def test_pending_until_owner_review_and_fail_closed(self):
        uri = f"file:graph270-{id(self)}?mode=memory&cache=shared"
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
            with serve(page("2.8.0")):
                self.assertEqual("pending", sync.reconcile())
                first = sync.view()
                self.assertTrue(first["token"])
                self.assertEqual("pending", sync.reconcile())
                self.assertEqual(first["token"], sync.view()["token"])
                self.assertEqual("2.6.1", sync.execution_catalog()["version"])
                self.assertFalse(first["history"])
            with serve(page(raw=b"broken")):
                self.assertEqual("unavailable", sync.reconcile())
                self.assertEqual("2.6.1", sync.execution_catalog()["version"])
                self.assertFalse(sync.view()["token"])
