#!/usr/bin/env python3
"""Dry-run policy projections by default; apply only a reviewed manifest hash."""
import argparse
import json
import sys
from pathlib import Path

if __package__ in {None,''}:sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from services.agent_policy_service import AgentPolicyService,AgentPolicyError


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--manifest',type=Path,default=Path(__file__).resolve().parents[2]/'agent-policies/manifest.yaml')
    parser.add_argument('--apply',action='store_true')
    parser.add_argument('--manifest-sha256')
    parser.add_argument('--receipt-dir',type=Path)
    parser.add_argument('--rollback',type=Path)
    args=parser.parse_args()
    service=AgentPolicyService(args.manifest.parent)
    try:
        if args.manifest.name!='manifest.yaml':raise AgentPolicyError('manifest_filename_must_be_manifest.yaml')
        if args.rollback:
            if args.apply or args.manifest_sha256:raise AgentPolicyError('rollback_and_apply_are_mutually_exclusive')
            result=service.rollback(args.rollback)
        else:result=service.publish(dry_run=not args.apply,manifest_sha256=args.manifest_sha256,receipt_dir=args.receipt_dir)
    except AgentPolicyError as exc:
        print(json.dumps({'status':'blocked','reason':str(exc)},ensure_ascii=False));return 2
    print(json.dumps(result,ensure_ascii=False,indent=2));return 0


if __name__=='__main__':raise SystemExit(main())
