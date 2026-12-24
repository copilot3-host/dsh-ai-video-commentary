"""修复已生成项目的断句：把被硬切开的句中行并回整句，再用新规则重新分句。

用法：python repair_script.py <项目 output 目录>

只动 output/script.json 与 output/script_review.json（都会先备份 .bak-before-repair）。
不重新调用模型、不重跑 ASR：内容不变，只是断句回到该断的地方。
"""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import drama_profile as D  # noqa: E402
import runner as R  # noqa: E402

SENTENCE_END = "。！？!?…"


def merge_broken_lines(lines: list[dict], limit: int = D.LINE_MAX_CHARS) -> list[dict]:
    """把「行尾没有句末标点」的行并到下一行——那是老代码硬切出来的痕迹。

    老代码有两种下刀方式：
      · 在逗号处切，然后 rstrip 把逗号吞了 → 行长度通常 < limit；
      · 找不到标点就按字数硬切 → 行长度正好等于 limit。
    所以合回时：长度正好等于 limit 的直接拼（原本就没标点），
    短于 limit 的在接缝处补回一个逗号，恢复原来的停顿。
    """
    merged: list[dict] = []
    buffer: dict | None = None
    for line in lines:
        text = str(line.get("text") or "").strip()
        if not text:
            continue
        if buffer is None:
            buffer = dict(line)
            buffer["text"] = text
        else:
            piece = str(buffer.get("text") or "")
            separator = "" if len(piece) >= limit else "，"
            buffer["text"] = piece + separator + text
            if line.get("punch"):
                buffer["punch"] = True
            if line.get("beat"):
                buffer["beat"] = line["beat"]
        if buffer["text"][-1] in SENTENCE_END or buffer["text"][-1] in "。！？!?":
            merged.append(dict(buffer))
            buffer = None
    if buffer is not None:
        merged.append(dict(buffer))
    return merged


def main() -> int:
    out = Path(sys.argv[1])
    script_path = out / "script.json"
    review_path = out / "script_review.json"
    script = json.loads(script_path.read_text(encoding="utf-8"))
    before = [str(item.get("text") or "") for item in script.get("lines") or []]
    broken = sum(1 for text in before[:-1] if text and text[-1] not in SENTENCE_END)
    print(f"原始 {len(before)} 行，其中 {broken} 行行尾没有句末标点（被硬切）")

    sentences = merge_broken_lines(script.get("lines") or [])
    print(f"并回整句：{len(before)} 行 → {len(sentences)} 句")

    # 流水句（合并后仍然没有句末标点）交给模型补标点：只加标点，不动字
    model = ""
    project_file = out.parent / "project.json"
    if project_file.exists():
        try:
            model = str((json.loads(project_file.read_text(encoding="utf-8")).get("config") or {}).get("model") or "")
        except Exception:  # noqa: BLE001
            model = ""
    if model:
        sentences, punct = R.punctuate_runon_lines(sentences, model)
        print(f"补标点：{punct} 句（模型 {model}）")
    else:
        print("没读到项目模型，跳过补标点")

    for item in sentences[:6]:
        print("   ·", item["text"])

    pieces = D.split_long_lines(sentences, limit=D.LINE_MAX_CHARS)
    print(f"按新规则重新分句：{len(sentences)} 句 → {len(pieces)} 条字幕")
    sample = [p["text"] for p in pieces if "挪挪" in p["text"] or "猪圈话说" in p["text"] or "客客气气" in p["text"]]
    if sample:
        print("示例：", sample)

    leftover = [p["text"] for p in pieces[:-1] if p["text"] and p["text"][-1] not in "，,；;：:、。！？!?…"]
    print(f"新分句里行尾无标点的残留：{len(leftover)} 条")
    for text in leftover[:5]:
        print("   ×", text)

    shutil.copy(script_path, script_path.with_suffix(".json.bak-before-repair"))
    script["lines"] = pieces
    script["chars"] = sum(len(str(p.get("text") or "")) for p in pieces)
    script_path.write_text(json.dumps(script, ensure_ascii=False, indent=2), encoding="utf-8")

    if review_path.exists():
        review = json.loads(review_path.read_text(encoding="utf-8"))
        shutil.copy(review_path, review_path.with_suffix(".json.bak-before-repair"))
        review["lines"] = [str(item.get("text") or "") for item in sentences]
        review_path.write_text(json.dumps(review, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"script_review.json 已同步为 {len(sentences)} 句")

    print("完成（原文件已备份为 *.json.bak-before-repair）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
