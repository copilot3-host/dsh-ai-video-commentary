#!/usr/bin/env python3
"""把"剧情脚本 + 解说稿"排成一条完整时间线（EDL），并校验。

解说音轨连续，画面轨由【原片片段 CLIP】和【解说画面 COVER】交替填满，
原片占比可调。输出 edl.csv / timeline.json / plan.md，可选渲染预览片。

用法:
    python build_timeline.py 稿子.md --story story.json --clip-ratio 0.45 --out out/
    python build_timeline.py 稿子.md --story story.json --timings vo/timings.json --out out/
    python build_timeline.py 稿子.md --story story.json --out out/ --render preview.mp4

解说稿里每行用 @b01 这样的标签指向 story.json 的 beat；没有标签的行只出解说画面。
"""

from __future__ import annotations

import argparse
import csv
import json
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from common import (  # noqa: E402
    count_chars,
    find_ffmpeg,
    hhmmss,
    parse_segments,
    read_text,
    speakable,
)

MIN_CLIP = 1.2
MAX_CLIP = 8.0
MAX_COVER = 10.0
HOOK_SECONDS = 3.0
RATIO_TOL = 0.03
FONT = Path("C:/Windows/Fonts/msyh.ttc")


# ---------- 输入 ----------


def load_story(path: Path) -> dict:
    data = json.loads(read_text(path))
    beats = {}
    for b in data.get("beats", []):
        beats[b["id"]] = b
    data["_beats"] = beats
    return data


def beat_seconds(beat: dict) -> float:
    def to_s(v: str) -> float:
        parts = [float(x) for x in str(v).split(":")]
        while len(parts) < 3:
            parts.insert(0, 0.0)
        return parts[0] * 3600 + parts[1] * 60 + parts[2]

    return max(0.0, to_s(beat["end"]) - to_s(beat["start"]))


def load_timings(path: Path | None) -> dict[int, float]:
    if not path:
        return {}
    data = json.loads(read_text(path))
    out = {}
    for seg in data.get("segments", []):
        out[int(seg["index"])] = float(seg["seconds"])
    return out


# ---------- 分配原片时长 ----------


def solve_clip_lengths(caps: list[float], bases: list[float], floors: list[float], target: float) -> list[float]:
    """二分求一个缩放系数，使 sum(clamp(f*base, floor, cap)) ≈ target。"""
    if not caps:
        return []

    def total(f: float) -> float:
        return sum(min(max(f * b, fl), c) for b, c, fl in zip(bases, caps, floors))

    lo, hi = 0.0, 1.0
    while total(hi) < target and hi < 1e6:
        hi *= 2
    if total(hi) < target - 1e-6:
        return caps[:]
    for _ in range(60):
        mid = (lo + hi) / 2
        if total(mid) < target:
            lo = mid
        else:
            hi = mid
    f = (lo + hi) / 2
    return [min(max(f * b, fl), c) for b, c, fl in zip(bases, caps, floors)]


# ---------- 主流程 ----------


