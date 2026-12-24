"""stage_assets 提速：两个抽取器并行 + 按字幕哈希缓存 + 每次调用超时 + 实时日志。"""

from __future__ import annotations

import pathlib

P = pathlib.Path(__file__).resolve().parents[1] / 'pipeline/review_flow.py'
text = P.read_text(encoding="utf-8")

if "assets_cache_hit" in text:
    print("已改过，跳过")
    raise SystemExit(0)

start_anchor = '    live(8, "读取字幕，准备拆人物与关系")'
end_anchor = '    live(85, "生成人读版资产清单")'
start = text.find(start_anchor)
end = text.find(end_anchor)
if start == -1 or end == -1 or end < start:
    raise SystemExit("找不到 stage_assets 的抽取段")

new_block = '''    import hashlib  # noqa: PLC0415
    import threading  # noqa: PLC0415
    from concurrent.futures import ThreadPoolExecutor  # noqa: PLC0415

    source_hash = hashlib.sha256(subtitles.encode("utf-8", "replace")).hexdigest()[:16]
    assets_path = out / "03-assets.json"
    facts_path = out / "03-facts.json"

    # 缓存命中：字幕没变就直接复用（重跑秒开）
    if params.get("force") is not True and assets_path.is_file():
        try:
            cached = json.loads(assets_path.read_text(encoding="utf-8"))
            if cached.get("sourceHash") == source_hash:
                live(95, "命中缓存：字幕未变，直接复用上次结果")
                log.append("字幕未变化，复用 03-assets.json / 03-facts.json")
                drama_c = cached.get("drama") or {}
                genre_c = drama_c.get("genre") or {}
                summary_c = {
                    "人物数": len(cached.get("characters") or []),
                    "关系组": len(cached.get("relations") or []),
                    "beats": len(cached.get("beats") or []),
                    "强拍(≥4)": sum(1 for beat in cached.get("beats") or []
                                 if int(beat.get("importance") or 0) >= 4),
                    "类型判定": f"{genre_c.get('primary')}（副 {genre_c.get('secondary')}）",
                    "片头/停点": f"@{drama_c.get('hook_beat')} → @{drama_c.get('cliff_beat')}",
                    "来源": "缓存",
                }
                live(100, "资产确认完成（缓存）")
                return summary_c, [str(assets_path), str(out / "03-assets.md")], log
        except Exception:  # noqa: BLE001
            pass

    gate = threading.Semaphore(3)
    progress = {"facts": 5.0, "story": 5.0}

    def bump(kind: str, value: float, message: str) -> None:
        progress[kind] = max(progress[kind], value)
        overall = 5 + 0.85 * (progress["facts"] + progress["story"]) / 2
        live(overall, message, log_line=message)

    def run_facts():
        try:
            import story_facts  # noqa: PLC0415

            with gate:
                data = story_facts.extract(
                    subtitles, drama=state.get("name") or "", genre=state.get("genre") or "",
                    llm=lambda p, system="", temperature=0.2: llm_json(
                        p, system=system, temperature=temperature, timeout=150),
                    on_log=lambda message: (log.append(message), bump("facts", 60, message)),
                )
            (facts_path).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            bump("facts", 100, f"人物/事件事实卡完成：{len(data.get('characters') or [])} 人")
            return data
        except Exception as error:  # noqa: BLE001
            log.append(f"人物/事件事实卡失败（不影响拆场）：{type(error).__name__}: {error}")
            bump("facts", 100, "事实卡失败，继续拆场")
            return None

    def run_story():
        try:
            import story_graph  # noqa: PLC0415

            with gate:
                data = story_graph.extract(
                    subtitles,
                    pictures=[str(params.get("pictures") or [])] if params.get("pictures") else None,
                    llm=lambda p, system="", temperature=0.2: llm_json(
                        p, system=system, temperature=temperature, timeout=150),
                    drama=state.get("name") or "",
                    genre_hint=state.get("genre") or "",
                    on_log=lambda message: (log.append(message), bump("story", 60, message)),
                )
            data["sourceHash"] = source_hash
            (assets_path).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            bump("story", 100, f"拆场完成：{len(data.get('beats') or [])} 拍")
            return data
        except Exception as error:  # noqa: BLE001
            log.append(f"拆场失败：{type(error).__name__}: {error}")
            raise

    live(6, "并行抽取：人物/事件事实卡 + 拆场（两路同时跑）")
    with ThreadPoolExecutor(max_workers=2) as pool:
        facts_future = pool.submit(run_facts)
        story_future = pool.submit(run_story)
        facts = facts_future.result()
        story = story_future.result()

    if facts is None:
        facts = {}
'''

text = text[:start] + new_block + text[end:]
P.write_text(text, encoding="utf-8")
print("stage_assets 已改为并行 + 缓存")
