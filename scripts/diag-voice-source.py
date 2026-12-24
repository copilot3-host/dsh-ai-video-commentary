"""决定性判定：voice.m4a 的解说段里，装的是「TTS 配音」还是「原片原声」。
做法：取 EDL narration 段，用它的 material + start 解出原声，与 voice.m4a 同时间窗做互相关；
      同时与 cue 的 tts 文件比一次。原声相关 > 配音相关 → 解说轨被原声污染。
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
    dst = TMP / "p.wav"
    res = subprocess.run([str(FF), "-y", "-hide_banner", "-loglevel", "error",
                          "-ss", f"{start:.3f}", "-t", f"{length:.3f}", "-i", str(path),
                          "-vn", "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le", str(dst)],
                         capture_output=True, creationflags=0x08000000)
    if res.returncode or not dst.is_file():
        return None
    with wave.open(str(dst), "rb") as handle:
        raw = handle.readframes(handle.getnframes())
    data = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    return data if data.size > 1600 else None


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


edl = json.loads((PROJ / "output" / "edl.json").read_text(encoding="utf-8"))
rows = edl if isinstance(edl, list) else edl.get("edl")
narr = [r for r in rows if str(r.get("kind")) == "narration"]
cues = json.loads((PROJ / "output" / "cues.json").read_text(encoding="utf-8"))["cues"]
cue_by_index = {int(c["index"]): c for c in cues}

print(f"narration 段 {len(narr)} 个，逐段判定 voice 里装的是什么：")
for row in narr[:5] + narr[len(narr) // 2: len(narr) // 2 + 2]:
    t0 = float(row.get("timelineStart") or 0)
    n = min(2.5, float(row.get("duration") or 2.0))
    voice_part = dec(PROJ / "work" / "voice.m4a", t0, n)
    original = dec(pathlib.Path(str(row.get("material"))), float(row.get("start") or 0), n)
    indices = row.get("cueIndices") or []
    cue = cue_by_index.get(int(indices[0])) if indices else None
    tts = dec(PROJ / "work" / str(cue["file"]), float(cue.get("offsetInFile") or 0), n) if cue else None
    c_orig = corr(original, voice_part)
    c_tts = corr(tts, voice_part)
    verdict = "原声" if c_orig > max(c_tts, 0.25) else ("配音" if c_tts > 0.25 else "都不是")
    print(f"  t={t0:6.1f}s 「{str((cue or {}).get('text'))[:10]}」 voice↔原声 {c_orig:.3f}  voice↔配音 {c_tts:.3f} → {verdict}")
