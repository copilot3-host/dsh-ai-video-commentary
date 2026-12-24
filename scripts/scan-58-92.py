"""密集扫描 58–92 秒：每 2 秒比对成片与旁白/原声，定位原声泄漏与错配。"""
from __future__ import annotations

import json
import pathlib
import subprocess
import wave

import numpy as np

W = pathlib.Path(__file__).resolve().parents[2]
FF = W / ".toolchain" / "ffmpeg" / "bin" / "ffmpeg.exe"
RATE = 16000
TMP = W / "dsh-ai-video-commentary" / ".tmp"
TMP.mkdir(parents=True, exist_ok=True)
PROJ = pathlib.Path.home() / "Documents" / "DSH AI视频解说" / "铁牛东北后妈不好惹-1-10-mwhgo039"
VERIFY = W / "dsh-ai-video-commentary" / ".tmp" / "verify" / "final-verified.mp4"


def dec(path: pathlib.Path, start: float, length: float) -> np.ndarray | None:
    dst = TMP / "_scan.wav"
    res = subprocess.run([str(FF), "-y", "-hide_banner", "-loglevel", "error",
                          "-ss", f"{start:.3f}", "-t", f"{length:.3f}", "-i", str(path),
                          "-vn", "-ar", str(RATE), "-ac", "1", "-c:a", "pcm_s16le", str(dst)],
                         capture_output=True, creationflags=0x08000000)
    if res.returncode or not dst.is_file():
        return None
    with wave.open(str(dst), "rb") as handle:
        raw = handle.readframes(handle.getnframes())
    data = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    return data if data.size > 2000 else None


def corr(a, b, limit: float = 0.6) -> float:
    if a is None or b is None:
        return -1.0
    n = min(a.size, b.size)
    if n < 2000:
        return -1.0
    a, b = a[:n] - a[:n].mean(), b[:n] - b[:n].mean()
    best = 0.0
    for lag in range(int(-limit * RATE), int(limit * RATE) + 1, 32):
        x, y = (a[lag:], b[: n - lag]) if lag >= 0 else (a[: n + lag], b[-lag:])
        if x.size < 2000 or y.size < 2000:
            continue
        best = max(best, abs(float(np.dot(x, y) / ((np.linalg.norm(x) * np.linalg.norm(y)) or 1.0))))
    return best


def db(a) -> float:
    if a is None or a.size == 0:
        return -120.0
    return 20 * float(np.log10(max(float(np.sqrt(np.mean(a ** 2))), 1e-7)))


edl = json.loads((PROJ / "output" / "edl.json").read_text(encoding="utf-8"))
rows = edl if isinstance(edl, list) else edl.get("edl")
voice = PROJ / "work" / "voice.m4a"
timeline = json.loads((PROJ / "output" / "timeline.json").read_text(encoding="utf-8"))
windows = [(float(c.get("start") or 0), float(c.get("start") or 0) + float(c.get("duration") or 0))
           for c in timeline.get("cues") or [] if float(c.get("duration") or 0) > 0.05]

print("时间   成片dB  旁白dB  原声dB  ↔旁白  ↔原声")
for start in range(58, 94, 2):
    length = 2.0
    f = dec(VERIFY, start, length)
    v = dec(voice, start, length)
    row = next((r for r in rows if float(r.get("timelineStart") or 0) <= start < float(r.get("timelineEnd") or 0)), None)
    o = None
    if row:
        offset = start - float(row.get("timelineStart") or 0)
        o = dec(pathlib.Path(str(row.get("material"))), float(row.get("start") or 0) + offset, length)
    print(f"{start:4d}s  {db(f):6.1f}  {db(v):6.1f}  {db(o):6.1f}  {corr(f, v):+.3f}  {corr(f, o):+.3f}")
