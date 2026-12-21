"""Owner-only originals and private browser media. No rule-store writes."""
from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
import tempfile
from functools import lru_cache
from pathlib import Path

from . import zhixing_rules as rules
from . import zhixing_video_archive as archive
from . import zhixing_video_media as media


_SMOOTH_SIDE = 864


def _identity(path):
    stat = archive._private(path).stat()
    if stat.st_nlink != 1 or not stat.st_size:
        raise ValueError("invalid private video asset")
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


@lru_cache(maxsize=256)
def _digest(path, identity):
    # Browser Range requests repeatedly open the same large immutable file.
    digest = archive._file_hash(path)
    if _identity(path) != identity:
        raise ValueError("video asset changed while reading")
    return digest


def _source(path, actor, sha256):
    if actor != rules.OWNER:
        raise ValueError("unknown video")
    try:
        folder = archive._folder(path, sha256)
        data = archive._index(folder)
        suffix = data.get("suffix")
        size, duration = data["media_size"], data["duration_ms"]
        if (not isinstance(suffix, str) or suffix not in media._FORMATS
                or type(size) is not int or size <= 0 or type(duration) is not int or duration <= 0):
            raise ValueError("no archived original")
        source = folder / ("original" + suffix)
        identity = _identity(source)
        if identity[2] != size or _digest(source, identity) != sha256:
            raise ValueError("original fingerprint mismatch")
        return source, duration, identity
    except (KeyError, TypeError, OSError, RecursionError) as exc:
        raise ValueError("unknown video") from exc


def original(path, actor, sha256) -> Path:
    return _source(path, actor, sha256)[0]


def _run(tool, args, timeout):
    search = os.pathsep.join(("/opt/homebrew/bin", "/usr/local/bin", os.environ.get("PATH", os.defpath)))
    exe = shutil.which(tool, path=search)
    if not exe:
        raise ValueError("media tools unavailable")
    try:
        # Only ffprobe's selected scalar fields go through Python. Media stays on disk.
        return subprocess.run(
            [exe, "-v", "error", *args], stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            stdout=subprocess.PIPE if tool == "ffprobe" else subprocess.DEVNULL,
            timeout=timeout, check=True,
        ).stdout
    except (subprocess.SubprocessError, OSError) as exc:
        raise ValueError("unable to process private video") from exc


def _fast_start(path):
    """Read top-level MP4 headers only, skipping even extended-size media boxes."""
    size = path.stat().st_size
    with path.open("rb") as stream:
        moov = False
        for _ in range(1024):
            start = stream.tell()
            header = stream.read(8)
            if len(header) != 8:
                break
            length = int.from_bytes(header[:4], "big")
            if length == 1:
                length = int.from_bytes(stream.read(8), "big")
            elif length == 0:
                length = size - start
            if length < stream.tell() - start or length > size - start:
                break
            if header[4:] == b"mdat":
                return moov
            if header[4:] == b"moov":
                moov = True
            stream.seek(start + length)
    return False


def _inspect(path, expected_ms, *, max_side=None):
    raw = _run("ffprobe", [
        "-show_entries", "stream=codec_type,codec_name,pix_fmt,codec_tag_string,profile,width,height:"
        "stream_disposition=attached_pic:format=duration", "-of", "json", *media._input(path)
    ], 45)
    try:
        data = json.loads(raw)
        duration_ms = float(data["format"]["duration"]) * 1000
        streams = data["streams"]
        videos = [s for s in streams if s["codec_type"] == "video" and not s.get("disposition", {}).get("attached_pic")]
        audio = [s for s in streams if s["codec_type"] == "audio"]
        video = videos[0]
        if not math.isfinite(duration_ms) or duration_ms <= 0 or abs(duration_ms - expected_ms) > 200:
            raise ValueError("unexpected video duration")
        if max_side is not None and not all(
                type(video[k]) is int and 0 < video[k] <= max_side for k in ("width", "height")):
            raise ValueError("unexpected playback dimensions")
        h264 = video.get("codec_name") == "h264" and video.get("pix_fmt") == "yuv420p"
        aac = all(s.get("codec_name") == "aac" and s.get("profile") == "LC" for s in audio)
        playable = (path.suffix == ".mp4" and len(videos) == 1 and h264 and aac
                    and video.get("codec_tag_string") == "avc1" and _fast_start(path))
        return playable, h264, aac, len(audio)
    except (IndexError, KeyError, AttributeError, TypeError, OverflowError) as exc:
        raise ValueError("invalid video streams") from exc


@lru_cache(maxsize=128)
def _source_streams(source, identity, expected_ms):
    return _inspect(source, expected_ms)


