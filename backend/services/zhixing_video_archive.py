"""Private immutable media and analysis. Browser lookups start at an owner-scoped rule."""
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
import hashlib
import json
import os
import re
import shutil
import tempfile

from . import zhixing_rules as rules
from .zhixing_guidance import DOMAIN_IDS
from .zhixing_video_media import make_clips, parse_span, _FORMATS

HEX = re.compile("[0-9a-f]{64}")
MAX_HEADER = 8 * 1024 * 1024


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _file_hash(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream,"sha256").hexdigest()


def _private(path, directory=False):
    if (path.is_symlink() or not (path.is_dir() if directory else path.is_file())
            or path.stat().st_mode & 0o077 or path.stat().st_uid != os.geteuid()):
        raise ValueError("unavailable private archive")
    return path


def _folder(path, sha, create=False):
    if not isinstance(sha,str) or not HEX.fullmatch(sha):
        raise ValueError("invalid archive identifier")
    folder = _private(Path(path).parent, True)
    for part in ("video-archive",sha):
        folder = folder / part
        if create:
            folder.mkdir(mode=0o700, exist_ok=True)
        _private(folder,True)
    return folder


def _index(folder):
    data = json.loads(_private(folder / "manifest.json").read_bytes())
    if data["sha256"] != folder.name or data["owner"] != rules.OWNER:
        raise ValueError("mismatched archive")
    return data


def _store_file(src, dest):
    if dest.is_symlink():
        raise ValueError("unexpected link")
    src.chmod(0o600)
    os.replace(src,dest)


def _receive(stream, dest, size, digest):
    if size and shutil.disk_usage(dest.parent).free < size:
        raise ValueError("insufficient archive space")
    remaining, h = size, hashlib.sha256()
    with dest.open("xb") as output:
        while remaining:
            chunk = stream.read(min(1024*1024, remaining))
            if not chunk:
                raise ValueError("truncated video")
            output.write(chunk)
            h.update(chunk)
            remaining -= len(chunk)
    if stream.read(1) or (size and h.hexdigest() != digest):
        raise ValueError("video digest or size mismatch")


def _labels(header):
    domains = header.pop("domains", [])
    projects = header.pop("projects", [])
    if (not isinstance(domains, list) or any(not isinstance(d, str) or d not in DOMAIN_IDS for d in domains)
            or not isinstance(projects, list) or len(projects)>100):
        raise ValueError("invalid video labels")
    for project in projects:
        if not isinstance(project, dict) or set(project)!={"id","name"}:
            raise ValueError("invalid project")
        for text in project.values():
            if (not isinstance(text, str) or not text.strip() or not text.isprintable() or len(text)>400
                    or re.search(r"(?i)://|(?:encfilekey|svrbypass|access_token|token|signature|sign|authorization)\s*[:=]",text)):
                raise ValueError("invalid project metadata")
    return domains, projects


