"""重做旁白轨装配：按「时间轴画布」放置，不再顺序 concat（消除累积/随机漂移）。

问题：旧实现把每条 cue 的音频依次 concat，段落之间的时长靠 cue.duration 估算，
      一旦估算与实际音频长度不一致，就会出现 ±0.3~1.3s 的错位（用户反馈"解说和画面对不上"）。

新做法：
    1) 建一条与成片等长的静音画布（44.1k 立体声）；
    2) 遍历 EDL：narration 段把它的每条 cue 音频按「该段 timelineStart + 段内累计」贴上去；
       非 narration 段（hook/original）贴该段原片原声；
    3) 段内累计用「实际音频长度」，超出段尾就截断——保证每一段都从自己的时间点开始，误差不累积。
"""

from __future__ import annotations

import pathlib
import subprocess
import wave

import numpy as np

W = pathlib.Path(__file__).resolve().parents[2]
FF = W / ".toolchain" / "ffmpeg" / "bin" / "ffmpeg.exe"
RATE = 44100
TMP = W / "dsh-ai-video-commentary" / ".tmp"
TMP.mkdir(parents=True, exist_ok=True)


def decode_mono(path: pathlib.Path, start: float, length: float) -> np.ndarray | None:
    """解码成单声道 44.1k float32。"""
    dst = TMP / "_dec.wav"
    res = subprocess.run([str(FF), "-y", "-hide_banner", "-loglevel", "error",
                          "-ss", f"{max(0.0, start):.3f}", "-t", f"{max(0.02, length):.3f}",
                          "-i", str(path), "-vn", "-ar", str(RATE), "-ac", "1",
                          "-c:a", "pcm_s16le", str(dst)], capture_output=True, creationflags=0x08000000)
    if res.returncode or not dst.is_file():
        return None
    with wave.open(str(dst), "rb") as handle:
        raw = handle.readframes(handle.getnframes())
    data = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    return data if data.size else None


def build_voice_canvas(edl: list[dict], cues: list[dict], duration: float,
                       work: pathlib.Path, out: pathlib.Path) -> dict:
    cue_by_index = {int(cue["index"]): cue for cue in cues}
    total = int(round(duration * RATE)) + RATE
    canvas = np.zeros(total, dtype=np.float32)

    def place(samples: np.ndarray, at: float, limit: float) -> int:
        begin = max(0, int(round(at * RATE)))
        room = max(0, int(round(limit * RATE)))
        take = samples[:room] if room else samples
        end = min(total, begin + take.size)
        if end > begin:
            canvas[begin:end] += take[: end - begin]
        return begin + take.size

    placed = 0
    missing = 0
    for row in edl:
        start = float(row.get("timelineStart") or 0)
        span = float(row.get("duration") or 0)
        kind = str(row.get("kind") or "")
        if kind == "narration":
            cursor = start
            indices = row.get("cueIndices") or ([row["cue"]] if row.get("cue") is not None else [])
            for index in indices:
                cue = cue_by_index.get(int(index))
                if not cue:
                    continue
                src = work / str(cue.get("file") or "")
                if not src.is_file():
                    missing += 1
                    continue
                audio = decode_mono(src, float(cue.get("offsetInFile") or 0), float(cue.get("duration") or span))
                if audio is None:
                    missing += 1
                    continue
                # 语音不越过这一段的时间尾巴，避免压到下一段
                audio = audio[: max(0, int(round((start + span - cursor) * RATE)))] if span > 0 else audio
                cursor = place(audio, cursor, max(0.0, start + span - cursor)) / RATE
                placed += 1
        else:
            src = pathlib.Path(str(row.get("material") or ""))
            if src.is_file() and span > 0:
                audio = decode_mono(src, float(row.get("start") or 0), span)
                if audio is not None:
                    place(audio, start, span)
                    placed += 1

    stereo = np.repeat((np.clip(canvas, -1.0, 1.0) * 32767.0).astype("<i2")[:, None], 2, axis=1)
    wav_path = out.with_suffix(".wav")
    with wave.open(str(wav_path), "wb") as handle:
        handle.setnchannels(2)
        handle.setsampwidth(2)
        handle.setframerate(RATE)
        handle.writeframes(stereo.tobytes())
    subprocess.run([str(FF), "-y", "-hide_banner", "-loglevel", "error", "-i", str(wav_path),
                    "-c:a", "aac", "-b:a", "192k", str(out)], check=True,
                   creationflags=0x08000000, timeout=1800)
    wav_path.unlink(missing_ok=True)
    return {"placed": placed, "missing": missing, "seconds": round(total / RATE, 2)}


def measure_drift(voice: pathlib.Path, cues: list[dict], work: pathlib.Path, samples: int = 8) -> list[tuple[float, float]]:
    def dec(path: pathlib.Path, start: float, length: float) -> np.ndarray | None:
        return decode_mono(path, start, length)

    results = []
    step = max(1, len(cues) // samples)
    for cue in cues[::step]:
        t = float(cue.get("start") or 0)
        if t < 1:
            continue
        length = min(2.5, max(1.0, float(cue.get("duration") or 2.0)))
        src = work / str(cue.get("file") or "")
        if not src.is_file():
            continue
        a = dec(voice, t, length)
        b = dec(src, float(cue.get("offsetInFile") or 0), length)
        if a is None or b is None:
            continue
        n = min(a.size, b.size)
        if n < 2400:
            continue
        x0, y0 = a[:n] - a[:n].mean(), b[:n] - b[:n].mean()
        best, lag_best = 0.0, 0
        limit = int(2.0 * RATE)
        for lag in range(-limit, limit + 1, 40):
            x, y = (x0[lag:], y0[: n - lag]) if lag >= 0 else (x0[: n + lag], y0[-lag:])
            if x.size < 1600 or y.size < 1600:
                continue
            score = abs(float(np.dot(x, y) / ((np.linalg.norm(x) * np.linalg.norm(y)) or 1.0)))
            if score > best:
                best, lag_best = score, lag
        results.append((t, lag_best / RATE))
    return results


if __name__ == "__main__":
    import json

    proj = pathlib.Path.home() / "Documents" / "DSH AI视频解说" / "铁牛东北后妈不好惹-1-10-mwhgo039"
    edl = json.loads((proj / "output" / "edl.json").read_text(encoding="utf-8"))
    rows = edl if isinstance(edl, list) else edl.get("edl")
    cues = json.loads((proj / "output" / "cues.json").read_text(encoding="utf-8"))["cues"]
    timeline = json.loads((proj / "output" / "timeline.json").read_text(encoding="utf-8"))
    out = TMP / "voice_canvas.m4a"
    info = build_voice_canvas(rows, cues, float(timeline.get("duration") or 0), proj / "work", out)
    print("画布装配:", info)
    drift = measure_drift(out, cues, proj / "work")
    for t, lag in drift:
        print(f"  t={t:6.1f}s 漂移 {lag:+.2f}s")
    if drift:
        worst = max(abs(lag) for _, lag in drift)
        print(f"最大漂移 {worst:.2f}s")
