"""修 backfill_beats：没挂 tag 的句子按「位置比例」顺序分配拍，而不是全部沿用第一拍。

问题：模型通常只给第一句挂 @b01，其余全被补成 @b01 →
      cue→beat 映射退化成一个点，EDL 也就无法按剧情推进。
"""

from __future__ import annotations

import pathlib

P = pathlib.Path(__file__).resolve().parents[1] / 'pipeline/script_spec.py'
lines = P.read_text(encoding="utf-8").splitlines()

start = next(i for i, line in enumerate(lines) if line.startswith("def backfill_beats("))
end = next(i for i in range(start + 1, len(lines)) if lines[i].startswith("def "))

new_body = '''def backfill_beats(text: str, available: list[str]) -> str:
    """把没挂 @beat 的句子补上：按句子位置**顺序**分配拍，保证时间线单调推进。

    v2：模型往往只给第一句挂 @b01，旧实现让后面全部沿用 b01 →
        cue→beat 退化成一个点，画面只能靠语义乱配（剧情就乱了）。
        现在按「第 i 句占总句数的比例」映射到第 i% 拍，且只许往前不许回头。
    """
    if not available:
        return text
    pieces = [piece.strip() for piece in re.split(r"(?<=[。！？!?])", text or "") if piece.strip()]
    if not pieces:
        return text

    total = len(pieces)
    order = list(available)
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

lines[start:end] = new_body + [""]
P.write_text("\n".join(lines) + "\n", encoding="utf-8")
print("backfill_beats 已改为按位置顺序分配")
