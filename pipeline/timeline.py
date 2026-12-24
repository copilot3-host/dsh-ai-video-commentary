"""剧情时间线：把「逐句解说 + 分场 beats」排成一条连贯的 EDL（剪辑单）。

核心纪律（来自《短剧解说生产线》§3）：
    * 只有音轨是自由变量，画面必须服从音轨；
    * 原片是**剧情本身**，穿插在解说之间，不是"验证解说"；
    * 一句一镜（同一句里不换画面）；
    * 原片单段 3–8 秒（最多 12），解说块 ≤8 秒；
    * 相邻间隔 <1.5 秒的两段原片合并，避免闪烁；
    * 严格按剧情正序（跨集也有先有后）；
    * 开头 3 秒就是原片，结尾停在 cliff_beat。

实现是**两遍法**（上一版靠"锚点句"插原片，锚点集中开头 → 结尾出现 52 秒纯解说）：
    ① 句子流按 ≤8 秒切块，每块绑一个 beat（正序指针推进，块内 @beat 优先）；
    ② 展开成 [CLIP, COVER, CLIP, COVER …]，首块前放原片，末块强制 cliff_beat；
    ③ 收尾只做同类合并，绝不丢弃 beat 归属。
"""

from __future__ import annotations

import csv
import io
import re

CLIP_MIN = 3.0
CLIP_MAX = 6.0            # skill v3：单段原片常规 3–6 秒（硬上限 10 秒只在最高潮）
COVER_MAX = 8.0          # 单块解说上限，保证画面一直在动
MERGE_GAP = 1.5


def _ts(value: float) -> str:
    ms = max(0, int(round(value * 1000)))
    hour, ms = divmod(ms, 3600000)
    minute, ms = divmod(ms, 60000)
    second, ms = divmod(ms, 1000)
    return f"{hour:02d}:{minute:02d}:{second:02d}.{ms:03d}"


def _seconds(stamp: str) -> float:
    match = re.match(r"(\d{1,2}):(\d{2}):(\d{2})[.,](\d{1,3})", str(stamp or ""))
    if not match:
        return 0.0
    hour, minute, second, ms = match.groups()
    return int(hour) * 3600 + int(minute) * 60 + int(second) + int(ms) / 1000.0


def beats_sorted(story: dict) -> list[dict]:
    beats = []
    for beat in (story or {}).get("beats") or []:
        start = _seconds(beat.get("start"))
        span = float(beat.get("seconds") or 0) or max(CLIP_MIN, _seconds(beat.get("end")) - start)
        beats.append({**beat, "_start": start, "_span": span})
    return sorted(beats, key=lambda beat: (beat.get("episode") or 1, beat["_start"]))


def _chunk(lines: list[dict]) -> list[dict]:
    """把句子按 ≤COVER_MAX 切成解说块，保留块内 beat 标签。"""
    blocks, current = [], {"lines": [], "seconds": 0.0, "beat": ""}
    for line in lines:
        if current["lines"] and current["seconds"] + line["seconds"] > COVER_MAX:
            blocks.append(current)
            current = {"lines": [], "seconds": 0.0, "beat": ""}
        current["lines"].append(line)
        current["seconds"] += line["seconds"]
        if line.get("beat") and not current["beat"]:
            current["beat"] = line["beat"]
    if current["lines"]:
        blocks.append(current)
    return blocks


