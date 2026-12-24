"""原声门控改为「预先生成静音后的原声文件」，不再用 ffmpeg 表达式。

原因：`volume='if(between(...))'` 与转义写法在当前 ffmpeg 构建上都报 EINVAL（滤镜参数解析）。

新做法（确定性，零表达式）：
    1) 从 video.mp4 解出原声音轨 → PCM；
    2) numpy 在解说区间把样本清零，其余乘以设定音量，写成 work/original-gated.wav；
    3) 混音时把它当作独立输入（-i）直接进 amix。
"""

from __future__ import annotations

import pathlib

P = pathlib.Path(__file__).resolve().parents[1] / 'pipeline/runner.py'
text = P.read_text(encoding="utf-8")

if "def prepare_gated_original(" in text:
    print("已改过")
    raise SystemExit(0)

helper = '''def prepare_gated_original(video: Path, work: Path, windows: list[tuple[float, float]],
                           volume: float = 0.22) -> Path | None:
    """把原声音轨按解说区间静音后落成 wav，供混音直接使用（不用 ffmpeg 表达式）。"""
    import wave  # noqa: PLC0415

    import numpy as np  # noqa: PLC0415

    raw = work / "original-raw.wav"
    gated = work / "original-gated.wav"
    try:
        run([FFMPEG, "-y", "-hide_banner", "-loglevel", "error", "-i", str(video),
             "-vn", "-ar", "44100", "-ac", "2", "-c:a", "pcm_s16le", str(raw)], timeout=1800)
    except Exception:  # noqa: BLE001
        return None
    try:
        with wave.open(str(raw), "rb") as handle:
            channels = handle.getnchannels()
            rate = handle.getframerate()
            frames = handle.readframes(handle.getnframes())
        data = np.frombuffer(frames, dtype=np.int16).astype(np.float32).reshape(-1, channels)
        for begin, end in windows:
            lo = max(0, int(begin * rate))
            hi = min(data.shape[0], int(end * rate))
            if hi > lo:
                data[lo:hi] = 0.0
        data *= max(0.0, min(1.0, float(volume)))
        with wave.open(str(gated), "wb") as handle:
            handle.setnchannels(channels)
            handle.setsampwidth(2)
            handle.setframerate(rate)
            handle.writeframes(np.clip(data, -1.0, 1.0).astype("<i2").tobytes())
        raw.unlink(missing_ok=True)
        return gated
    except Exception:  # noqa: BLE001
        return None


'''

anchor = "def build_audio_filter("
if anchor not in text:
    raise SystemExit("找不到 build_audio_filter")
text = text.replace(anchor, helper + anchor, 1)

# build_audio_filter 支持外部原声输入标签
old_sig = '''def build_audio_filter(config: dict, duration: float, has_bgm: bool, hook_seconds: float = 0.0,
                       has_original: bool = False,
                       narration_windows: list[tuple[float, float]] | None = None) -> str:'''
new_sig = '''def build_audio_filter(config: dict, duration: float, has_bgm: bool, hook_seconds: float = 0.0,
                       has_original: bool = False,
                       narration_windows: list[tuple[float, float]] | None = None,
                       original_label: str = "[0:a]",
                       original_prepared: bool = False) -> str:'''
if old_sig not in text:
    raise SystemExit("找不到签名")
text = text.replace(old_sig, new_sig, 1)

old_chain = '''    original_chain = ""
    if has_original:'''
new_chain = '''    original_chain = ""
    if has_original and original_prepared:
        # 已经是「门控 + 音量」处理过的独立音轨，直接进 amix
        original_chain = (
            f"{original_label}aresample=44100,"
            "aformat=sample_fmts=fltp:channel_layouts=stereo[origraw];"
        )
    elif has_original:'''
if old_chain not in text:
    raise SystemExit("找不到 original_chain 起点")
text = text.replace(old_chain, new_chain, 1)

# 去掉原来的表达式分支（保留纯音量分支作为兜底）
old_expr_start = '''        mute_during = bool(config.get("mute_original_during_narration", True))'''
old_expr_end = '''            original_chain = (
                f"[0:a]aresample=44100,aformat=sample_fmts=fltp:channel_layouts=stereo,"
                f"volume=if({escaped}\\\\,0\\\\,{original_volume:.3f}):eval=frame[origraw];"
            )'''
start = text.find(old_expr_start)
end = text.find(old_expr_end)
if start == -1 or end == -1:
    raise SystemExit("找不到表达式分支")
end += len(old_expr_end)
fallback = '''        original_chain = (
            f"{original_label}aresample=44100,"
            f"aformat=sample_fmts=fltp:channel_layouts=stereo,"
            f"volume={original_volume:.3f}[origraw];"
        )'''
text = text[:start] + fallback + text[end:]

# mix_final：需要门控时先生成 gated 文件并经额外输入传入
old_mix_body = '''    video_chain = f"[0:v]{ass_filter(ass)}[v]" if burn else "[0:v]null[v]"
    audio_chain = build_audio_filter(config, duration, bgm is not None, hook_seconds,
                                     has_original=has_original,
                                     narration_windows=narration_windows)
    cmd = [FFMPEG, "-y", "-i", str(video), "-i", str(voice)]
    if bgm is not None:
        cmd += ["-stream_loop", "-1", "-i", str(bgm)]'''
new_mix_body = '''    video_chain = f"[0:v]{ass_filter(ass)}[v]" if burn else "[0:v]null[v]"
    gated_path = None
    extra_index = 2 + (1 if bgm is not None else 0)
    prepared = bool(has_original and narration_windows and config.get("mute_original_during_narration", True))
    if prepared:
        try:
            original_volume = float(config.get("_originalVolume")
                                    if config.get("_originalVolume") is not None else 0.22)
        except (TypeError, ValueError):
            original_volume = 0.22
        gated_path = prepare_gated_original(video, Path(str(final)).parent, narration_windows, original_volume)
        prepared = gated_path is not None
    audio_chain = build_audio_filter(
        config, duration, bgm is not None, hook_seconds,
        has_original=has_original,
        narration_windows=narration_windows,
        original_label=f"[{extra_index}:a]" if prepared else "[0:a]",
        original_prepared=prepared,
    )
    cmd = [FFMPEG, "-y", "-i", str(video), "-i", str(voice)]
    if bgm is not None:
        cmd += ["-stream_loop", "-1", "-i", str(bgm)]
    if prepared and gated_path is not None:
        cmd += ["-i", str(gated_path)]'''
if old_mix_body not in text:
    raise SystemExit("找不到 mix_final 主体")
text = text.replace(old_mix_body, new_mix_body, 1)

P.write_text(text, encoding="utf-8")
print("已改：原声门控改为预生成静音文件（无表达式）")
