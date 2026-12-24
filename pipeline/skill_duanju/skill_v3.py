"""把 vertical-drama-narration（竖屏短剧解说 skill v3）接进文案步骤。

与同目录 `planner.py`（旧 duanju skill，4.6 字/秒 + 45% 原片）的区别：

| 项 | 旧 planner | 本模块（skill v3） |
|---|---|---|
| 配音语速 | 4.6 字/秒 | **4.5 字/秒** |
| 原片占比 | 45% | **5%–10%（默认 8%）** |
| 字数怎么来 | 旁白秒数 × 语速 | **成片秒数 × (1 − 占比) × 语速** |
| 单段原片 | 无约束 | 3–6 秒（硬上限 10） |
| 插点间隔 | 无约束 | 硬下限 15 秒 / 建议 20 秒 |
| 主线/物证/三拍 | 无 | **强制**（见 prompt_block） |

核心公式（与 skill 第六步一致）：

    原片 X ÷ 成片 T ≤ 0.10  →  X ≤ 0.1111 × 旁白 N
    旁白 N = T × (1 − ratio)
    字数   = N × 4.5

所以**原片占比降下来，同样成片时长需要更多解说字**——这是本次接入最容易被忽略的一点。
"""

from __future__ import annotations

import math
import re

RATE = 4.5                     # 配音语速（skill：4.5 字/秒）
RATE_SRC = 4.3                 # 原片对白参考语速（只用于估算源片时长）

RATIO_MIN, RATIO_MAX = 0.05, 0.10
RATIO_DEFAULT = 0.08

CLIP_MIN, CLIP_SOFT_MAX, CLIP_HARD_MAX = 3, 6, 10   # 秒
GAP_MIN, GAP_IDEAL = 15, 20                          # 两个原片段之间至少多少秒解说
SUB_MAX = 12                                          # 屏幕字幕字数
SCENES_MIN, SCENES_MAX = 8, 14                        # 成片场次

MAX_FILM = 1200.0              # 成片上限 20 分钟

# ── 内容驱动字数的锚点（都来自实测样本，不是拍脑袋）──────────────────────
# 样本：《人生没有兜底》21 集 / 745s 源片 / 2997 字台词
#      → 成片 6:47 / 解说 1668 字 / 53 个解说段
CHARS_PER_BEAT = 30.0      # 每个剧情拍 ≈ 30 字（1668 ÷ 53 ≈ 31）
COMPRESS = 0.56            # 台词 → 解说 的压缩比（1668 ÷ 2997 ≈ 0.56）
MIN_CHARS_PER_SCENE = 90   # 每场至少「交代 + 本场 + 回收」
DEFAULT_SCENES = 12        # 拍数缺失时按 skill 的 8–14 取中值

# 成片目标秒数（按 skill 的「原片体量 → 成片时长」表）
# 10–20 集 → 5–7 分钟；20–40 集 → 6–10 分钟；60 集以上 → 8–15 分钟
FILM_TIERS = [
    (3, 120), (6, 180), (10, 300), (15, 360), (20, 420), (25, 420),
    (30, 480), (40, 600), (55, 660), (70, 780), (90, 900), (110, 960),
    (10 ** 6, MAX_FILM),
]


def clamp_ratio(value) -> float:
    """把配置里的原片占比夹到 skill 区间；非法值走默认。"""
    try:
        ratio = float(value)
    except (TypeError, ValueError):
        return RATIO_DEFAULT
    if ratio > 1:          # 允许传 8 表示 8%
        ratio /= 100.0
    if ratio <= 0:
        return RATIO_DEFAULT
    return round(min(RATIO_MAX, max(RATIO_MIN, ratio)), 4)


def film_seconds_for_episodes(count: int) -> float:
    n = max(1, int(count or 1))
    for limit, seconds in FILM_TIERS:
        if n <= limit:
            return float(seconds)
    return MAX_FILM


def narration_chars(film_seconds: float, ratio: float = RATIO_DEFAULT) -> int:
    """成片秒数 → 解说字数：N = T × (1 − ratio)，字数 = N × 4.5。"""
    ratio = clamp_ratio(ratio)
    return int(round(max(0.0, float(film_seconds or 0)) * (1.0 - ratio) * RATE))


def film_seconds_for_chars(chars: int, ratio: float = RATIO_DEFAULT) -> float:
    """反推：这么多个字能撑多长的成片（含原片插点）。"""
    ratio = clamp_ratio(ratio)
    return float(chars or 0) / RATE / (1.0 - ratio)


