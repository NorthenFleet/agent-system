"""Project the read-only ontology, compare with the effective baseline and record owner reviews.
Only the server-selected projection goes into a task. Supplementary definitions are review-only.
"""
from __future__ import annotations

import json
import secrets
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from http.client import HTTPException
from itertools import zip_longest

if __package__:
    from . import zhixing_guidance as guide
    from . import zhixing_receipts as receipts
    from . import zhixing_rules as rules
else:
    import zhixing_guidance as guide
    import zhixing_receipts as receipts
    import zhixing_rules as rules

ERRORS=(OSError,ValueError,TypeError,KeyError,IndexError,RecursionError,HTTPException,
        AttributeError,OverflowError,sqlite3.Error)
SCHEMA="""
CREATE TABLE IF NOT EXISTS guidance_state (
    id INTEGER PRIMARY KEY CHECK(id=1), payload TEXT NOT NULL, digest TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS guidance_history (
    seq INTEGER PRIMARY KEY, action TEXT NOT NULL, actor TEXT NOT NULL, decided_at TEXT NOT NULL,
    from_version TEXT NOT NULL, to_version TEXT NOT NULL, from_digest TEXT NOT NULL,
    to_digest TEXT NOT NULL, changes TEXT NOT NULL, token TEXT NOT NULL
);
"""

class Conflict(Exception):
    pass


class PolicyMismatch(ValueError):
    pass


def _now():
    return datetime.now(timezone.utc).isoformat()


def _pack(x):
    return json.dumps(x,sort_keys=True,ensure_ascii=False,separators=(",",":"),allow_nan=False)


def _store():
    return receipts.STORE.with_name("guidance.sqlite3")


def _open(write=False):
    path=_store()
    if write:
        path.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
    if path.parent.is_symlink() or path.is_symlink() or path.parent.stat().st_mode & 0o077:
        raise PermissionError("private store required")
    if write and not path.exists():
        try:
            path.touch(mode=0o600,exist_ok=False)
        except FileExistsError:
            pass
    if path.stat().st_mode & 0o077:
        raise PermissionError("private file required")
    db=sqlite3.connect(path.as_uri()+("?mode=rw" if write else "?mode=ro"),uri=True,timeout=3 if write else .5)
    db.row_factory=sqlite3.Row
    return db


def _seed():
    seed=json.loads(guide.SNAPSHOT.read_bytes())
    if guide._fingerprint(seed["catalog"])!=seed["checksum"]:
        raise ValueError("damaged seed")
    return seed


def _read_state(db):
    row=db.execute("SELECT payload,digest FROM guidance_state WHERE id=1").fetchone()
    if not row:
        raise ValueError("missing active state")
    state=json.loads(row["payload"])
    if guide._fingerprint(state)!=row["digest"]:
        raise ValueError("damaged active state")
    return state


def _save(db,state):
    db.execute("INSERT OR REPLACE INTO guidance_state VALUES(1,?,?)",(_pack(state),guide._fingerprint(state)))


