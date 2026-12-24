"""修「旁白中途消失」：voice.m4a 在 2:16 之后全静音，而视频有 5:25。

实测（铁牛东北后妈不好惹-1-10-mwfzhfgm，14:28 那条）：
    voice.m4a  325.6s，但 silencedetect：136.5s → 325.6s 全静音（189 秒）
    final.mp4  -15.7 dB 全程有声 → 那 189 秒只有原片原声，没有解说
    cues.json  167 条，file 全部存在（tts_*.wav 138 个）→ 不是素材缺失

定位：build_voice_track 逐段 _extract_wav 生成 audio_XXXXX.wav；
      其中中后段取出来是空音频（源短于目标/偏移越界时不会报错，只会静音），
      函数不做校验就 concat，于是整条旁白在 2:16 之后变成静音。

改法（防御 + 自愈）：
   1) 每片生成后测一次响度，静音但 cue 有文字 → 先用「整条源文件」重切；
   2) 仍静音 → 用 edge-tts 现场补录这一句（复用 tts_stage 的 voice/rate 配置）；
   3) 统计「空片数」，在日志里明确写出来（以后一眼能看到，不用再猜）。
"""

from __future__ import annotations

import pathlib

P = pathlib.Path(__file__).resolve().parents[1] / 'pipeline/runner.py'
text = P.read_text(encoding="utf-8")

if "_piece_is_silent" in text:
    print("已改过，跳过")
    raise SystemExit(0)

helper = '''

def _piece_is_silent(path: Path) -> bool:
    """薄封装：音量低于 -55 dB 视为空片。"""
    try:
        db = measure_loudness(str(path))
    except Exception:  # noqa: BLE001
        return False
    return db is not None and db <= -55.0


def _synth_line_wav(text_value: str, voice: str, rate: str, dst: Path) -> bool:
    """现场补录一句（edge-tts），成功返回 True。"""
    sentence = str(text_value or "").strip()
    if not sentence:
        return False
    try:
        import asyncio  # noqa: PLC0415

        import edge_tts  # noqa: PLC0415
    except Exception:  # noqa: BLE001
        return False
    tmp = dst.with_suffix(".synth.mp3")

    async def run_one() -> None:
        communicate = edge_tts.Communicate(sentence, voice or "zh-CN-YunxiNeural",
                                           rate=rate or "+0%", pitch="+0Hz", volume="+0%")
        await communicate.save(str(tmp))

    try:
        asyncio.run(run_one())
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

# build_one 里加：空片 → 整文件重切 → 仍空则现场补录
old_try = '''            try:
                _extract_wav(str(source), offset, cue_durations.get(cue_index, max(0.4, duration)), part)
            except Exception:  # noqa: BLE001
                _silence_wav(part, cue_durations.get(cue_index, max(0.4, duration)))'''
new_try = '''            target_len = cue_durations.get(cue_index, max(0.4, duration))
            try:
                _extract_wav(str(source), offset, target_len, part)
            except Exception:  # noqa: BLE001
                _silence_wav(part, target_len)
            # 空片自愈：偏移越界/源短于目标时会静默产出空白，这里补两次
            if _piece_is_silent(part):
                try:
                    _extract_wav(str(source), 0.0, max(0.4, float(probe_duration(source) or target_len)), part)
                except Exception:  # noqa: BLE001
                    pass
                if _piece_is_silent(part):
                    voice_name = str(project_voice or "zh-CN-YunxiNeural")
                    if not _synth_line_wav(str(cue.get("text") or ""), voice_name, str(project_rate or "+0%"), part):
                        silent_pieces.append(cue_index)'''
if old_try not in text:
    raise SystemExit("找不到 _extract_wav 调用")
text = text.replace(old_try, new_try, 1)

# build_voice_track 需要 voice/rate 配置与计数器
old_head = '''def build_voice_track(edl: list[dict], cues: list[dict], materials_info: dict, work: Path) -> Path:
    """拼旁白音轨：按 EDL 顺序从「段落音轨」里切出每条字幕的音频片元，再拼接。"""
    voice = work / "voice.m4a"'''
new_head = '''def build_voice_track(edl: list[dict], cues: list[dict], materials_info: dict, work: Path,
                      project_voice: str = "", project_rate: str = "") -> Path:
    """拼旁白音轨：按 EDL 顺序从「段落音轨」里切出每条字幕的音频片元，再拼接。"""
    voice = work / "voice.m4a"
    silent_pieces: list[int] = []'''
if old_head not in text:
    raise SystemExit("找不到 build_voice_track 头部")
text = text.replace(old_head, new_head, 1)

# concat 之后报告空片
old_ret = '''    run([FFMPEG, "-y", "-f", "concat", "-safe", "0", "-i", str(listfile), "-c:a", "aac", "-b:a", "192k", str(voice)],
         timeout=1800)
    return voice'''
new_ret = '''    run([FFMPEG, "-y", "-f", "concat", "-safe", "0", "-i", str(listfile), "-c:a", "aac", "-b:a", "192k", str(voice)],
         timeout=1800)
    if silent_pieces:
        emit(phase="render", progress=86,
             message=f"⚠ 旁白有 {len(silent_pieces)} 句没能出声（cue {silent_pieces[:5]}…），已尽量补录")
    else:
        emit(phase="render", progress=86, message=f"旁白整轨完成：{len(pieces)} 片，全部有声音")
    return voice'''
if old_ret not in text:
    raise SystemExit("找不到 concat 返回")
text = text.replace(old_ret, new_ret, 1)

# 调用处补 project_voice / project_rate
old_call = '''        voice = build_voice_track(edl, cues, materials_info, work)'''
new_call = '''        voice = build_voice_track(edl, cues, materials_info, work,
                                  project_voice=str(config.get("voice") or ""),
                                  project_rate=str(config.get("rate") or ""))'''
if old_call in text:
    text = text.replace(old_call, new_call, 1)

P.write_text(text, encoding="utf-8")
print("已加：空片自愈（重切 → 补录）+ 空片计数日志")
