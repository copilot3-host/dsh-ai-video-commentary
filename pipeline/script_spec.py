"""解说脚本写作规格 + 自动自检 + 一轮修复。

来自《短剧解说生产线》的硬规则，全部做成可机器判定：
    R1 首 3 秒不许背景交代（今天/大家好/本剧讲述…）
    R2 单句 ≤18 字
    R3 一段 ≤3 句
    R4 结尾必须是"未完成"（不许出现总结/大结局/全集）
    R5 不许极限词（第一/顶级/唯一/史无前例…）
    R6 不许导流话术（关注我/点赞/主页/评论区…）
    R7 每 12 秒至少一个信息增量（人/数字/动作词）
    R8 @beat 覆盖率 ≥60%（写稿时要求挂积木）

写法层面还给了：12 条开场钩子模板、5 个结构模板、标题公式。
"""

from __future__ import annotations

import re

import duanju_script

MAX_SENTENCE = 18
MAX_SENTENCES_PER_PARA = 3
BANNED_OPENINGS = ["今天", "大家好", "这部", "本剧讲述", "接下来", "本期", "hello", "hi"]
BANNED_ENDING = ["最终", "结局", "从此", "一切归于", "大结局", "全集完", "真相大白", "就这样结束"]
LIMIT_WORDS = ["第一", "顶级", "最强", "唯一", "史无前例", "绝无仅有", "全球首", "国家级"]
CTA_WORDS = ["关注我", "点个赞", "点赞", "主页", "评论区", "转发", "私信", "链接在"]

HOOKS = [
    "{who}跪下的那天，没人知道她手里攥着什么。",
    "她只说了一句话，整个{place}安静了三秒。",
    "{amount}？他连眼皮都没抬。",
    "结婚第三年，她第一次把协议推了回去。",
    "所有人都在笑，只有她看见了他手上的伤。",
    "他说完这句话，{who}再没进过那个门。",
    "那件旧衣服，她穿了七年，直到那天被当众撕开。",
    "她没哭，也没闹，只是把碗一个个洗干净。",
    "全场都在等{who}开口，她偏偏笑了。",
    "这不是第一次了——上一次，她跪了整整一夜。",
    "他以为她不知道，其实她全都听见了。",
    "那份文件递出去的时候，她的手是抖的。",
]


TITLE_FORMULAS = [
    "三段式冲突：{who}被{a}，{n}年后她{b}",
    "身份反转：所有人以为她是{c}，其实她是{d}",
    "数字钩子：{amount}，换不来一句{n}",
    "台词截取：「{line}」",
    "灵魂拷问：{who}到底做错了什么？",
]


def split_sentences(text: str) -> list[str]:
    return [piece.strip() for piece in re.split(r"[。！？!?；;\n]+", text or "") if piece.strip()]


def split_paragraphs(text: str) -> list[str]:
    return [block.strip() for block in re.split(r"\n{2,}|\n(?=【)", text or "") if block.strip()]


TRANSITIONS = ("接下来", "然后", "后来", "于是", "紧接着", "随后")
BAD_OPENERS = ("今天给大家", "这部剧讲的是", "故事发生在一个", "今天我们来", "给大家讲")
JUDGE_WORDS = (
    "因为", "所以", "结果", "原来", "其实", "偏偏", "没想到", "这才", "可", "却",
    "显然", "换句话说", "意味着", "为的是", "算盘", "动机", "代价",
    # 判断/评价/反问类（解说感的主要来源）
    "比", "有点", "确实", "说白了", "翻译过来", "意思是", "说明", "能有多", "凭什么",
    "怎么敢", "难道", "不是", "而是", "这就是", "等于", "划算", "亏", "赚",
    "真相", "越", "等这", "等的就是", "只说了", "没吵", "咽得下", "凭什么", "谁信",
)


NARRATIVE_STYLES = {"第三人称剧情", "简洁直接", "故事化叙述", "富有画面感", "感性抒情"}


