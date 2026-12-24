"""剧本级结构化理解：把「字幕 + 画面」压成一份 story.json（人物/关系/分场 beats/类型评分）。

为什么单独一个模块：
    上游给的是"剧情散文 + 6 个人名"，写稿时没有任何可挂靠的时间码积木，
    于是时间线只能靠语义猜、片头挑不出最狗血的一拍、结尾找不到硬停点。

产出（字段名与《短剧解说生产线》§1.7 对齐，便于逐行核对）：
    drama:      {title, episodes, available_episodes, genre:{primary,secondary,scores}, hook_beat, cliff_beat}
    characters: [{id,name,aliases,role,identity,motivation,evidence}]
    relations:  [{a,b,type,note}]            # note 写"当前状态"
    beats:      [{id,episode,start,end,title,who,what,line,emotion,type,importance,hook}]

零第三方依赖：LLM 与视觉都由调用方以可调用对象注入。
"""

from __future__ import annotations

import json
import re
from datetime import datetime

GENRE_DIMENSIONS = ["冲突强度", "爽点密度", "情感浓度", "悬念密度", "喜剧密度", "家庭浓度", "甜度", "复仇线"]
GENRE_NAMES = {
    "冲突强度": "家庭", "爽点密度": "逆袭", "情感浓度": "虐心", "悬念密度": "悬疑",
    "喜剧密度": "沙雕", "家庭浓度": "家庭", "甜度": "甜宠", "复仇线": "逆袭",
}

BEAT_PROMPT = """你在给短剧做**逐场拆解**，输出能被剪辑机读的 beats。只输出 JSON。

【剧名】{drama}
【可用集数】{episodes}
【字幕（含集号与时间码）】
<subtitles>
{subtitles}
</subtitles>
【画面（按时间顺序的关键帧描述，可为空）】
<pictures>
{pictures}
</pictures>

输出结构：
{{
  "characters": [
    {{"name": "统一称呼", "kind": "人类/动物/器物/声音/其它",
      "species": "具体物种或形态（人写 人；驴写 驴；器物写 器物）",
      "aliases": ["其它叫法"], "role": "女主/男主/反派/助攻/长辈/动物角色",
      "identity": "身份定位", "motivation": "想得到什么、怕失去什么",
      "evidence": "支撑身份的原台词（照抄，≤30字）"}}
  ],
  "relations": [
    {{"a": "统一称呼", "b": "统一称呼", "type": "夫妻/母子/婆媳/前任/雇佣/债务/血缘",
      "note": "当前状态，一句话"}}
  ],
  "beats": [
    {{"order": 1, "episode": 1, "start": "00:00:05", "end": "00:00:31",
      "title": "6字以内的名字", "who": ["统一称呼"],
      "what": "谁对谁做了什么（一句，必须有动作和对象）",
      "line": "这一拍最狠的一句原台词（照抄，≤25字，没有就空串）",
      "emotion": "憋屈/爽/慌/冷/暖/怒",
      "type": "冲突/反转/爽点/甜/虐/信息/反应",
      "importance": 1,
      "hook": false}}
  ],
  "genre_scores": {{"冲突强度": 1, "爽点密度": 1, "情感浓度": 1, "悬念密度": 1, "喜剧密度": 1, "家庭浓度": 1, "甜度": 1, "复仇线": 1}}
}}

硬性要求（违反任一条就重做）：
1. **time 必须来自字幕**：start/end 从字幕时间码里取，误差 ≤1 秒；不许自己编时间。
2. 一拍 = 一个连续场景里的一个事件；一场里两个事件就拆两拍。每集 6–14 拍。
3. `what` 必须写清"谁对谁做了什么"，不许写"矛盾升级""情绪爆发"这类空话。
4. `line` 只填字幕里真实出现过的句子；不许改写、不许编。
5. `importance`：5=能当片头的最狗血一拍，4=强冲突/反转，3=推进剧情，2=过场，1=可删。
6. `hook=true` 只给"单独拎出来就能当开头"的拍（信息缺口/当众羞辱/身份揭露）。
7. genre_scores 每项 1–5：1=几乎没有，3=明显，5=整部剧靠它撑。
8. **角色不一定人**：会说话的动物、神像、器物、旁白都要列，kind/species 照实填；动物一律保留原称呼（如「驴爷」），禁止写成男人/女人/老头，也不要用「他/她」代替；同名角色只出现一次，别重复列。
8. 同一人的不同叫法必须合并进 aliases；relations 里的 a/b 必须是 characters[].name。
"""


