#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""短剧爆款解说（drama_viral）风格引擎。

本模块是「训练目标」的唯一代码化载体：参考片《#短剧推荐 #年代短剧 #逆袭》
（抖音 7689914629292334713，2 分 16 秒，旁白 837 字）被逐句转写后量化成
REFERENCE_PROFILE，下面所有规则、阈值、评分都对准它。

分工：
  · DRAMA_VIRAL_PROFILE —— 写作规格（注入 prompt）
  · REFERENCE_PROFILE   —— 量化基准（评分与参数推导）
  · build_drama_script_prompt() —— 8 段式结构化文案 prompt
  · score_script()      —— 生成结果 vs 参考片的偏差评分（训练闭环）
  · should_insert_original() —— 原声「爆点驱动」穿插决策

不改动 runner.py 里原有的 12 种写作手法，本模块只服务 writingStyle="drama_viral"。
"""

from __future__ import annotations

import re

# ═══════════════════════════════════════════════════════════════════════════
# 一、参考片量化基准（2026-11-05 用 faster-whisper medium 转写后实测）
# ═══════════════════════════════════════════════════════════════════════════

REFERENCE_PROFILE = {
    "source": "douyin 7689914629292334713",
    "duration": 136.3,            # 全片时长（秒）
    "narration_seconds": 119.6,   # 旁白覆盖时长
    "narration_chars": 837,       # 旁白总字数
    "narration_cps": 7.00,        # 旁白语速（字/秒）—— 明显快于常规 4.6
    "avg_line_chars": 12.7,       # 旁白句均长
    "short_line_ratio": 0.80,     # ≤15 字的句子占比
    "original_ratio": 0.200,      # 原声占总时长（用户要求多穿插原片，11.3% → 20%）
    "original_count": 4,          # 原声段数
    "original_avg_seconds": 3.8,  # 原声段均时长
    "hook_seconds": 7.8,          # 开场钩子（第一段旁白）时长
    "beats": ["hook", "rule", "history", "twist", "rebirth", "plan", "payoff", "closing"],
    "signal_words": {
        "可": 6, "而": 3, "于是": 2, "就在": 2, "下一秒": 2, "竟然": 2,
        "瞬间": 2, "如果": 2, "原来": 1, "没想到": 1, "此时": 1,
        "因为": 1, "却": 1, "只好": 1, "既然": 1,
    },
}

# 目标语速：参考片实测 7.00 字/秒。
# 2026-11-06 实测修正：首版设 tempo=1.18，成片实测 8.45 字/秒，比参考片快 21%。
# 原因不是 TTS 慢——短句逐行合成本身就把每句首尾静音裁掉了，单位字数耗时比长句少，
# 再叠 1.18 倍 atempo 就过头。改成不做后期变速（1.0），实测落在 7.16 字/秒，与参考片一致。
# 想要更快，自己把 config.narrationTempo 调到 1.05–1.10。
DRAMA_RATE = "+10%"
DRAMA_TEMPO = 1.0
# 有效语速（含句间停顿）：纯说话约 7.5 字/秒，但每句末尾还有「自然尾音 + 0.35s 静音」，
# 折算到「字数 ÷ 成片旁白时长」实测 5.15 字/秒（702 字 → 136.3s 旁白）。
# 目标字数必须按这个口径算，否则成片会被顶长。
DRAMA_EFFECTIVE_CPS = 5.15
# 实测口径：5699 字 → 旁白 1102.5 秒 = 5.17 字/秒（tempo 1.0、每句尾 0.35s 停顿、句均 11 字）。
# 短句越多、停顿占比越高；用「成片秒数」当分母会低估 17%（踩过）。

# 长剧档的原声占比：参考片 11.3% 是 2 分钟爆款的节奏；
# 20 分钟长解说如果也插 11%，总时长会顶到 20.8 分钟。压到 6%
# （≈17 段原声），既保留原声爆点，又不牺牲解说剧情。
DRAMA_FULL_ORIGINAL_RATIO = 0.18
DRAMA_MAX_FILM_SECONDS = 1200.0     # 成片目标上限：20 分钟（长剧全解说档）；短素材另有 155s 档
DRAMA_NARRATION_SHARE = 0.88        # 旁白占成片时长比例

# ── 长剧全解说档 ───────────────────────────────────────────────────────────
# 素材是多集短剧（合计 >7 分钟）时，不能再按「2 分钟爆款」压成摘要：
# 观众要能看懂整部剧的剧情走向，所以成片按「源片时长 × 0.88、上限 20 分钟」铺开，
# 文案按集顺序一段一段讲完，而不是先给结论再补几句背景。
DRAMA_FULL_STORY_SOURCE = 420.0     # 源片超过这个秒数 = 多集剧，走全覆盖档
DRAMA_FULL_COVERAGE = 0.88          # 成片时长 / 源片总时长（仅用于上限估算）
# 时长由剧情决定，不按 20 分钟硬凑：解说秒数 ≈ 源片 × 0.62。
# 22.9 分钟的剧自然落在 14–15 分钟；短一点的剧自然就 5–8 分钟。
DRAMA_FULL_COMPRESSION = 0.62
DRAMA_FULL_MAX_NARRATION = 1100.0   # 旁白上限（成片约 19.5 分钟，20 分钟以内）
DRAMA_FULL_CHAPTER_SECONDS = 190.0  # 每章对应的源片跨度（约 3 分钟剧情 → 约 900 字解说）
DRAMA_FULL_MIN_RATIO = 0.55         # 单章实际产出不足目标的这个比例 → 二分重写，避免漏剧情
DRAMA_FULL_MAX_CHAPTERS = 24        # 防止极长素材切出过多请求
DRAMA_FULL_OVERSHOOT = 1.10         # 模型普遍写超 10–20%，下单时先压回来
# 旁白上限对应的字数（超过就按章等比压，保证成片 20 分钟以内）
DRAMA_FULL_CHAR_CAP = int(DRAMA_FULL_MAX_NARRATION * DRAMA_EFFECTIVE_CPS)
# 句间停顿（秒）。短剧文案句均 11 字，句尾没有留白会连成「话赶话」；
# 0.35s 是「能听出呼吸、但不拖沓」的位置。想更从容给到 0.5。
DRAMA_LINE_PAUSE = 0.35

# ═══════════════════════════════════════════════════════════════════════════
# 二、写作规格（注入 prompt）
# ═══════════════════════════════════════════════════════════════════════════

# 8 段式结构：定义、占比、写法硬约束
BEATS = [
    {
        "id": "hook",
        "name": "倒叙钩子",
        "share": 0.08,
        "how": (
            "从全片最反常的一个具体动作或结果切入，越具体越好（必须是这部剧里真实发生的动作，"
            "不要拿别的剧的桥段来凑）。"
            "不交代前因、不介绍人物、不写「大家好」，让观众第一秒就想知道「他为什么要这么做」。"
            "整段只写 2–4 句，第一句就不许出现背景说明。"
        ),
    },
    {
        "id": "rule",
        "name": "规则交代",
        "share": 0.10,
        "how": (
            "用最少的字把这个故事的规矩讲明白：赌约、家规、婚约、分家条件、谁欠谁。"
            "必须落到一个可比较的输赢标准上（谁先违约谁赔、谁先低头谁出局）。"
        ),
    },
    {
        "id": "history",
        "name": "被压迫史",
        "share": 0.18,
        "how": (
            "用一连串具体账目证明主角一直在被占便宜：每一笔都要有数字和实物"
            "（多少钱、什么东西、多少年），数字只能来自素材里真实出现的，不许自己编。"
            "句式用短句排比，一句一件事，不要概括成「他一直被欺负」。"
            "最后一句要落到主角当前的绝境（走投无路、被赶出门、签了字）。"
        ),
    },
    {
        "id": "twist",
        "name": "真相揭露",
        "share": 0.12,
        "how": (
            "让主角听到/看到他从不知道的真相，把前面所有「他运气差」重新解释成「他被做了局」。"
            "这一段的最后一两句是原声位：把最关键的那句台词留给角色自己说，你不要复述。"
        ),
    },
    {
        "id": "rebirth",
        "name": "至暗与重生",
        "share": 0.12,
        "how": (
            "先给最狠的一击（含冤而死、被赶出门、孩子被夺走），再用一句话完成重生或觉醒，"
            "必须点明「回到哪一天/哪一刻」，让观众知道翻盘有了机会。"
        ),
    },
    {
        "id": "plan",
        "name": "反杀布局",
        "share": 0.18,
        "how": (
            "写主角怎么动手：先示弱、再改规则、主动加码下注（换彩头、押房子、签生死状），"
            "每一步都要让对手觉得占了便宜，其实是主角设的套。这是他「翻身」的全部操作细节。"
        ),
    },
    {
        "id": "payoff",
        "name": "爽点兑现",
        "share": 0.12,
        "how": (
            "对手按照他们的算计等着看笑话，结果主角毫发无伤地过关。"
            "要写对手的表情/动作变化（傻眼、脸白、手抖），这是观众要的那一下爽。"
            "这一段末尾留一个原声位，让主角或对手说那句最解气的话。"
        ),
    },
    {
        "id": "closing",
        "name": "狠话收尾",
        "share": 0.10,
        "how": (
            "用一句狠话、反问或下一个赌约收尾，不要总结、不要升华、不要说「让我们一起期待」。"
            "最后一句尽量是能被原声直接顶上的台词。"
        ),
    },
]

SIGNAL_WORDS = [
    "原来", "可", "可是", "于是", "就在", "就在这时", "下一秒", "结果", "没想到",
    "直到", "此时", "竟然", "居然", "瞬间", "顿时", "却", "只好", "既然", "不料",
    "偏偏", "谁知", "转眼", "与此同时", "回头", "当场", "转眼间",
]

# 体裁（genre）与写作手法（style）是两回事：手法决定结构，体裁决定用什么词、
# 什么场景、什么社会关系来叙述。用户选定后不许模型自行改判。
GENRES = [
    {
        "id": "drama",
        "name": "都市/情感",
        "directive": "围绕婚姻、财产、亲戚算计写；用「房子/存款/协议/离婚」这类都市道具，情绪落在脸面与利益上。",
    },
    {
        "id": "period",
        "name": "年代/家庭",
        "directive": "写七八十年代的厂区、供销社、工分、粮票、知青；用「公分/户口/介绍信」这类年代道具，"
                     "不要出现手机、微信、外卖这类现代词。",
    },
    {
        "id": "ancient",
        "name": "古装/宅斗",
        "directive": "写侯府、嫡庶、退婚、诰命、宗族；用「嫡女/侧室/家法/族老」这类称谓，"
                     "措辞半文半白，不要用现代口语梗和网络词。",
    },
    {
        "id": "suspense",
        "name": "悬疑/犯罪",
        "directive": "围绕线索、证据、动机、误导写；每段留一个疑点，先给反常细节再给解释，别提前点破真凶。",
    },
    {
        "id": "action",
        "name": "动作/冒险",
        "directive": "写目标、危险升级、正面对抗和关键抉择；动词密度高，少铺垫心理，多写「冲/挡/追/最后一秒」。",
    },
    {
        "id": "comedy",
        "name": "喜剧/轻松",
        "directive": "写误会、身份反差、连续翻车；允许夸张比喻，但每个笑点后面必须接一句剧情推进，不能全靠玩梗。",
    },
    {
        "id": "scifi",
        "name": "科幻/玄幻",
        "directive": "先把设定规则一句话说清（能力/代价/限制），再写规则被打破带来的后果；不要含糊其辞。",
    },
    {
        "id": "rural",
        "name": "农村/逆袭",
        "directive": "写地、房、彩礼、兄弟分家、村里口舌；用「宅基地/亩产/彩礼/族里」这类乡土道具，"
                     "语气直白，少书面词。",
    },
]

PUNCH_WORDS = [
    "打脸", "翻盘", "反杀", "跪", "傻眼", "脸都白", "手抖", "喝下", "签字", "画押",
    "离婚", "断绝", "赶出", "夺回", "净身出户", "凭什么", "轮到", "摊牌", "亮出",
    "撕", "摔", "掀", "当众", "一巴掌", "还回来", "算账", "加倍", "一个都别想跑",
]

BANNED_PHRASES = [
    "大家好", "今天给大家", "本期视频", "话不多说", "让我们一起来看",
    "接下来", "综上", "总而言之", "值得深思", "让我们一起",
]

# 独立成句的推进/钩子模板（供 prompt 举例，不作硬性填充）
HOOK_TEMPLATES = [
    "男人{did}，{result}。",
    "{result}，可他{contrast}。",
    "所有人都以为{assume}，只有他知道{truth}。",
    "这一{action}，让他{outcome}。",
]

# 专用 system 人设：抑制「先长篇推理再动笔」。
# 实测 deepseek-flash 在 8 段式 prompt 下会先推理几千 token，把 max_tokens 吃光，
# 导致 finish_reason=length 且 content 为空；这句硬约束把它拉回直接产出。
DRAMA_SYSTEM_PROMPT = (
    "你是抖音短剧解说编剧，直接写词、直接输出 JSON。"
    "不要输出思考过程、不要解释你的思路、不要写任何 JSON 以外的文字。"
)


def profile_for_prompt() -> dict:
    """给 prompt 用的规格摘要（避免把整个模块 dict 塞进提示词）。"""
    return {
        "cps": round(DRAMA_EFFECTIVE_CPS, 2),
        "avg_line": REFERENCE_PROFILE["avg_line_chars"],
        "short_ratio": int(REFERENCE_PROFILE["short_line_ratio"] * 100),
        "original_ratio": int(REFERENCE_PROFILE["original_ratio"] * 100),
        "hook_seconds": REFERENCE_PROFILE["hook_seconds"],
        "beats": BEATS,
        "signals": SIGNAL_WORDS,
        "punches": PUNCH_WORDS,
        "banned": BANNED_PHRASES,
    }


# ═══════════════════════════════════════════════════════════════════════════
# 三、文案 prompt
# ═══════════════════════════════════════════════════════════════════════════

def genre_block(config: dict) -> str:
    """体裁规则：用户选、模型不许改判；没选按都市情感兜底。"""
    wanted = str(config.get("genre") or "drama")
    genre = next((item for item in GENRES if item["id"] == wanted), None)
    if genre is None:
        genre = next((item for item in GENRES if item["name"] == wanted), GENRES[0])
    names = "、".join(item["name"] for item in GENRES)
    return (
        f"【本片体裁】用户选定「{genre['name']}」，**不得自行改判**（可选体裁：{names}）。\n"
        f"体裁写法：{genre['directive']}\n"
        "称呼、道具、场景词都必须贴这个体裁所处的年代与阶层；"
        "出现不属于该体裁的现代网络词（例如古装剧里说「拉黑」「刷单」）算不合格。"
    )


def _beats_for_part(part_index: int, part_total: int) -> list[dict]:
    """把 8 段按累计占比切成 part_total 份，返回本份该写的段（占比重新归一）。

    分块生成时每块只能拿属于自己的段落，否则每块都会把 hook→closing 走一遍，
    成片就变成「三个开头三个结尾」。
    """
    if part_total <= 1:
        return BEATS
    total = sum(beat["share"] for beat in BEATS)
    bounds = [total * k / part_total for k in range(part_total + 1)]
    low, high = bounds[part_index - 1], bounds[part_index]
    picked: list[dict] = []
    cursor = 0.0
    for beat in BEATS:
        middle = cursor + beat["share"] / 2
        if low <= middle < high or (part_index == part_total and middle >= low):
            picked.append(dict(beat))
        cursor += beat["share"]
    if not picked:  # 兜底：至少给一段，避免空计划
        picked = [dict(BEATS[min(len(BEATS) - 1, (part_index - 1) * len(BEATS) // part_total)])]
    span = sum(beat["share"] for beat in picked) or 1.0
    for beat in picked:
        beat["share"] = beat["share"] / span
    return picked


def _beat_plan_block(total_chars: int, part_index: int = 1, part_total: int = 1) -> str:
    beats = _beats_for_part(part_index, part_total)
    lines = []
    for index, beat in enumerate(beats, 1):
        chars = max(20, int(round(total_chars * beat["share"])))
        lines.append(
            f"{index}. 【{beat['name']}】约 {chars} 字\n"
            f"   写法：{beat['how']}"
        )
    return "\n".join(lines)


def build_drama_script_prompt(
    config: dict,
    share_chars: int,
    corpus_text: str,
    *,
    part_index: int = 1,
    part_total: int = 1,
    previous_tail: str = "",
    material_names: list[str] | None = None,
    no_dialogue: bool = False,
    plot_text: str = "",
    learning_text: str = "",
) -> str:
    """8 段式结构化文案 prompt（drama_viral 专用）。

    与旧 prompt 的区别：
      · 先给段落结构 + 每段字数，再要求逐句出词，避免平铺顺叙
      · 句长、推进词、具体细节、爽点密度全部量化
      · 标记 punch 句，供匹配层在原声爆点处穿插
    """
    spec = profile_for_prompt()
    is_first = part_index == 1
    is_last = part_index == part_total
    hot = bool(config.get("hotOpening"))
    guide = str(config.get("contentGuide") or "").strip()

    signals = "、".join(spec["signals"][:18])
    punches = "、".join(spec["punches"][:18])
    banned = "、".join(spec["banned"])

    parts = []
    if part_total > 1:
        names = "、".join(beat["name"] for beat in _beats_for_part(part_index, part_total))
        parts.append(
            f"【分段任务】全片分 {part_total} 段写，你只写第 {part_index} 段，"
            f"本段只包含这几个段落：{names}。不要写其它段落，不要写总结。"
        )
        if not is_first and previous_tail:
            parts.append(
                f"【衔接】上一段结尾是：「{previous_tail}」，从这里往下接着写，不要重复。"
                "第一句不许换话题、不许重新自我介绍人物；必须先交代「为什么从上一步走到这一步」。"
            )
        if is_last:
            parts.append("【收尾】这是最后一段，必须把结局的爽点交代清楚，并在最后一句留狠话或新赌约。")
    parts.append(f"【总字数】本次写 {share_chars} 字左右（±15%），每句 {8}–{22} 字。")
    parts.append(genre_block(config))
    try:
        import writing_styles as _ws  # noqa: PLC0415

        _sb, _si = _ws.build_structure_block(config.get("writingStyle"))
        _tb, _ti = _ws.build_tone_block(config.get("copyStyle"))
        parts.append(_sb)
        parts.append(_tb)
    except Exception:  # noqa: BLE001
        pass
    parts.append(
        "【因果承接·段与段之间】解说不是片段合集，观众要顺着一条因果链看懂。"
        "凡是换场景、换时间、换对手之前，必须用一句把桥搭上，模板三选一："
        "①「可真正的麻烦，不是这场争吵，而是他终于发现线索指向了身边人」；"
        "②「上一秒还在得意，下一秒这份协议就被摔在了桌上」；"
        "③「她以为这件事到此为止，直到那个人推门进来」。"
        "每段至少 1 处这样的桥；没有桥就直接跳，算不合格。"
    )
    parts.append(
        "【画面可配】每句都要配得到画面：一句只讲一件事，别把「人物介绍 + 前因 + 反转 + 悬念」塞进同一句；"
        "纯总结句（「这就是人心」）和纯情绪句（「太狠了」）最多各出现一次，必须落在★原声位的上一句或下一句，"
        "不要连续两句都是没有画面的议论。"
    )
    parts.append(
        "【称呼优先级·最高】人名 > 角色 > 他/她。每个角色**第一次出现必须写「角色+人名」**"
        "（丈夫方承远、妻子许清宁、前男友杜鸣安），让观众一次认清关系；之后优先用**人名**，"
        "需要点明关系时才用角色词；「他/她」只用于同一句里避免重复，不要整段都用代词。"
        "不要用「我」。"
    )
    parts.append(
        "【开头先立关系】第一句就用「角色+人名」把人立住，不要先铺环境、也不要只写名字；"
        "观众第一眼必须知道这个人在这段关系里是谁。"
    )
    parts.append(
        "【主语节奏·最容易翻车的一条】中文流水句靠动作推进，不靠主语堆叠："
        "① 相邻两句不许用同一个主语开头；② 同一个人连续出现时，第二句起**省掉主语**，"
        "直接用动词起句（「搬走了」「当场翻脸」「转头把合同撕了」）；"
        "③ 每 10 句里，同一个名字/角色做句首最多 2 次；"
        "④ 不要写「XX说：…」，台词直接上引号，或写成动作（「一句话把门堵死：『…』」）。"
    )
    parts.append(
        "【称呼禁区】禁止出现「男主/女主/男配/女配/男二/女二/反派/配角」这类剧本术语，"
        "一律写成身份（丈夫/妻子/前男友/助理）或姓名。"
    )
    parts.append(
        "【动作自洽】谁做的必须和关系对得上：妻子的前男友不会被丈夫接回自己家，"
        "也不会是丈夫去给他道歉；主语拿不准就写被动句（「前男友被接回了家」）。"
    )
    parts.append(
        "【钱和归属】房、车、存款归谁只按素材原话写；看不出方向就只写「协议」「房子」，不许写谁净身出户。"
    )
    parts.append(
        "【非剧情段落】素材里如果出现片头口播、下集预告、贴片或中插广告、扫码关注、商品露出、平台水印，"
        "一律不当作本集剧情：不引用、不复述、不写进★原声位；发现整句跳过，别让观众以为那是剧情。"
    )
    parts.append(
        f"【句长·最重要】每句硬上限 20 字，超过就是不合格；"
        f"目标句均 {int(spec['avg_line'])} 字，至少 {spec['short_ratio']}% 的句子不超过 15 字。"
        "一句话只干一件事——把「他先示弱交了底，转头当众把话说死」拆成「他先示弱交了底」+「转头当众把话说死」。"
    )
    parts.append(
        f"【推进词】大量使用这类词推进节奏（参考片用了 30+ 次）：{signals}。"
        "每 3–5 句至少出现一个，但不要句句都用同一个。"
    )
    parts.append(
        "【具体】凡是涉及钱、物件、年份、次数，一律写具体数字"
        "（多少钱、什么东西、多少年），数字只能来自素材里真实出现的，禁止「很多钱」「一直被欺负」这种概括，也禁止编造数字。"
    )
    parts.append(f"【爽点密度】全篇至少 {max(3, int(share_chars / 120))} 处明确打脸/反转/算账，"
                 f"出现这类词的地方要短、要狠：{punches}。")
    punch_low, punch_high = (2, 4) if part_total == 1 else (1, 2)
    parts.append(
        f"【原声位】挑 {punch_low}–{punch_high} 行在句首加 ★：这些位置留给角色原声，你自己不要复述那句台词，"
        "只写一句把观众推到那句话前面的旁白（例如「可他没想到，对方接下来这句话，把一切都解释了」）。"
        "如果★落在最后一句，它的前一句必须先把矛盾推到那句话上，不能把悬念直接交给原声就收尾。"
    )
    parts.append(f"【禁止】不要出现：{banned}；不要写「旁白：」「原声：」标签；不要出现镜头术语。")
    if config.get("autoRoleNames"):
        parts.append(
            "【角色称呼（自动角色名称：开）】为每位有明确身份依据的角色定一个固定且互不重复的统一称谓，"
            "全篇同一角色只用同一称谓，不同角色严禁串名；对身份未知或素材未交代关系的角色保留原称呼，严禁编造姓名或亲属/职业身份。"
        )
    else:
        parts.append(
            "【角色称呼（自动角色名称：关）】保留原片原有姓名与称呼，不额外改名；未在素材中交代的姓名或身份严禁编造。"
        )
    if hot and str(config.get("narrationMode") or "insert").strip().lower() != "full":
        parts.append(
            f"【片头说明】成片开头若有合适原片素材，会由时间线独立插入约 {int(spec['hook_seconds'])} 秒原声高光；"
            "旁白仍按结构独立完整起笔，不要复述片头原声，不许写「大家好」这类开场。"
        )
    else:
        parts.append("【片头说明】成片无额外原片高光片头，直接从第一句旁白进入剧情，不许写「大家好」这类开场。")
    if no_dialogue:
        parts.append("【素材无台词】按画面主题写空镜解说，不许编造对白，不要写「他说/她说」。")
    if config.get("safetyReview"):
        parts.append("【合规】不写血腥、色情、暴恐与违法细节，不写真实人名与品牌。")

    guide_block = ""
    if guide:
        guide_block = (
            "\n【创作依据｜优先级最高】以下是用户给的背景与人物关系，与上面规则冲突时以此为准：\n"
            f"{guide}\n"
        )

    # 剧情卡：写之前先把「谁是谁、谁给了谁什么」钉死，避免模型自己猜
    plot_block_text = ""
    if str(plot_text or "").strip():
        plot_block_text = (
            "\n" + str(plot_text).strip() + "\n"
            "【剧情卡约束】卡上没有的人物、事件、财产方向一律不许写；"
            "卡上标「待定」的身份或关系，只能写「对方」「那位」「那个人」，不许写明。\n"
        )

    if no_dialogue:
        names = "、".join(material_names or []) or "（未提供）"
        corpus_block = f"【素材画面清单】{names}"
    else:
        corpus_block = f"【素材语音转写】（含识别错误，请自行理解剧情后重写，严禁照抄）\n{corpus_text}"

    learning_block_text = ""
    if str(learning_text or "").strip():
        learning_block_text = "\n" + str(learning_text).strip() + "\n"

    return f"""你是抖音短剧解说的头部编剧，专门把免费短剧剪成 2–3 分钟的高完播解说。下面给你素材，请写一版可直接配音的解说词。

