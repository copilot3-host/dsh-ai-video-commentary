"""两个问题一次定位：
   ① 解说里是否夹着原声 → voice.m4a ↔ video.mp4（原声）互相关
   ② 解说是��和画面对不上 → 每条 cue 的「应有位置」与 voice.m4a 里「实际语音位置」的漂移
"""
from __future__ import annotations

import json
import pathlib
import subprocess
import wave

import numpy as np

W = pathlib.Path(__file__).resolve().parents[2]
FF = W / ".toolchain" / "ffmpeg" / "bin" / "ffmpeg.exe"
TMP = W / "dsh-ai-video-commentary" / ".tmp"
TMP.mkdir(parents=True, exist_ok=True)
PROJ = pathlib.Path.home() / "Documents" / "DSH AI视频解说" / "铁牛东北后妈不好惹-1-10-mwhgo039"


def dec(path: pathlib.Path, start: float, length: float) -> np.ndarray | None:
    dst = TMP / "d.wav"
    result = subprocess.run([str(FF), "-y", "-hide_banner", "-loglevel", "error",
                             "-ss", f"{start:.3f}", "-t", f"{length:.3f}", "-i", str(path),
                             "-vn", "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le", str(dst)],
                            capture_output=True, creationflags=0x08000000)
    if result.returncode or not dst.is_file():
        return None
    with wave.open(str(dst), "rb") as handle:
        raw = handle.readframes(handle.getnframes())
    data = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    return data if data.size else None


def corr(a, b, max_lag: int = 4800) -> float:
    if a is None or b is None:
        return -1.0
    n = min(len(a), len(b))
    if n < 1600:
        return -1.0
    a, b = a[:n] - a[:n].mean(), b[:n] - b[:n].mean()
    best = 0.0
    for lag in range(-max_lag, max_lag + 1, 20):
        x, y = (a[lag:], b[: n - lag]) if lag >= 0 else (a[: n + lag], b[-lag:])
        if x.size < 1600:
            continue
        best = max(best, abs(float(np.dot(x, y) / ((np.linalg.norm(x) * np.linalg.norm(y)) or 1.0))))
    return best


def best_lag_seconds(a, b, search: float = 3.0) -> float | None:
    """b 相对 a 的最佳时移（秒）。正数表示 b 比 a 晚。"""
    if a is None or b is None:
        return None
    n = min(len(a), len(b))
    if n < 2400:
        return None
    a, b = a[:n] - a[:n].mean(), b[:n] - b[:n].mean()
    best, best_lag = 0.0, None
    step = 20
    limit = int(search * 16000)
    for lag in range(-limit, limit + 1, step):
        x, y = (a[lag:], b[: n - lag]) if lag >= 0 else (a[: n + lag], b[-lag:])
        if x.size < 1600:
            continue
        score = abs(float(np.dot(x, y) / ((np.linalg.norm(x) * np.linalg.norm(y)) or 1.0)))
        if score > best:
            best, best_lag = score, lag
    return None if best_lag is None else best_lag / 16000.0


cues = json.loads((PROJ / "output" / "timeline.json").read_text(encoding="utf-8"))["cues"]
voice = PROJ / "work" / "voice.m4a"
video = PROJ / "work" / "video.mp4"

print("① 解说窗口里 voice 是否夹着原声（voice↔原声）")
for cue in [c for c in cues if float(c.get("start") or 0) > 61][:4]:
    t = float(cue["start"])
    n = min(2.5, float(cue["duration"]))
    print(f"   t={t:6.1f}s voice↔原声 {corr(dec(video, t, n), dec(voice, t, n)):.3f}")

print("\n② 解说是��对得上画面（cue 期望位置 vs voice 实际语音位置的漂移）")
for cue in cues[::max(1, len(cues) // 6)]:
    t = float(cue.get("start") or 0)
    dur = min(3.0, max(1.0, float(cue.get("duration") or 2.0)))
    if t < 1:
        continue
    src = PROJ / "work" / str(cue.get("file"))
    if not src.is_file():
        continue
    lag = best_lag_seconds(dec(voice, t, dur), dec(src, 0.0, dur))
    flag = "" if lag is None or abs(lag) < 0.25 else ("  ← 偏移明显" if abs(lag) < 1.0 else "  ← 严重错位")
    print(f"   t={t:6.1f}s 「{str(cue.get('text'))[:10]}」 漂移 {('%.2fs' % lag) if lag is not None else '测不出'}{flag}")
