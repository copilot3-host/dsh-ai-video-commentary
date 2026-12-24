"""按真实缩进（20 空格）给 build_voice_track 加空片自愈。"""

from __future__ import annotations

import pathlib

P = pathlib.Path(__file__).resolve().parents[1] / 'pipeline/runner.py'
text = P.read_text(encoding="utf-8")

if "_piece_is_silent" in text:
    print("已改过")
    raise SystemExit(0)

helper = '''def _piece_is_silent(path: Path) -> bool:
    """音量低于 -50 dB 视为空片（ffmpeg 偏移越界时会静默产出空白）。"""
    try:
        db = measure_loudness(str(path))
    except Exception:  # noqa: BLE001
        return False
    return db is not None and db <= -50.0


def _synth_line_wav(line: str, voice: str, rate: str, dst: Path) -> bool:
    """现场补录一句（edge-tts）。"""
    sentence = str(line or "").strip()
    if not sentence:
        return False
    try:
        import asyncio  # noqa: PLC0415

        import edge_tts  # noqa: PLC0415
    except Exception:  # noqa: BLE001
        return False
    tmp = dst.with_suffix(".synth.mp3")

    async def one() -> None:
        communicate = edge_tts.Communicate(sentence, voice or "zh-CN-YunxiNeural",
                                           rate=rate or "+0%", pitch="+0Hz", volume="+0%")
        await communicate.save(str(tmp))

    try:
        asyncio.run(one())
        if not tmp.is_file() or tmp.stat().st_size < 1024:
            return False
        run([FFMPEG, "-y", "-i", str(tmp), "-vn", "-ar", "44100", "-ac", "2",
             "-c:a", "pcm_s16le", str(dst)], timeout=300)
        tmp.unlink(missing_ok=True)
        return True
    except Exception:  # noqa: BLE001
        return False


'''

anchor = "def build_voice_track("
if anchor not in text:
    raise SystemExit("找不到 build_voice_track")
text = text.replace(anchor, helper + anchor, 1)

I = " " * 20
old = (
    I + "if source.exists():\n"
    + I + "    try:\n"
    + I + "        _extract_wav(str(source), offset, cue_durations.get(cue_index, max(0.4, duration)), part)\n"
    + I + "    except Exception:  # noqa: BLE001\n"
    + I + "        _silence_wav(part, cue_durations.get(cue_index, max(0.4, duration)))"
)
new = (
    I + "if source.exists():\n"
    + I + "    target_len = cue_durations.get(cue_index, max(0.4, duration))\n"
    + I + "    try:\n"
    + I + "        _extract_wav(str(source), offset, target_len, part)\n"
    + I + "    except Exception:  # noqa: BLE001\n"
    + I + "        _silence_wav(part, target_len)\n"
    + I + "    # 空片自愈：偏移越界/源短于目标时 ffmpeg 不报错，只产出静音\n"
    + I + "    if _piece_is_silent(part):\n"
    + I + "        try:\n"
    + I + "            source_len = float(probe_duration(source) or target_len)\n"
    + I + "        except Exception:  # noqa: BLE001\n"
    + I + "            source_len = target_len\n"
    + I + "        try:\n"
    + I + "            _extract_wav(str(source), 0.0, max(0.4, source_len), part)\n"
    + I + "        except Exception:  # noqa: BLE001\n"
    + I + "            pass\n"
    + I + "        if _piece_is_silent(part) and not _synth_line_wav(\n"
    + I + "                str(cue.get(\"text\") or \"\"), project_voice, project_rate, part):\n"
    + I + "            silent_cues.append(int(cue_index))"
)
if old not in text:
    raise SystemExit("空片自愈块未命中")
text = text.replace(old, new, 1)

old_head = '''def build_voice_track(edl: list[dict], cues: list[dict], materials_info: dict, work: Path) -> Path:
    """拼旁白音轨：按 EDL 顺序从「段落音轨」里切出每条字幕的音频片元，再拼接。"""
    voice = work / "voice.m4a"'''
new_head = '''def build_voice_track(edl: list[dict], cues: list[dict], materials_info: dict, work: Path,
                      project_voice: str = "", project_rate: str = "") -> Path:
    """拼旁白音轨：按 EDL 顺序从「段落音轨」里切出每条字幕的音频片元，再拼接。"""
    voice = work / "voice.m4a"
    silent_cues: list[int] = []'''
if old_head not in text:
    raise SystemExit("找不到 build_voice_track 头")
text = text.replace(old_head, new_head, 1)

old_ret = '''    run([FFMPEG, "-y", "-f", "concat", "-safe", "0", "-i", str(listfile), "-c:a", "aac", "-b:a", "192k", str(voice)],
         timeout=1800)
    return voice'''
new_ret = '''    run([FFMPEG, "-y", "-f", "concat", "-safe", "0", "-i", str(listfile), "-c:a", "aac", "-b:a", "192k", str(voice)],
         timeout=1800)
    if silent_cues:
        emit(phase="render", progress=86,
             message=f"⚠ 旁白 {len(silent_cues)} 句仍无声（cue {silent_cues[:6]}），已尝试重切与补录")
    else:
        emit(phase="render", progress=86, message=f"旁白整轨完成：{len(pieces)} 片，全部有声")
    return voice'''
if old_ret not in text:
    raise SystemExit("找不到 concat 返回")
text = text.replace(old_ret, new_ret, 1)

old_call = "        voice = build_voice_track(edl, cues, materials_info, work)"
new_call = '''        voice = build_voice_track(edl, cues, materials_info, work,
                                  project_voice=str(config.get("voice") or ""),
                                  project_rate=str(config.get("rate") or ""))'''
if old_call in text:
    text = text.replace(old_call, new_call, 1)

P.write_text(text, encoding="utf-8")
print("已加：空片自愈（整文件重切 → edge-tts 补录 → 计数告警）")
