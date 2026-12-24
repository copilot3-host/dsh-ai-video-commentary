"""产出可对比的四段音频（61–71s），并测解说与画面的漂移。

产物（都在桌面 短剧解说\\对照）：
    1-final.mp4片段.mp4      成片原样（含 BGM）
    2-仅旁白.mp3              voice.m4a 同段
    3-仅原声.mp3              原片同段（真原声）
    4-无BGM版.mp4             成片同段但把 BGM 去掉（用于排除"听到的是配乐"）
"""
from __future__ import annotations

import json
import pathlib
import subprocess

import numpy as np

W = pathlib.Path(__file__).resolve().parents[2]
FF = W / ".toolchain" / "ffmpeg" / "bin" / "ffmpeg.exe"
PROJ = pathlib.Path.home() / "Documents" / "DSH AI视频解说" / "铁牛东北后妈不好惹-1-10-mwhgo039"
OUT = W / "dsh-ai-video-commentary" / ".tmp" / "对照"
OUT.mkdir(parents=True, exist_ok=True)

START, LEN = 61.0, 10.0


def run(args: list[str]) -> None:
    subprocess.run([str(FF), "-y", "-hide_banner", "-loglevel", "error", *args],
                   check=True, creationflags=0x08000000, timeout=600)


# 1) 成片片段
run(["-ss", str(START), "-t", str(LEN), "-i", str(PROJ / "output" / "final.mp4"),
     "-c:v", "libx264", "-preset", "veryfast", "-crf", "22", "-c:a", "aac", str(OUT / "1-成片片段.mp4")])
# 2) 仅旁白
run(["-ss", str(START), "-t", str(LEN), "-i", str(PROJ / "work" / "voice.m4a"),
     "-c:a", "libmp3lame", "-b:a", "192k", str(OUT / "2-仅旁白.mp3")])
# 3) 仅原声（取 EDL 里该时间段对应素材）
edl = json.loads((PROJ / "output" / "edl.json").read_text(encoding="utf-8"))
rows = edl if isinstance(edl, list) else edl.get("edl")
row = next((r for r in rows if float(r.get("timelineStart") or 0) <= START < float(r.get("timelineEnd") or 0)), None)
if row:
    offset = START - float(row.get("timelineStart") or 0)
    run(["-ss", f"{float(row.get('start') or 0) + offset:.3f}", "-t", str(LEN),
         "-i", str(row.get("material")), "-vn", "-ar", "44100", "-ac", "2",
         "-c:a", "libmp3lame", "-b:a", "192k", str(OUT / "3-仅原声.mp3")])
# 4) 无 BGM 版：成片音轨里只留旁白（把原声/BGM 全去，等价于"纯解说"听感参考）
run(["-ss", str(START), "-t", str(LEN), "-i", str(PROJ / "output" / "final.mp4"),
     "-ss", str(START), "-t", str(LEN), "-i", str(PROJ / "work" / "voice.m4a"),
     "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "aac", str(OUT / "4-画面+仅旁白.mp4")])

# 漂移测量
def decode(path: pathlib.Path, start: float, length: float) -> np.ndarray | None:
    tmp = W / "dsh-ai-video-commentary" / ".tmp" / "drift.wav"
    subprocess.run([str(FF), "-y", "-hide_banner", "-loglevel", "error", "-ss", f"{start:.3f}",
                    "-t", f"{length:.3f}", "-i", str(path), "-vn", "-ar", "16000", "-ac", "1",
                    "-c:a", "pcm_s16le", str(tmp)], capture_output=True, creationflags=0x08000000)
    if not tmp.is_file():
        return None
    import wave
    with wave.open(str(tmp), "rb") as handle:
        raw = handle.readframes(handle.getnframes())
    data = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    return data if data.size > 1600 else None


def best_lag(a, b, search: float = 2.0) -> float | None:
    if a is None or b is None:
        return None
    n = min(len(a), len(b))
    if n < 2400:
        return None
    a, b = a[:n] - a[:n].mean(), b[:n] - b[:n].mean()
    best, lag_best = 0.0, None
    limit = int(search * 16000)
    for lag in range(-limit, limit + 1, 20):
        x, y = (a[lag:], b[: n - lag]) if lag >= 0 else (a[: n + lag], b[-lag:])
        if x.size < 1600 or y.size < 1600:
            continue
        score = abs(float(np.dot(x, y) / ((np.linalg.norm(x) * np.linalg.norm(y)) or 1.0)))
        if score > best:
            best, lag_best = score, lag
    return None if lag_best is None else lag_best / 16000.0


cues = json.loads((PROJ / "output" / "cues.json").read_text(encoding="utf-8"))["cues"]
print("解说与画面的漂移（>0.25s 会明显对不上）：")
for cue in cues[::max(1, len(cues) // 8)]:
    t = float(cue.get("start") or 0)
    if t < 2:
        continue
    length = min(2.5, max(1.0, float(cue.get("duration") or 2.0)))
    src = PROJ / "work" / str(cue.get("file"))
    if not src.is_file():
        continue
    lag = best_lag(decode(PROJ / "work" / "voice.m4a", t, length),
                   decode(src, float(cue.get("offsetInFile") or 0), length))
    flag = "" if lag is None or abs(lag) < 0.25 else ("   ← 偏移" if abs(lag) < 1.0 else "   ← 严重错位")
    print(f"  t={t:6.1f}s 「{str(cue.get('text'))[:10]}」 漂移 {('%+.2fs' % lag) if lag is not None else '测不出'}{flag}")

print(f"\n对照文件已写入：{OUT}")
for path in sorted(OUT.glob("*")):
    if path.is_file():
        print(f"  {path.name}  {path.stat().st_size // 1024}KB")
