"""EDL 收尾两处修：beat 用尽时循环复用、结尾必须落在 cliff CLIP 上。"""

from __future__ import annotations

import pathlib

P = pathlib.Path(__file__).resolve().parents[1] / 'pipeline/timeline.py'
text = P.read_text(encoding="utf-8")

# 1) pointer 用尽后循环复用（避免出现十几秒纯解说连排）
old = """        while pointer < len(pool) and pool[pointer].get("id") in used:
            pointer += 1
        if pointer < len(pool):
            block["clip"] = pool[pointer]
            used.add(pool[pointer]["id"])
            pointer += 1
        else:
            block["clip"] = None"""
new = """        while pointer < len(pool) and pool[pointer].get("id") in used and len(used) < len(pool):
            pointer += 1
        if not pool:
            block["clip"] = None
        elif pointer < len(pool):
            block["clip"] = pool[pointer]
            used.add(pool[pointer]["id"])
            pointer += 1
        else:
            # beat 用尽：循环复用（同一场戏换个时间窗口，剪辑里是常规做法）
            block["clip"] = pool[len(used) % len(pool)]
            pointer = len(used) % len(pool) + 1"""
if old in text:
    text = text.replace(old, new, 1)
    print("已加 beat 循环复用")
else:
    print("循环复用未命中")

# 2) 结尾：cliff 必须是最后一行（把尾部的 COVER 挪到 cliff CLIP 之前）
old2 = """    # ④ 重排时间轴
    clock = 0.0"""
new2 = """    # ③b 结尾硬停：cliff CLIP 必须是最后一行（尾部 COVER 挪到它前面）
    drama_id = (drama or {}).get("cliff_beat")
    if drama_id:
        indexes = [index for index, row in enumerate(merged) if row["track"] == "CLIP" and row.get("beat") == drama_id]
        if indexes:
            target = indexes[-1]
            if target != len(merged) - 1:
                merged.append(merged.pop(target))

    # ④ 重排时间轴
    clock = 0.0"""
if old2 in text:
    text = text.replace(old2, new2, 1)
    print("已加结尾硬停重排")
else:
    print("结尾重排未命中")

P.write_text(text, encoding="utf-8")
print("written", len(text))
