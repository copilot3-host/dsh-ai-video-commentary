"""用当前代码给这条项目做一份「验证版」成片：视频流直接拷，只重做音轨（含原声门控 + BGM）。

产物：
    .tmp/verify/final-verified.mp4
测量：
    - 12 秒窗口：成片↔旁白 相关（应 >0.5）
    - 12 秒窗口：成片↔原声 相关（应 ≈0）
"""
from __future__ import annotations

import json
import pathlib
import subprocess
import sys

import numpy as np

W = pathlib.Path(__file__).resolve().parents[2]
FF = W / ".toolchain" / "ffmpeg" / "bin" / "ffmpeg.exe"
TMP = W / "dsh-ai-video-commentary" / ".tmp" / "verify"
TMP.mkdir(parents=True, exist_ok=True)
RATE = 16000

sys.path.insert(0, str(W / "dsh-ai-video-commentary" / "pipeline"))
import runner as r  # noqa: E402

PROJ = pathlib.Path.home() / "Documents" / "DSH AI视频解说" / "铁牛东北后妈不好惹-1-10-mwhgo039"
cfg = dict(json.loads((PROJ / "project.json").read_text(encoding="utf-8"))["config"])
edl = json.loads((PROJ / "output" / "edl.json").read_text(encoding="utf-8"))
rows = edl if isinstance(edl, list) else edl.get("edl")
timeline = json.loads((PROJ / "output" / "timeline.json").read_text(encoding="utf-8"))

windows = []
for cue in timeline.get("cues") or []:
    begin = float(cue.get("timelineStart") if cue.get("timelineStart") is not None else (cue.get("start") or 0))
    length = float(cue.get("duration") or 0)
    if length > 0.05:
        windows.append((begin, begin + length))
for row in rows:
    if str(row.get("kind")) != "narration":
        continue
    begin = float(row.get("timelineStart") or 0)
    span = float(row.get("duration") or 0)
    if span > 0.05:
        windows.append((begin, begin + span))

bgm = pathlib.Path(str(cfg.get("bgm") or ""))
voice = PROJ / "work" / "voice.m4a"
video = PROJ / "work" / "video.mp4"
duration = float(timeline.get("duration") or 0)
cfg2 = dict(cfg); cfg2["_edlRows"] = rows; cfg2["_originalVolume"] = 0.35
chain = r.build_audio_filter(cfg2, duration, bgm.is_file(), 0.0, has_original=True, narration_windows=windows)
out = TMP / "final-verified.mp4"

subprocess.run([str(FF), "-y", "-hide_banner", "-loglevel", "error", "-i", str(video), "-i", str(voice),
                "-stream_loop", "-1", "-i", str(bgm),
                "-filter_complex", chain,
                "-map", "0:v", "-map", "[outa]", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
                "-movflags", "+faststart", "-t", f"{duration:.3f}", str(out)],
               check=True, creationflags=0x08000000, timeout=3600)


def dec(path: pathlib.Path, start: float, length: float) -> np.ndarray | None:
    dst = TMP / "_d.wav"
    res = subprocess.run([str(FF), "-y", "-hide_banner", "-loglevel", "error", "-ss", f"{start:.3f}",
                          "-t", f"{length:.3f}", "-i", str(path), "-vn", "-ar", str(RATE), "-ac", "1",
                          "-c:a", "pcm_s16le", str(dst)], capture_output=True, creationflags=0x08000000)
    if res.returncode or not dst.is_file():
        return None
    import wave
    with wave.open(str(dst), "rb") as handle:
        raw = handle.readframes(handle.getnframes())
    data = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    return data if data.size > 2000 else None


def corr(a, b, limit: float = 1.0) -> float:
    if a is None or b is None:
        return -1.0
    n = min(a.size, b.size)
    a, b = a[:n] - a[:n].mean(), b[:n] - b[:n].mean()
    best = 0.0
    for lag in range(int(-limit * RATE), int(limit * RATE) + 1, 32):
        x, y = (a[lag:], b[: n - lag]) if lag >= 0 else (a[: n + lag], b[-lag:])
        if x.size < 2000 or y.size < 2000:
            continue
        best = max(best, abs(float(np.dot(x, y) / ((np.linalg.norm(x) * np.linalg.norm(y)) or 1.0))))
    return best


print("窗口        成片↔旁白   成片↔原声")
for start in (62.0, 120.0, 200.0, 320.0):
    row = next((x for x in rows if float(x.get("timelineStart") or 0) <= start < float(x.get("timelineEnd") or 0)), None)
    original = None
    if row is not None:
        offset = start - float(row.get("timelineStart") or 0)
        original = dec(pathlib.Path(str(row.get("material"))), float(row.get("start") or 0) + offset, 12.0)
    print(f"t={start:5.0f}s      {corr(dec(out, start, 12.0), dec(voice, start, 12.0)):.3f}"
          f"       {corr(dec(out, start, 12.0), original):.3f}")
print(f"\n验证版成片：{out}  {out.stat().st_size // 1024 // 1024}MB")
