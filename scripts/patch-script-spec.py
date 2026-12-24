"""收紧写稿规则：R3 滑窗判定、每句挂 beat、字数硬上限 + 更具体的修复反馈。"""

from __future__ import annotations

import pathlib

P = pathlib.Path(__file__).resolve().parents[1] / 'pipeline/script_spec.py'
text = P.read_text(encoding="utf-8")

# 1) R3：没有空行时按 3 句滑窗判，避免整篇当一段误报
old_r3 = """    long_para = [p for p in paragraphs if len(split_sentences(p)) > MAX_SENTENCES_PER_PARA]
    if long_para:
        issues.append({"rule": "R3 一段 ≤3 句", "detail": f"{len(long_para)} 段超长，最长 {max(len(split_sentences(p)) for p in long_para)} 句"})"""
new_r3 = """    if len(paragraphs) <= 1 and sentences:
        windows = [sentences[i:i + MAX_SENTENCES_PER_PARA + 1]
                   for i in range(0, max(1, len(sentences) - MAX_SENTENCES_PER_PARA), MAX_SENTENCES_PER_PARA)]
        long_para = [w for w in windows if len(w) > MAX_SENTENCES_PER_PARA]
    else:
        long_para = [p for p in paragraphs if len(split_sentences(p)) > MAX_SENTENCES_PER_PARA]
    if long_para:
        issues.append({"rule": "R3 一段 ≤3 句", "detail": f"{len(long_para)} 处超长（最长 {max(len(split_sentences(p)) for p in long_para)} 句）"})"""
if old_r3 in text:
    text = text.replace(old_r3, new_r3, 1)
    print("R3 已改滑窗")
else:
    print("R3 未命中（可能已改）")

# 2) prompt：第 5 条强化 + 排版/字数硬约束
old_p5 = """        "5) 写稿时用积木当材料：**只从下面 beats 里取材**，每句末尾用 `@bXX` 标注它对应的那一拍；",
        "   过渡/评论/反问这类挂不上的句子不要标，也别硬编剧情。","""
new_p5 = """        "5) 写稿时用积木当材料：**只从下面 beats 里取材**；**每一句结尾都必须挂 `@bXX`**，",
        "   过渡/评论句挂它承接的那一拍，禁止留空、禁止硬编剧情。",
        f"5b) 排版与字数：每 3 句换一行（空行分段）；总字数硬上限 {word_count} 字，超了就删重复的情绪句。","""
if old_p5 in text:
    text = text.replace(old_p5, new_p5, 1)
    print("prompt 第 5 条已强化")
else:
    print("prompt 第 5 条未命中")

# 3) 修复反馈更具体
old_fb = """        feedback = "\\n\\n上一版有这些问题，逐条修掉后重写一份（不要解释，直接给稿子）：\\n" + "\\n".join("""
new_fb = """        feedback = ("\\n\\n上一版有这些问题，逐条修掉后重写一份（不要解释，直接给稿子）。"
                    f"字数必须压到 {target_chars or word_count} 字以内；每句都要有 @bXX；每 3 句换行：\\n") + "\\n".join("""
if old_fb in text:
    text = text.replace(old_fb, new_fb, 1)
    print("修复反馈已改")
else:
    print("修复反馈未命中")

P.write_text(text, encoding="utf-8")
print("written", len(text))
