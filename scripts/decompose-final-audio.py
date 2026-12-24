"""把成片音频做最小二乘分解：final ≈ a·旁白 + b·原声 + c·BGM，看各层真实占比。

比互相关靠谱：直接解系数，残差能量告诉你还有没有别的层。
"""
from __future__ import annotations

import json
import pathlib
import subprocess
import wave

import numpy as np

W = pathlib.Path(__file__).resolve().parents[2]
FF = W / ".toolchain" / "ffmpeg" / "bin" / "ffmpeg.exe"
TMP = W / "dsh-ai-video-commentary" / ".tmp"
TMP.mkdir(parents=True, exist_ok=True)
PROJ = pathlib.Path.home() / "Documents" / "DSH AI视频解说" / "铁牛东北后妈不好惹-1-10-mwhgo039"
RATE = 16000


def dec(path: pathlib.Path, start: float, length: float) -> np.ndarray | None:
    dst = TMP / "_ls.wav"
    res = subprocess.run([str(FF), "-y", "-hide_banner", "-loglevel", "error",
                          "-ss", f"{start:.3f}", "-t", f"{length:.3f}", "-i", str(path),
                          "-vn", "-ar", str(RATE), "-ac", "1", "-c:a", "pcm_s16le", str(dst)],
                         capture_output=True, creationflags=0x08000000)
    if res.returncode or not dst.is_file():
        return None
    with wave.open(str(dst), "rb") as handle:
        raw = handle.readframes(handle.getnframes())
    data = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    return data if data.size > 1000 else None


def db(value: float) -> float:
    return 20 * np.log10(max(value, 1e-7))


cfg = json.loads((PROJ / "project.json").read_text(encoding="utf-8"))["config"]
bgm_path = pathlib.Path(str(cfg.get("bgm") or ""))
edl = json.loads((PROJ / "output" / "edl.json").read_text(encoding="utf-8"))
rows = edl if isinstance(edl, list) else edl.get("edl")

for start in (62.0, 120.0, 200.0):
    length = 8.0
    final = dec(PROJ / "output" / "final.mp4", start, length)
    voice = dec(PROJ / "work" / "voice.m4a", start, length)
    row = next((r for r in rows if float(r.get("timelineStart") or 0) <= start < float(r.get("timelineEnd") or 0)), None)
    original = dec(pathlib.Path(str(row.get("material"))), float(row.get("start") or 0) + (start - float(row.get("timelineStart") or 0)), length) if row else None
    bgm = dec(bgm_path, start, length) if bgm_path.is_file() else None
    if final is None or voice is None:
        print(f"t={start}: 解码失败")
        continue
    n = min(final.size, voice.size)
    final, voice = final[:n], voice[:n]
    layers = [("旁白", voice)]
    if original is not None:
        m = min(n, original.size)
        layers.append(("原声", np.pad(original, (0, n - m))[:n]))
    if bgm is not None:
        m = min(n, bgm.size)
        layers.append(("BGM", np.pad(bgm, (0, n - m))[:n]))
    A = np.stack([layer for _, layer in layers], axis=1)
    coef, *_ = np.linalg.lstsq(A, final, rcond=None)
    residual = final - A @ coef
    print(f"t={start:.0f}s  final 能量 {db(np.sqrt(np.mean(final ** 2))):.1f} dB")
    for (name, layer), value in zip(layers, coef):
        contribute = value * layer
        print(f"    {name}: 系数 {value:+.3f} → 贡献 {db(np.sqrt(np.mean(contribute ** 2))):.1f} dB")
    print(f"    残差（其它层）: {db(np.sqrt(np.mean(residual ** 2))):.1f} dB")
