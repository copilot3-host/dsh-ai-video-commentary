"""称呼规范：不写「他/她」，主角用「女人/男人」，配角用身份（女儿/男朋友/前夫…）。

改动三处：
    1) story_graph.render_background_block：追加「称呼表」——把人物映射成 主角→女人/男人、
       配角→身份词（优先 identity，其次 role）；
    2) script_spec.build_prompt：新增称呼硬规则 + 反例，并把称呼表贴进 prompt；
    3) script_spec.check_script：新增 R17 称呼检查（他/她 上限 3 次、不许以他/她起句）。
"""

from __future__ import annotations

import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]

# ── 1) 称呼表 ─────────────────────────────────────────────────────────────
SG = ROOT / "pipeline" / "story_graph.py"
sg = SG.read_text(encoding="utf-8")

if "称呼表" in sg:
    print("story_graph 已有称呼表")
else:
    old = '''    beats = [beat for beat in (story.get("beats") or []) if int(beat.get("importance") or 0) >= 4]
    if beats:
        lines.append(f"- 可用于钩子的最强拍：{beats[0].get('what')}（@{beats[0].get('id')}）")
    return "\\n".join(lines[:limit + 6])'''
    new = '''    beats = [beat for beat in (story.get("beats") or []) if int(beat.get("importance") or 0) >= 4]
    if beats:
        lines.append(f"- 可用于钩子的最强拍：{beats[0].get('what')}（@{beats[0].get('id')}）")

    # 称呼表：主角 → 女人/男人；配角 → 身份词（优先 identity，其次 role）
    address: list[str] = []
    for item in characters[:limit]:
        if str(item.get("role") or "") in ("女主", "男主"):
            word = "女人" if str(item.get("role")) == "女主" else "男人"
            address.append(f"{item.get('name')}=**{word}**（主角，全文都用这个称呼）")
            continue
        label = str(item.get("identity") or "").strip() or str(item.get("role") or "").strip() or "配角"
        label = label.replace("的", "").strip()[:6] or "配角"
        address.append(f"{item.get('name')}={label}")
    if address:
        lines.append("- **称呼表（写作时按下表叫，禁止用「他/她」指代）**：" + "；".join(address[:8]))
    return "\\n".join(lines[:limit + 8])'''
    if old not in sg:
        raise SystemExit("找不到背景块结尾")
    sg = sg.replace(old, new, 1)
    SG.write_text(sg, encoding="utf-8")
    print("story_graph：已加称呼表")

# ── 2) prompt 称呼规则 ───────────────────────────────────────────────────
SP = ROOT / "pipeline" / "script_spec.py"
sp = SP.read_text(encoding="utf-8")

if "称呼规范" in sp:
    print("prompt 已有称呼规范")
else:
    anchor = '        "## 反流水账红线（违反任一条即不合格）",'
    if anchor not in sp:
        raise SystemExit("找不到红线段")
    block = '''        "## 称呼规范（短剧解说必须这样做，否则听起来像在读小说）",
        "1) **不许用「他/她」指代主要人物**：主角女→「女人」，主角男→「男人」（按称呼表）。",
        "2) **配角一律用身份词**：女儿、儿子、前夫、男朋友、女朋友、婆婆、婆婆的妹妹、老板、助理…",
        "   表里给了身份就用表里的，不要用名字，更不要用「他/她」。",
        "3) 「他/她」全文合计 ≤3 次，且**不许出现在句子开头**。",
        "4) 一句话里出现两个人时，用「女人」和「前夫」这种对照写法，不要写「她和他」。",
        "",
        "❌ 他把她堵在摊前，她却一点不慌。",
        "✅ 前夫把女人堵在猪肉摊前，女人一点不慌。",
        "❌ 她抱着女儿，他对她说这孩子不是你的。",
        "✅ 女人抱着女儿，男人只说了一句：这孩子不是你的。",
        "",
'''
    sp = sp.replace(anchor, block + anchor, 1)
    SP.write_text(sp, encoding="utf-8")
    print("prompt：已加称呼规范与正反例")

# ── 3) R17 称呼检查 ─────────────────────────────────────────────────────
sp = SP.read_text(encoding="utf-8")
if "R17 称呼" not in sp:
    old_tail = '''    return issues


'''
    if old_tail not in sp:
        raise SystemExit("找不到 check_recap_quality 结尾")
    add = '''    # R17：他/她 使用过度
    pronouns = body.count("他") + body.count("她")
    limit_pronoun = max(1, int(len(clean) / 120))     # 约每 120 字最多 1 次
    if pronouns > limit_pronoun:
        issues.append(("R17 称呼", f"「他/她」出现 {pronouns} 次（{len(clean)} 字，允许 {limit_pronoun} 次）"))
    head_pronoun = [s for s in sentences if s.strip().startswith(("他", "她"))]
    if head_pronoun:
        issues.append(("R17 称呼", f"{len(head_pronoun)} 句以「他/她」开头，应改成身份词：{head_pronoun[0][:14]}"))

    return issues


'''
    sp = sp.replace(old_tail, add, 1)
    SP.write_text(sp, encoding="utf-8")
    print("check：已加 R17 称呼检查")
else:
    print("check 已有 R17")