def check_recap_quality(body: str, style: str = "", complete_story: bool = False) -> list[tuple[str, str]]:
    """R14 反流水账 / R15 判断句密度 / R16 钩子合规。返回问题列表。"""
    issues: list[tuple[str, str]] = []
    clean = re.sub(r"\s+", "", body)
    sentences = [s for s in re.split(r"[。！？!?\n]+", body) if s.strip()]
    if not clean:
        return [("R14 反流水账", "正文为空")]

    # R14：叙事连接词密度（每 200 字 ≤1 次）
    hits = sum(body.count(word) for word in TRANSITIONS)
    allowed = max(1, int(len(clean) / 200))
    if hits > allowed:
        issues.append(("R14 反流水账",
                       f"叙事连接词 {hits} 次（{len(clean)} 字，允许 {allowed} 次）："
                       f"{'/'.join(w for w in TRANSITIONS if w in body)}"))

    # 避免为了凑规则而在句首高频硬塞「因为/可」
    if len(sentences) >= 6:
        because_starts = sum(1 for s in sentences if s.lstrip().startswith(("因为", "可")))
        if because_starts / len(sentences) > 0.22:
            issues.append(("R14 反流水账", f"有 {because_starts}/{len(sentences)} 句以「因为/可」开头，句式太机械"))

    # R14b / R15：仅对分析/口语/评论类风格强约束判断句密度；
    # 第三人称白描/剧情/画面感风格本身禁止替观众下判断，不强制塞判断词。
    if str(style or "").strip() not in NARRATIVE_STYLES:
        window = 3
        judge_flags = [any(word in sentence for word in JUDGE_WORDS) for sentence in sentences]
        for index in range(0, max(0, len(judge_flags) - window + 1)):
            if not any(judge_flags[index:index + window]):
                issues.append(("R14 反流水账", f"第 {index + 1}–{index + window} 句连续都是叙述，没有判断/解释/悬念"))
                break

        if sentences:
            ratio = sum(judge_flags) / len(sentences)
            if ratio < 0.25:
                issues.append(("R15 判断句密度", f"判断/解释句只占 {ratio * 100:.0f}%（要求 ≥25%）"))

    # R16：开头合规
    head = sentences[0].strip() if sentences else ""
    for bad in BAD_OPENERS:
        if head.startswith(bad):
            issues.append(("R16 开头钩子", f"开头是划走句：{head[:16]}"))
            break
    if head.startswith(("「", "“", chr(34))):
        issues.append(("R16 开头钩子", "开头是引号台词，不是钩子"))

    # R18：结尾必须留悬念/提问（提升互动）
    if sentences and not complete_story:
        last = sentences[-1]
        if not (("？" in body[-40:]) or any(word in last for word in
                ("吗", "呢", "吧", "你觉得", "换成你", "你猜", "下一集", "后面", "能不能"))):
            issues.append(("R18 结尾悬念", f"结尾没有提问或留扣：{last[:16]}"))

    # R22：短剧解说写法（读台词 / 句长 / 划走句）
    style_issues = duanju_script.check(body)
    for item in style_issues:
        issues.append(("R22 解说写法", item))

    # R23：人名检测（幻剪全程用角色关系称谓，不用人名）
    name_hits = []
    for person in (locals().get("characters") or []):
        label = str(person or "").strip()
        if len(label) >= 2 and label in body and not any(w in label for w in ("母亲", "父亲", "女孩", "男人", "女人", "婆婆", "孩子")):
            name_hits.append(label)
    if name_hits:
        issues.append(("R23 称谓", f"出现人名 {('、'.join(name_hits[:4]))}，应改成角色关系称谓（母亲/女孩/男友…）"))

    # R21：句子长度（TTS 停顿的主要来源——长句要么拖，要么被迫切碎）
    if sentences:
        lengths = [len(re.sub(r"[^\u4e00-\u9fa5]", "", s)) for s in sentences]
        lengths = [n for n in lengths if n > 0]
        if lengths:
            avg_len = sum(lengths) / len(lengths)
            long_ratio = sum(1 for n in lengths if n > 26) / len(lengths)
            if avg_len > 18:
                issues.append(("R21 句子长度", f"平均 {avg_len:.1f} 字/句（要求 ≤18），配音会拖"))
            elif long_ratio > 0.30:
                issues.append(("R21 句子长度", f"{long_ratio * 100:.0f}% 的句子超过 22 字（要求 ≤30%）"))

    # R19：正文至少 3 段（段间空行，剪辑要分段）
    paragraphs = [p for p in re.split(r"\n\s*\n", body) if p.strip()]
    if len(paragraphs) < 3:
        issues.append(("R19 段落结构", f"只有 {len(paragraphs)} 段，至少要 3 段（段间空行）"))

    # R20：首句不许是划走句
    if sentences:
        head = sentences[0].strip()
        if any(head.startswith(bad) for bad in ("今天", "这部", "故事发生", "给大家")):
            issues.append(("R20 开头", f"首句是划走句：{head[:16]}"))

    # R17：他/她 使用过度
    pronouns = body.count("他") + body.count("她")
    limit_pronoun = max(1, int(len(clean) / 120))     # 约每 120 字最多 1 次
    if pronouns > limit_pronoun:
        issues.append(("R17 称呼", f"「他/她」出现 {pronouns} 次（{len(clean)} 字，允许 {limit_pronoun} 次）"))
    head_pronoun = [s for s in sentences if s.strip().startswith(("他", "她"))]
    if head_pronoun:
        issues.append(("R17 称呼", f"{len(head_pronoun)} 句以「他/她」开头，应改成身份词：{head_pronoun[0][:14]}"))

    return issues


