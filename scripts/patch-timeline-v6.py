"""占比精修：段太多就抽稀、段太短就放宽源窗口上限，让 30/45/60% 都贴住目标。"""

from __future__ import annotations

import pathlib

P = pathlib.Path(__file__).resolve().parents[1] / 'pipeline/timeline.py'
text = P.read_text(encoding="utf-8")

# 1) 段太多（per_clip 会撞 3s 下限）→ 抽稀 CLIP 分配
old = """    # ①b 按目标占比定「每段原片多长」：wanted 秒摊到已选中的 CLIP 段上
    clip_blocks = [block for block in blocks if block.get("clip") is not None]
    per_clip = None
    if clip_blocks:
        per_clip = max(CLIP_MIN, min(CLIP_MAX, wanted / len(clip_blocks)))"""
new = """    # ①b 按目标占比定段长；段太多会撞 3 秒下限 → 抽稀，保证占比贴住目标
    clip_blocks = [block for block in blocks if block.get("clip") is not None]
    if clip_blocks and wanted > 0:
        while clip_blocks and wanted / len(clip_blocks) < CLIP_MIN and len(clip_blocks) > 1:
            # 每隔一段取消一个 CLIP（保留首尾：开头钩子和结尾停点）
            for block in clip_blocks[1:-1:2]:
                block["clip"] = None
            clip_blocks = [block for block in blocks if block.get("clip") is not None]
            break
    per_clip = None
    if clip_blocks:
        per_clip = max(CLIP_MIN, min(CLIP_MAX, wanted / len(clip_blocks)))"""
if old in text:
    text = text.replace(old, new, 1)
    print("已加抽稀")
else:
    print("抽稀未命中")

# 2) 段长：允许源窗口放宽到 1.5 倍（同一场多取 1–2 秒），上限 CLIP_MAX
old2 = """            base = per_clip if per_clip is not None else clip["_span"]
            length = min(CLIP_MAX, max(CLIP_MIN, min(base, max(CLIP_MIN, clip["_span"]) if clip["_span"] >= CLIP_MIN else base)))"""
new2 = """            base = per_clip if per_clip is not None else clip["_span"]
            stretch = min(CLIP_MAX, max(CLIP_MIN, clip["_span"] * 1.5, base))
            length = min(stretch, max(CLIP_MIN, base))"""
if old2 in text:
    text = text.replace(old2, new2, 1)
    print("段长上限已放宽")
else:
    print("段长未命中")

P.write_text(text, encoding="utf-8")
print("written", len(text))
