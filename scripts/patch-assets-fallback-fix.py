"""修 stage_assets 的 NameError：run_story 里不该引用外层还没赋值的 facts。

改为：run_story 失败返回 None，池子结束后在 stage_assets 主体里做事实卡兜底。
"""

from __future__ import annotations

import pathlib

P = pathlib.Path(__file__).resolve().parents[1] / 'pipeline/review_flow.py'
text = P.read_text(encoding="utf-8")

old = '''        except Exception as error:  # noqa: BLE001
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
new = '''        except Exception as error:  # noqa: BLE001
            log.append(f"拆场失败：{type(error).__name__}: {error}")
            return None'''
if old not in text:
    raise SystemExit("找不到拆场失败分支")
text = text.replace(old, new, 1)

old_pool = '''    live(6, "并行抽取：人物/事件事实卡 + 拆场（两路同时跑）")
    with ThreadPoolExecutor(max_workers=2) as pool:
        facts_future = pool.submit(run_facts)
        story_future = pool.submit(run_story)
        facts = facts_future.result()
        story = story_future.result()

    if facts is None:
        facts = {}'''
new_pool = '''    live(6, "并行抽取：人物/事件事实卡 + 拆场（两路同时跑）")
    with ThreadPoolExecutor(max_workers=2) as pool:
        facts_future = pool.submit(run_facts)
        story_future = pool.submit(run_story)
        facts = facts_future.result()
        story = story_future.result()

    if facts is None:
        facts = {}

    # 拆场失败 → 用事实卡兜底（时间码由台词反查字幕）
    if story is None:
        if not facts:
            raise RuntimeError("拆场与事实卡都失败，无法继续；检查模型可用性后重试")
        import story_graph  # noqa: PLC0415

        story = story_graph.from_facts(facts, subtitles, drama=state.get("name") or "")
        story["sourceHash"] = source_hash
        assets_path.write_text(json.dumps(story, ensure_ascii=False, indent=2), encoding="utf-8")
        bump("story", 100, f"用事实卡兜底成功：{len(story.get('beats') or [])} 拍")
        log.append("⚠ 拆场失败，已用事实卡兜底（时间码由台词反查）")'''
if old_pool not in text:
    raise SystemExit("找不到并行池段")
text = text.replace(old_pool, new_pool, 1)

P.write_text(text, encoding="utf-8")
print("stage_assets：兜底移到池子外，修掉 NameError")
