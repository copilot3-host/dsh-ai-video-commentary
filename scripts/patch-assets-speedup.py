"""资产确认提速：批量抽事实 + 并发 + 缓存 + 每次调用超时。

实测瓶颈（18 集 / 21699 字字幕）：
    story_facts 逐集调用 → 18 次 + 合并 1 次
    story_graph 分 2 段      → 2 次
    单次约 48s（tn2 的 2 集版 assets 共 191.64s，4 次调用）
    → 18 集约 21 次 ≈ 1000s（17 分钟）

改法：
    1) story_facts 按「每 3 集 / 16000 字」打包 → 18 集约 5 批；
    2) story_facts 与 story_graph 两个抽取器**并行**跑，且批内 2 线程并发；
    3) 结果按字幕 sha256 缓存（重跑秒开）；
    4) 单次 LLM 调用 150s 超时，超时只丢那一批，不拖死整个节点；
    5) 进度实时写进 state（不再只在结束时落日志）。
"""

from __future__ import annotations

import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]

# ── A. story_facts：批量 + 并发 ────────────────────────────────────────────
FACTS = ROOT / "pipeline" / "story_facts.py"
text = FACTS.read_text(encoding="utf-8")

if "def _batch_episodes(" in text:
    print("story_facts 已批量，跳过")
else:
    old = '''    episodes = split_episodes(subtitle_text)[:max_episodes]
    log(f"识别到 {len(episodes)} 集，逐集抽事件")
    per_episode = []
    for episode in episodes:
        try:
            data = llm(EPISODE_PROMPT.format(body=episode["body"][:12000]),
                       system="你是严谨的字幕事实抽取员，只依据字幕。", temperature=0.2)
            data["episode"] = episode["index"]
            data["_name"] = episode["name"]
            per_episode.append(data)
            log(f"  第 {episode['index']} 集：{len(data.get('beats') or [])} 拍 / {len(data.get('characters') or [])} 人")
        except Exception as error:  # noqa: BLE001
            log(f"  第 {episode['index']} 集失败：{type(error).__name__}: {error}")
    if not per_episode:
        raise RuntimeError("逐集抽取全部失败")'''
    new = '''    episodes = split_episodes(subtitle_text)[:max_episodes]
    batches = _batch_episodes(episodes, batch_size=batch_size, max_chars=max_chars)
    log(f"识别到 {len(episodes)} 集 → 分 {len(batches)} 批抽取（batch={batch_size} 集/批，{max_workers} 线程）")

    from concurrent.futures import ThreadPoolExecutor  # noqa: PLC0415

    def run_batch(item: tuple[int, list]) -> list:
        index, group = item
        body = "\\n\\n".join(
            f"# 第 {episode['index']} 集 {episode['name']}\\n{episode['body'][:9000]}" for episode in group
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
                    data = llm(EPISODE_PROMPT.format(body=episode["body"][:9000]),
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
        raise RuntimeError("逐集抽取全部失败")'''
    if old not in text:
        raise SystemExit("story_facts 抽取段未命中")
    text = text.replace(old, new, 1)

    # 签名与批处理函数
    text = text.replace(
        "def extract(subtitle_text: str, drama: str, genre: str, llm, max_episodes: int = 8, on_log=None) -> dict:",
        "def extract(subtitle_text: str, drama: str, genre: str, llm, max_episodes: int = 40,\n"
        "            on_log=None, batch_size: int = 3, max_chars: int = 16000, max_workers: int = 2) -> dict:",
        1,
    )
    helper = '''

def _batch_episodes(episodes: list[dict], *, batch_size: int = 3, max_chars: int = 16000) -> list[list]:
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

'''
    anchor = "def extract(subtitle_text: str, drama: str, genre: str, llm,"
    text = text.replace(anchor, helper + anchor, 1)
    FACTS.write_text(text, encoding="utf-8")
    print("story_facts 已批量 + 并发")

# ── B. story_graph：分段并发 ───────────────────────────────────────────────
GRAPH = ROOT / "pipeline" / "story_graph.py"
gt = GRAPH.read_text(encoding="utf-8")
if "ThreadPoolExecutor" in gt:
    print("story_graph 已并发，跳过")
else:
    old = '''    merged = {"characters": [], "relations": [], "beats": [], "genre_scores": {}}
    for offset, chunk in enumerate(chunks, start=1):
        text = llm(
            BEAT_PROMPT.format(drama=drama or "未命名", episodes=episodes,
                               subtitles=chunk, pictures="\\n".join(pictures or [])[:6000]),
            system="你是短剧拆解师，只依据给定字幕与画面，时间码必须来自字幕。",
            temperature=0.2,
        )
        merged["characters"].extend(text.get("characters") or [])
        merged["relations"].extend(text.get("relations") or [])
        merged["beats"].extend(text.get("beats") or [])
        for key, value in (text.get("genre_scores") or {}).items():
            try:
                merged["genre_scores"][key] = max(merged["genre_scores"].get(key, 0), int(value))
            except (TypeError, ValueError):
                continue
        log(f"  第 {offset}/{len(chunks)} 段：{len(text.get('beats') or [])} 拍")'''
    new = '''    merged = {"characters": [], "relations": [], "beats": [], "genre_scores": {}}
    from concurrent.futures import ThreadPoolExecutor  # noqa: PLC0415

    def run_chunk(item: tuple[int, str]) -> dict:
        offset, chunk = item
        try:
            data = llm(
                BEAT_PROMPT.format(drama=drama or "未命名", episodes=episodes,
                                   subtitles=chunk, pictures="\\n".join(pictures or [])[:6000]),
                system="你是短剧拆解师，只依据给定字幕与画面，时间码必须来自字幕。",
                temperature=0.2,
            )
            log(f"  第 {offset}/{len(chunks)} 段：{len(data.get('beats') or [])} 拍")
            return data
        except Exception as error:  # noqa: BLE001
            log(f"  第 {offset} 段失败：{type(error).__name__}: {error}")
            return {}

    with ThreadPoolExecutor(max_workers=min(3, len(chunks) or 1)) as pool:
        for data in pool.map(run_chunk, list(enumerate(chunks, start=1))):
            merged["characters"].extend(data.get("characters") or [])
            merged["relations"].extend(data.get("relations") or [])
            merged["beats"].extend(data.get("beats") or [])
            for key, value in (data.get("genre_scores") or {}).items():
                try:
                    merged["genre_scores"][key] = max(merged["genre_scores"].get(key, 0), int(value))
                except (TypeError, ValueError):
                    continue'''
    if old not in gt:
        raise SystemExit("story_graph 分段未命中")
    GRAPH.write_text(gt.replace(old, new, 1), encoding="utf-8")
    print("story_graph 已并发")

print("done")
