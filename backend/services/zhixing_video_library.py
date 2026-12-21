"""Read the owner's published video manifests and join the verified private rule view."""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
import re
import sqlite3
import unicodedata

from . import zhixing_rules as rules
from . import zhixing_video_archive as archive


DOMAINS = {"person": "人", "project": "项目", "software": "程序", "tactics": "战术",
           "planning": "筹划", "unclassified": "未分类"}
_BAD_ARCHIVE = (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError, RecursionError)
_TERMS = {
    "person": ("个人画像", "人物画像", "长期画像", "用户画像", "个人目标", "角色任职", "个人能力",
               "个人判断", "人员分工", "身份核验", "人物关系", "需求意向"),
    "project": ("项目管理", "项目目标", "项目交付", "项目复盘", "里程碑", "验收标准", "验收证据",
                "交付成果", "成果版本", "交付验收", "项目进度", "项目风险", "项目验收"),
    "software": ("程序设计", "程序开发", "编程", "代码", "软件", "接口契约", "技术验证", "测试用例",
                 "单元测试", "自动化测试", "代码审查", "构建版本", "程序调试"),
    "tactics": ("战术", "术语", "释义", "概念辨析", "方法选择", "选择方法", "方法评估", "策略选择", "适用语境"),
    "planning": ("筹划", "任务拆分", "拆分任务", "任务分解", "工作分解", "工作包", "工作项",
                 "执行计划", "排期", "资源分配", "资源约束", "依赖关系", "计划编制", "行动计划"),
}
_LABEL = re.compile(r"(?:^|\n|所属领域[：:]|认知领域[：:]|图谱领域[：:])[\t #>*•\-]*"
                    r"(人|程序|战术|筹划|项目)(?=[：:（(、·]|\s*$)", re.MULTILINE)
_POINTS = re.compile(r"^(?:[一二三四五六七八九十\d]+[、.．)）]\s*)?"
                     r"(?:核心观点|主要观点|关键观点|核心结论|核心经验|核心要点)"
                     r"(?:\s*[（(][^）)]*[）)])?(?:\s*[：:]\s*(.*)|\s*$)")


def _owner(actor):
    if actor != rules.OWNER:
        raise ValueError("unknown video")


def _fold(text):
    return unicodedata.normalize("NFKC", text).casefold().strip()


def _infer(text):
    labels = set(_LABEL.findall(text))
    return {key for key, terms in _TERMS.items()
            if DOMAINS[key] in labels or any(term in text for term in terms)}


def _summary(text):
    """Prefer the first point in a marked section; keep the original report intact."""
    fallback = ""
    points = False
    for raw in text.splitlines():
        line = raw.strip().strip("*").lstrip("#>*•- ").replace("**", "").strip()
        match = _POINTS.fullmatch(line)
        if match:
            points = True
            line = match.group(1) or ""
        elif raw.lstrip().startswith("#"):
            points = False
            continue
        line = re.sub(r"^(?:\d+[.)、]\s*|\[[\d:.–—\s-]+\]\s*)", "", line)
        if not line or line.startswith(("|", "http", "来源：", "文件：", "时长：", "视频标题：", "SHA256")):
            continue
        sample = line[:119].rstrip()+"…" if len(line)>120 else line
        if points:
            return sample
        if not fallback:
            fallback = sample
    return fallback


def _safe_rule(item):
    # list_rules already verifies source and effect digests and hides receipt hashes.
    # Neither the candidate token nor its independent effect token is needed for reading.
    result = {k:v for k,v in item.items() if k != "token"}
    if isinstance(result.get("impact"), dict):
        result["impact"] = {k:v for k,v in result["impact"].items() if k != "token"}
    return result


def _linked(path, actor, warnings):
    by_sha = defaultdict(list)
    try:
        view = rules.list_rules(path, actor)
        for item in view["items"]:
            video = item.get("video")
            if isinstance(video,dict) and isinstance(video.get("sha256"),str) and archive.HEX.fullmatch(video["sha256"]):
                by_sha[video["sha256"]].append(_safe_rule(item))
        if view["status"] != "ready":
            warnings.append("规则同步尚未完成，显示最近一次可查的关联记录。")
    except (rules.RulesUnavailable, sqlite3.Error, *_BAD_ARCHIVE):
        warnings.append("暂时无法读取关联规则，视频与分析仍可查看。")
        return {}
    return by_sha


def _report(folder, digest):
    if not isinstance(digest, str) or not archive.HEX.fullmatch(digest):
        raise ValueError("invalid report reference")
    # Check the same bytes we return, with the archive writer's size limit.
    file = archive._private(folder / (digest+".md"))
    with file.open("rb") as stream:
        raw = stream.read(archive.MAX_HEADER + 1)
    if not raw or len(raw)>archive.MAX_HEADER or archive._digest(raw)!=digest:
        raise ValueError("damaged report")
    return {"id":digest, "content":raw.decode("utf-8")}


