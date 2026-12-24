"""生成结果解析 + 新增 R18/R19/R20 校验：
   R18 结尾必须留悬念/提问
   R19 正文至少 3 段（段间空行，便于剪辑分段）
   R20 首句不许是"今天讲/这部剧/故事发生在"
"""

from __future__ import annotations

import pathlib

P = pathlib.Path(__file__).resolve().parents[1] / 'pipeline/script_spec.py'
text = P.read_text(encoding="utf-8")

# ── 1) 解析「【题材】+ 正文」 ─────────────────────────────────────────────
if "def parse_output(" not in text:
    helper = '''def parse_output(raw: str) -> tuple[str, str]:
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
    body = "\\n".join(kept).lstrip("\\n").strip()
    return summary, body


'''
    anchor = "def generate("
    if anchor not in text:
        raise SystemExit("找不到 generate")
    text = text.replace(anchor, helper + anchor, 1)

# ── 2) generate 里拆出 summary ────────────────────────────────────────────
old_gen = '''        body = llm_chat(prompt + feedback, system="你是成熟的短剧解说作者，遵守硬规则。", temperature=0.9)
        body = (body or "").strip()'''
new_gen = '''        body = llm_chat(prompt + feedback, system="你是抖音头部短剧解说作者，遵守硬规则。", temperature=0.9)
        summary, body = parse_output(body or "")
        body = (body or "").strip()'''
if old_gen not in text:
    raise SystemExit("找不到 llm 调用")
text = text.replace(old_gen, new_gen, 1)

old_rec = '''        record = {"text": body, "check": result, "tries": index + 1}'''
new_rec = '''        record = {"text": body, "summary": summary, "check": result, "tries": index + 1}'''
if old_rec not in text:
    raise SystemExit("找不到 record")
text = text.replace(old_rec, new_rec, 1)

text = text.replace('best = {"text": "", "check": None, "tries": 0}',
                    'best = {"text": "", "summary": "", "check": None, "tries": 0}', 1)

# ── 3) R18/R19/R20 ───────────────────────────────────────────────────────
old_tail = '''    # R17：他/她 使用过度'''
new_tail = '''    # R18：结尾必须留悬念/提问（提升互动）
    if sentences:
        last = sentences[-1]
        if not (("？" in body[-40:]) or any(word in last for word in
                ("吗", "呢", "吧", "你觉得", "换成你", "你猜", "下一集", "后面", "能不能"))):
            issues.append(("R18 结尾悬念", f"结尾没有提问或留扣：{last[:16]}"))

    # R19：正文至少 3 段（段间空行，剪辑要分段）
    paragraphs = [p for p in re.split(r"\\n\\s*\\n", body) if p.strip()]
    if len(paragraphs) < 3:
        issues.append(("R19 段落结构", f"只有 {len(paragraphs)} 段，至少要 3 段（段间空行）"))

    # R20：首句不许是划走句
    if sentences:
        head = sentences[0].strip()
        if any(head.startswith(bad) for bad in ("今天", "这部", "故事发生", "给大家")):
            issues.append(("R20 开头", f"首句是划走句：{head[:16]}"))

    # R17：他/她 使用过度'''
if old_tail not in text:
    raise SystemExit("找不到 R17 锚点")
text = text.replace(old_tail, new_tail, 1)

P.write_text(text, encoding="utf-8")
print("已加 parse_output + R18/R19/R20")