def _ts_to_seconds(text: str) -> float:
    match = re.fullmatch(r"(\d+):([0-5]\d):([0-5]\d)(?:[.,](\d{1,3}))?", str(text or "").strip())
    if not match:
        raise ValueError(f"无效时间码：{text!r}")
    hour, minute, second, ms = match.groups()
    return int(hour)*3600 + int(minute)*60 + int(second) + int((ms or "0").ljust(3, "0"))/1000


def _seconds_to_ts(value: float) -> str:
    total = max(0, int(round(float(value or 0) * 1000)))
    hour, total = divmod(total, 3600000)
    minute, total = divmod(total, 60000)
    second, ms = divmod(total, 1000)
    return f"{hour:02d}:{minute:02d}:{second:02d},{ms:03d}"


def cue_index(subtitle_text: str) -> list[dict]:
    """把字幕拆成 [{start,end,text}]，供 beats 时间码对齐用。"""
    cues = []
    block_re = re.compile(r"(\d{1,2}:\d{2}:\d{2}[,.]\d{1,3})\s*-->\s*(\d{1,2}:\d{2}:\d{2}[,.]\d{1,3})")
    for block in re.split(r"\n\s*\n", (subtitle_text or "").replace("\r\n", "\n")):
        match = block_re.search(block)
        if not match:
            continue
        lines = [line.strip() for line in block.split("\n") if line.strip() and not block_re.search(line)]
        text = " ".join(line for line in lines if not line.isdigit()).strip()
        if not text:
            continue
        cues.append({"start": _ts_to_seconds(match.group(1)), "end": _ts_to_seconds(match.group(2)), "text": text})
    return cues


def count_episodes(subtitle_text: str) -> int:
    return max(1, len(re.findall(r"^#\s*视频\s*\d+", subtitle_text or "", flags=re.MULTILINE)))


def snap_beats(beats: list, cues: list) -> list:
    """把模型给的时间码吸附到真实字幕边界：拍点必须落在字幕上，否则剪辑切不出来。"""
    if not cues:
        return beats
    starts = [cue["start"] for cue in cues]
    ends = [cue["end"] for cue in cues]
    for beat in beats:
        raw_start = _ts_to_seconds(beat.get("start"))
        raw_end = _ts_to_seconds(beat.get("end"))
        # 起点吸附到最近的字幕起点，终点吸附到最近的字幕终点
        start = min(starts, key=lambda value: abs(value - raw_start))
        end = min(ends, key=lambda value: abs(value - raw_end))
        if end <= start:
            later = [value for value in ends if value > start + 0.4]
            end = later[0] if later else start + 1.5
        beat["start"] = _seconds_to_ts(start)
        beat["end"] = _seconds_to_ts(end)
        beat["seconds"] = round(end - start, 2)
    return beats