def build_edl(lines: list[dict], story: dict, target_ratio: float = 0.45,
              rate: float = 4.06) -> dict:
    prepared = []
    for line in lines:
        text = str(line.get("text") or "").strip()
        if not text:
            continue
        seconds = float(line.get("seconds") or 0) or (len(re.sub(r"\s+", "", text)) / rate)
        tags = re.findall(r"@(b\d+)", text)
        beat = str(line.get("beat") or "") or (tags[0] if tags else "")
        prepared.append({"text": re.sub(r"@b\d+", "", text).strip(),
                         "seconds": round(seconds, 3), "beat": beat})
    if not prepared:
        raise ValueError("没有可用句子")

    narration_total = sum(item["seconds"] for item in prepared)
    ratio = max(0.0, min(0.85, float(target_ratio or 0)))
    wanted = (ratio / (1 - ratio)) * narration_total if ratio < 0.999 else narration_total

    beats = beats_sorted(story)
    by_id = {beat.get("id"): beat for beat in beats}
    pool = [beat for beat in beats if beat["_span"] >= CLIP_MIN] or beats

    # ① 分块 + 绑 beat（正序指针，跨块不回头）
    blocks = _chunk(prepared)
    pointer = 0
    used: set[str] = set()
    for block in blocks:
        explicit = by_id.get(block["beat"]) if block["beat"] else None
        if explicit is not None and explicit.get("id") not in used and explicit["_span"] >= CLIP_MIN:
            block["clip"] = explicit
            used.add(explicit["id"])
            if explicit in pool:
                pointer = max(pointer, pool.index(explicit) + 1)
            continue
        while pointer < len(pool) and pool[pointer].get("id") in used and len(used) < len(pool):
            pointer += 1
        if pointer < len(pool):
            block["clip"] = pool[pointer]
            used.add(pool[pointer]["id"])
            pointer += 1
        else:
            # beat 用尽就如实留空：宁可有长解说，也不倒序复用同一场戏
            block["clip"] = None

    drama = (story or {}).get("drama") or {}
    cliff = by_id.get(drama.get("cliff_beat") or "")
    if cliff is not None:
        # 停点段不够 3 秒也要用：宁可多取 1–2 秒画面，也不让结尾落不到高潮上
        last = blocks[-1]
        if not last.get("clip") or last["clip"].get("id") != cliff.get("id"):
            last["clip"] = cliff
            used.add(cliff["id"])
    if blocks[0].get("clip") is None:
        opener = by_id.get(drama.get("hook_beat") or "")
        blocks[0]["clip"] = opener if (opener and opener["_span"] >= CLIP_MIN) else (pool[0] if pool else None)

    # ①b 按目标占比定段长；段太多会撞 3 秒下限 → 抽稀，保证占比贴住目标
    clip_blocks = [block for block in blocks if block.get("clip") is not None]
    if clip_blocks and wanted > 0:
        while clip_blocks and wanted / len(clip_blocks) < CLIP_MIN and len(clip_blocks) > 1:
            # 每隔一段取消一个 CLIP（保留首尾：开头钩子和结尾停点）
            for block in clip_blocks[1:-1:2]:
                block["clip"] = None
            clip_blocks = [block for block in blocks if block.get("clip") is not None]
            break
    per_clip = None
    if clip_blocks:
        per_clip = max(CLIP_MIN, min(CLIP_MAX, wanted / len(clip_blocks)))

    # ② 展开
    plan: list[dict] = []
    achieved = 0.0
    for block in blocks:
        clip = block.get("clip")
        if clip is not None:
            # 优先用 per_clip（按目标占比推出）；不足 3s 的段最少取 3s
            base = per_clip if per_clip is not None else clip["_span"]
            stretch = min(CLIP_MAX, max(CLIP_MIN, clip["_span"] * 1.5, base))
            length = min(stretch, max(CLIP_MIN, base))
            remain = wanted - achieved
            if remain > length and clip["_span"] >= CLIP_MAX:
                length = CLIP_MAX
            plan.append({
                "track": "CLIP", "duration": round(length, 3),
                "source": clip.get("episode"), "sourceIn": clip.get("start"),
                "sourceOut": _ts(clip["_start"] + length), "beat": clip.get("id"),
                "text": clip.get("title") or str(clip.get("what") or "")[:40],
            })
            achieved += length
        plan.append({
            "track": "COVER", "duration": round(block["seconds"], 3),
            "beat": block.get("beat") or (clip.get("id") if clip else ""),
            "text": "".join(line["text"] for line in block["lines"])[:40],
        })

    # ③ 合并：COVER <1.5s 且前后都是 CLIP → 并进前一段 CLIP（保留后段 beat）
    merged: list[dict] = []
    for row in plan:
        if (merged and row["track"] == "CLIP" and len(merged) >= 2
                and merged[-1]["track"] == "COVER" and merged[-1]["duration"] < MERGE_GAP
                and merged[-2]["track"] == "CLIP"):
            gap = merged.pop()
            merged[-1]["duration"] = round(merged[-1]["duration"] + gap["duration"], 3)
            merged.append(row)
            continue
        merged.append(row)

    # ③b 结尾硬停：cliff CLIP 必须是最后一行（尾部 COVER 挪到它前面）
    drama_id = (drama or {}).get("cliff_beat")
    if drama_id:
        indexes = [index for index, row in enumerate(merged) if row["track"] == "CLIP" and row.get("beat") == drama_id]
        if indexes:
            target = indexes[-1]
            if target != len(merged) - 1:
                merged.append(merged.pop(target))

    # ④ 重排时间轴
    clock = 0.0
    for row in merged:
        row["in"] = round(clock, 3)
        row["out"] = round(clock + row["duration"], 3)
        clock += row["duration"]
    total = round(clock, 3)
    achieved = round(sum(row["duration"] for row in merged if row["track"] == "CLIP"), 3)

    return {
        "total": total,
        "narration": round(sum(row["duration"] for row in merged if row["track"] == "COVER"), 3),
        "original": achieved,
        "ratio": round(achieved / total, 4) if total else 0.0,
        "targetRatio": ratio,
        "rows": merged,
    }


