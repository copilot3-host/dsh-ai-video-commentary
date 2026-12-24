"""单测 _repair_story_order：用问题项目的前 10 段复现「跨集/回退/重叠」，看修复结果。"""
from __future__ import annotations

import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "pipeline"))
import runner as r  # noqa: E402

# 素材：1.mp4（0–120s）、2.mp4（120–240）、10.mp4（240–330）
segments = []
for start in range(0, 120, 8):
    segments.append({"id": len(segments), "path": "1.mp4", "name": "1.mp4",
                     "abs_start": float(start), "start": float(start), "end": float(start + 8)})
for start in range(120, 240, 8):
    segments.append({"id": len(segments), "path": "2.mp4", "name": "2.mp4",
                     "abs_start": float(start), "start": float(start - 120), "end": float(start + 8)})
for start in range(240, 330, 8):
    segments.append({"id": len(segments), "path": "10.mp4", "name": "10.mp4",
                     "abs_start": float(start), "start": float(start - 240), "end": float(start + 8)})

offsets = {"1.mp4": 0.0, "2.mp4": 120.0, "10.mp4": 240.0}

# 复现问题序列：hook(1.mp4@0,9s) → 10.mp4@11.2 → 10@17.2 → 10@8.6 → 10@4.8 → 2@0 → 1@27.1 → 1@27.7 → 1@30.8
problem = [
    ("hook", "1.mp4", 0.0, 9.0),
    ("narration", "10.mp4", 11.2, 2.6),
    ("narration", "10.mp4", 17.2, 3.4),
    ("narration", "10.mp4", 8.6, 4.8),
    ("narration", "10.mp4", 4.8, 7.8),
    ("narration", "2.mp4", 0.0, 2.4),
    ("narration", "1.mp4", 27.1, 4.5),
    ("narration", "1.mp4", 27.7, 6.0),
    ("narration", "1.mp4", 30.8, 2.1),
]

edl = [{"kind": k, "material": m, "name": m, "start": s, "duration": d} for k, m, s, d in problem]
before = [(row["material"], row["start"]) for row in edl]
fixed = r._repair_story_order(edl, segments, offsets)
after = [(row["material"], row["start"]) for row in edl]

print(f"修复段数: {fixed}\n")
print(f"{'段':>2} {'修前':>20} {'修后':>20}")
for index, (b, a) in enumerate(zip(before, after)):
    mark = "  ← 改" if b != a else ""
    print(f"{index:>2} {b[0]:>8}@{b[1]:>6.1f}   {a[0]:>8}@{a[1]:>6.1f}{mark}")

# 校验单调 + 无重叠
prev_end = -1.0
ok = True
for row in edl:
    abs_start = offsets[row["material"]] + row["start"]
    abs_end = abs_start + row["duration"]
    if abs_start + 0.05 < prev_end:
        ok = False
        print("  ✗ 仍有回退/重叠:", row["material"], row["start"])
    prev_end = max(prev_end, abs_end)
print("\n单调且无重叠:", ok)
