"""诊断最新成片到底有没有解说：tts 文件有效性 / voice 分段响度 / 成片静音分布。"""
from __future__ import annotations

import pathlib
import subprocess
import wave

import numpy as np

W = pathlib.Path(__file__).resolve().parents[2]
FF = W / ".toolchain" / "ffmpeg" / "bin" / "ffmpeg.exe"
FP = W / ".toolchain" / "ffmpeg" / "bin" / "ffprobe.exe"
ROOT = pathlib.Path.home() / "Documents" / "DSH AI视频解说"


def duration(path: pathlib.Path) -> float:
    out = subprocess.run([str(FP), "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                         capture_output=True).stdout.decode().strip()
    try:
        return float(out)
    except ValueError:
        return 0.0


def mean_db(path: pathlib.Path, start: float = 0.0, length: float = 4.0) -> str:
    args = [str(FF), "-hide_banner"]
    if start:
        args += ["-ss", str(start)]
    if length:
        args += ["-t", str(length)]
    args += ["-i", str(path), "-af", "volumedetect", "-f", "null", "-"]
    text = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT).stdout.decode("utf-8", "replace")
    for line in text.splitlines():
        if "mean_volume" in line:
            return line.split("]")[-1].strip().replace("mean_volume: ", "")
    return "?"


def pcm_peak(path: pathlib.Path) -> float | None:
    try:
        with wave.open(str(path), "rb") as handle:
            data = np.frombuffer(handle.readframes(handle.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0
        return 20 * np.log10(max(float(np.abs(data).max()), 1e-6)) if data.size else -120.0
    except Exception:  # noqa: BLE001
        return None


videos = sorted(ROOT.glob("*/output/final.mp4"), key=lambda p: p.stat().st_mtime, reverse=True)[:3]
for video in videos:
    print(f"== {video.parent.parent.name}  {video.stat().st_mtime:.0f}  {video.stat().st_size // 1024 // 1024}MB")

project = videos[0].parent.parent
work = project / "work"
print(f"\n最新项目: {project.name}")
print("成片时长:", round(duration(project / 'output' / 'final.mp4'), 1), "s")

tts = sorted(work.glob("tts_*.wav"))
valid, invalid, peaks = 0, 0, []
for path in tts:
    peak = pcm_peak(path)
    if peak is None:
        invalid += 1
    elif peak > -45:
        valid += 1
        peaks.append(peak)
    else:
        invalid += 1
print(f"tts 文件: {len(tts)} 个 | PCM 有效 {valid} | 无效/静音 {invalid}",
      f"| 峰值 {min(peaks):.1f}~{max(peaks):.1f} dB" if peaks else "")

voice = work / "voice.m4a"
if voice.is_file():
    total = duration(voice)
    print(f"voice.m4a: {total:.1f}s | 整体 {mean_db(voice, 0, total)}")
    marks = [0, 30, 60, 90, 120, 150, 180, 210]
    print("  分段:", " ".join(f"{t}s={mean_db(voice, t, 3)}" for t in marks if t < total))
else:
    print("voice.m4a 不存在")

final = project / "output" / "final.mp4"
total = duration(final)
print(f"final.mp4 分段:", " ".join(f"{t}s={mean_db(final, t, 3)}" for t in [0, 20, 60, 100, 140, 180] if t < total))

pieces = sorted(work.glob("audio_*.wav"))
silent_pieces = sum(1 for p in pieces if (pcm_peak(p) or -120) <= -50)
print(f"audio 片段: {len(pieces)} 个 | 静音 {silent_pieces} 个")