def _contracts(model,diagrams,datasets,add):
    """Expose 3.1 contract terms for owner review. Case examples grant no authority."""
    contracts, supplements, case = (datasets[k] for k in ("contracts","contract-rules","case-data"))
    if (not isinstance(contracts,dict) or not contracts or not isinstance(supplements,dict)
            or not isinstance(case,dict) or set(case)!={"id","title","objects","edges","scenarios","schemaVersion"}
            or any(not isinstance(case[k],list) for k in ("objects","edges","scenarios"))):
        raise ValueError("invalid contract tables")
    guide._texts(case["id"],case["title"],case["schemaVersion"])
    domains={v["id"]:v["title"] for v in model["families"]}
    nodes={domain+"."+row[0]:row for domain in domains for row in diagrams[domain]["nodes"]}
    if {k for k,v in nodes.items() if v[5]=="execution"}!=set(contracts):
        raise ValueError("each action needs exactly one contract")
    names={k:v[1] for k,v in nodes.items() if v[5]=="governance"}
    for key,rule in supplements.items():
        domain,_,name=key.partition(".")
        if (not name or domain not in domains or key in nodes or not isinstance(rule,dict)
                or set(rule)!={"name","definition","attributes","group","concept","supplemental"}
                or rule["supplemental"] is not True or rule["group"]!="governance" or rule["concept"]!="Rule"
                or not isinstance(rule["attributes"],list) or not rule["attributes"]):
            raise ValueError("invalid supplemental rule")
        guide._texts(key,rule["name"],rule["definition"],*rule["attributes"])
        names[key]=rule["name"]
        add(f"{domains[domain]} · 补充规则 · {names[key]}",
            rule["definition"]+"\n字段　"+"、".join(rule["attributes"])+"\n编号　"+key)
    labels={"trigger":"触发条件","pre":"前置条件","input":"输入","output":"输出","before":"原状态",
            "after":"新状态","evidence":"证据","exception":"异常处理"}
    used=set()
    for key,action in contracts.items():
        if (not isinstance(action,dict) or set(action)!=set(labels)|{"rules","permission","actor","target"}
                or not isinstance(action["rules"],list) or not action["rules"]):
            raise ValueError("invalid action contract")
        guide._texts(key,*(v for k,v in action.items() if k!="rules"),*action["rules"])
        domain=key.split(".")[0]
        target=action["target"]
        refs=action["rules"]
        if (target not in nodes or nodes[target][5]!="semantic" or not target.startswith(domain+".")
                or not set(refs)<=names.keys() or len(set(refs))!=len(refs)):
            raise ValueError("invalid action references")
        used.update(refs)
        name=domains[domain]+" · "+nodes[key][1]
        add("动作权限 · "+name,"操作人　"+action["actor"]+"\n授权要求　"+action["permission"])
        details=["对象　"+nodes[target][1]+" ("+target+")","依据　"+"、".join(names[r]+" ("+r+")" for r in refs)]
        details.extend(title+"　"+action[k] for k,title in labels.items())
        add("动作约定 · "+name,"\n".join([key,*details]))
    if not supplements.keys()<=used:
        raise ValueError("unreferenced supplemental rule")
    add("动作约定的适用范围","单独审核受控动作、授权要求和补充规则。任务使用领域指导，案例仅作演示。同步不会授予新权限。")


def _extra(page,model,rows,diagrams=None,datasets=None):
    # Also compare governance outside the task prompt. Exclude demos, private instances and JS.
    fields={}
    def add(label,value):
        if label in fields:
            raise ValueError("ambiguous field")
        fields[label]=value if isinstance(value,str) else _pack(value)
    for key,label in (("layers","分层"),("onboarding","接入规范"),("links","跨域关系")):
        for i,value in enumerate(model.get(key,[])):
            add(f"{label} · {i+1}",value)
    for item in model["families"]:
        for key,label in (("objects","对象范围"),("references","引用关系")):
            if key in item:
                add(f"{item['id']} · {label}",item[key])
        for idx,row in enumerate(rows[item["id"]]):
            for n,label in enumerate(("定义","字段","关系","动作"),1):
                if row[n]:
                    add(f"{item['id']} · 条目 {idx+1} · {label}",row[n])
    for block,label,keys in (
        ("architecture","架构",("text","scope")),
        ("facet-data","本体",("title","definition","fields","example")),
        ("graph-data","领域",("definition","attributes","relations")),
    ):
        if datasets is not None:
            data=datasets[block]
        elif f'id="{block}"'.encode() not in page:
            continue
        else:
            data=guide._json_block(page,block)
        if block=="graph-data":
            items=((f"{domain} · {name}",value) for domain,objects in data.items() for name,value in objects.items())
        else:
            items=((item["id"],item) for item in data)
        for name,item in items:
            for key in keys:
                if key in item:
                    add(f"{label} · {name} · {key}",item[key])
    if diagrams is not None:
        source="五域治理定义及规则、权限、证据、核验和回写流程。沿用本人确认、纠正或删除长期画像的限制。"
        if datasets is not None:
            source+="采用跨域流程，同时保留独立流程的权限和核验要求。"
            concepts={x["id"]:x["title"] for x in datasets["facet-data"]}
            origins={f"{f['id']}.{r[0]}":f"{f['title']} · {r[1]}" for f in model["families"]
                     for r in diagrams[f["id"]]["nodes"]}
            for item in datasets["facet-data"]:
                add("本体分类 · "+item["title"],item["group"])
        add("指导来源",source)
        for family in model["families"]:
            label=family["title"]
            diagram=diagrams[family["id"]]
            names={n[0]:n[1] for n in diagram["nodes"]}
            for node in diagram["nodes"]:
                # Static example (6) is synthetic. Notes (7) are only for review.
                text=[node[7]]
                if node[5] in ("property","execution"):
                    text.insert(0,node[8])
                if len(node)==10:
                    text.append("字段为"+node[9])
                kind={"semantic":"实体","governance":"治理","property":"属性","execution":"动作"}[node[5]]
                add(f"{label} · 补充定义（{kind}） · {node[1]}", "。".join(t.rstrip("。") for t in text))
            for row in diagram["links"]:
                add(f"{label} · 关联 · {names[row[0]]} → {names[row[2]]} · {row[1]}",row[3])
            flows=[(diagram,"补充流程","流向",guide.TASK_STEPS)]
            if datasets is not None:
                for key,concept in diagram["concepts"].items():
                    add(f"{label} · 本体映射 · {names[key]}",concepts[concept])
                for key,ref in diagram["origins"].items():
                    add(f"{label} · 跨域来源 · {names[key]}",origins[ref])
                flows=[(diagram,"补充流程","流向",{"policy","verify"}),
                       (diagram["shared"],"跨域流程","跨域流向",guide.TASK_STEPS)]
            for flow,title,route,projected in flows:
                steps={s[0]:s[1] for s in flow["steps"]}
                for step in flow["steps"]:
                    if step[0] not in projected:
                        add(f"{label} · {title} · {step[1]}",step[4])
                    if datasets is not None:
                        add(f"{label} · {title}关联 · {step[1]}","、".join(names[k] for k in step[3].split()))
                for row in flow["routes"]:
                    add(f"{label} · {route} · {steps[row[0]]} → {steps[row[2]]} · {row[1]}","适用")
    if model.get("version") in guide.CONTRACT_VERSIONS:
        _contracts(model,diagrams,datasets,add)
    return fields


