"""DSH 适配器契约测试。

这些测试**不启动真实 DSH、也不连 vLLM**：`_build_harness` 被替换为 fake，
事件序列由测试直接注入。这样既能在 CI 离线跑，也能在 DSH SDK 升级、
wire shape 变化时第一时间暴露映射被破坏。

重点覆盖的是 `workspace_session_service` 依赖的**契约不变量**，而不是
"happy path 能跑通"：

* 事件映射：DSH 的 session.event 必须翻译成 base.py 约定的事件类型
* 终态唯一：无论成功 / 失败 / 取消 / 流中断，`finished` 恰好出现一次
  （重复或缺失都会让 run 卡在非终态，前端永远等不到 done）
* 取消语义：cancel() 必须发出 cancelled，且不能产生第二个终态
* 可用性判定：配置缺失时必须诚实报告原因，供 __init__ 降级到 mock
"""
from __future__ import annotations

import os
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from services.agent_runtime import dsh_adapter as mod
from services.agent_runtime.base import TERMINAL_STATUSES
from services.agent_runtime.dsh_adapter import DshAgentRuntime, DshRunHandle


# ── Fake DSH harness ──
# 复刻真实 SDK 的最小表面：上下文管理器 + run(goal, session_id, on_notification)
# + close() + 带 .method/.payload 属性的 notification 对象。


class FakeNotification:
    def __init__(self, method: str, payload: dict):
        self.method = method
        self.payload = payload


def note(event_type: str, data: dict | None = None) -> FakeNotification:
    """构造一条 session.event 通知。"""
    return FakeNotification("session.event", {"event": {"type": event_type, "data": data or {}}})


class FakeResult:
    def __init__(self, finish_reason: str = "completed"):
        self.finish_reason = finish_reason
        self.session_id = "fake-session"
        self.final_response = ""


class FakeHarness:
    """可编程的假 harness。

    events: run() 时按顺序推给 on_notification 的通知列表
    finish_reason: run() 返回的结束原因
    raise_on_run: 若设置，run() 抛该异常（模拟运行期故障）
    run_gate: 若设置，run() 会等它被 set 后才返回（用于测试取消）
    """

    def __init__(self, events=None, finish_reason="completed", raise_on_run=None, run_gate=None):
        self.events = events or []
        self.finish_reason = finish_reason
        self.raise_on_run = raise_on_run
        self.run_gate = run_gate
        self.closed = False
        self.entered = False
        self.exit_calls = 0

    def __enter__(self):
        self.entered = True
        return self

    def __exit__(self, exc_type, exc, tb):
        self.exit_calls += 1
        return False

    def run(self, goal, session_id=None, on_notification=None):
        if on_notification is not None:
            for n in self.events:
                on_notification(n)
        if self.run_gate is not None:
            # 模拟长任务；被 close() 打断时这里应当尽快返回。
            self.run_gate.wait(timeout=5)
        if self.raise_on_run is not None:
            raise self.raise_on_run
        return FakeResult(self.finish_reason)

    def close(self):
        self.closed = True
        if self.run_gate is not None:
            self.run_gate.set()


@pytest.fixture
def runtime():
    return DshAgentRuntime()


def _run_to_completion(runtime, harness, goal="do it", workspace=None, timeout=10):
    """跑一次并等终态事件，返回事件列表。"""
    events: list[dict] = []
    done = threading.Event()

    def on_event(e: dict) -> None:
        events.append(e)
        if e.get("type") == "finished":
            done.set()

    handle = runtime.run(goal, workspace or Path("/tmp"), [], on_event)
    assert done.wait(timeout), f"未在 {timeout}s 内收到终态事件，实际事件: {events}"
    return events, handle


def _terminals(events: list[dict]) -> list[dict]:
    return [e for e in events if e.get("type") == "finished"]


# ── 事件映射 ──


def test_translates_full_react_sequence(runtime, monkeypatch):
    """完整 ReAct 序列必须映射到 base.py 的事件类型。"""
    harness = FakeHarness(
        events=[
            note("step/start", {"turn": 1, "step": 1}),
            note(
                "assistant/message",
                {
                    "turn": 1,
                    "step": 1,
                    "message": {"content": [{"type": "text", "text": "我先读文件"}]},
                },
            ),
            note("tool/call", {"turn": 1, "step": 1, "name": "read", "arguments": '{"path":"a.txt"}', "callId": "c1"}),
            note(
                "tool/result",
                {
                    "turn": 1,
                    "step": 1,
                    "name": "read",
                    "callId": "c1",
                    "message": {"content": [{"type": "text", "text": "hello"}], "isError": False},
                },
            ),
            note("step/end", {"turn": 1, "step": 1}),
            note("step/start", {"turn": 1, "step": 2}),
            note("assistant/message", {"turn": 1, "step": 2, "message": {"content": [{"type": "text", "text": "内容是 hello"}]}}),
            note("step/end", {"turn": 1, "step": 2}),
        ]
    )
    monkeypatch.setattr(runtime, "_build_harness", lambda ws: harness)

    events, _ = _run_to_completion(runtime, harness)
    types = [e["type"] for e in events]

    assert "step_started" in types
    assert "step_finished" in types
    assert "tool_call" in types
    assert "tool_result" in types
    assert "message" in types

    tool_call = next(e for e in events if e["type"] == "tool_call")
    assert tool_call["name"] == "read"
    # arguments 是 JSON 字符串，必须被解析成 dict（前端按字段渲染）
    assert tool_call["args"] == {"path": "a.txt"}
    assert tool_call["call_id"] == "c1"

    tool_result = next(e for e in events if e["type"] == "tool_result")
    assert tool_result["output"] == "hello"
    assert tool_result["is_error"] is False
    # call_id 必须能配对，否则前端无法把结果挂回调用
    assert tool_result["call_id"] == "c1"

    assert _terminals(events)[0]["status"] == "succeeded"


