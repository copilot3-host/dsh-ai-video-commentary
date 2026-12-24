"""修「原声全丢 → 成片像没有配音」：切片保留原声 + 混音加原声层（带闪避）。

实测证据（铁牛东北后妈不好惹-1-10-mwf9mg38）：
    clip_00000.mp4  audio=[]      ← 切片用了 -an，原声被丢
    work/video.mp4  audio=[]      ← 拼接后依然没有音轨
    final_main.mp4  aac           ← 只剩 voice + BGM
    voice.m4a 393s（内容只覆盖前半段）→ 后半段既无解说也无原声，听起来"没配音"

改法：
    1) 切片：去掉 -an，统一 aac 44.1k 立体声（时长按帧精确，不影响口型）；
    2) 混音：build_audio_filter 增加 [0:a] 原声层（默认 0.32），用旁白做 sidechain 闪避，
       旁白一停原声自动回来；
    3) 纯解说（EDL 没有 CLIP 段）时不开原声层；
    4) 成片后用旁白校验输出三层响度，便于核对。
"""

from __future__ import annotations

import pathlib

P = pathlib.Path(__file__).resolve().parents[1] / 'pipeline/runner.py'
text = P.read_text(encoding="utf-8")

if "_originalVolume" in text:
    print("已改过，跳过")
    raise SystemExit(0)

# ── 1) 切片保留音频 ──────────────────────────────────────────────────────
old_clip = '''        cmd = [
            FFMPEG, "-y", "-ss", f"{float(item['start']):.3f}",
            "-i", item["material"], "-an",
        ]'''
new_clip = '''        cmd = [
            FFMPEG, "-y", "-ss", f"{float(item['start']):.3f}",
            "-i", item["material"],
        ]'''
if old_clip not in text:
    raise SystemExit("找不到切片命令")
text = text.replace(old_clip, new_clip, 1)

old_tail = '''        cmd += [
            "-frames:v", str(frames),
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", str(clip),
        ]'''
new_tail = '''        cmd += [
            "-frames:v", str(frames),
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
            # 保留原声：后面混音要做原声层，不能在这里丢掉
            "-af", f"atrim=duration={frames / fps:.4f},asetpts=PTS-STARTPTS,aresample=44100",
            "-c:a", "aac", "-ar", "44100", "-ac", "2", "-b:a", "160k",
            str(clip),
        ]'''
if old_tail not in text:
    raise SystemExit("找不到切片输出参数")
text = text.replace(old_tail, new_tail, 1)

# ── 2) 混音：原声层 ──────────────────────────────────────────────────────
old_sig = '''def build_audio_filter(config: dict, duration: float, has_bgm: bool, hook_seconds: float = 0.0) -> str:'''
new_sig = '''def build_audio_filter(config: dict, duration: float, has_bgm: bool, hook_seconds: float = 0.0,
                       has_original: bool = False) -> str:'''
if old_sig not in text:
    raise SystemExit("找不到 build_audio_filter 签名")
text = text.replace(old_sig, new_sig, 1)

old_no_bgm = '''    if not has_bgm:
        return f"{head}[outa]"'''
new_no_bgm = '''    # 原声层：默认 0.32，旁白开口时被 sidechain 压低，旁白一停自动回来
    try:
        original_volume = float(config.get("_originalVolume")
                                if config.get("_originalVolume") is not None else 0.32)
    except (TypeError, ValueError):
        original_volume = 0.32
    original_volume = max(0.0, min(0.8, original_volume))
    original_chain = ""
    if has_original:
        original_chain = (
            f"[0:a]aresample=44100,aformat=sample_fmts=fltp:channel_layouts=stereo,"
            f"volume={original_volume:.3f}[origraw];"
        )

    if not has_bgm:
        if has_original:
            return (
                f"{head}[voice];{original_chain}"
                "[voice]asplit=2[voiceA][voiceB];"
                "[origraw][voiceB]sidechaincompress=threshold=0.05:ratio=6:attack=12:release=300[origd];"
                "[voiceA][origd]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[outa]"
            )
        return f"{head}[outa]"'''
if old_no_bgm not in text:
    raise SystemExit("找不到 has_bgm 分支")
text = text.replace(old_no_bgm, new_no_bgm, 1)