def _source():
    health=json.loads(guide._read("/health",1024))
    if health["site"]!="zhixing-graph" or health["readonly"] is not True:
        raise PolicyMismatch()
    page=guide._read("/",(192 if health["version"] in guide.CONTRACT_VERSIONS else 128)*1024)
    if guide._sha(page)!=health["sha256"]:
        raise ValueError("graph checksum mismatch")
    model=guide._json_block(page,"model")
    if model.get("approval_policy")!="No new execution authority; portable view excludes private data.":
        raise PolicyMismatch()
    catalog,model,rows,diagrams,datasets=guide._projection(page)
    if catalog["version"]!=health["version"]:
        raise ValueError("graph version mismatch")
    for mode in guide.MODES:
        for focus in guide.DOMAIN_IDS:
            context=guide.bind_guidance({"zhixing_focus":focus},"preview",mode,{**catalog,"status":"live"})
            if context["zhixing"]["status"]!="live":
                raise ValueError("guidance over budget")
    return catalog,_extra(page,model,rows,diagrams,datasets)


def _review_value(value, titles):
    """Format known JSON lists for comparison, keeping unknown values verbatim."""
    if not value.startswith(("[","{")):
        return value
    try:
        parsed=json.loads(value)
    except (ValueError,RecursionError):
        return value
    if isinstance(parsed,dict) and set(parsed)=={"name","purpose","id","detail"}:
        return f'{parsed["id"]} {parsed["name"]} · {parsed["purpose"]}。{parsed["detail"]}'
    if isinstance(parsed,list) and parsed:
        if all(isinstance(x,str) for x in parsed):
            return "、".join(titles.get(x,x) for x in parsed)
        if all(isinstance(pair,list) and len(pair)==2 and all(isinstance(x,str) for x in pair) for pair in parsed):
            return "，".join(f"{titles.get(k,k)} → {titles.get(v,v)}" for k,v in parsed)
    return value


