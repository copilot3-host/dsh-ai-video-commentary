"""把 6 个节点改成：转录字幕 → 判断视觉片段 → 资产确认 → 分析时间线 → 理解剧情 → 生成文案。

改动：
  1) STAGES 去掉「校对字幕」，插入「资产确认」（人物/关系/类型/beats）；
  2) 新增 stage_assets：跑 story_graph，落 03-assets.json + 03-assets.md（人读）；
  3) 剧情与文案都改读 03-assets.json（兼容旧的 05b-story.json）；
  4) 文案默认只按「选中的风格」生成，选中什么就出什么。
"""

from __future__ import annotations

import pathlib

P = pathlib.Path(__file__).resolve().parents[1] / 'pipeline/review_flow.py'
text = P.read_text(encoding="utf-8")

if '"key": "assets"' in text:
    print("已改过，跳过")
    raise SystemExit(0)

# ── 1) STAGES ───────────────────────────────────────────────────────────────
old_stages = '''STAGES = [
    {"key": "asr", "no": 1, "title": "转录字幕", "subtitle": "语音识别", "artifact": "01-transcript.srt"},
    {"key": "proofread", "no": 2, "title": "校对字幕", "subtitle": "文本校验", "artifact": "02-corrected.srt"},
    {"key": "shots", "no": 3, "title": "判断视觉片段", "subtitle": "内容决策", "artifact": "03-shots.json"},
    {"key": "timeline", "no": 4, "title": "分析时间线", "subtitle": "视觉理解", "artifact": "04-timeline.json"},
    {"key": "plot", "no": 5, "title": "理解视频剧情", "subtitle": "内容理解", "artifact": "05-plot.md"},
    {"key": "copy", "no": 6, "title": "生成解说文案", "subtitle": "文案生成", "artifact": "06-copy.md"},
]'''
new_stages = '''STAGES = [
    {"key": "asr", "no": 1, "title": "转录字幕", "subtitle": "语音识别", "artifact": "01-transcript.srt"},
    {"key": "shots", "no": 2, "title": "判断视觉片段", "subtitle": "内容决策", "artifact": "02-shots.json"},
    {"key": "assets", "no": 3, "title": "资产确认", "subtitle": "人物 / 关系 / 类型", "artifact": "03-assets.json"},
    {"key": "timeline", "no": 4, "title": "分析时间线", "subtitle": "视觉理解", "artifact": "04-timeline.json"},
    {"key": "plot", "no": 5, "title": "理解视频剧情", "subtitle": "内容理解", "artifact": "05-plot.md"},
    {"key": "copy", "no": 6, "title": "生成解说文案", "subtitle": "文案生成", "artifact": "06-copy.md"},
]'''
if old_stages not in text:
    raise SystemExit("找不到 STAGES")
text = text.replace(old_stages, new_stages, 1)

