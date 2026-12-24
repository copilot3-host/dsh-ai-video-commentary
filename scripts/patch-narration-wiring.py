"""R12 逻辑修正 + 把 subtitles/characters/背景块接进 stage_copy。

R12 原写法 `not (name_hit and role_hit)` 且 role_hit 含 name_hit，等价于"必须有人名"，
太严；改为「有人名 或 有关系/身份词」即算有背景速览。
"""

from __future__ import annotations

import pathlib

SS = pathlib.Path(__file__).resolve().parents[1] / 'pipeline/script_spec.py'
text = SS.read_text(encoding="utf-8")

old = '''    name_hit = any(name and name in head for name in (characters or []))
    role_words = ["婆婆", "丈夫", "妻子", "母亲", "父亲", "女儿", "儿子", "董事长", "总裁", "老板",
                  "管家", "保姆", "继母", "未婚妻", "前妻", "前夫", "医生", "律师", "导演", "影帝"]
    role_hit = any(word in head for word in role_words) or name_hit
    if not (name_hit and role_hit):
        issues.append({"rule": "R12 开头要有背景速览",
                       "detail": "前 3 句没说清「谁 + 什么身份/关系」，观众会看不懂"})'''
new = '''    name_hit = any(name and name in head for name in (characters or []))
    role_words = ["婆婆", "丈夫", "妻子", "母亲", "父亲", "女儿", "儿子", "董事长", "总裁", "老板",
                  "管家", "保姆", "继母", "未婚妻", "前妻", "前夫", "医生", "律师", "导演", "影帝"]
    role_hit = any(word in head for word in role_words)
    if not (name_hit or role_hit):
        issues.append({"rule": "R12 开头要有背景速览",
                       "detail": "前 3 句里既没有人名，也没有身份/关系词，观众会看不懂"})'''
if old not in text:
    raise SystemExit("R12 段未命中")
SS.write_text(text.replace(old, new, 1), encoding="utf-8")
print("R12 已放宽为「人名 或 身份词」")

# ── story_graph：背景速览素材 ──────────────────────────────────────────────
SG = pathlib.Path(__file__).resolve().parents[1] / 'pipeline/story_graph.py'
gt = SG.read_text(encoding="utf-8")
if "def render_background_block(" in gt:
    print("story_graph 已有背景块")
else:
    helper = '''

def render_background_block(story: dict, limit: int = 10) -> str:
    """给"背景速览"那 3–4 句准备的素材：主角、身份、关系、核心矛盾、集数跨度。"""
    if not story:
        return ""
    drama = story.get("drama") or {}
    genre = drama.get("genre") or {}
    characters = story.get("characters") or []
    by_id = {item.get("id"): item for item in characters}
    leaders = [item for item in characters if str(item.get("role") or "") in ("女主", "男主")]
    others = [item for item in characters if item not in leaders]

    lines = ["", "## 背景速览素材（写第②段时只能从这里取，3–4 句讲完）"]
    if leaders:
        for item in leaders[:2]:
            piece = f"- 主角：{item.get('name')}（{item.get('role')}）"
            if item.get("identity"):
                piece += f"，{item['identity']}"
            lines.append(piece)
    if others:
        names = "、".join(f"{item.get('name')}（{item.get('role') or '配角'}）" for item in others[:4])
        lines.append(f"- 其他关键人物：{names}")
    relations = story.get("relations") or []
    if relations:
        pairs = []
        for item in relations[:5]:
            left = (by_id.get(item.get("a")) or {}).get("name", item.get("a"))
            right = (by_id.get(item.get("b")) or {}).get("name", item.get("b"))
            pairs.append(f"{left}—{right}（{item.get('type')}）")
        lines.append("- 核心关系：" + "；".join(pairs))
    if genre.get("primary"):
        lines.append(f"- 类型：{genre.get('primary')}" + (f"／{genre['secondary']}" if genre.get("secondary") else ""))
    if drama.get("available_episodes"):
        lines.append(f"- 覆盖集数：前 {drama['available_episodes']} 集")
    beats = [beat for beat in (story.get("beats") or []) if int(beat.get("importance") or 0) >= 4]
    if beats:
        lines.append(f"- 可用于钩子的最强拍：{beats[0].get('what')}（@{beats[0].get('id')}）")
    return "\\n".join(lines[:limit + 6])

'''
    SG.write_text(gt.replace("def render_beat_block(", helper + "def render_beat_block(", 1), encoding="utf-8")
    print("story_graph 已加 render_background_block")

# ── review_flow.stage_copy：传参 ──────────────────────────────────────────
RF = pathlib.Path(__file__).resolve().parents[1] / 'pipeline/review_flow.py'
rf = RF.read_text(encoding="utf-8")
if "background_block=" in rf:
    print("stage_copy 已传参")
else:
    rf = rf.replace(
        '''    story_block = ""
    if story:
        import story_graph  # noqa: PLC0415

        story_block = story_graph.render_beat_block(story, limit=28)''',
        '''    story_block = ""
    background_block = ""
    if story:
        import story_graph  # noqa: PLC0415

        story_block = story_graph.render_beat_block(story, limit=28)
        background_block = story_graph.render_background_block(story)''',
        1,
    )
    rf = rf.replace(
        '''                story_block=story_block + (f"\\n\\n口吻要求：{label}" if label else ""),''',
        '''                story_block=story_block + (f"\\n\\n口吻要求：{label}" if label else ""),
                background_block=background_block,
                subtitles=subtitles,
                characters=[str(item.get("name")) for item in (story.get("characters") or [])],''',
        1,
    )
    RF.write_text(rf, encoding="utf-8")
    print("stage_copy 已传 subtitles/characters/背景块")

SS2 = SS.read_text(encoding="utf-8")
print("done")
