"""生成后处理：自动分段（段间空行）+ 清理残句 + 扩充判断词，解决 R19/R15。"""
from __future__ import annotations

import pathlib

P = pathlib.Path(__file__).resolve().parents[1] / 'pipeline/script_spec.py'
text = P.read_text(encoding="utf-8")

# ── 1) 分段 + 清理 ──────────────────────────────────────────────────────
if "def ensure_paragraphs(" not in text:
    helper = '''def ensure_paragraphs(body: str, per_paragraph: int = 4) -> str:
    """把没分段的正文按每 N 句一段补空行；顺手清掉只有标点的残句。"""
    sentences = [s.strip() for s in re.split(r"(?<=[。！？!?])\\s*", body or "") if s.strip()]
    sentences = [s for s in sentences if re.search(r"[\\u4e00-\\u9fa5A-Za-z0-9]", s)]
    if not sentences:
        return body
    paragraphs = [p for p in re.split(r"\\n\\s*\\n", body or "") if p.strip()]
    if len(paragraphs) >= 3:
        return body.strip()
    lines: list[str] = []
    for index, sentence in enumerate(sentences):
        lines.append(sentence)
        if (index + 1) % per_paragraph == 0 and index != len(sentences) - 1:
            lines.append("")
    return "\\n".join(lines).strip()


'''
    anchor = "def generate("
    text = text.replace(anchor, helper + anchor, 1)

old_body = '''        summary, body = parse_output(body or "")
        body = (body or "").strip()'''
new_body = '''        summary, body = parse_output(body or "")
        body = ensure_paragraphs((body or "").strip())'''
if old_body not in text:
    raise SystemExit("找不到 parse_output 调用")
text = text.replace(old_body, new_body, 1)

# ── 2) 判断词再扩 ───────────────────────────────────────────────────────
old_judge = '''    "怎么敢", "难道", "不是", "而是", "这就是", "等于", "划算", "亏", "赚",'''
new_judge = '''    "怎么敢", "难道", "不是", "而是", "这就是", "等于", "划算", "亏", "赚",
    "真相", "越", "等这", "等的就是", "只说了", "没吵", "咽得下", "凭什么", "谁信",'''
if old_judge in text:
    text = text.replace(old_judge, new_judge, 1)

P.write_text(text, encoding="utf-8")
print("已加 ensure_paragraphs + 扩充判断词")
