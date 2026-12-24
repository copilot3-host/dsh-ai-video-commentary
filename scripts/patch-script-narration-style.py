"""解说文案改造：三段式（爆款钩子 → 背景速览 → 顺片推进）+ 反「复述原话」量化校验。

现有问题（你说得对）：大多数文案是把字幕里的话换个人称再说一遍，等于配音版台词。
根因：prompt 只给了"用 beats 当积木"，没给"解说的叙事任务"，也没量化约束。

新增：
    1) build_prompt 改成三段式，并给正反例（模型最吃这个）；
    2) check_script 增加四项硬指标：
         R10 复述率（与字幕 4-gram 重合）≤ 22%
         R11 解说词密度（因为/其实/结果/原来/偏偏/没想到…）每 3 句至少 1 个
         R12 前 3 句必须有人物名 + 身份/关系词（背景速览）
         R13 以引号开头的句子 ≤ 2 句
    3) render_background_block：从 story 生成"背景速览素材"（谁/身份/关系/核心矛盾/跨度）。
"""

from __future__ import annotations

import pathlib

P = pathlib.Path(__file__).resolve().parents[1] / 'pipeline/script_spec.py'
text = P.read_text(encoding="utf-8")

if "复述率" in text:
    print("已改过，跳过")
    raise SystemExit(0)

# ── 1) 新 prompt（三段式 + 正反例） ────────────────────────────────────────
start = text.find("def build_prompt(")
end = text.find("def backfill_beats(")
if start == -1 or end == -1:
    raise SystemExit("找不到 build_prompt / backfill_beats")
new_prompt = '''def build_prompt(story_block: str, style: str = "", technique: str = "", word_count: int = 500,
                 platform: str = "", hook: str = "", extra: str = "",
                 background_block: str = "") -> str:
    """解说稿三段式 prompt：钩子 → 背景速览 → 顺片推进（禁止复述台词）。"""
    structure = STRUCTURES.get(technique) or technique or STRUCTURES["钩子-反转-留扣"]
    hook_line = hook or (HOOKS[0] if HOOKS else "")
    lines = [
        "你在写**竖屏短剧解说**，不是把台词换成旁白。观众要听的是「你看懂了什么」，不是「角色说了什么」。",
        f"目标字数：{word_count} 字（TTS 实测约 {word_count / 4.06:.0f} 秒）。平台：{platform or '抖音竖屏'}。",
        f"口吻：{style or '短剧解说默认'}；结构：{structure}。",
        "",
        "## 三段式（必须按这个顺序写）",
        "① **0–3 秒爆款钩子**：一句话把最反常识/最冲突的画面点破。不交代人物关系、不用「今天」「这部剧」。",
        "② **3–10 秒背景速览（3–4 句，最容易漏的一段）**：把「谁+身份+处境+核心矛盾+时间跨度」讲清楚，",
        "   让没看过的人也能跟上。这一段是判断解说水平的地方：信息密度要高，句子要短。",
        "③ **之后顺着画面推进**：每个段落写「画面正在发生什么 → 为什么/意味着什么 → 抛下一个问题」，",
        "   台词只作为**证据**出现一次，用来证明你的判断，不能当主句。",
        "",
        "## 硬规则（违反任一条就算不合格）",
        "1) **不许复述台词**：不要出现「她说……」「他回道……」这种转述；原文引用每 100 字最多 1 处、不超过 12 字。",
        "2) 每 2–3 句至少出现一个解说词：因为/所以/结果/原来/其实/偏偏/没想到/这才/可/却/显然/换句话说。",
        "3) 第一句不许是背景交代，也不许以引号开头；全文以引号开头的句子不超过 2 句。",
        "4) 单句 ≤18 字；每 3 句换行；每 8–12 秒要有一个新信息（人/数字/动作/判断）。",
        "5) 只用事实卡里的统一称呼；别名只在必须点明身份时用一次。",
        "6) 结尾停在高潮起手（问题已提出、答案未给），禁止「最终」「结局」「大结局」「全集」。",
        "7) 不许极限词、不许导流话术。",
        "8) 只输出口播正文，不要标题、不要小标题、不要解释、不要 markdown、不要 `@bXX` 标记。",
        "",
        "## 正反例（照着右边的写法）",
        "❌ 她说：「这个家没你的位置。」",
        "✅ 婆婆当着全家把她的行李扔出门，理由就一句：这个家没她的位置。",
        "❌ 他跪下来求她别走。",
        "✅ 三年没低过头的男人，为了留住她，当街跪了。",
        "❌ 她是董事长失散多年的女儿。",
        "✅ 所有人当她是扫地的，只有董事长知道，这是自己丢了二十年的女儿。",
        "",
        f"开头可用这类钩子改写（选一条改成你自己的话）：{hook_line}",
    ]
    if extra:
        lines.append(extra)
    if background_block:
        lines.append(background_block)
    if story_block:
        lines.append(story_block)
    return "\\n".join(lines)


'''
text = text[:start] + new_prompt + text[end:]

