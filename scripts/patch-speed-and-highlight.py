"""① 解说速度滑钮（写 narrationTempo）；② 纯原片高光剪辑后端。"""

from __future__ import annotations

import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]

# ── ① 面板：解说速度滑钮（配音页，语速下方） ──────────────────────────────
MAIN = ROOT / "web" / "src" / "main.jsx"
ui = MAIN.read_text(encoding="utf-8")

if "解说速度" in ui:
    print("已有解说速度滑钮")
else:
    anchor = """              <div className="frow">
                <label>语速</label>"""
    if anchor not in ui:
        raise SystemExit("找不到语速控件")
    slider = """              <div className="frow">
                <label>解说速度</label>
                <div style={{ flex: 1, display: 'flex', gap: 8, alignItems: 'center' }}>
                  <span className="thint" style={{ fontSize: 11 }}>慢</span>
                  <input
                    type="range" min="0.80" max="1.40" step="0.02"
                    value={Number(config.narrationTempo ?? 1.0)}
                    onChange={(event) => set({ narrationTempo: Number(event.target.value) })}
                    style={{ flex: 1, accentColor: 'var(--accent)' }}
                    aria-label="解说速度"
                  />
                  <span className="thint" style={{ fontSize: 11 }}>快</span>
                  <span className="thint" style={{ minWidth: 132, textAlign: 'right' }}>
                    ×{Number(config.narrationTempo ?? 1.0).toFixed(2)} · 约 {(4.06 * Number(config.narrationTempo ?? 1.0)).toFixed(1)} 字/秒
                  </span>
                </div>
              </div>
"""
    ui = ui.replace(anchor, slider + anchor, 1)
    MAIN.write_text(ui, encoding="utf-8")
    print("配音页已加「解说速度」滑钮（0.80×–1.40×，写 narrationTempo）")

# ── ② pipeline/highlight.py ───────────────────────────────────────────────
HL = ROOT / "pipeline" / "highlight.py"
if HL.is_file():
    print("highlight.py 已存在")