def _entry(path, projects, sha, links):
    folder = archive._folder(path, sha)
    data = archive._index(folder)
    title, ids = data["title"], data["reports"]
    if (not isinstance(title,str) or not title.strip() or not title.isprintable()
            or not isinstance(ids,list) or not ids or len(set(ids))!=len(ids)
            or any(type(data[k]) is not int or data[k]<0 for k in ("duration_ms","media_size"))):
        raise ValueError("invalid video manifest")
    stamp = datetime.fromisoformat(data["archived_at"])
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    reports = [_report(folder,key) for key in reversed(ids)]
    declared, related = archive._labels(data.copy())
    domains = set(declared)
    names = {}
    aliases = []
    for project in related:
        pid, name = project["id"], project["name"]
        aliases.append(name)
        names[pid] = projects.get(pid) or name
    for rule in links:
        if rule["domain"] in _TERMS:
            domains.add(rule["domain"])
        pid = rule["project_id"]
        names.setdefault(pid, projects.get(pid) or rule["video"].get("project_name") or pid)
        rule["project_name"] = names[pid]
    if not domains:
        domains.update(_infer(title))
        for report in reports:
            domains.update(_infer(report["content"]))
    if not domains:
        domains.add("unclassified")
    summary = next((value for r in reports if (value := _summary(r["content"]))), "")
    card = dict(sha256=sha, title=title, archived_at=data["archived_at"], duration_ms=data["duration_ms"],
                media_size=data["media_size"], domains=[key for key in DOMAINS if key in domains],
                projects=[dict(id=k,name=v) for k,v in names.items()], summary=summary,
                rule_count=len(links), active_count=sum(r["state"]=="active" for r in links), report_count=len(ids))
    return stamp, card, reports, aliases


def _matches(terms, card, reports, links, aliases):
    if not terms:
        return True
    values = [card["title"],card["sha256"],*aliases]
    for key in card["domains"]:
        values.extend((key, DOMAINS[key]))
    for project in card["projects"]:
        values.extend((project["name"],project["id"]))
    for rule in links:
        values.extend(rule.get(k,"") for k in ("title","content","reason","id","kind"))
        values.extend(rule["video"].get(k,"") for k in ("title","span","quote","basis","check","project_name"))
    values.extend(r["content"] for r in reports)
    missing = set(terms)
    for value in values:
        folded = _fold(value)
        missing = {term for term in missing if term not in folded}
        if not missing:
            return True
    return False


def catalog(path, actor, projects, *, q="", domain="", project="", rule="", offset=0, limit=30):
    _owner(actor)
    if type(offset) is not int or type(limit) is not int or offset<0 or limit<1:
        raise ValueError("invalid page")
    warnings, found, facets, project_names = [], [], {}, {}
    domain_counts, project_counts = Counter(), Counter()
    root = Path(path).parent / "video-archive"
    try:
        if not root.is_symlink() and not root.exists():
            identifiers = []
        else:
            archive._private(root.parent, True)
            identifiers = [p.name for p in archive._private(root, True).iterdir() if archive.HEX.fullmatch(p.name)]
    except _BAD_ARCHIVE:
        return dict(items=[],total=0,offset=offset,domains=[],projects=[],rules=[],
                    warnings=["暂时无法读取私有视频库。"],status="unavailable")
    by_sha = _linked(path, actor, warnings) if identifiers else {}
    terms, wanted = _fold(q).split(), _fold(rule)
    exact = any(r["id"]==wanted for records in by_sha.values() for r in records) if wanted else False
    skipped = 0
    for sha in identifiers:
        links = by_sha.get(sha, [])
        try:
            stamp, card, reports, aliases = _entry(path,projects,sha,links)
        except _BAD_ARCHIVE:
            skipped += 1
            continue
        domain_counts.update(card["domains"])
        pids = {p["id"]:p["name"] for p in card["projects"]}
        project_names.update(pids)
        project_counts.update(pids.keys())
        for r in links:
            facets[r["id"]] = {k:r[k] for k in ("id","title","state")}
        if (domain and domain not in card["domains"]) or (project and project not in pids):
            continue
        if wanted and not any(r["id"]==wanted if exact else
                              wanted in _fold(r["title"]) or wanted in _fold(r["content"]) or wanted in r["id"]
                              for r in links):
            continue
        if _matches(terms,card,reports,links,aliases):
            found.append((stamp,card))
    if skipped:
        warnings.append(f"{skipped} 条视频归档未通过校验，已跳过。")
    found.sort(key=lambda pair:(pair[0],pair[1]["sha256"]), reverse=True)
    return dict(items=[card for _,card in found[offset:offset+limit]],total=len(found),offset=offset,
                domains=[dict(id=k,name=v,count=domain_counts[k]) for k,v in DOMAINS.items()],
                projects=[dict(id=k,name=v,count=project_counts[k])
                          for k,v in sorted(project_names.items(),key=lambda p:(p[1],p[0]))],
                rules=sorted(facets.values(),key=lambda r:(r["title"],r["id"])),
                warnings=warnings,status="partial" if warnings else "ready")


def detail(path, actor, projects, sha256):
    _owner(actor)
    if not isinstance(sha256,str) or not archive.HEX.fullmatch(sha256):
        raise ValueError("unknown video")
    warnings = []
    links = _linked(path,actor,warnings).get(sha256,[])
    try:
        _,card,reports,_ = _entry(path,projects,sha256,links)
    except _BAD_ARCHIVE:
        raise ValueError("unknown video") from None
    return dict(**card,reports=reports,rules=links,status="partial" if warnings else "ready")
