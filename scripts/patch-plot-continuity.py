"""剧情连贯性：① 积木表按时间正序（不再按重要度排序截断）；② prompt 强制正序推进；
   ③ 画面匹配改为「前进优先」（除开头几段，禁止回退）。"""

from __future__ import annotations

import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]

# ── ① 积木表按时间正序 ───────────────────────────────────────────────────
SG = ROOT / "pipeline" / "story_graph.py"
sg = SG.read_text(encoding="utf-8")

old_sorted = '''    lines = ["", "## 可用剧情积木（写稿只能从这些拍里取材，`@bXX` 是引用标记）"]
    ranked = sorted(story["beats"], key=lambda beat: (beat["importance"], beat["seconds"]), reverse=True)
    for beat in ranked[:limit]:'''
new_sorted = '''    lines = ["", "## 可用剧情积木（**已按时间正序**，写稿必须按这个顺序推进；`@bXX` 是引用标记）"]
    # 剧情连贯优先：按 (集数, 时间码) 正序，不再按重要度重排（重排=写出来必然乱序）
    ranked = sorted(story["beats"], key=lambda beat: (int(beat.get("episode") or 1), str(beat.get("start") or "")))
    for beat in ranked[:limit]:'''
if old_sorted not in sg:
    raise SystemExit("找不到积木表排序")
sg = sg.replace(old_sorted, new_sorted, 1)
SG.write_text(sg, encoding="utf-8")
print("① 积木表改为时间正序")

# ── ② prompt 强制正序 ───────────────────────────────────────────────────
SP = ROOT / "pipeline" / "script_spec.py"
sp = SP.read_text(encoding="utf-8")

if "剧情连贯" in sp:
    print("② prompt 已有连贯规则")
else:
    anchor = '        "## 反流水账红线（违反任一条即不合格）",'
    block = '''        "## 剧情连贯（除开场钩子外，必须正序）",
        "1) 开场钩子可以取自后面最炸的一拍；**从第二段开始，必须严格按积木表的时间顺序往前讲**。",
        "2) 不许跳段、不许回头讲已经讲过的时间点；上一段和下一段之间要有因果衔接（所以／结果／这才／偏偏）。",
        "3) 如果某个积木表里的拍信息量少，用一句话带过即可，但不能跳过它去讲更后面的内容。",
        "4) 倒叙只允许出现在开场（先说结局/结果，再回到起点），全篇最多一次。",
        "",
'''
    if anchor not in sp:
        raise SystemExit("找不到红线段")
    sp = sp.replace(anchor, block + anchor, 1)
    SP.write_text(sp, encoding="utf-8")
    print("② prompt 已加剧情连贯规则")

# ── ③ 画面匹配：除开头 3 段外禁止回退 ───────────────────────────────────
RP = ROOT / "pipeline" / "runner.py"
rp = RP.read_text(encoding="utf-8")

old_near = '''    avoid = avoid_starts or set()
    # 硬过滤：±3 秒内已有用过的画面 → 视为重复，直接跳过（没有候选时才放宽）'''
new_near = '''    # 前进优先：已选过画面后，只允许在「上一镜头及之后」选（不再回退），
    # 这样解说顺着剧情走时，画面也只会往前走。
    if prev_abs is not None:
        forward_only = [segment for segment in segment_list
                        if float(segment["abs_start"]) >= prev_abs - 0.05]
        if len(forward_only) >= 3:
            candidates = forward_only
    avoid = avoid_starts or set()
    # 硬过滤：±3 秒内已有用过的画面 → 视为重复，直接跳过（没有候选时才放宽）'''
if old_near not in rp:
    raise SystemExit("找不到候选过滤段")
rp = rp.replace(old_near, new_near, 1)
RP.write_text(rp, encoding="utf-8")
print("③ 画面匹配改为前进优先")
