"""让 @beat 覆盖率能自动补齐（不指望模型每句都挂），并把 R3 降级为提示。"""

from __future__ import annotations

import pathlib

P = pathlib.Path(__file__).resolve().parents[1] / 'pipeline/script_spec.py'
text = P.read_text(encoding="utf-8")

# 1) 新增 backfill_beats
helper = '''

def backfill_beats(text: str, available: list[str]) -> str:
    """把没挂 @beat 的句子补上：沿用上一句的 beat；第一句用优先级最高的一拍。

    模型很难做到"每句都挂"，但时间线需要句子级锚点——所以由代码补齐，模型只管写。
    """
    if not available:
        return text
    pieces = re.split(r"(?<=[。！？!?])", text or "")
    out: list[str] = []
    last = available[0]
    for piece in pieces:
        if not piece.strip():
            continue
        tags = re.findall(r"@(b\\d+)", piece)
        if tags:
            last = tags[-1]
            out.append(piece.strip())
            continue
        clean = piece.rstrip()
        tail = clean[-1] if clean and clean[-1] in "。！？!?" else ""
        core = clean[:-1] if tail else clean
        out.append(f"{core} @{last}{tail}")
    return "\\n".join(out)

'''
if "def backfill_beats" not in text:
    anchor = "\ndef build_prompt("
    text = text.replace(anchor, helper + anchor, 1)
    print("已加 backfill_beats")

# 2) R3 降级为 warning（口播稿的排版问题，不该判内容不合格）
old_r3 = """    if len(paragraphs) <= 1 and sentences:
        windows = [sentences[i:i + MAX_SENTENCES_PER_PARA + 1]
                   for i in range(0, max(1, len(sentences) - MAX_SENTENCES_PER_PARA), MAX_SENTENCES_PER_PARA)]
        long_para = [w for w in windows if len(w) > MAX_SENTENCES_PER_PARA]
    else:
        long_para = [p for p in paragraphs if len(split_sentences(p)) > MAX_SENTENCES_PER_PARA]
    if long_para:
        issues.append({"rule": "R3 一段 ≤3 句", "detail": f"{len(long_para)} 处超长（最长 {max(len(split_sentences(p)) for p in long_para)} 句）"})"""
new_r3 = """    warnings: list[dict] = []
    if len(paragraphs) <= 1:
        longest_run = len(sentences)
        if longest_run > MAX_SENTENCES_PER_PARA * 3:
            warnings.append({"rule": "R3 排版建议每 3 句换行",
                             "detail": f"整篇 {longest_run} 句没分段（不影响内容，只影响审稿阅读）"})
    else:
        loose = [p for p in paragraphs if len(split_sentences(p)) > MAX_SENTENCES_PER_PARA * 2]
        if loose:
            warnings.append({"rule": "R3 排版建议每 3 句换行", "detail": f"{len(loose)} 段偏长"})"""
if old_r3 in text:
    text = text.replace(old_r3, new_r3, 1)
    print("R3 已降级为 warning")
else:
    print("R3 未命中")

# 3) 返回值带上 warnings
old_ret = """    return {
        "ok": not issues,
        "issues": issues,"""
new_ret = """    return {
        "ok": not issues,
        "issues": issues,
        "warnings": warnings,"""
if old_ret in text:
    text = text.replace(old_ret, new_ret, 1)
    print("返回值已带 warnings")

# 4) generate：先 backfill 再判定
old_gen = """        body = llm_chat(prompt + feedback, system="你是成熟的短剧解说作者，遵守硬规则。", temperature=0.9)
        body = (body or "").strip()"""
new_gen = """        body = llm_chat(prompt + feedback, system="你是成熟的短剧解说作者，遵守硬规则。", temperature=0.9)
        body = (body or "").strip()
        if body:
            available = []
            for tag in re.findall(r"@(b\\d+)", story_block):
                if tag not in available:
                    available.append(tag)
            body = backfill_beats(body, available)"""
if old_gen in text:
    text = text.replace(old_gen, new_gen, 1)
    print("generate 已接入 backfill")
else:
    print("generate 未命中")

P.write_text(text, encoding="utf-8")
print("written", len(text))
