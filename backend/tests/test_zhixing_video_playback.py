"""Only temporary owner archives and mocked codecs. No device, network or live store."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import subprocess
from types import SimpleNamespace

import pytest

from services import zhixing_video_playback as playback
from services.zhixing_rules import OWNER


def _box(kind, body=b"fixture"):
    return (8 + len(body)).to_bytes(4, "big") + kind + body


MP4 = _box(b"ftyp") + _box(b"moov") + _box(b"mdat")
JPEG = b"\xff\xd8frame\xff\xd9"


def _archive(tmp_path, payload=MP4):
    store = tmp_path / "receipts.sqlite3"
    tmp_path.chmod(0o700)
    sha = hashlib.sha256(payload).hexdigest()
    private = tmp_path / "video-archive"
    private.mkdir(mode=0o700)
    folder = private / sha
    folder.mkdir(mode=0o700)
    manifest = folder / "manifest.json"
    original = folder / "original.mp4"
    manifest.write_text(json.dumps(dict(owner=OWNER, sha256=sha, suffix=".mp4",
                                       duration_ms=8173, media_size=len(payload))))
    original.write_bytes(payload)
    for item in (manifest, original):
        item.chmod(0o600)
    return (store, OWNER, sha), original, manifest


@pytest.fixture
def codecs(monkeypatch):
    state = SimpleNamespace(input="hevc", audio=["aac"], output_audio=["aac"],
                            seconds="8.173", frames=JPEG, video=MP4, width=486, height=864, calls=[])

    def run(tool, args, timeout):
        assert args[args.index("-protocol_whitelist") + 1] == "file"
        assert "-enable_drefs" in args and "-use_absolute_path" in args
        assert timeout > 0
        if tool == "ffprobe":
            source = Path(args[args.index("-i") + 1]).name == "original.mp4"
            video = dict(codec_type="video", codec_name=state.input if source else "h264",
                         codec_tag_string="avc1", pix_fmt="yuv420p",
                         width=1080 if source else state.width, height=1920 if source else state.height)
            audio = [dict(codec_type="audio", codec_name=c, profile="LC")
                     for c in (state.audio if source else state.output_audio)]
            return json.dumps(dict(streams=[video, *audio],
                                   format=dict(duration="8.173" if source else state.seconds))).encode()
        assert tool == "ffmpeg"
        state.calls.append(args)
        target = Path(args[-1])
        assert target.parent.name.startswith(".render-")
        target.write_bytes(state.frames if target.suffix == ".jpg" else state.video)

    monkeypatch.setattr(playback, "_run", run)
    return state


def test_owner_and_manifest_checks_precede_media_lookup(tmp_path, codecs):
    args, original, manifest = _archive(tmp_path)
    store, _, sha = args
    assert playback.original(*args) == original
    for lookup in (playback.original, playback.prepare, playback.smooth, playback.cover):
        for user, identifier in (("2", sha), (OWNER, "../" + sha), (OWNER, "0" * 64)):
            with pytest.raises(ValueError):
                lookup(store, user, identifier)
    saved = json.loads(manifest.read_bytes())
    for change in ({"suffix": "../other.mp4"}, {"owner": "2"}, {"sha256": "0" * 64},
                   {"media_size": 0}, {"duration_ms": 0}):
        manifest.write_text(json.dumps({**saved, **change}))
        for lookup in (playback.prepare, playback.smooth):
            with pytest.raises(ValueError):
                lookup(*args)
    assert not codecs.calls


def test_cached_files_cannot_bypass_source_permissions_or_fingerprint(tmp_path, codecs):
    args, source, _ = _archive(tmp_path)
    cached = playback.prepare(*args)
    assert playback.cover(*args).read_bytes() == JPEG
    source.chmod(0o644)
    with pytest.raises(ValueError):
        playback.prepare(*args)
    source.chmod(0o600)
    cached.write_bytes(b"wrong asset")
    with pytest.raises(ValueError):
        playback.prepare(*args)
    source.write_bytes(b"!" + MP4[1:])
    for lookup in (playback.original, playback.prepare, playback.smooth, playback.cover):
        with pytest.raises(ValueError):
            lookup(*args)


def test_refuses_symlink_to_otherwise_valid_original(tmp_path, codecs):
    args, source, _ = _archive(tmp_path)
    target = source.rename(tmp_path / "elsewhere.mp4")
    source.symlink_to(target)
    with pytest.raises(ValueError):
        playback.original(*args)


def test_compatible_native_file_and_lossless_faststart_remux(tmp_path, codecs):
    codecs.input = "h264"
    args, source, _ = _archive(tmp_path)
    assert playback.prepare(*args) == source
    assert not codecs.calls
    other = tmp_path / "relocate"
    other.mkdir()
    args, source, _ = _archive(other, _box(b"ftyp") + _box(b"mdat") + _box(b"moov"))
    assert playback.prepare(*args) != source
    command, = codecs.calls
    assert command[command.index("-c:v") + 1] == "copy"
    assert command[command.index("-c:a") + 1] == "copy"
    assert "+faststart" in command


@pytest.mark.parametrize("audio", [[], ["aac"], ["aac","mp3"]], ids=["silent","native","multiple"])
def test_smooth_transcodes_even_native_video_preserving_all_tracks(tmp_path, codecs, audio):
    args, original, manifest = _archive(tmp_path)
    snapshot = manifest.read_bytes()
    codecs.input = "h264"
    codecs.audio = audio
    codecs.output_audio = ["aac"] * len(audio)
    if "mp3" not in audio:
        assert playback.prepare(*args) == original
    output = playback.smooth(*args)
    assert output == playback.smooth(*args) and output.parent == original.parent / ".smooth-v2"
    assert playback.original(*args) == original and original.read_bytes() == MP4
    assert manifest.read_bytes() == snapshot and not args[0].exists()
    cmd, = codecs.calls
    assert "copy" not in cmd and {"-ss","-t","-shortest"}.isdisjoint(cmd)
    assert "0:a?" in cmd and "0:V:0" in cmd and "+faststart" in cmd
    for key, value in (("-c:v","libx264"),("-pix_fmt","yuv420p"),("-crf","28"),
                       ("-maxrate","350k"),("-bufsize","420k"),("-fpsmax","25"),
                       ("-g","25"),("-force_key_frames","expr:gte(t,n_forced*1)"),
                       ("-c:a","aac"),("-profile:a","aac_low"),("-b:a","64k")):
        assert cmd[cmd.index(key)+1] == value
    scale = cmd[cmd.index("-vf")+1]
    assert "min(iw,864)" in scale and "min(ih,864)" in scale
    assert "force_original_aspect_ratio=decrease" in scale and "force_divisible_by=2" in scale


def test_smooth_cache_is_private_separate_and_published_once(tmp_path, codecs):
    args, source, _ = _archive(tmp_path)
    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(lambda fn: fn(*args), [playback.smooth, playback.prepare] * 6))
    assert len(codecs.calls) == 2
    smooth, normal = results[:2]
    assert all(path == smooth for path in results[::2])
    assert all(path == normal for path in results[1::2])
    assert smooth.parent.name == ".smooth-v2" and normal.parent.name == ".playback-v1"
    assert smooth.stat().st_mode & 0o777 == 0o600
    assert smooth.parent.stat().st_mode & 0o777 == 0o700
    assert smooth.stem == hashlib.sha256(smooth.read_bytes()).hexdigest()
    smooth.write_bytes(b"damaged")
    with pytest.raises(ValueError):
        playback.smooth(*args)
    assert playback.prepare(*args) == normal and playback.original(*args) == source


@pytest.mark.parametrize("field,wrong", [
    ("seconds","3"), ("output_audio",[]), ("width",962), ("height",1920),
    ("video",_box(b"ftyp") + _box(b"mdat") + _box(b"moov")),
])
def test_invalid_smooth_render_is_not_published(tmp_path, codecs, field, wrong):
    args, source, _ = _archive(tmp_path)
    saved = getattr(codecs,field)
    setattr(codecs,field,wrong)
    with pytest.raises(ValueError):
        playback.smooth(*args)
    assert not list(source.parent.glob(".render-*"))
    assert not list(source.parent.glob(".smooth-v2/*.mp4"))
    setattr(codecs,field,saved)
    assert playback.smooth(*args).is_file()


def test_parallel_requests_publish_one_full_copy_and_one_cover(tmp_path, codecs):
    args, source, manifest = _archive(tmp_path)
    snapshot = manifest.read_bytes()
    codecs.audio = ["aac", "mp3"]
    codecs.output_audio = ["aac", "aac"]
    with ThreadPoolExecutor(max_workers=6) as pool:
        outputs = list(pool.map(lambda fn: fn(*args), [playback.prepare, playback.cover] * 6))
    videos, covers = set(outputs[::2]), set(outputs[1::2])
    assert len(videos) == len(covers) == 1
    assert len(codecs.calls) == 2
    for path in videos | covers:
        assert path.stat().st_mode & 0o777 == 0o600
        assert path.parent.stat().st_mode & 0o777 == 0o700
        assert path.stem == hashlib.sha256(path.read_bytes()).hexdigest()
    command, = [c for c in codecs.calls if c[-1].endswith(".mp4")]
    assert "0:a?" in command and "libx264" in command and "yuv420p" in command
    assert "aac" in command and "+faststart" in command
    assert not {"-ss", "-t", "-shortest"} & set(command)
    assert playback.original(*args) == source and source.read_bytes() == MP4
    assert manifest.read_bytes() == snapshot and not args[0].exists()


@pytest.mark.parametrize("field,wrong", [("seconds", "3"), ("output_audio", []), ("frames", b"incomplete")])
def test_partial_render_never_published_and_retry_succeeds(tmp_path, codecs, field, wrong):
    args, source, _ = _archive(tmp_path)
    lookup = playback.cover if field == "frames" else playback.prepare
    saved = getattr(codecs, field)
    setattr(codecs, field, wrong)
    with pytest.raises(ValueError):
        lookup(*args)
    assert not list(source.parent.glob(".render-*"))
    assert not list(source.parent.glob(".playback-v1/*.mp4"))
    assert not list(source.parent.glob(".cover-v1/*.jpg"))
    setattr(codecs, field, saved)
    assert lookup(*args).is_file()


def test_launchd_fallback_and_no_media_buffering(monkeypatch):
    def which(tool, path):
        assert "/opt/homebrew/bin" in path.split(os.pathsep)
        return "/opt/homebrew/bin/" + tool

    def run(argv, **kwargs):
        assert argv[0] == "/opt/homebrew/bin/ffmpeg"
        assert kwargs["stdout"] == kwargs["stderr"] == kwargs["stdin"] == subprocess.DEVNULL
        raise subprocess.TimeoutExpired(argv, kwargs["timeout"])

    monkeypatch.setattr(playback.shutil, "which", which)
    monkeypatch.setattr(playback.subprocess, "run", run)
    with pytest.raises(ValueError):
        playback._run("ffmpeg", [], 1)