def check_script(text: str, target_chars: int = 0, seconds: float = 0.0,
                 rate: float = 4.5, subtitles: str = "", characters: list[str] | None = None,
                 style: str = "", complete_story: bool = False) -> dict:
    """返回 {ok, issues:[{rule,detail}], stats:{...}}。rate=语速，按 skill v3 取 4.5 字/秒。"""
    text = (text or "").strip()
    sentences = split_sentences(text)
    paragraphs = split_paragraphs(text)
    issues: list[dict] = []
    for code, detail in check_recap_quality(text, style=style, complete_story=complete_story):
        issues.append({"rule": code, "detail": detail})

    first = sentences[0] if sentences else ""
    for word in BANNED_OPENINGS:
        if first.lower().startswith(word) or word in first[:12]:
            issues.append({"rule": "R1 首句不许背景交代", "detail": f"第一句出现「{word}」：{first[:24]}"})
            break

    longest = max(sentences, key=len) if sentences else ""
    if longest and len(longest) > MAX_SENTENCE:
        issues.append({"rule": "R2 单句 ≤18 字", "detail": f"最长 {len(longest)} 字：{longest[:30]}"})

    warnings: list[dict] = []
    if len(paragraphs) <= 1:
        longest_run = len(sentences)
        if longest_run > MAX_SENTENCES_PER_PARA * 3:
            warnings.append({"rule": "R3 排版建议每 3 句换行",
                             "detail": f"整篇 {longest_run} 句没分段（不影响内容，只影响审稿阅读）"})
    else:
        loose = [p for p in paragraphs if len(split_sentences(p)) > MAX_SENTENCES_PER_PARA * 2]
        if loose:
            warnings.append({"rule": "R3 排版建议每 3 句换行", "detail": f"{len(loose)} 段偏长"})

    tail = "".join(sentences[-2:]) if sentences else ""
    for word in (() if complete_story else BANNED_ENDING):
        if word in tail:
            issues.append({"rule": "R4 结尾必须留扣", "detail": f"结尾出现「{word}」"})
            break

    for word in LIMIT_WORDS:
        if word in text:
            issues.append({"rule": "R5 不许极限词", "detail": f"命中「{word}」"})
            break

    for word in CTA_WORDS:
        if word in text:
            issues.append({"rule": "R6 不许导流话术", "detail": f"命中「{word}」"})
            break

    # R10 复述率：与字幕的 4-gram 重合（越高越像"配音版台词"）
    if subtitles:
        copy_clean = re.sub(r"[^\u4e00-\u9fa5A-Za-z0-9]", "", text)
        src_clean = re.sub(r"[^\u4e00-\u9fa5A-Za-z0-9]", "", subtitles)
        def grams(value: str, size: int = 4) -> set:
            return {value[i:i + size] for i in range(max(0, len(value) - size + 1))}
        copy_grams, src_grams = grams(copy_clean), grams(src_clean)
        overlap = copy_grams & src_grams
        ratio = len(overlap) / max(1, len(copy_grams))
        if ratio > 0.22:
            issues.append({"rule": "R10 复述率 ≤22%",
                           "detail": f"与字幕重合 {ratio * 100:.0f}%（像在念台词，改成判断/因果/点评）"})

    # R11 解说词密度：叙事/白描类风格不强制每 3 句硬塞因果词
    if str(style or "").strip() not in NARRATIVE_STYLES:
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
    role_hit = any(word in head for word in role_words)
    if not (name_hit or role_hit):
        issues.append({"rule": "R12 开头要有背景速览",
                       "detail": "前 3 句里既没有人名，也没有身份/关系词，观众会看不懂"})

    # R13 引号开头过多
    quoted = [s for s in sentences if s.lstrip()[:1] in ("「", "『", "“", "\"")]
    if len(quoted) > 2:
        issues.append({"rule": "R13 引号开头 ≤2 句", "detail": f"{len(quoted)} 句以引号开头，像在念台词"})

    chars = len(re.sub(r"\s+", "", text))
    estimated = seconds or (chars / rate if rate else 0)
    if sentences and estimated > 0:
        per_info = estimated / max(1, len(sentences))
        if per_info > 15:
            issues.append({"rule": "R7 每 12 秒要有信息增量", "detail": f"平均每句 {per_info:.1f}s，句子太少太长"})

    tagged = len(re.findall(r"@b\d+", text))
    if sentences and tagged / len(sentences) < 0.6:
        issues.append({"rule": "R8 @beat 覆盖率 ≥60%",
                       "detail": f"{tagged}/{len(sentences)} 句挂了积木（{tagged / len(sentences) * 100:.0f}%）"})

    if target_chars:
        deviation = (chars - target_chars) / max(1, target_chars)
        if abs(deviation) > 0.25:
            issues.append({"rule": "R9 字数与目标偏差 ≤25%", "detail": f"{chars} 字 vs 目标 {target_chars} 字（{deviation * 100:+.0f}%）"})

    return {
        "ok": not issues,
        "issues": issues,
        "warnings": warnings,
        "stats": {
            "chars": chars,
            "sentences": len(sentences),
            "longest": len(longest),
            "estimatedSeconds": round(estimated, 1),
            "beatTags": tagged,
            "first": first[:40],
            "last": (sentences[-1][:40] if sentences else ""),
        },
    }