def test_tool_result_error_flag_is_preserved(runtime, monkeypatch):
    """工具失败必须如实标记 is_error，不能吞掉。"""
    harness = FakeHarness(
        events=[
            note(
                "tool/result",
                {
                    "name": "read",
                    "callId": "c9",
                    "message": {"content": [{"type": "text", "text": "no such file"}], "isError": True},
                },
            )
        ]
    )
    monkeypatch.setattr(runtime, "_build_harness", lambda ws: harness)

    events, _ = _run_to_completion(runtime, harness)
    result = next(e for e in events if e["type"] == "tool_result")
    assert result["is_error"] is True
    assert result["output"] == "no such file"


def test_tool_call_only_assistant_turn_emits_no_message(runtime, monkeypatch):
    """只含 tool-call 的 assistant 回合不应产生空 message 事件。

    否则前端会渲染出一堆空气泡。
    """
    harness = FakeHarness(
        events=[
            note(
                "assistant/message",
                {
                    "message": {
                        "content": [
                            {"type": "tool-call", "id": "c1", "name": "read", "arguments": "{}"},
                        ]
                    }
                },
            )
        ]
    )
    monkeypatch.setattr(runtime, "_build_harness", lambda ws: harness)

    events, _ = _run_to_completion(runtime, harness)
    assert not [e for e in events if e["type"] == "message"]


def test_reasoning_is_attached_when_present(runtime, monkeypatch):
    """有 reasoning 块时应附带，便于前端展示思考过程。"""
    harness = FakeHarness(
        events=[
            note(
                "assistant/message",
                {
                    "message": {
                        "content": [
                            {"type": "reasoning", "text": "先看目录"},
                            {"type": "text", "text": "好的"},
                        ]
                    }
                },
            )
        ]
    )
    monkeypatch.setattr(runtime, "_build_harness", lambda ws: harness)

    events, _ = _run_to_completion(runtime, harness)
    msg = next(e for e in events if e["type"] == "message")
    assert msg["content"] == "好的"
    assert msg["reasoning"] == "先看目录"


def test_non_session_event_notifications_are_ignored(runtime, monkeypatch):
    """非 session.event 的通知不得污染事件流。"""
    harness = FakeHarness(
        events=[
            FakeNotification("some/other", {"whatever": 1}),
            note("step/start", {"turn": 1, "step": 1}),
            note("step/end", {"turn": 1, "step": 1}),
        ]
    )
    monkeypatch.setattr(runtime, "_build_harness", lambda ws: harness)

    events, _ = _run_to_completion(runtime, harness)
    assert {e["type"] for e in events} <= {"step_started", "step_finished", "finished"}


def test_session_status_notification_maps_to_status_event(runtime, monkeypatch):
    harness = FakeHarness(events=[FakeNotification("session.status", {"status": "running"})])
    monkeypatch.setattr(runtime, "_build_harness", lambda ws: harness)

    events, _ = _run_to_completion(runtime, harness)
    assert any(e["type"] == "status" and e["status"] == "running" for e in events)


def test_retry_notification_is_surfaced(runtime, monkeypatch):
    """llm/retry 必须可见——本地 vLLM 参数不匹配时会重试 5 次后失败。"""
    harness = FakeHarness(
        events=[note("llm/retry", {"retry": 2, "maxRetries": 5, "failure": {"message": "bad effort"}})],
        finish_reason="error",
    )
    monkeypatch.setattr(runtime, "_build_harness", lambda ws: harness)

    events, _ = _run_to_completion(runtime, harness)
    retry = next(e for e in events if e["type"] == "retry")
    assert retry["attempt"] == 2
    assert retry["max_retries"] == 5
    assert retry["message"] == "bad effort"