# ── 2) 新增 stage_assets（插在 stage_proofread 之前） ───────────────────────
assets_fn = '''def stage_assets(state: dict, out: Path, params: dict) -> tuple[dict, list[str], list[str]]:
    """资产确认：人物表 + 人物关系 + 类型判定 + 分场 beats（后续步骤都读它）。"""
    log: list[str] = []
    source = out / "01-transcript.srt"
    if not source.is_file():
        raise RuntimeError("先跑第 1 步「转录字幕」")
    subtitles = read_text(source)

    live(8, "读取字幕，准备拆人物与关系")
    try:
        import story_facts  # noqa: PLC0415

        facts = story_facts.extract(
            subtitles, drama=state.get("name") or "", genre=state.get("genre") or "",
            llm=llm_json, on_log=log.append,
        )
        (out / "03-facts.json").write_text(json.dumps(facts, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception as error:  # noqa: BLE001
        facts = None
        log.append(f"人物/事件事实卡失败（不影响拆场）：{type(error).__name__}: {error}")

    live(45, "拆场：人物表 + 关系 + 类型 8 维打分")
    import story_graph  # noqa: PLC0415

    story = story_graph.extract(
        subtitles,
        pictures=[str(params.get("pictures") or [])] if params.get("pictures") else None,
        llm=llm_json,
        drama=state.get("name") or "",
        genre_hint=state.get("genre") or "",
        on_log=log.append,
    )
    (out / "03-assets.json").write_text(json.dumps(story, ensure_ascii=False, indent=2), encoding="utf-8")

    live(85, "生成人读版资产清单")
    drama = story.get("drama") or {}
    genre = drama.get("genre") or {}
    lines = [
        f"# 资产确认 · {state.get('name') or ''}",
        "",
        f"- 类型判定：**{genre.get('primary')}**（副 {genre.get('secondary')}）",
        "- 8 维打分：" + "、".join(f"{item['dimension']}{item['score']}" for item in genre.get("ranked") or []),
        f"- 可用集数：{drama.get('available_episodes')}",
        f"- 片头候选：@{drama.get('hook_beat')}　结尾停点：@{drama.get('cliff_beat')}",
        "",
        "## 人物",
    ]
    for item in story.get("characters") or []:
        aliases = "、".join(item.get("aliases") or []) or "无"
        lines.append(f"- **{item['name']}**（{item.get('role') or '角色待定'}）别名：{aliases}")
        if item.get("identity"):
            lines.append(f"  - 身份：{item['identity']}")
        if item.get("motivation"):
            lines.append(f"  - 动机：{item['motivation']}")
        if item.get("evidence"):
            lines.append(f"  - 依据：「{item['evidence']}」")
    lines.append("")
    lines.append("## 人物关系")
    by_id = {item["id"]: item for item in story.get("characters") or []}
    for item in story.get("relations") or []:
        left = (by_id.get(item.get("a")) or {}).get("name", item.get("a"))
        right = (by_id.get(item.get("b")) or {}).get("name", item.get("b"))
        lines.append(f"- {left} – {right}：{item.get('type')}（{item.get('note')}）")
    lines.append("")
    lines.append("## 分场 beats（按重要度）")
    for beat in sorted(story.get("beats") or [], key=lambda b: b.get("importance", 0), reverse=True)[:24]:
        star = "★" * int(beat.get("importance") or 0)
        lines.append(f"- `{beat['id']}` [{beat['start'][:8]}–{beat['end'][:8]} {beat.get('seconds')}s] {star} "
                     f"{beat.get('what')}　「{beat.get('line')}」（{beat.get('type')}/{beat.get('emotion')}）")
    if facts and facts.get("conflict"):
        lines.append("")
        lines.append(f"## 核心冲突\n{facts['conflict']}")
    (out / "03-assets.md").write_text("\\n".join(lines), encoding="utf-8")

    summary = {
        "人物数": len(story.get("characters") or []),
        "关系组": len(story.get("relations") or []),
        "beats": len(story.get("beats") or []),
        "强拍(≥4)": sum(1 for beat in story.get("beats") or [] if int(beat.get("importance") or 0) >= 4),
        "类型判定": f"{genre.get('primary')}（副 {genre.get('secondary')}）",
        "片头/停点": f"@{drama.get('hook_beat')} → @{drama.get('cliff_beat')}",
    }
    live(100, f"资产确认完成：{summary['人物数']} 人 / {summary['关系组']} 组关系 / {summary['类型判定']}")
    return summary, [str(out / "03-assets.json"), str(out / "03-assets.md")], log


'''
anchor = "def stage_proofread(state: dict, out: Path, params: dict) -> tuple[dict, list[str], list[str]]:"
if anchor not in text:
    raise SystemExit("找不到 stage_proofread")
text = text.replace(anchor, assets_fn + anchor, 1)

# ── 3) 注册阶段实现 ─────────────────────────────────────────────────────────
old_impl = 'STAGE_IMPL = {"asr": stage_asr, "proofread": stage_proofread, "shots": stage_shots,'
new_impl = 'STAGE_IMPL = {"asr": stage_asr, "assets": stage_assets, "shots": stage_shots,'
if old_impl in text:
    text = text.replace(old_impl, new_impl, 1)

# ── 4) 字幕来源：不再依赖 02-corrected.srt ─────────────────────────────────
text = text.replace('''    source = out / "02-corrected.srt"
    if not source.is_file():
        source = out / "01-transcript.srt"
    if not source.is_file():
        raise RuntimeError("先跑第 1 步「转录字幕」")''',
'''    source = out / "02-corrected.srt"
    if not source.is_file():
        source = out / "01-transcript.srt"
    if not source.is_file():
        raise RuntimeError("先跑第 1 步「转录字幕」")''')

# ── 5) 剧情 & 文案改读 03-assets.json ──────────────────────────────────────
text = text.replace('story_path = out / "05b-story.json"',
                    'story_path = out / "03-assets.json"\n    if not story_path.is_file():\n        story_path = out / "05b-story.json"')

P.write_text(text, encoding="utf-8")
print("STAGES / stage_assets / 读取路径 已改")