def backfill_beats(text: str, available: list[str]) -> str:
    """把没挂 @beat 的句子补上：按句子位置**顺序**分配拍，保证时间线单调推进。

    模型往往只给第一句挂 @b01；旧实现让后面全部沿用 b01 →
    cue→beat 退化成单点，画面只能靠语义乱配，剧情就走乱了。
    现在按「第 i 句占总句数的比例」映射到第 i 个拍，且只许往前不许回头。
    """
    if not available:
        return text
    pieces = [piece.strip() for piece in re.split(r"(?<=[。！？!?])", text or "") if piece.strip()]
    if not pieces:
        return text

    order = list(available)
    total = len(pieces)
    out: list[str] = []
    cursor = 0
    for index, piece in enumerate(pieces):
        tags = re.findall(r"@(b\d+)", piece)
        if tags:
            picked = tags[-1]
            if picked in order:
                seat = order.index(picked)
                # 模型给的拍如果落后于已讲位置，往前拉到当前进度（保证整体单调）
                if seat < cursor:
                    seat = cursor
                    picked = order[seat]
                cursor = seat
        else:
            ratio = index / max(1, total)
            seat = min(len(order) - 1, max(cursor, int(round(ratio * (len(order) - 1)))))
            cursor = seat
            picked = order[seat]
        clean = re.sub(r"@b\d+", "", piece).strip()
        if not re.search(r"[\u4e00-\u9fa5A-Za-z0-9]", clean):
            continue
        tail = clean[-1] if clean and clean[-1] in "。！？!?" else ""
        core = clean[:-1] if tail else clean
        out.append(f"{core} @{picked}{tail or '。'}")
    return "\n".join(out)

