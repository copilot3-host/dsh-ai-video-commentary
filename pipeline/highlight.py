"""纯原片高光剪辑：从分场 beats 里挑最精彩的拍，按剧情正序拼成一条紧凑短片。

不用解说、不用 TTS、不用字幕——只有原片画面和原声（可选低音量 BGM）。

挑选规则：
    1) 只取 importance ≥ 4 的拍（不够就降级用全部）；
    2) 单段 1.6–6 秒（长拍截前 6 秒，保留动作起手）；
    3) 按剧情时间正序，保证看得懂；importance=5 的最强拍提到最前当钩子；
    4) 总时长逼近目标（默认 60s），放不下就跳过次要拍。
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


def probe_duration(path: str | Path) -> float:
    try:
        out = _run([FFPROBE, "-v", "error", "-show_entries", "format=duration", "-of", "json", str(path)],
                   capture_output=True, timeout=120).stdout
        return float(json.loads(out or b"{}").get("format", {}).get("duration") or 0)
    except Exception:  # noqa: BLE001
        return 0.0


def _seconds(stamp: str) -> float:
    parts = str(stamp or "00:00:00,000").replace(".", ",").split(":")
    if len(parts) != 3:
        return 0.0
    try:
        sec, ms = parts[2].split(",")
        return int(parts[0]) * 3600 + int(parts[1]) * 60 + int(sec) + int(ms) / 1000.0
    except Exception:  # noqa: BLE001
        return 0.0


def plan(story: dict, materials: list[str], offsets: list[dict], target_seconds: float = 60.0) -> list[dict]:
    """挑拍 → 换算成（素材文件, 本集内起点, 时长）。

    DUAN-28：复用 recut 的稳健时间换算，支持非连续集号、全局/集内时间区分、
    越界与错集过滤、重叠重复段去重。
    """
    beats = [b for b in (story.get("beats") or []) if float(b.get("seconds") or 0) >= MIN_CLIP]
    if not beats:
        raise RuntimeError("beats 不足，先跑第 3 步「资产确认」")
    try:
        import recut as _recut  # noqa: PLC0415
        state = {"materials": list(materials or []), "episodeOffsets": list(offsets or [])}
        table = _recut._episode_table_from_state(state, list(materials or []))
        fixed = _recut._fix_beat_rows(list(beats), table, seg_min=MIN_CLIP, seg_max=MAX_CLIP,
                                      target_seconds=target_seconds, min_importance=4)
        rows = []
        for row in fixed:
            b = row.get("beatData") or {}
            rows.append({
                "beat": row.get("beat"),
                "episode": row["episode"],
                "source": row["file"],
                "start": row["start"],
                "duration": row["end"] - row["start"],
                "importance": int(b.get("importance") or 0),
                "what": b.get("what"),
                "line": b.get("line"),
            })
        return rows
    except Exception:  # noqa: BLE001
        pass
    pool = [b for b in beats if int(b.get("importance") or 0) >= 4] or beats
    pool.sort(key=lambda b: (int(b.get("episode") or 1), str(b.get("start") or "")))
    picked: list[dict] = []
    total = 0.0
    for beat in pool:
        length = min(MAX_CLIP, max(MIN_CLIP, float(beat.get("seconds") or 0)))
        if picked and total + length > target_seconds + 0.5:
            continue
        picked.append({**beat, "clipSeconds": round(length, 3)})
        total += length
        if total >= target_seconds:
            break
    if len(picked) > 1:
        best = max(picked, key=lambda b: (int(b.get("importance") or 0), b.get("clipSeconds", 0)))
        if best is not picked[0] and int(best.get("importance") or 0) >= 5:
            picked.remove(best)
            picked.insert(0, best)
    offset_by_episode = {int(item.get("index") or 0): float(item.get("offset") or 0) for item in (offsets or [])}
    rows = []
    for beat in picked:
        episode = int(beat.get("episode") or 1)
        if not (1 <= episode <= len(materials)):
            continue
        local_start = max(0.0, _seconds(str(beat.get("start"))) - offset_by_episode.get(episode, 0.0))
        rows.append({
            "beat": beat.get("id"),
            "episode": episode,
            "source": materials[episode - 1],
            "start": round(local_start, 3),
            "duration": beat["clipSeconds"],
            "importance": int(beat.get("importance") or 0),
            "what": beat.get("what"),
            "line": beat.get("line"),
        })
    return rows

def render(rows: list[dict], out_dir: Path, bgm: str = "", bgm_gain_db: float = -26.0) -> dict:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    segments: list[Path] = []
    for index, row in enumerate(rows, start=1):
        target = out_dir / f"seg_{index:02d}.mp4"
        if target.is_file() and target.stat().st_size > 0:
            segments.append(target)
            continue
        _run([FFMPEG, "-y", "-hide_banner", "-loglevel", "error",
              "-ss", f"{row['start']:.3f}", "-t", f"{row['duration']:.3f}", "-i", row["source"],
              "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
              "-c:a", "aac", "-ar", "44100", "-ac", "2", "-movflags", "+faststart", str(target)],
             capture_output=True, check=True, timeout=600)
        if target.is_file() and target.stat().st_size > 0:
            segments.append(target)
    if not segments:
        raise RuntimeError("没有切出任何片段")

    listing = out_dir / "concat.txt"
    listing.write_text("".join(f"file '{path.resolve().as_posix()}'\n" for path in segments), encoding="utf-8")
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

    return {
        "path": str(final),
        "seconds": round(probe_duration(final), 2),
        "segments": len(rows),
        "bytes": final.stat().st_size,
        "bgm": bool(bgm and Path(bgm).is_file()),
    }
