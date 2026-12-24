"""把 story_graph / script_spec / timeline / bgm_map 接进审核流。

- 第 5 节点：剧情之后追加「拆场」→ 05b-story.json（人物/关系/beats/类型打分）
- 第 6 节点：改写稿方式 → 用 beats 当积木 + 硬规则自检 + 一轮修复；每版记 issues
- 新增 action plan：从选中文案 + story 排出 EDL(06-edl.csv/06-plan.json) + BGM(07-bgm.json)
"""

from __future__ import annotations

import pathlib

P = pathlib.Path(__file__).resolve().parents[1] / 'pipeline/review_flow.py'
text = P.read_text(encoding="utf-8")

if "05b-story.json" in text:
    print("已接线，跳过")
    raise SystemExit(0)

# ── 1) 第 5 节点：追加拆场 ────────────────────────────────────────────────
anchor = '''    if facts:
        try:
            import story_facts  # noqa: PLC0415

            plot = plot + "\\n\\n---\\n" + story_facts.render_facts_block(facts, limit_chars=6000)
        except Exception:  # noqa: BLE001
            pass'''
addition = anchor + '''

    # ② 拆场：把字幕变成可挂靠的 beats（时间码吸附到真实字幕边界）+ 类型 8 维打分
    story = None
    try:
        import story_graph  # noqa: PLC0415

        story = story_graph.extract(
            subtitles,
            pictures=[str(shot.get("picture")) for shot in (params.get("pictures") or [])][:8],
            llm=llm_json,
            drama=state.get("name") or "",
            genre_hint=state.get("genre") or "",
            on_log=log.append,
        )
        (out / "05b-story.json").write_text(
            json.dumps(story, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    except Exception as error:  # noqa: BLE001
        log.append(f"拆场失败（继续出剧情分析）：{type(error).__name__}: {error}")'''
if anchor not in text:
    raise SystemExit("找不到 plot 追加事实卡的位置")
text = text.replace(anchor, addition, 1)

# 摘要里带上 beats / 类型
old_summary = '''    summary.update({"字数": len(plot), "行数": len(plot.splitlines())})
    return summary, [str(target)], log'''
new_summary = '''    summary.update({"字数": len(plot), "行数": len(plot.splitlines())})
    if story:
        genre = (story.get("drama") or {}).get("genre") or {}
        summary.update({
            "分场 beats": len(story.get("beats") or []),
            "关系组": len(story.get("relations") or []),
            "强拍(≥4)": (story.get("coverage") or {}).get("strong"),
            "钩子拍": (story.get("coverage") or {}).get("hook"),
            "类型判定": f"{genre.get('primary')}（副 {genre.get('secondary')}）",
            "片头/停点": f"@{(story.get('drama') or {}).get('hook_beat')} → @{(story.get('drama') or {}).get('cliff_beat')}",
        })
    arts = [str(target)]
    if story:
        arts.append(str(out / "05b-story.json"))
    return summary, arts, log'''
if old_summary not in text:
    raise SystemExit("找不到 plot 摘要收尾")
text = text.replace(old_summary, new_summary, 1)

# ── 2) 第 6 节点：改用 script_spec 生成（带积木与自检） ───────────────────
old_copy = '''    styles = params.get("styles") or state.get("styles") or []
    if not styles:
        styles = [style] if style else [""]

    variants = []
    artifacts: list[str] = []
    started = time.time()
    for index, item in enumerate(styles, start=1):
        label = str(item).strip()
        variant_prompt = prompt
        if label:
            variant_prompt = prompt + f"\\n\\n口吻要求（本版）：{label}"
        body = llm_chat(variant_prompt, system="你是成熟的短剧解说文案作者。", temperature=0.95, timeout=300).strip()
        sentences = [s for s in re.split(r"[。！？!?\\n]+", body) if s.strip()]
        key = re.sub(r"[^0-9A-Za-z\\u4e00-\\u9fa5]+", "_", label)[:24] or f"v{index}"
        variant_file = out / f"06-copy-{key}.md"
        variant_file.write_text(body, encoding="utf-8")
        artifacts.append(str(variant_file))
        variants.append({
            "key": key,
            "style": label or "插件默认",
            "chars": len(re.sub(r"\\s+", "", body)),
            "sentences": len(sentences),
            "opening": (sentences[0][:60] + "。") if sentences else "",
            "ending": (sentences[-1][-40:] + "。") if sentences else "",
            "file": str(variant_file),
            "text": body,
        })
        log.append(f"  第 {index}/{len(styles)} 版（{label or '默认'}）：{variants[-1]['chars']} 字")
    log.append(f"多风格文案完成，用时 {time.time() - started:.1f}s")'''

