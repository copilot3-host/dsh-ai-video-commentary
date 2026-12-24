"""修「前面部分画面错乱/重复播放」：EDL 生成后做一次强制修复。

原因（新项目 mwkwg9mi 实测）：
    0 hook   1.mp4 @0      9.0s
    1 narr  10.mp4 @11.2   ← 第 9 秒直接跳到第 10 集
    2 narr  10.mp4 @17.2
    3 narr  10.mp4 @8.6    ← 往回跳
    4 narr  10.mp4 @4.8    ← 再往回
    5 narr   2.mp4 @0      ← 又换集
    7 narr   1.mp4 @27.1
    8 narr   1.mp4 @27.7   ← 与上一段重叠（看起来就是重复播放）
    9/10 narr 1.mp4 @30.8  ← 同一秒用两次

修复：
    1) 去掉 make_shot 里「语义已命中就跳过顺序检查」的旁路；
    2) EDL 落盘前跑 _repair_story_order：逐段检查，凡是回退或与上一段重叠的，
       改用它之后最近的未用片段，保证「集数 + 时间」单调、前后不重叠。
"""

from __future__ import annotations

import pathlib

P = pathlib.Path(__file__).resolve().parents[1] / 'pipeline/runner.py'
text = P.read_text(encoding="utf-8")

if "def _repair_story_order(" in text:
    print("已改过")
    raise SystemExit(0)

helper = '''def _repair_story_order(edl: list[dict], segment_list: list[dict],
                        offsets: dict[str, float]) -> int:
    """强制「集数+时间」单调、无重叠；返回被修正的段数。

    只动画面（material/start），不动 duration 与解说，所以文案与配音不受影响。
    """
    timeline = sorted(segment_list, key=lambda item: float(item.get("abs_start") or 0.0))
    frontier = -1.0          # 已用到的最远源时间
    used_starts: list[float] = []
    repaired = 0

    for row in edl:
        kind = str(row.get("kind") or "")
        if kind == "hook":
            base = offsets.get(str(row.get("material")), 0.0)
            frontier = max(frontier, base + float(row.get("start") or 0.0) + float(row.get("duration") or 0.0))
            used_starts.append(base + float(row.get("start") or 0.0))
            continue
        need = float(row.get("duration") or 0.0)
        base = offsets.get(str(row.get("material")), 0.0)
        abs_start = base + float(row.get("start") or 0.0)

        def acceptable(candidate: dict) -> bool:
            cs = float(candidate.get("abs_start") or 0.0)
            cd = float(candidate.get("end") or 0.0) - cs
            if cs < frontier - 0.05:
                return False
            if cd + 0.05 < need * 0.7:
                return False
            return all(abs(cs - used) >= 2.0 for used in used_starts)

        if abs_start + 0.05 >= frontier and acceptable({"abs_start": abs_start,
                                                       "end": abs_start + need}):
            frontier = max(frontier, abs_start + need)
            used_starts.append(abs_start)
            continue

        replacement = next((item for item in timeline if acceptable(item)), None)
        if replacement is None:
            frontier = max(frontier, abs_start + need)
            used_starts.append(abs_start)
            continue

        row["material"] = replacement["path"]
        row["name"] = replacement.get("name") or pathlib.Path(str(replacement["path"])).name
        new_start = max(0.0, float(replacement["abs_start"]) - offsets.get(str(replacement["path"]), 0.0))
        row["start"] = round(new_start, 3)
        row["storyOrderFixed"] = True
        base = offsets.get(str(replacement["path"]), 0.0)
        frontier = max(frontier, base + new_start + need)
        used_starts.append(base + new_start)
        repaired += 1

    return repaired


'''

anchor = "def _v3_match_stage("
if anchor not in text:
    raise SystemExit("找不到 _v3_match_stage")
text = text.replace(anchor, helper + anchor, 1)

# 去掉「语义命中就跳过顺序检查」的旁路
old_bypass = '''            if (mapped or full_story_match or last_edl_abs_start is None
                    or abs_start >= last_edl_abs_start - 90.0):
                break'''
new_bypass = '''            # 剧情连贯优先：语义已命中也照样接受顺序检查（否则前面几段会跨集乱跳）
            if (last_edl_abs_start is None or abs_start >= last_edl_abs_start - 1.0):
                break'''
if old_bypass not in text:
    raise SystemExit("找不到 mapped 旁路")
text = text.replace(old_bypass, new_bypass, 1)

# 调用修复（EDL 写盘前）
old_write = '''    (out / "edl.json").write_text(json.dumps(edl, ensure_ascii=False, indent=1), "utf-8")'''
new_write = '''    fixed = _repair_story_order(edl, segment_list, offsets)
    if fixed:
        emit(phase="match", progress=75,
             message=f"剧情顺序修复：{fixed} 段画面被换成「进度之后、且不重复」的片段")
    (out / "edl.json").write_text(json.dumps(edl, ensure_ascii=False, indent=1), "utf-8")'''
if old_write not in text:
    raise SystemExit("找不到 edl.json 写入")
text = text.replace(old_write, new_write, 1)

P.write_text(text, encoding="utf-8")
print("已加：顺序修复 + 去掉 mapped 旁路")