def test_malformed_tool_arguments_do_not_break_the_run(runtime, monkeypatch):
    """工具参数不是合法 JSON 时要降级保留原文，不能抛异常中断整次运行。"""
    harness = FakeHarness(
        events=[note("tool/call", {"name": "read", "arguments": "not-json{"})]
    )
    monkeypatch.setattr(runtime, "_build_harness", lambda ws: harness)

    events, _ = _run_to_completion(runtime, harness)
    call = next(e for e in events if e["type"] == "tool_call")
    assert call["args"] == {"raw": "not-json{"}
    assert len(_terminals(events)) == 1


def test_translate_exception_does_not_kill_the_run(runtime, monkeypatch):
    """翻译单条通知出错时必须只丢那条，不能让整个 run 失败。"""
    bad = note("tool/call", {"name": "read", "arguments": "{}"})

    class Exploding:
        method = "session.event"
        payload = {"event": {"type": "tool/call", "data": None}}  # data 非 dict -> 触发属性错误

    harness = FakeHarness(events=[bad, Exploding()])
    monkeypatch.setattr(runtime, "_build_harness", lambda ws: harness)

    events, _ = _run_to_completion(runtime, harness)
    assert len(_terminals(events)) == 1
    assert _terminals(events)[0]["status"] == "succeeded"


# ── 终态唯一性（最重要的契约）──


@pytest.mark.parametrize(
    "finish_reason,expected",
    [
        ("completed", "succeeded"),
        ("error", "failed"),
        ("max-tokens", "failed"),
        ("cancelled", "cancelled"),
        ("aborted", "cancelled"),
        ("something-unknown", "failed"),
    ],
)
def test_finish_reason_maps_to_terminal_status(runtime, monkeypatch, finish_reason, expected):
    harness = FakeHarness(finish_reason=finish_reason)
    monkeypatch.setattr(runtime, "_build_harness", lambda ws: harness)

    events, _ = _run_to_completion(runtime, harness)
    terminals = _terminals(events)
    assert len(terminals) == 1
    assert terminals[0]["status"] == expected
    # 终态必须在 base.py 声明的集合内，否则 session_service 无法定 run 状态
    assert terminals[0]["status"] in TERMINAL_STATUSES


def test_failed_finish_reason_emits_error_event(runtime, monkeypatch):
    """失败必须同时给出 error 事件，否则前端只看到 done 却不知道原因。"""
    harness = FakeHarness(finish_reason="error")
    monkeypatch.setattr(runtime, "_build_harness", lambda ws: harness)

    events, _ = _run_to_completion(runtime, harness)
    assert any(e["type"] == "error" for e in events)
    assert _terminals(events)[0]["status"] == "failed"


def test_harness_launch_failure_emits_exactly_one_terminal(runtime, monkeypatch):
    """DSH 起不来时必须发 error + 唯一 failed 终态，而不是静默挂住。"""

    def boom(ws):
        raise RuntimeError("dsh binary missing")

    monkeypatch.setattr(runtime, "_build_harness", boom)

    events: list[dict] = []
    done = threading.Event()

    def on_event(e):
        events.append(e)
        if e.get("type") == "finished":
            done.set()

    runtime.run("goal", Path("/tmp"), [], on_event)
    assert done.wait(10), events
    assert any(e["type"] == "error" and "DSH 启动失败" in e["message"] for e in events)
    assert len(_terminals(events)) == 1
    assert _terminals(events)[0]["status"] == "failed"


def test_run_exception_emits_exactly_one_terminal(runtime, monkeypatch):
    """运行期抛异常时仍要保证唯一终态。"""
    harness = FakeHarness(raise_on_run=RuntimeError("model exploded"))
    monkeypatch.setattr(runtime, "_build_harness", lambda ws: harness)

    events, _ = _run_to_completion(runtime, harness)
    assert len(_terminals(events)) == 1
    assert _terminals(events)[0]["status"] == "failed"
    assert any(e["type"] == "error" and "model exploded" in e["message"] for e in events)


def test_unclosed_steps_are_closed_before_terminal(runtime, monkeypatch):
    """流中断留下的未闭合 step 必须补 step_finished。

    否则前端步骤列表会永远停在 running。
    """
    harness = FakeHarness(events=[note("step/start", {"turn": 1, "step": 7})])
    monkeypatch.setattr(runtime, "_build_harness", lambda ws: harness)

    events, _ = _run_to_completion(runtime, harness)
    finished_steps = [e for e in events if e["type"] == "step_finished"]
    assert len(finished_steps) == 1
    assert finished_steps[0]["step"] == "第 7 步"
    # 补发必须发生在终态之前
    assert events.index(finished_steps[0]) < events.index(_terminals(events)[0])


def test_terminal_is_last_event(runtime, monkeypatch):
    """终态必须是最后一个事件。"""
    harness = FakeHarness(
        events=[
            note("step/start", {"turn": 1, "step": 1}),
            note("step/end", {"turn": 1, "step": 1}),
        ]
    )
    monkeypatch.setattr(runtime, "_build_harness", lambda ws: harness)

    events, _ = _run_to_completion(runtime, harness)
    assert events[-1]["type"] == "finished"