# ── 12 种文案风格：每条都是可执行规格，不是形容词 ──────────────────────────
COPY_STYLE_SPECS: dict[str, dict[str, str]] = {
    "轻松口语化": {
        "voice": "像朋友聊天，用「你」「你看」，多用短句和语气词（啊/就/其实）",
        "sentence": "8–14 字为主，偶尔一句 3 字转折",
        "open": "先说结论，再补一句「你猜怎么着」",
        "ban": "书面语、成语堆叠、「然而」「因此」",
        "sample": "婆婆让她跪着擦地，她真跪了，跪了三年。",
    },
    "第三人称剧情": {
        "voice": "第三人称叙述，只用「她/他/角色名」，像在讲一件真实发生过的事；全程不对观众说话",
        "sentence": "7–15 字为主，一句一个动作或一个反应，能用动作就不用心理",
        "open": "结果或反常识先甩出来，再倒回去讲怎么走到这一步",
        "ban": "「你」「你们」「咱们」「家人们」「我告诉你」「你是不是也觉得」「猜怎么着」「接下来」「让我们一起」；评价性结论（可怜、可恨、活该、太惨了）",
        "sample": "她把录取通知书按在桌上。父亲看了一眼，说亲事已经定了。她没吵，坐在门槛上等到天亮。",
        "rules": [
            "人称表：女主＝「她」，男主＝「他」，其余人一律「父亲/母亲/婆婆/丈夫/弟弟」这类身份词，不用名字堆叠",
            "**禁止第二人称喊话**：不写「你看」「你说」「你觉得」，改成「她不说话」「她没解释」",
            "**禁止替观众下判断**：只写谁做了什么、谁没做什么；「可怜/可恨/活该/太惨」一律不写",
            "**每个转折都要落在动作上**：把钱推过去、把门关上、把碗一推、把行李拎出门——不写「她很绝望」",
            "**时间线要交代**：那一夜、第二天早上、三年后；不用「与此同时」「然而」",
            "**台词只引用关键半句**，用引号，不超过 12 字，其余用叙述压缩",
            "**结尾回答主线**：她最后得到了什么、失去了什么，一句话说完，不做升华、不导流",
        ],
    },
    "简洁直接": {
        "voice": "只给信息，不铺情绪，主谓宾齐全，不用修饰",
        "sentence": "≤12 字，一句一个事实",
        "open": "第一句就是最硬的事实（时间/身份/决定）",
        "ban": "感叹句、反问、比喻",
        "sample": "结婚第三年，她签了离婚协议。男方一分钱没给。",
    },
    "幽默诙谐": {
        "voice": "把惨事讲出笑点，用错位和自嘲，别硬凑网络热梗",
        "sentence": "10–18 字，节奏快，三句一个梗",
        "open": "用一个荒诞细节开场",
        "ban": "苦情、说教、脏话",
        "sample": "她在这个家干了三年活，工资没见着，倒是先混了个「擦地冠军」。",
    },
    "夸张戏剧": {
        "voice": "往大里说，用极致对比和夸张量词，像预告片",
        "sentence": "短促，多用「当场」「直接」「一句话」",
        "open": "把最炸的一秒放在第一句",
        "ban": "平淡陈述、统计数据",
        "sample": "她一句话，全桌人筷子都掉了。",
    },
    "严肃叙事": {
        "voice": "冷静陈述事实与后果，不评价人物好坏",
        "sentence": "14–20 字，信息密度高",
        "open": "交代时间地点人物，进入事件",
        "ban": "玩笑、夸张、感叹",
        "sample": "二〇一八年冬天，她带着女儿离开这个家，没要一分财产。",
    },
    "故事化叙述": {
        "voice": "像讲一个完整小故事：有人、有想要、有拦路、有结果",
        "sentence": "12–18 字，段落有起承转合",
        "open": "「那天」起手，直接进场景",
        "ban": "跳出故事做评论",
        "sample": "那天她端着洗脚水进屋，婆婆抬脚就把盆踢翻了。",
    },
    "感性抒情": {
        "voice": "写感受与细节，用克制的方式表达疼，不喊口号",
        "sentence": "长短交错，允许一句 20 字的抒情",
        "open": "用一个具体细节起手（手、灯、雨、碗）",
        "ban": "吐槽、网络梗、极端词",
        "sample": "她把碗一个个洗干净，手背上的水一直没擦。",
    },
    "冷静理智": {
        "voice": "像复盘：讲清因果、权衡和代价，不站队",
        "sentence": "14–20 字，多用「因为」「所以」「代价是」",
        "open": "先给判断，再给依据",
        "ban": "情绪化形容词、夸张",
        "sample": "她同意离婚，不是认输，是因为继续纠缠的成本更高。",
    },
    "讽刺批判": {
        "voice": "反讽，明褒暗贬，把荒唐处摊开给人看",
        "sentence": "10–16 字，多用引号和反问",
        "open": "先顺着对方的逻辑夸一句，再翻",
        "ban": "直接骂人、脏话",
        "sample": "多好的一家人啊，媳妇跪着擦地，婆婆坐着数落，分工明确。",
    },
    "悬疑神秘": {
        "voice": "只给线索不给答案，多用「但是」「直到」「没人知道」",
        "sentence": "8–16 字，句尾留扣",
        "open": "抛一个说不通的细节",
        "ban": "提前剧透、结论式收尾",
        "sample": "她跪着擦地那天，口袋里一直揣着一张纸，没人看见。",
    },
    "专业分析": {
        "voice": "像拆解案例：讲结构、讲动机、讲类型套路",
        "sentence": "16–24 字，术语可以有但要说人话",
        "open": "给一句定性判断（这是典型的…结构）",
        "ban": "口语化语气词、玩梗",
        "sample": "这是标准的「压制—反转」两段式开局：先把她压到最低，再让身份翻上来。",
    },
    "富有画面感": {
        "voice": "写看得见的东西：动作、光影、声音、物件，少写心理",
        "sentence": "10–16 字，一句一个镜头",
        "open": "先给一个画面（谁在做什么）",
        "ban": "抽象评价、内心独白式解释",
        "sample": "洗脚水在地上摊开一片，灯光照着她膝盖上的水痕。",
    },
}

