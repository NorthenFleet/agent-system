"""Private video queries against synthetic manifests and an in-memory rule store."""
from datetime import datetime, timezone
from io import BytesIO
import json
from pathlib import Path
import sqlite3
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from services import zhixing_impact as impact
from services import zhixing_receipts as receipts
from services import zhixing_rules as rules
from services import zhixing_video_archive as archive
from services import zhixing_video_library as library


class VideoLibrary(unittest.TestCase):
    def setUp(self):
        self.path = Path("private") / "receipts.sqlite3"
        self.root = self.path.parent / "video-archive"
        self.projects = {"p1":"现在的名称", "p2":"第二项目"}
        self.files, self.dirs = {}, {self.path.parent,self.root}
        self.symlinks, self.public = set(), set()
        # Simulate Unix file ownership on all test platforms. Exercise the production
        # folder, manifest, permission and report digest checks without writing to disk.
        def stub(target, name, fn, **kwargs):
            p = patch.object(target,name,fn,**kwargs)
            self.addCleanup(p.stop)
            p.start()
        stub(archive.os,"geteuid",lambda: 1234,create=True)
        stub(Path,"stat",lambda p: SimpleNamespace(st_mode=0o644 if p in self.public else 0o600,st_uid=1234))
        stub(Path,"is_symlink",lambda p: p in self.symlinks)
        stub(Path,"is_dir",lambda p: p in self.dirs)
        stub(Path,"is_file",lambda p: p in self.files)
        stub(Path,"exists",lambda p: p in self.dirs or p in self.files)
        stub(Path,"iterdir",lambda p: iter(sorted(d for d in self.dirs if d.parent==p)))
        stub(Path,"read_bytes",lambda p: self.files[p])
        def read(p, mode):
            self.assertEqual("rb",mode)
            return BytesIO(self.files[p])
        stub(Path,"open",read)
        uri = f"file:lib-{id(self)}?mode=memory&cache=shared"
        self.db = sqlite3.connect(uri,uri=True)
        self.addCleanup(self.db.close)
        self.db.executescript(receipts.SCHEMA+rules.SCHEMA)
        self.now = datetime.now(timezone.utc).isoformat()
        self.db.execute("INSERT INTO sync_state VALUES(1,?)",(self.now,))
        self.db.commit()
        def reader(path, *, write=False):
            self.assertFalse(write)
            self.assertEqual(self.path,path)
            db = sqlite3.connect(uri,uri=True)
            db.row_factory=sqlite3.Row
            db.execute("PRAGMA query_only=ON")
            return db
        stub(rules,"_open",reader)

    def video(self,key,title,*reports,**metadata):
        sha = archive._digest(key.encode())
        folder = self.root / sha
        self.dirs.add(folder)
        data = dict(sha256=sha,owner=rules.OWNER,title=title,archived_at=self.now,media_size=0,
                    duration_ms=0,links={},clips={},reports=[])
        data.update(metadata)
        for text in reports:
            raw = text.encode()
            rid = archive._digest(raw)
            data["reports"].append(rid)
            self.files[folder/(rid+".md")] = raw
        self.files[folder/"manifest.json"] = rules._pack(data).encode()
        return sha

    def rule(self,sha,content,domain="project",title="检查交付记录"):
        entry = dict(title=title,content=content,domain=domain,project_id="p1",mission_type="software",
                     pattern="video/general",reason="回查对应证据",
                     video=dict(sha256=sha,title="原始标题",project_name="早期名称",
                                span="00:04–00:20",quote="对应原话",basis="适用范围",check="交付核验"))
        with self.db:
            rules.stage_video(self.db,[entry],self.now)
        return rules._video_body(entry)

    def query(self,**kwargs):
        return library.catalog(self.path,rules.OWNER,self.projects,**kwargs)

    def detail(self,sha):
        return library.detail(self.path,rules.OWNER,self.projects,sha)

    def test_owner_required_before_opening_storage(self):
        with patch.object(rules,"list_rules") as read:
            with self.assertRaises(ValueError):
                library.catalog(self.path,"2",self.projects)
            for actor,sha in (("2","c"*64),("1","../private"),("1","A"*64),("1",None)):
                with self.assertRaises(ValueError):
                    library.detail(self.path,actor,self.projects,sha)
            read.assert_not_called()
        with self.assertRaises(ValueError):
            self.detail("d"*64)

    def test_search_all_versions_rules_and_current_and_historical_project_names(self):
        sha = self.video("a","复盘 ＳＰＲＩＮＴ","仅第一版含旧线索","## 文案\n大量语音\n## 核心观点\n- 留下证据。",
                         domains=["planning"],projects=[{"id":"p1","name":"归档时的名称"}])
        rule = self.rule(sha,"逐项核实每个提交版本。")
        for q in ("sprint","仅第一版","现在的名称","早期名称","归档时的名称","提交版本","对应原话","旧线索 筹划"):
            with self.subTest(q=q):
                self.assertEqual(self.query(q=q)["total"],1)
        for query in ("检查交付","核实每个",rule["id"]):
            self.assertEqual(self.query(project="p1",domain="planning",q="文案",rule=query)["total"],1)
        self.assertFalse(self.query(project="现在的名称")["items"])
        self.assertFalse(self.query(project="p2",rule=rule["id"])["items"])
        item = self.query()["items"][0]
        self.assertEqual(item["domains"],["project","planning"])
        self.assertEqual(item["projects"],[{"id":"p1","name":"现在的名称"}])
        self.assertEqual(item["summary"],"留下证据。")
        self.assertEqual(item["report_count"],2)
        self.assertNotIn("reports",item)
        self.assertNotIn("旧线索",str(item))
        detail = self.detail(sha)
        self.assertEqual(detail["reports"][1]["content"],"仅第一版含旧线索")
        self.assertEqual(detail["rules"][0]["project_name"],"现在的名称")

    def test_unclassified_and_inferred_multi_domain_with_no_proposals(self):
        first = self.video("1","个人目标与角色任职","排期和验收标准需要协同。")
        second = self.video("2","海风","没有足够的依据。")
        third = self.video("3","软件测试","战术和术语。",domains=["tactics"])
        self.assertEqual(self.detail(first)["domains"],["person","project","planning"])
        self.assertEqual(self.detail(third)["domains"],["tactics"])
        self.assertEqual(self.query(domain="unclassified")["items"][0]["sha256"],second)
        self.assertNotIn("software",self.detail(third)["domains"])
        self.assertEqual(self.detail(second)["rules"],[])
        self.assertEqual(self.query(domain="person")["total"],1)

    def test_full_library_facets_stable_when_filtering_or_paginating(self):
        a = self.video("a","甲","概要",archived_at="2026-01-02T12:00:00+08:00")
        b = self.video("b","乙","概要",archived_at="2026-01-02T06:00:00Z")
        rule = self.rule(a,"本次按交付版本核验。")
        self.rule(b,"程序另行记录。",domain="software",title=rule["id"])
        self.rule("0"*64,"尚无对应归档。")
        result = self.query(limit=1)
        self.assertEqual(result["total"],2)
        self.assertEqual(result["items"][0]["sha256"],b)
        self.assertEqual(self.query(limit=1,offset=1)["items"][0]["sha256"],a)
        self.assertEqual(self.query(limit=1,offset=2)["items"],[])
        filtered = self.query(rule=rule["id"])
        self.assertEqual([r["sha256"] for r in filtered["items"]],[a])
        for key in ("rules","domains","projects"):
            self.assertEqual(result[key],filtered[key])
        self.assertEqual(result["projects"][0]["count"],2)
        self.assertEqual(len(result["rules"]),2)
        self.assertEqual(set(result["rules"][0]),{"id","title","state"})

    def test_optimized_successor_and_earlier_decisions_are_read_only_and_token_free(self):
        sha = self.video("a","规则的多个版本","## 核心观点\n1. 按版本留证。")
        old, new, rejected, pending = [self.rule(sha,n) for n in ("旧版","优化版","驳回项","待确认项")]
        with self.db:
            rules._record(self.db,old,"approve",1,self.now)
            rules._record(self.db,old,"revoke",2,self.now)
            rules._record(self.db,new,"approve",2,self.now)
            rules._record(self.db,rejected,"reject",2,self.now)
            self.db.execute("""INSERT INTO effect_decisions(actor,rule_id,action,token,revision,decided_at,successor,report)
                               VALUES(?,?,'optimize','secret',2,?,?,'{}')""",
                            (rules.OWNER,old["id"],self.now,new["id"]))
            impact.archive(self.db,old["id"],self.now,"optimize",new["id"])
            impact.archive(self.db,rejected["id"],self.now,"reject")
            impact.reconcile(self.db)
        files, before = dict(self.files), list(self.db.iterdump())
        item = self.detail(sha)
        data = {r["id"]:r for r in item["rules"]}
        self.assertEqual((item["rule_count"],item["active_count"]),(4,1))
        self.assertEqual({r["state"] for r in data.values()},{"pending","rejected","active","revoked"})
        self.assertEqual(data[old["id"]]["impact"]["successor_id"],new["id"])
        self.assertEqual(data[new["id"]]["impact"]["prior_id"],old["id"])
        self.assertEqual(data[pending["id"]]["impact"]["status"],"preview")
        self.assertEqual(data[rejected["id"]]["video"]["sha256"],sha)
        self.assertNotIn('"token"',json.dumps(item))
        self.assertEqual(self.query(rule="优化版")["total"],1)
        self.assertEqual((files,before),(self.files,list(self.db.iterdump())))

    def test_corruption_foreign_owner_and_unsafe_folders_do_not_hide_good_archives(self):
        good = self.video("ok","可用","正常。")
        foreign = self.video("other","不可显示","其他账号",owner="2")
        bad = self.video("bad","不可显示","原始内容")
        self.files[self.root/bad/(archive._digest("原始内容".encode())+".md")] = b"changed"
        link = self.video("link","不可显示","链接")
        self.symlinks.add(self.root/link)
        exposed = self.video("public","不可显示","公开文件")
        self.public.add(self.root/exposed/"manifest.json")
        invalid = self.video("labels","不可显示","伪造标签",projects=[{"id":"p","name":"token=secret"}])
        result = self.query()
        self.assertEqual(result["status"],"partial")
        self.assertEqual([r["sha256"] for r in result["items"]],[good])
        self.assertTrue(result["warnings"])
        for sha in (foreign,bad,link,exposed,invalid):
            self.assertNotIn(sha,str(result))
            with self.assertRaises(ValueError):
                self.detail(sha)
        self.assertNotIn("不可显示",str(result))
        self.symlinks.add(self.root)
        self.assertEqual(self.query()["status"],"unavailable")

    def test_missing_rule_store_does_not_create_or_invent_rules(self):
        self.assertEqual(self.query()["total"],0)
        sha = self.video("a","项目管理","交付验收")
        with patch.object(rules,"list_rules",side_effect=rules.RulesUnavailable()):
            result = self.query()
            self.assertTrue(result["warnings"])
            self.assertEqual(result["items"][0]["rule_count"],0)
            self.assertEqual(self.detail(sha)["reports"][0]["content"],"交付验收")
            self.assertEqual(self.detail(sha)["status"],"partial")