def plan_from_content(*, episodes: int | None = None, source_seconds: float = 0.0,
                      dialogue_chars: int = 0, beats: int = 0, strong_beats: int = 0,
                      scenes: int = 0, ratio: float = RATIO_DEFAULT,
                      target_seconds: float | None = None) -> dict:
    """**先分析、后定字数**：用第 1 步的字幕量 + 第 5 步的剧情拍数推字数。

    顺序（和 skill 的工作流一致）：
      1. 用户显式指定了成片时长 → 直接按它反推（人话优先，不猜）；
      2. 否则看内容能讲多少：
         · 剧情拍数 × 30 字/拍（主依据，剧情驱动）
         · 台词字数 × 0.56（交叉校验，防止片子台词稀却被灌水）
         两者取小；再抬到「场次 × 90 字」的结构下限；
      3. 最后用「集数 → 体量上限」封顶（体裁再长也不超过它）。
    成片时长是**结果**，不是输入：film = chars ÷ 4.5 ÷ (1 − ratio)。
    """
    ratio = clamp_ratio(ratio)
    # 集数：素材文件数 与「源片时长 ÷ 35 秒」取大 —— 整片一个文件（1 个 material、745s）
    # 也应按 ≈21 集算体量，否则体裁上限会被算到几百字，把稿子压死。
    by_files = int(episodes or 0)
    by_duration = int(round(float(source_seconds or 0) / 35.0)) if source_seconds else 0
    ep = max(by_files, by_duration, 1) if (by_files or by_duration) else None

    if target_seconds:
        base = plan(target_seconds=target_seconds, ratio=ratio)
        base.update({"derivation": [f"用户指定成片 {float(target_seconds):.0f}s → 反推字数"],
                     "contentDriven": False})
        return base

    cap = int(round(film_seconds_for_episodes(ep or 1) * (1.0 - ratio) * RATE)) if ep else int(MAX_FILM * (1 - ratio) * RATE)
    scene_count = int(scenes or 0) or (int(round(beats / 4.5)) if beats else DEFAULT_SCENES)
    scene_count = max(SCENES_MIN, min(SCENES_MAX, scene_count))
    floor = min(scene_count * MIN_CHARS_PER_SCENE, cap)   # 结构下限不许反超体裁上限

    notes: list[str] = []
    fits: list[float] = []
    if beats:
        fits.append(float(beats) * CHARS_PER_BEAT)
        notes.append(f"剧情 {beats} 拍 × {CHARS_PER_BEAT:.0f} 字 = {fits[-1]:.0f}")
    if dialogue_chars:
        fits.append(float(dialogue_chars) * COMPRESS)
        notes.append(f"台词 {dialogue_chars} 字 × {COMPRESS:.2f} 压缩 = {fits[-1]:.0f}")

    if fits:
        raw = min(fits)
        chars = int(round(min(cap, max(floor, raw))))
        notes.append(f"取小 {raw:.0f} → 结构下限 {scene_count} 场 × {MIN_CHARS_PER_SCENE} 字 = {floor}"
                     f" → 体裁上限 {cap} 封顶 → {chars}")
        content_driven = True
    else:
        chars = int(round(cap * 0.8))
        notes.append(f"缺剧情/台词产物，按体量上限 {cap} 的 80% 取 {chars}")
        content_driven = False

    film = film_seconds_for_chars(chars, ratio)
    narration = round(chars / RATE, 1)
    result = {
        "source": f"内容推导（{ep} 集 / 台词 {dialogue_chars} 字 / {beats} 拍）" if ep else "内容推导",
        "filmSeconds": round(film, 1),
        "seconds": narration,
        "chars": chars,
        "ratio": ratio,
        "clipSeconds": round(film * ratio, 1),
        "clipCount": max(1, int(round(film * ratio / 4.0))),
        "scenes": f"{SCENES_MIN}–{SCENES_MAX}",
        "sceneCount": scene_count,
        "beats": beats,
        "dialogueChars": dialogue_chars,
        "capChars": cap,
        "template": template_for(film),
        "hooks": max(3, int(math.ceil(narration / 20.0))),
        "parts": max(1, int(math.ceil(chars / 4200.0))),
        "cps": RATE,
        "label": f"{int(film) // 60} 分 {int(film) % 60:02d} 秒",
        "derivation": notes,
        "contentDriven": content_driven,
    }
    return result