def archive(path, header, stream):
    """Prepare all files in private staging. The atomic manifest is the only publication point."""
    import fcntl
    if not isinstance(header,dict):
        raise ValueError("invalid archive header")
    header=dict(header)
    domains, projects = _labels(header)
    suffix=header.pop("suffix",".mp4")
    if not isinstance(suffix,str) or suffix not in _FORMATS:
        raise ValueError("unsupported media type")
    if not isinstance(header,dict) or set(header)!={"sha256","title","report","spans","media_size","media_sha256"}:
        raise ValueError("invalid archive header")
    sha, title, report = header["sha256"], header["title"], header["report"]
    size, raw, spans = header["media_size"], header["media_sha256"], header["spans"]
    if (not isinstance(title,str) or not title.strip() or not title.isprintable() or len(title)>400
            or not isinstance(report,str) or not report.strip() or len(report.encode())>MAX_HEADER or "\x00" in report
            or re.search(r"(?i)(?:encfilekey|svrbypass|access_token|token|signature|sign|authorization)\s*[:=]",title+"\n"+report)
            or not isinstance(spans,list) or any(not isinstance(s,str) or len(s)>80 for s in spans)
            or type(size) is not int or size < 0 or (size and raw!=sha) or (not size and raw!="")):
        raise ValueError("invalid or sensitive archive metadata")
    spans = list(dict.fromkeys(spans))
    for span in spans:
        parse_span(span)
    folder = _folder(path, sha, True)
    report_id = _digest(report.encode("utf-8"))
    now = datetime.now(timezone.utc).isoformat()
    with tempfile.TemporaryDirectory(dir=folder,prefix=".incoming-") as temp:
        stage = Path(temp)
        source = stage/"source.mp4"
        _receive(stream,source,size,raw)
        # Lock only one video's index, never the rule database.
        with os.fdopen(os.open(folder/".lock",os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW,0o600),"r+b") as lock:
            fcntl.flock(lock,fcntl.LOCK_EX)
            data = _index(folder) if (folder/"manifest.json").exists() else dict(
                sha256=sha,owner=rules.OWNER,title=title,archived_at=now,duration_ms=0,
                reports=[],links={},clips={},media_size=0)
            if domains:
                data["domains"] = sorted(set(data.get("domains",[])).union(domains))
            if projects:
                by_id = {p["id"]:p for p in data.get("projects",[])}
                by_id.update((p["id"],p) for p in projects)
                data["projects"] = list(by_id.values())
            if report_id not in data["reports"]:
                text=stage/"analysis.md"
                text.write_bytes(report.encode("utf-8"))
                _store_file(text, folder/(report_id+".md"))
                data["reports"].append(report_id)
            for span in spans:
                data["links"].setdefault(span,report_id)
            if size and not data["media_size"]:
                data["suffix"]=suffix
                _store_file(source,folder/("original"+suffix))
                data["media_size"]=size
            if data["media_size"]:
                if data["suffix"] not in _FORMATS:
                    raise ValueError("invalid stored extension")
                original=_private(folder/("original"+data["suffix"]))
                if original.stat().st_size!=data["media_size"] or _file_hash(original)!=sha:
                    raise ValueError("source mismatch")
                missing=[span for span in data["links"] if span not in data["clips"]]
                if missing or not data["duration_ms"]:
                    out=stage/"clips"
                    out.mkdir(mode=0o700)
                    duration, files=make_clips(original,missing,out)
                    if duration<=0 or set(files)!=set(missing):
                        raise ValueError("incomplete video")
                    data["duration_ms"]=duration
                    saved={}
                    for span,clip in files.items():
                        start,end=parse_span(span)
                        if clip in saved:
                            data["clips"][span]=saved[clip]
                            continue
                        if clip.is_symlink() or not clip.is_file() or not clip.stat().st_size or start>=duration:
                            raise ValueError("empty clip")
                        digest=_file_hash(clip)
                        _store_file(clip,folder/(digest+".mp4"))
                        data["clips"][span]=dict(digest=digest,duration_ms=min(duration,end)-start)
                        saved[clip]=data["clips"][span]
            manifest=stage/"manifest.json"
            manifest.write_text(rules._pack(data),encoding="utf-8")
            _store_file(manifest,folder/"manifest.json")
    return dict(sha256=sha,report_sha256=report_id,media_size=data["media_size"],duration_ms=data["duration_ms"],
                spans=spans,playable=[s for s in spans if s in data["clips"]],reports=len(data["reports"]),
                domains=data.get("domains",[]),projects=data.get("projects",[]))


def _asset(folder,digest,suffix):
    if not HEX.fullmatch(digest):
        raise ValueError("invalid asset")
    path=_private(folder/(digest+suffix))
    if _file_hash(path)!=digest:
        raise ValueError("damaged asset")
    return path


def status(path,sha):
    """Minimal local receipt for retries. No report, private path or clip URL."""
    if not (Path(path).parent/"video-archive"/sha/"manifest.json").is_file():
        return None
    folder=_folder(path,sha)
    data=_index(folder)
    for key in data["reports"]:
        _asset(folder,key,".md")
    return dict(sha256=sha,archived_at=data["archived_at"],report_ids=data["reports"],
                spans=list(data["links"]),playable=list(data["clips"]),media_size=data["media_size"])


def lookup(path, actor, rid, *, clip=False):
    if actor!=rules.OWNER or not HEX.fullmatch(rid):
        raise ValueError("unknown rule")
    with closing(rules._open(path)) as db:
        row=db.execute("SELECT * FROM rule_candidates WHERE id=? AND owner=?",(rid,actor)).fetchone()
        video=rules._read(row).get("video") if row else None
    if not video:
        raise ValueError("unknown video")
    sha,span=video["sha256"],video["span"]
    folder=_folder(path,sha)
    data=_index(folder)
    link=data["links"][span]
    segment=data["clips"].get(span)
    if clip:
        if not segment:
            raise ValueError("missing clip")
        return _asset(folder,segment["digest"],".mp4")
    report=_asset(folder,link,".md").read_text(encoding="utf-8")
    return dict(sha256=sha,span=span,title=data["title"],report=report,playable=bool(segment),
                duration_ms=data["duration_ms"],clip_duration_ms=segment["duration_ms"] if segment else 0,
                archived_at=data["archived_at"])