【结构】必须按下面这几段推进，一段都不能少，顺序不能乱，每段字数按配额分配：
{_beat_plan_block(share_chars, part_index, part_total)}

【硬规则】
{chr(10).join(parts)}
{plot_block_text}{learning_block_text}{guide_block}
【输出格式｜照做，不要改成 JSON】
第一行写标题，以 # 开头，15–25 字，含冲突或悬念。
之后一行一句解说词，**一句一行**，每行以句号/问号/叹号结尾，不要编号、不要空行、不要解释。
需要留原声的那 1–2 行，在句首加一个 ★（★ 不算字数）。
只输出正文，不要 Markdown 代码块。

{corpus_block}
"""


# ═══════════════════════════════════════════════════════════════════════════
# 三·五、解析：纯文本比 JSON 长数组稳得多
# ═══════════════════════════════════════════════════════════════════════════

_SENTENCE_END = "。！？!?…"
_LINE_PREFIX = re.compile(r"^\s*(?:[-•·*]|\d+[.、)]|[（(]\d+[)）])\s*")


def parse_drama_raw(raw: str) -> tuple[str | None, list[dict] | None]:
    """解析「# 标题 + 一行一句」的纯文本产出。

    模型写 80+ 行 JSON 时经常漏逗号/把多句挤成一行，导致整段解析失败；
    纯文本按行切天然容错，多句粘连时再按句末标点兜底拆开。
    """
    text = str(raw or "").replace("\r\n", "\n").strip()
    if not text:
        return None, None
    text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
    text = re.sub(r"\s*```$", "", text).strip()

    title: str | None = None
    lines: list[dict] = []
    for chunk in text.split("\n"):
        body = chunk.strip()
        if not body:
            continue
        if body.startswith("#") and title is None:
            title = body.lstrip("#").strip(" ：:") or None
            continue
        body = _LINE_PREFIX.sub("", body)
        punch = body.startswith("★") or body.startswith("*")
        if punch:
            body = body.lstrip("★*").strip()
        body = re.sub(r"^(原声|旁白|解说)\s*[:：]\s*", "", body)
        if not body:
            continue
        # 带引号的整句台词不按句号拆，否则会留下「“他要是早放下了」这种半句
        quoted = body[0] in "“\"「『'" and len(body) > 2
        body = body.strip("“”\"'「」『』").strip()
        if not body:
            continue
        # 多句挤在一行：按句末标点拆开，标点跟在前一句
        cursor = 0
        pieces: list[str] = []
        if not quoted:
            for match in re.finditer(rf"[^{_SENTENCE_END}]+[{_SENTENCE_END}]+", body):
                pieces.append(match.group().strip())
                cursor = match.end()
            tail = body[cursor:].strip()
            if tail:
                pieces.append(tail)
        if not pieces:
            pieces = [body]
        for index, piece in enumerate(pieces):
            piece = piece.strip("“”\"'「」『』").strip()
            if not piece:
                continue
            item: dict = {"text": piece}
            if punch and index == 0:
                item["punch"] = True
            lines.append(item)
    return title, (lines or None)


def assign_beats(lines: list[dict], part_index: int = 1, part_total: int = 1) -> list[dict]:
    """按字数配比回填 beat：结构由段落顺序保证，不依赖模型自己打标。

    模型经常把 beat 写成 oppression / dark / ending 这类自由发挥的 id，
    导致「八段是否走全」无法机器校验。这里按本段应有的段位顺序与占比，
    用累计字数切分，结果永远可校验。
    """
    if not lines:
        return lines
    beats = _beats_for_part(part_index, part_total)
    total = sum(len(str(line.get("text") or "")) for line in lines)
    if total <= 0:
        return lines
    bounds: list[float] = []
    cursor = 0.0
    for beat in beats:
        cursor += beat["share"] * total
        bounds.append(cursor)
    result = []
    running = 0
    for line in lines:
        length = len(str(line.get("text") or ""))
        position = 0
        for index, bound in enumerate(bounds):
            if running + length / 2 <= bound:
                position = index
                break
        else:
            position = len(bounds) - 1
        item = dict(line)
        item["beat"] = beats[position]["id"]
        result.append(item)
        running += length
    return result


# ═══════════════════════════════════════════════════════════════════════════
# 四、原声穿插：爆点驱动
# ═══════════════════════════════════════════════════════════════════════════

DRAMA_MIN_GAP_SECONDS = 8.0      # 两段原声之间至少间隔（原 14s，太稀；8s 更贴「多穿插原片」）
DRAMA_BUDGET = REFERENCE_PROFILE["original_ratio"]   # 原声总时长占比上限
DRAMA_ORIGINAL_MIN = 2.5         # 原声段最短
DRAMA_ORIGINAL_MAX = 7.0         # 原声段最长（原 5.5s；放到 7s 让原片能完整演一句）


def is_punch_text(text: str) -> bool:
    """旁白句是否自带爆点（用于原声插入时机）。"""
    body = str(text or "")
    if any(word in body for word in PUNCH_WORDS):
        return True
    return bool(re.search(r"[？?！!]", body))


def should_insert_original(
    *,
    cue_text: str,
    cue_punch: bool,
    shot_index: int,
    remaining_cues: int,
    elapsed: float,
    last_insert_at: float,
    inserted_seconds: float,
    planned_seconds: float,
    insert_every: int,
    budget: float = DRAMA_BUDGET,
) -> bool:
    """drama_viral 的原声插入决策。

    与旧的「每 N 个镜头插一段」不同，这里按爆点密度分配：
      1. 前 2 个镜头、剩余不足 3 条字幕时不插（开场钩子和收尾要干净）
      2. 距上次原声不足 14 秒不插
      3. 原声总时长已超预算 11.3% 不插
      4. 命中爆点句（punch 标记 / 爽点词 / 感叹问句）优先插
      5. 长时间没插（超过 insert_every × 2 个镜头）则兜底插一段，避免长片全解说
    """
    if shot_index < 2 or remaining_cues <= 3:
        return False
    if elapsed - last_insert_at < DRAMA_MIN_GAP_SECONDS:
        return False
    if planned_seconds > 0 and inserted_seconds >= planned_seconds * budget:
        return False
    if cue_punch or is_punch_text(cue_text):
        return True
    # 兜底节奏：连续 insert_every*2 个镜头没插过
    return (shot_index - 1) % max(1, insert_every * 2) == 0


def target_chars_for_drama(source_seconds: float, configured: int = 0) -> int:
    """按「成片时长 → 旁白字数」口径推算目标字数。

    · 用户显式给了 targetChars 就用用户的
    · 多集剧（源片 > 7 分钟）：成片 = 源片 × 0.88，上限 20 分钟 —— 要把整部剧讲完
    · 单条短素材：沿用参考片口径（成片 ≤155s）
    """
    if configured and configured > 0:
        return configured
    source = max(30.0, float(source_seconds or 0))
    if source >= DRAMA_FULL_STORY_SOURCE:
        # 内容驱动：讲多少秒剧情就配多少秒解说，不往 20 分钟上凑
        narration = min(source * DRAMA_FULL_COMPRESSION, DRAMA_FULL_MAX_NARRATION)
        return int(max(300, min(9000, round(narration * DRAMA_EFFECTIVE_CPS))))
    film = min(source, 155.0)
    chars = film * DRAMA_NARRATION_SHARE * DRAMA_EFFECTIVE_CPS
    return int(max(300, min(9000, round(chars))))


def is_full_story(source_seconds: float) -> bool:
    """素材是不是「多集短剧」——是的话要讲完整部剧情，而不是压成 2 分钟摘要。"""
    return float(source_seconds or 0) >= DRAMA_FULL_STORY_SOURCE


def build_full_chapters(
    materials: list[dict],
    transcript: list[dict],
    chapter_seconds: float = DRAMA_FULL_CHAPTER_SECONDS,
) -> list[dict]:
    """按素材（集）顺序把整部剧切成若干章，每章约 chapter_seconds 秒剧情。

    只在「集的边界」上切，不把一集劈成两半——否则一章的开头会接不上前一章。
    返回的每章带：集号区间、源片秒数、该章台词文本、该章应写字数。
    """
    texts: dict[str, list[str]] = {}
    for item in transcript:
        name = str(item.get("name") or "")
        body = [str(segment.get("text") or "") for segment in item.get("segments", [])]
        texts[name] = [line for line in body if line.strip()]

    ordered: list[dict] = []
    for material in materials:
        name = str(material.get("name") or "")
        duration = float(material.get("duration") or 0)
        if duration <= 0 and not texts.get(name):
            continue
        ordered.append({"name": name, "seconds": duration, "lines": texts.get(name, [])})
    if not ordered:
        return []
    # 集必须按数字顺序：素材列表是按文件名字符串排的（1、10、11、…、2、20），
    # 直接照着切会把第 2 集排到第 19 集后面，剧情线全乱。
    ordered.sort(key=_episode_sort_key)

    chapters: list[dict] = []
    bucket: list[dict] = []
    seconds = 0.0
    for item in ordered:
        bucket.append(item)
        seconds += item["seconds"]
        if seconds >= chapter_seconds:
            chapters.append({"materials": bucket, "seconds": seconds})
            bucket, seconds = [], 0.0
    if bucket:
        if chapters and seconds < chapter_seconds * 0.45:
            chapters[-1]["materials"].extend(bucket)     # 尾巴太短就并进上一章
            chapters[-1]["seconds"] += seconds
        else:
            chapters.append({"materials": bucket, "seconds": seconds})

    total = len(chapters)
    result: list[dict] = []
    all_seconds = sum(chapter["seconds"] for chapter in chapters) or 1.0
    for index, chapter in enumerate(chapters, 1):
        names = [item["name"] for item in chapter["materials"]]
        lines: list[str] = []
        for item in chapter["materials"]:
            lines.extend(item["lines"])
        result.append({
            "index": index,
            "total": total,
            "materials": names,
            "episode_label": _episode_label(names),
            "seconds": round(chapter["seconds"], 1),
            "ratio": chapter["seconds"] / all_seconds,
            "text": "\n".join(lines),
            "_items": chapter["materials"],
        })
    return result


def _episode_sort_key(item: dict) -> tuple:
    """按素材名里的第一个数字自然排序（1 < 2 < 10 < 19），没有数字的排最后。"""
    name = str(item.get("name") or "")
    match = re.search(r"(\d+)", name)
    if match:
        return (0, int(match.group(1)), name)
    return (1, 0, name)


def split_chapter(chapter: dict) -> list[dict]:
    """把一章按集对半拆成两章（单章产出太少、剧情被压掉时的补救）。

    只按整集边界拆，保证每半章的台词仍然连续。
    """
    items = chapter.get("_items") or []
    if len(items) < 2:
        return [chapter]
    total = sum(item["seconds"] for item in items) or float(chapter.get("seconds") or 0)
    half = total / 2.0
    cut, acc = 1, 0.0
    for index, item in enumerate(items):
        acc += item["seconds"]
        if acc >= half:
            cut = max(1, min(len(items) - 1, index + 1))
            break
    halves: list[dict] = []
    for part, group in enumerate((items[:cut], items[cut:]), 1):
        names = [item["name"] for item in group]
        seconds = sum(item["seconds"] for item in group)
        lines: list[str] = []
        for item in group:
            lines.extend(item["lines"])
        halves.append({
            "index": chapter["index"],
            "total": chapter["total"],
            "materials": names,
            "episode_label": f"{_episode_label(names)}·{'上下'[part - 1]}半",
            "seconds": round(seconds, 1),
            "ratio": chapter.get("ratio", 0.0) * seconds / max(1e-6, total),
            "text": "\n".join(lines),
            "_items": group,
        })
    return halves


def _episode_label(names: list[str]) -> str:
    """把素材名列表压成「第 5–9 集」这种人话；取不出来就退回文件名清单。"""
    numbers: list[int] = []
    for name in names:
        match = re.search(r"(\d+)", str(name))
        if match:
            numbers.append(int(match.group(1)))
    if numbers and len(numbers) == len(names):
        low, high = min(numbers), max(numbers)
        if low == high:
            return f"第 {low} 集"
        return f"第 {low}–{high} 集"
    return "、".join(names)


def build_drama_full_prompt(
    config: dict,
    share_chars: int,
    chapter: dict,
    *,
    previous_tail: str = "",
    established: str = "",
    no_dialogue: bool = False,
    bible_text: str = "",
    plot_text: str = "",
    learning_text: str = "",
) -> str:
    """长剧全解说档的 prompt：按集顺序把这一章的剧情**讲完**，而不是写摘要。

    与 8 段式 prompt 的根本区别：不给「钩子/背景/反转/收尾」的结构配额，
    因为那套结构天生要求把 20 分钟剧情压成 5 个结论。这里只要求
    「这一段发生的每件事，按顺序一件一件讲清楚」。
    """
    spec = profile_for_prompt()
    is_first = chapter["index"] == 1
    is_last = chapter["index"] == chapter["total"]
    signals = "、".join(spec["signals"][:16])
    punches = "、".join(spec["punches"][:16])
    banned = "、".join(spec["banned"])
    guide = str(config.get("contentGuide") or "").strip()

    parts: list[str] = []
    parts.append(genre_block(config))
    parts.append(
        f"【你在写什么】整部剧共 {chapter['total']} 段，你只写第 {chapter['index']} 段。"
        f"这一段对应原片 {chapter['episode_label']}，约 {chapter['seconds']:.1f} 秒剧情。"
    )
    parts.append(
        f"【本段字数】{share_chars} 字左右（±10%）。字数必须撑满——"
        f"这段剧情有 {chapter['seconds']:.1f} 秒，你写少了就等于把剧情跳过。"
    )
    parts.append(
        "【最重要：把事讲完，不许压缩】这一段的剧情要按**时间顺序**一场戏一场戏往下讲："
        "谁做了什么、说了什么、对方怎么反应、结果是什么。"
        "每一个关键事件至少 1 句，冲突和反转可以有 2–4 句。"
        "禁止用「后来」「最后」「几经波折」「一番操作」这类词把中间几件事一句带过。"
        "禁止把两三个事件合并成一句概括。"
    )
    parts.append(
        "【只讲这一段】不许提前讲后面几段才发生的事，不许在中间下结论或做全片总结。"
        + ("\n这一段是最后一段：讲完本段剧情后，用 1–2 句收住结局。" if is_last else "")
    )
    parts.append(
        "【句长·最重要】每句硬上限 20 字，目标句均 "
        f"{int(spec['avg_line'])} 字，至少 {spec['short_ratio']}% 的句子不超过 15 字。"
        "一句话只干一件事：把「他先示弱交了底，转头当众把话说死」拆成两句。"
    )
    parts.append(
        f"【推进词】大量使用这类词推进节奏：{signals}。每 3–5 句至少出现一个，不要句句都用同一个。"
    )
    parts.append(
        "【具体】钱、物件、年份、次数一律写具体数字，数字只能来自素材里真实出现的，禁止编造。"
    )
    parts.append(f"【爽点】本段至少 {max(2, int(share_chars / 260))} 处明确打脸/反转/算账，要短要狠：{punches}。")
    parts.append(
        "【原声位】挑 1–2 行在句首加 ★：这些位置留给角色原声（成片会切原片声），"
        "你写一句把观众推到那句话前面的旁白，不要自己复述那句台词。"
    )
    parts.append(
        "【视角】第三人称贴身：用「他」「女人」「前男友」这类身份称呼，不要用真实姓名，不要用「我」。"
    )
    parts.append(
        "【人物一致】同一个人从头到尾只能用同一个称呼，性别不确定就用身份词（女人/男人/前男友/婆婆），"
        "禁止同一段里一会儿「他」一会儿「她」指同一个人；"
        "也禁止把同一个人一会儿叫「前男友」一会儿叫「前女友」。"
    )
    parts.append(
        "【称呼优先级·最高】人名 > 角色 > 他/她。每个角色**第一次出现必须写「角色+人名」**"
        "（丈夫方承远、妻子许清宁、前男友杜鸣安）；之后优先用人名，需要点明关系时才用角色词，"
        "「他/她」只用于同一句内避免重复。"
    )
    parts.append(
        "【开头先立关系】第一段的第一句就用「角色+人名」（丈夫方承远）把人立住，"
        "不要先铺环境、也不要只写名字。"
    )
    parts.append(
        "【称呼禁区】禁止出现「男主/女主/男配/女配/男二/女二/反派/配角」这类剧本术语，"
        "一律写成身份（丈夫/妻子/前男友/助理）。"
    )
    parts.append(
        "【主语节奏·最容易翻车的一条】中文靠动作推进：相邻两句不许同一主语开头；"
        "同一个人连着出现时，第二句起省掉主语、用动词起句（「搬走了」「当场翻脸」）；"
        "每 10 句同一个名字做句首最多 2 次；不写「XX说：…」，台词直接上引号或写成动作。"
    )
    parts.append(
        "【动作自洽】妻子的前男友不会被丈夫接回自己家，也不会是丈夫去给他道歉；"
        "主语拿不准就写被动句（「前男友被接回了家」），宁可少一句也不许把关系写反。"
    )
    parts.append(
        "【钱和归属】房、车、存款归谁只按素材原话写；看不清方向就只写「协议」「房子」，不许写谁净身出户。"
    )
    parts.append(
        "【拿不准性别就用中性词】人物性别从台词里看不出来时，一律写「对方」「那个人」「这个人」，"
        "禁止硬写「他」或「她」——写错性别比不写更让人出戏。"
    )
    parts.append(f"【禁止】不要出现：{banned}；不要写「旁白：」「原声：」标签；不要出现镜头术语。")
    if previous_tail:
        parts.append(f"【衔接】上一段讲到：「{previous_tail}」。从这句之后接着往下讲，不要复述上一段。")
    if established:
        parts.append(f"【人物称谓】沿用这些称呼，别换叫法：{established}。")
    if is_first:
        parts.append(
            "【开头】成片开头会先放一段 5–7 秒的原片冲突画面（原声），"
            "你的第一句要从这场戏切入，不许写「大家好」「今天给大家讲」。"
        )

    if no_dialogue:
        corpus_block = "【素材画面】这一段没有可用台词，请按画面主题讲清这一段发生了什么。"
    else:
        corpus_block = f"【本段台词原文】（含识别错误，自行理解剧情后改写，严禁照抄）\n{chapter['text']}"
    guide_block = f"\n【创作要求】{guide}\n" if guide else ""
    # 剧情卡：按集核对过的人物/事件/财产方向，先于本章台词交给模型
    plot_block_text = ""
    if str(plot_text or "").strip():
        plot_block_text = (
            "\n" + str(plot_text).strip() + "\n"
            "【剧情卡约束】本章只能写卡上出现的人物与事件；卡上标「待定」的身份、关系、财产方向，"
            "一律不写具体归属（用「对方」「那位」「协议」代替），宁可少写一句，也不许猜。\n"
        )

    learning_block_text = ""
    if str(learning_text or "").strip():
        learning_block_text = "\n" + str(learning_text).strip() + "\n"

    return f"""你是抖音短剧解说编剧，正在把一部多集短剧按集顺序讲成一条长解说。观众要靠你的解说看懂整部剧的剧情走向。