def test_terminal_emitted_even_when_callback_raises(runtime, monkeypatch):
    """on_event 自身抛异常时，仍必须发出终态。

    这是 `_execute` 最外层 finally 的职责：会话服务的回调可能因为
    数据库写入失败而抛异常，此时若不补终态，run 会永远停在非终态，
    前端一直等不到 done。
    """
    harness = FakeHarness(events=[note("step/start", {"turn": 1, "step": 1})])
    monkeypatch.setattr(runtime, "_build_harness", lambda ws: harness)

    events: list[dict] = []
    done = threading.Event()

    def exploding_on_event(e):
        # 记录但同时抛异常，模拟 session_service 落库失败
        events.append(e)
        if e.get("type") == "finished":
            done.set()
            return
        raise RuntimeError("db write failed")

    runtime.run("goal", Path("/tmp"), [], exploding_on_event)
    assert done.wait(10), f"回调抛异常后未收到终态: {events}"
    assert len(_terminals(events)) == 1


def test_terminal_emitted_when_translation_and_run_both_fail(runtime, monkeypatch):
    """翻译与 run 同时出错的极端情况下也不能丢终态。"""

    class ExplodingNotification:
        method = "session.event"
        payload = {"event": {"type": "tool/call", "data": None}}

    harness = FakeHarness(events=[ExplodingNotification()], raise_on_run=RuntimeError("boom"))
    monkeypatch.setattr(runtime, "_build_harness", lambda ws: harness)

    events, _ = _run_to_completion(runtime, harness)
    terminals = _terminals(events)
    assert len(terminals) == 1
    assert terminals[0]["status"] == "failed"


# ── 取消语义 ──


def test_cancel_emits_single_cancelled_terminal(runtime, monkeypatch):
    """取消必须产生恰好一个 cancelled 终态。"""
    gate = threading.Event()
    harness = FakeHarness(events=[note("step/start", {"turn": 1, "step": 1})], run_gate=gate)
    monkeypatch.setattr(runtime, "_build_harness", lambda ws: harness)

    events: list[dict] = []
    done = threading.Event()

    def on_event(e):
        events.append(e)
        if e.get("type") == "finished":
            done.set()

    handle = runtime.run("long task", Path("/tmp"), [], on_event)
    # 等 run 真正进入 harness（否则可能在起进程前就取消）
    deadline = time.time() + 5
    while not harness.entered and time.time() < deadline:
        time.sleep(0.01)

    handle.cancel()
    assert done.wait(10), events

    terminals = _terminals(events)
    assert len(terminals) == 1, f"取消后出现多个终态: {terminals}"
    assert terminals[0]["status"] == "cancelled"
    assert harness.closed is True


def test_cancel_before_run_starts_still_emits_terminal(runtime, monkeypatch):
    """在 harness 起来之前就取消，也必须发出终态，不能静默丢弃。"""
    gate = threading.Event()
    harness = FakeHarness(run_gate=gate)
    monkeypatch.setattr(runtime, "_build_harness", lambda ws: harness)

    events: list[dict] = []
    done = threading.Event()

    def on_event(e):
        events.append(e)
        if e.get("type") == "finished":
            done.set()

    handle = runtime.run("goal", Path("/tmp"), [], on_event)
    handle.cancel()  # 立即取消
    assert done.wait(10), events
    assert len(_terminals(events)) == 1
    assert _terminals(events)[0]["status"] in TERMINAL_STATUSES


def test_cancel_is_idempotent(runtime, monkeypatch):
    """重复 cancel 不得抛异常，也不得产生多个终态。"""
    gate = threading.Event()
    harness = FakeHarness(run_gate=gate)
    monkeypatch.setattr(runtime, "_build_harness", lambda ws: harness)

    events: list[dict] = []
    done = threading.Event()

    def on_event(e):
        events.append(e)
        if e.get("type") == "finished":
            done.set()

    handle = runtime.run("goal", Path("/tmp"), [], on_event)
    handle.cancel()
    handle.cancel()
    handle.cancel()
    assert done.wait(10), events
    assert len(_terminals(events)) == 1


def test_cancel_by_run_id(runtime, monkeypatch):
    """AgentRuntime.cancel(run_id) 必须能找到对应句柄。"""
    gate = threading.Event()
    harness = FakeHarness(run_gate=gate)
    monkeypatch.setattr(runtime, "_build_harness", lambda ws: harness)

    events: list[dict] = []
    done = threading.Event()

    def on_event(e):
        events.append(e)
        if e.get("type") == "finished":
            done.set()

    handle = runtime.run("goal", Path("/tmp"), [], on_event)
    runtime.cancel(handle.run_id)
    assert done.wait(10), events
    assert _terminals(events)[0]["status"] == "cancelled"


