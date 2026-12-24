"""审计：字数比例切点 vs 能量吸附切点，各自离真实静音有多远。"""
from __future__ import annotations

import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "pipeline"))
import runner as r  # noqa: E402

PROJ = pathlib.Path.home() / "Documents" / "DSH AI视频解说" / "铁牛东北后妈不好惹-1-10-mwhgo039"
work = PROJ / "work"
cues = json.loads((PROJ / "output" / "cues.json").read_text(encoding="utf-8"))["cues"]

by_file: dict[str, list[dict]] = {}
for cue in cues:
    by_file.setdefault(str(cue["file"]), []).append(cue)

print("每段：比例切点 / 吸附后切点，与最近静音的真实距离")
for name, group in list(by_file.items())[:4]:
    path = work / name
    if not path.is_file() or len(group) < 2:
        continue
    energy, frame = r._group_energy(path)
    if not energy:
        print(f"  {name}: 能量分析失败")
        continue
    # 找出真正安静的位置（能量低于 5% 分位）
    ordered = sorted(energy)
    quiet = ordered[max(0, int(len(ordered) * 0.05))]
    silences = [i * frame for i, value in enumerate(energy) if value <= quiet]
    total = len(group[0].keys()) and 0
    length = len(energy) * frame

    # 比例切点（旧逻辑）：按字数权重
    weights = [max(1.0, len(str(c.get("text")))+0.6) for c in group]
    acc, rough = 0.0, []
    scale = length / max(0.01, sum(float(c.get("duration") or 0) for c in group))
    for weight in weights[:-1]:
        acc += weight
        rough.append(acc / sum(weights) * length)
    snapped = r._snap_boundaries(energy, frame, [0.0] + rough + [length])

    def nearest(point: float) -> float:
        return min((abs(point - s) for s in silences), default=9.99)

    old_gap = [nearest(p) for p in rough]
    new_gap = [nearest(p) for p in snapped[1:-1]]
    print(f"  {name}（{len(group)} 句，{length:.2f}s）")
    print(f"    旧比例切点离静音：{' '.join(f'{g:.2f}' for g in old_gap)}  → 平均 {sum(old_gap)/max(1,len(old_gap)):.2f}s")
    print(f"    新吸附切点离静音：{' '.join(f'{g:.2f}' for g in new_gap)}  → 平均 {sum(new_gap)/max(1,len(new_gap)):.2f}s")
