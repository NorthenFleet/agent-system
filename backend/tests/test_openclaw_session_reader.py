import copy
import importlib
import json

import pytest

from tests.openclaw_memory_fixtures import GOLDEN, NativeFixture, message


def reader(runtime, **kwargs):
    try:
        module = importlib.import_module('services.openclaw_session_reader')
    except ModuleNotFoundError:
        pytest.fail('native session reader is not implemented')
    return module.NativeSessionReader(runtime, runner=runtime, **kwargs)


def test_native_v1_records_increment_and_no_legacy_registry_is_needed(tmp_path):
    runtime = NativeFixture(tmp_path/'state')
    records = copy.deepcopy(GOLDEN['branch']['entries'])
    source = runtime.add('main','agent:main:main',records)
    instance = reader(runtime)
    first = instance.read_since('main', None)
    assert first['status']=='ready'
    assert [r['id'] for r in first['events']]==['fixture-event-1','fixture-event-2','fixture-event-3','fixture-event-4']
    second = instance.read_since('main', first['next_cursor'])
    assert second['status']=='idle'
    assert second['events']==[]
    with source.open('a') as f:
        f.write(json.dumps(message('event-5','新增合成消息需要在下一轮进入原生增量读取。'),ensure_ascii=False)+'\n')
    third = instance.read_since('main', second['next_cursor'])
    assert [r['id'] for r in third['events']]==['event-5']


@pytest.mark.parametrize('fault',['fail_list','fail_export','truncated','escape_output'])
def test_unreadable_or_incomplete_native_source_is_not_reported_empty(tmp_path,fault):
    runtime=NativeFixture(tmp_path/'state')
    runtime.add('main','agent:main:main',[message('one','合成消息必须保留正确的来源和稳定事件标识。')])
    instance=reader(runtime)
    first=instance.read_since('main',None)
    setattr(runtime,fault,True)
    failed=instance.read_since('main',first['next_cursor'])
    assert failed['status']=='degraded'
    assert failed['gaps']
    assert failed['next_cursor']==first['next_cursor']


@pytest.mark.parametrize('fault',['schema','warning','missing_id','window','anchor'])
def test_source_change_preserves_previous_cursor(tmp_path,fault):
    runtime=NativeFixture(tmp_path/'state')
    source=runtime.add('main','agent:main:main',[message('one','这是第一条合成用户消息，用于验证游标失效场景。')])
    instance=reader(runtime);first=instance.read_since('main',None)
    if fault=='schema':runtime.schema_version=99
    elif fault=='warning':runtime.warnings=['incomplete source']
    elif fault=='missing_id':source.write_text(json.dumps({'type':'message','message':{'role':'user','content':'invalid'}})+'\n')
    elif fault=='window':runtime.sources['agent:main:main']['session_id']='rotated-session'
    else:source.write_text(json.dumps(message('replacement','原始游标已经不在新的原生分支，需要报告缺口。'),ensure_ascii=False)+'\n')
    failed=instance.read_since('main',first['next_cursor'])
    assert failed['status']=='degraded'
    assert failed['events']==[]
    assert failed['next_cursor']==first['next_cursor']


def test_successful_empty_source_is_idle_and_internal_sessions_are_excluded(tmp_path):
    runtime=NativeFixture(tmp_path/'state')
    runtime.add('main','agent:main:cron:fixture',[message('cron','定时任务的内部内容不应当进入用户会话摘录。')])
    runtime.add('main','agent:other:main',[message('other','其他智能体内容不能混入当前智能体摘录。')])
    batch=reader(runtime).read_since('main',None)
    assert batch['status']=='idle'
    assert batch['events']==[]


def test_bootstrap_tail_is_explicit_and_later_reads_have_no_tail_limit(tmp_path):
    runtime=NativeFixture(tmp_path/'state')
    records=[message(str(i),f'合成消息编号{i}：首次回填范围需要被明确记录和验证。') for i in range(100)]
    source=runtime.add('main','agent:main:main',records)
    instance=reader(runtime,bootstrap_limit=20)
    first=instance.read_since('main',None)
    assert [r['id'] for r in first['events']]==[str(i) for i in range(80,100)]
    assert first['coverage']['bootstrap_omitted']==80
    with source.open('a') as f:
        for i in range(100,150):f.write(json.dumps(message(str(i),f'合成新增编号{i}：增量读取不能套用首次回填的尾部限制。'),ensure_ascii=False)+'\n')
    second=instance.read_since('main',first['next_cursor'])
    assert len(second['events'])==50


def test_invalid_nested_cursor_is_not_replaced_with_a_new_baseline(tmp_path):
    runtime=NativeFixture(tmp_path/'state')
    runtime.add('main','agent:main:main',[message('one','此合成消息用于防止损坏的嵌套游标被静默清空。')])
    cursor={'schema_version':1,'sessions':{'agent:main:main':['invalid']}}
    result=reader(runtime).read_since('main',cursor)
    assert result['status']=='degraded'
    assert result['next_cursor']==cursor


def test_native_event_envelope_keeps_ids_when_branch_payload_is_opaque(tmp_path):
    runtime=NativeFixture(tmp_path/'state')
    runtime.add('main','agent:main:main',copy.deepcopy(GOLDEN['branch']['entries']))
    runtime.opaque_branch=True
    instance=reader(runtime)
    first=instance.read_since('main',None)
    assert first['status']=='ready'
    assert [entry['id'] for entry in first['events']]==['fixture-event-1','fixture-event-2','fixture-event-3','fixture-event-4']
    assert [entry['message']['role'] for entry in first['events'] if entry['type']=='message']==['user','assistant']
    assert instance.read_since('main',first['next_cursor'])['status']=='idle'