def plan_runs(tagged: list[dict], beats: dict, target: float, total: float) -> list[dict]:
    """在原片总时长 = target 的约束下，排出若干个连贯的原片段落。

    原则：原片成段出现（一段覆盖连续几句解说），不要逐句切；
    每段 3–12 秒，段与段之间留出解说画面。
    """
    if not tagged or target <= 0:
        return []

    n = max(1, min(len(tagged), round(target / 8)))
    picks = [tagged[min(len(tagged) - 1, int(i * len(tagged) / n))] for i in range(n)]

    base = target / n
    runs = []
    for p in picks:
        beat = beats[p["beat"]]
        span = beat_seconds(beat)
        start = p["start"]
        if not runs:
            start = 0.0
        length = min(base, span, 12.0, total - start)
        length = max(3.0, length)
        runs.append({"start": start, "end": start + length, "beat": p["beat"]})

    # 去重叠 + 合并过近的两段（间隔 < 1.5s 就并成一段，避免画面抖动）
    merged: list[dict] = []
    for r in runs:
        if merged and r["start"] <= merged[-1]["end"] + 0.01:
            merged[-1]["end"] = max(merged[-1]["end"], r["end"])
            continue
        if merged and r["start"] - merged[-1]["end"] < 1.5:
            merged[-1]["end"] = r["start"]
            merged[-1]["end"] = r["end"]
            continue
        merged.append(r)
    runs = merged

    # 把总时长调到 target（在每段的素材上限内加减）
    def caps(r: dict) -> tuple[float, float]:
        beat = beats[r["beat"]]
        span = beat_seconds(beat)
        end_limit = min(total, r["start"] + span, r["start"] + 12.0)
        return 3.0, max(3.0, end_limit - r["start"])

    for _ in range(200):
        diff = target - sum(r["end"] - r["start"] for r in runs)
        if abs(diff) < 0.05:
            break
        step = diff / max(1, len(runs))
        changed = False
        for r in runs:
            lo, hi = caps(r)
            cur = r["end"] - r["start"]
            new = min(max(cur + step, lo), hi, total - r["start"])
            if next((x for x in runs if x is not r and x["start"] < r["start"] < x["end"]), None):
                continue
            if abs(new - cur) > 1e-3:
                r["end"] = r["start"] + new
                changed = True
        if not changed:
            break

    # 再次去重叠（扩长后可能撞上后一段）
    fixed: list[dict] = []
    for r in runs:
        if fixed and r["start"] < fixed[-1]["end"]:
            r["start"] = fixed[-1]["end"] + 0.5
            r["end"] = max(r["end"], r["start"] + 3.0)
        if r["start"] >= total - 1:
            continue
        r["end"] = min(r["end"], total)
        fixed.append(r)
    return fixed


