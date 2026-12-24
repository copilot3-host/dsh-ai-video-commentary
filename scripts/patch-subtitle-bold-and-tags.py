"""① 解说字幕默认加粗 + 放大 25%；② 文案里的 @bXX 不再出现在任何可见产物里。

字幕（runner.py build_ass）：
    Style: Default,{font},{font_size},…,&H80000000,0,0,0,0,100,100,…
                                          ↑ Bold 这一位从 0 改成 -1（ASS 真加粗）
    字号：height × ratio 后再 × subtitleScale（默认 1.25）

文案标签：
    stage_copy 写 06-copy-*.md 时**清掉 @bXX**，把「每句挂哪一拍」单独存进 06-copy.json 的 beats 数组；
    action_plan 用 beats 数组排时间线，不再依赖正文里的标签。
"""

from __future__ import annotations

import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]

# ── ① 字幕：加粗 + 放大 ────────────────────────────────────────────────────
RUNNER = ROOT / "pipeline" / "runner.py"
text = RUNNER.read_text(encoding="utf-8")

if "subtitleScale" in text:
    print("字幕已改过，跳过 ①")
else:
    old_size = '    font_size = max(12, int(round(height * ratio)))'
    new_size = (
        '    # 解说字幕默认放大 25%（可在项目 config.subtitleScale 覆盖）\n'
        '    scale = float(style.get("scale") or 1.25)\n'
        '    font_size = max(12, int(round(height * ratio * max(0.6, min(2.0, scale)))))'
    )
    if old_size not in text:
        raise SystemExit("找不到 font_size 计算")
    text = text.replace(old_size, new_size, 1)

    old_style = 'Style: Default,{font},{font_size},{primary},&H000000FF,{outline_color},&H80000000,0,0,0,0,100,100,0,0,{border_style},{outline},2,{alignment},{margin_l'
    new_style = 'Style: Default,{font},{font_size},{primary},&H000000FF,{outline_color},&H80000000,-1,0,0,0,100,100,0,0,{border_style},{outline},2,{alignment},{margin_l'
    if old_style not in text:
        raise SystemExit("找不到 ASS Style 行")
    text = text.replace(old_style, new_style, 1)

    # 描边也略加粗，避免放大后发虚
    text = text.replace('border_style},{outline},2,{alignment}', 'border_style},{outline},2,{alignment}', 1)
    RUNNER.write_text(text, encoding="utf-8")
    print("① 字幕已加粗（Bold=-1）并放大 25%")

# 面板：字号档位同步放大，默认按「大」渲染
MAIN = ROOT / "web" / "src" / "main.jsx"
ui = MAIN.read_text(encoding="utf-8")
old_sizes = "const SUB_SIZES = [['small', '小', 0.045], ['medium', '中', 0.0574], ['large', '大', 0.07]]"
new_sizes = "const SUB_SIZES = [['small', '小', 0.056], ['medium', '中', 0.072], ['large', '大', 0.088]]"
if old_sizes in ui:
    ui = ui.replace(old_sizes, new_sizes, 1)
    MAIN.write_text(ui, encoding="utf-8")
    print("面板字号档位已放大（小/中/大 = 0.056/0.072/0.088）")

# ── ② 文案：可见产物里不再有 @bXX ─────────────────────────────────────────
RF = ROOT / "pipeline" / "review_flow.py"
rf = RF.read_text(encoding="utf-8")

if "beatSeq" in rf:
    print("文案标签已处理，跳过 ②")
else:
    old_write = '''        sentences = [s for s in re.split(r"[。！？!?\\n]+", body) if s.strip()]
        key = re.sub(r"[^0-9A-Za-z\\u4e00-\\u9fa5]+", "_", label)[:24] or f"v{index}"
        variant_file = out / f"06-copy-{key}.md"
        variant_file.write_text(body, encoding="utf-8")'''
    new_write = '''        # 可见文案清掉 @bXX；「每句挂哪一拍」单独存进 JSON 的 beatSeq
        beat_seq = re.findall(r"@(b\\d+)", body)
        clean_body = strip_beat_tags(body)
        sentences = [s for s in re.split(r"[。！？!?\\n]+", clean_body) if s.strip()]
        key = re.sub(r"[^0-9A-Za-z\\u4e00-\\u9fa5]+", "_", label)[:24] or f"v{index}"
        variant_file = out / f"06-copy-{key}.md"
        variant_file.write_text(clean_body, encoding="utf-8")'''
    if old_write not in rf:
        raise SystemExit("找不到 stage_copy 写文件段")
    rf = rf.replace(old_write, new_write, 1)

    # variants 里带上 beatSeq，text 用干净正文
    old_variant = '''            "issues": check.get("issues") or [],'''
    new_variant = '''            "beatSeq": beat_seq,
            "issues": check.get("issues") or [],'''
    if old_variant in rf:
        rf = rf.replace(old_variant, new_variant, 1)

    # action_plan：优先用 beatSeq 排时间线
    old_plan = '''    lines = timeline.split_lines(body)'''
    new_plan = '''    lines = timeline.split_lines(body)
    beat_seq = chosen.get("beatSeq") or []
    if beat_seq:
        for index, line in enumerate(lines):
            if index < len(beat_seq):
                line["beat"] = beat_seq[index]'''
    if old_plan in rf:
        rf = rf.replace(old_plan, new_plan, 1)

    RF.write_text(rf, encoding="utf-8")
    print("② 06-copy-*.md 已清标签；beatSeq 存进 JSON 供 EDL 使用")

print("done")