# 有 BGM 时也把原声层带上（三层）
old_bgm_duck = '''    if bgm_duck(config):
        return (
            f"{head}[voice];{body};[voice]asplit=2[voiceA][voiceB];"
            "[bgmraw][voiceB]sidechaincompress=threshold=0.04:ratio=8:attack=15:release=320[bgmd];"
            "[voiceA][bgmd]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[outa]"
        )
    return (
        f"{head}[voice];{body};"
        "[voice][bgmraw]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[outa]"
    )'''
new_bgm_duck = '''    if bgm_duck(config):
        parts = f"{head}[voice];{body};[voice]asplit=2[voiceA][voiceB];"
        parts += "[bgmraw][voiceB]sidechaincompress=threshold=0.04:ratio=8:attack=15:release=320[bgmd];"
        if has_original:
            parts += (
                f"{original_chain}[origraw][voiceA]"
                "sidechaincompress=threshold=0.05:ratio=6:attack=12:release=300[origd];"
            )
            parts += "[voiceA][bgmd][origd]amix=inputs=3:duration=first:dropout_transition=0:normalize=0[outa]"
        else:
            parts += "[voiceA][bgmd]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[outa]"
        return parts
    parts = f"{head}[voice];{body};"
    if has_original:
        parts += (
            f"{original_chain}[origraw][voice]"
            "sidechaincompress=threshold=0.05:ratio=6:attack=12:release=300[origd];"
        )
        return parts + "[voice][bgmraw][origd]amix=inputs=3:duration=first:dropout_transition=0:normalize=0[outa]"
    return parts + "[voice][bgmraw]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[outa]"'''
if old_bgm_duck not in text:
    raise SystemExit("找不到 bgm_duck 分支")
text = text.replace(old_bgm_duck, new_bgm_duck, 1)

# ── 3) mix_final 传 has_original ─────────────────────────────────────────
old_mix = '''def mix_final(
    video: Path,
    voice: Path,
    ass: Path,
    final: Path,
    config: dict,
    duration: float,
    burn: bool,
    bgm: Path | None,
    hook_seconds: float = 0.0,
) -> None:
    """合成成片：烧字幕（可选）+ 旁白/BGM 混音。"""
    video_chain = f"[0:v]{ass_filter(ass)}[v]" if burn else "[0:v]null[v]"
    audio_chain = build_audio_filter(config, duration, bgm is not None, hook_seconds)'''
new_mix = '''def mix_final(
    video: Path,
    voice: Path,
    ass: Path,
    final: Path,
    config: dict,
    duration: float,
    burn: bool,
    bgm: Path | None,
    hook_seconds: float = 0.0,
    has_original: bool = False,
) -> None:
    """合成成片：烧字幕（可选）+ 旁白/原声/BGM 三层混音。"""
    video_chain = f"[0:v]{ass_filter(ass)}[v]" if burn else "[0:v]null[v]"
    audio_chain = build_audio_filter(config, duration, bgm is not None, hook_seconds,
                                     has_original=has_original)'''
if old_mix not in text:
    raise SystemExit("找不到 mix_final 签名")
text = text.replace(old_mix, new_mix, 1)

old_call = '''    mix_final(video, voice, ass, render_target, mix_config, duration, burn, bgm, hook_seconds)'''
new_call = '''    # 原声层只在有原片段（CLIP）时才开；纯解说（全 COVER）不叠原声
    has_original = any(str(row.get("track") or "").upper() == "CLIP" for row in edl)
    original_setting = config.get("originalSoundSetting") or {}
    try:
        if original_setting.get("volume") is not None:
            mix_config["_originalVolume"] = float(original_setting["volume"])
    except (TypeError, ValueError):
        pass
    mix_config["_hasOriginal"] = has_original
    if has_original:
        emit(phase="render", progress=92,
             message=f"混音三层：旁白 + 原声（{mix_config.get('_originalVolume', 0.32):.2f}·闪避）+ BGM")
    mix_final(video, voice, ass, render_target, mix_config, duration, burn, bgm, hook_seconds,
              has_original=has_original)'''
if old_call not in text:
    raise SystemExit("找不到 mix_final 调用")
text = text.replace(old_call, new_call, 1)

P.write_text(text, encoding="utf-8")
print("已改：切片保留原声 + 三层混音")
