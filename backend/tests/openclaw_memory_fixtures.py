"""Native CLI boundary double using the real synthetic export's v1 envelope."""
import copy
import hashlib
import json
import subprocess
from pathlib import Path


GOLDEN = json.loads((Path(__file__).parent / 'fixtures/openclaw-trajectory-v1.json').read_text())


class NativeFixture:
    def __init__(self, home):
        self.home = Path(home)
        self.home.mkdir(parents=True, exist_ok=True)
        self.sources = {}
        self.workspaces = {}
        self.fail_list = False
        self.fail_export = False
        self.truncated = False
        self.schema_version = 1
        self.warnings = []
        self.escape_output = False
        self.count_bias = 0
        self.opaque_branch = False

    def add(self, agent, key, records, *, session_id='fixture-session', tokens=10):
        source = self.home / 'fixture-input' / (hashlib.sha256(key.encode()).hexdigest() + '.jsonl')
        source.parent.mkdir(exist_ok=True)
        source.write_text(''.join(json.dumps(r, ensure_ascii=False)+'\n' for r in records))
        self.sources[key] = {'agent': agent, 'path': source, 'session_id': session_id, 'tokens': tokens}
        return source

    def get_agent_manifest(self, agent):
        workspace = self.workspaces.get(agent, self.home/'workspace/agents'/agent/'workspace')
        return {'agent_id': agent, 'resolved_workspace': str(workspace),
                'configured_workspace': str(workspace), 'session_store': str(self.home/(agent+'.sqlite')),
                'agent_dir': str(self.home/'agents'/agent/'agent'), 'openclaw_version': '2026.8.2-zh.1',
                'config_fingerprint': 'sha256:fixture', 'status': 'ready'}

    def list_agent_manifests(self):
        return [self.get_agent_manifest(a) for a in sorted({s['agent'] for s in self.sources.values()})]

    def __call__(self, command, **kwargs):
        args = list(command)
        agent = args[args.index('--agent')+1]
        if 'export-trajectory' not in args:
            if self.fail_list:
                return subprocess.CompletedProcess(args, 1, '', 'fixture list unavailable')
            sessions = [{'key': k, 'sessionId': s['session_id'], 'inputTokens': s['tokens']}
                        for k,s in self.sources.items() if s['agent']==agent]
            body = {'path': self.get_agent_manifest(agent)['session_store'], 'sessions': sessions,
                    'count': len(sessions)+self.count_bias, 'totalCount': len(sessions)+self.count_bias, 'hasMore': self.truncated}
        else:
            if self.fail_export:
                return subprocess.CompletedProcess(args, 1, '', 'fixture export unavailable')
            key = args[args.index('--session-key')+1]
            source = self.sources[key]
            root = Path(args[args.index('--workspace')+1])
            output = args[args.index('--output')+1]
            folder = root/'.openclaw/trajectory-exports'/output
            folder.mkdir(parents=True)
            records = [json.loads(x) for x in source['path'].read_text().splitlines() if x]
            for i,record in enumerate(records):
                record.setdefault('parentId',records[i-1]['id'] if i else None)
            events=[]
            for index,record in enumerate(records,1):
                message_value=record.get('message') or {}
                event_type={'user':'user.message','assistant':'assistant.message','toolResult':'tool.result'}.get(message_value.get('role'),'session.'+str(record.get('type')))
                events.append({'traceSchema':'openclaw-trajectory','schemaVersion':1,'source':'transcript',
                               'type':event_type,'ts':record.get('timestamp'),'sourceSeq':index,'seq':index,
                               'sessionId':source['session_id'],'sessionKey':key,'entryId':record.get('id'),
                               'parentEntryId':record.get('parentId'),'data':{'message':message_value} if message_value else {}})
            branch_records=[('[diagnostic payload omitted]' if self.opaque_branch and (r.get('message') or {}).get('role') in {'assistant','toolResult'} else r) for r in records]
            branch = {'header': None, 'leafId': records[-1].get('id') if records else None, 'entries': branch_records}
            raw = json.dumps(branch, ensure_ascii=False).encode()
            (folder/'session-branch.json').write_bytes(raw)
            event_bytes=''.join(json.dumps(v,ensure_ascii=False)+'\n' for v in events).encode()
            (folder/'events.jsonl').write_bytes(event_bytes)
            manifest = copy.deepcopy(GOLDEN['manifest'])
            manifest.update(schemaVersion=self.schema_version,sessionId=source['session_id'],
                            traceId=source['session_id'],sessionKey=key,leafId=branch['leafId'],
                            warnings=self.warnings,eventCount=len(events),transcriptEventCount=len(events),runtimeEventCount=0,
                            contents=[{'path':'session-branch.json','bytes':len(raw)},{'path':'events.jsonl','bytes':len(event_bytes)}])
            (folder/'manifest.json').write_text(json.dumps(manifest))
            body = {'outputDir': str(root.parent/'not-an-owned-export') if self.escape_output else str(folder),
                    'sessionId': source['session_id'], 'files': ['manifest.json','session-branch.json','events.jsonl']}
        return subprocess.CompletedProcess(args, 0, json.dumps(body), '')


def message(identifier, text, role='user'):
    return {'type':'message','id':identifier,'timestamp':'2026-11-08T09:00:01.000Z',
            'message':{'role':role,'content':[{'type':'text','text':text}]}}
