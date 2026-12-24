"""修三件事：① 开头过长；② 画面重复；③ 画面不按剧情递进。

原因：
    · 开头：openingFromFirst 用「第1集 0–N 秒整段」，且 openingMaxSeconds 默认 60 →
      实测 hook 段 61 秒，太长。
    · 重复：avoid_starts 声明了但从来没往里写过东西（只有 5265 声明 + 5393 传参），
      所以同一个镜头能被反复选中。
    · 不递进：评分里语义相关 0.82 / 时间接近 0.18，且 forward_radius 允许一次跳 60–120 秒，
      语义一相似就跳走 → 剧情来回跳。

改法：
    1) 开头压到 4–8 秒（最突出的开场片段），可配置 openingMaxSeconds；
    2) avoid_starts 真正记录已用起点，并在候选里硬过滤（±3 秒视为同一画面）；
    3) 评分改为 语义 0.62 / 时间接近 0.38，forward_radius 收到 45 秒，逼它顺剧情往前走。
"""

from __future__ import annotations

import pathlib

P = pathlib.Path(__file__).resolve().parents[1] / 'pipeline/runner.py'
text = P.read_text(encoding="utf-8")

if "开头太长已修" in text:
    print("已改过")
    raise SystemExit(0)

# ① 开头长度
old_hook = '''            hook_len = opening_until_intro_end(
                transcript, str(first.get("path")),
                min_seconds=12.0, max_seconds=float(config.get("openingMaxSeconds") or 60.0),
            )'''
new_hook = '''            # 开头太长已修：只取最突出的 4–8 秒，不再整段 60 秒
            hook_len = opening_until_intro_end(
                transcript, str(first.get("path")),
                min_seconds=4.0, max_seconds=float(config.get("openingMaxSeconds") or 8.0),
            )'''
if old_hook not in text:
    raise SystemExit("找不到 hook_len")
text = text.replace(old_hook, new_hook, 1)

# ② 评分权重 + 半径
old_score = '''    back_radius = 2.0
    forward_radius = max(60.0, min(120.0, total_source * 0.08))'''
new_score = '''    back_radius = 2.0
    # 递进优先：半径从 60–120 秒收到 45 秒内，避免语义一相似就跳到别处
    forward_radius = max(25.0, min(45.0, total_source * 0.04))'''
if old_score not in text:
    raise SystemExit("找不到半径")
text = text.replace(old_score, new_score, 1)

old_weight = '''            score = 0.82 * relevance + 0.18 * closeness'''
new_weight = '''            score = 0.62 * relevance + 0.38 * closeness'''
if old_weight not in text:
    raise SystemExit("找不到权重")
text = text.replace(old_weight, new_weight, 1)

# ③ 硬过滤已用画面（±3 秒）
old_loop = '''    avoid = avoid_starts or set()
    best: dict | None = None
    for segment in candidates:'''
new_loop = '''    avoid = avoid_starts or set()
    # 硬过滤：±3 秒内已有用过的画面 → 视为重复，直接跳过（没有候选时才放宽）
    if avoid:
        fresh = [
            segment for segment in candidates
            if all(abs(float(segment["abs_start"]) - float(used)) >= 3.0 for used in avoid)
        ]
        if len(fresh) >= 3:
            candidates = fresh
    best: dict | None = None
    for segment in candidates:'''
if old_loop not in text:
    raise SystemExit("找不到候选循环")
text = text.replace(old_loop, new_loop, 1)

# ④ 记录已用起点（三处 prev_abs 赋值处都补）
for old_prev, new_prev in (
    ('        prev_abs = target["segment"]["abs_start"]\n        prev_segment = target["segment"]',
     '        prev_abs = target["segment"]["abs_start"]\n        avoid_starts.add(float(target["segment"]["abs_start"]))\n        prev_segment = target["segment"]'),
    ('            prev_abs = float(segment["abs_start"])\n            prev_segment = segment',
     '            prev_abs = float(segment["abs_start"])\n            avoid_starts.add(float(segment["abs_start"]))\n            prev_segment = segment'),
    ('        prev_abs = target["segment"]["abs_start"]\n        prev_segment = target["segment"]',
     '        prev_abs = target["segment"]["abs_start"]\n        avoid_starts.add(float(target["segment"]["abs_start"]))\n        prev_segment = target["segment"]'),
):
    if old_prev in text:
        text = text.replace(old_prev, new_prev, 1)

P.write_text(text, encoding="utf-8")
print("已修：开头 4–8s、去重硬过滤、递进权重")
