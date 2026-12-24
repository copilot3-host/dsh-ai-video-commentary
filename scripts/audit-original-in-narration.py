"""审计「解说时是否还有原声」：分别看 voice.m4a 与 final.mp4 里有没有原片声音。"""
from __future__ import annotations

import json
import pathlib
import subprocess
import time
import wave

import numpy as np

W = pathlib.Path(__file__).resolve().parents[2]
FF = W / ".toolchain" / "ffmpeg" / "bin" / "ffmpeg.exe"
TMP = W / "dsh-ai-video-commentary" / ".tmp"
ROOT = pathlib.Path.home() / "Documents" / "DSH AI视频解说"
TMP.mkdir(parents=True, exist_ok=True)


def dec(path: pathlib.Path, start: float, length: float = 3.0) -> np.ndarray:
    dst = TMP / "a.wav"
    subprocess.run([str(FF), "-y", "-hide_banner", "-loglevel", "error",
                    "-ss", f"{start:.3f}", "-t", f"{length:.3f}", "-i", str(path),
                    "-vn", "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le", str(dst)],
                   check=True, creationflags=0x08000000)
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
    videos = sorted(ROOT.glob("*/output/final.mp4"), key=lambda p: p.stat().st_mtime, reverse=True)[:3]
    for v in videos:
        print(f"  {time.strftime('%m-%d %H:%M', time.localtime(v.stat().st_mtime))}  "
              f"{v.stat().st_size // 1024 // 1024}MB  {v.parent.parent.name}")
    project = videos[0].parent.parent
    print(f"\n审计对象: {project.name}")
    timeline = json.loads((project / "output" / "timeline.json").read_text(encoding="utf-8"))
    cues = timeline.get("cues") or []
    windows = []
    for cue in cues:
        begin = float(cue.get("timelineStart") if cue.get("timelineStart") is not None else (cue.get("start") or 0))
        length = float(cue.get("duration") or 0)
        if length <= 0.05 and cue.get("end") is not None:
            length = max(0.0, float(cue["end"]) - begin)
        if length > 0.6:
            windows.append((begin + 0.2, min(2.5, length - 0.2)))
    voice = project / "work" / "voice.m4a"
    video = project / "work" / "video.mp4"
    final = project / "output" / "final.mp4"
    print(f"解说窗口 {len(windows)} 个\n")
    for start, length in windows[:5]:
        src = dec(video, start, length)
        vc = dec(voice, start, length)
        fc = dec(final, start, length)
        cue = next((c for c in cues if abs(float(c.get('start') or 0) - start) < 0.4), None)
        cue_audio = dec(project / "work" / str(cue['file']), 0.0, length) if cue and cue.get("file") else np.zeros(1, dtype=np.float32)
        print(f"t={start:6.1f}s  旁白轨↔原声 {corr(src, vc):.3f}   成片↔原声 {corr(src, fc):.3f}   成片↔该句配音 {corr(cue_audio, fc):.3f}")


if __name__ == "__main__":
    main()