def plan(episodes: int | None = None, source_seconds: float | None = None,
         target_seconds: float | None = None, ratio: float = RATIO_DEFAULT) -> dict:
    """定成片时长 → 反推旁白秒数与字数。"""
    ratio = clamp_ratio(ratio)
    if target_seconds:
        film = min(MAX_FILM, float(target_seconds))
        source = "指定时长"
    elif episodes:
        film = min(MAX_FILM, film_seconds_for_episodes(episodes))
        source = f"{int(episodes)} 集"
    else:
        guess = max(1, int(round(max(1.0, float(source_seconds or 0)) / 35.0)))
        film = min(MAX_FILM, film_seconds_for_episodes(guess))
        source = f"源片 {float(source_seconds or 0):.0f}s 折算约 {guess} 集"
    narration = round(film * (1.0 - ratio), 1)
    chars = int(round(narration * RATE))
    clip_budget = round(film * ratio, 1)
    return {
        "source": source,
        "filmSeconds": round(film, 1),
        "seconds": narration,                    # 旁白秒数（沿用旧字段名，供既有代码读取）
        "chars": chars,
        "ratio": ratio,
        "clipSeconds": clip_budget,
        "clipCount": max(1, int(round(clip_budget / 4.0))),   # 按 4 秒一段估段数
        "scenes": f"{SCENES_MIN}–{SCENES_MAX}",
        "template": template_for(film),
        "hooks": max(3, int(math.ceil(narration / 20.0))),    # 每 15–20 秒一个钩子
        "parts": max(1, int(math.ceil(chars / 4200.0))),
        "cps": RATE,
        "label": f"{int(film) // 60} 分 {int(film) % 60:02d} 秒",
    }


def template_for(film_seconds: float) -> str:
    """成片时长 → 叙事骨架（skill 的三幕/起承转合落成具体拍）。"""
    if film_seconds <= 60:
        return "结果前置 → 冲突 → 反转（单点爆）"
    if film_seconds <= 180:
        return "结果前置 → 起因 → 冲突升级 → 反转 → 留白"
    if film_seconds <= 420:
        return "结果前置 → 立冲突 → 铺垫(物证) → 反转 → 断供/决裂 → 代价 → 留白"
    return "结果前置 → 立冲突 → 铺垫(物证) → 反转 → 断供 → 双线对照 → 代价 → 回收物证 → 留白"


def prompt_block(plan: dict, style: str = "") -> str:
    """拼进第 6 步 prompt 的 skill v3 硬规则（进 prompt 就会被执行的那种写法）。"""
    lines = [
        "## 竖屏短剧解说 skill v3（硬规则，违反任何一条即不合格）",
        f"- 目标：成片约 {plan['filmSeconds']:.0f} 秒 → 解说约 {plan['seconds']:.0f} 秒 / "
        f"{plan['chars']} 字（配音 {RATE} 字/秒）。",
        f"- 原片只占 {plan['ratio']*100:.0f}%：全片原声约 {plan['clipSeconds']:.0f} 秒 / "
        f"{plan['clipCount']} 段，单段 3–6 秒（绝不超过 10 秒），两段之间至少 {GAP_IDEAL} 秒解说。",
        f"- 骨架用「{plan['template']}」，成片 {plan['scenes']} 场；每 15–20 秒一个钩子"
        f"（全篇约 {plan['hooks']} 个）。",
        "",
        "### 五条原则（顺序都不能换）",
        "1. **场次优先，金句其次**：一条解说可以没有金句，不能没有因果。",
        "2. **先定切点，再配词**：先想清楚哪几句必须放原声（3–6 秒），剩下的时长才是解说配额。",
        "3. **原片只给证据，不给经过**：只有「观众必须亲耳听到才有冲击」的才放原声——宣判、狠话、数字、炸点、沉默。盘问、砍价、催租这类过程一律用解说压缩。",
        "4. **不编剧情**：剧情里没有的结局、没拍到的镜头、没明说的动作，一律不写；缺的地方宁可用「她不知道……」留白。",
        "5. **不替观众下结论**：只写发生了什么、角色做了什么，判断权留给观众。",
        "",
        "### 写法（每一句都要过这四关）",
        "- **主线一句话**先说清：谁要什么、谁挡着、最后怎么解决的（动作，不是结论）。",
        "- **三拍**：交代（1 句，告诉观众马上要发生什么）→ 原声（3–6 秒）→ 回收（1 句，把结论收回来接下文）。没有回收，原片就从论据变成插播。",
        "- **物证**：挑 3–5 个能拍出来的具体东西（墙上的刻痕、磨开的鞋底、卡里剩一万六千多、停车位空着的车），宁可砍情节也不砍物证；前面埋，后面收。",
        "- **要短句**：单句 8–15 字，讲动作不讲心理（「她把卡推过去」而不是「她心里五味杂陈」）；写出来拍不出来的句子就删。",
        "- **数字写汉字**：五百八十万、一千六、四千一晚；不用「580万」「1600」。",
        "",
        "### 开头与结尾",
        "- 开头第一句只允许三种：结果前置 / 冲突前置 / 反常识断言。检测法：这句话换成别的剧还成立吗？成立就是废句。",
        f"- 结尾必须回答主线：谁最后得到了什么、失去了什么。禁「让我们一起期待下一集」「你怎么看」「评论区见」，禁剧透结局。",
        f"- 屏幕字幕另存，每行 ≤{SUB_MAX} 字，只留关键词。",
        "",
        "### 禁用语（出现即打回）",
        "- 空话：精彩纷呈、不容错过、跌宕起伏、令人唏嘘。",
        "- 替观众下结论：可见、这说明、其实他就是、多么……。",
        "- 绝对化：最、第一、唯一、史上最强（除非原台词如此）。",
        "- 悬念诈骗：「接下来发生的事让所有人震惊」——直接说事。",
        "- 套话起手：今天给大家讲、这部剧讲的是、故事发生在一个、不得不说、接下来就让我们一起看看。",
        "- 承诺与导流：保证火、必爆、关注我、点个赞、主页、评论区。",
    ]
    if plan.get("parts", 1) > 1:
        lines.append(f"- 本条只出第 1 部分（约 {int(100 / plan['parts'])}%），后面几条再讲，别一次讲完。")
    if style:
        lines.append(f"- 口吻锁定：{style}（一次只用一种，不混搭）。")
    lines.append(
        "- 视角：**第三人称剧情解说**——只写她/他/身份词做了什么，"
        "不出现「你/你们/咱们/家人们」，不对观众喊话，不替观众下判断（可怜/可恨/活该）。"
    )
    lines.append(
        "- 每个转折必须落在动作或原台词上（推碗、拍桌、关门、拎行李），不写心理描写；"
        "台词只引关键半句（≤12 字），其余用叙述压缩。"
    )
    return "\n".join(lines)