def build(script_path: Path, story: dict, timings: dict[int, float], rate: float, ratio: float) -> dict:
    text = read_text(script_path)
    segments = parse_segments(text)
    if not segments:
        raise SystemExit("稿子里没有解析到 [mm:ss] 段落，检查是否在『## 口播稿』下、每行以时间码开头。")

    # 1) 解说段时长与起止
    clock = 0.0
    for seg in segments:
        dur = timings.get(seg["index"])
        if dur is None:
            dur = count_chars(speakable(seg["text"])) / rate
        seg["dur"] = max(0.3, dur)
        seg["start"] = clock
        clock += seg["dur"]
        seg["end"] = clock
    total = clock

    beats = story["_beats"]
    missing = sorted({s["beat"] for s in segments if s["beat"] and s["beat"] not in beats})
    tagged = [s for s in segments if s["beat"] in beats]

    target_clip = min(ratio * total, sum(beat_seconds(beats[s["beat"]]) for s in tagged))
    runs = plan_runs(tagged, beats, target_clip, total)

    # 2) 画面轨：原片段落 + 解说画面填满
    rows: list[dict] = []
    t = 0.0

    def add(track: str, start: float, dur: float, **kw) -> None:
        rows.append({"track": track, "start": round(start, 3), "end": round(start + dur, 3), "dur": round(dur, 3), **kw})

    for r in runs:
        if r["start"] - t > 0.05:
            add("COVER", t, r["start"] - t, note="解说画面")
        beat = beats[r["beat"]]
        add(
            "CLIP",
            r["start"],
            r["end"] - r["start"],
            source=beat.get("source") or f"E{beat.get('episode', 1):02d}.mp4",
            src_in=beat.get("shot_in") or beat["start"],
            beat=r["beat"],
            note=beat.get("title", ""),
            covers=[s["beat"] for s in segments if s["beat"] in beats and r["start"] - 0.5 <= s["start"] < r["end"]],
        )
        t = r["end"]
    if total - t > 0.05:
        add("COVER", t, total - t, note="解说画面")

    # 长解说画面切片
    split: list[dict] = []
    for r in rows:
        if r["track"] == "COVER" and r["dur"] > MAX_COVER:
            n = int(r["dur"] // MAX_COVER) + 1
            chunk = r["dur"] / n
            t2 = r["start"]
            for _ in range(n):
                split.append({**r, "start": round(t2, 3), "end": round(t2 + chunk, 3), "dur": round(chunk, 3)})
                t2 += chunk
        else:
            split.append(r)
    rows = split
    for i, r in enumerate(rows, 1):
        r["idx"] = i

    clip_total = sum(r["dur"] for r in rows if r["track"] == "CLIP")
    cover_total = total - clip_total

    # 3) 校验
    problems: list[str] = []
    warnings: list[str] = []

    if missing:
        problems.append(f"解说稿引用了剧情脚本里不存在的 beat：{', '.join(missing)}")

    if abs(rows[0]["start"]) > 0.01:
        problems.append("画面轨不是从 0 秒开始")
    for a, b in zip(rows, rows[1:]):
        if abs(a["end"] - b["start"]) > 0.02:
            problems.append(f"第 {a['idx']} 与 {b['idx']} 行之间有断点（{a['end']} → {b['start']}）")
    if abs(rows[-1]["end"] - total) > 0.05:
        problems.append(f"画面轨结束于 {rows[-1]['end']}s，音轨是 {total:.2f}s")

    real_ratio = clip_total / total if total else 0
    if abs(real_ratio - ratio) > RATIO_TOL:
        if target_clip < ratio * total - 1e-6:
            warnings.append(f"素材不够：最多只能做到原片占比 {real_ratio:.0%}（目标 {ratio:.0%}）")
        else:
            problems.append(f"原片占比 {real_ratio:.1%} 偏离目标 {ratio:.0%} 超过 {RATIO_TOL:.0%}")

    first = rows[0]
    if first["track"] != "CLIP" or first["dur"] < HOOK_SECONDS * 0.7:
        problems.append("前 3 秒没有原片（黄金三秒必须是画面）")

    for r in rows:
        if r["track"] == "CLIP" and r["dur"] < MIN_CLIP - 0.01:
            problems.append(f"第 {r['idx']} 行原片只有 {r['dur']}s，短于 {MIN_CLIP}s，会闪")
        if r["track"] == "COVER" and r["dur"] > MAX_COVER + 0.01:
            problems.append(f"第 {r['idx']} 行解说画面 {r['dur']}s，超过 {MAX_COVER}s，观众会走")
        if r["track"] == "CLIP":
            span = beat_seconds(beats[r["beat"]])
            if r["dur"] > span + 0.05:
                problems.append(f"第 {r['idx']} 行原片 {r['dur']}s 超过 {r['beat']} 素材长度 {span:.1f}s")

    clips = [r for r in rows if r["track"] == "CLIP"]
    order = [(beats[r["beat"]].get("episode", 1), beats[r["beat"]]["start"]) for r in clips]
    for i in range(1, len(order)):
        if order[i] < order[i - 1]:
            warnings.append(
                f"原片顺序在第 {clips[i]['idx']} 行倒回（{order[i - 1]} → {order[i]}）：只有闪回才允许，否则观众会乱"
            )

    referenced = {s["beat"] for s in segments if s["beat"] in beats}
    covered: set[str] = set()
    for r in clips:
        covered.update(r.get("covers") or [r["beat"]])
    lost = sorted(referenced - covered)
    if lost:
        warnings.append(f"这些 beat 被提到但没有专属画面（被整段原片盖过则正常）：{', '.join(lost)}")

    return {
        "segments": segments,
        "rows": rows,
        "total": total,
        "clip_total": clip_total,
        "cover_total": cover_total,
        "ratio": real_ratio,
        "target_ratio": ratio,
        "problems": problems,
        "warnings": warnings,
        "beats": beats,
        "story": {k: v for k, v in story.items() if k != "_beats"},
    }


# ---------- 输出 ----------


def write_edl(result: dict, out: Path) -> Path:
    def to_s(v: str) -> float:
        parts = [float(x) for x in str(v or "0").split(":")]
        while len(parts) < 3:
            parts.insert(0, 0.0)
        return parts[0] * 3600 + parts[1] * 60 + parts[2]

    path = out / "edl.csv"
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["序号", "轨", "入点", "出点", "时长", "源文件", "源入点", "源出点", "beat", "画面内容"])
        for r in result["rows"]:
            src_in = r.get("src_in", "")
            src_out = hhmmss(to_s(src_in) + r["dur"]) if src_in else ""
            w.writerow(
                [
                    r["idx"],
                    r["track"],
                    hhmmss(r["start"]),
                    hhmmss(r["end"]),
                    f"{r['dur']:.2f}",
                    r.get("source", ""),
                    src_in,
                    src_out,
                    r.get("beat", ""),
                    r.get("note", ""),
                ]
            )
    return path