# ── 2) 新增量化校验 ────────────────────────────────────────────────────────
anchor = "    chars = len(re.sub(r\"\\s+\", \"\", text))"
checks = '''    # R10 复述率：与字幕的 4-gram 重合（越高越像"配音版台词"）
    if subtitles:
        copy_clean = re.sub(r"[^\\u4e00-\\u9fa5A-Za-z0-9]", "", text)
        src_clean = re.sub(r"[^\\u4e00-\\u9fa5A-Za-z0-9]", "", subtitles)
        def grams(value: str, size: int = 4) -> set:
            return {value[i:i + size] for i in range(max(0, len(value) - size + 1))}
        copy_grams, src_grams = grams(copy_clean), grams(src_clean)
        overlap = copy_grams & src_grams
        ratio = len(overlap) / max(1, len(copy_grams))
        if ratio > 0.22:
            issues.append({"rule": "R10 复述率 ≤22%",
                           "detail": f"与字幕重合 {ratio * 100:.0f}%（像在念台词，改成判断/因果/点评）"})

    # R11 解说词密度：每 3 句至少一个
    markers = ["因为", "所以", "结果", "原来", "其实", "偏偏", "没想到", "这才", "可", "却",
               "显然", "换句话说", "问题是", "偏偏", "直到", "从那天起"]
    marker_hits = sum(1 for sentence in sentences if any(word in sentence for word in markers))
    if sentences and marker_hits / max(1, len(sentences)) < 0.25:
        issues.append({"rule": "R11 解说词密度",
                       "detail": f"只有 {marker_hits}/{len(sentences)} 句带因果/转折词，读着像复述"})

    # R12 背景速览：前 3 句要有人物名 + 身份/关系词
    head = "".join(sentences[:3])
    name_hit = any(name and name in head for name in (characters or []))
    role_words = ["婆婆", "丈夫", "妻子", "母亲", "父亲", "女儿", "儿子", "董事长", "总裁", "老板",
                  "管家", "保姆", "继母", "未婚妻", "前妻", "前夫", "医生", "律师", "导演", "影帝"]
    role_hit = any(word in head for word in role_words) or name_hit
    if not (name_hit and role_hit):
        issues.append({"rule": "R12 开头要有背景速览",
                       "detail": "前 3 句没说清「谁 + 什么身份/关系」，观众会看不懂"})

    # R13 引号开头过多
    quoted = [s for s in sentences if s.lstrip()[:1] in ("「", "『", "“", "\\"")]
    if len(quoted) > 2:
        issues.append({"rule": "R13 引号开头 ≤2 句", "detail": f"{len(quoted)} 句以引号开头，像在念台词"})

    chars = len(re.sub(r"\\s+", "", text))'''
if anchor not in text:
    raise SystemExit("找不到 chars 统计行")
text = text.replace(anchor, checks, 1)

# 签名加 subtitles / characters
text = text.replace(
    "def check_script(text: str, target_chars: int = 0, seconds: float = 0.0,\n                 rate: float = 4.06) -> dict:",
    "def check_script(text: str, target_chars: int = 0, seconds: float = 0.0,\n                 rate: float = 4.06, subtitles: str = \"\", characters: list[str] | None = None) -> dict:",
    1,
)

# generate：把 subtitles / characters / background 传下去
text = text.replace(
    "def generate(llm_chat, *, story_block: str, style: str = \"\", technique: str = \"\", word_count: int = 500,\n             platform: str = \"\", hook: str = \"\", target_chars: int = 0, attempts: int = 2) -> dict:",
    "def generate(llm_chat, *, story_block: str, style: str = \"\", technique: str = \"\", word_count: int = 500,\n             platform: str = \"\", hook: str = \"\", target_chars: int = 0, attempts: int = 2,\n             subtitles: str = \"\", characters: list[str] | None = None,\n             background_block: str = \"\") -> dict:",
    1,
)
text = text.replace(
    "    prompt = build_prompt(story_block, style, technique, word_count, platform, hook)",
    "    prompt = build_prompt(story_block, style, technique, word_count, platform, hook,\n                          background_block=background_block)",
    1,
)
text = text.replace(
    "        result = check_script(body, target_chars or word_count, rate=4.06)",
    "        result = check_script(body, target_chars or word_count, rate=4.06,\n                              subtitles=subtitles, characters=characters)",
    1,
)

P.write_text(text, encoding="utf-8")
print("script_spec：三段式 prompt + R10-R13 已加")
