"""修「没拆出任何 beat」：分块更细 + max_tokens + 失败重试 + 事实卡兜底。

根因：18 集 11144 字被切成 1 大块丢给模型，要求它一次吐几十拍 → 输出被截断/解析失败，
      run_chunk 把异常吞掉 → merged.beats 为空 → 报"没拆出任何 beat"（看不到真实原因）。

改法：
  1) story_graph 分块 6000 字、每块明确"最多 12 拍"；
  2) llm_json 支持 max_tokens；json 模式请求带上（避免长输出被截）；
  3) run_chunk 失败重试 1 次（temperature 0），仍失败则记录错误；
  4) 全空时抛错带上第一条真实原因；
  5) stage_assets 兜底：story 拆不出来就用 03-facts.json 的 beats + 字幕反查时间码合成 story。
"""

from __future__ import annotations

import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]

# ── A. review_flow.llm_json 支持 max_tokens ───────────────────────────────
RF = ROOT / "pipeline" / "review_flow.py"
rf = RF.read_text(encoding="utf-8")

if "max_tokens" not in rf:
    rf = rf.replace(
        '''def llm_chat(prompt: str, *, system: str = "", json_mode: bool = False,
             temperature: float = 0.3, model: str = "", timeout: int = 240) -> str:''',
        '''def llm_chat(prompt: str, *, system: str = "", json_mode: bool = False,
             temperature: float = 0.3, model: str = "", timeout: int = 240,
             max_tokens: int | None = None) -> str:''',
        1,
    )
    rf = rf.replace(
        '''    if json_mode:
        payload["response_format"] = {"type": "json_object"}''',
        '''    if json_mode:
        payload["response_format"] = {"type": "json_object"}
    if max_tokens:
        payload["max_tokens"] = int(max_tokens)''',
        1,
    )
    rf = rf.replace(
        '''def llm_json(prompt: str, *, system: str = "", temperature: float = 0.2, model: str = "",
             timeout: int = 240) -> dict:''',
        '''def llm_json(prompt: str, *, system: str = "", temperature: float = 0.2, model: str = "",
             timeout: int = 240, max_tokens: int | None = 4096) -> dict:''',
        1,
    )
    rf = rf.replace(
        '''    raw = llm_chat(prompt, system=system, json_mode=True, temperature=temperature,
                   model=model, timeout=timeout).strip()''',
        '''    raw = llm_chat(prompt, system=system, json_mode=True, temperature=temperature,
                   model=model, timeout=timeout, max_tokens=max_tokens).strip()''',
        1,
    )
    RF.write_text(rf, encoding="utf-8")
    print("A. llm_json 支持 max_tokens")

# ── B. story_graph：更细分块 + 重试 + 错误可见 + 事实卡兜底 ────────────────
SG = ROOT / "pipeline" / "story_graph.py"
sg = SG.read_text(encoding="utf-8")

if "def from_facts(" in sg:
    print("B. 已改过")
