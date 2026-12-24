"""彻底解决：用「画布装配」重做整条音轨，只由 ①解说 ②非解说段原声 ③BGM 组成。

为什么能一次解决两个问题：
    · 每条解说按它自己的 timelineStart 放置 → 与画面严格对齐，不会有漂移；
    · 非解说段（hook/original）放该段原片原声 → 该有原声的地方有，且与画面对应；
    · 解说段不放任何原片声音 → 解说时绝无原片人声。

产物：.tmp/verify/final-clean.mp4（画面直接拷，音轨重做）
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


def decode(path: pathlib.Path, start: float, length: float) -> np.ndarray | None:
    dst = OUT_DIR / "_d.wav"
    res = subprocess.run([str(FF), "-y", "-hide_banner", "-loglevel", "error",
                          "-ss", f"{max(0.0, start):.3f}", "-t", f"{max(0.02, length):.3f}",
                          "-i", str(path), "-vn", "-ar", str(RATE), "-ac", "2",
                          "-c:a", "pcm_s16le", str(dst)],
                         capture_output=True, creationflags=0x08000000)
    if res.returncode or not dst.is_file():
        return None
    with wave.open(str(dst), "rb") as handle:
        raw = handle.readframes(handle.getnframes())
    data = np.frombuffer(raw, dtype=np.int16).astype(np.float32).reshape(-1, 2) / 32768.0
    return data if data.shape[0] > 200 else None


cfg = json.loads((PROJ / "project.json").read_text(encoding="utf-8"))["config"]
edl = json.loads((PROJ / "output" / "edl.json").read_text(encoding="utf-8"))
rows = edl if isinstance(edl, list) else edl["edl"]
timeline = json.loads((PROJ / "output" / "timeline.json").read_text(encoding="utf-8"))
cues = json.loads((PROJ / "output" / "cues.json").read_text(encoding="utf-8"))["cues"]
duration = float(timeline.get("duration") or 0)
cue_by_index = {int(c["index"]): c for c in cues}

total = int(duration * RATE) + RATE
canvas = np.zeros((total, 2), dtype=np.float32)

def place(audio: np.ndarray, at: float, limit: float) -> None:
    begin = max(0, int(round(at * RATE)))
    room = max(0, int(round(limit * RATE)))
    take = audio[:room] if room else audio
    end = min(total, begin + take.shape[0])
    if end > begin:
        canvas[begin:end] += take[: end - begin]

narration_count = 0
original_count = 0
for row in rows:
    start = float(row.get("timelineStart") or 0)
    span = float(row.get("duration") or 0)
    if span <= 0.02:
        continue
    if str(row.get("kind")) == "narration":
        cursor = start
        indices = row.get("cueIndices") or ([row["cue"]] if row.get("cue") is not None else [])
        for index in indices:
            cue = cue_by_index.get(int(index))
            if not cue:
                continue
            audio = decode(PROJ / "work" / str(cue.get("file") or ""),
                           float(cue.get("offsetInFile") or 0), float(cue.get("duration") or span))
            if audio is None:
                continue
            room = max(0.0, start + span - cursor)
            if room <= 0.05:
                break
            # 解说音量：相对原始偏低，这里统一抬到与成片一致
            audio = audio * 1.35
            place(audio, cursor, room)
            cursor += min(audio.shape[0] / RATE, room)
            narration_count += 1
    else:
        audio = decode(pathlib.Path(str(row.get("material") or "")), float(row.get("start") or 0), span)
        if audio is not None:
            place(audio * 0.35, start, span)
            original_count += 1

# BGM：归一化到 -26 LUFS 左右（这里给一个保守音量 0.18）
bgm_path = pathlib.Path(str(cfg.get("bgm") or ""))
if bgm_path.is_file():
    bgm = decode(bgm_path, 0.0, duration)
    if bgm is not None:
        n = min(total, bgm.shape[0])
        canvas[:n] += bgm[:n] * 0.18

wav_path = OUT_DIR / "clean-audio.wav"
with wave.open(str(wav_path), "wb") as handle:
    handle.setnchannels(2)
    handle.setsampwidth(2)
    handle.setframerate(RATE)
    handle.writeframes(np.clip(canvas, -1.0, 1.0).astype("<i2").tobytes())

final = OUT_DIR / "final-clean.mp4"
subprocess.run([str(FF), "-y", "-hide_banner", "-loglevel", "error",
                "-i", str(PROJ / "work" / "video.mp4"), "-i", str(wav_path),
                "-map", "0:v", "-map", "1:a", "-c:v", "copy",
                "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart",
                "-t", f"{duration:.3f}", str(final)], check=True,
               creationflags=0x08000000, timeout=3600)
print(f"解说段 {narration_count} 条 / 原片段 {original_count} 段 / 时长 {duration:.1f}s")
print(f"输出：{final}  {final.stat().st_size // 1024 // 1024}MB")
