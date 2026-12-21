"""Read-only graph projection tests. Contract validation is covered by the sync tests."""
import base64
import gzip
import json
import unittest

from services import zhixing_guidance as guide
from tests.test_zhixing_graph290 import packed


EXTRA = {"contracts", "contract-rules", "case-data"}
MARKER = "仅供核对的附加数据"


def snapshot(edit=None, version="3.1.0"):
    old = packed()
    model = guide._json_block(old, "model")
    model["version"] = version
    archive = guide._json_block(old, "diagram-archive")
    data = json.loads(gzip.decompress(base64.b64decode(archive)))
    tables = data["datasets"]
    # Only the envelope matters here. These dummy blocks must never enter guidance.
    for name in EXTRA:
        tables[name] = {"test": MARKER + name}
    for domain in tables["graph-data"].values():
        domain["对象"].update(draw=[], slot=0)
    if edit:
        edit(model, data)
    payload = gzip.compress(json.dumps(data, ensure_ascii=False).encode(), mtime=0)
    blocks = {"model": model, "diagram-archive": base64.b64encode(payload).decode()}
    return "".join(f'<script id="{key}" type="application/json">{json.dumps(value)}</script>'
                   for key, value in blocks.items()).encode()


class Graph310(unittest.TestCase):
    def test_additional_tables_survive_projection_but_are_not_task_content(self):
        html = snapshot()
        catalog, _, _, _, tables = guide._projection(html)
        self.assertEqual("3.1.0", catalog["version"])
        self.assertEqual(guide._sha(html), catalog["sha256"])
        self.assertEqual(guide.PACKED_BLOCKS | EXTRA, set(tables))
        self.assertEqual(guide._reviewed_data(guide.project_definitions(packed())),
                         guide._reviewed_data(catalog))
        for key in EXTRA:
            self.assertEqual({"test": MARKER+key}, tables[key])
        for mode in guide.MODES:
            ctx = guide.bind_guidance({}, "demo", mode, {**catalog, "status": "live"})
            self.assertEqual("live", ctx["zhixing"]["status"])
            self.assertNotIn(MARKER, ctx["zhixing"]["content"])

    def test_block_signature_is_exact(self):
        for key in guide.PACKED_BLOCKS | EXTRA:
            with self.subTest(missing=key), self.assertRaises(ValueError):
                guide.project_definitions(snapshot(lambda _, data: data["datasets"].pop(key)))
            with self.subTest(duplicate=key), self.assertRaises(ValueError):
                guide.project_definitions(snapshot()+f'<script id="{key}" type="application/json">{{}}</script>'.encode())
        for key in EXTRA:
            for bad in (None, {}, [], "arbitrary"):
                with self.subTest(key=key, bad=bad), self.assertRaises(ValueError):
                    guide.project_definitions(snapshot(lambda _, data: data["datasets"].update({key:bad})))
        with self.assertRaises(ValueError):
            guide.project_definitions(snapshot(lambda _, data: data["datasets"].update(unreviewed={})))

    def test_version_and_policy_must_match(self):
        for version in ("2.9.0", "3.0.0", "3.1.2", "3.2.1", "3.10.0", "4.0.0"):
            with self.subTest(version=version), self.assertRaises(ValueError):
                guide.project_definitions(snapshot(version=version))
        with self.assertRaises(ValueError):
            guide.project_definitions(snapshot(lambda model, _: model.update(approval_policy="execute")))

    def test_311_retains_all_contract_and_policy_checks(self):
        page = snapshot(lambda _, d: d["datasets"]["case-data"].update(example="x"*(257*1024)), "3.1.1")
        self.assertEqual(guide.project_definitions(page)["version"], "3.1.1")
        with self.assertRaises(ValueError):
            guide.project_definitions(snapshot(lambda _, d: d.update(css="x"*(320*1024)), "3.1.1"))
        for key in EXTRA:
            with self.assertRaises(ValueError):
                guide.project_definitions(snapshot(lambda _, d: d["datasets"].pop(key), "3.1.1"))
        with self.assertRaises(ValueError):
            guide.project_definitions(snapshot(lambda model, _: model.update(approval_policy="execute"), "3.1.1"))

    def test_320_examples_are_not_task_guidance(self):
        page = snapshot(lambda _, d: d["datasets"]["case-data"].update(example="x"*(280*1024)), "3.2.0")
        catalog = guide.project_definitions(page)
        self.assertEqual(catalog["version"], "3.2.0")
        self.assertEqual(guide._reviewed_data(catalog), guide._reviewed_data(guide.project_definitions(snapshot())))
        with self.assertRaises(ValueError):
            guide.project_definitions(snapshot(lambda _, d: d["datasets"].update(unapproved={}),"3.2.0"))

    def test_overview_layout_must_reference_valid_relations(self):
        for bad in ({"slot": True}, {"slot": -1}, {"slot": 9}, {"draw": "对象"},
                    {"draw": ["未声明关系"]}, {"draw": [["对象"]]}, {"other": 1}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                guide.project_definitions(snapshot(
                    lambda _, data: data["datasets"]["graph-data"]["project"]["对象"].update(bad)))
        def hidden_edge(_, data):
            data["datasets"]["graph-data"]["project"]["对象"]["relations"] = [["关联", "对象"]]
        result = guide._projection(snapshot(hidden_edge))
        self.assertEqual([["关联", "对象"]], result[4]["graph-data"]["project"]["对象"]["relations"])

    def test_bounded_archive_and_existing_references_still_enforced(self):
        for edit in (lambda _, data: data.update(css="a" * (256 * 1024)),
                     lambda _, data: data["diagrams"]["software"]["shared"]["steps"].pop(),
                     lambda _, data: data["diagrams"]["software"]["origins"].update(item="person.missing")):
            with self.assertRaises(ValueError):
                guide.project_definitions(snapshot(edit))
