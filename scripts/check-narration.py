"""检查某个项目的成片里到底有没有旁白（互相关法）。用法：python scripts/check-narration.py <项目目录名>"""
from __future__ import annotations

import json
import pathlib
import subprocess
import sys
import wave

import numpy as np

W = pathlib.Path(__file__).resolve().parent.parent.parent
FF = W / ".toolchain" / "ffmpeg" / "bin" / "ffmpeg.exe"
TMP = pathlib.Path(__file__).resolve().parent.parent / ".tmp"
ROOT = pathlib.Path.home() / "Documents" / "DSH AI视频解说"


def decode(path: pathlib.Path, start: float, length: float) -> np.ndarray:
    TMP.mkdir(parents=True, exist_ok=True)
    dst = TMP / "chk.wav"
    subprocess.run([str(FF), "-y", "-hide_banner", "-loglevel", "error",
                    "-ss", f"{start:.3f}", "-t", f"{length:.3f}", "-i", str(path),
                    "-vn", "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le", str(dst)],
                   check=True, creationflags=0x08000000, timeout=300)
    with wave.open(str(dst), "rb") as handle:
        raw = handle.readframes(handle.getnframes())
    return np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0


def corr(a: np.ndarray, b: np.ndarray, max_lag: int = 2400) -> float:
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


def main() -> None:
    name = sys.argv[1] if len(sys.argv) > 1 else ""
    projects = sorted([p for p in ROOT.iterdir() if p.is_dir()], key=lambda p: p.stat().st_mtime, reverse=True)
    project = next((p for p in projects if name and name in p.name), None) or projects[0]
    print(f"项目: {project.name}")
    cues = json.loads((project / "output" / "cues.json").read_text(encoding="utf-8"))["cues"]
    voice = project / "work" / "voice.m4a"
    final = project / "output" / "final.mp4"
    if not voice.is_file() or not final.is_file():
        print("缺少 voice.m4a 或 final.mp4")
        return
    hits = 0
    total = 0
    for cue in cues[:12]:
        start = float(cue.get("timelineStart") or 0)
        if start <= 0.5:
            continue
        total += 1
        a = decode(project / "work" / str(cue.get("file")), 0.0, min(4.0, float(cue.get("duration") or 4.0)))
        b = decode(final, start, min(4.0, float(cue.get("duration") or 4.0)))
        score = corr(a, b)
        if score > 0.25:
            hits += 1
        print(f"  {start:6.1f}s 「{str(cue.get('text'))[:12]}」 相关 {score:.3f}")
    print(f"结论: {hits}/{total} 个解说位置能在成片里找到对应语音")
    print("→ 旁白在成片里" if hits >= max(1, total // 2) else "→ 旁白没有混进成片")


if __name__ == "__main__":
    main()