def _normalize(data: dict, drama: str, episodes: int) -> dict:
    characters = []
    for index, item in enumerate(data.get("characters") or [], start=1):
        name = str(item.get("name") or "").strip()
        if not name:
            continue
        characters.append({
            "id": f"c{index}",
            "name": name,
            "aliases": [str(alias).strip() for alias in (item.get("aliases") or []) if str(alias).strip()],
            "role": str(item.get("role") or "").strip(),
            "identity": str(item.get("identity") or "").strip(),
            "motivation": str(item.get("motivation") or "").strip(),
            "evidence": str(item.get("evidence") or "").strip()[:40],
        })
    by_name = {item["name"]: item["id"] for item in characters}
    aliases = {}
    for item in characters:
        for alias in [item["name"], *item["aliases"]]:
            aliases[alias] = item["id"]

    def resolve(name: str) -> str:
        name = str(name or "").strip()
        return aliases.get(name) or by_name.get(name) or ""

    relations = []
    for item in data.get("relations") or []:
        left, right = resolve(item.get("a")), resolve(item.get("b"))
        if not left or not right or left == right:
            continue
        relations.append({"a": left, "b": right,
                          "type": str(item.get("type") or "").strip(),
                          "note": str(item.get("note") or "").strip()})

    beats = []
    for index, item in enumerate(data.get("beats") or [], start=1):
        who = [resolve(name) for name in (item.get("who") or [])]
        try:
            importance = int(item.get("importance") or 3)
        except (TypeError, ValueError):
            importance = 3
        beats.append({
            "id": f"b{index:02d}",
            "episode": int(item.get("episode") or 1),
            "start": str(item.get("start") or "00:00:00,000"),
            "end": str(item.get("end") or "00:00:01,500"),
            "title": str(item.get("title") or "").strip()[:12],
            "who": [value for value in who if value],
            "what": str(item.get("what") or "").strip(),
            "line": str(item.get("line") or "").strip()[:30],
            "emotion": str(item.get("emotion") or "").strip(),
            "type": str(item.get("type") or "").strip(),
            "importance": max(1, min(5, importance)),
            "hook": bool(item.get("hook")),
            "seconds": 0.0,
        })

    scores = {}
    raw_scores = data.get("genre_scores") or {}
    for dimension in GENRE_DIMENSIONS:
        try:
            scores[dimension] = max(1, min(5, int(raw_scores.get(dimension) or raw_scores.get(f"{dimension}", 3))))
        except (TypeError, ValueError):
            scores[dimension] = 3
    ranked = sorted(scores.items(), key=lambda pair: pair[1], reverse=True)
    primary = GENRE_NAMES.get(ranked[0][0], ranked[0][0])
    secondary = GENRE_NAMES.get(ranked[1][0], ranked[1][0]) if len(ranked) > 1 else ""

    hooks = [beat for beat in beats if beat["hook"]] or sorted(beats, key=lambda beat: beat["importance"], reverse=True)
    hook_beat = hooks[0]["id"] if hooks else ""
    strong = [beat for beat in beats if beat["importance"] >= 4] or beats
    cliff = strong[-1]["id"] if strong else (beats[-1]["id"] if beats else "")

    return {
        "drama": {
            "title": drama,
            "episodes": episodes,
            "available_episodes": episodes,
            "genre": {"primary": primary, "secondary": secondary, "scores": scores,
                      "ranked": [{"name": GENRE_NAMES.get(k, k), "dimension": k, "score": v} for k, v in ranked]},
            "hook_beat": hook_beat,
            "cliff_beat": cliff,
        },
        "characters": characters,
        "relations": relations,
        "beats": beats,
    }


