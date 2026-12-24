"""重新合成该项目的 138 句旁白（现有文件全是 −70 dB 空音频），并给 TTS 加防静音校验。

根因链（已验证）：
    1) edge-tts 拉流时连接中断 → tts_XXX.mp3 是残缺 AAC（ffmpeg 报 decode_band_types 错误）
    2) _trim_silence 解码失败 → audio.size==0 → 直接写 _silence_wav（纯静音 .wav）
    3) synth_group 只看 raw.stat().st_size > 0 就当作成功 → 静音被当成配音
    4) 成片里旁白整轨全静音 → 听起来"没有解说配音"

本脚本：
    A. 给 synth_group 加"合成后校验"：静音/解码失败 → 当作失败重试，三次仍失败就报错
    B. 用当前可用的 edge-tts 重新合成现有项目的全部台词，逐句校验响度
"""

from __future__ import annotations

import asyncio
import json
import pathlib
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pipeline"))
import runner as r  # noqa: E402

PROJECT = pathlib.Path.home() / "Documents" / "DSH AI视频解说" / "铁牛东北后妈不好惹-1-10-mwfzhfgm"


def patch_synth_guard() -> None:
    """A. 合成后校验：解码不出声音就走重试，别把静音当成功。"""
    path = ROOT / "pipeline" / "runner.py"
    text = path.read_text(encoding="utf-8")
    if "_tts_audio_ok" in text:
        print("A. 已有校验，跳过")
        return
    old = (
        " " * 20 + "if raw.exists() and raw.stat().st_size > 0:\n"
        + " " * 24 + 'trimmed = work / f"tts_{index:03d}.wav"\n'
        + " " * 24 + "_trim_silence(raw, trimmed, tempo, line_pause)\n"
        + " " * 24 + "return index, trimmed"
    )
    new = (
        " " * 20 + "if raw.exists() and raw.stat().st_size > 0:\n"
        + " " * 24 + 'trimmed = work / f"tts_{index:03d}.wav"\n'
        + " " * 24 + "_trim_silence(raw, trimmed, tempo, line_pause)\n"
        + " " * 24 + "if not _tts_audio_ok(trimmed):\n"
        + " " * 28 + 'raise RuntimeError(f"合成结果无声（{trimmed.name}）")\n'
        + " " * 24 + "return index, trimmed"
    )
    if old not in text:
        raise SystemExit("找不到 synth_group 成功分支")
    text = text.replace(old, new, 1)

    helper = '''

def _tts_audio_ok(path: Path, min_db: float = -45.0) -> bool:
    """配音文件是否真的有声音（解码成功且不是静音）。"""
    audio = _decode_audio_mono(path, TTS_SAMPLE_RATE)
    if audio is None or getattr(audio, "size", 0) == 0:
        return False
    try:
        import numpy as np  # noqa: PLC0415

        peak = float(np.abs(audio).max())
        return peak > 10 ** (min_db / 20.0)
    except Exception:  # noqa: BLE001
        db = measure_loudness(str(path))
        return db is not None and db > min_db

'''
    anchor = "def _trim_silence("
    if anchor not in text:
        raise SystemExit("找不到 _trim_silence")
    text = text.replace(anchor, helper + anchor, 1)
    path.write_text(text, encoding="utf-8")
    print("A. synth_group 已加防静音校验")


def regen() -> None:
    """B. 重新合成该项目的每句旁白。"""
    import edge_tts  # noqa: PLC0415

    work = PROJECT / "work"
    cues = json.loads((PROJECT / "output" / "cues.json").read_text(encoding="utf-8"))["cues"]
    project = json.loads((PROJECT / "project.json").read_text(encoding="utf-8"))
    config = project.get("config") or {}
    voice = str(config.get("voice") or "zh-CN-YunxiNeural")
    rate = str(config.get("rate") or "+0%")
    print(f"B. 重合成：{len(cues)} 句，voice={voice} rate={rate}")

    by_file: dict[str, str] = {}
    for cue in cues:
        name = str(cue.get("file") or "")
        if name and name not in by_file:
            by_file[name] = str(cue.get("text") or "")
    print(f"   需要重做的句子文件：{len(by_file)}")

    semaphore = asyncio.Semaphore(4)
    done = {"ok": 0, "fail": 0}
    started = time.time()

    async def one(name: str, line: str) -> None:
        dst = work / name
        mp3 = work / (pathlib.Path(name).stem + ".mp3")
        async with semaphore:
            for attempt in range(3):
                try:
                    communicate = edge_tts.Communicate(line, voice, rate=rate, pitch="+0Hz", volume="+0%")
                    with mp3.open("wb") as handle:
                        async for chunk in communicate.stream():
                            if chunk["type"] == "audio":
                                handle.write(chunk["data"])
                    if mp3.stat().st_size < 2048:
                        raise RuntimeError("流为空")
                    # mp3 → 标准 PCM wav（不裁剪，保持原句长度）
                    r.run([r.FFMPEG, "-y", "-i", str(mp3), "-vn", "-ar", "44100", "-ac", "2",
                           "-c:a", "pcm_s16le", str(dst)], timeout=300)
                    if not r._tts_audio_ok(dst):
                        raise RuntimeError("解码后无声")
                    done["ok"] += 1
                    return
                except Exception as error:  # noqa: BLE001
                    if attempt == 2:
                        done["fail"] += 1
                        print(f"   ✗ {name}: {type(error).__name__}: {error}")
                    await asyncio.sleep(0.6 * (attempt + 1))

    async def main() -> None:
        await asyncio.gather(*(one(name, line) for name, line in by_file.items()))

    asyncio.run(main())
    print(f"B. 完成：成功 {done['ok']} / 失败 {done['fail']}，用时 {time.time() - started:.0f}s")


if __name__ == "__main__":
    patch_synth_guard()
    regen()
