"""只用已保存的文案 + story 复算 EDL（不调模型，秒级）。"""
from __future__ import annotations

import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "pipeline"))

import timeline  # noqa: E402

ANA = pathlib.Path(__file__).resolve().parents[2] / 'NarratoAI-analysis'
STORY = json.loads((ANA / "story-verify.json").read_text(encoding="utf-8"))
COPY = (ANA / "copy-悬念钩子.md").read_text(encoding="utf-8")

drama = STORY["drama"]
print(f"story {len(STORY['beats'])} 拍 / 片头 @{drama['hook_beat']} → 停点 @{drama['cliff_beat']}")
print(f"文案 {len(COPY)} 字")

for ratio in (30, 45, 60):
    plan = timeline.build_edl(timeline.split_lines(COPY), STORY, target_ratio=ratio / 100)
    checks = timeline.check_edl(plan, STORY)
    passed = sum(1 for item in checks if item["ok"])
    print(f"\n目标 {ratio}% → 实际 {plan['ratio']*100:.1f}%｜{len(plan['rows'])} 行｜"
          f"总长 {plan['total']}s（解说 {plan['narration']}s / 原片 {plan['original']}s）｜验收 {passed}/8")
    for item in checks:
        if not item["ok"]:
            print(f"   ✗ {item['name']}：{item['detail']}")
    if ratio == 45:
        (ANA / "edl-final.csv").write_text(timeline.to_csv(plan), encoding="utf-8-sig")
        (ANA / "edl-final.json").write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
