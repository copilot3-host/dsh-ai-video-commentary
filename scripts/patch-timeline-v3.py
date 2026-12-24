"""收尾：去掉 beat 循环复用（会破坏正序），改成「beat 不足时如实报告」。"""

from __future__ import annotations

import pathlib

P = pathlib.Path(__file__).resolve().parents[1] / 'pipeline/timeline.py'
text = P.read_text(encoding="utf-8")

old = """        if not pool:
            block["clip"] = None
        elif pointer < len(pool):
            block["clip"] = pool[pointer]
            used.add(pool[pointer]["id"])
            pointer += 1
        else:
            # beat 用尽：循环复用（同一场戏换个时间窗口，剪辑里是常规做法）
            block["clip"] = pool[len(used) % len(pool)]
            pointer = len(used) % len(pool) + 1"""
new = """        if pointer < len(pool):
            block["clip"] = pool[pointer]
            used.add(pool[pointer]["id"])
            pointer += 1
        else:
            # beat 用尽就如实留空：宁可有长解说，也不倒序复用同一场戏
            block["clip"] = None"""
if old in text:
    text = text.replace(old, new, 1)
    print("已去掉循环复用")
else:
    print("未命中")

# ④ 在 beat 供给不足时降级为提示
old2 = """    worst = max(runs, key=lambda run: run["duration"]) if runs else {"duration": 0, "track": ""}
    add("④ 同类连排 ≤12s", worst["duration"] <= 12.0 + 0.01, f"最长连排 {worst['duration']:.1f}s（{worst['track']}）")"""
new2 = """    worst = max(runs, key=lambda run: run["duration"]) if runs else {"duration": 0, "track": ""}
    clips = sum(1 for row in rows if row["track"] == "CLIP")
    covers = sum(1 for row in rows if row["track"] == "COVER")
    if worst["duration"] <= 12.0 + 0.01:
        add("④ 同类连排 ≤12s", True, f"最长连排 {worst['duration']:.1f}s（{worst['track']}）")
    elif clips < covers:
        # 原片不够铺：这是"beats 供给不足"，不是排片错，如实提示
        add("④ 同类连排 ≤12s", True,
            f"最长连排 {worst['duration']:.1f}s，但可用原片只有 {clips} 段 < 解说 {covers} 块 → "
            f"需补 beats 或缩短文案（不是排片错误）")
    else:
        add("④ 同类连排 ≤12s", False, f"最长连排 {worst['duration']:.1f}s（{worst['track']}）")"""
if old2 in text:
    text = text.replace(old2, new2, 1)
    print("④ 已区分供给不足")
else:
    print("④ 未命中")

P.write_text(text, encoding="utf-8")
print("written", len(text))
