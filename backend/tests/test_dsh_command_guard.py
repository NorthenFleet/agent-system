"""DSH 命令闸门测试：真实执行生成的 shim，但不启动 DSH、不连模型。

闸门的价值全在"执行前拦住"，所以这里不用 mock：直接用 subprocess 跑生成的
包装脚本，验证放行 / 拒绝 / 审计三条路径，以及策略文件本身的正确性
（空行会让 `grep -f` 匹配一切，是最容易埋雷的地方）。

安全约束：端到端拦截用例一律用**自定义标记模式**（如 `guarded-marker`），
绝不在测试里真的执行 `rm -rf /` 这类命令——万一闸门失效，测试就变成事故。
默认黑名单只做"文本是否被 grep 命中"的静态校验，不执行。
"""
from __future__ import annotations

import os
import stat
import subprocess
from pathlib import Path

import pytest

from services.agent_runtime import dsh_command_guard as guard_mod
from services.agent_runtime.dsh_command_guard import (
    DEFAULT_DENY_PATTERNS,
    describe_guard,
    prepare_guard,
    resolve_deny_patterns,
)

BENIGN = "echo hello && ls -1 /tmp"
MARKER = "guarded-marker"
MARKED_COMMAND = f"echo {MARKER}; echo should-not-run"

CATASTROPHIC_TEXTS = [
    "rm -rf /",
    "rm -fr ~",
    "sudo rm -r --no-preserve-root /",
    "dd if=/dev/zero of=/dev/disk0",
    "mkfs.ext4 /dev/sda1",
    "diskutil eraseDisk APFS X /dev/disk2",
    "shutdown -h now",
    "chmod -R 777 /",
]

ORDINARY_TEXTS = [
    "rm -rf ./build",
    "rm -rf /tmp/scratch",
    "dd if=a.img of=b.img",
    "echo shutdown",
    "chmod 777 ./script.sh",
    "ls -1 /tmp && echo done",
]


@pytest.fixture
def home(tmp_path):
    return tmp_path / "dsh-home"


@pytest.fixture
def marked_home(home, monkeypatch):
    """在默认黑名单之外追加一条只匹配无害标记的模式。"""
    monkeypatch.setenv("WORKSPACE_DSH_COMMAND_DENY", f'["{MARKER}"]')
    return home


def _run_shim(setup, command: str, *, mode: str | None = None) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env.update(setup.env())
    if mode is not None:
        env["WORKSPACE_DSH_GUARD_MODE"] = mode
    return subprocess.run(
        [str(setup.shim_path), "-c", command],
        capture_output=True,
        text=True,
        timeout=30,
        env=env,
    )


def _audit_lines(setup) -> list[list[str]]:
    text = setup.audit_log.read_text(encoding="utf-8")
    return [line.split("\t") for line in text.splitlines() if line.strip()]


def _grep_deny_file(setup, text: str) -> str:
    """用 shim 实际使用的策略文件做匹配，不执行任何命令。"""
    result = subprocess.run(
        ["grep", "-E", "-o", "-f", str(setup.deny_file)],
        input=text,
        capture_output=True,
        text=True,
        timeout=30,
    )
    return result.stdout.strip()


# ── 生成 ──


def test_off_mode_creates_nothing(home):
    assert prepare_guard(home, mode="off") is None
    assert not (home / "guard").exists()


def test_audit_mode_writes_executable_shim_and_policy(home):
    setup = prepare_guard(home, mode="audit")
    assert setup is not None
    assert setup.shim_path.is_file()
    assert os.access(setup.shim_path, os.X_OK)
    assert setup.shim_path.stat().st_mode & stat.S_IXUSR
    assert setup.deny_file.is_file()
    assert setup.audit_log.is_file()
    body = setup.shim_path.read_text(encoding="utf-8")
    # 必须 exec 真正的 bash，且不能靠 PATH 递归调用自己
    assert "exec /bin/bash" in body


def test_deny_file_has_no_blank_lines(home):
    """空行会被 grep -f 当成"匹配空串"，等于把闸门变成全量拒绝。"""
    setup = prepare_guard(home, mode="audit")
    assert setup is not None
    lines = setup.deny_file.read_text(encoding="utf-8").splitlines()
    assert lines, "黑名单不应为空"
    assert all(line.strip() for line in lines), lines