def extract(subtitle_text: str, pictures: list[str] | None = None, llm=None,
            drama: str = "", genre_hint: str = "", on_log=None) -> dict:
    """字幕 + 画面描述 → story.json。llm(prompt, system=, temperature=) -> dict（JSON 模式）。"""
    def log(message: str) -> None:
        if on_log:
            on_log(message)

    episodes = count_episodes(subtitle_text)
    cues = cue_index(subtitle_text)
    log(f"字幕 {len(cues)} 条 / {episodes} 集，开始拆场")

    # 字幕太长时分段拆，避免一次塞爆上下文
    chunk_chars = 4000
    chunks = []
    body = subtitle_text or ""
    if len(body) <= chunk_chars:
        chunks = [body]
    else:
        piece, size = [], 0
        for line in body.splitlines():
            piece.append(line)
            size += len(line) + 1
            if size >= chunk_chars:
                chunks.append("\n".join(piece))
                piece, size = [], 0
        if piece:
            chunks.append("\n".join(piece))
    log(f"分 {len(chunks)} 段拆场")

    merged = {"characters": [], "relations": [], "beats": [], "genre_scores": {}}
    from concurrent.futures import ThreadPoolExecutor  # noqa: PLC0415

    completed = set()
    errors: list[str] = []

    def run_chunk(item: tuple[int, str]) -> dict:
        offset, chunk = item
        for attempt in range(3):
            try:
                data = llm(
                BEAT_PROMPT.format(drama=drama or "未命名", episodes=episodes,
                                   subtitles=chunk + "\n\n（本段最多输出 12 拍，宁可少而准）",
                                   pictures="\n".join(pictures or [])[:6000]),
                system="你是短剧拆解师，只依据给定字幕与画面，时间码必须来自字幕。",
                    temperature=0.2 if attempt == 0 else 0.0,
                )
                if data.get("beats"):
                    log(f"  第 {offset}/{len(chunks)} 段：{len(data.get('beats') or [])} 拍")
                    completed.add(offset)
                    return data
                errors.append(f"第 {offset} 段返回空 beats")
            except Exception as error:  # noqa: BLE001
                errors.append(f"第 {offset} 段：{type(error).__name__}: {error}")
                log(f"  第 {offset} 段第 {attempt + 1} 次失败：{type(error).__name__}: {error}")
        return {}

    with ThreadPoolExecutor(max_workers=min(2, len(chunks) or 1)) as pool:
        for data in pool.map(run_chunk, list(enumerate(chunks, start=1))):
            merged["characters"].extend(data.get("characters") or [])
            merged["relations"].extend(data.get("relations") or [])
            merged["beats"].extend(data.get("beats") or [])
            for key, value in (data.get("genre_scores") or {}).items():
                try:
                    merged["genre_scores"][key] = max(merged["genre_scores"].get(key, 0), int(value))
                except (TypeError, ValueError):
                    continue

    failed = sorted(set(range(1, len(chunks)+1)) - completed)
    if failed:
        raise RuntimeError(f"拆场未完整覆盖，失败分段：{failed}。{errors[-1] if errors else ''}")
    if not merged["beats"]:
        reason = errors[0] if errors else "模型没返回 beats"
        raise RuntimeError(f"没拆出任何 beat（{len(chunks)} 段全部失败，原因：{reason}）")

    result = _normalize(merged, drama, episodes)
    result["beats"] = snap_beats(result["beats"], cues)
    result["genreHint"] = genre_hint
    result["createdAt"] = datetime.now().isoformat(timespec="seconds")
    result["coverage"] = {
        "beats": len(result["beats"]),
        "seconds": round(sum(beat["seconds"] for beat in result["beats"]), 1),
        "hook": sum(1 for beat in result["beats"] if beat["hook"]),
        "strong": sum(1 for beat in result["beats"] if beat["importance"] >= 4),
    }
    log(f"完成：{len(result['characters'])} 人 / {len(result['relations'])} 组关系 / "
        f"{len(result['beats'])} 拍 / 主类型 {result['drama']['genre']['primary']}"
        f"（{result['drama']['genre']['secondary']}）")
    return result




