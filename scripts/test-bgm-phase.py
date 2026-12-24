"""判定成片里"多出来的那层"是不是 BGM：相位对齐后做互相关，并检查 BGM 响度测量是否失败。"""
from __future__ import annotations

import json
import pathlib
import subprocess
import sys
import wave

import numpy as np

W = pathlib.Path(__file__).resolve().parents[2]
FF = W / ".toolchain" / "ffmpeg" / "bin" / "ffmpeg.exe"
RATE = 16000
TMP = W / "dsh-ai-video-commentary" / ".tmp"
sys.path.insert(0, str(W / "dsh-ai-video-commentary" / "pipeline"))
import runner as r  # noqa: E402

PROJ = pathlib.Path.home() / "Documents" / "DSH AI视频解说" / "铁牛东北后妈不好惹-1-10-mwhgo039"
CFG = json.loads((PROJ / "project.json").read_text(encoding="utf-8"))["config"]
BGM = pathlib.Path(str(CFG.get("bgm") or ""))
VER = TMP / "verify" / "final-verified2.mp4"


def dec(path: pathlib.Path, start: float, n: float = 4.0):
    dst = TMP / "_bgm.wav"
    res = subprocess.run([str(FF), "-y", "-hide_banner", "-loglevel", "error",
                          "-ss", f"{start:.3f}", "-t", f"{n:.3f}", "-i", str(path),
                          "-vn", "-ar", str(RATE), "-ac", "1", "-c:a", "pcm_s16le", str(dst)],
                         capture_output=True, creationflags=0x08000000)
    if res.returncode or not dst.is_file():
        return None
    with wave.open(str(dst), "rb") as handle:
        raw = handle.readframes(handle.getnframes())
    d = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    return d if d.size > 2000 else None


def corr(a, b, limit: float = 1.5) -> float:
    if a is None or b is None:
        return -1.0
    n = min(a.size, b.size)
    if n < 2000:
        return -1.0
    a, b = a[:n] - a[:n].mean(), b[:n] - b[:n].mean()
    best = 0.0
    for lag in range(int(-limit * RATE), int(limit * RATE) + 1, 32):
        x, y = (a[lag:], b[: n - lag]) if lag >= 0 else (a[: n + lag], b[-lag:])
        if x.size < 2000 or y.size < 2000:
            continue
        best = max(best, abs(float(np.dot(x, y) / ((np.linalg.norm(x) * np.linalg.norm(y)) or 1.0))))
    return best


final = dec(VER, 70.0, 4.0)
print("成片@70s ↔ BGM(相位9s)  :", round(corr(final, dec(BGM, 9.0)), 3))
print("成片@70s ↔ BGM(相位0s)  :", round(corr(final, dec(BGM, 0.0)), 3))
print("成片@70s ↔ BGM(相位70s) :", round(corr(final, dec(BGM, 70.0)), 3))
print("measure_loudness(BGM)   :", r.measure_loudness(str(BGM)))
print("bgmVolume =", CFG.get("bgmVolume"), "| bgmTargetLufs =", CFG.get("bgmTargetLufs"), "| bgmGainDb =", CFG.get("bgmGainDb"))