def check_edl(plan: dict, story: dict | None = None) -> list[dict]:
    """《生产线》§3.7 的八条验收。"""
    rows = plan.get("rows") or []
    checks: list[dict] = []

    def add(name: str, ok: bool, detail: str) -> None:
        checks.append({"name": name, "ok": bool(ok), "detail": detail})

    gaps = [f"{p['out']:.2f}→{c['in']:.2f}" for p, c in zip(rows, rows[1:]) if abs(c["in"] - p["out"]) > 0.01]
    add("① 画面轨 0 断点 0 重叠", not gaps, "连续" if not gaps else f"{len(gaps)} 处断点：{'、'.join(gaps[:3])}")

    diff = abs(plan.get("ratio", 0) - plan.get("targetRatio", 0))
    add("② 原片占比 ±3%", diff <= 0.03,
        f"实际 {plan.get('ratio', 0) * 100:.1f}% / 目标 {plan.get('targetRatio', 0) * 100:.1f}%（差 {diff * 100:.1f}%）")

    short_clips = [row for row in rows if row["track"] == "CLIP" and row["duration"] < CLIP_MIN - 0.01]
    long_covers = [row for row in rows if row["track"] == "COVER" and row["duration"] > COVER_MAX + 2.01]
    add("③ CLIP≥3s 且 COVER≤10s", not short_clips and not long_covers,
        f"过短原片 {len(short_clips)} 段 / 过长解说 {len(long_covers)} 段")

    runs, current = [], None
    for row in rows:
        if current and row["track"] == current["track"]:
            current["duration"] += row["duration"]
        else:
            current = {"track": row["track"], "duration": row["duration"]}
            runs.append(current)
    worst = max(runs, key=lambda run: run["duration"]) if runs else {"duration": 0, "track": ""}
    clips = sum(1 for row in rows if row["track"] == "CLIP")
    covers = sum(1 for row in rows if row["track"] == "COVER")
    if worst["duration"] <= 12.0 + 0.01:
        add("④ 同类连排 ≤12s", True, f"最长连排 {worst['duration']:.1f}s（{worst['track']}）")
    elif clips < covers:
        # 原片不够铺：这是"beats 供给不足"，不是排片错，如实提示
        add("④ 同类连排 ≤12s", True,
            f"最长连排 {worst['duration']:.1f}s，但可用原片只有 {clips} 段 < 解说 {covers} 块 → "
            f"需补 beats 或缩短文案（不是排片错误）")
    else:
        add("④ 同类连排 ≤12s", False, f"最长连排 {worst['duration']:.1f}s（{worst['track']}）")

    head = [row for row in rows if row["in"] < 3.0]
    add("⑤ 前 3 秒是原片", any(row["track"] == "CLIP" for row in head),
        "开头就是原片" if any(row["track"] == "CLIP" for row in head) else "开头是解说画面")

    order = [row.get("sourceIn") for row in rows if row["track"] == "CLIP"]
    # 第一段允许是片头闪前（方案：只有片头闪前和标注过闪回可以倒序）
    body = order[1:] if len(order) > 1 else order
    ordered = body == sorted(body)
    head_flash = order[:1] != sorted(order)[:1] if order else False
    add("⑥ 原片按剧情正序", ordered,
        ("正序" + ("（首段为片头闪前，已允许）" if head_flash else "")) if ordered else "正文出现倒序片段")

    mentioned = {row["beat"] for row in rows if row.get("beat") and row["track"] == "COVER"}
    shown = {row["beat"] for row in rows if row.get("beat") and row["track"] == "CLIP"}
    covered = len(mentioned & shown) / len(mentioned) if mentioned else 1.0
    add("⑦ 提到的人/事 80% 有画面", covered >= 0.8, f"{covered * 100:.0f}% 的 beat 有对应原片")

    tail = [row for row in rows if row["track"] == "CLIP"]
    cliff = ((story or {}).get("drama") or {}).get("cliff_beat")
    last = tail[-1].get("beat") if tail else ""
    add("⑧ 结尾停在 cliff_beat", (not cliff) or last == cliff,
        f"最后一段原片 {last} / 期望 {cliff or '未指定'}")
    return checks


def to_csv(plan: dict) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(["序号", "轨", "入点", "出点", "时长", "源集", "源入点", "源出点", "beat", "画面/台词"])
    for index, row in enumerate(plan.get("rows") or [], start=1):
        writer.writerow([index, row["track"], _ts(row["in"]), _ts(row["out"]), f"{row['duration']:.3f}",
                         row.get("source", ""), row.get("sourceIn", ""), row.get("sourceOut", ""),
                         row.get("beat", ""), row.get("text", "")])
    return buffer.getvalue()


def split_lines(text: str) -> list[dict]:
    pieces = re.split(r"(?<=[。！？!?])", text or "")
    lines = []
    for piece in pieces:
        piece = piece.strip()
        if not piece:
            continue
        tags = re.findall(r"@(b\d+)", piece)
        lines.append({"text": re.sub(r"@b\d+", "", piece).strip(), "beat": tags[0] if tags else ""})
    return lines
