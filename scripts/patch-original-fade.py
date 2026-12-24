"""穿插优化（对应"解说与原片穿插的效果"）：
   · 原声段首尾各 0.12s 淡入淡出，避免硬切「啪」一声；
   · 原声段之间留 0.2s 空隙（由 EDL 时长决定，这里只做音频侧处理）；
   · 解说段保持干净（不加任何淡入淡出，避免字头被削）。
"""

from __future__ import annotations

import pathlib

P = pathlib.Path(__file__).resolve().parents[1] / 'pipeline/runner.py'
text = P.read_text(encoding="utf-8")

if "原声段淡入淡出" in text:
    print("已改过")
    raise SystemExit(0)

old = '''    cmd += [
        "-frames:v", str(frames),
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
        # 保留原声：后面混音要做原声层（解说的"证据"声音），不能在这里丢掉
        "-af", f"atrim=duration={frames / fps:.4f},asetpts=PTS-STARTPTS,aresample=44100",
        "-c:a", "aac", "-ar", "44100", "-ac", "2", "-b:a", "160k",
        str(clip),
    ]'''
new = '''    clip_seconds = frames / fps
    audio_filters = [f"atrim=duration={clip_seconds:.4f}", "asetpts=PTS-STARTPTS", "aresample=44100"]
    if str(item.get("kind") or "").lower() == "original":
        # 原声段淡入淡出（"原声段淡入淡出"），避免穿插处硬切爆音
        fade = min(0.12, max(0.05, clip_seconds / 6))
        audio_filters.append(f"afade=t=in:st=0:d={fade:.3f}")
        audio_filters.append(f"afade=t=out:st={max(0.0, clip_seconds - fade):.3f}:d={fade:.3f}")
    cmd += [
        "-frames:v", str(frames),
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
        # 保留原声：后面混音要做原声层（解说的"证据"声音），不能在这里丢掉
        "-af", ",".join(audio_filters),
        "-c:a", "aac", "-ar", "44100", "-ac", "2", "-b:a", "160k",
        str(clip),
    ]'''
if old not in text:
    raise SystemExit("找不到切片音频链")
text = text.replace(old, new, 1)

P.write_text(text, encoding="utf-8")
print("已加：原声段淡入淡出")