def test_cancel_unknown_run_id_is_noop(runtime):
    """取消不存在的 run 不能抛异常（前端可能对已结束的 run 发取消）。"""
    runtime.cancel("does-not-exist")


def test_cancelled_run_suppresses_further_notifications(runtime, monkeypatch):
    """取消后迟到的通知不得再产生事件（避免终态之后又冒出步骤）。

    闸门在 `_execute` 的 on_notification 闭包里（先查 handle.cancelled 再
    翻译），所以这里必须走真实的 run() 路径，不能直接调静态方法 _translate
    —— 那样会绕过闸门，测的就不是实际行为。

    做法：让 run() 阻塞在 gate 上；cancel() 会 close() 从而放行 gate，
    此时 run 继续执行并补发一条"迟到"通知。闭包必须把它拦下。
    """
    gate = threading.Event()
    late = note("step/start", {"turn": 2, "step": 9})

    class LateHarness(FakeHarness):
        """run() 在 gate 上阻塞；被 close() 放行后补发一条迟到通知。"""

        def run(self, goal, session_id=None, on_notification=None):
            self._notify = on_notification
            self._gate.wait(timeout=5)
            # 此时已被 cancel，模拟流里迟到的通知
            if on_notification is not None:
                on_notification(late)
            return FakeResult("completed")

    harness = LateHarness()
    harness._gate = gate
    monkeypatch.setattr(runtime, "_build_harness", lambda ws: harness)

    events: list[dict] = []
    done = threading.Event()

    def on_event(e):
        events.append(e)
        if e.get("type") == "finished":
            done.set()

    handle = runtime.run("goal", Path("/tmp"), [], on_event)
    deadline = time.time() + 5
    while not harness.entered and time.time() < deadline:
        time.sleep(0.01)

    handle.cancel()  # close() 会 set gate，让 run 继续走到迟到通知
    assert done.wait(10), events

    terminals = _terminals(events)
    assert len(terminals) == 1
    assert terminals[0]["status"] == "cancelled"
    # 迟到通知必须被闸门拦下，不能冒出终态之后的新步骤
    assert not [e for e in events if e.get("step") == "第 9 步"], (
        f"取消后仍产生了迟到事件: {[e for e in events if e.get('step') == '第 9 步']}"
    )
    # 终态必须是最后一个事件
    assert events[-1]["type"] == "finished"


def test_handle_is_removed_after_run(runtime, monkeypatch):
    """run 结束后句柄必须从注册表移除，避免内存泄漏。"""
    harness = FakeHarness()
    monkeypatch.setattr(runtime, "_build_harness", lambda ws: harness)

    events, handle = _run_to_completion(runtime, harness)
    # 终态后给线程一点时间走完 finally
    deadline = time.time() + 5
    while handle.run_id in runtime._handles and time.time() < deadline:
        time.sleep(0.01)
    assert handle.run_id not in runtime._handles


# ── 可用性判定（供 __init__ 降级）──


def test_is_available_reports_missing_model(monkeypatch):
    monkeypatch.setattr(mod, "DEFAULT_MODEL", "")
    ok, reason = DshAgentRuntime.is_available()
    assert ok is False
    assert "WORKSPACE_DSH_MODEL" in reason


def test_is_available_reports_missing_base_url(monkeypatch):
    monkeypatch.setattr(mod, "DEFAULT_MODEL", "m")
    monkeypatch.setattr(mod, "DEFAULT_BASE_URL", "")
    ok, reason = DshAgentRuntime.is_available()
    assert ok is False
    assert "WORKSPACE_DSH_BASE_URL" in reason


def test_is_available_reports_missing_dsh_home(monkeypatch):
    monkeypatch.setattr(mod, "DEFAULT_MODEL", "m")
    monkeypatch.setattr(mod, "DEFAULT_BASE_URL", "http://x")
    monkeypatch.setattr(mod, "DEFAULT_DSH_HOME", "")
    ok, reason = DshAgentRuntime.is_available()
    assert ok is False
    assert "WORKSPACE_DSH_HOME" in reason


def test_is_available_reports_missing_sdk(monkeypatch):
    import builtins

    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name == "deepseek_harness":
            raise ImportError("no module named deepseek_harness")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    ok, reason = DshAgentRuntime.is_available()
    assert ok is False
    assert "not importable" in reason


def test_is_available_true_when_fully_configured(monkeypatch, tmp_path):
    """配置齐全且 dsh 可定位时应报告可用。"""
    monkeypatch.setattr(mod, "DEFAULT_MODEL", "m")
    monkeypatch.setattr(mod, "DEFAULT_BASE_URL", "http://x")
    monkeypatch.setattr(mod, "DEFAULT_DSH_HOME", str(tmp_path))
    monkeypatch.setattr(mod.shutil, "which", lambda name: "/usr/local/bin/dsh")
    ok, reason = DshAgentRuntime.is_available()
    assert ok is True
    assert reason == "ok"


