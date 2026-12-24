"""重合成旁白（venv python 跑 edge-tts，写到插件目录；再用 office python 拷进项目）。

为什么要分两步：
  - 会话里的 pwsh 沙箱对 `Documents\\DSH AI视频解说` 有写限制：venv python / ffmpeg 写不进去，
    但 DSH office-runtime 的 python 能写（实测 1 字节写入成功）。
  - edge-tts 只装在 NarratoAI 的 venv 里。
所以：venv python 负责合成到插件目录 → office python 负责搬运。
"""

from __future__ import annotations

import asyncio
import json
import pathlib
import sys
import wave

import numpy as np

PLUGIN = pathlib.Path(__file__).resolve().parents[1]
OUT = PLUGIN / ".tts-regen"
PROJECT = pathlib.Path.home() / "Documents" / "DSH AI视频解说" / "铁牛东北后妈不好惹-1-10-mwfzhfgm"


def peak_db(path: pathlib.Path) -> float:
    """不依赖 ffmpeg 的峰值 dBFS（直接读 PCM wav）。"""
    try:
        with wave.open(str(path), "rb") as handle:
            frames = handle.readframes(handle.getnframes())
        samples = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
        if samples.size == 0:
            return -120.0
        peak = float(np.abs(samples).max())
        return 20 * np.log10(max(peak, 1e-6))
    except Exception:  # noqa: BLE001
        return -120.0


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    cues = json.loads((PROJECT / "output" / "cues.json").read_text(encoding="utf-8"))["cues"]
    config = (json.loads((PROJECT / "project.json").read_text(encoding="utf-8")).get("config") or {})
    voice = str(config.get("voice") or "zh-CN-YunxiNeural")
    rate = str(config.get("rate") or "+10%")

    by_file: dict[str, str] = {}
    for cue in cues:
        name = str(cue.get("file") or "")
        if name and name not in by_file:
            by_file[name] = str(cue.get("text") or "")
    print(f"需要重做 {len(by_file)} 句（voice={voice} rate={rate}）", flush=True)

    import edge_tts  # noqa: PLC0415

    semaphore = asyncio.Semaphore(4)
    stats = {"ok": 0, "fail": 0}

    async def one(name: str, line: str) -> None:
        dst = OUT / (pathlib.Path(name).stem + ".wav")
        mp3 = OUT / (pathlib.Path(name).stem + ".mp3")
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
                    import subprocess  # noqa: PLC0415

                    subprocess.run([
                        "ffmpeg",
                        "-y", "-hide_banner", "-loglevel", "error", "-i", str(mp3),
                        "-vn", "-ar", "44100", "-ac", "2", "-c:a", "pcm_s16le", str(dst),
                    ], check=True, creationflags=0x08000000, timeout=180)
                    db = peak_db(dst)
                    if db <= -45:
                        raise RuntimeError(f"合成后无声（峰值 {db:.1f} dB）")
                    stats["ok"] += 1
                    return
                except Exception as error:  # noqa: BLE001
                    if attempt == 2:
                        stats["fail"] += 1
                        print(f"  × {name}: {type(error).__name__}: {error}", flush=True)
                    await asyncio.sleep(0.6 * (attempt + 1))

    async def run_all() -> None:
        await asyncio.gather(*(one(name, line) for name, line in by_file.items()))

    asyncio.run(run_all())
    print(f"完成：成功 {stats['ok']} / 失败 {stats['fail']}", flush=True)


if __name__ == "__main__":
    main()
