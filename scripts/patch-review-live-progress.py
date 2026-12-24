"""给每个节点加「实时进度」：正在做什么、百分比、当前消息，写到 state.json 供进度条读。

之前每个节点只在跑完后写一次 state，前端只能看到 pending→running→done，
看不到"现在在第几集、第几次抽帧"。这里加一个 live()，节点内部随时调用。
"""

from __future__ import annotations

import pathlib

P = pathlib.Path(__file__).resolve().parents[1] / 'pipeline/review_flow.py'
text = P.read_text(encoding="utf-8")

if "def live(" in text:
    print("已有 live()，跳过")
    raise SystemExit(0)

# 1) 全局上下文 + live()
helper = '''
# ── 实时进度（给前端进度条用） ──────────────────────────────────────────────
_LIVE = {"runId": "", "stage": ""}


def live(percent: float, message: str, *, log_line: str = "") -> None:
    """把「当前进度 + 正在做什么」写进 state.json；失败不影响主流程。"""
    run_id = _LIVE.get("runId") or ""
    key = _LIVE.get("stage") or ""
    if not run_id or key not in STAGE_BY_KEY:
        return
    try:
        state = load_state(run_id)
        record = state["stages"][key]
        record["progress"] = max(0, min(100, round(float(percent), 1)))
        record["message"] = str(message)[:120]
        record["updatedAt"] = datetime.now().isoformat(timespec="seconds")
        if log_line:
            record.setdefault("log", []).append(str(log_line)[:200])
        save_state(state)
    except Exception:  # noqa: BLE001
        return


'''
anchor = "def action_start(spec: dict) -> dict:"
if anchor not in text:
    raise SystemExit("找不到 action_start")
text = text.replace(anchor, helper + anchor, 1)

# 2) action_stage 里设置上下文
old_stage = '''    record = state["stages"][key]
    if record["status"] == "running":
        raise RuntimeError("这一步正在跑")'''
new_stage = '''    record = state["stages"][key]
    if record["status"] == "running":
        raise RuntimeError("这一步正在跑")
    _LIVE["runId"], _LIVE["stage"] = run_id, key'''
if old_stage not in text:
    raise SystemExit("找不到 stage 运行前检查")
text = text.replace(old_stage, new_stage, 1)

old_done = '''    save_state(state)
    return {"ok": True, "runId": run_id, "stage": key, "state": public_state(state)}'''
new_done = '''    record["progress"] = 100.0
    record["message"] = "完成"
    _LIVE["runId"], _LIVE["stage"] = "", ""
    save_state(state)
    return {"ok": True, "runId": run_id, "stage": key, "state": public_state(state)}'''
if old_done in text:
    text = text.replace(old_done, new_done, 1)

# 3) 各节点插入 live() 调用
patches = [
    # asr：逐集
    ("""        for index, material in enumerate(materials, start=1):
            path = Path(material)""",
     """        for index, material in enumerate(materials, start=1):
            path = Path(material)
            live(100 * (index - 1) / max(1, len(materials)),
                 f"第 {index}/{len(materials)} 集：{path.name}", )"""),
    ("""                audio = extract_audio(str(path), cache_dir / f"{path.stem}.wav")
                body = asr_transcribe(audio, language=state.get("languageCode") or "zh")""",
     """                live(100 * (index - 1) / max(1, len(materials)) + 10 / max(1, len(materials)),
                     f"第 {index} 集：抽音频完成，正在语音识别…")
                audio = extract_audio(str(path), cache_dir / f"{path.stem}.wav")
                body = asr_transcribe(audio, language=state.get("languageCode") or "zh")"""),
    # proofread
    ("""    if not cues:
        raise RuntimeError("字幕里没有可解析的条目")""",
     """    if not cues:
        raise RuntimeError("字幕里没有可解析的条目")
    live(15, f"读到 {len(cues)} 条字幕，准备送模型校对")"""),
    ("""    fixed = data.get("lines")""",
     """    live(85, f"模型返回 {len(data.get('lines') or [])} 条，正在比对差异")
    fixed = data.get("lines")"""),
    # shots
    ("""    threshold = float(params.get("sceneThreshold") or state.get("sceneThreshold") or 0.3)
    started = time.time()""",
     """    threshold = float(params.get("sceneThreshold") or state.get("sceneThreshold") or 0.3)
    live(10, f"探测时长并按 scene>{threshold} 检测切点…")
    started = time.time()"""),
    ("""    if not shots:
        raise RuntimeError("没切出镜头")""",
     """    if not shots:
        raise RuntimeError("没切出镜头")
    live(90, f"切出 {len(shots)} 个镜头，写入镜头表")"""),
    # timeline：抽帧 + 视觉描述
    ("""    for shot in picked:
        mid = (shot["start"] + shot["end"]) / 2""",
     """    for position, shot in enumerate(picked, start=1):
        live(5 + 60 * (position - 1) / max(1, len(picked)), f"抽帧 {position}/{len(picked)}")
        mid = (shot["start"] + shot["end"]) / 2"""),
    ("""            for cursor in range(0, len(frames), batch):
                chunk = frames[cursor:cursor + batch]""",
     """            batch_total = max(1, (len(frames) + batch - 1) // batch)
            for cursor in range(0, len(frames), batch):
                live(70 + 25 * (cursor // batch) / batch_total,
                     f"视觉描述 第 {cursor // batch + 1}/{batch_total} 批")
                chunk = frames[cursor:cursor + batch]"""),
    # plot：事实卡 → 拆场 → 剧情
    ("""    facts = None
    use_facts = params.get("useFacts")""",
     """    live(5, "抽取人物/事件事实卡…")
    facts = None
    use_facts = params.get("useFacts")"""),
    ("""    started = time.time()
    plot = llm_chat(""",
     """    live(65, "写剧情分析（人物/冲突/分集事件链）…")
    started = time.time()
    plot = llm_chat("""),
    # copy：逐版
    ("""    for index, item in enumerate(styles, start=1):
        label = str(item).strip()""",
     """    for index, item in enumerate(styles, start=1):
        label = str(item).strip()
        live(100 * (index - 1) / max(1, len(styles)), f"第 {index}/{len(styles)} 版：{label or '默认'} 写稿…")"""),
]

for old, new in patches:
    if old in text:
        text = text.replace(old, new, 1)
    else:
        print("未命中：", old.strip().splitlines()[0][:50])

# 4) plot 里拆场那段的进度
text = text.replace(
    '''            on_log=log.append,
        )
        (out / "05b-story.json").write_text(''',
    '''            on_log=log.append,
        )
        live(55, f"拆场完成：{len(story.get('beats') or [])} 拍")
        (out / "05b-story.json").write_text(''', 1)

P.write_text(text, encoding="utf-8")
print("已加实时进度")
