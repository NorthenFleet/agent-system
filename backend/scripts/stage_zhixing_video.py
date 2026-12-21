"""Owner-local intake. No endpoint, media fetch, decision action or task execution."""
import argparse
import json
import os
import re
import sys
import unicodedata
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from services import zhixing_rules as rules, zhixing_receipts as receipts, zhixing_guidance as guide

INBOX = "http://100.81.208.50:3021/?confirm=zhixing&source=video"


def _summary(row):
    body = rules._read(row)
    return dict(id=row["id"], state=row["state"], title=body["title"],
                project_id=body["project_id"], mission_type=body["mission_type"])


def _by_source(rows, digest):
    return [_summary(row) for row in rows
            if json.loads(row["body"]).get("video", {}).get("sha256") == digest]


def _same_text(body):
    text = unicodedata.normalize("NFKC", body["content"]).casefold()
    return body["project_id"], body["mission_type"], "".join(text.split()).rstrip("。.")


def _validate(entries, projects):
    if not isinstance(entries, list) or any(not isinstance(x, dict) for x in entries):
        raise ValueError("expected an array of video proposals")
    batch = [rules._video_body(item) for item in entries]
    if len({b["video"]["sha256"] for b in batch}) > 1:
        raise ValueError("one video per batch")
    for b in batch:
        if projects.get(b["project_id"]) != b["video"]["project_name"]:
            raise ValueError("unknown or renamed project")
        if re.search(r"(?i)(?:encfilekey|svrbypass|access_token|token|signature|sign|authorization)\s*[:=]",
                     rules._pack(b)):
            raise ValueError("redact URLs and credentials")
    return batch


def _rows(db):
    return list(db.execute("SELECT * FROM rule_candidates WHERE owner=? ORDER BY created_at,id", (rules.OWNER,)))


def ingest(path, entries, projects, *, commit=False):
    """A video can be submitted once. Serialize retries; never supersede a prior review."""
    batch = _validate(entries, projects)
    output = dict(inserted=0, inserted_ids=[], skipped=0, planned=0, items=[], inbox=INBOX)
    if not batch:
        return output
    with closing(rules._open(path, write=commit)) as db, db:
        db.execute("BEGIN IMMEDIATE" if commit else "BEGIN")
        if rules._stamp(db)[0] != "ready":
            raise rules.RulesUnavailable()
        rows = _rows(db)
        prior = _by_source(rows, batch[0]["video"]["sha256"])
        if prior:
            return dict(output, skipped=len(batch), items=prior, duplicate_video=True)
        existing = {_same_text(rules._read(r)): _summary(r) for r in rows}
        fresh = []
        for entry, body in zip(entries, batch):
            key = _same_text(body)
            if key in existing:
                output["skipped"] += 1
                if existing[key] not in output["items"]:
                    output["items"].append(existing[key])
                continue
            fresh.append(entry)
            item = {k:body[k] for k in ("id", "title", "project_id", "mission_type")}
            item["state"] = "planned"
            output["items"].append(item)
            existing[key] = item
        output["planned"] = len(fresh)
        if commit and fresh:
            revision = rules._revision(db)
            decisions = db.execute("SELECT count(*) FROM rule_decisions").fetchone()[0]
            rules.stage_video(db, fresh, datetime.now(timezone.utc).isoformat())
            if revision != rules._revision(db) or decisions != db.execute("SELECT count(*) FROM rule_decisions").fetchone()[0]:
                raise rules.ReviewConflict()
            saved = {row["id"]:row for row in _rows(db)}
            for entry in fresh:
                body = rules._video_body(entry)
                row = saved[body["id"]]
                if (row["state"] != "pending" or rules._read(row) != body or row["decided_at"]
                        or db.execute("SELECT 1 FROM ontology_edges WHERE rule_id=?", (row["id"],)).fetchone()):
                    raise rules.ReviewConflict()
            output["items"] = [_summary(saved[it["id"]]) for it in output["items"]]
            output["inserted"] = len(fresh)
            output["inserted_ids"] = [rules._video_body(e)["id"] for e in fresh]
    return output


def _projects():
    from services.command_center_service import command_center_service as svc
    return [dict(id=str(p["id"]), name=p["name"], mode=svc._normalize_project_type(p.get("project_type")))
            for p in svc._list_projects() if p.get("id") and p.get("name")]


def run(action, data):
    if action == "status":
        if not isinstance(data, str) or not re.fullmatch("[a-f0-9]{64}", data):
            raise ValueError("invalid digest")
        with closing(rules._open(receipts.STORE)) as db:
            db.execute("BEGIN")
            from services import zhixing_video_archive as va
            return dict(status=rules._stamp(db)[0], items=_by_source(_rows(db), data), inbox=INBOX,
                        archive=va.status(receipts.STORE,data))
    projects = _projects()
    if action == "context":
        catalog = guide.guidance_catalog()
        return dict(projects=projects, guidance={k:catalog.get(k) for k in ("status","version","sha256","families","governance")})
    if action not in ("preview","submit"):
        raise ValueError("unknown action")
    batch = _validate(data, {p["id"]:p["name"] for p in projects})
    modes = {p["id"]:p["mode"] for p in projects}
    if any(modes[b["project_id"]] != b["mission_type"] for b in batch):
        raise ValueError("project type mismatch")
    return ingest(receipts.STORE, data, {p["id"]:p["name"] for p in projects}, commit=action=="submit")


def main():
    os.umask(0o077)
    ap = argparse.ArgumentParser()
    ap.add_argument("action", choices=("context","status","preview","submit","archive"))
    args = ap.parse_args()
    try:
        if args.action=="archive":
            from services import zhixing_video_archive as va
            raw=sys.stdin.buffer.readline(va.MAX_HEADER+1)
            if len(raw)>va.MAX_HEADER or not raw.endswith(b"\n"):
                raise ValueError("invalid header")
            result=va.archive(receipts.STORE,json.loads(raw),sys.stdin.buffer)
            if result["media_size"]:
                # Prepare the seekable playback copy separately. Intake and review never wait for it.
                import subprocess
                try:
                    subprocess.Popen([sys.executable, "-B", "-c",
                        "import sys; from services import zhixing_video_playback as p, zhixing_receipts as r, "
                        "zhixing_rules as z; p.smooth(r.STORE,z.OWNER,sys.argv[1])", result["sha256"]],
                        cwd=Path(__file__).resolve().parents[1], start_new_session=True,
                        stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
                except OSError:
                    pass  # The first player request will retry under the same per-source lock.
            print(json.dumps(result,ensure_ascii=False))
            return 0
        raw = sys.stdin.buffer.read(524289)
        if len(raw)>524288:
            raise ValueError("input too long")
        data = json.loads(raw.decode("utf-8")) if raw else None
        result = run(args.action, data)
        print(json.dumps(result, ensure_ascii=False))
    except (ValueError, TypeError, AttributeError, KeyError, rules.RulesUnavailable, rules.ReviewConflict) as exc:
        print("未完成入队，请核对来源、项目和同步状态。", type(exc).__name__, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
