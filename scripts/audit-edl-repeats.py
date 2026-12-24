"""量化问题：开头时长、画面重复率、剧情是否单调前进（对旧成片与新代码预期做对照）。"""
from __future__ import annotations

import json
import pathlib

PROJ = pathlib.Path.home() / "Documents" / "DSH AI视频解说" / "铁牛东北后妈不好惹-1-10-mwhgo039"
cfg = json.loads((PROJ / "project.json").read_text(encoding="utf-8"))["config"]
edl = json.loads((PROJ / "output" / "edl.json").read_text(encoding="utf-8"))
rows = edl if isinstance(edl, list) else edl["edl"]

print("配置：openingFromFirst =", cfg.get("openingFromFirst"),
      "| openingMaxSeconds =", cfg.get("openingMaxSeconds"),
      "| openingSeconds =", cfg.get("openingSeconds"),
      "| hotOpening =", cfg.get("hotOpening"))

hook = next((r for r in rows if str(r.get("kind")) == "hook"), None)
if hook:
    print(f"开头段（hook）：{float(hook.get('duration') or 0):.1f}s  ← 目标 4–8s")

narr = [r for r in rows if str(r.get("kind")) == "narration"]
starts = [(str(r.get("material")), float(r.get("start") or 0)) for r in narr]

# 重复检测：同一素材 + 起点相距 <3 秒
dups = 0
pairs = []
for i in range(len(starts)):
    for j in range(i + 1, len(starts)):
        if starts[i][0] == starts[j][0] and abs(starts[i][1] - starts[j][1]) < 3.0:
            dups += 1
            if len(pairs) < 6:
                pairs.append((i, j, round(starts[i][1], 1)))
print(f"\n画面重复：{dups} 对（同一素材、起点相差 <3s）；样例（段号,段号,起点）：{pairs}")

# 单调性：相邻 narration 段的源时间是否前进
back = 0
for prev, cur in zip(narr, narr[1:]):
    if str(prev.get("material")) == str(cur.get("material")):
        if float(cur.get("start") or 0) + 0.01 < float(prev.get("start") or 0):
            back += 1
print(f"回溯次数（同一集里往回跳）：{back} / {len(narr) - 1} 个相邻对")

# 跨集跳转次数
jumps = sum(1 for a, b in zip(narr, narr[1:]) if str(a.get("material")) != str(b.get("material")))
print(f"跨集切换：{jumps} 次（越少越顺）")
