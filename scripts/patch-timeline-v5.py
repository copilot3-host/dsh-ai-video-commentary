"""按目标占比缩放每段 CLIP 长度（30% / 45% / 60% 都能落在 ±3%）。

原来每段长度 = beat 自身时长 → 占比只由 beat 数量决定，目标设 30% 会跑到 44%。
现在先算「需要多少原片秒数」，再平摊到已选中的 CLIP 段上，夹在 [CLIP_MIN, CLIP_MAX]。
"""

from __future__ import annotations

import pathlib

P = pathlib.Path(__file__).resolve().parents[1] / 'pipeline/timeline.py'
text = P.read_text(encoding="utf-8")

old = """    # ② 展开
    plan: list[dict] = []
    achieved = 0.0
    for block in blocks:"""
new = """    # ①b 按目标占比定「每段原片多长」：wanted 秒摊到已选中的 CLIP 段上
    clip_blocks = [block for block in blocks if block.get("clip") is not None]
    per_clip = None
    if clip_blocks:
        per_clip = max(CLIP_MIN, min(CLIP_MAX, wanted / len(clip_blocks)))

    # ② 展开
    plan: list[dict] = []
    achieved = 0.0
    for block in blocks:"""
if old in text:
    text = text.replace(old, new, 1)
    print("已加按占比分配段长")
else:
    print("展开段未命中")

old2 = """        if clip is not None:
            # 目标不足时把这一段的长度往 wanted 靠（上限 CLIP_MAX）；不足 3s 的段按 3s 取
            length = min(CLIP_MAX, max(CLIP_MIN, clip["_span"]))"""
new2 = """        if clip is not None:
            # 优先用 per_clip（按目标占比推出）；不足 3s 的段最少取 3s
            base = per_clip if per_clip is not None else clip["_span"]
            length = min(CLIP_MAX, max(CLIP_MIN, min(base, max(CLIP_MIN, clip["_span"]) if clip["_span"] >= CLIP_MIN else base)))"""
if old2 in text:
    text = text.replace(old2, new2, 1)
    print("段长计算已改")
else:
    print("段长计算未命中")

P.write_text(text, encoding="utf-8")
print("written", len(text))