{bible_text}{plot_block_text}{learning_block_text}
【硬规则】
{chr(10).join(f"{index}. {rule}" for index, rule in enumerate(parts, 1))}
{guide_block}
【输出格式｜照做】
{("第一行写标题，以 # 开头，15–25 字，含冲突或悬念。" if is_first else "本段不要写标题，第一行直接写解说词。")}
之后一行一句解说词，一句一行，以句号/问号/叹号结尾；不要编号、不要空行、不要解释、不要 Markdown。
需要留原声的行，在句首加一个 ★（★ 不算字数）。

{corpus_block}
"""


# ── 硬拆分：模型不肯写短句时的兜底 ────────────────────────────────────────────
LINE_MAX_CHARS = 16        # 超过这个字数一律在逗号处拆开（参考片 81% 的句子 ≤15 字）
LINE_SPLIT_MIN = 5         # 拆出来的碎片不短于这个字数（否则并回去）
_SPLIT_MARKS = "，,；;：:、"


def balance_density(
    lines: list[dict],
    *,
    cps: float = 5.0,
    hard_seconds: float = 5.0,
    min_part: int = 6,
) -> tuple[list[dict], int]:
    """按「旁白秒数」把过载的行拆开。

    NarratoAI 的脚本纪律是「所需秒数 = 解说字数 / 5」，一句配不上画面就是不合格。
    这里用同一个口径：一句需要的秒数 = 字数 / 有效语速，超过 hard_seconds 就在标点处拆成两行，
    让匹配阶段有更细的粒度可用。只拆句、不改字、不改顺序。
    """
    limit_chars = max(8, int(round(cps * max(1.0, hard_seconds))))
    result: list[dict] = []
    split_count = 0
    for line in lines:
        text = str(line.get("text") or "").strip()
        if not text or len(re.sub(r"\s+", "", text)) <= limit_chars:
            result.append(dict(line))
            continue
        pieces = [text]
        changed = False
        guard = 0
        while guard < 4 and any(len(re.sub(r"\s+", "", p)) > limit_chars for p in pieces):
            guard += 1
            next_pieces: list[str] = []
            for piece in pieces:
                if len(re.sub(r"\s+", "", piece)) <= limit_chars:
                    next_pieces.append(piece)
                    continue
                left, right = _cut_for_density(piece, limit_chars, min_part)
                if not right:
                    next_pieces.append(piece)
                    continue
                changed = True
                next_pieces.extend([left, right])
            pieces = next_pieces
        if changed and len(pieces) > 1:
            split_count += 1
            for piece in pieces:
                result.append({**line, "text": piece})
        else:
            result.append(dict(line))
    return result, split_count


def _cut_for_density(text: str, limit_chars: int, min_part: int) -> tuple[str, str]:
    """在「不超过 limit 的最靠后标点」下刀，返回 (左, 右)；切不动返回 (text, "")。"""
    body = str(text or "").strip()
    if not body:
        return body, ""
    best = -1
    for index, char in enumerate(body):
        if char in _SPLIT_MARKS and min_part <= index <= limit_chars + 2:
            best = index
    if best < 0:
        # 前面没有合适标点：退一步找 limit 之后最近的标点，别把一句硬切两半
        for index, char in enumerate(body):
            if char in _SPLIT_MARKS and index > limit_chars:
                best = index
                break
    if best < min_part:
        return body, ""
    left = body[:best].rstrip("，,；;、 ")
    right = body[best + 1:].lstrip("，,；;、 ")
    if len(right) < min_part:
        return body, ""
    return left, right


LINE_SPLIT_LOOKAHEAD = 14   # 前面没标点时，最多往前等这么多字去撞一个标点
# 断句可用的标点：逗号/顿号只算小停顿，句末标点才是最好的下刀点
_LINE_BREAK_MARKS = "，,；;：:、。！？!?…"
# 连标点都没有时（模型写了流水长句）在这些字「前面」下刀，语义损失最小
_SOFT_BREAK_HEADS = (
    "把让给跟和到从对被打才就又还都也却可而但然于结果谁知原来其实所以因为随后紧接"
    "这此时没想转当顺干直只偏上回两他她中里外后前等正刚且并再要得向往在若虽但"
)


def _choose_line_cut(rest: str, limit: int) -> int:
    """决定在 rest 的哪个下标下刀。

    之前的实现只往「limit 之前」找逗号，找不到就直接 cut=limit —— 于是
    「沈家树拎着两条烟上门求彭国强挪挪猪圈，话说得客客气气。」被切成
    「…挪挪」+「猪圈话说得客客气气。」，一句话被劈成两句、词都被切开。
    现在的顺序：① limit 内最后一个标点 → ② 往前等 limit+14 字内的下一个标点
    → ③ 虚词/连接词前 → ④ 实在没有才按字数硬切。
    """
    window = rest[: limit + 1]
    for index in range(len(window) - 1, LINE_SPLIT_MIN - 1, -1):
        if window[index - 1] in _LINE_BREAK_MARKS:
            return index
    horizon = min(len(rest) - 1, limit + 1 + LINE_SPLIT_LOOKAHEAD)
    for index in range(limit + 1, horizon + 1):
        if rest[index] in _LINE_BREAK_MARKS:
            return index + 1
    for index in range(len(window) - 1, LINE_SPLIT_MIN - 1, -1):
        if window[index] in _SOFT_BREAK_HEADS:
            return index
    return limit


def split_long_lines(lines: list[dict], limit: int = LINE_MAX_CHARS) -> list[dict]:
    """把超长旁白句在标点处拆成短句（保留 punch/beat）。

    参考片 81% 的旁白句 ≤15 字，而模型普遍写到 25–30 字。靠 prompt 劝「写短」
    不稳定，这里做确定性拆分：只在句子内部标点处下刀，不改语序、不删字。
    找不到标点时宁可让这一句长到 limit+14 字，也不切在词中间。

    例外：**首句（钩子）不拆**——参考片的开场本来就是一句长句（58 字），
    拆成「结婚纪念日当天，」这种碎片会把钩子废掉。
    """
    result: list[dict] = []
    for position, line in enumerate(lines):
        text = str(line.get("text") or "").strip()
        if len(text) <= limit or position == 0:
            result.append(dict(line))
            continue
        pieces: list[str] = []
        rest = text
        while len(rest) > limit:
            cut = _choose_line_cut(rest, limit)
            piece = rest[:cut].strip()
            if piece:
                pieces.append(piece)
            rest = rest[cut:].strip()
        if rest:
            pieces.append(rest)
        # 太短的碎片并回上一段，避免「他。」这种断句
        merged: list[str] = []
        for piece in pieces:
            if merged and len(piece) < LINE_SPLIT_MIN:
                merged[-1] += piece
            else:
                merged.append(piece)
        for piece in merged:
            item = {"text": piece}
            if line.get("beat"):
                item["beat"] = line["beat"]
            if line.get("punch"):
                item["punch"] = True
            result.append(item)
    return result


# ═══════════════════════════════════════════════════════════════════════════
# 五、评分：生成结果 vs 参考片
# ═══════════════════════════════════════════════════════════════════════════

def _hook_ratio(first: str) -> float:
    """首句钩子强度：不能是套话开场；要有具体动作/信息量（够长且带分句）。"""
    if re.match(r"^(大家好|今天|本期|我们|上次|话不多说)", first):
        return 0.0
    has_clause = any(mark in first for mark in "，,、：:—")
    if len(first) >= 10 and has_clause:
        return 1.0
    if len(first) >= 10:
        return 0.8
    return 0.6


def score_script(lines: list[dict], *, film_seconds: float = 0.0,
                 narration_seconds: float = 0.0, original_seconds: float = 0.0) -> dict:
    """把生成文案按参考片指标打分（0–100），用于每轮迭代的量化对比。

    六个维度各占权重，满分 100；低于 75 分说明离参考片还差得远。
    """
    texts = [str(line.get("text") or "").strip() for line in lines if str(line.get("text") or "").strip()]
    if not texts:
        return {"score": 0, "error": "文案为空", "dims": {}}

    chars = [len(text) for text in texts]
    total_chars = sum(chars)
    avg_line = total_chars / len(texts)
    short_ratio = sum(1 for c in chars if c <= 15) / len(texts)
    body = "".join(texts)

    signal_hits = sum(body.count(word) for word in SIGNAL_WORDS)
    signal_per_100 = signal_hits / max(1.0, total_chars / 100.0)
    punch_hits = sum(1 for text in texts if is_punch_text(text))
    punch_per_100 = punch_hits / max(1.0, len(texts) / 100.0)
    # 具体数字：阿拉伯数字 + 中文数量词（十万 / 三万块 / 十年 / 13万6千）
    numbers = re.findall(
        r"\d+(?:\.\d+)?"
        r"|[零一二三四五六七八九十百千万亿两半]+(?:万|千|百|亿|块|元|年|岁|次|个|斤|天|倍|分)",
        body,
    )
    nouns = len(numbers)
    banned = [word for word in BANNED_PHRASES if word in body]
    first = texts[0]

    cps = total_chars / narration_seconds if narration_seconds > 0 else 0.0
    original_ratio = original_seconds / film_seconds if film_seconds > 0 else 0.0

    def band(value: float, target: float, low: float, high: float) -> float:
        """落在 [low,high] 区间内得满分，越界线性衰减。"""
        if low <= value <= high:
            return 1.0
        if value <= 0:
            return 0.0
        if value < low:
            return max(0.0, value / low)
        return max(0.0, 1.0 - (value - high) / max(1e-6, high))

    dims = {
        "句长": (band(avg_line, REFERENCE_PROFILE["avg_line_chars"], 10.0, 16.0), 20,
                 f"句均 {avg_line:.1f} 字（目标 10–16）"),
        "短句率": (band(short_ratio, REFERENCE_PROFILE["short_line_ratio"], 0.72, 0.95), 15,
                  f"≤15字占比 {short_ratio:.0%}（目标 ≥72%）"),
        "推进词": (band(signal_per_100, 3.6, 2.2, 6.0), 20,
                  f"每百字 {signal_per_100:.1f} 个（目标 2.2–6.0）"),
        "爽点密度": (band(punch_per_100, 8.0, 4.0, 25.0), 20,
                  f"每百句 {punch_per_100:.0f} 句（目标 4–25）"),
        "具体细节": (band(nouns / max(1.0, len(texts) / 10.0), 1.2, 0.5, 3.0), 10,
                  f"每 10 句 {nouns / max(1.0, len(texts) / 10.0):.1f} 个数字（目标 ≥0.5）"),
        "开场钩子": (_hook_ratio(first), 15, f"首句「{first[:24]}」"),
    }
    if film_seconds > 0 and narration_seconds > 0:
        dims["语速"] = (band(cps, REFERENCE_PROFILE["narration_cps"], 5.2, 8.0), 0,
                      f"{cps:.2f} 字/秒")
        dims["原声占比"] = (band(original_ratio, REFERENCE_PROFILE["original_ratio"], 0.08, 0.16), 0,
                        f"{original_ratio:.1%}")

    total_weight = sum(item[1] for item in dims.values() if item[1] > 0)
    got = sum(item[0] * item[1] for item in dims.values() if item[1] > 0)
    score = round(100.0 * got / total_weight, 1) if total_weight else 0.0

    return {
        "score": score,
        "lines": len(texts),
        "chars": total_chars,
        "avgLine": round(avg_line, 1),
        "shortRatio": round(short_ratio, 3),
        "signalPer100": round(signal_per_100, 2),
        "punchPer100": round(punch_per_100, 1),
        "cps": round(cps, 2),
        "originalRatio": round(original_ratio, 3),
        "bannedHits": banned,
        "dims": {name: {"ratio": round(item[0], 3), "weight": item[1], "detail": item[2]}
                 for name, item in dims.items()},
        "beatCoverage": _beat_coverage(lines),
    }


def _beat_coverage(lines: list[dict]) -> dict:
    seen = {}
    for line in lines:
        beat = str(line.get("beat") or "").strip()
        if beat:
            seen[beat] = seen.get(beat, 0) + 1
    return seen


def format_report(report: dict) -> str:
    if report.get("error"):
        return f"评分失败：{report['error']}"
    rows = [f"总分 {report['score']}/100　{report['lines']} 句 / {report['chars']} 字"]
    for name, item in report["dims"].items():
        bar = "█" * int(item["ratio"] * 10)
        rows.append(f"  {name:<6} {item['ratio'] * 100:5.1f}%  {bar:<10} {item['detail']}")
    if report.get("bannedHits"):
        rows.append(f"  ⚠ 命中禁用开场词：{'、'.join(report['bannedHits'])}")
    if report.get("beatCoverage"):
        rows.append(f"  段落覆盖：{report['beatCoverage']}")
    return "\n".join(rows)


if __name__ == "__main__":  # 便于手工试算
    import json
    import sys

    path = sys.argv[1] if len(sys.argv) > 1 else ""
    if path:
        data = json.load(open(path, encoding="utf-8"))
        print(format_report(score_script(data.get("lines") or [])))
    else:
        print("usage: python drama_profile.py <script.json>")


# ═══════════════════════════════════════════════════════════════════════════
# 三·六、人物表：多集剧必须先定人物，否则「前女友/前男友」会写成一个
# ═══════════════════════════════════════════════════════════════════════════

BIBLE_PROMPT = """下面是一部短剧的全部台词（按集顺序，ASR 转写，可能有错字、错性别）。