def checklist(body: str, plan: dict) -> list[dict]:
    """交付前自检里能自动化的几条（其余要靠剧情层人工看）。"""
    text = str(body or "")
    chars = len(re.findall(r"[\u4e00-\u9fa5A-Za-z0-9]", text))
    issues: list[dict] = []
    banned_open = ("今天给大家", "这部剧讲的是", "故事发生在一个", "大家好", "接下来就让我们", "不得不说")
    head = text.strip()[:24]
    for word in banned_open:
        if word in head:
            issues.append({"rule": "开头三秒", "detail": f"套话起手：{word}"})
            break
    for word in ("可见", "这说明", "不容错过", "跌宕起伏", "令人唏嘘"):
        if word in text:
            issues.append({"rule": "禁用语", "detail": f"出现「{word}」"})
    for word in ("最", "第一", "唯一"):
        if word in text:
            issues.append({"rule": "绝对化", "detail": f"出现「{word}」"})
    long_lines = [s for s in re.split(r"[。！？\n]", text) if len(s) > 18]
    if long_lines:
        issues.append({"rule": "短句", "detail": f"{len(long_lines)} 句超过 18 字"})
    # 第三人称：不许对观众喊话（台词里的「你」在引号内不计）
    spoken = re.sub(r"「[^」]*」|“[^”]*”|\"[^\"]*\"", "", text)
    for word in ("你们", "咱们", "家人们", "我告诉你", "你是不是", "猜怎么着", "让我们一起", "接下来就"):
        if word in spoken:
            issues.append({"rule": "第三人称", "detail": f"出现喊话式表达「{word}」"})
    bare_you = len(re.findall(r"你", spoken))
    if bare_you >= 3:
        issues.append({"rule": "第三人称", "detail": f"旁白里出现 {bare_you} 次「你」，改成她/他或直接写动作"})
    for word in ("可怜", "可恨", "活该", "太惨了", "让人心疼"):
        if word in spoken:
            issues.append({"rule": "不替观众下判断", "detail": f"出现评价词「{word}」"})
    if re.search(r"[0-9]{3,}", text):
        issues.append({"rule": "数字", "detail": "出现阿拉伯数字，应写汉字"})
    seconds = round(chars / RATE, 1)
    deviation = (chars - plan["chars"]) / max(1, plan["chars"])
    if abs(deviation) > 0.15:
        issues.append({"rule": "字数", "detail": f"{chars} 字 vs 目标 {plan['chars']} 字（{deviation*100:+.0f}%）"})
    return issues


def describe(plan: dict) -> str:
    return (f"{plan['source']} → 成片 {plan['label']} / 解说 {plan['seconds']:.0f}s "
            f"{plan['chars']} 字 / 原片 {plan['ratio']*100:.0f}% ≈ {plan['clipSeconds']:.0f}s")
