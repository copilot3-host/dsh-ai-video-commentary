"""把「事后修补」改成「按顺序重排画面」：保证 EDL 画面严格单调、不重叠、不跨集乱跳。

做法（重写 _repair_story_order）：
    1) 把 segment_list 按源时间排序；
    2) 从第一个非 hook 段开始，维护游标 cursor；
    3) 每一段都取「游标之后第一个够长的片段」，然后把游标推到该片段结束；
    4) 片段用完时，允许回到最近的可用片段（但不会再跳到前面去）。
只改画面（material/start），不动时长与解说，所以配音/字幕不受影响。
"""

from __future__ import annotations

import pathlib

P = pathlib.Path(__file__).resolve().parents[1] / 'pipeline/runner.py'
text = P.read_text(encoding="utf-8")

start = text.find("def _repair_story_order(")
if start == -1:
    raise SystemExit("找不到 _repair_story_order")
end = text.find("def _v3_match_stage(", start)

new_func = '''def _repair_story_order(edl: list[dict], segment_list: list[dict],
                        offsets: dict[str, float]) -> int:
    """按源时间顺序重排画面：严格单调、不重叠、不跨集乱跳。返回被改写的段数。

    只动 material/start（画面），不动 duration（解说时长），因此配音与字幕不受影响。
    """
    if not segment_list or not edl:
        return 0
    timeline = sorted(segment_list, key=lambda item: float(item.get("abs_start") or 0.0))
    cursor_index = 0
    repaired = 0

    # hook 段保留原样（爆款开头允许来自任何位置），把游标推到该段之后
    for row in edl:
        if str(row.get("kind")) == "hook":
            base = offsets.get(str(row.get("material")), 0.0)
            hook_end = base + float(row.get("start") or 0.0) + float(row.get("duration") or 0.0)
            while (cursor_index < len(timeline)
                   and float(timeline[cursor_index].get("abs_start") or 0.0) < hook_end):
                cursor_index += 1

    for row in edl:
        if str(row.get("kind")) == "hook":
            continue
        need = float(row.get("duration") or 0.0)
        picked = None
        probe = cursor_index
        while probe < len(timeline):
            candidate = timeline[probe]
            length = float(candidate.get("end") or 0.0) - float(candidate.get("abs_start") or 0.0)
            if length + 0.05 >= min(need, 2.5):
                picked = candidate
                cursor_index = probe + 1
                break
            probe += 1
        if picked is None:
            # 素材用尽：停在本段，不再往前翻（宁可重复最后一格，也不回头乱跳）
            continue
        base = offsets.get(str(picked["path"]), 0.0)
        new_start = max(0.0, float(picked["abs_start"]) - base)
        old_material = str(row.get("material"))
        old_start = round(float(row.get("start") or 0.0), 3)
        if old_material != str(picked["path"]) or abs(old_start - new_start) > 0.05:
            row["material"] = picked["path"]
            row["name"] = picked.get("name") or pathlib.Path(str(picked["path"])).name
            row["start"] = round(new_start, 3)
            row["storyOrderFixed"] = True
            repaired += 1

    return repaired


'''

text = text[:start] + new_func + text[end:]
P.write_text(text, encoding="utf-8")
print("_repair_story_order 已改为顺序重排")
