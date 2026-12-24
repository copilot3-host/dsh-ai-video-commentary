"""逐阶段定位：cue 原句 → voice.m4a → work/video.mp4 → final_main.mp4 → output/final.mp4。"""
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
OUT.mkdir(parents=True, exist_ok=True)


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
        x, y = (a[lag:], b[: n - lag]) if lag >= 0 else (a[: n + lag], b[-lag:])
        if x.size < 1600:
            continue
        best = max(best, abs(float(np.dot(x, y) / ((np.linalg.norm(x) * np.linalg.norm(y)) or 1.0))))
    return best


cues = json.loads((PROJ / "output" / "cues.json").read_text(encoding="utf-8"))["cues"]
edl = json.loads((PROJ / "output" / "edl.json").read_text(encoding="utf-8"))
rows = edl if isinstance(edl, list) else edl.get("edl")
narr = [r for r in rows if str(r.get("kind")) == "narration"]

print(f"narration 段数 {len(narr)}；work 目录文件：")
for p in sorted((PROJ / "work").glob("*.mp4")):
    print(f"   {p.name}  {p.stat().st_size // 1024 // 1024}MB")

for row in narr[:2]:
    t0 = float(row.get("timelineStart") or 0)
    cue = next((c for c in cues if int(c.get("index")) == int(row["cueIndices"][0])), None)
    if not cue:
        continue
    a = decode(PROJ / "work" / str(cue["file"]), 0.0, 4.0, OUT / "c.wav")
    print(f"\nt={t0:.1f}s  cue 「{str(cue['text'])[:14]}」  file={cue['file']}")
    for name, path in (("voice.m4a", PROJ / "work" / "voice.m4a"),
                       ("work/video.mp4", PROJ / "work" / "video.mp4"),
                       ("final_main.mp4", PROJ / "work" / "final_main.mp4"),
                       ("output/final.mp4", PROJ / "output" / "final.mp4")):
        if not path.is_file():
            print(f"   {name:18s} 不存在")
            continue
        b = decode(path, t0, 4.0, OUT / "x.wav")
        print(f"   {name:18s} ↔ cue 相关 {corr(a, b):.3f}")
