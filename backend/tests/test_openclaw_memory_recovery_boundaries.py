import copy
import json
import os
from datetime import datetime

import pytest

from tests.openclaw_memory_fixtures import NativeFixture, GOLDEN, message
from services.openclaw_session_reader import NativeSessionReader
from scripts.openclaw_memory_extract import MemoryExtractor


NOW=datetime(2026,11,8,18,0)


def runtime_and_extractor(tmp_path,records=None,limit=30,bootstrap=80):
    runtime=NativeFixture(tmp_path/'state')
    runtime.workspaces['main']=runtime.home/'workspace-main'
    runtime.add('main','agent:main:main',records if records is not None else GOLDEN['branch']['entries'])
    reader=NativeSessionReader(runtime,runner=runtime,bootstrap_limit=bootstrap)
    instance=MemoryExtractor(runtime.home,agents=('main',),now=lambda:NOW,max_entries_per_agent=limit,
                             runtime_inventory=runtime,session_reader=reader)
    return runtime,reader,instance


def test_missing_previously_observed_session_reports_gap(tmp_path):
    runtime,reader,_=runtime_and_extractor(tmp_path)
    first=reader.read_since('main',None)
    runtime.sources.clear()
    second=reader.read_since('main',first['next_cursor'])
    assert second['status']=='degraded'
    assert second['next_cursor']==first['next_cursor']


def test_count_mismatch_is_not_a_complete_inventory(tmp_path):
    runtime,reader,_=runtime_and_extractor(tmp_path)
    runtime.count_bias=1
    assert reader.read_since('main',None)['status']=='degraded'


def test_missing_middle_parent_does_not_advance_past_gap(tmp_path):
    runtime,reader,_=runtime_and_extractor(tmp_path)
    first=reader.read_since('main',None)
    cursor=copy.deepcopy(first['next_cursor']);cursor['sessions']['agent:main:main']['last_entry_id']='fixture-event-1'
    source=runtime.sources['agent:main:main']['path']
    records=copy.deepcopy(GOLDEN['branch']['entries']);records.pop(1)
    source.write_text(''.join(json.dumps(x,ensure_ascii=False)+'\n' for x in records))
    second=reader.read_since('main',cursor)
    assert second['status']=='degraded'
    assert second['next_cursor']==cursor


def test_new_session_after_agent_adoption_is_read_from_start(tmp_path):
    runtime=NativeFixture(tmp_path/'state');reader=NativeSessionReader(runtime,runner=runtime)
    empty=reader.read_since('main',None)
    runtime.add('main','agent:main:main',[message(str(i),f'新会话合成记录{i}：增量阶段必须读取完整的新会话内容。') for i in range(100)])
    batch=reader.read_since('main',empty['next_cursor'])
    assert len(batch['events'])==100
    assert batch['coverage']['bootstrap_omitted']==0


def test_deferred_session_keeps_its_first_observed_tail_anchor(tmp_path):
    runtime=NativeFixture(tmp_path/'state')
    key_a='agent:main:feishu:direct:a';key_b='agent:main:feishu:direct:b'
    runtime.add('main',key_a,[message('a0','合成第一会话消息零，用于消耗当前周期的输出限额。'),message('a1','合成第一会话消息一，需要下一轮继续处理。')])
    source=runtime.add('main',key_b,[message(f'b{i}',f'合成第二会话消息{i}：已观察到的回填边界不能在下轮滑动。') for i in range(100)])
    reader=NativeSessionReader(runtime,runner=runtime)
    instance=MemoryExtractor(runtime.home,agents=('main',),now=lambda:NOW,max_entries_per_agent=1,runtime_inventory=runtime,session_reader=reader)
    assert instance.run(index=False)['total_entries']==1
    cursor=instance.load_state()['cursors']['main']
    assert cursor['sessions'][key_b]['last_entry_id']=='b19'
    with source.open('a') as f:
        for i in range(100,110):f.write(json.dumps(message(f'b{i}',f'合成第二会话新增{i}：必须从之前观察到的锚点继续。'),ensure_ascii=False)+'\n')
    batch=reader.read_since('main',cursor)
    assert next(r['id'] for r in batch['events'] if r['_session_key']==key_b)=='b20'


def test_projected_batch_contains_no_tool_or_internal_payload(tmp_path):
    _,reader,_=runtime_and_extractor(tmp_path)
    raw=json.dumps(reader.read_since('main',None),ensure_ascii=False)
    assert '工具输出不得' not in raw
    assert 'sourceTool=sessions_send' not in raw