def render_background_block(story: dict, limit: int = 10) -> str:
    """给"背景速览"那 3–4 句准备的素材：主角、身份、关系、核心矛盾、集数跨度。"""
    if not story:
        return ""
    drama = story.get("drama") or {}
    genre = drama.get("genre") or {}
    characters = story.get("characters") or []
    by_id = {item.get("id"): item for item in characters}
    leaders = [item for item in characters if str(item.get("role") or "") in ("女主", "男主")]
    others = [item for item in characters if item not in leaders]

    lines = ["", "## 背景速览素材（写第②段时只能从这里取，3–4 句讲完）"]
    if leaders:
        for item in leaders[:2]:
            piece = f"- 主角：{item.get('name')}（{item.get('role')}）"
            if item.get("identity"):
                piece += f"，{item['identity']}"
            lines.append(piece)
    if others:
        names = "、".join(f"{item.get('name')}（{item.get('role') or '配角'}）" for item in others[:4])
        lines.append(f"- 其他关键人物：{names}")
    relations = story.get("relations") or []
    if relations:
        pairs = []
        for item in relations[:5]:
            left = (by_id.get(item.get("a")) or {}).get("name", item.get("a"))
            right = (by_id.get(item.get("b")) or {}).get("name", item.get("b"))
            pairs.append(f"{left}—{right}（{item.get('type')}）")
        lines.append("- 核心关系：" + "；".join(pairs))
    if genre.get("primary"):
        lines.append(f"- 类型：{genre.get('primary')}" + (f"／{genre['secondary']}" if genre.get("secondary") else ""))
    if drama.get("available_episodes"):
        lines.append(f"- 覆盖集数：前 {drama['available_episodes']} 集")
    beats = [beat for beat in (story.get("beats") or []) if int(beat.get("importance") or 0) >= 4]
    if beats:
        lines.append(f"- 可用于钩子的最强拍：{beats[0].get('what')}（@{beats[0].get('id')}）")

    # 称呼表：只把「出场最多的男女各一位」当主角，其余一律用身份词
    counts: dict[str, int] = {}
    for beat in story.get("beats") or []:
        for who in (beat.get("who") or []):
            counts[str(who)] = counts.get(str(who), 0) + 1
    ranked = sorted(characters, key=lambda item: counts.get(str(item.get("name")), 0), reverse=True)
    female = next((item for item in ranked if str(item.get("role") or "") == "女主"), None)
    male = next((item for item in ranked if str(item.get("role") or "") == "男主"), None)
    if female is None and ranked:
        female = ranked[0]
    if male is None:
        male = next((item for item in ranked if item is not female), None)

    address: list[str] = []
    if female is not None:
        address.append(f"{female.get('name')}=**女人**（主角，全文用这个称呼）")
    if male is not None:
        address.append(f"{male.get('name')}=**男人**（主角，全文用这个称呼）")
    for item in ranked:
        if item is female or item is male:
            continue
        label = str(item.get("identity") or "").strip() or str(item.get("role") or "").strip() or "配角"
        label = label.split("，")[0].split(",")[0].replace("的", "").strip()[:6] or "配角"
        address.append(f"{item.get('name')}={label}")
    if address:
        lines.append("- **称呼表（按下表叫，禁止用「他/她」指代）**：" + "；".join(address[:9]))
    return "\n".join(lines[:limit + 8])
    return "\n".join(lines[:limit + 8])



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

def render_story_digest(story: dict, plot_text: str = "", limit: int = 40) -> str:
    """把剧情压成「一段可读的剧情梗概」，而不是逐拍清单。

    逐拍清单（@bXX）会让模型一句一拍地复述画面；整段梗概才能让它写成完整解说。
    """
    if not story:
        return ""
    beats = sorted(story.get("beats") or [],
                   key=lambda beat: (int(beat.get("episode") or 1), str(beat.get("start") or "")))[:limit]
    lines: list[str] = []
    drama = story.get("drama") or {}
    genre = drama.get("genre") or {}
    if genre.get("primary"):
        lines.append(f"类型：{genre.get('primary')}（副 {genre.get('secondary')}）")
    people = story.get("characters") or []
    if people:
        names = "、".join(str(p.get("name") or "") for p in people[:12] if p.get("name"))
        if names:
            lines.append(f"主要人物：{names}")
    if plot_text:
        snippet = re.sub(r"\n{2,}", "\n", str(plot_text)).strip()
        lines.append("")
        lines.append("## 剧情分析（写稿的主依据）")
        lines.append(snippet[:2600])
    # 剧情分析够长时，不要再给逐事件清单——那是「一句一拍」的源头
    if beats and len(plot_text or "") < 1200:
        lines.append("")
        lines.append("## 事件链（按时间顺序，供你确认先后，写的时候要成段讲，不要逐条对应）")
        rows = []
        for beat in beats:
            what = str(beat.get("what") or "").strip()
            if not what:
                continue
            rows.append(what)
        # 去重且压到 12 条以内，避免变回清单
        seen = []
        for row in rows:
            if row not in seen:
                seen.append(row)
        lines.append("；".join(seen[:12]))
    if drama.get("hook_beat") or drama.get("cliff_beat"):
        lines.append("")
        lines.append(f"片头从 @{drama.get('hook_beat')} 这一拍切入，结尾停在 @{drama.get('cliff_beat')} 的未完成处。")
    return "\n".join(lines)


