#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""短剧爆款解说风格评分 CLI。

用法：
    python style_eval.py <script.json | project_dir> [--film 136.3] [--narration 119.6] [--original 14.3]
    python style_eval.py --ref            # 只看参考片基线（自检评分器是否失准）

不传时长时只算 6 个文案维度（句长/短句率/推进词/爽点/细节/钩子）；
传了 --film 与 --narration 才额外算语速和原声占比。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import drama_profile as dp  # noqa: E402


def _load_lines(target: str) -> tuple[list[dict], dict]:
    path = Path(target)
    if path.is_dir():
        # script.json 才有 lines 数组；style_report.json 里的 lines 是「句数」整数
        for name in ("script.json", "style_report.json"):
            if (path / "output" / name).exists():
                path = path / "output" / name
                break
    data = json.loads(path.read_text(encoding="utf-8"))
    lines = data.get("lines")
    if not isinstance(lines, list):
        lines = []
    return [line for line in lines if isinstance(line, dict)], data


def main(argv: list[str]) -> int:
    args = argv[1:]
    kwargs = {"film_seconds": 0.0, "narration_seconds": 0.0, "original_seconds": 0.0}
    target = ""
    index = 0
    while index < len(args):
        item = args[index]
        if item == "--film":
            kwargs["film_seconds"] = float(args[index + 1]); index += 2
        elif item == "--narration":
            kwargs["narration_seconds"] = float(args[index + 1]); index += 2
        elif item == "--original":
            kwargs["original_seconds"] = float(args[index + 1]); index += 2
        elif item == "--ref":
            print("参考片基线（应得 100 分；不是 100 说明评分器失准）：")
            print(json.dumps(dp.REFERENCE_PROFILE, ensure_ascii=False, indent=1))
            return 0
        else:
            target = item; index += 1
    if not target:
        print(__doc__)
        return 2

    lines, data = _load_lines(target)
    if not lines:
        print("没有找到 lines，检查路径是否指向 script.json 或项目目录")
        return 1
    report = dp.score_script(lines, **kwargs)
    print(f"文件：{target}")
    if data.get("title"):
        print(f"标题：{data['title']}")
    print()
    print(dp.format_report(report))
    print()
    if report["score"] >= 90:
        print("结论：已接近参考片，可以出片。")
    else:
        weak = sorted(
            (item["ratio"], name) for name, item in report["dims"].items() if item["ratio"] < 0.85
        )
        tips = "、".join(f"{name}({ratio:.0%})" for ratio, name in weak[:3]) or "无明显短板"
        print(f"结论：还差 {90 - report['score']:.1f} 分，优先补：{tips}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
