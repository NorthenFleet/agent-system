#!/usr/bin/env python3
"""Inspect or replay durable extraction intents; never rerun business or a model."""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))


def main(argv=None,*,command_center=None,memory_service=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mission-id', default='')
    parser.add_argument('--limit', type=int, default=20)
    parser.add_argument('--apply', action='store_true', help='Replay intents into the existing candidate queue')
    parser.add_argument('--process', action='store_true', help='Also drain candidate jobs; requires --apply')
    args = parser.parse_args(argv)
    if args.process and not args.apply:
        parser.error('--process requires --apply')
    from dotenv import load_dotenv
    load_dotenv(BACKEND_DIR.parent / '.env', override=False)
    load_dotenv(BACKEND_DIR / '.env', override=False)
    if command_center is None:
        if not os.getenv('COMMAND_CENTER_DATABASE_URL','').startswith(('postgresql://','postgresql+psycopg2://','postgres://')):
            print(json.dumps({'failed':1,'reason':'canonical_postgresql_task_owner_required'}))
            return 1
        from services.command_center_service import command_center_service
        command_center=command_center_service
        if command_center.repository.backend!='postgresql':
            print(json.dumps({'failed':1,'reason':'canonical_postgresql_task_owner_required'}))
            return 1
    if not args.apply:
        handoffs = command_center.list_memory_handoffs(limit=args.limit, mission_id=args.mission_id)
        result = {'dry_run':True,'task_backend':command_center.repository.backend,'inventory':command_center.memory_handoff_inventory(),
                  'handoffs':[{key:item.get(key) for key in ('mission_id','plan_version','status','job_id','reason')} for item in handoffs]}
    else:
        if memory_service is None:
            from services.memory_feedback_service import memory_feedback_service
            memory_service=memory_feedback_service
        result = memory_service.reconcile_handoffs(command_center, limit=args.limit, mission_id=args.mission_id)
        if args.process:
            try:
                if args.mission_id:
                    handoff=command_center.get_memory_handoff(args.mission_id)
                    jobs=([memory_service.process_candidate_job(handoff['job_id'])]
                          if handoff.get('job_id') and handoff['status']=='queued' else [])
                else:jobs=memory_service.process_pending_jobs(limit=min(args.limit,20))
            except Exception as exc:
                result['failed']=result.get('failed',0)+1
                result['processing_error_type']=type(exc).__name__;jobs=[]
            result['processed']=[{'job_id':item['job']['id'],'candidate_count':len(item.get('candidates') or [])} for item in jobs]
            result['acknowledgements']=memory_service.reconcile_handoffs(command_center, limit=args.limit, mission_id=args.mission_id)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 1 if result.get('failed') or result.get('attention') or (result.get('acknowledgements') or {}).get('failed') else 0


if __name__ == '__main__':
    raise SystemExit(main())
