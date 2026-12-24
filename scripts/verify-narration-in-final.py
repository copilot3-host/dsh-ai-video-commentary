"""判定成片里到底有没有旁白：把 final 与 voice 同一时间窗解码后做互相关。

做法：
    1) 从 61s 起各取 20 秒，解码成 16k 单声道 PCM；
    2) 归一化后做互相关，取最大相关系数与最佳时移；
    3) 相关 >0.5 → 旁白确实混进去了；<0.2 → 没混进去（听到的是原声）。
"""
from __future__ import annotations

import pathlib
import subprocess
import wave

import numpy as np

W = pathlib.Path(__file__).resolve().parents[2]
FF = W / ".toolchain" / "ffmpeg" / "bin" / "ffmpeg.exe"
OUT = W / "dsh-ai-video-commentary" / ".tmp"
PROJ = pathlib.Path.home() / "Documents" / "DSH AI视频解说" / "铁牛东北后妈不好惹-1-10-mwg80il4"


def decode(path: pathlib.Path, start: float, length: float, dst: pathlib.Path) -> np.ndarray:
    subprocess.run([str(FF), "-y", "-hide_banner", "-loglevel", "error",
                    "-ss", str(start), "-t", str(length), "-i", str(path),
                    "-vn", "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le", str(dst)],
                   check=True, creationflags=0x08000000, timeout=300)
    with wave.open(str(dst), "rb") as handle:
        raw = handle.readframes(handle.getnframes())
    return np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0


def correlate(a: np.ndarray, b: np.ndarray, max_lag: int = 8000) -> tuple[float, int]:
    n = min(len(a), len(b))
    a, b = a[:n] - a[:n].mean(), b[:n] - b[:n].mean()
    best, best_lag = -1.0, 0
    for lag in range(-max_lag, max_lag + 1, 40):
        if lag >= 0:
            x, y = a[lag:], b[: n - lag]
        else:
            x, y = a[: n + lag], b[-lag:]
        if x.size < 160 or y.size < 160:
            continue
        denom = float(np.linalg.norm(x) * np.linalg.norm(y)) or 1.0
        score = float(np.dot(x, y) / denom)
        if abs(score) > best:
            best, best_lag = abs(score), lag
    return best, best_lag


OUT.mkdir(parents=True, exist_ok=True)
for start in (61.0, 100.0):
    a = decode(PROJ / "output" / "final.mp4", start, 15.0, OUT / "f.wav")
    b = decode(PROJ / "work" / "voice.m4a", start, 15.0, OUT / "v.wav")
    score, lag = correlate(a, b)
    verdict = "旁白在成片里" if score > 0.5 else ("弱相关，可能被盖住" if score > 0.2 else "旁白不在成片里")
    print(f"{start:.0f}s 起 15s：相关系数 {score:.3f}（时移 {lag / 16000 * 1000:.0f} ms）→ {verdict}")

# 顺带对比：把 final 和「原声片段」比，若相关更高说明成片主要是原声
row = None
edl = __import__("json").loads((PROJ / "output" / "edl.json").read_text(encoding="utf-8"))
rows = edl if isinstance(edl, list) else edl.get("edl")
for item in rows:
    if float(item.get("timelineStart") or 0) <= 61.0 < float(item.get("timelineEnd") or 0):
        row = item
        break
if row:
    print(f"61s 落在 EDL 段：kind={row.get('kind')} material={pathlib.Path(str(row.get('material'))).name} start={row.get('start')}")
