"""把「顺序重排」升级为「按片源播放顺序连续取画面」。

之前的修复仍按"镜头长度 ≥ 需求"筛，遇到短镜头就会跳过整集 → 素材序列出现 1→3→5→4 的乱跳。
实际上 ffmpeg 切片不受镜头边界限制：只要「起点 + 时长 ≤ 该素材剩余长度」就能取。

新做法：
    playhead = (素材序号, 片内时间)
    每段取 playhead 起 need 秒，然后把 playhead 前进 need + 0.35s；
    本集不够就跳到下一集开头。
结果：画面严格按集数+时间连续播放，天然与剧情同向，不可能重复或倒退。
"""

from __future__ import annotations

import pathlib

P = pathlib.Path(__file__).resolve().parents[1] / 'pipeline/runner.py'
text = P.read_text(encoding="utf-8")

start = text.find("def _repair_story_order(")
if start == -1:
    raise SystemExit("找不到 _repair_story_order")
end = text.find("def _v3_match_stage(", start)

new_func = '''def _repair_story_order(edl: list[dict], segment_list: list[dict],
                        offsets: dict[str, float]) -> int:
    """按片源播放顺序连续取画面（严格单调、不重复、不倒退）。

    ffmpeg 切片不受镜头边界限制，只要「起点 + 时长 ≤ 素材长度」即可，
    所以这里直接维护一个播放游标，逐段往后取——画面因此天然跟着剧情走。
    只改 material/start，不动 duration，配音与字幕不受影响。
    """
    if not segment_list or not edl:
        return 0

    # 每条素材的总长度（用 segment 的最大结束时间推算，取整到秒足够）
    length_by_path: dict[str, float] = {}
    for item in segment_list:
        path = str(item.get("path"))
        end = float(item.get("end") or 0.0)
        length_by_path[path] = max(length_by_path.get(path, 0.0), end)
    order = sorted(length_by_path, key=lambda path: offsets.get(path, 0.0))
    if not order:
        return 0

    index = 0
    cursor = 0.0
    hop = 0.35
    repaired = 0

    for row in edl:
        if str(row.get("kind")) == "hook":
            # 爆款开头允许来自任何位置；播放游标从该段结束后继续
            base = offsets.get(str(row.get("material")), 0.0)
            hook_start = float(row.get("start") or 0.0)
            hook_len = float(row.get("duration") or 0.0)
            if str(row.get("path") or "") in order:
                index = order.index(str(row.get("material")))
            cursor = hook_start + hook_len + hop
            continue

        need = float(row.get("duration") or 0.0)
        if need <= 0.05:
            continue

        # 找一个能放下 need 秒的位置
        while index < len(order) and cursor + need > length_by_path[order[index]] - 0.05:
            index += 1
            cursor = 0.0
        if index >= len(order):
            break

        path = order[index]
        picked_start = round(cursor, 3)
        old_material = str(row.get("material"))
        old_start = round(float(row.get("start") or 0.0), 3)
        if old_material != path or abs(old_start - picked_start) > 0.05:
            row["material"] = path
            row["name"] = pathlib.Path(path).name
            row["start"] = picked_start
            row["storyOrderFixed"] = True
            repaired += 1
        cursor = picked_start + need + hop

    return repaired


'''

text = text[:start] + new_func + text[end:]
P.write_text(text, encoding="utf-8")
print("_repair_story_order 已改为「播放游标连续取画面」")
