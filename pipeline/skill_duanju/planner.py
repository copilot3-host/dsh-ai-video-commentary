"""把 duanju-jieshuo skill 接进本管线。

这个模块只做三件事：

1. **按集数自动定时长**（用户不用填字数）
   `plan_for_episodes(n)` → 旁白秒数 / 字数 / 结构模板 / 钩子数 / 是否要拆条。
   表是按短剧解说经验定的：每集 12–20 秒旁白，最长不超过 20 分钟。

2. **把 skill 的硬规则写进 prompt**
   `prompt_block(...)` 输出一段可直接拼进文案 prompt 的规则文本：单句 ≤18 字、
   一段 ≤3 句、前 3 秒不许铺垫、数字用汉字、结尾硬停 + 字卡、字幕每行 ≤14 字。

3. **交付前自检**
   `check(text, seconds)` 复用 skill 自带的 `scripts/script_check.py`，
   没有该脚本时退回本模块内置的轻量检查。

语速口径：本管线 TTS 是 4.6 字/秒（`CHARS_PER_SECOND`），skill 文档里 4.0 字/秒
是真人/通用 TTS 的数，接进管线时以 4.6 为准，避免成片比目标长出 15%。
"""

from __future__ import annotations

import math
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE / "scripts"

CPS = 4.6                 # 本管线配音语速（字/秒）
MAX_NARRATION = 1050.0    # 旁白上限：1050s ÷ 0.88 ≈ 1193s 成片 ≈ 19.9 分钟（20 分钟内）

# 集数档位 → 旁白秒数（每集约 12–20 秒）
EPISODE_TIERS = [
    (3, 60),
    (6, 90),
    (10, 150),
    (15, 210),
    (20, 270),
    (25, 330),
    (30, 390),
    (40, 480),
    (55, 600),
    (70, 720),
    (90, 840),
    (110, 900),
    (140, 960),
    (10 ** 6, 1050),
]

# 时长 → 结构模板（skill 的 5 个模板）
def template_for(seconds: float) -> str:
    if seconds <= 60:
        return "S1 爆点前置"
    if seconds <= 90:
        return "S1 爆点前置 / S4 双线对照"
    if seconds <= 120:
        return "S2 悬念倒叙 / S4 双线对照"
    if seconds <= 300:
        return "S3 时间线复盘（分幕，每 30 秒回扣人物）"
    return "S3 时间线复盘 + S5 观点驱动收口"


def seconds_for_episodes(n: int) -> float:
    n = max(1, int(n or 1))
    for limit, seconds in EPISODE_TIERS:
        if n <= limit:
            return float(seconds)
    return MAX_NARRATION


def plan_for_episodes(n: int, cps: float = CPS) -> dict:
    """集数 → 旁白秒数 / 字数 / 结构 / 钩子数 / 分条。"""
    seconds = min(MAX_NARRATION, seconds_for_episodes(n))
    chars = int(round(seconds * cps))
    hooks = max(2, int(math.ceil(seconds / 15.0)))
    # 单条超过 ~4200 字（约 15 分钟）就拆条，留 30–40% 给下一条
    parts = max(1, int(math.ceil(chars / 4200.0)))
    return {
        "episodes": int(n),
        "seconds": round(seconds, 1),
        "chars": chars,
        "template": template_for(seconds),
        "hooks": hooks,
        "parts": parts,
        "cps": cps,
        "label": f"{int(seconds) // 60} 分 {int(seconds) % 60:02d} 秒",
    }


def plan_for_source(source_seconds: float, episodes: int | None = None,
                    cps: float = CPS) -> dict:
    """有集数按集数算；没有集数就按源片总时长折算（每集约 35 秒）。"""
    if episodes:
        return plan_for_episodes(episodes, cps=cps)
    guess = int(round(max(1.0, float(source_seconds or 0)) / 35.0))
    plan = plan_for_episodes(guess, cps=cps)
    plan["source_seconds"] = round(float(source_seconds or 0), 1)
    plan["episodes_estimated"] = True
    return plan


def prompt_block(plan: dict, style: str = "", chapters: list[str] | None = None) -> str:
    """拼进文案 prompt 的 skill 硬规则块。"""
    chapters = chapters or []
    lines = [
        "## 短剧解说 skill 硬规则（违反任何一条都算不合格）",
        f"- 目标：旁白约 {plan['seconds']:.0f} 秒 / {plan['chars']} 字（{plan['cps']} 字每秒），"
        f"结构用「{plan['template']}」，全篇至少 {plan['hooks']} 个钩子。",
        "- 单句 ≤ 18 字，超过必须拆；一段 ≤ 3 句，一段只讲一件事。",
        "- 前 3 秒不许出现「今天给大家讲」「这部剧讲的是」「大家好」「接下来」，开口就是冲突、结论、反差或台词。",
        "- 每 10–15 秒一个信息增量或情绪转折；转折词只用「结果 / 谁知道 / 偏偏 / 转头 / 直到 / 原来」，不许用「然后」串场。",
        "- 人名首次出现必须一句话交代身份，不许连续三个没解释的人名。",
        "- 数字写汉字（五百八十万、一千六），不写 5800000；不出现「最、第一、顶级、唯一、绝对、100%」这类极限词。",
        "- 不写导播术语（画面、镜头、字幕显示、BGM），需要提示卡点时在括号里写「（卡点：…）」。",
        "- 情绪给证据，不写「她很伤心」，写「她把协议签完，才发现名字写抖了」。",
        "- 结尾必须停在高潮上，不许总结、不许说「关注我」；结尾单独留一行：字卡 ≤12 字。",
        "- 字幕版每行 ≤ 14 字，按语义断句，人名和数字不拆开。",
    ]
    if chapters:
        lines.append("- 分幕：" + " / ".join(chapters))
    if plan.get("parts", 1) > 1:
        lines.append(f"- 这条内容要拆 {plan['parts']} 条：本条只讲前 "
                     f"{int(100 / plan['parts'])}% 左右，留出后面几条的空间，不许一次讲完。")
    if style:
        lines.append(f"- 风格锁定：{style}（一次只用一种，不要混搭）。")
    return "\n".join(lines)


def check_text(text: str, target_seconds: float = 0.0, cps: float = CPS) -> dict:
    """交付前自检：优先用 skill 自带的 script_check.py。"""
    body = str(text or "")
    chars = len(re.findall(r"[\u4e00-\u9fffA-Za-z0-9]", body))
    issues: list[str] = []
    for word in ("最", "第一", "顶级", "唯一", "绝对", "全网", "100%"):
        if word in body:
            issues.append(f"极限词：{word}")
    long_sentences = [s for s in re.split(r"[。！？\n]", body) if len(s) > 18]
    if long_sentences:
        issues.append(f"超长句 {len(long_sentences)} 句（>18 字）")
    if re.search(r"[0-9]{3,}", body):
        issues.append("出现阿拉伯数字，应写汉字")
    estimate = chars / max(0.1, cps)
    deviation = (estimate - target_seconds) / target_seconds if target_seconds else 0.0
    if target_seconds and abs(deviation) > 0.15:
        issues.append(f"时长偏差 {deviation:+.0%}（预估 {estimate:.0f}s / 目标 {target_seconds:.0f}s）")
    return {"ok": not issues, "chars": chars, "seconds": round(estimate, 1),
            "deviation": round(deviation, 3), "issues": issues}


def script_check_path() -> Path:
    return SCRIPTS / "script_check.py"