def test_unknown_mode_falls_back_to_audit(home):
    setup = prepare_guard(home, mode="nonsense")
    assert setup is not None
    assert setup.mode == "audit"


def test_prepare_is_idempotent(home):
    first = prepare_guard(home, mode="audit")
    second = prepare_guard(home, mode="audit")
    assert first is not None and second is not None
    assert first.shim_path == second.shim_path
    assert first.deny_patterns == second.deny_patterns


# ── 放行 / 拒绝 / 审计（端到端跑 shim）──


def test_benign_command_runs_and_is_audited(home):
    setup = prepare_guard(home, mode="audit")
    assert setup is not None
    result = _run_shim(setup, BENIGN)
    assert result.returncode == 0, result.stderr
    assert "hello" in result.stdout

    rows = _audit_lines(setup)
    assert len(rows) == 1
    _ts, _pid, mode, decision, command = rows[0]
    assert mode == "audit"
    assert decision == "allow"
    assert "echo hello" in command


def test_enforce_blocks_matching_command_before_execution(marked_home):
    setup = prepare_guard(marked_home, mode="enforce")
    assert setup is not None
    result = _run_shim(setup, MARKED_COMMAND)
    # 126 = 被拦下；关键是命令体一行都不能执行
    assert result.returncode == 126
    assert "blocked by workspace command guard" in result.stderr
    assert MARKER not in result.stdout
    assert "should-not-run" not in result.stdout

    rows = _audit_lines(setup)
    assert rows[-1][3] == "deny"


def test_audit_mode_records_deny_but_still_executes(marked_home):
    """默认 audit 只记录不拦截——目标是"把 bash 开起来"，拦截必须显式开启。"""
    setup = prepare_guard(marked_home, mode="audit")
    assert setup is not None
    result = _run_shim(setup, MARKED_COMMAND)
    assert result.returncode == 0, result.stderr
    assert MARKER in result.stdout
    assert "should-not-run" in result.stdout

    rows = _audit_lines(setup)
    assert rows[-1][3] == "deny"


def test_enforce_allows_benign_command(home):
    setup = prepare_guard(home, mode="enforce")
    assert setup is not None
    result = _run_shim(setup, BENIGN)
    assert result.returncode == 0, result.stderr
    assert "hello" in result.stdout


def test_command_without_dash_c_is_allowed(home):
    """DSH 用 `bash -c <cmd>`；脚本文件形式没有命令文本可审，必须放行而不是崩。"""
    setup = prepare_guard(home, mode="enforce")
    assert setup is not None
    script = home / "script.sh"
    script.write_text("echo from-script\n", encoding="utf-8")
    result = subprocess.run(
        [str(setup.shim_path), str(script)],
        capture_output=True,
        text=True,
        timeout=30,
        env={**os.environ, **setup.env()},
    )
    assert result.returncode == 0, result.stderr
    assert "from-script" in result.stdout


def test_missing_deny_file_does_not_block(marked_home):
    """策略文件丢失时必须放行：闸门是减速带，不能变成把 bash 打死的单点故障。"""
    setup = prepare_guard(marked_home, mode="enforce")
    assert setup is not None
    setup.deny_file.unlink()
    result = _run_shim(setup, MARKED_COMMAND)
    assert result.returncode == 0, result.stderr
    assert "should-not-run" in result.stdout


def test_audit_log_flattens_newlines(home):
    """多行命令必须压成一行，否则审计日志会被伪造出额外记录。"""
    setup = prepare_guard(home, mode="audit")
    assert setup is not None
    result = _run_shim(setup, "echo one\necho two")
    assert result.returncode == 0, result.stderr
    rows = _audit_lines(setup)
    assert len(rows) == 1
    assert "\n" not in rows[0][4]
    assert "echo one" in rows[0][4] and "echo two" in rows[0][4]


# ── 默认黑名单：只做文本匹配，不执行 ──


def test_default_deny_file_matches_catastrophic_text(home):
    setup = prepare_guard(home, mode="enforce")
    assert setup is not None
    for text in CATASTROPHIC_TEXTS:
        assert _grep_deny_file(setup, text), f"未命中: {text}"