请通读后输出**人物表**，格式为 JSON：
{{"roles": [{{"key": "女主", "names": ["许清宁","清宁"], "gender": "女", "relation": "男主的妻子"}}]}}

要求：
1. 最多 10 个角色，按重要度排序；没有戏份的路人不要列。
2. key 用身份词（女主/男主/前女友/前男友/男配/女配…），不要用真名当 key。
3. names 写台词里出现过的所有叫法，包括 ASR 错字（如「方程圆」=「方程远」）。
4. relation 必须写清与主角的关系：「男主的妻子」「女主的前男友」「男主的前女友」。
5. **铁律**：如果剧里有「前女友」和「前男友」两个角色，
   前女友 = 男主的旧爱（女性），前男友 = 女主的旧爱（男性）——
   这是两个人，绝不能合并，也不能把性别写反。
6. 只输出 JSON，不要解释。

台词：
{corpus}
"""


def bible_block(bible: dict | None) -> str:
    """把人物表压成 prompt 里的一段硬约束。"""
    if not bible or not bible.get("roles"):
        return ""
    rows = []
    for role in bible["roles"][:10]:
        names = "/".join(str(n) for n in (role.get("names") or [])[:4])
        rows.append(
            f"· {role.get('key')}（{role.get('gender') or '?'}）：{role.get('relation') or ''}"
            + (f"；台词里的名字：{names}" if names else "")
        )
    return (
        "【人物表｜照这个写，不许改关系】\n"
        + "\n".join(rows)
        + "\n【铁律】只能写人物表里有的角色：表里没有的人（前女友、小三、婆婆…）一律不许出现，"
          "不许凭空造人，也不许把两个人的身份互换。\n"
          "【性别】台词里的「他/她」是语音转写，分不出男女，**不要据此判断性别**——"
          "一律以人物表为准，拿不准就写「对方」。\n"
          "【人名】人物表里的名字只用来让你认人，成片里一律换成身份称呼（女主/男主/前男友…）。"
    )


def normalize_bible(data: dict) -> dict:
    """清洗模型给的人物表：去重别称、保证前女友/前男友各自独立。"""
    roles = []
    seen_names: dict[str, str] = {}
    for role in (data.get("roles") or [])[:12]:
        key = str(role.get("key") or "").strip()
        if not key:
            continue
        names = []
        for name in (role.get("names") or []):
            name = str(name).strip()
            if not name or len(name) > 6:
                continue
            owner = seen_names.get(name)
            if owner and owner != key:
                continue          # 同一个名字被挂到两个角色上：只保留先出现的
            seen_names[name] = key
            names.append(name)
        roles.append({
            "key": key,
            "names": names,
            "gender": str(role.get("gender") or "").strip(),
            "relation": str(role.get("relation") or "").strip(),
        })
    return {"roles": roles}