def write_plan(result: dict, out: Path, script: Path) -> Path:
    rows, beats = result["rows"], result["beats"]
    total = result["total"]
    lines = [
        "# 剪辑单",
        "",
        f"- 解说稿：`{script.name}`",
        f"- 总时长：{total:.1f}s",
        f"- 原片：{result['clip_total']:.1f}s（{result['ratio']:.1%}，目标 {result['target_ratio']:.0%}）",
        f"- 解说画面：{result['cover_total']:.1f}s",
        f"- 片段数：原片 {sum(1 for r in rows if r['track'] == 'CLIP')} 段 / 解说画面 {sum(1 for r in rows if r['track'] == 'COVER')} 段",
        "",
        "## 时间线",
        "",
        "| # | 轨 | 入点 | 出点 | 时长 | 素材 | 源入点 | beat | 内容 |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        lines.append(
            f"| {r['idx']} | {r['track']} | {hhmmss(r['start'])[3:]} | {hhmmss(r['end'])[3:]} "
            f"| {r['dur']:.2f}s | {r.get('source','')} | {r.get('src_in','')} "
            f"| {r.get('beat','')} | {r.get('note','')} |"
        )

    lines += ["", "## 逐段切原片", "", "```bash"]
    for r in rows:
        if r["track"] != "CLIP":
            continue
        beat = beats[r["beat"]]
        out_s = beat["start"]
        dur = r["dur"]
        lines.append(
            f"# {r['idx']:02d} {beat.get('title','')}（{r['dur']:.2f}s）\n"
            f"ffmpeg -y -ss {out_s} -t {dur:.3f} -i {r['source']} \\\n"
            f"  -vf \"scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,setsar=1,fps=30\" \\\n"
            f"  -an -c:v libx264 -crf 20 -pix_fmt yuv420p seg_{r['idx']:03d}.mp4"
        )
    lines += [
        "```",
        "",
        "## 拼接",
        "",
        "```bash",
        "# 按 edl.csv 顺序写 list.txt：file 'seg_001.mp4'",
        "ffmpeg -y -f concat -safe 0 -i list.txt -i narration.mp3 \\",
        "  -map 0:v -map 1:a -c:v copy -c:a aac -shortest 成片.mp4",
        "```",
        "",
        "## 剪映手动版",
        "",
        "1. 新建 1080×1920 / 30fps 草稿",
        "2. 先铺解说音轨（整条），再按上表把原片拖到对应入点",
        "3. 原片段统一：画面缩放 100%（已裁好），音频拉到 -∞（用解说声）",
        "4. 每个原片段的入点对齐解说提到该动作的那句开头（±0.3s）",
        "5. 硬切即可；时间跳跃处加 0.2s 白闪，不要用花哨转场",
        "",
    ]
    if result["warnings"]:
        lines += ["## 提醒", ""] + [f"- {w}" for w in result["warnings"]] + [""]
    if result["problems"]:
        lines += ["## 硬伤", ""] + [f"- {p}" for p in result["problems"]] + [""]
    path = out / "plan.md"
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def write_json(result: dict, out: Path) -> Path:
    payload = {
        "total_seconds": round(result["total"], 3),
        "clip_seconds": round(result["clip_total"], 3),
        "cover_seconds": round(result["cover_total"], 3),
        "clip_ratio": round(result["ratio"], 4),
        "target_ratio": result["target_ratio"],
        "rows": result["rows"],
        "problems": result["problems"],
        "warnings": result["warnings"],
        "drama": result["story"].get("drama", {}),
    }
    path = out / "timeline.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


# ---------- 预览渲染 ----------


def _esc(text: str) -> str:
    """drawtext 内联文本转义。"""
    return (
        text.replace("\\", "\\\\")
        .replace("'", "\\'")
        .replace(":", "\\:")
        .replace("%", "\\%")
        .replace("\n", " ")
    )


def _drawtext(text: str, size: int, color: str, y: str) -> str:
    font = str(FONT).replace("\\", "/").replace(":", "\\:")
    return (
        f"drawtext=fontfile='{font}':text='{_esc(text)}'"
        f":fontcolor={color}:fontsize={size}:x=(w-text_w)/2:y={y}"
    )