new_copy = '''    styles = params.get("styles") or state.get("styles") or []
    if not styles:
        styles = [style] if style else [""]

    story_path = out / "05b-story.json"
    story = json.loads(story_path.read_text(encoding="utf-8")) if story_path.is_file() else None
    story_block = ""
    if story:
        import story_graph  # noqa: PLC0415

        story_block = story_graph.render_beat_block(story, limit=28)

    variants = []
    artifacts: list[str] = []
    started = time.time()
    for index, item in enumerate(styles, start=1):
        label = str(item).strip()
        try:
            import script_spec  # noqa: PLC0415

            outcome = script_spec.generate(
                lambda prompt_text, system="", temperature=0.9: llm_chat(
                    prompt_text, system=system, temperature=temperature, timeout=300
                ),
                story_block=story_block + (f"\\n\\n口吻要求：{label}" if label else ""),
                style=label,
                technique=str(params.get("technique") or state.get("technique") or ""),
                word_count=int(state.get("wordCount") or 500),
                target_chars=int(state.get("wordCount") or 500),
                attempts=2,
            )
            body = outcome["text"]
            check = outcome["check"]
            tries = outcome["tries"]
        except Exception as error:  # noqa: BLE001
            log.append(f"  第 {index} 版走规格引擎失败，回退直出：{type(error).__name__}: {error}")
            body = llm_chat(prompt, system="你是成熟的短剧解说文案作者。", temperature=0.95, timeout=300).strip()
            check, tries = {"ok": False, "issues": [{"rule": "回退", "detail": str(error)}], "stats": {}}, 1
        sentences = [s for s in re.split(r"[。！？!?\\n]+", body) if s.strip()]
        key = re.sub(r"[^0-9A-Za-z\\u4e00-\\u9fa5]+", "_", label)[:24] or f"v{index}"
        variant_file = out / f"06-copy-{key}.md"
        variant_file.write_text(body, encoding="utf-8")
        artifacts.append(str(variant_file))
        variants.append({
            "key": key,
            "style": label or "插件默认",
            "chars": len(re.sub(r"\\s+", "", body)),
            "sentences": len(sentences),
            "opening": (sentences[0][:60] + "。") if sentences else "",
            "ending": (sentences[-1][-40:] + "。") if sentences else "",
            "issues": check.get("issues") or [],
            "pass": bool(check.get("ok")),
            "tries": tries,
            "stats": check.get("stats") or {},
            "file": str(variant_file),
            "text": body,
        })
        log.append(f"  第 {index}/{len(styles)} 版（{label or '默认'}）：{variants[-1]['chars']} 字，"
                   f"规则 {'全过' if check.get('ok') else f'剩 {len(check.get(chr(105)+chr(115)+chr(115)+chr(117)+chr(101)+chr(115)) or [])} 条'}，{tries} 稿")
    log.append(f"多风格文案完成，用时 {time.time() - started:.1f}s")'''
if old_copy not in text:
    raise SystemExit("找不到 stage_copy 生成段")
text = text.replace(old_copy, new_copy, 1)

# 摘要加"规则通过率"
old_cs = '''    summary = {
        "版本数": len(variants),'''
new_cs = '''    summary = {
        "版本数": len(variants),
        "规则全过": sum(1 for item in variants if item.get("pass")),'''
if old_cs not in text:
    raise SystemExit("找不到 copy 摘要")
text = text.replace(old_cs, new_cs, 1)

# ── 3) 新增 action plan ───────────────────────────────────────────────────
anchor_state = "def action_state(spec: dict) -> dict:"
plan_fn = '''def action_plan(spec: dict) -> dict:
    """把选中的文案排成 EDL：CLIP/COVER 时间轴 + 8 条验收 + BGM 建议。"""
    run_id = spec.get("runId") or ""
    state = load_state(run_id)
    out = run_dir(run_id)
    manifest = out / "06-copy.json"
    if not manifest.is_file():
        raise RuntimeError("先跑第 6 步「生成解说文案」")
    variants = json.loads(manifest.read_text(encoding="utf-8"))
    want = str(spec.get("style") or "").strip()
    chosen = next((item for item in variants if item.get("style") == want), variants[0])
    body = chosen.get("text") or ""

    story_path = out / "05b-story.json"
    story = json.loads(story_path.read_text(encoding="utf-8")) if story_path.is_file() else {"beats": []}

    import bgm_map  # noqa: PLC0415
    import timeline  # noqa: PLC0415

    lines = timeline.split_lines(body)
    ratio = float(spec.get("originalRatio") or state.get("originalRatio") or 45) / 100.0
    plan = timeline.build_edl(lines, story, target_ratio=ratio,
                              rate=float(spec.get("rate") or 4.06))
    checks = timeline.check_edl(plan, story)
    csv_text = timeline.to_csv(plan)

    (out / "06-edl.csv").write_text(csv_text, encoding="utf-8-sig")
    (out / "06-plan.json").write_text(
        json.dumps({"plan": plan, "checks": checks, "style": chosen.get("style")},
                   ensure_ascii=False, indent=2), encoding="utf-8")

    drama = story.get("drama") or {}
    genre = drama.get("genre") or {}
    bgm = bgm_map.pick(genre.get("scores"), primary=genre.get("primary") or "",
                       secondary=genre.get("secondary") or "")
    cues = bgm_map.cues_for(story)
    (out / "07-bgm.json").write_text(
        json.dumps({"patch": bgm["patch"], "note": bgm["note"], "cues": cues},
                   ensure_ascii=False, indent=2), encoding="utf-8")

    return {
        "ok": all(item["ok"] for item in checks),
        "runId": run_id,
        "style": chosen.get("style"),
        "total": plan["total"],
        "original": plan["original"],
        "ratio": plan["ratio"],
        "targetRatio": plan["targetRatio"],
        "rows": len(plan["rows"]),
        "checks": checks,
        "bgm": bgm["note"],
        "edl": str(out / "06-edl.csv"),
    }


''' + anchor_state
text = text.replace(anchor_state, plan_fn, 1)

old_actions = '''           "reset": action_reset, "state": action_state, "list": action_list,
           "apply": action_apply}'''
new_actions = '''           "reset": action_reset, "state": action_state, "list": action_list,
           "apply": action_apply, "plan": action_plan}'''
if old_actions not in text:
    raise SystemExit("找不到 ACTIONS")
text = text.replace(old_actions, new_actions, 1)

P.write_text(text, encoding="utf-8")
print("review_flow 已接入 story_graph / script_spec / timeline / bgm_map")