def _render(source, duration, target, streams, *, smooth_copy=False):
    base = ["-nostdin", "-n", "-xerror", "-threads", "2", "-filter_threads", "2"]
    maps = ["-map", "0:V:0", "-map_metadata", "-1", "-map_metadata:s", "-1", "-map_chapters", "-1"]
    if target.suffix == ".jpg":
        # Decode one frame without buffering a contact sheet in memory.
        for seek in dict.fromkeys((min(1800, duration // 10), 0)):
            _run("ffmpeg", [
                *base, "-ss", f"{seek}ms", *media._input(source), *maps, "-frames:v", "1",
                "-vf", "scale=480:480:force_original_aspect_ratio=decrease:force_divisible_by=2",
                "-c:v", "mjpeg", "-threads", "1", "-q:v", "3", "-f", "image2", "-update", "1", str(target),
            ], 90)
            if target.is_file() and target.stat().st_size >= 4:
                with target.open("rb") as frame:
                    start = frame.read(2)
                    frame.seek(-2, 2)
                    if start == b"\xff\xd8" and frame.read(2) == b"\xff\xd9":
                        return
            target.unlink(missing_ok=True)
        raise ValueError("missing cover frame")

    _, h264, aac, tracks = streams
    if smooth_copy:
        # Clamp each input axis before fitting. A 864x864 box alone would upscale small videos.
        scale = (f"scale='min(iw,{_SMOOTH_SIDE})':'min(ih,{_SMOOTH_SIDE})':"
                 "force_original_aspect_ratio=decrease:force_divisible_by=2:flags=lanczos")
        video = [
            "-vf", scale, "-c:v", "libx264", "-pix_fmt", "yuv420p", "-threads", "2",
            "-preset", "fast", "-crf", "28", "-maxrate", "350k", "-bufsize", "420k",
            # Time-based forcing also bounds seek distance on sources below 25 fps.
            "-fpsmax", "25", "-g", "25", "-force_key_frames", "expr:gte(t,n_forced*1)",
        ]
        audio = ["-c:a", "aac", "-profile:a", "aac_low", "-b:a", "64k"]
    else:
        video = ["-c:v", "copy"] if h264 else [
            "-vf", "scale=ceil(iw/2)*2:ceil(ih/2)*2", "-c:v", "libx264",
            "-pix_fmt", "yuv420p", "-threads", "2", "-crf", "18", "-preset", "veryfast",
        ]
        audio = ["-c:a", "copy"] if aac else ["-c:a", "aac", "-profile:a", "aac_low", "-b:a", "160k"]
    _run("ffmpeg", [
        *base, *media._input(source), *maps, "-map", "0:a?", *video, *audio,
        "-tag:v", "avc1", "-write_tmcd", "0", "-movflags", "+faststart", "-f", "mp4", str(target),
    ], max(1800, duration // 250))
    playable, _, _, kept = _inspect(target, duration, max_side=_SMOOTH_SIDE if smooth_copy else None)
    if not playable or kept != tracks:
        raise ValueError("incomplete video playback copy")


def _cached(path, actor, sha256, suffix, *, smooth_copy=False):
    import fcntl

    source, duration, identity = _source(path, actor, sha256)
    streams = None
    try:
        if suffix == ".mp4":
            streams = _source_streams(source, identity, duration)
            if streams[0] and not smooth_copy:
                return source
        name = ".playback-v1" if suffix == ".mp4" else ".cover-v1"
        cache = source.parent / (".smooth-v2" if smooth_copy else name)
        cache.mkdir(mode=0o700, exist_ok=True)
        archive._private(cache, True)
        # One lock per video and derivative. Readers never wait on the review database.
        fd = os.open(cache.with_suffix(".lock"), os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            existing = next(cache.iterdir(), None)
            if existing is not None:
                if (existing.suffix != suffix or not archive.HEX.fullmatch(existing.stem)
                        or _digest(existing, _identity(existing)) != existing.stem):
                    raise ValueError("invalid cached asset")
                return existing
            with tempfile.TemporaryDirectory(dir=source.parent, prefix=".render-") as tmp:
                target = Path(tmp) / ("output" + suffix)
                _render(source, duration, target, streams, smooth_copy=smooth_copy)
                if _source(path, actor, sha256) != (source, duration, identity):
                    raise ValueError("archive changed during render")
                published = cache / (archive._file_hash(target) + suffix)
                archive._store_file(target, published)
                return published
        finally:
            os.close(fd)
    except OSError as exc:
        raise ValueError("private video cache unavailable") from exc


def prepare(path, actor, sha256) -> Path:
    return _cached(path, actor, sha256, ".mp4")


def smooth(path, actor, sha256) -> Path:
    """Create or reuse the owner's bandwidth-limited, seekable full-length MP4."""
    return _cached(path, actor, sha256, ".mp4", smooth_copy=True)


def cover(path, actor, sha256) -> Path:
    return _cached(path, actor, sha256, ".jpg")
