"""人物/事件事实抽取（供 review_flow.py 用，不依赖任何第三方库）。

逐集抽事件拍 → 全局合并人物表（别名归一）→ 一致性告警 → 压成"事实卡"注入文案 prompt。
LLM 由调用方以 `llm(prompt, system=..., temperature=...) -> dict` 注入，保持零依赖。
"""

from __future__ import annotations

import json
import re
from datetime import datetime

EPISODE_PROMPT = """你在做短剧/影视的字幕事实抽取。只输出 JSON。

【本集字幕】
<subtitles>
{body}
</subtitles>

输出结构：
{{
  "characters": [{{"name": "统一称呼", "kind": "人类/动物/器物/声音/其它",
                   "species": "具体物种或形态，如 驴/狗/神像/旁白；人类写 人",
                   "aliases": ["其它叫法"], "identity": "身份/年龄线索",
                   "evidence": "支撑身份的原台词（照抄，≤30字）"}}],
  "beats": [{{"order": 1, "who": ["称呼"], "what": "谁对谁做了什么", "where": "地点或空",
              "why": "动机，不确定写 不确定", "quote": "原台词（照抄，≤25字）", "turn": true}}],
  "newInfo": ["本集关键新信息"],
  "unknowns": ["本集没交代、后文要回答的点"]
}}
要求：人名只用字幕真实出现过的称呼；同一人多个叫法进 aliases；beats 5–12 拍且只写字幕能支撑的；quote 必须原文。
角色不一定是人：会说话的驴/狗/神像/器物/旁白都要列出来，kind 与 species 照实填；禁止把动物、器物或非人角色写成「男人/女人/他/她」这类人类身份。
"""

MERGE_PROMPT = """把多集逐集事实合并成一张人物与剧情总表。只输出 JSON。

【剧名】{drama}
【题材】{genre}
【逐集事实】
<episodes>
{episodes}
</episodes>

输出：
{{
  "characters": [{{"name": "统一称呼（全剧唯一）", "kind": "人类/动物/器物/声音/其它",
                   "species": "具体物种或形态", "aliases": ["所有叫法"], "identity": "身份",
                   "relations": [{{"to": "另一统一称呼", "type": "关系", "note": "说明"}}],
                   "motivation": "想得到/怕失去什么", "arc": "变化轨迹",
                   "firstEpisode": 1, "confidence": "明确 / 合理推断"}}],
  "episodes": [{{"episode": 1, "summary": "2–3 句", "keyTurn": "最大转折"}}],
  "conflict": "谁想要什么、谁在挡着（必填）",
  "openQuestions": ["未揭晓的悬念"],
  "warnings": ["别名没归一 / 关系矛盾 / 关键人物缺证据 等"]
}}
要求：同一角色的不同叫法必须合并，name 取最常用称呼（如「驴爷」就写驴爷），其余进 aliases；kind/species 必须照原片填，动物就写驴/狗，器物写器物，不得改写成人类；同一物种的不同个体不要合并；
evidence 不足就合并并写进 warnings；relations.to 必须等于某个 characters[].name；不补充外部知识。
"""


def split_episodes(subtitle_text: str) -> list[dict]:
    pattern = re.compile(r"^#\s*视频\s*(\d+)\s*[:：]\s*(.*)$", re.MULTILINE)
    matches = list(pattern.finditer(subtitle_text or ""))
    if not matches:
        return [{"index": 1, "name": "episode-1", "body": (subtitle_text or "").strip()}]
    episodes = []
    for position, match in enumerate(matches):
        start = match.end()
        end = matches[position + 1].start() if position + 1 < len(matches) else len(subtitle_text)
        episodes.append({"index": int(match.group(1)),
                         "name": (match.group(2) or f"episode-{position + 1}").strip(),
                         "body": subtitle_text[start:end].strip()})
    return episodes




def _batch_episodes(episodes: list[dict], *, batch_size: int = 2, max_chars: int = 16000) -> list[list]:
    """把逐集打包成批：每批最多 batch_size 集、总字数不超过 max_chars。"""
    batches: list[list] = []
    current: list = []
    size = 0
    for episode in episodes:
        length = len(episode.get("body") or "")
        if current and (len(current) >= batch_size or size + length > max_chars):
            batches.append(current)
            current, size = [], 0
        current.append(episode)
        size += length
    if current:
        batches.append(current)
    return batches