def render_scene_block(story: dict, per_scene: int = 4, limit: int = 40) -> str:
    """把 beats 按「场」分组给写稿用：一场 3–6 拍，配一个时间区间。

    按拍逐条写会让模型写成电报体（一句一报）；按场写它才会连续讲一个人物的动作链。
    """
    if not story or not story.get("beats"):
        return ""
    beats = sorted(story["beats"], key=lambda beat: (int(beat.get("episode") or 1), str(beat.get("start") or "")))[:limit]
    scenes: list[list[dict]] = []
    current: list[dict] = []
    prev_seconds = None
    prev_episode = None
    for beat in beats:
        episode = int(beat.get("episode") or 1)
        stamp = str(beat.get("start") or "00:00:00,000")
        try:
            hh, mm, rest = stamp.split(":")
            seconds = int(hh) * 3600 + int(mm) * 60 + float(rest.replace(",", "."))
        except Exception:  # noqa: BLE001
            seconds = 0.0
        gap = (seconds - prev_seconds) if prev_seconds is not None else 0.0
        new_scene = (not current) or episode != prev_episode or len(current) >= per_scene or gap > 28.0
        if new_scene and current:
            scenes.append(current)
            current = []
        current.append({**beat, "_seconds": seconds})
        prev_seconds, prev_episode = seconds, episode
    if current:
        scenes.append(current)

    lines = ["", "## 剧情分成 %d 场（按时间正序；每场是一个连续场景，写稿时一场一段）" % len(scenes)]
    for index, group in enumerate(scenes, 1):
        start, end = group[0]["_seconds"], group[-1]["_seconds"]
        span = max(1.0, end - start)
        lines.append("")
        lines.append(f"### 第 {index} 场（E{int(group[0].get('episode') or 1)}，约 {span:.0f} 秒，{len(group)} 拍）")
        for beat in group:
            mark = "★" if beat.get("importance", 3) >= 4 else "·"
            line = f"{mark} @{beat.get('id')} {str(beat.get('what') or '')[:60]}"
            if beat.get("line"):
                line += f"　台词「{str(beat.get('line'))[:40]}」"
            lines.append(line)
    drama = story.get("drama") or {}
    genre = drama.get("genre") or {}
    if genre.get("primary"):
        lines.append("")
        lines.append(f"类型：{genre.get('primary')}（副 {genre.get('secondary')}）；"
                     f"片头建议用 @{drama.get('hook_beat')}，结尾硬停 @{drama.get('cliff_beat')}")
    return "\n".join(lines)


def render_beat_block(story: dict, limit: int = 26) -> str:
    """把 beats 压成给写稿用的「积木表」。"""
    if not story or not story.get("beats"):
        return ""
    lines = ["", "## 可用剧情积木（**已按时间正序**，写稿必须按这个顺序推进；`@bXX` 是引用标记）"]
    # 剧情连贯优先：按 (集数, 时间码) 正序，不再按重要度重排（重排=写出来必然乱序）
    ranked = sorted(story["beats"], key=lambda beat: (int(beat.get("episode") or 1), str(beat.get("start") or "")))
    if len(ranked) > limit:
        # Cover the complete arc and always include its named opening and ending.
        drama = story.get("drama") or {}
        must = {drama.get("hook_beat"), drama.get("cliff_beat"), ranked[0]["id"], ranked[-1]["id"]}
        chosen = {i for i, b in enumerate(ranked) if b["id"] in must}
        for i in range(limit):
            chosen.add(round(i * (len(ranked)-1) / max(1, limit-1)))
        ranked = [ranked[i] for i in sorted(chosen)]
    for beat in ranked:
        mark = "★" if beat["importance"] >= 4 else ("·" if beat["importance"] >= 3 else " ")
        line = f"{mark} @{beat['id']} [{beat['start'][:8]}] {beat['what']}"
        if beat["line"]:
            line += f"　「{beat['line']}」"
        line += f"（{beat['type']}/{beat['emotion']}/{beat['seconds']}s）"
        lines.append(line)
    drama = story.get("drama") or {}
    genre = drama.get("genre") or {}
    if genre.get("primary"):
        lines.append(f"类型：{genre.get('primary')}（副 {genre.get('secondary')}）；"
                     f"片头建议用 @{drama.get('hook_beat')}，结尾硬停 @{drama.get('cliff_beat')}")
    return "\n".join(lines)
