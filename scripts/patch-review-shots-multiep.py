"""判断视觉片段要覆盖**所有集**（原来只处理第一集，18 集项目只切出第一集的 41 镜）。

改法：逐集检测 → 每集镜头时间码加上 episodeOffsets 里的累计偏移 → 合并成一条总镜头表，
每条 shot 带 episode 字段，供时间线按集取画面。
"""

from __future__ import annotations

import pathlib

P = pathlib.Path(__file__).resolve().parents[1] / 'pipeline/review_flow.py'
text = P.read_text(encoding="utf-8")

if "def stage_shots(state" not in text:
    raise SystemExit("找不到 stage_shots")
if "逐集检测" in text:
    print("已改过，跳过")
    raise SystemExit(0)

old = '''def stage_shots(state: dict, out: Path, params: dict) -> tuple[dict, list[str], list[str]]:
    video = state.get("video") or ""
    if not video or not Path(video).is_file():
        raise RuntimeError("缺少源视频")
    threshold = float(params.get("sceneThreshold") or state.get("sceneThreshold") or 0.3)
    live(10, f"探测时长并按 scene>{threshold} 检测切点…")
    started = time.time()
    shots, used, log = detect_scenes(video, threshold)
    log.append(f"镜头切分完成，用时 {time.time() - started:.1f}s，共 {len(shots)} 镜")
    if not shots:
        raise RuntimeError("没切出镜头")
    live(90, f"切出 {len(shots)} 个镜头，写入镜头表")
    info = probe(video)
    target = out / "02-shots.json"
    target.write_text(json.dumps({"video": video, "threshold": used, "probe": info, "shots": shots},
                                 ensure_ascii=False, indent=2), encoding="utf-8")
    durations = [shot["duration"] for shot in shots]
    summary = {
        "镜头数": len(shots),
        "平均镜头长": f"{sum(durations) / len(durations):.2f}s",
        "最短/最长": f"{min(durations):.2f}s / {max(durations):.2f}s",
        "素材时长": f"{info.get('duration', '?')}s",
        "分辨率": info.get("video", "?"),
        "采用阈值": used,
        "判定规则": f"scene>{used} 即切（不够目标镜头数会自动降阈值）；<0.35s 碎镜丢弃",
    }
    return summary, [str(target)], log'''

new = '''def stage_shots(state: dict, out: Path, params: dict) -> tuple[dict, list[str], list[str]]:
    """逐集检测 → 时间码按集偏移合并 → 一条覆盖全片的镜头表。"""
    threshold = float(params.get("sceneThreshold") or state.get("sceneThreshold") or 0.3)
    materials = [str(item) for item in (state.get("materials") or []) if item]
    if not materials:
        video = state.get("video") or ""
        materials = [video] if video else []
    materials = [item for item in materials if Path(item).is_file()]
    if not materials:
        raise RuntimeError("缺少源视频")

    offsets = {item.get("name"): float(item.get("offset") or 0.0) for item in (state.get("episodeOffsets") or [])}
    log: list[str] = []
    all_shots: list[dict] = []
    used_all: list[float] = []
    started = time.time()
    total_seconds = 0.0
    for index, material in enumerate(materials, start=1):
        name = Path(material).name
        live(5 + 85 * (index - 1) / max(1, len(materials)),
             f"第 {index}/{len(materials)} 集：检测切点（scene>{threshold}）")
        offset = offsets.get(name, total_seconds)
        try:
            shots, used, lines = detect_scenes(material, threshold)
        except Exception as error:  # noqa: BLE001
            log.append(f"  第 {index} 集检测失败：{type(error).__name__}: {error}")
            continue
        info = probe(material)
        duration = float(info.get("duration") or 0)
        total_seconds = max(total_seconds, offset + duration)
        used_all.append(used)
        for shot in shots:
            all_shots.append({
                "index": 0,
                "episode": index,
                "source": name,
                "start": round(offset + shot["start"], 3),
                "end": round(offset + shot["end"], 3),
                "duration": shot["duration"],
                "localStart": shot["start"],
            })
        log.append(f"  第 {index} 集：{len(shots)} 镜（阈值 {used}，本集 {duration:.1f}s）")

    if not all_shots:
        raise RuntimeError("没切出镜头")
    all_shots.sort(key=lambda shot: shot["start"])
    for number, shot in enumerate(all_shots, start=1):
        shot["index"] = number
    live(90, f"共切出 {len(all_shots)} 个镜头（{len(materials)} 集），写入镜头表")

    target = out / "02-shots.json"
    target.write_text(json.dumps({
        "materials": materials, "threshold": used_all[0] if used_all else threshold,
        "totalSeconds": round(total_seconds, 3), "shots": all_shots,
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    durations = [shot["duration"] for shot in all_shots]
    summary = {
        "镜头数": len(all_shots),
        "集数": len(materials),
        "平均镜头长": f"{sum(durations) / len(durations):.2f}s",
        "最短/最长": f"{min(durations):.2f}s / {max(durations):.2f}s",
        "总时长": f"{round(total_seconds, 1)}s",
        "采用阈值": used_all[0] if used_all else threshold,
        "耗时": f"{time.time() - started:.0f}s",
        "判定规则": f"逐集 scene>{threshold} 切点，时间码按集累计偏移",
    }
    return summary, [str(target)], log'''

if old not in text:
    raise SystemExit("stage_shots 原文不匹配")
text = text.replace(old, new, 1)
P.write_text(text, encoding="utf-8")
print("stage_shots 已改成逐集覆盖")
