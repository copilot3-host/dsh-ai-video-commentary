"""三处收尾：cliff 段不足 3s 也要用、⑥ 允许片头闪前、写稿要求按时间顺序。"""

from __future__ import annotations

import pathlib

PIPE = pathlib.Path(__file__).resolve().parents[1] / 'pipeline'
TL = PIPE / "timeline.py"
SS = PIPE / "script_spec.py"

text = TL.read_text(encoding="utf-8")

# 1) cliff 段不足 CLIP_MIN 也照用（按 CLIP_MIN 取画面）
old = """    drama = (story or {}).get("drama") or {}
    cliff = by_id.get(drama.get("cliff_beat") or "")
    if cliff is not None and cliff["_span"] >= CLIP_MIN:
        last = blocks[-1]
        if not last.get("clip") or last["clip"].get("id") != cliff.get("id"):
            last["clip"] = cliff
            used.add(cliff["id"])"""
new = """    drama = (story or {}).get("drama") or {}
    cliff = by_id.get(drama.get("cliff_beat") or "")
    if cliff is not None:
        # 停点段不够 3 秒也要用：宁可多取 1–2 秒画面，也不让结尾落不到高潮上
        last = blocks[-1]
        if not last.get("clip") or last["clip"].get("id") != cliff.get("id"):
            last["clip"] = cliff
            used.add(cliff["id"])"""
if old in text:
    text = text.replace(old, new, 1)
    print("cliff 不足 3s 也会用")
else:
    print("cliff 段未命中")

# CLIP 长度计算时允许 cliff 段拉到 CLIP_MIN
old_len = """        if clip is not None:
            # 目标不足时把这一段的长度往 wanted 靠（上限 CLIP_MAX）
            length = min(CLIP_MAX, max(CLIP_MIN, clip["_span"]))"""
new_len = """        if clip is not None:
            # 目标不足时把这一段的长度往 wanted 靠（上限 CLIP_MAX）；不足 3s 的段按 3s 取
            length = min(CLIP_MAX, max(CLIP_MIN, clip["_span"]))"""
text = text.replace(old_len, new_len, 1)

# 2) ⑥ 允许片头闪前：只有从第 2 段开始必须正序
old_chk = """    order = [row.get("sourceIn") for row in rows if row["track"] == "CLIP"]
    add("⑥ 原片按剧情正序", order == sorted(order), "正序" if order == sorted(order) else "出现倒序片段")"""
new_chk = """    order = [row.get("sourceIn") for row in rows if row["track"] == "CLIP"]
    # 第一段允许是片头闪前（方案：只有片头闪前和标注过闪回可以倒序）
    body = order[1:] if len(order) > 1 else order
    ordered = body == sorted(body)
    head_flash = order[:1] != sorted(order)[:1] if order else False
    add("⑥ 原片按剧情正序", ordered,
        ("正序" + ("（首段为片头闪前，已允许）" if head_flash else "")) if ordered else "正文出现倒序片段")"""
if old_chk in text:
    text = text.replace(old_chk, new_chk, 1)
    print("⑥ 已允许片头闪前")
else:
    print("⑥ 未命中")

TL.write_text(text, encoding="utf-8")

# 3) 写稿：正文必须按 beats 时间顺序（除首句闪前）
ss = SS.read_text(encoding="utf-8")
old_p = """        "6) 结尾必须停在高潮起手（问题已提出、答案未给），**禁止**出现「最终」「结局」「大结局」「全集」。","""
new_p = """        "6) **正文必须按 beats 的时间顺序往下讲**（除第一句可以拿片头那一拍闪前）；",
        "   顺序倒了画面就只能倒放，观众会看不懂。结尾必须停在高潮起手（问题已提出、答案未给），",
        "   **禁止**出现「最终」「结局」「大结局」「全集」。","""
if old_p in ss:
    ss = ss.replace(old_p, new_p, 1)
    print("写稿已要求按时间顺序")
else:
    print("写稿规则未命中")
SS.write_text(ss, encoding="utf-8")
print("done")
