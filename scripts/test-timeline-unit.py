"""单元自测：backfill_beats / check_script / 重写后的 build_edl 八条验收。"""
from __future__ import annotations

import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "pipeline"))

import script_spec  # noqa: E402
import timeline  # noqa: E402

TEXT = ("她跪下那天没人知道。婆婆笑了。三年了她一直在擦地。今天她把协议推了回去。他愣住了。")

filled = script_spec.backfill_beats(TEXT, ["b04", "b07", "b19"])
print("backfill:", filled.replace("\n", " | "))
check = script_spec.check_script(filled, 60)
print("issues:", [item["rule"] for item in check["issues"]])
print("warnings:", [item["rule"] for item in check.get("warnings", [])])
print("stats:", check["stats"])

STORY = {
    "drama": {"hook_beat": "b02", "cliff_beat": "b19"},
    "beats": [
        {"id": "b02", "episode": 1, "start": "00:00:12,000", "end": "00:00:19,000",
         "title": "解释离开", "what": "温小姐解释当年", "importance": 4, "seconds": 7.0},
        {"id": "b07", "episode": 1, "start": "00:00:40,000", "end": "00:00:46,000",
         "title": "当众质问", "what": "小文爷当众质问", "importance": 4, "seconds": 6.0},
        {"id": "b19", "episode": 2, "start": "00:01:48,000", "end": "00:01:54,000",
         "title": "后妈真相", "what": "俊元揭出后妈身份", "importance": 5, "seconds": 6.0},
    ],
}

LONG = ("她跪下那天没人知道。婆婆笑了。三年了她一直在擦地。今天她把协议推了回去。他愣住了。"
        "门外的雨还在下。她抬头看了他一眼。他什么也没说。她转身走了。律师在楼下等。"
        "协议上只有一行字。她签得很稳。婆婆在后面喊。她没有回头。电梯门关上了。"
        "手机震了一下。是他发来的。只有三个字。她删掉了。")

lines = timeline.split_lines(LONG)
plan = timeline.build_edl(lines, STORY, target_ratio=0.45)
print(f"\nEDL: 总长 {plan['total']}s / 解说 {plan['narration']}s / 原片 {plan['original']}s / "
      f"占比 {plan['ratio'] * 100:.1f}%（目标 45%）/ {len(plan['rows'])} 行")
checks = timeline.check_edl(plan, STORY)
for item in checks:
    print(("✓ " if item["ok"] else "✗ ") + item["name"] + "：" + item["detail"])

print("\n前 6 行：")
for row in plan["rows"][:6]:
    print(f"  {row['track']:5s} {row['in']:>7.2f}–{row['out']:>7.2f} ({row['duration']:.2f}s) "
          f"{row.get('beat', '')} {row.get('text', '')[:18]}")

if not all(item["ok"] for item in checks):
    raise SystemExit(1)