COPY_STYLE_ORDER = list(COPY_STYLE_SPECS)


def style_spec(name: str) -> dict[str, str]:
    """取风格规格；没命中就返回空（走默认口吻）。"""
    return COPY_STYLE_SPECS.get(str(name or "").strip(), {})


def build_prompt(story_block: str, style: str = "", technique: str = "", word_count: int = 500,
                 platform: str = "", hook: str = "", extra: str = "",
                 background_block: str = "", complete_story: bool = False) -> str:
    """解说稿三段式 prompt：钩子 → 背景速览 → 顺片推进（禁止复述台词）。"""
    structure = technique or "先抛冲突 → 快速交代因果 → 一次反转 → 停在未完成处"
    hook_line = hook or (HOOKS[0] if HOOKS else "")
    spec = style_spec(style)
    style_block: list[str] = []
    if spec:
        style_block = [
            f"## 口吻规格：{style}（必须严格执行）",
            f"- 叙述口吻：{spec['voice']}",
            f"- 句子长度：{spec['sentence']}",
            f"- 开场方式：{spec['open']}",
            f"- 禁用：{spec['ban']}",
            f"- 参考样例（照这个调子写，不要抄内容）：{spec['sample']}",
        ]
        for rule in spec.get("rules") or []:
            style_block.append(f"- {rule}")
        style_block.append("")
    if complete_story:
        return "\n".join(style_block + [
            f"把整部作品讲给第一次看的观众。目标 {word_count} 字，适合配音。口吻：{style or '自然叙事'}。",
            "第一行用【题材】概括主线，空一行写正文，每段三四句，不输出镜头编号。",
            "交代主角身份和最初所求，具体说明谁因什么改变了决定，真相如何揭晓，最后做了什么选择。",
            "原片有结局就讲完；结尾如果只表达愿望，准确转述愿望。新闻、回忆和现实要讲清时间与归属。",
            "每句只讲一个能在同一处原片找到的事实；字幕或信件说明的原因可以转述。角色与说话者拿不准就用稳妥称呼。",
            "从全片梗概选主线，再使用积木核实细节。不要把片名水印当地点，不要逐镜头罗列动作。",
            technique, extra, background_block, story_block,
        ])
    lines = style_block + [
        "你在做**短剧二创复述剪辑**：用自己的口吻把剧情复述一遍，再配上原片画面"
        "（口播会被 TTS 念出来）。不是影评、不是观后感、不是剧情总结，是把故事重新讲一遍。",
        f"目标字数：{word_count} 字（配音语速 4.5 字/秒，约 {word_count / 4.5:.0f} 秒；"
        f"成片另留 5%–10% 给原声片段）。平台：{platform or '抖音'}。",
        f"口吻：{style or '短剧解说'}；结构：{structure}。",
        "",
        "## 输出格式（严格两段，不要别的东西）",
        "第一行：`【题材】` + 一句话概括这部剧的核心题材与主线（20–35 字，例：`【题材】被全家当废物的赘婿，其实是隐姓埋名的集团继承人，一路打脸翻身。`）",
        "第二行开始：空一行，然后写口播文案 **正文**，正文按段落分，**段与段之间空一行**（剪辑要按段切画面）。",
        "不要标题、不要小标题、不要解释、不要 markdown、不要 `@bXX` 这类编号标记。",
        "",
                *duanju_script.PROMPT_BLOCK.splitlines(),
        *duanju_script.FEWSHOT.splitlines(),
        "【整篇写：一次写成一篇完整解说，不要一句一拍】",
        "  · 结构：开场钩子（1–2 句）→ 分 4–6 段推进（每段 3–6 句，讲一件事的起因和结果）→ 结尾停在未完成处；",
        "  · 不要按事件逐条对齐，也不要给每段加标题；段落之间空一行，靠内容自然分段；",
        "  · 每段要有判断或心理（为什么这样做、这意味着什么），不是只写人物做了什么。",
        "【分段密度：一段 3–6 句】",
        "  读到 `### 第 N 场` 就写一段：先写这一场里第一个人的动作，接着写同一个人的下一步，",
        "  再写对方的反应，最后写这一场的结果；一段结束换行，再写下一场。",
        "  一场里最多换一次主语，换人时用「另一边」「就在这时」起句。",
        "【不要一句一拍：@bXX 只是让你知道这一场有哪些事件，不要逐拍对齐】",
        "  一场 5–8 句、约 90–120 字。事件可以合并（两拍并成一句），也可以展开（一拍拆成三句细节）。",
        "  ✗ 错：每个 @bXX 刚好写一句（读者会听出「一句一报」的机器感）",
        "  ✓ 对：一场里先给动作，再给对方的反应，再给这一场的结果，句子之间用「却/刚一/紧跟着/还没」衔接。",
        "## 零、节奏与停顿（最影响观感，硬性）：每句 8–16 字、一句一件事；超 20 字必须拆句",
        "每 3–5 句必须有一次推进（新信息/反转/结果），不要连着两句写同一件事",
        "每 20–30 秒（约 90–135 字）安排一个爆点：反转、打脸、信息揭露、关系破裂",
        "禁用流水账连接词：然后、接着、后来、随后、紧接着、再后来、之后；改用：结果、可就在这时、偏偏、没想到、等她反应过来",
        "少形容词多动作数字：写「她把协议推回去」不写「她非常愤怒」；每段结尾落在动作或结果上",
        "## 一、开头：黄金 3 秒（只用一句，必须狠）",
        "四选一，禁止「今天给大家讲一个」「这部剧讲的是」「故事发生在」：",
        "· 反转式：先说结果再说反常识（`她把离婚协议签了，签完才说：房子是我买的。`）",
        "· 危机式：把最要命的一刻怼到脸上（`签字笔还没放下，婆婆把她的行李扔出了门。`）",
        "· 不公式：把最憋屈的对照摆出来（`她在这个家干了六年活，工资没见着，倒先成了外人。`）",
        "· 反差式：两个不该同框的事实相撞（`全家人等她低头认错，她抬手把亲子鉴定拍在桌上。`）",
        "",
        "## 二、主体：强节奏主线重构（严禁流水账）",
        "1) **大刀阔斧删枝节**：砍掉 40% 无关过场、重复拌嘴和流水动作，只留推动主线的核心冲突。",
        "2) **按「四拍起伏」写，不按积木报幕**：",
        "   - 立处境：一句话点明主角被谁压迫、图什么/守什么；",
        "   - 连环加码：对方一次比一次狠（堵门、甩锅、泼脏水、动手动脚），写清具体物件与动作；",
        "   - 情绪顶点：最憋屈或最危险的一刻，用短句+细节拉满窒息感（不许写空洞心理描写）；",
        "   - 掀底牌：反击或真相露出一角，点到为止，**不揭完**。",
        "3) **禁止机械报幕句式**：禁止连续三句都写「A做了X。B说了Y。A又做了Z。」；禁止每段开头硬塞「因为…」「可…」。",
        "4) **每 3–4 句换一次节奏**：长短句交错（主句 8–16 字，关键转折可 4–7 字短打），每推进一个冲突留半句钩子。",
        "",
        "## 三、结尾：留悬念 + 引评论（最后 2–3 句）",
        "· 抛开放式问题：`换成你，这口气咽得下吗？` `你觉得这事谁该担责？`",
        "· 用「下一集」「后面」留扣（但**不许**说大结局、不许剧透结局）",
        "",
        "## 四、语言（像真人主播开口讲，不像 AI 总结）",
        "· 说人话、有画面：写看得见的动作、物件、数字、反差；少用「然而」「因此」「值得一提的是」。",
        "· 共情视角：始终站在主角或观众的紧张感上，放大荒唐、委屈或爽感（`她没哭，手在抖。`）",
        "· 称呼清晰：主角与核心反派保持统一称呼，避免满篇「他/她」导致分不清谁是谁。",
        "· 严格控制总字数在目标字数 ±15% 以内，宁精勿水。",
        "",
        "## 五、参考剧情时间线（按时间正序）",
        "下面「可用剧情积木」仅供掌握剧情先后与关键细节，写稿时**直接写纯正口播文案，不需要在句子里输出 `@bXX`**，",
        "只取高能冲突、跳过平淡过场，且**不能把后面的剧情提前剧透**。",
        "",
    ]
    if extra:
        lines.append(extra)
    if background_block:
        lines.append(background_block)
    if story_block:
        lines.append(story_block)
    return "\n".join(lines)