def test_is_available_finds_dsh_beside_interpreter(monkeypatch, tmp_path):
    """PATH 上没有 dsh 时，应能在解释器同级目录找到（venv 安装的常态）。

    刻意不能 resolve() 符号链接：venv 里 sys.executable 是指向基础解释器的
    符号链接，resolve 后会去 Homebrew Cellar 找 dsh 而找不到。
    """
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    (fake_bin / "dsh").write_text("#!/bin/sh\n")
    monkeypatch.setattr(mod, "DEFAULT_MODEL", "m")
    monkeypatch.setattr(mod, "DEFAULT_BASE_URL", "http://x")
    monkeypatch.setattr(mod, "DEFAULT_DSH_HOME", str(tmp_path))
    monkeypatch.setattr(mod.shutil, "which", lambda name: None)
    monkeypatch.setattr(mod.sys, "executable", str(fake_bin / "python"))
    monkeypatch.setattr(mod.sys, "prefix", str(tmp_path))

    ok, reason = DshAgentRuntime.is_available()
    assert ok is True, reason


def test_is_available_reports_missing_dsh_binary(monkeypatch, tmp_path):
    empty_bin = tmp_path / "bin"
    empty_bin.mkdir()
    monkeypatch.setattr(mod, "DEFAULT_MODEL", "m")
    monkeypatch.setattr(mod, "DEFAULT_BASE_URL", "http://x")
    monkeypatch.setattr(mod, "DEFAULT_DSH_HOME", str(tmp_path))
    monkeypatch.setattr(mod.shutil, "which", lambda name: None)
    monkeypatch.setattr(mod.sys, "executable", str(empty_bin / "python"))
    monkeypatch.setattr(mod.sys, "prefix", str(tmp_path))

    ok, reason = DshAgentRuntime.is_available()
    assert ok is False
    assert "dsh executable not found" in reason


# ── 纯函数 ──


@pytest.mark.parametrize(
    "raw,expected",
    [
        ('{"a":1}', {"a": 1}),
        ({"a": 1}, {"a": 1}),
        ("", {}),
        ("   ", {}),
        ("not-json", {"raw": "not-json"}),
        ("[1,2]", {"value": [1, 2]}),
        (None, {}),
        (123, {}),
    ],
)
def test_parse_arguments(raw, expected):
    assert mod._parse_arguments(raw) == expected


def test_parse_arguments_truncates_garbage():
    """无法解析的原文要有长度上限，避免把巨型脏数据塞进事件。"""
    out = mod._parse_arguments("x" * 5000)
    assert out["raw"] == "x" * 2000


def test_text_from_content_ignores_non_text_blocks():
    content = [
        {"type": "text", "text": "a"},
        {"type": "reasoning", "text": "ignored"},
        {"type": "tool-call", "id": "1", "name": "x", "arguments": "{}"},
        "not-a-dict",
        {"type": "text", "text": ""},
        {"type": "text", "text": "b"},
    ]
    assert mod._text_from_content(content) == "ab"


def test_text_from_content_handles_plain_string():
    assert mod._text_from_content("hello") == "hello"


def test_text_from_content_handles_garbage():
    assert mod._text_from_content(None) == ""
    assert mod._text_from_content(42) == ""


def test_tool_calls_from_content_extracts_calls():
    content = [
        {"type": "tool-call", "id": "c1", "name": "read", "arguments": '{"p":1}'},
        {"type": "text", "text": "x"},
    ]
    assert mod._tool_calls_from_content(content) == [
        {"id": "c1", "name": "read", "arguments": '{"p":1}'}
    ]


def test_tool_calls_from_content_handles_non_list():
    assert mod._tool_calls_from_content("x") == []


# ── 协议一致性 ──


def test_runtime_satisfies_agent_runtime_protocol():
    """DshAgentRuntime 必须是 base.AgentRuntime 的结构化子类型。

    __init__.py 依赖这个协议来切换运行时；不满足就会在运行期才炸。
    """
    from services.agent_runtime.base import AgentRuntime

    assert isinstance(DshAgentRuntime(), AgentRuntime)


def test_handle_satisfies_run_handle_protocol():
    from services.agent_runtime.base import RunHandle

    assert isinstance(DshRunHandle("rid", None), RunHandle)


# ── bash 权限模式 ──
# 决定 bash 能不能跑：workspace-write 在没有可用 OS 沙箱时会拒绝执行任何命令，
# 所以这里的不变量是"探测失败必须退回 danger-full-access，而不是让 bash 静默失效"。


@pytest.fixture(autouse=True)
def _reset_permission_mode_cache():
    mod.reset_permission_mode_cache()
    yield
    mod.reset_permission_mode_cache()


