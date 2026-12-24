"""重建整条音轨（干净版）：只由 解说（按时间轴精确定位）+ 非解说段原声 + BGM 组成。

设计要点：
    · 解说按 cue 的 timelineStart 放置 → 与画面严格对齐；
    · 非解说段（hook/original）放该段原片原声 → 该有原声处有，且与画面对应；
    · 解说段不放入任何原片声音 → 解说时绝无原片人声；
    · 末尾写出 wav 并打印能量，便于自检（不再出现"静音画布"）。
"""
from __future__ import annotations

import json
import pathlib
import subprocess
import wave

import numpy as np

W = pathlib.Path(__file__).resolve().parents[2]
FF = W / ".toolchain" / "ffmpeg" / "bin" / "ffmpeg.exe"
OUT_DIR = W / "dsh-ai-video-commentary" / ".tmp" / "verify"
OUT_DIR.mkdir(parents=True, exist_ok=True)
RATE = 44100
PROJ = pathlib.Path.home() / "Documents" / "DSH AI视频解说" / "铁牛东北后妈不好惹-1-10-mwhgo039"
NARRATION_GAIN = 1.35
ORIGINAL_GAIN = 0.35
BGM_GAIN = 0.18


def decode(path: pathlib.Path, start: float, length: float) -> np.ndarray | None:
    """解成 (N,2) float32。"""
    dst = OUT_DIR / "_one.wav"
    res = subprocess.run([str(FF), "-y", "-hide_banner", "-loglevel", "error",
                          "-ss", f"{max(0.0, start):.3f}", "-t", f"{max(0.02, length):.3f}",
                          "-i", str(path), "-vn", "-ar", str(RATE), "-ac", "2",
                          "-c:a", "pcm_s16le", str(dst)],
                         capture_output=True, creationflags=0x08000000)
    if res.returncode != 0 or not dst.is_file():
        return None
    with wave.open(str(dst), "rb") as handle:
        raw = handle.readframes(handle.getnframes())
    if not raw:
        return None
    data = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    if data.size < 400:
        return None
    return data.reshape(-1, 2)


cfg = json.loads((PROJ / "project.json").read_text(encoding="utf-8"))["config"]
edl = json.loads((PROJ / "output" / "edl.json").read_text(encoding="utf-8"))
rows = edl if isinstance(edl, list) else edl["edl"]
timeline = json.loads((PROJ / "output" / "timeline.json").read_text(encoding="utf-8"))
cues = json.loads((PROJ / "output" / "cues.json").read_text(encoding="utf-8"))["cues"]
duration = float(timeline.get("duration") or 0)
by_index = {int(c["index"]): c for c in cues}

total = int(round(duration * RATE)) + RATE
canvas = np.zeros((total, 2), dtype=np.float32)
print(f"画布 {total} 帧（{total / RATE:.1f}s）")

# ① 解说：按 EDL 段的时间窗逐句放置
placed_narration = 0
cursor_map = {}
for row in rows:
    if str(row.get("kind")) != "narration":
        continue
    row_start = float(row.get("timelineStart") or 0)
    span = float(row.get("duration") or 0)
    cursor = row_start
    for index in (row.get("cueIndices") or []):
        cue = by_index.get(int(index))
        if not cue:
            continue
        audio = decode(PROJ / "work" / str(cue.get("file") or ""),
                       float(cue.get("offsetInFile") or 0), float(cue.get("duration") or span))
        if audio is None:
            continue
        room = max(0.0, row_start + span - cursor)
        if room <= 0.05:
            break
        keep = min(audio.shape[0], int(round(room * RATE)))
        begin = int(round(cursor * RATE))
        end = min(total, begin + keep)
        if end > begin:
            canvas[begin:end] = audio[: end - begin] * NARRATION_GAIN
            placed_narration += 1
            cursor += keep / RATE

# ② 非解说段原声
placed_original = 0
for row in rows:
    if str(row.get("kind")) == "narration":
        continue
    span = float(row.get("duration") or 0)
    if span <= 0.05:
        continue
    audio = decode(pathlib.Path(str(row.get("material") or "")), float(row.get("start") or 0), span)
    if audio is None:
        continue
    begin = int(round(float(row.get("timelineStart") or 0) * RATE))
    end = min(total, begin + audio.shape[0])
    if end > begin:
        canvas[begin:end] = audio[: end - begin] * ORIGINAL_GAIN
        placed_original += 1

# ③ BGM
placed_bgm = 0
bgm_path = pathlib.Path(str(cfg.get("bgm") or ""))
if bgm_path.is_file():
    bgm = decode(bgm_path, 0.0, duration)
    if bgm is not None:
        n = min(total, bgm.shape[0])
        canvas[:n] += bgm[:n] * BGM_GAIN
        placed_bgm = 1

print(f"放置：解说 {placed_narration} 句 / 原声 {placed_original} 段 / BGM {placed_bgm}")
print(f"画布峰值 {float(np.abs(canvas).max()):.3f}，非零帧 {int((np.abs(canvas).max(axis=1) > 0.001).sum())}")

peak = float(np.abs(canvas).max())
if peak > 0.95:
    canvas *= 0.95 / peak
    print(f"归一化：峰值 {peak:.2f} → 0.95")

wav_path = OUT_DIR / "clean-audio.wav"
with wave.open(str(wav_path), "wb") as handle:
    handle.setnchannels(2)
    handle.setsampwidth(2)
    handle.setframerate(RATE)
    handle.writeframes(np.clip(canvas, -1.0, 1.0).astype("<i2").tobytes())
print(f"写出 {wav_path.name}  {wav_path.stat().st_size // 1024 // 1024}MB")

final = OUT_DIR / "final-clean.mp4"
subprocess.run([str(FF), "-y", "-hide_banner", "-loglevel", "error",
                "-i", str(PROJ / "work" / "video.mp4"), "-i", str(wav_path),
                "-map", "0:v", "-map", "1:a", "-c:v", "copy",
                "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart",
                "-t", f"{duration:.3f}", str(final)], check=True,
               creationflags=0x08000000, timeout=3600)
print(f"输出 {final}  {final.stat().st_size // 1024 // 1024}MB")
