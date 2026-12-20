"""Explicit private configuration → read-only evidence. No app initialization."""
import argparse
from datetime import datetime, timezone
import json
import os
import stat
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import sqlalchemy as sa
from dotenv import dotenv_values
from services.system_runtime_snapshot import collect_runtime_snapshot


def configured_engine(value):
    try:
        url = sa.engine.make_url(value or '')
        if url.get_backend_name() != 'postgresql':
            return None
        return sa.create_engine(url, connect_args={'connect_timeout': 3})
    except Exception:
        return None


def configured_sqlite_paths(config, application_root):
    backend = Path(application_root).resolve() / 'backend'
    core = backend / 'data/dashboard_v2.db'
    if 'DATABASE_URL' in config:
        try:
            url = sa.engine.make_url(config['DATABASE_URL'] or '')
            if url.get_backend_name() != 'sqlite' or not url.database or url.database == ':memory:':
                core = None
            else:
                path = Path(url.database)
                core = path if path.is_absolute() else backend / path
        except Exception:
            core = None
    unified = Path(config.get('UNIFIED_DATABASE_PATH') or backend/'data/unified_dashboard.db')
    if not unified.is_absolute(): unified = backend / unified
    result = {'core':core, 'unified':unified}
    context = config.get('SECOND_BRAIN_PILOT_CONTEXT_DB')
    if context and Path(context) != unified:
        result['context'] = Path(context)
    return result


def write_private_report(path, report):
    path = Path(path).absolute()
    if any(p.is_symlink() for p in (path, *path.parents)):
        raise ValueError('report path must not contain symlinks')
    path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    info = path.parent.stat()
    if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) & 0o077:
        raise ValueError('report parent must be a private directory owned by the current user')
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'w') as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2, default=str)
        stream.write('\n'); stream.flush(); os.fsync(stream.fileno())


def read_private_report(path):
    path = Path(path).absolute()
    if any(p.is_symlink() for p in (path, *path.parents)):
        raise ValueError('private report must not contain symlinks')
    parent = path.parent.stat()
    if parent.st_uid != os.getuid() or stat.S_IMODE(parent.st_mode) & 0o077:
        raise ValueError('private report requires an owner-private directory')
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise ValueError('private report must be an owner-private regular file')
        data = stream.read(10*1024*1024 + 1)
    if len(data) > 10*1024*1024:
        raise ValueError('private report exceeds 10 MiB')
    return json.loads(data)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--env-file', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--application-root', type=Path, default=Path(__file__).resolve().parents[2])
    args = parser.parse_args()
    if not args.env_file.is_file(): parser.error('environment file does not exist')
    config = dotenv_values(args.env_file)
    command = configured_engine(config.get('COMMAND_CENTER_DATABASE_URL'))
    knowledge = configured_engine(config.get('SECOND_BRAIN_DATABASE_URL') or config.get('DATABASE_URL'))
    sqlite_paths = configured_sqlite_paths(config, args.application_root)
    try:
        result = collect_runtime_snapshot(command_engine=command, knowledge_engine=knowledge,
            sqlite_paths=sqlite_paths, captured_at=datetime.now(timezone.utc))
        import hashlib
        import subprocess
        source_root = args.application_root.resolve()
        def git_value(arguments):
            proc = subprocess.run(['git', *arguments], cwd=source_root, capture_output=True, text=True, timeout=5)
            return proc.stdout.strip() if proc.returncode == 0 else None
        result['provenance'] = {
            'configuration_file_sha256': hashlib.sha256(args.env_file.read_bytes()).hexdigest(),
            'application_source_revision': git_value(['rev-parse','HEAD']),
            'application_source_dirty': bool(git_value(['status','--porcelain','--untracked-files=no'])),
            'attestation': 'declared configuration and source checkout; not live-process code attestation',
            'knowledge_flags': {k:config.get(k) for k in ('SECOND_BRAIN_ENABLED', 'SECOND_BRAIN_WRITE_ENABLED',
                'SECOND_BRAIN_WORKER_ENABLED', 'SECOND_BRAIN_CONTEXT_MODE')},
        }
        write_private_report(args.output, result)
        print(json.dumps({'format':result['format'], 'captured_at':result['captured_at'],
                          'data_health':result['data_health'], 'backlog_count':len(result['backlog'])}))
        return 0 if all(v == 'ok' for v in result['data_health'].values()) else 1
    finally:
        for engine in (command, knowledge):
            if engine is not None: engine.dispose()


if __name__ == '__main__':
    raise SystemExit(main())
