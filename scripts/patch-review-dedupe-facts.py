"""剧情节点不要再重复拆场（资产确认已经做过）；404 提示改名工作流。"""

from __future__ import annotations

import pathlib

PIPE = pathlib.Path(__file__).resolve().parents[1] / 'pipeline/review_flow.py'
text = PIPE.read_text(encoding="utf-8")

old = """    story = None
    try:
        import story_graph  # noqa: PLC0415"""
new = """    story = None
    existing = out / "03-assets.json"
    if existing.is_file():
        try:
            story = json.loads(existing.read_text(encoding="utf-8"))
            log.append(f"复用第 3 步资产确认的 {len(story.get('beats') or [])} 拍")
        except Exception:  # noqa: BLE001
            story = None
    try:
        import story_graph  # noqa: PLC0415"""
if old not in text:
    raise SystemExit("找不到剧情拆场入口")
text = text.replace(old, new, 1)

# 只有没有 story 时才真去拆
old2 = """        story = story_graph.extract(
            subtitles,
            pictures=[str(shot.get("picture")) for shot in (params.get("pictures") or [])][:8],
            llm=llm_json,
            drama=state.get("name") or "",
            genre_hint=state.get("genre") or "",
            on_log=log.append,
        )"""
new2 = """        if story is None:
            story = story_graph.extract(
                subtitles,
                pictures=[str(shot.get("picture")) for shot in (params.get("pictures") or [])][:8],
                llm=llm_json,
                drama=state.get("name") or "",
                genre_hint=state.get("genre") or "",
                on_log=log.append,
            )"""
if old2 not in text:
    raise SystemExit("找不到 story_graph.extract 调用")
text = text.replace(old2, new2, 1)

PIPE.write_text(text, encoding="utf-8")
print("剧情节点已改为复用资产确认结果")

MAIN = pathlib.Path(__file__).resolve().parents[1] / 'web/src/main.jsx'
ui = MAIN.read_text(encoding="utf-8")
ui = ui.replace("'宿主还没加载审核流接口（/api/ai-video/review 返回 404）。'", "'宿主还没加载工作流接口（/api/ai-video/review 返回 404）。'")
ui = ui.replace("'原因是 DSH 宿主进程启动时间早于插件更新——需要重启一次 DSH Desktop。'", "'原因是 DSH 宿主进程启动时间早于插件更新——需要重启一次 DSH Desktop。'")
ui = ui.replace("'出片 / 逐帧分析 / 配置 这些老接口仍然可用，只有审核流这一块需要重启宿主。'", "'出片 / 逐帧分析 / 配置 这些老接口仍然可用，只有工作流这一块需要重启宿主。'")
ui = ui.replace("$('#rv-title').textContent = '审核流未加载'", "$('#rv-title').textContent = '工作流未加载'")
MAIN.write_text(ui, encoding="utf-8")
print("404 提示已改名")