def test_internal_turn_reply_is_excluded_even_when_prompt_precedes_bootstrap_tail(tmp_path):
    records=[message('internal','[Inter-session message] sourceTool=sessions_send 内部任务需要执行。'),
             message('reply','这是一条普通措辞的内部任务执行答复，不应进入用户辅助记忆。','assistant')]
    runtime,_,instance=runtime_and_extractor(tmp_path,records,bootstrap=1)
    result=instance.run(index=False)
    assert result['total_entries']==0
    assert not list((runtime.home/'workspace-main').rglob('*.md'))


def test_short_external_confirmation_can_start_a_public_assistant_turn(tmp_path):
    _,_,instance=runtime_and_extractor(tmp_path,[message('short','继续'),message('reply','这是一条合成用户确认之后的公开答复，可以记录其稳定信息。','assistant')])
    assert instance.run(index=False)['total_entries']==1


@pytest.mark.parametrize('kind',['root','file','directory'])
def test_memory_browser_never_crosses_main_memory_boundary(tmp_path,monkeypatch,kind):
    from fastapi import HTTPException
    from services import memory_service
    runtime,_,_=runtime_and_extractor(tmp_path)
    workspace=runtime.home/'workspace-main';workspace.mkdir()
    other=tmp_path/'other-agent';other.mkdir();(other/'private.md').write_text('secret cross agent body')
    memory=workspace/'memory'
    if kind=='root':memory.symlink_to(other,target_is_directory=True)
    else:
        memory.mkdir()
        (memory/('alias.md' if kind=='file' else 'directory')).symlink_to(other/'private.md' if kind=='file' else other,target_is_directory=kind=='directory')
    monkeypatch.setattr(memory_service,'runtime_inventory_service',runtime)
    if kind=='root':
        with pytest.raises(HTTPException) as error:memory_service.read_file('main','private.md')
        assert error.value.status_code==403
    else:
        assert 'secret cross agent body' not in json.dumps(memory_service.search_memory('secret','main'))
        assert 'private.md' not in json.dumps(memory_service.get_file_tree('main'))


@pytest.mark.parametrize('kind',['day_file','short_term_root'])
def test_excerpts_cannot_redirect_into_curated_files_inside_workspace(tmp_path,kind):
    runtime,_,instance=runtime_and_extractor(tmp_path)
    workspace=runtime.home/'workspace-main';workspace.mkdir()
    curated=workspace/'MEMORY.md';curated.write_text('curated source unchanged')
    memory=workspace/'memory';memory.mkdir()
    if kind=='day_file':
        root=memory/'short-term';root.mkdir();(root/'2026-11-08.md').symlink_to(curated)
    else:(memory/'short-term').symlink_to(workspace,target_is_directory=True)
    assert instance.run(index=False)['status']=='degraded'
    assert curated.read_text()=='curated source unchanged'


def test_missing_required_v3_cursor_state_is_not_a_fresh_bootstrap(tmp_path):
    runtime,_,instance=runtime_and_extractor(tmp_path)
    instance.state_path.parent.mkdir(parents=True)
    raw=json.dumps({'version':3,'seen_ids':[],'files':{},'pending_indexes':[]})
    instance.state_path.write_text(raw)
    assert instance.run(index=False)['status']=='degraded'
    assert instance.state_path.read_text()==raw
    assert not list((runtime.home/'workspace-main').rglob('*.md'))


@pytest.mark.parametrize('initial',['absent','existing'])
def test_normal_workspace_writer_is_never_overwritten_during_publication(tmp_path,monkeypatch,initial):
    runtime,_,instance=runtime_and_extractor(tmp_path)
    target=runtime.home/'workspace-main/memory/short-term/2026-11-08.md';target.parent.mkdir(parents=True)
    if initial=='existing':target.write_text('initial manual note\n')
    open_original=os.open;replace_original=os.replace;fired=False
    def competing_write():
        nonlocal fired
        if not fired:
            fired=True
            with target.open('a') as f:f.write('concurrent manual note must survive\n')
    def open_race(path,flags,*args,**kwargs):
        if str(path)==str(target) and flags & os.O_WRONLY:competing_write()
        return open_original(path,flags,*args,**kwargs)
    def replace_race(source,destination,*args,**kwargs):
        if str(destination)==str(target):competing_write()
        return replace_original(source,destination,*args,**kwargs)
    monkeypatch.setattr(os,'open',open_race);monkeypatch.setattr(os,'replace',replace_race)
    result=instance.run(index=False)
    assert 'concurrent manual note must survive' in target.read_text()
    if initial=='existing':assert 'initial manual note' in target.read_text()
    else:
        assert result['status']=='degraded'
        assert not instance.load_state()['cursors'].get('main')
        monkeypatch.undo()
        assert instance.run(index=False)['total_entries']==2
        assert 'concurrent manual note must survive' in target.read_text()
