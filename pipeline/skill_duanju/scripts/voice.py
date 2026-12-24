#!/usr/bin/env python3
"""把解说稿逐段合成配音，并输出每段实测时长（timings.json）。

关键点：TTS 出来的真实时长才是时间线的唯一事实来源。
按"4.5 字/秒"估出来的时长，累计 60 秒会偏 2–5 秒，画面就会飘。

用法:
    python voice.py 稿子.md --out vo/
    python voice.py 稿子.md --out vo/ --voice zh-CN-YunjianNeural --rate +8%
    python voice.py 稿子.md --out vo/ --tts-bin "C:/path/to/edge-tts.exe"

产出:
    vo/seg_001.mp3 ...   逐段音频（与稿件段落一一对应）
    vo/narration.mp3     拼接后的整条旁白
    vo/timings.json      每段起止与时长，交给 build_timeline.py
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from common import find_ffmpeg, parse_segments, probe_duration, read_text, speakable  # noqa: E402

DEFAULT_VOICE = "zh-CN-YunxiNeural"


def find_edge_tts(explicit: str | None) -> Path:
    if explicit:
        p = Path(explicit)
        if p.is_file():
            return p
    env = os.environ.get("EDGE_TTS")
    if env and Path(env).is_file():
        return Path(env)
    found = shutil.which("edge-tts")
    if found:
        return Path(found)
    roots = [Path.home() / "Documents", Path.home() / ".workbuddy", Path.home() / "AppData" / "Local"]
    for root in roots:
        if not root.is_dir():
            continue
        try:
            hits = list(root.glob("**/Scripts/edge-tts.exe"))
        except OSError:
            hits = []
        if hits:
            return hits[0]
    raise FileNotFoundError(
        "找不到 edge-tts。pip install edge-tts 后重试，或用 --tts-bin 指定路径。"
    )


def synth(tts: Path, voice: str, text: str, out: Path, rate: str, volume: str) -> None:
    cmd = [str(tts), "--voice", voice, "--text", text, "--write-media", str(out)]
    if rate and rate != "+0%":
        cmd += ["--rate", rate]
    if volume and volume != "+0%":
        cmd += ["--volume", volume]
    res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if res.returncode != 0 or not out.exists():
        raise RuntimeError(f"TTS 失败：{res.stderr.strip()[:300]}")


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
        except (AttributeError, ValueError, OSError):
            pass

    ap = argparse.ArgumentParser(description="解说稿 → 逐段配音 + 实测时长")
    ap.add_argument("script", type=Path)
    ap.add_argument("--out", type=Path, default=Path("vo"))
    ap.add_argument("--voice", default=DEFAULT_VOICE)
    ap.add_argument("--rate", default="+0%", help="语速，如 +8%% / -5%%")
    ap.add_argument("--volume", default="+0%")
    ap.add_argument("--tts-bin", default=None)
    ap.add_argument("--dry-run", action="store_true", help="只解析段落，不合成")
    args = ap.parse_args(argv)

    segments = parse_segments(read_text(args.script))
    if not segments:
        print("没解析到段落，检查稿件是否在『## 口播稿』下、每行以 [mm:ss] 开头", file=sys.stderr)
        return 2
    if args.dry_run:
        for s in segments:
            print(f"{s['index']:02d} [{s['tc']}] {s['marker'] or '-':<6} @{s['beat'] or '-':<6} {s['text']}")
        print(f"\n共 {len(segments)} 段，可念 {sum(len(speakable(s['text'])) for s in segments)} 字")
        return 0

    tts = find_edge_tts(args.tts_bin)
    ff = find_ffmpeg()
    args.out.mkdir(parents=True, exist_ok=True)

    records = []
    clock = 0.0
    for seg in segments:
        text = speakable(seg["text"])
        if not text:
            continue
        mp3 = args.out / f"seg_{seg['index']:03d}.mp3"
        synth(tts, args.voice, text, mp3, args.rate, args.volume)
        dur = probe_duration(ff, mp3)
        records.append(
            {
                "index": seg["index"],
                "marker": seg["marker"],
                "beat": seg["beat"],
                "text": text,
                "chars": len(text),
                "file": mp3.name,
                "start": round(clock, 3),
                "seconds": round(dur, 3),
            }
        )
        clock += dur

    total = clock
    payload = {
        "voice": args.voice,
        "rate": args.rate,
        "segments": records,
        "total_seconds": round(total, 3),
        "chars_per_second": round(sum(r["chars"] for r in records) / total, 2) if total else 0,
    }
    (args.out / "timings.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    # 拼接整条旁白：用 concat 滤镜，避免写中间文件（某些机器的加密代理会让中间文件不可读）
    narration = args.out / "narration.mp3"
    cmd = [str(ff), "-y"]
    for r in records:
        cmd += ["-i", str(args.out / r["file"])]
    n = len(records)
    chain = "".join(f"[{i}:a]" for i in range(n)) + f"concat=n={n}:v=0:a=1[out]"
    cmd += ["-filter_complex", chain, "-map", "[out]", "-c:a", "libmp3lame", "-q:a", "3", str(narration)]
    res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if res.returncode != 0:
        print(f"拼接失败：{res.stderr[-400:]}", file=sys.stderr)
        return 1

    for r in records:
        print(f"{r['index']:02d} {r['start']:6.2f}s +{r['seconds']:5.2f}s  {r['text'][:28]}")
    print(f"\n共 {len(records)} 段 · 实测 {total:.2f}s · 实际语速 {payload['chars_per_second']} 字/秒")
    print(f"旁白：{narration}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