@pytest.mark.parametrize("mode", ["read-only", "workspace-write", "danger-full-access"])
def test_explicit_permission_mode_is_respected(monkeypatch, mode):
    monkeypatch.setattr(mod, "DEFAULT_PERMISSION_MODE", mode)
    # 显式配置时不应触发探测（探测会真的去跑 sandbox-exec）
    monkeypatch.setattr(mod, "_probe_sandbox_backend", lambda: pytest.fail("不应探测"))
    resolved, reason = mod.resolve_permission_mode()
    assert resolved == mode
    assert mode in reason


def test_auto_uses_workspace_write_when_sandbox_usable(monkeypatch):
    monkeypatch.setattr(mod, "DEFAULT_PERMISSION_MODE", "auto")
    monkeypatch.setattr(mod, "_probe_sandbox_backend", lambda: (True, "ok"))
    resolved, reason = mod.resolve_permission_mode()
    assert resolved == "workspace-write"
    assert "workspace-write" in reason


def test_auto_falls_back_to_danger_full_access_when_sandbox_unusable(monkeypatch):
    monkeypatch.setattr(mod, "DEFAULT_PERMISSION_MODE", "auto")
    monkeypatch.setattr(
        mod,
        "_probe_sandbox_backend",
        lambda: (False, "sandbox-exec 退出码 71: sandbox_apply: Operation not permitted"),
    )
    resolved, reason = mod.resolve_permission_mode()
    assert resolved == "danger-full-access"
    # 原因必须带探测细节，否则线上无从判断为什么没有隔离
    assert "sandbox_apply" in reason


def test_invalid_permission_mode_falls_back_to_auto(monkeypatch):
    monkeypatch.setattr(mod, "DEFAULT_PERMISSION_MODE", "yolo")
    monkeypatch.setattr(mod, "_probe_sandbox_backend", lambda: (True, "ok"))
    resolved, reason = mod.resolve_permission_mode()
    assert resolved == "workspace-write"
    assert "yolo" in reason


def test_probe_result_is_cached(monkeypatch):
    calls = []

    def counting_probe():
        calls.append(1)
        return False, "nope"

    monkeypatch.setattr(mod, "DEFAULT_PERMISSION_MODE", "auto")
    monkeypatch.setattr(mod, "_probe_sandbox_backend", counting_probe)
    mod.resolve_permission_mode()
    mod.resolve_permission_mode()
    mod.describe_bash_policy()
    assert len(calls) == 1


def test_real_probe_returns_bool_and_detail():
    """真探测只校验形状：不同宿主上可用性不同，不能断言取值。"""
    ok, detail = mod._probe_sandbox_backend()
    assert isinstance(ok, bool)
    assert isinstance(detail, str) and detail


def test_describe_bash_policy_shape(monkeypatch, tmp_path):
    monkeypatch.setattr(mod, "DEFAULT_PERMISSION_MODE", "auto")
    monkeypatch.setattr(mod, "DEFAULT_DSH_HOME", str(tmp_path))
    monkeypatch.setattr(mod, "_probe_sandbox_backend", lambda: (False, "unusable"))
    payload = mod.describe_bash_policy()
    assert payload["permission_mode"] == "danger-full-access"
    assert payload["sandbox_backend_usable"] is False
    # 没有 OS 沙箱时必须如实报告，不能让调用方以为有隔离
    assert payload["os_sandbox"] is False
    assert payload["guard"]["mode"] in ("off", "audit", "enforce")


# ── harness 环境注入 ──


class _CapturingHarness:
    def __init__(self, **kwargs):
        self.kwargs = kwargs


def _install_fake_sdk(monkeypatch):
    import sys
    import types

    module = types.ModuleType("deepseek_harness")
    module.DeepSeekHarness = _CapturingHarness
    monkeypatch.setitem(sys.modules, "deepseek_harness", module)