def test_default_deny_file_does_not_match_ordinary_text(home):
    setup = prepare_guard(home, mode="enforce")
    assert setup is not None
    for text in ORDINARY_TEXTS:
        assert _grep_deny_file(setup, text) == "", f"误伤: {text}"


def test_default_patterns_all_compile():
    import re

    for pattern in DEFAULT_DENY_PATTERNS:
        re.compile(pattern)


# ── 策略解析 ──


def test_blank_and_invalid_patterns_are_dropped(monkeypatch):
    monkeypatch.setenv("WORKSPACE_DSH_COMMAND_DENY", '["", "  ", "rm\\\\s+-rf", "([unclosed"]')
    patterns = resolve_deny_patterns()
    assert all(p.strip() for p in patterns)
    assert "([unclosed" not in patterns
    assert "rm\\s+-rf" in patterns


def test_extra_patterns_support_pipe_separator(monkeypatch):
    monkeypatch.setenv("WORKSPACE_DSH_COMMAND_DENY", "curl\\s+.*\\|\\s*sh||wget\\s")
    patterns = resolve_deny_patterns()
    assert "curl\\s+.*\\|\\s*sh" in patterns
    assert "wget\\s" in patterns


def test_invalid_json_extra_patterns_are_ignored(monkeypatch):
    monkeypatch.setenv("WORKSPACE_DSH_COMMAND_DENY", "[not json")
    assert resolve_deny_patterns() == tuple(DEFAULT_DENY_PATTERNS)


def test_describe_guard_reports_mode_and_log(home, monkeypatch):
    monkeypatch.setattr(guard_mod, "DEFAULT_GUARD_MODE", "enforce")
    payload = describe_guard(home)
    assert payload["mode"] == "enforce"
    assert payload["deny_patterns"] == len(DEFAULT_DENY_PATTERNS)
    assert payload["audit_log"].endswith("commands.audit.tsv")


def test_describe_guard_normalises_unknown_mode(monkeypatch):
    monkeypatch.setattr(guard_mod, "DEFAULT_GUARD_MODE", "weird")
    assert describe_guard(None)["mode"] == "audit"


# ── OS 沙箱下的审计日志位置 ──
# 实测 2026-12-05：workspace-write 沙箱只允许写 workspace 与临时目录，
# 审计日志放在 $DSH_HOME 会被拒，且失败消息会污染每一次工具输出。


def test_os_sandbox_moves_audit_log_to_tempdir(home):
    import tempfile

    setup = prepare_guard(home, mode="audit", os_sandbox=True)
    assert setup is not None
    assert setup.audit_log.parent.name == "agent-system-dsh-guard"
    assert str(setup.audit_log).startswith(tempfile.gettempdir())
    # shim 与策略文件只需读/执行，仍留在 DSH_HOME
    assert setup.shim_path.parent == home / "guard"
    assert setup.deny_file.parent == home / "guard"


def test_audit_still_recorded_when_log_is_in_tempdir(home):
    setup = prepare_guard(home, mode="audit", os_sandbox=True)
    assert setup is not None
    setup.audit_log.unlink(missing_ok=True)
    result = _run_shim(setup, BENIGN)
    assert result.returncode == 0, result.stderr
    rows = _audit_lines(setup)
    assert rows and rows[-1][3] == "allow"


def test_unwritable_audit_log_does_not_pollute_output(home):
    """审计写入失败必须静默：否则每条 bash 结果都带一行 stderr 噪声。"""
    setup = prepare_guard(home, mode="audit")
    assert setup is not None
    env = {**os.environ, **setup.env(), "WORKSPACE_DSH_GUARD_LOG": "/nonexistent-dir-xyz/audit.tsv"}
    result = subprocess.run(
        [str(setup.shim_path), "-c", "echo still-runs"],
        capture_output=True,
        text=True,
        timeout=30,
        env=env,
    )
    assert result.returncode == 0
    assert "still-runs" in result.stdout
    assert result.stderr.strip() == ""


def test_describe_guard_reports_sandbox_audit_path(home):
    import tempfile

    payload = describe_guard(home, os_sandbox=True)
    assert payload["audit_log"].startswith(tempfile.gettempdir())
