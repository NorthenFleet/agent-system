"""Shared selection policy for auxiliary conversation notes, never memory approval."""
import re

BLOCKED_PROMPT_MARKERS = (
    '<hook_prompt','[Inter-session message]','sourceTool=sessions_send','heartbeat','HEARTBEAT_OK',
    'OMX cannot authorize Stop','COMMAND_CENTER_E2E_OK','ROUTE-AGENT-','JSON schema:',
    '只输出一个 JSON 对象','当前步骤：','做最终验收总结','你是擎天柱，负责把用户目标拆解',
    '这是一个已获批准的任务步骤',
)


def extract_text(content):
    if isinstance(content,str):parts=[content]
    elif isinstance(content,list):parts=[str(p.get('text') or '') for p in content if isinstance(p,dict) and p.get('type')=='text']
    else:parts=[]
    return re.sub(r'\s+',' ',' '.join(parts)).strip()


def clean_text(text):
    value=re.sub(r'^\[[A-Z][a-z]{2}\s+\d{4}-\d{2}-\d{2}[^\]]*\]\s*','',str(text or '').strip())
    return re.sub(r'^\[message_id:\s*[^\]]+\]\s*[A-Za-z0-9_-]+:\s*','',value).strip()


def is_internal(record,text):
    message=record.get('message') or {}
    for provenance in [record.get('inputProvenance'),record.get('provenance'),message.get('inputProvenance'),message.get('provenance')]:
        if isinstance(provenance,dict) and provenance.get('kind') in {'inter_session','internal','tool'}:return True
    return any(marker.lower() in text.lower() for marker in BLOCKED_PROMPT_MARKERS) or text.startswith(('<system','System:','[tool]','{"schema"'))


def is_meaningful(text):
    return len(text)>=20 and not is_internal({},text) and len(re.sub(r'[\W_]+','',text,flags=re.UNICODE))>=12
