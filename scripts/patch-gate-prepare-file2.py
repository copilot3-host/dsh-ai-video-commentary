"""修上一步留下的语法错误：整块替换 original_chain 构建段。"""
from __future__ import annotations

import pathlib
import shutil

P = pathlib.Path(__file__).resolve().parents[1] / 'pipeline/runner.py'
backup = P.with_suffix(".py.bak-gatefile")
if backup.is_file():
    shutil.copy2(backup, P)
    print("已回滚到打补丁前")

text = P.read_text(encoding="utf-8")

# 1) 签名加参数
text = text.replace(
    '''                       narration_windows: list[tuple[float, float]] | None = None) -> str:''',
    '''                       narration_windows: list[tuple[float, float]] | None = None,
                       original_label: str = "[0:a]",
                       original_prepared: bool = False) -> str:''',
    1,
)

# 2) 整块替换 original_chain 构建
start = text.find('    original_chain = ""')
end = text.find("    if not has_bgm:")
if start == -1 or end == -1:
    raise SystemExit("找不到 original_chain 块")
block = '''    original_chain = ""
    if has_original and original_prepared:
        # 传进来的是「已静音 + 已调音量」的独立音轨，直接进 amix
        original_chain = (
            f"{original_label}aresample=44100,"
            "aformat=sample_fmts=fltp:channel_layouts=stereo[origraw];"
        )
    elif has_original:
        original_chain = (
            f"{original_label}aresample=44100,"
            f"aformat=sample_fmts=fltp:channel_layouts=stereo,"
            f"volume={original_volume:.3f}[origraw];"
        )

'''
text = text[:start] + block + text[end:]

# 3) 加 prepare_gated_original 函数
if "def prepare_gated_original(" not in text:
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
    text = text.replace("def build_audio_filter(", helper + "def build_audio_filter(", 1)

# 4) mix_final：门控时用预生成文件
old_mix = '''    video_chain = f"[0:v]{ass_filter(ass)}[v]" if burn else "[0:v]null[v]"
    audio_chain = build_audio_filter(config, duration, bgm is not None, hook_seconds,
                                     has_original=has_original,
                                     narration_windows=narration_windows)
    cmd = [FFMPEG, "-y", "-i", str(video), "-i", str(voice)]
    if bgm is not None:
        cmd += ["-stream_loop", "-1", "-i", str(bgm)]'''
new_mix = '''    video_chain = f"[0:v]{ass_filter(ass)}[v]" if burn else "[0:v]null[v]"
    prepared = bool(has_original and narration_windows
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
if old_mix not in text:
    raise SystemExit("找不到 mix_final 主体")
text = text.replace(old_mix, new_mix, 1)

P.write_text(text, encoding="utf-8")
print("已重做：预生成静音原声 + 混音接入")