def compare(old,new,prev=None,extra=None):
    changes=[]
    def change(path,a,b,kind="rule"):
        if a!=b:
            changes.append(dict(path=path,before=a,after=b,category=kind))
    def version(value):
        return tuple(map(int,value.split(".")))
    if version(new["version"])<version(old["version"]):
        change("版本回退",old["version"],new["version"])
    for i,(a,b) in enumerate(zip_longest(old["governance"],new["governance"],fillvalue="")):
        change(f"通用治理 · 第 {i+1} 条",a,b)
    prior={f["id"]:f for f in old["families"]}
    for f in new["families"]:
        was=prior[f["id"]]
        label=was["title"]
        for key,name in (("title","领域名称"),("question","指导问题"),("focus","展示重点"),("boundary","适用边界")):
            change(f"{label} · {name}",was[key],f[key],"info" if key=="focus" else "rule")
        earlier={o["name"]:o for o in was["objects"]}
        current={o["name"]:o for o in f["objects"]}
        # Names, not list offsets, identify old cards. A simple rename has just one delta.
        removed=earlier.keys()-current.keys()
        added=current.keys()-earlier.keys()
        if len(removed)==len(added)==1:
            a,b=next(iter(removed)),next(iter(added))
            if all(earlier[a][key]==current[b][key] for key in ("constraint","permission")):
                change(f"{label} · {a} · 名称",a,b)
                earlier[b]=earlier.pop(a)
        for obj in dict.fromkeys([*earlier,*current]):
            a,b=earlier.get(obj,{}),current.get(obj,{})
            for key,name in (("constraint","约束"),("permission","权限")):
                if obj=="核验与回写" and key=="permission":
                    name="回写与权限"
                change(f"{label} · {obj} · {name}",a.get(key,""),b.get(key,""),
                       "permission" if key=="permission" else "rule")
    if prev is not None and extra is not None:
        # Group changed lines only. Keep the exact earlier and later wording for the review.
        groups={}
        titles={k:v["title"] for k,v in prior.items()}
        for key in sorted(set(prev)|set(extra)):
            a,b=prev.get(key,""),extra.get(key,"")
            if a==b:
                continue
            formatted=_review_value(a,titles),_review_value(b,titles)
            if formatted[0]!=formatted[1]:
                a,b=formatted
            parts=key.split(" · ",2)
            path=None
            if len(parts)==3 and parts[0]=="领域" and parts[1] in titles:
                subject,_,attr=parts[2].rpartition(" · ")
                kind={"definition":"实体定义","attributes":"实体属性","relations":"实体关系"}.get(attr,attr)
                path=f"{titles[parts[1]]} · {kind}"
            elif len(parts)==2 and parts[0] in ("本体分类","跨域关系"):
                path,subject=parts
            elif len(parts)==2 and parts[0] in titles:
                path,subject=parts[1],titles[parts[0]]
            elif len(parts)==3 and (parts[1] in ("关联","流向","补充流程","跨域流程","跨域流向",
                    "本体映射","跨域来源","补充流程关联","跨域流程关联") or parts[1].startswith(("补充定义（","条目 "))):
                domain,group,subject=parts
                if domain in prior and group.startswith("条目 ") and group[3:].isdecimal() and len(group)<9:
                    family=prior[domain] if "指导来源" in extra else next(f for f in new["families"] if f["id"]==domain)
                    idx=int(group.split()[-1])-1
                    if 0<=idx<len(family["objects"]):
                        group="代表卡片 · "+family["objects"][idx]["name"]
                    domain=family["title"]
                path=f"{domain} · {group}"
            if path is not None:
                before,after=groups.setdefault(path,([],[]))
                for lines,value in ((before,a),(after,b)):
                    if value:
                        lines.append(f"{subject}：{value}")
            else:
                change(key,a,b,"permission" if "Policy" in key or "scope" in key or key.startswith("动作权限 · ") else "rule")
        for path,(before,after) in groups.items():
            change(path,"\n".join(before),"\n".join(after))
    if not changes and new["sha256"]!=old["sha256"]:
        change("图谱页面更新，基础指导与治理内容一致",old["sha256"],new["sha256"],"info")
    return changes


def _version(c):
    return {k:c[k] for k in ("version","sha256")} if c else None


def _audit(db,action,actor,stamp,old,new,changes,token):
    db.execute("""INSERT INTO guidance_history
        (action,actor,decided_at,from_version,to_version,from_digest,to_digest,changes,token)
        VALUES(?,?,?,?,?,?,?,?,?)""",
        (action,actor,stamp,old["version"],new["version"],old["sha256"],new["sha256"],_pack(changes),token))


def _init(db):
    if db.execute("SELECT 1 FROM guidance_state").fetchone():
        return _read_state(db)
    seed=_seed()
    active=seed["catalog"]
    if "initial_review" in seed:
        review=seed["initial_review"]
        if seed["review_checksum"]!=guide._fingerprint(review) or review["to"]!=_version(active):
            raise ValueError("invalid review")
        _audit(db,"approve","owner-confirmed-in-chat",review["decided_at"],review["from"],active,
               review["changes"],seed["review_checksum"])
    guards=seed.get("guards")
    if guards is not None and seed.get("guards_checksum")!=guide._fingerprint(guards):
        raise ValueError("invalid baseline")
    return dict(active=active,guards=guards,status="unavailable",latest=None,changes=[],token="",reason="",checked_at="")


