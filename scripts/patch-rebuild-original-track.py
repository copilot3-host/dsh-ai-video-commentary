"""彻底修两件事：① 解说段没有人声原片；② 原声与画面对齐。

根因：`video.mp4` 的音轨是逐段切片拼出来的（视频按帧切、音频按时间裁），
      越往后音频相对画面漂得越多 → 你听到的"原声和画面不对应"。
      而混音又把这轨整体叠进来，解说段自然也会带原声。

做法：不再使用 video.mp4 的音轨。按 EDL 用 numpy 重建一条「原声轨」：
      · 只有非 narration 段（hook / original）放进原声；
      · 每一段都按它自己的 timelineStart 精确放置 → 天然和画面对齐；
      · narration 段完全不放 → 解说时不可能有原片人声。
"""

from __future__ import annotations

import pathlib

P = pathlib.Path(__file__).resolve().parents[1] / 'pipeline/runner.py'
text = P.read_text(encoding="utf-8")

if "def prepare_original_track(" in text:
    print("已改过")
    raise SystemExit(0)

helper = '''def prepare_original_track(edl: list[dict], work: Path, duration: float,
                           volume: float = 0.35) -> Path | None:
    """按 EDL 重建原声轨：只放非 narration 段，并按 timelineStart 精确对齐。

    不使用 video.mp4 自带的音轨（它相对画面会累积漂移），因此原声永远和画面对应；
    narration 段不放任何原片声音，解说时不会有人声干扰。
    """
    import wave  # noqa: PLC0415

    import numpy as np  # noqa: PLC0415

    rate = 44100
    total = max(1, int(round(float(duration) * rate))) + rate
    canvas = np.zeros((total, 2), dtype=np.float32)
    scaled = max(0.0, min(1.0, float(volume)))
    placed = 0
    for row in edl:
        if str(row.get("kind") or "").lower() == "narration":
            continue
        source = pathlib.Path(str(row.get("material") or ""))
        if not source.is_file():
            continue
        begin = float(row.get("timelineStart") or 0)
        span = float(row.get("duration") or 0)
        if span <= 0.05:
            continue
        tmp = work / f"orig_{placed:03d}.wav"
        try:
            run([FFMPEG, "-y", "-hide_banner", "-loglevel", "error",
                 "-ss", f"{max(0.0, float(row.get('start') or 0)):.3f}", "-t", f"{span:.3f}",
                 "-i", str(source), "-vn", "-ar", str(rate), "-ac", "2",
                 "-c:a", "pcm_s16le", str(tmp)], timeout=600)
            with wave.open(str(tmp), "rb") as handle:
                frames = handle.readframes(handle.getnframes())
            audio = np.frombuffer(frames, dtype=np.int16).astype(np.float32).reshape(-1, 2) / 32768.0
            offset = max(0, int(round(begin * rate)))
            end = min(total, offset + audio.shape[0])
            if end > offset:
                canvas[offset:end] = audio[: end - offset] * scaled
                placed += 1
        except Exception:  # noqa: BLE001
            continue
        finally:
            tmp.unlink(missing_ok=True)
    if placed == 0:
        return None
    out = work / "original-track.wav"
    with wave.open(str(out), "wb") as handle:
        handle.setnchannels(2)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(np.clip(canvas, -1.0, 1.0).astype("<i2").tobytes())
    return out


'''

text = text.replace("def prepare_gated_original(", helper + "def prepare_gated_original(", 1)

# mix_final：优先用重建的原声轨
old = '''    prepared = bool(has_original and narration_windows
                    and config.get("mute_original_during_narration", True))
    gated_path = None
    extra_index = 2 + (1 if bgm is not None else 0)
    if prepared:
        try:
            original_volume = float(config.get("_originalVolume")
                                    if config.get("_originalVolume") is not None else 0.22)
        except (TypeError, ValueError):
            original_volume = 0.22
        gated_path = prepare_gated_original(video, Path(str(final)).parent, narration_windows, original_volume)
        prepared = gated_path is not None'''
new = '''    prepared = bool(has_original and config.get("mute_original_during_narration", True))
    gated_path = None
    extra_index = 2 + (1 if bgm is not None else 0)
    if prepared:
        try:
            original_volume = float(config.get("_originalVolume")
                                    if config.get("_originalVolume") is not None else 0.35)
        except (TypeError, ValueError):
            original_volume = 0.35
        edl_rows = config.get("_edlRows") or []
        rebuilt = prepare_original_track(edl_rows, Path(str(final)).parent, float(duration), original_volume)
        if rebuilt is not None:
            gated_path = rebuilt
        else:
            gated_path = prepare_gated_original(video, Path(str(final)).parent,
                                                narration_windows or [], original_volume)
        prepared = gated_path is not None'''
if old not in text:
    raise SystemExit("找不到 mix_final 准备段")
text = text.replace(old, new, 1)

# render_stage 把 EDL 传进 mix_config
old_cfg = '''    mix_config["_hasOriginal"] = has_original'''
new_cfg = '''    mix_config["_hasOriginal"] = has_original
    mix_config["_edlRows"] = edl'''
if old_cfg not in text:
    raise SystemExit("找不到 _hasOriginal")
text = text.replace(old_cfg, new_cfg, 1)

P.write_text(text, encoding="utf-8")
print("已加：按 EDL 重建原声轨（对齐画面、解说段无原声）")