else:
    # 分块 14000 → 6000
    sg = sg.replace("chunk_chars = 14000", "chunk_chars = 6000", 1)

    # 每块限制拍数（塞进 prompt 尾部）
    sg = sg.replace(
        '''            data = llm(
                BEAT_PROMPT.format(drama=drama or "未命名", episodes=episodes,
                                   subtitles=chunk, pictures="\\n".join(pictures or [])[:6000]),''',
        '''            data = llm(
                BEAT_PROMPT.format(drama=drama or "未命名", episodes=episodes,
                                   subtitles=chunk + "\\n\\n（本段最多输出 12 拍，宁可少而准）",
                                   pictures="\\n".join(pictures or [])[:6000]),''',
        1,
    )

    # run_chunk 重试 + 错误收集
    old_chunk = '''    def run_chunk(item: tuple[int, str]) -> dict:
        offset, chunk = item
        try:
            data = llm('''
    new_chunk = '''    errors: list[str] = []

    def run_chunk(item: tuple[int, str]) -> dict:
        offset, chunk = item
        for attempt in range(2):
            try:
                data = llm('''
    if old_chunk not in sg:
        raise SystemExit("找不到 run_chunk")
    sg = sg.replace(old_chunk, new_chunk, 1)

    old_tail = '''                temperature=0.2,
            )
            log(f"  第 {offset}/{len(chunks)} 段：{len(data.get('beats') or [])} 拍")
            return data
        except Exception as error:  # noqa: BLE001
            log(f"  第 {offset} 段失败：{type(error).__name__}: {error}")
            return {}'''
    new_tail = '''                    temperature=0.2 if attempt == 0 else 0.0,
                )
                if data.get("beats"):
                    log(f"  第 {offset}/{len(chunks)} 段：{len(data.get('beats') or [])} 拍")
                    return data
                errors.append(f"第 {offset} 段返回空 beats")
            except Exception as error:  # noqa: BLE001
                errors.append(f"第 {offset} 段：{type(error).__name__}: {error}")
                log(f"  第 {offset} 段第 {attempt + 1} 次失败：{type(error).__name__}: {error}")
        return {}'''
    if old_tail not in sg:
        raise SystemExit("找不到 run_chunk 尾部")
    sg = sg.replace(old_tail, new_tail, 1)

    # run_chunk 内部缩进：原来的 llm( 调用体需要多缩进一层（因为多了 for 循环）
    # 用简单办法：把 try 内的调用块重新缩进
    old_body = '''            try:
                data = llm(
                    BEAT_PROMPT.format(drama=drama or "未命名", episodes=episodes,
                                       subtitles=chunk + "\\n\\n（本段最多输出 12 拍，宁可少而准）",
                                       pictures="\\n".join(pictures or [])[:6000]),
                    system="你是短剧拆解师，只依据给定字幕与画面，时间码必须来自字幕。",
                    temperature=0.2,
                )'''
    if old_body in sg:
        # 已经是 16 缩进，正好在 for 内（12+4）
        pass

    # 全空时报真实原因
    sg = sg.replace(
        '''    if not merged["beats"]:
        raise RuntimeError("没拆出任何 beat")''',
        '''    if not merged["beats"]:
        reason = errors[0] if errors else "模型没返回 beats"
        raise RuntimeError(f"没拆出任何 beat（{len(chunks)} 段全部失败，原因：{reason}）")''',
        1,
    )

    # facts 兜底
    helper = '''

def from_facts(facts: dict, subtitle_text: str, drama: str = "") -> dict:
    """用事实卡兜底：把 facts.beats 用「quote 反查字幕时间码」变成带时间码的 story。"""
    cues = cue_index(subtitle_text)
    if not cues:
        raise RuntimeError("字幕为空，无法兜底")

    def find_cue(quote: str) -> dict | None:
        quote = str(quote or "").strip()
        if not quote:
            return None
        for cue in cues:
            if quote in cue["text"] or cue["text"] in quote:
                return cue
        # 退一步：取前 6 字匹配
        head = quote[:6]
        for cue in cues:
            if head and head in cue["text"]:
                return cue
        return None

    characters = []
    for index, item in enumerate(facts.get("characters") or [], start=1):
        name = str(item.get("name") or "").strip()
        if not name:
            continue
        characters.append({
            "id": f"c{index}", "name": name,
            "aliases": [str(a) for a in (item.get("aliases") or []) if a],
            "role": str(item.get("role") or "").strip(),
            "identity": str(item.get("identity") or "").strip(),
            "motivation": str(item.get("motivation") or "").strip(),
            "evidence": str(item.get("evidence") or "")[:40],
        })

    beats = []
    for group in facts.get("beats") or []:
        episode = int(group.get("episode") or 1)
        for item in group.get("beats") or []:
            cue = find_cue(item.get("quote") or "")
            if cue is None:
                continue
            beats.append({
                "id": "",
                "episode": episode,
                "start": _seconds_to_ts(cue["start"]),
                "end": _seconds_to_ts(cue["end"]),
                "title": str(item.get("what") or "")[:12],
                "who": [str(w) for w in (item.get("who") or [])],
                "what": str(item.get("what") or "").strip(),
                "line": str(item.get("quote") or "").strip()[:30],
                "emotion": "", "type": "反转" if item.get("turn") else "信息",
                "importance": 4 if item.get("turn") else 3,
                "hook": bool(item.get("turn")),
                "seconds": round(max(0.0, cue["end"] - cue["start"]), 2),
            })
    if not beats:
        raise RuntimeError("事实卡里也没能对上任何时间码")

    beats.sort(key=lambda b: (b["episode"], b["start"]))
    for index, beat in enumerate(beats, start=1):
        beat["id"] = f"b{index:02d}"
    strong = [b for b in beats if b["importance"] >= 4] or beats
    return {
        "drama": {
            "title": drama, "episodes": count_episodes(subtitle_text),
            "available_episodes": count_episodes(subtitle_text),
            "genre": {"primary": "家庭", "secondary": "", "scores": {}, "ranked": []},
            "hook_beat": strong[0]["id"], "cliff_beat": strong[-1]["id"],
            "fallback": "facts",
        },
        "characters": characters,
        "relations": [],
        "beats": beats,
        "coverage": {"beats": len(beats), "hook": sum(1 for b in beats if b["hook"]),
                     "strong": sum(1 for b in beats if b["importance"] >= 4),
                     "source": "facts 兜底"},
    }

'''
    sg = sg.replace("def render_beat_block(", helper + "def render_beat_block(", 1)
    SG.write_text(sg, encoding="utf-8")
    print("B. story_graph：6000 字分块 / 重试 / 错误可见 / from_facts 兜底")

# ── C. stage_assets：story 失败时用 facts 兜底 ────────────────────────────
if "from_facts(" not in rf.split("def stage_assets")[1].split("def stage_proofread")[0]:
    old_catch = '''        except Exception as error:  # noqa: BLE001
            log.append(f"拆场失败：{type(error).__name__}: {error}")
            raise'''
    new_catch = '''        except Exception as error:  # noqa: BLE001
            log.append(f"拆场失败：{type(error).__name__}: {error}")
            # 兜底：用事实卡的 beats + 字幕反查时间码
            if facts:
                import story_graph  # noqa: PLC0415

                data = story_graph.from_facts(facts, subtitles, drama=state.get("name") or "")
                data["sourceHash"] = source_hash
                assets_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
                bump("story", 100, f"用事实卡兜底成功：{len(data.get('beats') or [])} 拍")
                log.append("⚠ 拆场失败，已用事实卡兜底（时间码由台词反查）")
                return data
            raise'''
    if old_catch not in rf:
        raise SystemExit("找不到拆场失败分支")
    rf = rf.replace(old_catch, new_catch, 1)
    RF.write_text(rf, encoding="utf-8")
    print("C. stage_assets：拆场失败 → 事实卡兜底")