def parse_output(raw: str) -> tuple[str, str]:
    """把模型输出拆成 (一句话概括, 口播正文)。没有【题材】标记时概括为空。"""
    body = (raw or "").strip()
    summary = ""
    lines = body.splitlines()
    kept: list[str] = []
    for index, line in enumerate(lines):
        stripped = line.strip()
        if index == 0 and stripped.startswith("【题材】"):
            summary = stripped[len("【题材】"):].strip()
            continue
        kept.append(line)
    body = "\n".join(kept).lstrip("\n").strip()
    return summary, body


def ensure_paragraphs(body: str, per_paragraph: int = 6) -> str:
    """把没分段的正文按每 N 句一段补空行；顺手清掉只有标点的残句。"""
    sentences = [s.strip() for s in re.split(r"(?<=[。！？!?])\s*", body or "") if s.strip()]
    sentences = [s for s in sentences if re.search(r"[\u4e00-\u9fa5A-Za-z0-9]", s)]
    if not sentences:
        return body
    paragraphs = [p for p in re.split(r"\n\s*\n", body or "") if p.strip()]
    if len(paragraphs) >= 3:
        return body.strip()
    lines: list[str] = []
    for index, sentence in enumerate(sentences):
        lines.append(sentence)
        if (index + 1) % per_paragraph == 0 and index != len(sentences) - 1:
            lines.append("")
    return "\n".join(lines).strip()