def test_build_harness_injects_permission_mode_and_guard(monkeypatch, tmp_path):
    _install_fake_sdk(monkeypatch)
    monkeypatch.setattr(mod, "DEFAULT_DSH_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(mod, "DEFAULT_PERMISSION_MODE", "danger-full-access")

    harness = DshAgentRuntime()._build_harness(tmp_path / "ws")

    env = harness.kwargs["env"]
    assert env["DSH_PERMISSION_MODE"] == "danger-full-access"
    # 闸门目录必须排在 PATH 最前，否则 DSH 解析到的仍是系统 bash
    assert env["PATH"].split(os.pathsep)[0] == str(tmp_path / "home" / "guard")
    assert env["WORKSPACE_DSH_GUARD_MODE"] in ("audit", "enforce")
    assert env["WORKSPACE_DSH_GUARD_DENY_FILE"].endswith("deny.patterns")
    assert (tmp_path / "home" / "guard" / "bash").is_file()


def test_build_harness_without_guard_leaves_path_untouched(monkeypatch, tmp_path):
    _install_fake_sdk(monkeypatch)
    monkeypatch.setattr(mod, "DEFAULT_DSH_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(mod, "DEFAULT_PERMISSION_MODE", "danger-full-access")
    monkeypatch.setattr(mod, "prepare_guard", lambda home, **kwargs: None)

    harness = DshAgentRuntime()._build_harness(tmp_path / "ws")

    env = harness.kwargs["env"]
    assert env["DSH_PERMISSION_MODE"] == "danger-full-access"
    assert "PATH" not in env
    assert "WORKSPACE_DSH_GUARD_MODE" not in env


def test_build_harness_passes_reasoning_effort(monkeypatch, tmp_path):
    """本地 vLLM 只接受 low；漏传会退回 SDK 默认 high 并被端点拒绝。"""
    _install_fake_sdk(monkeypatch)
    monkeypatch.setattr(mod, "DEFAULT_DSH_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(mod, "DEFAULT_REASONING_EFFORT", "low")
    harness = DshAgentRuntime()._build_harness(tmp_path / "ws")
    assert harness.kwargs["reasoning_effort"] == "low"


def test_tool_result_name_is_backfilled_from_call_id(runtime, monkeypatch):
    """DSH 的 tool/result 不带 name；不按 call_id 回填，UI 只能显示一串 id。"""
    harness = FakeHarness(
        events=[
            note("step/start", {"turn": 1, "step": 1}),
            note("tool/call", {"turn": 1, "step": 1, "name": "bash", "callId": "c1", "arguments": "{}"}),
            note(
                "tool/result",
                {
                    "turn": 1,
                    "step": 1,
                    "callId": "c1",
                    "message": {"content": [{"type": "text", "text": "ok"}], "isError": False},
                },
            ),
            note("step/end", {"turn": 1, "step": 1}),
        ]
    )
    monkeypatch.setattr(runtime, "_build_harness", lambda ws: harness)

    events, _ = _run_to_completion(runtime, harness)
    result = next(e for e in events if e["type"] == "tool_result")
    assert result["name"] == "bash"
    assert result["call_id"] == "c1"


def test_tool_result_keeps_explicit_name(runtime, monkeypatch):
    """payload 自带 name 时以 payload 为准，不被回填覆盖。"""
    harness = FakeHarness(
        events=[
            note("tool/call", {"turn": 1, "step": 1, "name": "bash", "callId": "c1", "arguments": "{}"}),
            note(
                "tool/result",
                {
                    "turn": 1,
                    "step": 1,
                    "callId": "c1",
                    "name": "read",
                    "message": {"content": [{"type": "text", "text": "ok"}]},
                },
            ),
        ]
    )
    monkeypatch.setattr(runtime, "_build_harness", lambda ws: harness)

    events, _ = _run_to_completion(runtime, harness)
    result = next(e for e in events if e["type"] == "tool_result")
    assert result["name"] == "read"


# ── 非零退出码 ──


@pytest.mark.parametrize(
    "text,expected",
    [
        ("[exit code: 3]", True),
        ("boom\n[stderr]\nfailed\n[exit code: 126]", True),
        ("ok\n[exit code: 0]", False),
        ("[status: completed, exit code: 1]", False),
        ("日志里提到 [exit code: 9] 但后面还有内容", False),
        ("", False),
    ],
)
def test_nonzero_exit_detection(text, expected):
    assert mod._has_nonzero_exit(text) is expected


def test_nonzero_exit_marks_tool_result_as_error(runtime, monkeypatch):
    """DSH 对非零退出码不给 isError；不修正，被拦下的命令在前端显示成成功。"""
    harness = FakeHarness(
        events=[
            note("tool/call", {"turn": 1, "step": 1, "name": "bash", "callId": "c1", "arguments": "{}"}),
            note(
                "tool/result",
                {
                    "turn": 1,
                    "step": 1,
                    "callId": "c1",
                    "message": {
                        "content": [{"type": "text", "text": "[stderr]\nblocked\n[exit code: 126]"}],
                        "isError": False,
                    },
                },
            ),
        ]
    )
    monkeypatch.setattr(runtime, "_build_harness", lambda ws: harness)

    events, _ = _run_to_completion(runtime, harness)
    result = next(e for e in events if e["type"] == "tool_result")
    assert result["is_error"] is True


def test_zero_exit_keeps_tool_result_successful(runtime, monkeypatch):
    harness = FakeHarness(
        events=[
            note(
                "tool/result",
                {
                    "turn": 1,
                    "step": 1,
                    "callId": "c1",
                    "message": {"content": [{"type": "text", "text": "hello\n[exit code: 0]"}]},
                },
            ),
        ]
    )
    monkeypatch.setattr(runtime, "_build_harness", lambda ws: harness)

    events, _ = _run_to_completion(runtime, harness)
    result = next(e for e in events if e["type"] == "tool_result")
    assert result["is_error"] is False