def _ready(state,catalog,guards):
    state.update(active=catalog,guards=guards,latest=_version(catalog),changes=[],token="",
                 status="ready",reason="当前基础指导与图谱一致。更改仅作用于新建任务，不会授予执行权限。")


def reconcile():
    """Called on the minute timer. Only non-executable changes publish without a decision."""
    with closing(_open(write=True)) as db, db:
        db.executescript(SCHEMA)
        db.execute("BEGIN IMMEDIATE")
        state=_init(db)
        old=state["active"]
        now=_now()
        state["checked_at"]=now
        try:
            new,extra=_source()
        except ERRORS as exc:
            message=("图谱只读声明或授权策略不符合要求，已暂停同步。" if isinstance(exc,PolicyMismatch) else
                     "图谱无法访问或未通过内容校验，继续使用上次生效版本。")
            state.update(status="unavailable",reason=message,latest=None,changes=[],token="")
        else:
            changes=compare(old,new,state["guards"],extra)
            if not any(c["category"]!="info" for c in changes):
                if new["sha256"]!=old["sha256"]:
                    _audit(db,"auto","timer",now,old,new,changes,"")
                _ready(state,new,extra)
            else:
                rejected=db.execute("""SELECT 1 FROM guidance_history WHERE action='reject'
                        AND from_digest=? AND to_digest=?""",(old["sha256"],new["sha256"])).fetchone()
                same=state["status"]=="pending" and state["latest"]==_version(new) and changes==state["changes"]
                token=state["token"] if same else secrets.token_hex(32)
                state.update(status="rejected" if rejected else "pending",latest=_version(new),
                             changes=changes,token="" if rejected else token,
                             reason="此版已拒绝，保留当前指导。" if rejected else
                                    "新版含规则或权限变更。请核对整版差异，确认前继续沿用当前指导。")
        _save(db,state)
        return state["status"]


def _fresh(state):
    return 0 <= (datetime.now(timezone.utc)-datetime.fromisoformat(state["checked_at"])).total_seconds() <= 180


def view():
    with closing(_open()) as db:
        db.execute("BEGIN")
        state=_read_state(db)
        history=[{**dict(row),"changes":json.loads(row["changes"])} for row in db.execute("""
          SELECT action,from_version,to_version,decided_at,changes,from_digest,to_digest
          FROM guidance_history ORDER BY seq DESC LIMIT 50""")]
    if not _fresh(state):
        state.update(status="unavailable",token="",reason="自动检查已延迟，保留当前指导，暂不接受确认。")
    return {**{k:state[k] for k in ("status","latest","changes","token","reason","checked_at")},
            "active":_version(state["active"]),"history":history}


def pending():
    try:
        with closing(_open()) as db:
            return _read_state(db)["status"]=="pending"
    except ERRORS:
        return False


def decide(actor,action,token):
    if actor!=rules.OWNER or action not in ("approve","reject"):
        raise Conflict()
    with closing(_open(write=True)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        state=_read_state(db)
        if state["status"]!="pending" or not token or token!=state["token"]:
            raise Conflict()
        if not _fresh(state):
            raise ValueError("stale")
        new,extra=_source()
        old=state["active"]
        changes=compare(old,new,state["guards"],extra)
        if state["latest"]!=_version(new) or state["changes"]!=changes:
            raise Conflict()
        now=_now()
        _audit(db,action,actor,now,old,new,changes,token)
        if action=="approve":
            _ready(state,new,extra)
        else:
            state.update(status="rejected",reason="此版已拒绝，保留当前指导。",token="")
        state["checked_at"]=now
        _save(db,state)
        return {"status":state["status"],"active":_version(state["active"])}


def execution_catalog():
    """A read never changes the effective version. Existing tasks carry their own copy."""
    try:
        approved=_seed()["catalog"]
        initialized=_store().exists()
        if initialized:
            with closing(_open()) as db:
                state=_read_state(db)
                approved=state["active"]
    except ERRORS:
        return dict(status="unavailable",version="",sha256="",families=[],governance=[],modes=guide.MODES)
    try:
        live,_=_source()
        if (live==approved or (not initialized and guide._reviewed_data(live)==guide._reviewed_data(approved)
                and not any(x["category"]!="info" for x in compare(approved,live)))):
            return {**live,"status":"live","modes":guide.MODES}
        reason="source_changed"
    except ERRORS:
        reason="source_unavailable"
    return {**approved,"status":"snapshot","reason":reason,"modes":guide.MODES}
