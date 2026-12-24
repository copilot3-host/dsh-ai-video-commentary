"""断句 / 原片完整性 的离线验证脚本（不进生产链路）。

用法：
  python test_breakpoints.py <project_output_dir>
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import drama_profile as D  # noqa: E402
import runner as R  # noqa: E402


def norm(text: str) -> str:
    return R.normalize_text(text)


CASES = [
    "沈家树拎着两条烟上门求彭国强挪挪猪圈，话说得客客气气。",
    "原来猪天天闻着隔壁院子的薄荷味撞栏撞得全村都逼彭国强拆圈。",
    "邻居彭国强把猪圈盖在了沈家院墙根下中间连条缝都没留。",
    "全村人都等着看热闹眼里沈家树就是个从城里回来的软柿子。",
    "要么上门理论被骂回来，要么捏着鼻子忍下，天天闻猪粪味。",
]


def check_split_long_lines() -> list[str]:
    problems: list[str] = []
    print("\n=== 1. split_long_lines（脚本断句）===")
    for text in CASES:
        lines = D.split_long_lines([{"text": "钩子句。"}, {"text": text}], limit=D.LINE_MAX_CHARS)
        got = [item["text"] for item in lines[1:]]
        has_inner_mark = bool(re.search(r"[，,；;：:、]", text.rstrip("。！？!?")))
        bad_cut = []
        if has_inner_mark:
            bad_cut = [piece for piece in got[:-1] if not re.search(r"[，,；;：:、。！？!?…]$", piece)]
        print(f"  {text}")
        print(f"    → {got}")
        if norm("".join(got)) != norm(text):
            problems.append(f"合并后与原文不一致: {text} → {got}")
        if bad_cut:
            problems.append(f"有标点却没断在标点上（硬切）: {bad_cut} ← {text}")
    return problems


def check_subtitle_clauses() -> list[str]:
    problems: list[str] = []
    print("\n=== 2. split_subtitle_clauses（字幕/配音分句）===")
    samples = [
        "原来猪天天闻着隔壁院子的薄荷味撞栏",
        "沈家树拎着两条烟上门求彭国强挪挪猪圈",
        "原来猪天天闻着隔壁院子的薄荷味撞栏撞得全村都逼彭国强拆圈",
        "我关了水龙头嘴角压都压不住我扒着院墙往那边看了一眼",
    ]
    for text in samples:
        clauses = R.split_subtitle_clauses(text, max_chars=14)
        print(f"  {len(text):2d}字 {text}")
        print(f"      → {clauses}")
        if norm("".join(clauses)) != norm(text):
            problems.append(f"分句丢字: {text} → {clauses}")
        for index in range(len(clauses) - 1):
            left, right = clauses[index], clauses[index + 1]
            if left.endswith("隔") and right.startswith("壁"):
                problems.append("把「隔壁」劈成两条字幕")
            if left.endswith("撞") and right.startswith("栏"):
                problems.append("把「撞栏」劈成两条字幕")
            if left.endswith("挪") and right.startswith("挪"):
                problems.append("把「挪挪」劈开")
    return problems


def build_segment_list(out_dir: Path):
    transcript = json.loads((out_dir / "transcript.json").read_text(encoding="utf-8"))
    materials = json.loads((out_dir / "materials.json").read_text(encoding="utf-8"))
    if isinstance(materials, dict):
        materials = materials.get("materials") or []
    offsets: dict[str, float] = {}
    cursor = 0.0
    for item in materials:
        path = str(item.get("path") or "")
        offsets[path] = cursor
        cursor += float(item.get("duration") or 0)

    by_path = {str(item.get("path") or ""): item for item in transcript}
    segments: list[dict] = []
    for material_index, material in enumerate(materials):
        path = str(material.get("path") or "")
        head = by_path.get(path) or {}
        raw = list(head.get("segments") or [])
        for index, seg in enumerate(raw):
            start = float(seg.get("start") or 0)
            end = float(seg.get("end") or 0)
            text = str(seg.get("text") or "").strip()
            if not text or end <= start:
                continue
            next_gap = 0.0
            if index + 1 < len(raw):
                next_gap = max(0.0, float(raw[index + 1].get("start") or 0) - end)
            segments.append({
                "id": len(segments), "material_index": material_index, "path": path,
                "name": material.get("name"), "start": round(start, 3), "end": round(end, 3),
                "duration": round(end - start, 3), "abs_start": round(offsets[path] + start, 3),
                "abs_end": round(offsets[path] + end, 3), "text": text, "next_gap": round(next_gap, 3),
            })
    segments.sort(key=lambda item: (item["abs_start"], item["material_index"]))
    return segments, materials, offsets


def check_original_windows(out_dir: Path) -> list[str]:
    problems: list[str] = []
    segments, materials, _ = build_segment_list(out_dir)
    total = sum(float(m.get("duration") or 0) for m in materials)
    print(f"\n=== 3. 原片穿插（{len(segments)} 个 ASR 段 / {total/60:.1f} 分钟素材）===")

    old_windows = R.build_segment_windows(segments, R.DRAMA_ORIGINAL_MIN, R.DRAMA_ORIGINAL_MAX)
    new_windows = R.build_sentence_windows(segments, R.DRAMA_ORIGINAL_MIN, R.DRAMA_ORIGINAL_MAX)
    complete = [w for w in new_windows if w.get("complete")]
    forced = [w for w in new_windows if not w.get("complete")]
    print(f"  老口径窗口 {len(old_windows)} 个（凑够时长就停）")
    print(f"  新窗口 {len(new_windows)} 个：整句 {len(complete)} 个 / 兜底(切在最大停顿) {len(forced)} 个")

    # 老口径：直接从窗口里随机挑，看有多少收尾是半句（复现用户听到的问题）
    def half_rate(windows: list[dict]) -> float:
        if not windows:
            return 0.0
        half = 0
        for window in windows:
            score = window.get("boundary_score")
            if score is None:
                end_text, gap = "", 0.0
                for seg in segments:
                    if str(seg["path"]) == str(window["path"]) and abs(float(seg["end"]) - float(window["end"])) < 0.02:
                        end_text, gap = str(seg["text"]), float(seg["next_gap"])
                score = R.boundary_score(end_text, gap, False)
            if float(score) < 1.5 and not window.get("complete"):
                half += 1
        return half / max(1, len(windows))

    print(f"  老口径半句率 ≈ {half_rate(old_windows)*100:.0f}%")

    used: list[tuple[float, float]] = []
    picked: list[dict] = []
    position = 30.0
    while position < total - 5 and len(picked) < 80:
        window = R.pick_original_window(new_windows, position, max(0.0, position - 6.0), 15.0, used, [])
        if window:
            used.append((window["abs_start"], window["abs_end"]))
            picked.append(window)
            position = window["abs_end"] + 6.0
        else:
            position += 6.0

    forced_picks = [w for w in picked if w.get("forced")]
    print(f"  模拟穿插 {len(picked)} 段：整句 {len(picked)-len(forced_picks)} 段 / 兜底 {len(forced_picks)} 段")
    for window in picked[:8]:
        mark = "兜底" if window.get("forced") else "整句"
        print(f"    [{mark}] {window['duration']:.2f}s  gap={window.get('boundary_gap')}  {window['text'][:30]}")
    if picked and len(forced_picks) / len(picked) > 0.25:
        problems.append(f"兜底(可能半句)占比过高：{len(forced_picks)}/{len(picked)}")
    return problems


def main() -> int:
    out_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    problems: list[str] = []
    problems += check_split_long_lines()
    problems += check_subtitle_clauses()
    if out_dir:
        problems += check_original_windows(out_dir)
    print("\n=== 结果 ===")
    if problems:
        for item in problems:
            print("  ✗", item)
        return 1
    print("  ✓ 全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
