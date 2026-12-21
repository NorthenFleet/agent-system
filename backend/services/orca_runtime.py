"""Dispatch approved mini agent turns through the local Orca terminal runtime.

The only text sent to a terminal is a fixed, quoted launcher and a random job
ID. The task travels over a private, single-use Unix socket after the terminal
PID has been authenticated. Terminal creation alone is never a completion.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shlex
import signal
import socket
import stat
import struct
import subprocess
import sys
import tempfile
import uuid

BASE = Path.home()/".mini-orca"
CLI = Path.home()/"Applications/Orca.app/Contents/Resources/bin/orca"
NODE = "/opt/homebrew/opt/node@26/bin/node"
OPENCLAW = "/opt/homebrew/lib/node_modules/@qingchencloud/openclaw-zh/dist/index.js"
LIMIT = 32 * 1024 * 1024


@dataclass
class Result:
    returncode: int
    stdout: bytes
    stderr: bytes
    receipt: dict


def _private(path, *, directory=True):
    st = path.lstat()
    kind = stat.S_ISDIR if directory else stat.S_ISREG
    if not kind(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077:
        raise RuntimeError("Unsafe mini Orca storage permissions")


def enabled() -> bool:
    flag = BASE/"enabled"
    if not os.path.lexists(flag):
        return False
    _private(BASE)
    _private(flag, directory=False)
    if flag.read_bytes() != b"v1\n":
        raise RuntimeError("Invalid Orca configuration")
    return True


def _validate(args):
    # Match the two internal command builders. No shell, interactive commands,
    # arbitrary files, delivery flags, extra switches or unscoped agent sessions.
    if not isinstance(args,list) or not args or args[0] != "agent" or not all(isinstance(s,str) for s in args):
        raise ValueError("Expected mini agent turn")
    isolated = args[1:2] == ["exec"]
    flags = {"--config","--cwd","--code-mode"} if isolated else {"--agent","--session-key"}
    required = flags | {"--json","--message-file","--timeout"}
    if isolated:
        required.add("--model")
    opts = {}
    seq = iter(args[2 if isolated else 1:])
    for key in seq:
        if key in opts or key not in required | {"--model","--thinking"}:
            raise ValueError("Unapproved Orca option")
        value = "true" if key == "--json" else next(seq, "")
        if not value or "\0" in value or (value.startswith("-") and key != "--message-file"):
            raise ValueError("Invalid Orca option")
        opts[key] = value
    if not required <= opts.keys() or opts["--message-file"] != "-" or not re.fullmatch(r"[1-9][0-9]{0,5}",opts["--timeout"]):
        raise ValueError("Invalid agent request")
    if isolated:
        cfg = Path(opts["--config"])
        if (opts["--code-mode"] != "direct" or cfg.name != "config.json"
                or not cfg.is_absolute() or not cfg.parent.name.startswith("command-isolated-")
                or not Path(opts["--cwd"]).is_absolute() or not Path(opts["--cwd"]).is_dir()):
            raise ValueError("Expected isolated mini workspace")
        _private(cfg.parent)
    elif (not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,127}",opts["--agent"])
          or not re.fullmatch(r"command-center-[a-zA-Z0-9_.-]{1,165}",opts["--session-key"])):
        raise ValueError("Expected command-center session")
    return opts


def _environment():
    # No inheritance of API credentials, pairing tokens, gateway overrides,
    # PYTHONPATH or NODE_OPTIONS from a launch agent or interactive shell.
    return {"HOME":str(Path.home()),"LANG":"en_US.UTF-8","SHELL":"/bin/zsh",
            "PATH":"/opt/homebrew/opt/node@26/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin",
            "USER":Path.home().name, "LOGNAME":Path.home().name}


async def _cli(*args):
    env = dict(_environment(), ORCA_USER_DATA_PATH=str(BASE/"runtime"), ORCA_SERVE_RUNTIME="orcad",
               ORCA_TELEMETRY_DISABLED="1", DO_NOT_TRACK="1")
    proc = await asyncio.create_subprocess_exec(str(CLI),*args,"--environment","local","--json",
                    cwd=BASE/"bridge",env=env,stdin=asyncio.subprocess.DEVNULL,
                    stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.DEVNULL)
    try:
        out,_ = await asyncio.wait_for(proc.communicate(), 15)
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
    if proc.returncode:
        raise RuntimeError("Local Orca CLI request failed")
    msg = json.loads(out)
    if msg.get("ok") is not True:
        raise RuntimeError("Orca did not acknowledge the request")
    return msg["result"]


def _peer_pid(writer):
    sock = writer.get_extra_info("socket")
    if sys.platform == "darwin":
        return sock.getsockopt(0,2)  # SOL_LOCAL, LOCAL_PEERPID
    return struct.unpack("3i",sock.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))[0]


def _from_terminal(peer, terminal):
    # Some PTYs run the command as a direct child of the login shell.
    # Verify parentage with the OS, never with metadata supplied by a client.
    if type(terminal) is not int or terminal <= 1 or peer <= 1:
        return False
    if peer == terminal:
        return True
    parent = subprocess.check_output(["/bin/ps","-p",str(peer),"-o","ppid="],timeout=2)
    return int(parent.strip()) == terminal


def _encode(value):
    return (json.dumps(value,ensure_ascii=False)+"\n").encode()


async def _read(reader):
    line = await reader.readline()
    if not line:
        raise RuntimeError("Orca terminal disconnected before receipt")
    return json.loads(line)


def _record(receipt, state, **fields):
    receipt.update(state=state, updated_at=datetime.now(timezone.utc).isoformat(), **fields)
    path = BASE/"jobs"/(receipt["id"]+".json")
    with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as f:
        f.write(_encode(receipt))
    os.replace(f.name,path)


async def _close(terminal):
    try:
        await _cli("terminal","close","--terminal",terminal["handle"],"--tab")
        return True
    except Exception:
        return False


async def run(args: list[str], prompt: bytes, timeout_seconds: float) -> Result:
    opts = _validate(args)
    if len(prompt)>4*1024*1024 or not prompt.strip():
        raise ValueError("Agent prompt outside budget")
    _private(BASE)
    _private(BASE/"jobs")
    job = uuid.uuid4().hex
    path = BASE/"jobs"/(job+".sock")
    receipt = {"id":job,"runtime":"orca","host":"local","created_at":datetime.now(timezone.utc).isoformat()}
    if "--session-key" in opts:
        receipt["session_key"] = opts["--session-key"]
    _record(receipt,"dispatching")
    conn = asyncio.get_running_loop().create_future()

    def accept(reader,writer):
        if conn.done():
            writer.close()
        else:
            conn.set_result((reader,writer))

    term = writer = server = None
    sent = False
    try:
        async with asyncio.timeout(timeout_seconds):
            server = await asyncio.start_unix_server(accept,path=str(path),limit=LIMIT)
            command = "exec "+shlex.join([sys.executable,"-I","-S","-B",str(Path(__file__).resolve()),job])
            created = await _cli("terminal","create","--worktree","path:"+str(BASE/"bridge"),
                                 "--title","mini-"+job,"--command",command)
            t = created["terminal"]
            if t.get("executionHostId") != "local" or not t.get("handle") or not t.get("processId"):
                raise RuntimeError("Unexpected Orca terminal identity")
            term = t
            _record(receipt,"created",terminal=t["handle"],tab=t.get("tabId"))
            reader,writer = await asyncio.wait_for(conn,10)
            peer = _peer_pid(writer)
            if not await asyncio.to_thread(_from_terminal,peer,t["processId"]):
                raise RuntimeError(f"Orca terminal peer PID mismatch ({peer} vs {t['processId']})")
            writer.write(_encode({"args":args,"prompt":prompt.decode()}))
            sent = True
            await writer.drain()
            if (await _read(reader)).get("state") != "running":
                raise RuntimeError("Agent did not start")
            _record(receipt,"running",started_at=datetime.now(timezone.utc).isoformat())
            msg = await _read(reader)
            if (msg.get("state") != "exited" or type(msg.get("returncode")) is not int
                    or not isinstance(msg.get("stdout"),str) or not isinstance(msg.get("stderr"),str)):
                raise RuntimeError("Missing Orca agent exit receipt")
            code = msg["returncode"]
            _record(receipt,"exited",exit_code=code)
            return Result(code,msg["stdout"].encode(),msg["stderr"].encode(),receipt)
    except BaseException as exc:
        state = ("cancelled" if isinstance(exc,asyncio.CancelledError) else
                 "timeout" if isinstance(exc,TimeoutError) else "interrupted" if sent else "dispatch_failed")
        _record(receipt,state)
        if sent:
            # Closing our write side asks the launcher to stop its local process
            # group. This never claims a gateway-side turn was cancelled.
            try:
                writer.write_eof()
                await asyncio.wait_for(reader.read(),3)
            except (Exception,asyncio.CancelledError):
                pass
        raise
    finally:
        if conn.done() and not conn.cancelled():
            conn.result()[1].close()
        if server:
            server.close()
            await server.wait_closed()
            path.unlink(missing_ok=True)
        if term is not None:
            closed = await _close(term)
            _record(receipt,receipt["state"],terminal_closed=closed)


async def _bounded(stream,maximum):
    data = bytearray()
    while chunk := await stream.read(65536):
        data.extend(chunk)
        if len(data)>maximum:
            raise ValueError("Agent output outside budget")
    return data.decode("utf-8",errors="replace")


async def _execute(args,prompt,reader,writer):
    opts = _validate(args)
    if not prompt.strip() or len(prompt)>4194304:
        raise ValueError("Invalid agent prompt")
    # 'agent exec' recognizes '-' as stdin. Ordinary 'agent' opens a filename.
    # Use an unlinked descriptor so neither mode puts the prompt in argv.
    if args[1] != "exec":
        args[args.index("--message-file")+1] = "/dev/fd/0"
    with tempfile.TemporaryFile(mode="w+b",dir=BASE/"jobs") as f:
        f.write(prompt)
        f.seek(0)
        proc = await asyncio.create_subprocess_exec(
            NODE, OPENCLAW, *args, stdin=f, cwd=BASE/"bridge", env=_environment(),
            start_new_session=True, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    tasks = []
    try:
        writer.write(_encode({"state":"running"}))
        await writer.drain()
        async def collect():
            out,err = await asyncio.gather(_bounded(proc.stdout,4_194_304),_bounded(proc.stderr,1_048_576))
            return {"state":"exited","stdout":out,"stderr":err,"returncode":await proc.wait()}
        done = asyncio.create_task(collect())
        disconnect = asyncio.create_task(reader.read(1))
        tasks = [done,disconnect]
        completed,_ = await asyncio.wait(tasks,timeout=int(opts["--timeout"])+5,return_when=asyncio.FIRST_COMPLETED)
        if done in completed and disconnect not in completed:
            writer.write(_encode(done.result()))
            await writer.drain()
    finally:
        for task in tasks:
            task.cancel()
        if proc.returncode is None:
            try:
                os.killpg(proc.pid,signal.SIGKILL)
            except ProcessLookupError:
                pass
            await proc.wait()
        await asyncio.gather(*tasks,return_exceptions=True)


async def _launcher(job):
    os.umask(0o077)
    _private(BASE)
    _private(BASE/"jobs")
    if not re.fullmatch("[0-9a-f]{32}",job) or Path.cwd() != BASE/"bridge":
        raise ValueError("Invalid launcher context")
    reader,writer = await asyncio.open_unix_connection(BASE/"jobs"/(job+".sock"),limit=LIMIT)
    try:
        msg = await asyncio.wait_for(_read(reader),20)
        await _execute(msg["args"],msg["prompt"].encode(),reader,writer)
        # Keep the tab alive until the caller has consumed the actual receipt.
        await asyncio.wait_for(reader.read(1),20)
    finally:
        writer.close()
        await writer.wait_closed()


if __name__ == "__main__":
    try:
        signal.signal(signal.SIGHUP,signal.default_int_handler)
        signal.signal(signal.SIGTERM,signal.default_int_handler)
        asyncio.run(_launcher(sys.argv[1]))
    except BaseException:
        # Never echo request data or provider errors into a terminal preview.
        sys.exit(1)
