"""从备份恢复 script_spec.py，并只重做「顺序 backfill + 连贯规则」，不动风格规格块。"""
from __future__ import annotations

import pathlib

P = pathlib.Path(__file__).resolve().parents[1] / 'pipeline/script_spec.py'
BAK = P.with_suffix(".py.bak-continuity")
text = BAK.read_text(encoding="utf-8")
print("已从备份恢复，长度", len(text))

lines = text.splitlines()
start = next(i for i, line in enumerate(lines) if line.startswith("def backfill_beats("))
# 结束点：风格规格注释块之前
end = next(i for i in range(start + 1, len(lines)) if lines[i].startswith("# ── 12 种文案风格"))

new_body = '''def backfill_beats(text: str, available: list[str]) -> str:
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
        tags = re.findall(r"@(b\\d+)", piece)
        if tags:
            picked = tags[-1]
            if picked in order:
                cursor = max(cursor, order.index(picked))
        else:
            ratio = index / max(1, total)
            seat = min(len(order) - 1, max(cursor, int(round(ratio * (len(order) - 1)))))
            cursor = seat
            picked = order[seat]
        clean = re.sub(r"@b\\d+", "", piece).strip()
        tail = clean[-1] if clean and clean[-1] in "。！？!?" else ""
        core = clean[:-1] if tail else clean
        out.append(f"{core} @{picked}{tail or '。'}")
    return "\\n".join(out)

'''.splitlines()

lines[start:end] = new_body
text = "\n".join(lines) + "\n"

# 连贯规则（若缺失则补）
if "剧情连贯" not in text:
    anchor = '        "## 反流水账红线（违反任一条即不合格）",'
    block = '''        "## 剧情连贯（除开场钩子外，必须正序）",
        "1) 开场钩子可以取自后面最炸的一拍；**从第二段开始，必须严格按积木表的时间顺序往前讲**。",
        "2) 不许跳段、不许回头讲已经讲过的时间点；段与段之间要有因果衔接（所以／结果／这才／偏偏）。",
        "3) 信息量少的拍用一句话带过，但不能跳过它去讲更后面的事。",
        "4) 倒叙只允许出现在开场，全篇最多一次。",
        "",
'''
    text = text.replace(anchor, block + anchor, 1)

P.write_text(text, encoding="utf-8")
print("backfill 已按顺序重写；连贯规则已补齐")