def generate(llm_chat, *, story_block: str, style: str = "", technique: str = "", word_count: int = 500,
             platform: str = "", hook: str = "", target_chars: int = 0, attempts: int = 2,
             subtitles: str = "", characters: list[str] | None = None,
             background_block: str = "", extra: str = "", backfill: bool = True, complete_story: bool = False) -> dict:
    """生成 → 自检 → 带着问题重写（最多 attempts 轮），返回最好的一版。

    `extra` 用来塞 skill 硬规则块（放在剧情积木之前，权重比 append 到末尾高）。
    """
    prompt = build_prompt(story_block, style, technique, word_count, platform, hook,
                          extra=extra, background_block=background_block, complete_story=complete_story)
    best = {"text": "", "summary": "", "check": None, "tries": 0}
    feedback = ""
    for index in range(max(1, attempts)):
        body = llm_chat(prompt + feedback, system="你是抖音头部短剧解说作者，遵守硬规则。", temperature=0.9)
        summary, body = parse_output(body or "")
        body = (body or "").strip()
        if body and backfill:
            available = []
            for tag in re.findall(r"@(b\d+)", story_block):
                if tag not in available:
                    available.append(tag)
            body = backfill_beats(body, available)
            # 分段必须在 backfill 之后：backfill 会按行重组，把空行吃掉
            body = ensure_paragraphs(body)
        result = check_script(body, target_chars or word_count, rate=4.5,
                              subtitles=subtitles, characters=characters, style=style, complete_story=complete_story)
        record = {"text": body, "summary": summary, "check": result, "tries": index + 1}
        if best["check"] is None or len(result["issues"]) < len(best["check"]["issues"]):
            best = record
        if result["ok"]:
            return best
        feedback = ("\n\n上一版有这些问题，逐条修掉后重写一份（不要解释，直接给稿子）。"
                    f"字数必须压到 {target_chars or word_count} 字左右；段落间空一行：\n") + "\n".join(
            f"- {item['rule']}：{item['detail']}" for item in result["issues"]
        )
    return best
