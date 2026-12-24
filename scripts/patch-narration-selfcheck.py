"""① 渲染末尾加「旁白是否真的混进去」自检（3 个窗口对比 RMS）；
② 独立检查脚本：check-narration.py <项目目录名>，打印最终结论。
"""

from __future__ import annotations

import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]

# ── ① 渲染后自检 ──────────────────────────────────────────────────────────
P = ROOT / "pipeline" / "runner.py"
text = P.read_text(encoding="utf-8")

if "旁白混入自检" in text:
    print("runner 已有自检")
else:
    helper = '''

def narration_mix_check(final: Path, voice: Path, cues: list[dict]) -> tuple[bool, str]:
    """把成片与旁白在几个「必然有解说」的时间窗做相关，判断旁白是否真的混进去了。

    用 RMS 比值做快速判据（比互相关便宜，且足够区分"完全没混"和"混进去了"）：
        成片窗 RMS 与旁白窗 RMS 相差 < 8 dB → 认为旁白在；
        成片明显更安静（< -14 dB）→ 判为旁白丢失。
    """
    import wave  # noqa: PLC0415

    import numpy as np  # noqa: PLC0415

    def rms_db(path: Path, start: float, length: float = 3.0) -> float | None:
        tmp = path.with_name(path.stem + ".chk.wav")
        try:
            run([FFMPEG, "-y", "-hide_banner", "-loglevel", "error",
                 "-ss", f"{start:.2f}", "-t", f"{length:.2f}", "-i", str(path),
                 "-vn", "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le", str(tmp)], timeout=180)
            with wave.open(str(tmp), "rb") as handle:
                raw = handle.readframes(handle.getnframes())
            data = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
            if data.size == 0:
                return None
            return float(20 * np.log10(max(float(np.sqrt(np.mean(data ** 2))), 1e-6)))
        except Exception:  # noqa: BLE001
            return None
        finally:
            tmp.unlink(missing_ok=True)

    windows = []
    for cue in cues[:24]:
        start = float(cue.get("timelineStart") or 0)
        if start > 0:
            windows.append(start + 0.4)
        if len(windows) >= 3:
            break
    if not windows:
        return True, "没有可用于自检的时间窗"

    checked = 0
    for start in windows:
        final_db = rms_db(final, start)
        voice_db = rms_db(voice, start)
        if final_db is None or voice_db is None:
            continue
        checked += 1
        if voice_db > -40 and final_db < voice_db - 14:
            return False, f"{start:.0f}s 处成片比旁白低 {voice_db - final_db:.1f} dB，旁白疑似未混入"
    if checked == 0:
        return True, "自检窗口解码失败，跳过"
    return True, f"旁白混入自检通过（{checked} 个窗口）"

'''
    anchor = "def speed_up_final("
    if anchor not in text:
        raise SystemExit("找不到 speed_up_final")
    text = text.replace(anchor, helper + anchor, 1)

    old = '''    try:
        run([FFMPEG, "-y", "-ss", "0.5", "-i", str(final), "-frames:v", "1", "-q:v", "3", str(out / "cover.jpg")],'''
    new = '''    # 旁白混入自检：防止再次出现"成片没有解说"
    try:
        ok_mix, detail = narration_mix_check(final, voice, timeline_cues)
        emit(phase="render", progress=96,
             message=("旁白混入自检：" if ok_mix else "⚠ 旁白混入自检失败：") + detail)
    except Exception as error:  # noqa: BLE001
        emit(phase="render", progress=96, message=f"旁白自检跳过：{error}")

    try:
        run([FFMPEG, "-y", "-ss", "0.5", "-i", str(final), "-frames:v", "1", "-q:v", "3", str(out / "cover.jpg")],'''
    if old not in text:
        raise SystemExit("找不到出封面位置")
    text = text.replace(old, new, 1)
    P.write_text(text, encoding="utf-8")
    print("runner：渲染末尾加了旁白混入自检")

# ── ② 独立检查脚本 ────────────────────────────────────────────────────────
CHECK = ROOT / "scripts" / "check-narration.py"
CHECK.write_text('''"""检查某个项目的成片里到底有没有旁白（互相关法）。用法：python scripts/check-narration.py <项目目录名>"""
from __future__ import annotations

import json
import pathlib
import subprocess
import sys
import wave

import numpy as np

W = pathlib.Path(__file__).resolve().parent.parent.parent
FF = W / ".toolchain" / "ffmpeg" / "bin" / "ffmpeg.exe"
TMP = pathlib.Path(__file__).resolve().parent.parent / ".tmp"
ROOT = pathlib.Path.home() / "Documents" / "DSH AI视频解说"


def decode(path: pathlib.Path, start: float, length: float) -> np.ndarray:
    TMP.mkdir(parents=True, exist_ok=True)
    dst = TMP / "chk.wav"
    subprocess.run([str(FF), "-y", "-hide_banner", "-loglevel", "error",
                    "-ss", f"{start:.3f}", "-t", f"{length:.3f}", "-i", str(path),
                    "-vn", "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le", str(dst)],
                   check=True, creationflags=0x08000000, timeout=300)
    with wave.open(str(dst), "rb") as handle:
        raw = handle.readframes(handle.getnframes())
    return np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0


def corr(a: np.ndarray, b: np.ndarray, max_lag: int = 2400) -> float:
    n = min(len(a), len(b))
    if n < 1600:
        return 0.0
    a, b = a[:n] - a[:n].mean(), b[:n] - b[:n].mean()
    best = 0.0
    for lag in range(-max_lag, max_lag + 1, 20):
        x, y = (a[lag:], b[: n - lag]) if lag >= 0 else (a[: n + lag], b[-lag:])
        if x.size < 1600:
            continue
        best = max(best, abs(float(np.dot(x, y) / ((np.linalg.norm(x) * np.linalg.norm(y)) or 1.0))))
    return best


def main() -> None:
    name = sys.argv[1] if len(sys.argv) > 1 else ""
    projects = sorted([p for p in ROOT.iterdir() if p.is_dir()], key=lambda p: p.stat().st_mtime, reverse=True)
    project = next((p for p in projects if name and name in p.name), None) or projects[0]
    print(f"项目: {project.name}")
    cues = json.loads((project / "output" / "cues.json").read_text(encoding="utf-8"))["cues"]
    voice = project / "work" / "voice.m4a"
    final = project / "output" / "final.mp4"
    if not voice.is_file() or not final.is_file():
        print("缺少 voice.m4a 或 final.mp4")
        return
    hits = 0
    total = 0
    for cue in cues[:12]:
        start = float(cue.get("timelineStart") or 0)
        if start <= 0.5:
            continue
        total += 1
        a = decode(project / "work" / str(cue.get("file")), 0.0, min(4.0, float(cue.get("duration") or 4.0)))
        b = decode(final, start, min(4.0, float(cue.get("duration") or 4.0)))
        score = corr(a, b)
        if score > 0.25:
            hits += 1
        print(f"  {start:6.1f}s 「{str(cue.get('text'))[:12]}」 相关 {score:.3f}")
    print(f"结论: {hits}/{total} 个解说位置能在成片里找到对应语音")
    print("→ 旁白在成片里" if hits >= max(1, total // 2) else "→ 旁白没有混进成片")


if __name__ == "__main__":
    main()
''', encoding="utf-8")
print("新增 scripts/check-narration.py")
