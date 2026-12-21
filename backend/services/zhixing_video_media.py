"""Validate local video timestamps and cut independent, browser-playable MP4s."""
from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path


# Force a single-file demuxer. Never let a renamed playlist choose a reader.
_FORMATS = {
    ".mp4": "mov", ".mov": "mov", ".m4v": "mov", ".3gp": "mov",
    ".mkv": "matroska", ".webm": "matroska", ".avi": "avi",
    ".ts": "mpegts", ".mts": "mpegts", ".m2ts": "mpegts", ".flv": "flv",
}
_STAMP = re.compile(r"(?:(\d{2,4}):)?(\d{2,4}):([0-5]\d)(?:\.(\d{1,3}))?", re.ASCII)
_END_SLOP_MS = 100


def _milliseconds(stamp: str) -> int:
    match = _STAMP.fullmatch(stamp.strip())
    if not match:
        raise ValueError("时间戳应为 MM:SS 或 HH:MM:SS，可带 1 到 3 位小数。")
    hours, minutes, seconds, fraction = match.groups()
    if hours and (len(minutes) != 2 or int(minutes) >= 60):
        raise ValueError("时分秒格式的分钟须为 00 到 59。")
    return ((int(hours or 0) * 60 + int(minutes)) * 60 + int(seconds)) * 1000 + int((fraction or "").ljust(3, "0"))


def parse_span(span: str) -> tuple[int, int]:
    """Return start and exclusive end in milliseconds, before source-duration checks."""
    if not isinstance(span, str) or len(span) > 64:
        raise ValueError("请提供一段起止时间。")
    parts = re.split(r"[-–—]", span)
    if len(parts) != 2:
        raise ValueError("请用短横线、半字线或全字线连接起止时间。")
    start, end = map(_milliseconds, parts)
    if start >= end:
        raise ValueError("片段结束时间必须晚于开始时间。")
    return start, end


def _local(path: Path) -> Path:
    path = Path(path)
    name = str(path)
    if (name.startswith(("//", "\\")) or "\0" in name or ":" in name[len(path.drive):]
            or (path.drive and not path.is_absolute())):
        raise ValueError("仅支持本地文件路径。")
    if os.name == "nt":
        import ctypes
        absolute = path.absolute()
        if ctypes.windll.kernel32.GetDriveTypeW(absolute.anchor) not in (2, 3, 5, 6):
            raise ValueError("不支持网络盘。")
        for part in (*reversed(absolute.parents), absolute):
            if part.is_symlink() or part.is_junction():
                raise ValueError("不接受重定向路径。")
    if path.is_symlink():
        raise ValueError("不接受符号链接。")
    return path.resolve()


def _run(tool: str, args: list[str], timeout: int) -> bytes:
    try:
        proc = subprocess.run(
            [tool, "-v", "error", *args], stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout, check=True,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError(f"{tool} 无法处理视频，请检查程序、编码支持和文件完整性。") from exc
    return proc.stdout


def _input(path: Path) -> list[str]:
    fmt = _FORMATS.get(path.suffix.lower())
    if not fmt or not path.is_file():
        raise ValueError("请提供单个本地常规视频文件。")
    args = ["-protocol_whitelist", "file", "-f", fmt]
    if fmt == "mov":
        args += ["-enable_drefs", "0", "-use_absolute_path", "0"]
    return [*args, "-i", str(path)]


def _duration(source: list[str]) -> int:
    raw = _run("ffprobe", [
        "-select_streams", "V:0", "-show_entries", "stream=codec_type:format=duration",
        "-of", "json", *source,
    ], 30)
    try:
        data = json.loads(raw)
        if data["streams"][0]["codec_type"] != "video":
            raise ValueError
        ms = Decimal(data["format"]["duration"]) * 1000
        if not ms.is_finite() or ms < 1:
            raise ValueError
        return int(ms.to_integral_value(rounding=ROUND_HALF_UP))
    except (ValueError, InvalidOperation, IndexError, TypeError, KeyError) as exc:
        raise ValueError("找不到有效的视频轨或时长。") from exc


def make_clips(media: Path, spans: list[str], dest: Path) -> tuple[int, dict[str, Path]]:
    """Cut once per unique interval. Keep each distinct input spelling as a lookup key."""
    if not isinstance(spans, list):
        raise ValueError("片段时间须为列表。")
    try:
        source = _input(_local(media))
        duration = _duration(source)
        bounds = {}
        for span in spans:
            start, end = parse_span(span)
            if start >= duration or end > duration + _END_SLOP_MS:
                raise ValueError(f"片段超出原视频时长 {duration} 毫秒。")
            bounds[span] = start, min(end, duration)
        if not bounds:
            return duration, {}
        root = _local(dest)
        root.mkdir(parents=True, exist_ok=True)
        folder = Path(tempfile.mkdtemp(prefix="clips-", dir=root))
        outputs = {}
        try:
            for start, end in dict.fromkeys(bounds.values()):
                out = folder / f"clip-{start:09d}-{end:09d}.mp4"
                outputs[start, end] = out
                _run("ffmpeg", [
                    "-nostdin", "-n", "-xerror", "-ss", f"{start}ms", *source,
                    "-t", f"{end - start}ms", "-map", "0:V:0", "-map", "0:a:0?",
                    "-map_metadata", "-1", "-map_metadata:s", "-1", "-map_chapters", "-1",
                    "-vf", "scale=ceil(iw/2)*2:ceil(ih/2)*2", "-pix_fmt", "yuv420p",
                    "-c:v", "libx264", "-crf", "18", "-preset", "veryfast",
                    "-c:a", "aac", "-b:a", "160k", "-write_tmcd", "0",
                    "-movflags", "+faststart", "-f", "mp4", str(out),
                ], 1800)
                _duration(_input(out))  # Reject empty cuts and audio-only tails.
        except BaseException:
            for out in outputs.values():
                out.unlink(missing_ok=True)
            folder.rmdir()
            raise
        return duration, {span: outputs[pair] for span, pair in bounds.items()}
    except (OSError, TypeError) as exc:
        raise ValueError("无法读取本地视频或写入片段目录。") from exc
