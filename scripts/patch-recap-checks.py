"""加入反流水账校验 R14–R16（在 check_script 里生效，不合格会自动重写）。"""
from __future__ import annotations

import pathlib

P = pathlib.Path(__file__).resolve().parents[1] / 'pipeline/script_spec.py'
text = P.read_text(encoding="utf-8")

if "R14 反流水账" in text:
    print("已改过")
    raise SystemExit(0)

anchor = "def check_script("
if anchor not in text:
    raise SystemExit("找不到 check_script")

helper = '''TRANSITIONS = ("接下来", "然后", "后来", "于是", "紧接着", "随后")
BAD_OPENERS = ("今天给大家", "这部剧讲的是", "故事发生在一个", "今天我们来", "给大家讲")
JUDGE_WORDS = ("因为", "所以", "结果", "原来", "其实", "偏偏", "没想到", "这才", "可",
               "却", "显然", "换句话说", "意味着", "为的是", "算盘", "动机", "代价")


def check_recap_quality(body: str) -> list[tuple[str, str]]:
    """R14 反流水账 / R15 判断句密度 / R16 钩子合规。返回问题列表。"""
    issues: list[tuple[str, str]] = []
    clean = re.sub(r"\\s+", "", body)
    sentences = [s for s in re.split(r"[。！？!?\\n]+", body) if s.strip()]
    if not clean:
        return [("R14 反流水账", "正文为空")]

    # R14：叙事连接词密度（每 200 字 ≤1 次）
    hits = sum(body.count(word) for word in TRANSITIONS)
    allowed = max(1, int(len(clean) / 200))
    if hits > allowed:
        issues.append(("R14 反流水账",
                       f"叙事连接词 {hits} 次（{len(clean)} 字，允许 {allowed} 次）："
                       f"{'/'.join(w for w in TRANSITIONS if w in body)}"))

    # R14b：连续陈述句（三句里一句判断都不到）
    window = 3
    judge_flags = [any(word in sentence for word in JUDGE_WORDS) for sentence in sentences]
    for index in range(0, max(0, len(judge_flags) - window + 1)):
        if not any(judge_flags[index:index + window]):
            issues.append(("R14 反流水账", f"第 {index + 1}–{index + window} 句连续都是叙述，没有判断/解释/悬念"))
            break

    # R15：判断句占比 ≥ 25%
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
    if head.startswith(("「", "“", "\"")):
        issues.append(("R16 开头钩子", "开头是引号台词，不是钩子"))

    return issues


'''
text = text.replace(anchor, helper + anchor, 1)
P.write_text(text, encoding="utf-8")
print("已加 check_recap_quality（R14/R15/R16）")