def extract(subtitle_text: str, drama: str, genre: str, llm, max_episodes: int = 40,
            on_log=None, batch_size: int = 3, max_chars: int = 16000, max_workers: int = 1) -> dict:
    def log(message: str) -> None:
        if on_log:
            on_log(message)

    episodes = split_episodes(subtitle_text)[:max_episodes]
    batches = _batch_episodes(episodes, batch_size=batch_size, max_chars=max_chars)
    log(f"识别到 {len(episodes)} 集 → 分 {len(batches)} 批抽取（batch={batch_size} 集/批，{max_workers} 线程）")

    from concurrent.futures import ThreadPoolExecutor  # noqa: PLC0415

    def run_batch(item: tuple[int, list]) -> list:
        index, group = item
        body = "\n\n".join(
            f"# 第 {episode['index']} 集 {episode['name']}\n{episode['body'][:6000]}" for episode in group
        )
        try:
            data = llm(EPISODE_PROMPT.format(body=body),
                       system="你是严谨的字幕事实抽取员，只依据字幕。", temperature=0.2)
            data.setdefault("episode", group[0]["index"])
            data["_name"] = f"第{group[0]['index']}–{group[-1]['index']}集"
            log(f"  第 {index}/{len(batches)} 批（{len(group)} 集）：{len(data.get('beats') or [])} 拍 / "
                f"{len(data.get('characters') or [])} 人")
            return [data]
        except Exception as error:  # noqa: BLE001
            log(f"  第 {index} 批失败：{type(error).__name__}: {error}")
            # 失败再退回逐集，避免整批丢
            rescued = []
            for episode in group:
                try:
                    data = llm(EPISODE_PROMPT.format(body=episode["body"][:6000]),
                               system="你是严谨的字幕事实抽取员，只依据字幕。", temperature=0.2)
                    data["episode"] = episode["index"]
                    data["_name"] = episode["name"]
                    rescued.append(data)
                except Exception as inner:  # noqa: BLE001
                    log(f"    第 {episode['index']} 集也失败：{type(inner).__name__}: {inner}")
            return rescued

    per_episode: list = []
    with ThreadPoolExecutor(max_workers=max(1, max_workers)) as pool:
        for result in pool.map(run_batch, list(enumerate(batches, start=1))):
            per_episode.extend(result)
    if not per_episode:
        raise RuntimeError("逐集抽取全部失败")

    log("合并人物表…")
    merged = llm(
        MERGE_PROMPT.format(drama=drama or "未命名", genre=genre or "综合",
                            episodes=json.dumps(per_episode, ensure_ascii=False)[:40000]),
        system="你是剧本统筹，负责把多集素材合并成唯一人物表，别名必须归一。", temperature=0.2,
    )

    names = {str(item.get("name") or "").strip() for item in merged.get("characters") or []}
    warnings = list(merged.get("warnings") or [])
    for character in merged.get("characters") or []:
        for relation in character.get("relations") or []:
            target = str(relation.get("to") or "").strip()
            if target and target not in names:
                warnings.append(f"{character.get('name')} 的关系指向「{target}」不在人物表里")
    owner: dict[str, str] = {}
    for character in merged.get("characters") or []:
        for alias in [character.get("name")] + list(character.get("aliases") or []):
            key = str(alias or "").strip()
            if not key:
                continue
            if key in owner and owner[key] != character.get("name"):
                warnings.append(f"别名「{key}」同时属于 {owner[key]} 和 {character.get('name')}")
            else:
                owner[key] = str(character.get("name") or "")

    conflict = str(merged.get("conflict") or "").strip()
    if not conflict:
        motivations = [f"{c.get('name')}想{c.get('motivation')}" for c in (merged.get("characters") or [])
                       if c.get("motivation") and "未明" not in str(c.get("motivation"))]
        turns = [e.get("keyTurn") for e in (merged.get("episodes") or []) if e.get("keyTurn")]
        conflict = "；".join(motivations[:2])
        if turns:
            conflict = (conflict + "。当前最大转折：" + str(turns[-1])).strip("。")

    log(f"完成：{len(merged.get('characters') or [])} 人 / {len(merged.get('episodes') or [])} 集 / {len(set(warnings))} 告警")
    return {
        "drama": drama, "genre": genre,
        "characters": merged.get("characters") or [],
        "episodes": merged.get("episodes") or [],
        "conflict": conflict,
        "openQuestions": merged.get("openQuestions") or [],
        "warnings": sorted(set(warnings)),
        "beats": [{"episode": item.get("episode"), "beats": item.get("beats") or [],
                   "newInfo": item.get("newInfo") or [], "unknowns": item.get("unknowns") or []}
                  for item in per_episode],
        "createdAt": datetime.now().isoformat(timespec="seconds"),
    }


def render_facts_block(facts: dict, limit_chars: int = 3600) -> str:
    if not facts:
        return ""
    lines = ["", "## 人物与事件事实（必须遵守，优先于你自己的推断）"]
    if facts.get("conflict"):
        lines.append(f"核心冲突：{facts['conflict']}")
    lines.append("角色表（正文只能用「统一称呼」，并按 kind 决定怎么写）：")
    for character in facts.get("characters") or []:
        kind = str(character.get("kind") or "").strip()
        species = str(character.get("species") or "").strip()
        tag = "/".join(item for item in (kind, species) if item)
        piece = f"- {character.get('name')}" + (f"（{tag}）" if tag else "") + f"：{character.get('identity')}"
        if character.get("aliases"):
            piece += f"；别名：{'、'.join(character['aliases'])}"
        relations = "；".join(f"{r.get('to')}（{r.get('type')}）" for r in character.get("relations") or [])
        if relations:
            piece += f"；关系：{relations}"
        if character.get("motivation"):
            piece += f"；动机：{character['motivation']}"
        lines.append(piece)
    if facts.get("episodes"):
        lines.append("分集梗概：")
        for episode in facts["episodes"]:
            lines.append(f"- 第{episode.get('episode')}集：{episode.get('summary')}"
                         + (f"（转折：{episode.get('keyTurn')}）" if episode.get("keyTurn") else ""))
    if facts.get("openQuestions"):
        lines.append("尚未揭晓（可当钩子，别提前给答案）：" + "；".join(facts["openQuestions"][:6]))
    if facts.get("warnings"):
        lines.append("注意别写错：" + "；".join(facts["warnings"][:6]))
    if facts.get("characters"):
        lines.append("称呼规则：kind=动物/器物/声音 的角色一律保留原称呼与量词（如「驴爷」「那头驴」「神像」），"
                     "禁止写成男人/女人/老头/小孩，也不要只用人称代词代替；kind=人类 才能用人类身份词。")
    block = "\n".join(lines)
    return block[:limit_chars] + "\n（后略）" if len(block) > limit_chars else block
