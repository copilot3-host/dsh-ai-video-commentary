#!/usr/bin/env python3
"""短剧解说流水线公共工具：稿件解析、字数、ffmpeg 定位、时长探测。

只依赖标准库。被 voice.py / build_timeline.py / video_scan.py 共用。
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

COUNTABLE = re.compile(r"[\u4e00-\u9fffA-Za-z0-9]")
TIME_CODE = re.compile(r"^\s*\[(\d{1,3}):(\d{2})\]\s*")
MARKER = re.compile(r"【([^】]*)】")
BEAT_TAG = re.compile(r"\s*@([A-Za-z][A-Za-z0-9_]*)\s*$")
PAREN = re.compile(r"[（(][^）)]*[）)]")
SECTION = "## 口播稿"


def read_text(path: str | Path) -> str:
    return Path(path).read_text(encoding="utf-8-sig")


def count_chars(s: str) -> int:
    return len(COUNTABLE.findall(s))


def find_section(text: str, heading: str = SECTION) -> str:
    """返回 '## 口播稿' 段正文；没有该段则返回全文。"""
    lines = text.splitlines()
    start = None
    for i, line in enumerate(lines):
        if line.strip().startswith(heading):
            start = i + 1
            break
    if start is None:
        return text
    body = []
    for line in lines[start:]:
        if line.strip().startswith("## "):
            break
        body.append(line)
    return "\n".join(body)


def parse_segments(text: str) -> list[dict]:
    """把口播稿解析成段：时间码、节奏标记、台词、@beat 引用。"""
    section = find_section(text)
    out: list[dict] = []
    for raw in section.splitlines():
        line = raw.strip()
        if not line or line.startswith("```"):
            continue
        tc = TIME_CODE.match(line)
        if not tc:
            continue
        body = line[tc.end() :]
        beat = ""
        m = BEAT_TAG.search(body)
        if m:
            beat = m.group(1)
            body = body[: m.start()]
        marker = ""
        mk = MARKER.match(body)
        if mk:
            marker = mk.group(1)
            body = body[mk.end() :].strip()
        out.append(
            {
                "index": len(out) + 1,
                "tc": f"{int(tc.group(1)):02d}:{tc.group(2)}",
                "marker": marker,
                "text": body.strip(),
                "beat": beat,
                "raw": raw.rstrip(),
            }
        )
    return out


def speakable(text: str) -> str:
    """给 TTS 用：去掉标记、括注、@tag，只留能念的字。"""
    s = BEAT_TAG.sub("", text)
    s = MARKER.sub("", s)
    s = PAREN.sub("", s)
    return s.strip()


def _candidate_ffmpeg() -> list[Path]:
    cands: list[Path] = []
    env = os.environ.get("FFMPEG_PATH")
    if env:
        cands.append(Path(env))
    for name in ("ffmpeg.exe", "ffmpeg"):
        found = shutil.which(name)
        if found:
            cands.append(Path(found))
    roots = [
        Path.home() / "Documents",
        Path.home() / "AppData" / "Local",
        Path.home() / ".workbuddy",
        Path.home() / ".dsh",
    ]
    for root in roots:
        if not root.is_dir():
            continue
        try:
            cands.extend(root.glob("**/imageio_ffmpeg/binaries/ffmpeg*.exe"))
        except OSError:
            pass
    return cands


def find_ffmpeg() -> Path:
    for c in _candidate_ffmpeg():
        if c.is_file():
            return c
    raise FileNotFoundError(
        "找不到 ffmpeg。装一个（winget install Gyan.FFmpeg）或设置 FFMPEG_PATH 环境变量。"
    )


def probe_duration(ffmpeg: Path, media: Path) -> float:
    """用 ffmpeg -i 读时长（imageio 的包不带 ffprobe）。"""
    res = subprocess.run(
        [str(ffmpeg), "-hide_banner", "-i", str(media)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", res.stderr or "")
    if not m:
        raise RuntimeError(f"读不到时长：{media}")
    h, mi, s = int(m.group(1)), int(m.group(2)), float(m.group(3))
    return h * 3600 + mi * 60 + s


def hhmmss(seconds: float, ms: bool = True) -> str:
    seconds = max(0.0, seconds)
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = seconds % 60
    if ms:
        return f"{h:02d}:{m:02d}:{s:06.3f}"
    return f"{h:02d}:{m:02d}:{int(s):02d}"


def mmss(seconds: float) -> str:
    seconds = max(0.0, seconds)
    return f"{int(seconds // 60):02d}:{int(seconds % 60):02d}"