def render_preview(result: dict, out: Path, audio: Path | None) -> Path:
    """用色块占位渲染预览片，验证时间线是否真的连得上、对得齐。

    没有真实素材时看节奏，有素材时把 placeholders 换成真实切片即可。
    """
    ff = find_ffmpeg()
    tmp = out / "_seg"
    tmp.mkdir(parents=True, exist_ok=True)
    for old in tmp.glob("*.mp4"):
        old.unlink()

    seg_files = []
    for r in result["rows"]:
        seg_path = tmp / f"seg_{r['idx']:03d}.mp4"
        if r["track"] == "CLIP":
            beat = result["beats"][r["beat"]]
            label = "原片"
            body = f"{beat.get('title', '')}  {r['dur']:.1f}s"
            color = "0x123a5a"
        else:
            label = "解说"
            body = f"解说画面  {r['dur']:.1f}s"
            color = "0x2b2b33"
        vf = ",".join([_drawtext(body, 54, "white", "(h-text_h)/2"), _drawtext(label, 40, "0xffd166", "120")])
        cmd = [
            str(ff), "-y", "-f", "lavfi", "-i", f"color=c={color}:s=1080x1920:d={r['dur']:.3f}",
            "-vf", vf, "-r", "30", "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
            "-pix_fmt", "yuv420p", str(seg_path),
        ]
        subprocess.run(cmd, capture_output=True)
        seg_files.append(seg_path)

    # 拼接用 concat 滤镜，不写中间 list 文件（避免加密代理把清单变成密文）
    silent = out / "_silent.mp4"
    cmd = [str(ff), "-y"]
    for p in seg_files:
        cmd += ["-i", str(p)]
    n = len(seg_files)
    chain = "".join(f"[{i}:v]" for i in range(n)) + f"concat=n={n}:v=1:a=0[v]"
    cmd += ["-filter_complex", chain, "-map", "[v]", "-c:v", "libx264", "-preset", "veryfast",
            "-crf", "23", "-pix_fmt", "yuv420p", str(silent)]
    subprocess.run(cmd, capture_output=True)

    final = out / "preview.mp4"
    if audio and audio.is_file():
        cmd = [
            str(ff), "-y", "-i", str(silent), "-i", str(audio),
            "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "aac", "-shortest", str(final),
        ]
    else:
        cmd = [str(ff), "-y", "-i", str(silent), "-c:v", "copy", "-an", str(final)]
    subprocess.run(cmd, capture_output=True)
    silent.unlink(missing_ok=True)
    return final


# ---------- CLI ----------


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
        except (AttributeError, ValueError, OSError):
            pass

    ap = argparse.ArgumentParser(description="解说稿 + 剧情脚本 → 剪辑时间线")
    ap.add_argument("script", type=Path)
    ap.add_argument("--story", type=Path, required=True, help="story.json")
    ap.add_argument("--clip-ratio", type=float, default=0.45, help="原片占比 0–1，默认 0.45")
    ap.add_argument("--rate", type=float, default=4.5, help="无实测时长时的 字/秒")
    ap.add_argument("--timings", type=Path, default=None, help="voice.py 产出的 timings.json")
    ap.add_argument("--out", type=Path, default=Path("out"))
    ap.add_argument("--render", type=Path, default=None, help="渲染预览片到这个路径")
    ap.add_argument("--audio", type=Path, default=None, help="旁白音频，配合 --render")
    args = ap.parse_args(argv)

    story = load_story(args.story)
    timings = load_timings(args.timings)
    result = build(args.script, story, timings, args.rate, args.clip_ratio)
    args.out.mkdir(parents=True, exist_ok=True)

    write_edl(result, args.out)
    write_plan(result, args.out, args.script)
    write_json(result, args.out)

    print(f"总时长 {result['total']:.1f}s · 原片 {result['clip_total']:.1f}s ({result['ratio']:.1%}) "
          f"· 解说画面 {result['cover_total']:.1f}s · 片段 {len(result['rows'])}")
    if result["warnings"]:
        print("\n提醒")
        for w in result["warnings"]:
            print(f"  ! {w}")
    if result["problems"]:
        print("\n硬伤")
        for p in result["problems"]:
            print(f"  × {p}")
    else:
        print("√ 时间线约束全部通过")

    if args.render:
        final = render_preview(result, args.out, args.audio)
        print(f"\n预览片：{final}")

    return 1 if result["problems"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
