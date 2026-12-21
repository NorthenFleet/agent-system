import asyncio
import json
import os
from pathlib import Path
import shlex
import sys
import tempfile
import pytest
from services import orca_runtime as orca

ARGS = ["agent","--agent","inspector","--session-key","command-center-test-v1-step-1-a1",
        "--message-file","-","--json","--timeout","30"]

@pytest.fixture
def root(monkeypatch):
    # macOS sockaddr_un has only 104 bytes; pytest's tmp_path can exceed it.
    with tempfile.TemporaryDirectory(dir="/tmp",prefix="m-orca-") as folder:
        base = Path(folder)
        (base/"jobs").mkdir(mode=0o700)
        monkeypatch.setattr(orca, "BASE", base)
        yield base


def test_explicit_switch_and_private_directory(root):
    assert not orca.enabled()
    flag = root/"enabled"
    flag.write_text("v1\n")
    flag.chmod(0o600)
    assert orca.enabled()
    flag.chmod(0o666)
    with pytest.raises(RuntimeError):
        orca.enabled()


@pytest.mark.parametrize("bad", [
    ["sh","-c","id"], ARGS+["--deliver"], ARGS+["--agent","other"],
    [s if s!="-" else "/etc/passwd" for s in ARGS],
    [s if s!="inspector" else "--local" for s in ARGS],
    [s if s!="inspector" else "x; echo BAD" for s in ARGS],
    [s if s!="command-center-test-v1-step-1-a1" else "main" for s in ARGS],
    ["agent","exec","--json","--message-file","-","--timeout","30"],
])
def test_reject_non_agent_or_ambiguous_flags(bad):
    with pytest.raises(ValueError):
        orca._validate(bad)


def test_private_exchange_and_receipt(monkeypatch, root):
    raw = b'secret & $(do not run)\n'
    calls = []
    async def mock_cli(*args):
        calls.append(args)
        assert raw.decode().strip() not in str(args)
        if args[1]=="close":
            return {}
        cmd = shlex.split(args[args.index("--command")+1])
        assert cmd[0]=="exec" and len(cmd[-1]) == 32
        async def peer():
            reader, writer = await asyncio.open_unix_connection(root/"jobs"/(cmd[-1]+".sock"))
            req = json.loads(await reader.readline())
            assert req["args"] == ARGS and req["prompt"] == raw.decode()
            writer.write(b'{"state":"running"}\n{"state":"exited","returncode":17,"stdout":"ok","stderr":"failed"}\n')
            await writer.drain()
            writer.close()
        asyncio.create_task(peer())
        return {"terminal":{"handle":"term_123","tabId":"abcd","processId":os.getpid(),"executionHostId":"local"}}
    monkeypatch.setattr(orca,"_cli",mock_cli)
    result = asyncio.run(orca.run(ARGS,raw,4))
    assert result.returncode == 17 and result.stdout == b"ok" and result.stderr==b"failed"
    assert result.receipt["terminal"]=="term_123" and result.receipt["exit_code"]==17
    assert calls[-1][:2] == ("terminal","close")
    assert not list((root/"jobs").glob("*.sock"))
    receipt, = (root/"jobs").glob("*.json")
    assert "secret" not in receipt.read_text() and json.loads(receipt.read_text()) == result.receipt


def test_wrong_execution_host_is_not_dispatched(monkeypatch,root):
    async def wrong(*args):
        return {"terminal":{"executionHostId":"other","handle":"term_bad","processId":os.getpid()}}
    monkeypatch.setattr(orca,"_cli",wrong)
    with pytest.raises(RuntimeError):
        asyncio.run(orca.run(ARGS,b"private",2))
    receipt, = (root/"jobs").glob("*.json")
    assert json.loads(receipt.read_text())["state"]=="dispatch_failed"
    assert not list((root/"jobs").glob("*.sock"))


def test_timeout_before_handshake(monkeypatch,root):
    async def stalled(*args):
        await asyncio.sleep(5)
    monkeypatch.setattr(orca,"_cli",stalled)
    with pytest.raises(TimeoutError):
        asyncio.run(orca.run(ARGS,b"private",0.1))
    receipt, = (root/"jobs").glob("*.json")
    assert json.loads(receipt.read_text())["state"]=="timeout"


def test_only_terminal_or_its_direct_child_may_receive_task():
    assert orca._from_terminal(os.getpid(),os.getppid())
    assert orca._from_terminal(os.getpid(),os.getpid())
    assert not orca._from_terminal(os.getpid(),os.getpid()+1)
    assert not orca._from_terminal(os.getpid(),-1)


def test_missing_receipt_cannot_complete(monkeypatch,root):
    async def cli(*args):
        if args[1]=="close":
            return {}
        job=shlex.split(args[args.index("--command")+1])[-1]
        async def peer():
            r,w = await asyncio.open_unix_connection(root/"jobs"/(job+".sock"))
            await r.readline()
            w.write(b'{"state":"running"}\n')
            await w.drain()
            w.close()
        asyncio.create_task(peer())
        return {"terminal":{"handle":"term_123","processId":os.getpid(),"executionHostId":"local"}}
    monkeypatch.setattr(orca,"_cli",cli)
    with pytest.raises(RuntimeError,match="disconnected"):
        asyncio.run(orca.run(ARGS,b"test",3))
    receipt, = (root/"jobs").glob("*.json")
    assert json.loads(receipt.read_text())["state"]=="interrupted"
