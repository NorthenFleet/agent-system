import importlib
import json
from datetime import datetime, timedelta

import pytest

from tests.openclaw_memory_fixtures import GOLDEN, NativeFixture, message


NOW=datetime(2026,11,8,17,0)


def extractor(runtime, *, now=lambda:NOW, limit=30):
    try:module=importlib.import_module('services.openclaw_session_reader')
    except ModuleNotFoundError:pytest.fail('native session reader is not implemented')
    from scripts.openclaw_memory_extract import MemoryExtractor
    return MemoryExtractor(runtime.home,agents=('main',),now=now,max_entries_per_agent=limit,
                           runtime_inventory=runtime,session_reader=module.NativeSessionReader(runtime,runner=runtime))


def setup_runtime(tmp_path):
    runtime=NativeFixture(tmp_path/'state')
    runtime.workspaces['main']=runtime.home/'workspace-main'
    source=runtime.add('main','agent:main:main',GOLDEN['branch']['entries'])
    return runtime,source


def test_native_messages_write_once_to_resolved_main_and_filter_internal_content(tmp_path):
    runtime,source=setup_runtime(tmp_path);original=source.read_bytes();instance=extractor(runtime)
    result=instance.run(index=False)
    target=runtime.home/'workspace-main/memory/short-term/2026-11-08.md'
    text=target.read_text()
    assert result['total_entries']==2
    assert '路径解析已确认' in text
    assert '工具输出' not in text and '内部调度' not in text
    assert '合成验收消息' not in json.dumps(result,ensure_ascii=False)
    assert source.read_bytes()==original
    before=target.read_bytes();second=instance.run(index=False)
    assert second['status']=='idle' and second['total_entries']==0
    assert target.read_bytes()==before
    assert not (runtime.home/'workspace/agents/main/workspace/memory').exists()


def test_entry_limit_defers_overflow_instead_of_advancing_past_it(tmp_path):
    runtime=NativeFixture(tmp_path/'state')
    runtime.add('main','agent:main:main',[message(str(i),f'这是合成消息{i}，用于验证超过每轮数量限制时不会丢失内容。') for i in range(5)])
    instance=extractor(runtime,limit=2)
    assert [instance.run(index=False)['total_entries'] for _ in range(4)]==[2,2,1,0]


def test_failed_output_write_keeps_cursor_and_can_retry(tmp_path,monkeypatch):
    runtime,_=setup_runtime(tmp_path);instance=extractor(runtime)
    original=instance.write_entries
    def fail(*args):raise OSError('fixture write failure')
    monkeypatch.setattr(instance,'write_entries',fail)
    result=instance.run(index=False)
    assert result['status']=='degraded'
    assert not instance.load_state().get('cursors',{}).get('main')
    monkeypatch.setattr(instance,'write_entries',original)
    assert instance.run(index=False)['total_entries']==2


def test_crash_after_output_before_state_does_not_duplicate_across_midnight(tmp_path,monkeypatch):
    runtime,_=setup_runtime(tmp_path);instance=extractor(runtime)
    def fail(*args):raise OSError('fixture state commit failure')
    monkeypatch.setattr(instance,'save_state',fail)
    assert instance.run(index=False)['status']=='degraded'
    target=runtime.home/'workspace-main/memory/short-term/2026-11-08.md';before=target.read_bytes()
    resumed=extractor(runtime,now=lambda:NOW+timedelta(days=1)).run(index=False)
    assert resumed['total_entries']==0
    assert target.read_bytes()==before
    assert len(list(target.parent.glob('*.md')))==1


def test_corrupt_state_is_reported_and_not_silently_reset(tmp_path):
    runtime,_=setup_runtime(tmp_path);instance=extractor(runtime)
    instance.state_path.parent.mkdir(parents=True)
    instance.state_path.write_text('{corrupt')
    assert instance.run(index=False)['status']=='degraded'
    assert instance.state_path.read_text()=='{corrupt'


def test_v2_state_is_preserved_during_explicit_upgrade(tmp_path):
    runtime,_=setup_runtime(tmp_path);instance=extractor(runtime)
    instance.state_path.parent.mkdir(parents=True)
    state={'version':2,'files':{'legacy-file':{'offset':123}},'seen_ids':['old-event']}
    instance.state_path.write_text(json.dumps(state))
    assert instance.run(index=False)['status']=='ready'
    upgraded=json.loads(instance.state_path.read_text())
    assert upgraded['version']==3
    assert upgraded['files']==state['files']
    assert 'old-event' in upgraded['seen_ids']
    assert any(json.loads(p.read_text())==state for p in instance.state_path.parent.glob('*.v2.bak'))


def test_dry_run_and_failed_native_reads_do_not_modify_memory_or_cursor(tmp_path):
    runtime,source=setup_runtime(tmp_path);instance=extractor(runtime)
    first=instance.run(dry_run=True,index=False)
    assert first['total_entries']==2
    assert not instance.state_path.exists()
    assert not (runtime.home/'workspace-main/memory').exists()
    runtime.fail_export=True
    assert instance.run(index=False)['status']=='degraded'
    assert source.exists()
    assert not instance.load_state().get('cursors',{}).get('main')


def test_failed_index_is_retried_without_rewriting_excerpt(tmp_path,monkeypatch):
    runtime,_=setup_runtime(tmp_path);instance=extractor(runtime)
    monkeypatch.setattr(instance,'refresh_index',lambda agent:{'success':False,'error':'fixture'})
    assert instance.run()['status']=='degraded'
    assert instance.load_state()['pending_indexes']==['main']
    target=runtime.home/'workspace-main/memory/short-term/2026-11-08.md';before=target.read_bytes()
    monkeypatch.setattr(instance,'refresh_index',lambda agent:{'success':True})
    recovered=instance.run()
    assert recovered['index_results']['main']['success'] is True
    assert instance.load_state()['pending_indexes']==[]
    assert target.read_bytes()==before


def test_overlapping_writer_is_busy_and_does_not_advance_state(tmp_path):
    import fcntl
    runtime,_=setup_runtime(tmp_path);instance=extractor(runtime)
    instance.lock_path.parent.mkdir(parents=True)
    with instance.lock_path.open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        assert instance.run(index=False)['status']=='busy'
    assert not instance.state_path.exists()
    assert not (runtime.home/'workspace-main/memory').exists()


def test_output_symlink_cannot_escape_the_agent_workspace(tmp_path):
    runtime,_=setup_runtime(tmp_path);instance=extractor(runtime)
    workspace=runtime.home/'workspace-main';workspace.mkdir()
    outside=tmp_path/'outside';outside.mkdir()
    (workspace/'memory').symlink_to(outside,target_is_directory=True)
    assert instance.run(index=False)['status']=='degraded'
    assert list(outside.iterdir())==[]
    assert not instance.load_state()['cursors'].get('main')
