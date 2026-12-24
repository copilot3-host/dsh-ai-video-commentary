"""三点对齐判定：cue 原文 vs voice.m4a vs final.mp4，看旁白在哪一步丢掉。"""
from __future__ import annotations

import json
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
                    "-ss", f"{start:.3f}", "-t", f"{length:.3f}", "-i", str(path),
                    "-vn", "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le", str(dst)],
                   check=True, creationflags=0x08000000, timeout=300)
    with wave.open(str(dst), "rb") as handle:
        raw = handle.readframes(handle.getnframes())
    return np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0


def corr(a: np.ndarray, b: np.ndarray, max_lag: int = 4800) -> float:
    n = min(len(a), len(b))
    if n < 1600:
        return 0.0
    a, b = a[:n] - a[:n].mean(), b[:n] - b[:n].mean()
    best = 0.0
    for lag in range(-max_lag, max_lag + 1, 20):
        if lag >= 0:
            x, y = a[lag:], b[: n - lag]
        else:
            x, y = a[: n + lag], b[-lag:]
        if x.size < 1600:
            continue
        denom = float(np.linalg.norm(x) * np.linalg.norm(y)) or 1.0
        best = max(best, abs(float(np.dot(x, y) / denom)))
    return best


OUT.mkdir(parents=True, exist_ok=True)
cues = json.loads((PROJ / "output" / "cues.json").read_text(encoding="utf-8"))["cues"]
edl = json.loads((PROJ / "output" / "edl.json").read_text(encoding="utf-8"))
rows = edl if isinstance(edl, list) else edl.get("edl")
narr = [r for r in rows if str(r.get("kind")) == "narration"]
print(f"EDL: {len(rows)} 段 | narration {len(narr)} 段 | hook {sum(1 for r in rows if r.get('kind')=='hook')}")

for row in narr[:3] + narr[len(narr) // 2: len(narr) // 2 + 1]:
    t0 = float(row.get("timelineStart") or 0)
    indices = row.get("cueIndices") or []
    if not indices:
        continue
    cue = next((c for c in cues if int(c.get("index")) == int(indices[0])), None)
    if not cue:
        continue
    src = PROJ / "work" / str(cue.get("file"))
    length = min(4.0, float(row.get("duration") or 4.0))
    a = decode(src, float(cue.get("offsetInFile") or 0), length, OUT / "cue.wav")
    b = decode(PROJ / "work" / "voice.m4a", t0, length, OUT / "v.wav")
    c = decode(PROJ / "output" / "final.mp4", t0, length, OUT / "f.wav")
    print(f"t={t0:6.1f}s  cue#{cue.get('index')} 「{str(cue.get('text'))[:14]}」"
          f"  voice↔cue={corr(a, b):.3f}  final↔cue={corr(a, c):.3f}")