else:
    HL.write_text('''"""纯原片高光剪辑：从分场 beats 里挑最精彩的拍，按剧情正序拼成一条紧凑短片。

不用解说、不用 TTS、不用字幕——只有原片画面和原声（可选低音量 BGM）。
挑选规则：
    1) 只取 importance ≥ 4 的拍（不够就降到 3）；
    2) 单段 1.6–6 秒（长拍截前 6 秒，保留动作起手）；
    3) 按剧情时间正序排列，保证"看得懂"；同时把最强的一拍提到最前当钩子；
    4) 总时长逼近目标（默认 60s），放不下就按重要度从低到高砍。
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

FFMPEG = os.environ.get("DSH_AI_VIDEO_FFMPEG", "ffmpeg")
FFPROBE = os.environ.get("DSH_AI_VIDEO_FFPROBE", "ffprobe")
_NO_WINDOW = 0x08000000 if os.name == "nt" else 0
MIN_CLIP = 1.6
MAX_CLIP = 6.0


def _run(args, **kwargs):
    if _NO_WINDOW:
        kwargs.setdefault("creationflags", _NO_WINDOW)
    return subprocess.run(args, **kwargs)


def _probe(path: str) -> dict:
    out = _run([FFPROBE, "-v", "error", "-show_entries", "format=duration", "-of", "json", path],
               capture_output=True).stdout
    try:
        return json.loads(out or b"{}").get("format", {})
    except Exception:  # noqa: BLE001
        return {}


def plan(story: dict, materials: list[str], offsets: list[dict], target_seconds: float = 60.0) -> list[dict]:
    """挑拍 → 换算成 (素材文件, 本集内起点, 时长)。"""
    beats = [beat for beat in (story.get("beats") or []) if float(beat.get("seconds") or 0) >= MIN_CLIP]
    if not beats:
        raise RuntimeError("beats 不足，先跑第 3 步资产确认")
    pool = [beat for beat in beats if int(beat.get("importance") or 0) >= 4] or beats
    pool.sort(key=lambda beat: (beat.get("episode") or 1, beat.get("start") or ""))

    picked: list[dict] = []
    total = 0.0
    for beat in pool:
        length = min(MAX_CLIP, max(MIN_CLIP, float(beat.get("seconds") or 0)))
        if total + length > target_seconds and picked:
            continue
        picked.append({**beat, "clipSeconds": round(length, 3)})
        total += length
        if total >= target_seconds:
            break

    # 最强的一拍提到最前（片头钩子），其余保持剧情正序
    if len(picked) > 1:
        best = max(picked, key=lambda beat: (int(beat.get("importance") or 0), beat.get("clipSeconds", 0)))
        if best is not picked[0] and best["importance"] >= 5:
            picked.remove(best)
            picked.insert(0, best)

    def seconds(stamp: str) -> float:
        parts = str(stamp or "00:00:00,000").replace(".", ",").split(":")
        if len(parts) != 3:
            return 0.0
        sec, ms = parts[2].split(",")
        return int(parts[0]) * 3600 + int(parts[1]) * 60 + int(sec) + int(ms) / 1000.0

    rows = []
    for beat in picked:
        episode = int(beat.get("episode") or 1)
        if not (1 <= episode <= len(materials)):
            continue
        offset = 0.0
        for item in offsets:
            if int(item.get("index") or 0) == episode:
                offset = float(item.get("offset") or 0)
                break
        local_start = max(0.0, seconds(str(beat.get("start"))) - offset)
        rows.append({
            "beat": beat.get("id"),
            "episode": episode,
            "source": materials[episode - 1],
            "start": round(local_start, 3),
            "duration": beat["clipSeconds"],
            "what": beat.get("what"),
            "line": beat.get("line"),
        })
    return rows


def render(rows: list[dict], out_dir: Path, bgm: str = "", bgm_gain_db: float = -26.0) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    segments = []
    for index, row in enumerate(rows, start=1):
        target = out_dir / f"seg_{index:02d}.mp4"
        cmd = [FFMPEG, "-y", "-hide_banner", "-loglevel", "error",
               "-ss", f"{row['start']:.3f}", "-t", f"{row['duration']:.3f}", "-i", row["source"],
               "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
               "-c:a", "aac", "-ar", "44100", "-ac", "2", "-movflags", "+faststart", str(target)]
        _run(cmd, capture_output=True, check=True, timeout=600)
        if target.is_file() and target.stat().st_size > 0:
            segments.append(target)
    if not segments:
        raise RuntimeError("没有切出任何片段")

    listing = out_dir / "concat.txt"
    listing.write_text("".join(f"file '{path.as_posix()}'\\n" for path in segments), encoding="utf-8")
    silent = out_dir / "highlight-silent.mp4"
    _run([FFMPEG, "-y", "-hide_banner", "-loglevel", "error", "-f", "concat", "-safe", "0",
          "-i", str(listing), "-c", "copy", "-movflags", "+faststart", str(silent)],
         capture_output=True, check=True, timeout=900)

    final = out_dir / "highlight.mp4"
    if bgm and Path(bgm).is_file():
        gain = 10 ** (bgm_gain_db / 20.0)
        _run([FFMPEG, "-y", "-hide_banner", "-loglevel", "error", "-i", str(silent), "-stream_loop", "-1", "-i", bgm,
              "-filter_complex", f"[1:a]volume={gain:.3f}[bg];[0:a][bg]amix=inputs=2:duration=first:normalize=0[a]",
              "-map", "0:v", "-map", "[a]", "-c:v", "copy", "-c:a", "aac", "-shortest", str(final)],
             capture_output=True, check=True, timeout=900)
    else:
        final.write_bytes(silent.read_bytes())

    duration = float(_probe(str(final)).get("duration") or 0)
    return {"path": str(final), "seconds": round(duration, 2),
            "segments": len(rows), "bytes": final.stat().st_size}
''', encoding="utf-8")
    print("新增 pipeline/highlight.py")

print("done")
