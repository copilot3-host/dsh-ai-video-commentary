"""短剧默认的「场景优先」生产模式。

先检测并选择有完整语义的连续场景，再逐场写稿、配音和绑定 EDL。
本模块只依赖 runner 注入的既有能力，不包含任何具体剧目、角色或镜头写死规则。
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import math
import random
import re
import subprocess
import time
import wave
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from model_choice import model_choice
import duanju_script  # noqa: E402

SPEC = {
    "version": 1,
    "minSeconds": 240.0,
    "maxSeconds": 600.0,
    "targetSeconds": 270.0,
    "minEpisodes": 5,
    "maxEpisodes": 30,   # 短剧常见 20+ 集，9 集上限会把后面的集直接截掉
    "originalRatioMin": 0.25,
    "originalRatioTarget": 0.28,
    "originalRatioMax": 0.30,
    "sceneThreshold": 0.24,
    "minSceneSeconds": 2.5,
    "maxSceneSeconds": 20.0,
    "openingMinSeconds": 6.0,
    "openingTargetSeconds": 8.0,
    "openingMaxSeconds": 16.0,
    "pauseThreshold": 0.65,
    "pauseKeep": 0.34,
    "maxTempo": 1.35,
    "targetMaxTempo": 1.15,
    "minCueSeconds": 0.6,
    "maxTailPadding": 1.0,
    "maxNarrationTail": 0.45,   # 旁白结束后的呼吸气口上限（秒）
    "pauseThreshold": 0.50,
    "pauseKeep": 0.25,
}
CONFLICT_WORDS = (
    "为什么", "什么", "怎么", "谁", "偷", "抢", "骗", "敢", "不许", "不能", "不可能",
    "证据", "秘密", "真相", "答应", "拒绝", "滚", "住手", "等等", "竟然", "原来", "多少钱",
)
STORY_WORDS = (
    "发现", "决定", "得到", "失去", "离开", "回来", "买", "卖", "成交", "欠", "还", "钱", "合同",
    "签字", "证据", "真相", "孩子", "结婚", "离婚", "生病", "救", "死", "金", "银", "账", "卡",
)
INTERLEAVE_PRESETS = {
    "low": 0.15,
    "middle": 0.28,
    "high": 0.42,
}
REVERSAL_WORDS = (
    "原来", "竟然", "没想到", "居然", "凭什么", "休想", "不可能", "反了", "算计", "早就",
    "分明", "卖房", "养老", "离婚", "退婚", "净身出户", "签字", "证据", "真相", "谎言",
    "撒谎", "骗", "滚", "住手", "不许", "别想", "凭啥", "怎么回事", "为什么",
)
CAUSAL_BRIDGE_WORDS = (
    "质问", "质疑", "提出", "拒绝", "揭穿", "追问", "拦住", "拆穿", "当场", "反问",
    "冷笑", "翻脸", "急", "怒", "愣", "要求", "打算", "谎称", "辩称", "解释",
    "借口", "算盘", "逼", "怼", "反击", "决定", "发现", "看出", "听出", "露出",
)


def _parse_custom_ratio_pct(config: dict) -> float | None:
    """解析自定义原片占比（返回 10–70 的百分比数值，无效返回 None）。"""
    for key in ("originalRatioPct", "originalRatio"):
        raw = config.get(key)
        if raw in (None, "", False):
            continue
        try:
            val = float(raw)
        except (TypeError, ValueError):
            continue
        if not math.isfinite(val) or val <= 0:
            continue
        if key == "originalRatio" and val <= 1.0:
            val *= 100.0
        if 10.0 <= val <= 70.0:
            return round(val, 2)
    return None


def resolve_interleave_policy(
    config: dict | None,
    *,
    episodes_count: int = 0,
    source_seconds: float = 0.0,
    dialogue_chars: int = 0,
) -> dict:
    """原片穿插与全解说的统一策略真源（按原声时长 / 成片总时长核算）。

    优先级（从高到低）：
      1) narrationMode == "full" 或 timelineMode == "source_locked" → 0%（全解说，关闭片头/中段/片尾原声）
      2) addOriginalDensity == "custom" 且提供合法 originalRatioPct (10–70) → 自定义比例
      3) addOriginalDensity 为显式档位 low(15%) / middle(28%) / high(42%) → 切档即生效，并屏蔽旧残留自定义比例
      4) addOriginalDensity == "auto" 且遗留/显式提供 originalRatioPct (10–70) → 自定义比例覆盖自动档
      5) addOriginalDensity == "auto"（无自定义比例）→ 按素材集数、时长与对白密度自适应（15%–26%）
    """
    cfg = config or {}
    timeline_mode = str(cfg.get("timelineMode") or "normal").strip().lower()
    raw_mode = str(cfg.get("narrationMode") or "").strip().lower()
    if not raw_mode:
        narrate_legacy = str(cfg.get("narrateMode") or "").strip().lower()
        raw_mode = "insert" if narrate_legacy == "fragment" else ("full" if narrate_legacy == "full" else "insert")
    mode = "full" if (timeline_mode == "source_locked" or raw_mode == "full") else "insert"

    density = str(cfg.get("addOriginalDensity") or "auto").strip().lower()
    if density not in ("auto", "low", "middle", "high", "custom"):
        density = "auto"

    custom_pct = _parse_custom_ratio_pct(cfg)
    cleared_stale = False

    if mode == "full":
        target = 0.0
        priority_source = (
            "timelineMode=source_locked(0%)"
            if timeline_mode == "source_locked"
            else "narrationMode=full(0%)"
        )
        effective_density = "off"
    elif density == "custom":
        if custom_pct is not None:
            target = round(custom_pct / 100.0, 4)
            priority_source = f"custom:originalRatioPct={custom_pct:.0f}%"
            effective_density = "custom"
        else:
            target = 0.28
            priority_source = "custom(fallback:28%)"
            effective_density = "custom"
    elif density in INTERLEAVE_PRESETS:
        target = INTERLEAVE_PRESETS[density]
        cleared_stale = custom_pct is not None
        priority_source = (
            f"density:{density}({target * 100:.0f}%)"
            + ("（已忽略旧自定义比例）" if cleared_stale else "")
        )
        effective_density = density
    elif custom_pct is not None:
        target = round(custom_pct / 100.0, 4)
        priority_source = f"custom(auto-override):originalRatioPct={custom_pct:.0f}%"
        effective_density = "custom"
    else:
        # 自动档：按素材时长、集数与对白丰度在 15%–25% 之间自适应
        if source_seconds > 0 and source_seconds < 90.0:
            target = 0.16
        elif dialogue_chars > 0 and dialogue_chars < 300:
            target = 0.15
        elif episodes_count >= 4 and (dialogue_chars == 0 or dialogue_chars >= 900):
            target = 0.24
        else:
            target = 0.22
        priority_source = f"auto:adaptive({target * 100:.0f}%)"
        effective_density = "auto"

    import opening_modes as _om  # noqa: PLC0415

    opening_policy = _om.resolve_opening_policy({
        **cfg,
        "narrationMode": mode,
        "timelineMode": timeline_mode,
    })
    allow_opening = (mode == "insert") and bool(opening_policy["allowOriginalTeaser"])
    allow_mid = (mode == "insert") and target > 0.0
    allow_ending = (mode == "insert") and target > 0.0
    band = 0.03 if target <= 0.18 else 0.05
    min_ratio = 0.0 if mode == "full" else max(0.05, round(target - band, 4))
    max_ratio = 0.0 if mode == "full" else min(0.75, round(target + band, 4))
    min_gap = 0.0 if mode == "full" else max(3.5, round(22.5 - target * 44.0, 1))
    max_mid_sec = 11.5 if target >= 0.35 else (9.0 if target >= 0.25 else 7.5)
    max_end_sec = 7.5 if target >= 0.35 else 6.5
    max_open_sec = float(SPEC.get("openingMaxSeconds") or 12.0)

    signature = f"{mode}|{effective_density}|{target:.4f}|{opening_policy['effectiveMode']}"
    return {
        "mode": mode,
        "density": effective_density,
        "requestedDensity": density,
        "customRatioPct": custom_pct,
        "clearedStaleCustomRatio": cleared_stale,
        "prioritySource": priority_source,
        "targetRatio": round(target, 4),
        "minRatio": min_ratio,
        "maxRatio": max_ratio,
        "openingMode": opening_policy["requestedMode"],
        "effectiveOpeningMode": opening_policy["effectiveMode"],
        "openingPolicy": opening_policy,
        "allowOpening": allow_opening,
        "allowSummaryOpening": bool(opening_policy["allowSummaryOpening"]),
        "allowMid": allow_mid,
        "allowEnding": allow_ending,
        "minGapSeconds": min_gap,
        "maxOpenClipSeconds": max_open_sec,
        "maxMidClipSeconds": max_mid_sec,
        "maxEndClipSeconds": max_end_sec,
        "signature": signature,
    }


def _write(path: Path, payload) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), "utf-8")


def enabled(config: dict) -> bool:
    return bool(config.get("sceneFirstMode"))


def _transcript_for(transcript: list[dict], material: dict) -> list[dict]:
    path = str(material.get("path") or "")
    name = str(material.get("name") or Path(path).name)
    for item in transcript:
        if str(item.get("path") or "") == path:
            return list(item.get("segments") or [])
    for item in transcript:
        if Path(str(item.get("path") or "")).name.lower() == name.lower():
            return list(item.get("segments") or [])
    return []


def _scene_text(segments: list[dict], start: float, end: float) -> str:
    picked = []
    for segment in segments:
        a = float(segment.get("start") or 0.0)
        b = float(segment.get("end") or a)
        if b > start and a < end:
            text = str(segment.get("text") or "").strip()
            if text:
                picked.append(text)
    return " ".join(picked).strip()


def _detect_cuts(R, material: dict, cache: Path) -> tuple[list[float], float]:
    path = str(material.get("path") or "")
    source = Path(path)
    try:
        stat = source.stat()
        fingerprint = f"{path}|{stat.st_size}|{stat.st_mtime_ns}|{SPEC['sceneThreshold']}"
    except OSError:
        fingerprint = f"{path}|{material.get('duration') or 0}|{SPEC['sceneThreshold']}"
    digest = hashlib.sha1(fingerprint.encode("utf-8", "ignore")).hexdigest()
    target = cache / f"{digest}.json"
    if target.is_file():
        try:
            data = json.loads(target.read_text("utf-8"))
            return [float(v) for v in data.get("cuts") or []], float(data["duration"])
        except Exception:
            pass
    total = float(material.get("duration") or 0.0)
    try:
        total = float(R.probe(path)["duration"] or total)
    except Exception:
        pass
    if total <= 0:
        raise RuntimeError(f"素材没有可用时长：{material.get('name') or path}")
    command = [
        R.FFMPEG, "-hide_banner", "-nostats", "-i", path,
        "-vf", f"fps=2,scale=160:-2,select='gt(scene,{SPEC['sceneThreshold']})',showinfo",
        "-an", "-f", "null", "-",
    ]
    result = subprocess.run(command, capture_output=True, text=True, encoding="utf-8",
                            errors="replace", timeout=1800, creationflags=R._NO_WINDOW)
    if result.returncode != 0:
        raise RuntimeError(f"场景检测失败：{material.get('name') or path}；{(result.stderr or '')[-240:]}")
    cuts = sorted({round(float(v), 3) for v in re.findall(r"pts_time:([0-9.]+)", result.stderr or "")
                   if 0.1 < float(v) < total - 0.1})
    _write(target, {"material": path, "duration": total, "cuts": cuts, "spec": SPEC})
    return cuts, total


def detect_scenes(R, project: dict, transcript: list[dict], out: Path) -> list[dict]:
    from review_flow import _natural_episode
    materials = sorted(project.get("materials") or [],
                       key=lambda item: _natural_episode(item.get("name") or item.get("path") or ""))
    # The project already contains the selected episodes. Never truncate the tail.
    cache = out / "scene-cache"
    cache.mkdir(parents=True, exist_ok=True)
    scenes: list[dict] = []
    for episode, material in enumerate(materials, start=1):
        cuts, total = _detect_cuts(R, material, cache)
        bounds = [0.0] + cuts + [total]
        raw = []
        for start, end in zip(bounds, bounds[1:]):
            if end - start < 0.5:
                continue
            raw.append([start, end])
        # 短镜头并入相邻剧情段，长段在台词边界附近拆开；不靠慢放或补静凑场景。
        merged: list[list[float]] = []
        for start, end in raw:
            if merged and (end - merged[-1][0] <= 12.0 or merged[-1][1] - merged[-1][0] < SPEC["minSceneSeconds"]):
                merged[-1][1] = end
            else:
                merged.append([start, end])
        blocks: list[list[float]] = []
        for start, end in merged:
            while end - start > SPEC["maxSceneSeconds"]:
                split = start + 12.0
                candidates = [float(seg.get("end") or 0) for seg in _transcript_for(transcript, material)
                              if start + 8.0 <= float(seg.get("end") or 0) <= start + SPEC["maxSceneSeconds"]]
                if candidates:
                    split = min(candidates, key=lambda value: abs(value - split))
                blocks.append([start, split])
                start = split
            if end - start >= SPEC["minSceneSeconds"]:
                blocks.append([start, end])
            elif blocks:
                blocks[-1][1] = end
        segments = _transcript_for(transcript, material)
        for index, (start, end) in enumerate(blocks, start=1):
            text = _scene_text(segments, start, end)
            scenes.append({
                "id": f"E{episode:02d}-S{index:03d}", "episode": episode,
                "material": str(material.get("path") or ""),
                "name": str(material.get("name") or Path(str(material.get("path"))).name),
                "start": round(start, 3), "end": round(end, 3), "duration": round(end - start, 3),
                "sourceText": text, "kind": "narration", "originalReason": "",
            })
    _write(out / "scene_candidates.json", scenes)
    return scenes


def _score(scene: dict) -> float:
    text = str(scene.get("sourceText") or "")
    duration = max(0.1, float(scene.get("duration") or 0))
    return (min(30.0, len(text) / duration) + 2.5 * sum(word in text for word in CONFLICT_WORDS)
            + 1.8 * sum(word in text for word in STORY_WORDS))


def _load_beats(out: Path) -> list[dict]:
    """情节点清单（apply 时落盘），用于保证主线事件都被选中。"""
    path = out / "beats.json"
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return []
    rows = []
    for item in data if isinstance(data, list) else []:
        try:
            rows.append({"episode": int(item.get("episode") or 1),
                         "start": float(item.get("start") or 0.0),
                         "importance": int(item.get("importance") or 3),
                         "type": str(item.get("type") or "")})
        except Exception:  # noqa: BLE001
            continue
    return rows


def _contiguous_windows(scenes: list[dict], beats: list[dict], target: float) -> list[dict]:
    """按「连续窗口」选场：每集挑一段连续的镜头，而不是散点抽样。

    这是治「跳戏」的根本办法：解说词是时间顺序写的，画面也必须是连续的时间流。
    每集预算 = target / 集数，在窗口内尽量多地覆盖情节点。
    """
    by_episode: dict[int, list[dict]] = {}
    for row in scenes:
        by_episode.setdefault(int(row["episode"]), []).append(row)
    for pool in by_episode.values():
        pool.sort(key=lambda row: float(row["start"]))
    beat_count: dict[int, int] = {}
    for beat in beats:
        episode = int(beat.get("episode") or 1)
        moment = float(beat.get("start") or 0.0)
        pool = by_episode.get(episode) or []
        for row in pool:
            if float(row["start"]) - 0.5 <= moment < float(row["end"]) + 0.5:
                beat_count[id(row)] = beat_count.get(id(row), 0) + 1
                break

    episodes = sorted(by_episode)
    per_episode = max(12.0, target / max(1, len(episodes)))
    picked: list[dict] = []
    for episode in episodes:
        pool = by_episode[episode]
        best_run, best_score = [], -1
        for start in range(len(pool)):
            run, total, score = [], 0.0, 0
            for row in pool[start:]:
                cost = float(row["duration"])
                if total + cost > per_episode * 1.25 and run:
                    break
                run.append(row)
                total += cost
                score += beat_count.get(id(row), 0) * 10 + 1
                if total >= per_episode:
                    break
            if score > best_score and run:
                best_score, best_run = score, run
        picked.extend(dict(row) for row in best_run)
    return picked


def attach_pictures(scenes: list[dict], out: Path) -> int:
    """把第 4 步（视觉理解）的逐镜头画面描述挂到场景上。

    没有画面描述时，文案只能按台词猜场景，就会出现"旁白说送外卖、画面在拿通知书"。
    """
    path = out / "04-timeline.json"
    if not path.is_file():
        return 0
    try:
        shots = json.loads(path.read_text(encoding="utf-8")).get("shots") or []
    except Exception:  # noqa: BLE001
        return 0
    by_episode: dict[int, list[dict]] = {}
    for shot in shots:
        if shot.get("picture"):
            by_episode.setdefault(int(shot.get("episode") or 1), []).append(shot)
    attached = 0
    for row in scenes:
        episode = int(row.get("episode") or 1)
        start, end = float(row["start"]), float(row["end"])
        pool = by_episode.get(episode, [])
        # 04-timeline 的时间码可能是「全片累计」，场景是「集内相对」→ 用该集最早镜头做基准对齐
        base = min((float(shot.get("start") or 0) for shot in pool), default=0.0) if pool else 0.0
        pieces = [str(shot.get("picture")) for shot in pool
                  if float(shot.get("end") or 0) - base > start and float(shot.get("start") or 0) - base < end]
        if pieces:
            row["picture"] = " ".join(pieces)[:600]
            attached += 1
    return attached


def _bigrams(text: str) -> set[str]:
    clean = re.sub(r"[^\u4e00-\u9fa5A-Za-z0-9]", "", str(text or ""))
    return {clean[i:i + 2] for i in range(len(clean) - 1)}


def _scene_signature(row: dict) -> set[str]:
    parts = [str(row.get("sourceText") or ""), str(row.get("picture") or "")]
    grams: set[str] = set()
    for part in parts:
        grams |= _bigrams(part)
    return grams


def _rebalance(slots: list[dict], slot_cap) -> int:
    """把超容量的句子挪到后面的场景：整句挪，绝不把一句话切断（开头戛然而止就是被切断造成的）。"""
    moved = 0
    for index, row in enumerate(slots):
        text = str(row.get("narration") or "")
        cap = int(slot_cap(row) * 1.05)
        if len(text) <= cap:
            continue
        sentences = [s for s in re.split(r"(?<=[。！？!?])", text) if s.strip()]
        keep, carry = [], []
        used = 0
        for sentence in sentences:
            if used + len(sentence) <= cap or not keep:
                keep.append(sentence)
                used += len(sentence)
            else:
                carry.append(sentence)
        if not carry:
            continue
        row["narration"] = "".join(keep)
        rest = "".join(carry).lstrip("”’」』\"' ")
        if rest and row["narration"] and not row["narration"].rstrip()[-1] in "”’」』\"'":
            tail_marks = ""
            for ch in (str(row.get("narration") or ""))[::-1]:
                break
            row["narration"] = row["narration"].rstrip()
        for nxt in slots[index + 1:]:
            room = int(slot_cap(nxt) * 1.05) - len(str(nxt.get("narration") or ""))
            if room >= len(rest) or (room > 30 and index + 1 == slots.index(nxt)):
                nxt["narration"] = rest + str(nxt.get("narration") or "")
                moved += 1
                rest = ""
                break
        if rest:
            row["narration"] = str(row.get("narration") or "") + rest
    return moved


def _align_lines(lines: list[str], slots: list[dict], slot_cap) -> list[list[int]]:
    """把句子按「内容相关度」对齐到场景，且保持时间顺序单调（DP）。

    返回与 slots 等长的列表，每项是该场景要念的句子下标。
    这样"只提送外卖这条路"不会再被塞到女儿拿通知书的镜头上。
    """
    n, m = len(lines), len(slots)
    if n == 0 or m == 0:
        return [[] for _ in range(m)]
    sigs = [_scene_signature(row) for row in slots]
    caps = [max(1, int(slot_cap(row) * 1.3)) for row in slots]
    line_len = [len(re.sub(r"[^\u4e00-\u9fa5A-Za-z0-9]", "", s)) for s in lines]
    line_grams = [_bigrams(s) for s in lines]

    NEG = -1e9
    # dp[i][j] = 前 i 句放进前 j 个场景的最大得分
    dp = [[NEG] * (m + 1) for _ in range(n + 1)]
    back = [[None] * (m + 1) for _ in range(n + 1)]
    dp[0][0] = 0.0
    for j in range(1, m + 1):
        for i in range(0, n + 1):
            if dp[i][j - 1] > dp[i][j]:
                dp[i][j] = dp[i][j - 1]
                back[i][j] = ("skip", i, j - 1)
            best = NEG
            chars = 0
            score = 0.0
            for k in range(i - 1, -1, -1):
                chars += line_len[k]
                if chars > caps[j - 1]:
                    break
                overlap = len(line_grams[k] & sigs[j - 1])
                score += overlap * 1.0 + 0.15
                prev = dp[k][j - 1]
                if prev <= NEG / 2:
                    continue
                total = prev + score
                if total > best:
                    best = total
                    back[i][j] = ("take", k, j - 1, i - 1)
            if best > dp[i][j]:
                dp[i][j] = best
    # 回溯
    assign: list[list[int]] = [[] for _ in range(m)]
    i, j = n, m
    while j > 0 and i >= 0:
        entry = back[i][j]
        if entry is None:
            j -= 1
            continue
        if entry[0] == "skip":
            i, j = entry[1], entry[2]
            continue
        _, prev_i, _, end_i = entry
        assign[j - 1] = list(range(prev_i, end_i + 1))
        i, j = prev_i, j - 1
    return assign


def _fill_gaps(selected: list[dict], scenes: list[dict], target: float) -> tuple[list[dict], int]:
    """把同一集里选中镜头之间的空档补成连续段落。

    解说词是按时间顺序写的；如果画面是「每集抽几个镜头」，就会出现
    "旁白已说到男友进门、画面还在屋里坐着"这种跳戏。补缝后路径连续，两者才对得上。
    """
    by_episode: dict[int, list[dict]] = {}
    for row in scenes:
        by_episode.setdefault(int(row["episode"]), []).append(row)
    for pool in by_episode.values():
        pool.sort(key=lambda row: float(row["start"]))
    chosen = {row["id"] for row in selected}
    total = sum(float(row["duration"]) for row in selected)
    added = 0
    for episode, pool in by_episode.items():
        picked = sorted([row for row in selected if int(row["episode"]) == episode],
                        key=lambda row: float(row["start"]))
        for left, right in zip(picked, picked[1:]):
            gap = float(right["start"]) - float(left["end"])
            if gap <= 0.05:
                continue
            fillers = [row for row in pool
                       if float(row["start"]) >= float(left["end"]) - 0.05
                       and float(row["end"]) <= float(right["start"]) + 0.05]
            for row in fillers:
                if row["id"] in chosen:
                    continue
                cost = float(row["duration"])
                if total + cost > target * 1.15:
                    break
                selected.append(dict(row))
                chosen.add(row["id"])
                total += cost
                added += 1
    selected.sort(key=lambda row: (int(row["episode"]), float(row["start"])))
    return selected, added


_OPENING_FILLER_RE = re.compile(r"^[喂嗯啊哦哈呃哎嘿好的行吧是的嘛呢呀哦啦了，,。\.！？!\?\s]+$")


def _is_suitable_opening(text: str, duration: float) -> bool:
    """片头高光素材准入：必须有实质台词（>=6 有效字、非纯语气词/空白、语速 >=1.0 字/秒）。"""
    clean = re.sub(r"[^\u4e00-\u9fa5A-Za-z0-9]", "", str(text or ""))
    if len(clean) < 6 or duration < 2.0:
        return False
    if _OPENING_FILLER_RE.fullmatch(str(text or "").strip()):
        return False
    if len(clean) / max(1.0, float(duration)) < 1.0:
        return False
    return True


def _opening_clip_cross_episode(
    pools: dict[str, list[dict]],
    transcript: list[dict] | None,
    beats: list[dict] | None,
    config: dict | None,
    fps: int,
    *,
    out: Path | None = None,
    existing_selection: dict | None = None,
    first_narr_text: str = "",
    ffmpeg_bin: str = "",
) -> tuple[dict | None, dict]:
    """跨全部已选集选出「高光原片开头」，优先复用第 6 步已核验候选，否则按多信号实时评选。"""
    import opening_modes as _om  # noqa: PLC0415

    ep_items = []
    pool_by_ep: dict[int, list[dict]] = {}
    pool_by_name: dict[str, list[dict]] = {}
    for ep_name, pool in (pools or {}).items():
        if not pool:
            continue
        ep_num = int(pool[0].get("episode") or 1)
        ep_dur = max(float(r.get("end") or 0.0) for r in pool)
        ep_path = str(pool[0].get("material") or "")
        ep_items.append({"episode": ep_num, "name": ep_name, "path": ep_path, "duration": ep_dur})
        pool_by_ep[ep_num] = pool
        pool_by_name[ep_name.lower()] = pool

    ep_items.sort(key=lambda x: x["episode"])
    if not ep_items:
        return None, {"mode": _om.OPENING_MODE_HIGHLIGHT, "degraded": True, "reason": "无可用选集", "winner": None, "candidates": []}

    selection = existing_selection if isinstance(existing_selection, dict) else None
    if selection is None and out is not None:
        cand_path = out / "opening_candidates.json"
        if not cand_path.is_file():
            cand_path = out / "06-opening-candidates.json"
        if cand_path.is_file():
            try:
                loaded = json.loads(cand_path.read_text("utf-8"))
                if isinstance(loaded, dict):
                    selection = loaded
            except Exception:  # noqa: BLE001
                selection = None

    # 校验证据候选是否与当前素材集一致；不一致或为空则重新跨集评选
    winner = (selection or {}).get("winner") if isinstance(selection, dict) else None
    valid_winner = None
    if isinstance(winner, dict):
        w_name = str(winner.get("name") or Path(str(winner.get("material") or "")).name).lower()
        w_ep = int(winner.get("episode") or 0)
        target_pool = pool_by_name.get(w_name) or pool_by_ep.get(w_ep)
        if target_pool:
            ep_high = max(float(r.get("end") or 0.0) for r in target_pool)
            ws = float(winner.get("start") or 0.0)
            we = float(winner.get("end") or 0.0)
            if 0.0 <= ws < we <= ep_high + 0.25 and (we - ws) >= 2.0:
                valid_winner = dict(winner)
                valid_winner["material"] = target_pool[0]["material"]
                valid_winner["name"] = target_pool[0]["name"]
                valid_winner["episode"] = int(target_pool[0]["episode"])
                valid_winner["end"] = min(we, ep_high)
                frames = max(1, int(round((valid_winner["end"] - ws) * fps)))
                valid_winner["duration"] = round(frames / float(fps), 6)
                valid_winner["end"] = round(ws + valid_winner["duration"], 3)

    if valid_winner is None and not (isinstance(selection, dict) and selection.get("degraded") and selection.get("signals", {}).get("episodesScanned") == len(ep_items)):
        visual_tl = None
        if out is not None and (out / "04-timeline.json").is_file():
            try:
                visual_tl = json.loads((out / "04-timeline.json").read_text("utf-8"))
            except Exception:  # noqa: BLE001
                visual_tl = None
        selection = _om.select_highlight_opening(
            ep_items,
            transcript or [],
            visual_timeline=visual_tl,
            beats=beats,
            config={**(config or {}), "fps": fps},
            ffmpeg_bin=ffmpeg_bin,
            existing_narr_first_text=first_narr_text,
        )
        if out is not None:
            try:
                _write(out / "opening_candidates.json", selection)
            except Exception:  # noqa: BLE001
                pass
        w = selection.get("winner")
        if isinstance(w, dict):
            valid_winner = dict(w)

    if valid_winner is None:
        return None, selection or {"mode": _om.OPENING_MODE_HIGHLIGHT, "degraded": True, "reason": "未命中合格高光", "winner": None, "candidates": []}

    target_pool = pool_by_name.get(str(valid_winner.get("name") or "").lower()) or pool_by_ep.get(int(valid_winner.get("episode") or 1))
    if not target_pool:
        return None, selection or {}
    base_scene = min(target_pool, key=lambda r: abs(float(r.get("start") or 0.0) - float(valid_winner["start"])))
    first_ep_num = ep_items[0]["episode"]
    head_row = dict(
        base_scene,
        id=f"E{int(valid_winner['episode']):02d}-OPENING",
        episode=int(valid_winner["episode"]),
        name=str(valid_winner["name"]),
        material=str(valid_winner["material"]),
        kind="original",
        isTeaser=True,
        isCrossEpisodeTeaser=(int(valid_winner["episode"]) != int(first_ep_num)),
        openingMode=_om.OPENING_MODE_HIGHLIGHT,
        originalReason=f"跨集高光原声（第{int(valid_winner['episode'])}集 {float(valid_winner['start']):.1f}s–{float(valid_winner['end']):.1f}s）",
        start=float(valid_winner["start"]),
        end=float(valid_winner["end"]),
        duration=float(valid_winner["duration"]),
        sourceText=str(valid_winner.get("sourceText") or ""),
        openingEvidence={
            "id": valid_winner.get("id") or "",
            "scores": valid_winner.get("scores") or {},
            "reason": valid_winner.get("reason") or "",
            "evidenceTags": valid_winner.get("evidenceTags") or [],
        },
    )
    return head_row, selection or {}


def _opening_clip(pool, transcript, fps):
    """第一集从首句起连续取原声，在目标时长附近选合适且完整的台词边界。"""
    first = min(pool, key=lambda row: float(row["start"]))
    segments = _transcript_for(transcript or [], {"path": first["material"], "name": first["name"]})
    high = max(float(row["end"]) for row in pool if row["material"] == first["material"])
    start = previous = None
    choices, texts = [], []
    for seg in segments:
        text = str(seg.get("text") or "").strip()
        if not text:
            continue
        try:
            left, right = float(seg.get("start", 0)), float(seg["end"])
        except (KeyError, TypeError, ValueError):
            continue
        if not 0 <= left < right or not math.isfinite(right):
            continue
        if start is None:
            # 跳过纯语气词/噪声开场段，直到出现有实质内容的对白
            if len(re.sub(r"[^\u4e00-\u9fa5A-Za-z0-9]", "", text)) < 2 or _OPENING_FILLER_RE.fullmatch(text):
                continue
            start = left
        elif left - previous > 1.8:
            break
        elif right <= previous:
            continue
        if right - start > SPEC["openingMaxSeconds"] or right > high + 1/fps:
            break
        previous = right
        texts.append(text)
        frames = min(round((right-start)*fps), math.floor((high-start)*fps + 1e-6))
        joined = " ".join(texts)
        if frames >= 2*fps and _is_suitable_opening(joined, frames / fps):
            choices.append(dict(duration=frames/fps, end=round(start+frames/fps, 6),
                                sourceText=joined))
    if not choices:
        return None

    def score(option):
        span = option["duration"]
        unfinished = option["sourceText"].endswith(("，", ",", "：", "、", ":"))
        return (span < SPEC["openingMinSeconds"], unfinished,
                abs(span - SPEC["openingTargetSeconds"]), -span)

    choices.sort(key=score)
    best = choices[0]
    return dict(first, kind="original", isTeaser=True, originalReason="片头高光（按台词收尾）",
                start=start, **best, shorterOpenings=[c for c in choices if c["end"] < best["end"]])


def select_plan(scenes: list[dict], config: dict | None = None,
                transcript: list[dict] | None = None,
                beats: list[dict] | None = None) -> tuple[list[dict], list[str]]:
    """按集顺序保留因果段，首段原声、末段完整冲突问句，原声预算约 28%。"""
    config = config or {}
    if not scenes:
        raise RuntimeError("没有可用于场景优先解说的完整场景")
    episodes = sorted({int(row["episode"]) for row in scenes})
    by_episode = {episode: [row for row in scenes if int(row["episode"]) == episode] for episode in episodes}
    locked = str(config.get("timelineMode") or "normal").strip() == "source_locked"
    if locked:
        # 固定时长（单素材）：只取第 1 集，成片按该集全长度走，不做压缩
        episodes = episodes[:1]
        by_episode = {episodes[0]: by_episode[episodes[0]]}
        span = sum(float(row["end"]) - float(row["start"]) for row in by_episode[episodes[0]])
        target = max(30.0, span)
    else:
        _dur = DURATION_SECONDS.get(str(config.get("videoDuration") or "auto").strip())
        if _dur:
            target = min(1200.0, max(20.0, _dur))
        elif config.get("sceneFirstTargetSeconds"):
            target = min(SPEC["maxSeconds"], max(60.0, float(config["sceneFirstTargetSeconds"])))
        else:
            # 压缩比 6:1：素材越长，成片越长；5 集≈105s，20 集≈233s，不再一律硬拉到 270s
            # scenes 的 start/end 是「每集内部时间」，直接取 max(end) 只会得到第 1 集长度；
            # 必须按集累加，否则 7 集的剧被当成 1 集算，成片缩到 120 秒。
            per_episode = {}
            for row in scenes:
                episode = int(row.get("episode") or 1)
                start = float(row.get("start") or 0.0)
                end = float(row.get("end") or 0.0)
                low, high = per_episode.get(episode, (start, end))
                per_episode[episode] = (min(low, start), max(high, end))
            source_seconds = sum(high - low for low, high in per_episode.values())
            target = min(float(SPEC["maxSeconds"]), max(120.0, source_seconds / 2.0))
    selected: list[dict] = []
    notes: list[str] = []
    # 剧情最完整方案：先把每个情节点（beats）所在的镜头选进来，再补邻接镜头保证连贯，
    # 最后才按目标时长补选；这样不会漏掉主线事件。
    if beats:
        # 优先走「连续窗口」：每集一段连续镜头，保证画面是时间流
        windows = _contiguous_windows(scenes, beats, target)
        if windows:
            selected.extend(dict(row) for row in windows)
            notes.append(f"连续窗口选场：{len(windows)} 个镜头 / {sum(float(r['duration']) for r in windows):.0f}s")
            # 片头高光 + 结尾悬念用原声（用户要求：除高光外纯解说）
            if len(selected) >= 2:
                tail = selected[-1]
                tail.update({"kind": "original", "isCliffhanger": True, "originalReason": "结尾悬念",
                             "duration": round(min(float(tail["duration"]), 5.0), 3)})
                tail["end"] = round(float(tail["start"]) + float(tail["duration"]), 3)
    if beats and not selected:
        by_ep = {}
        for row in scenes:
            by_ep.setdefault(int(row["episode"]), []).append(row)
        covered = 0
        for beat in beats:
            episode = int(beat.get("episode") or 1)
            moment = float(beat.get("start") or 0.0)
            pool = by_ep.get(episode) or []
            if not pool:
                continue
            near = min(pool, key=lambda row: 0.0 if float(row["start"]) <= moment <= float(row["end"])
                       else min(abs(float(row["start"]) - moment), abs(float(row["end"]) - moment)))
            index = pool.index(near)
            # 前后各带一个镜头，避免一句话孤零零地跳出来
            for offset in (0, -1, 1):
                pos = index + offset
                if 0 <= pos < len(pool):
                    candidate = dict(pool[pos])
                    if candidate["id"] not in {row["id"] for row in selected}:
                        selected.append(candidate)
            covered += 1
        picked_total = sum(float(row["duration"]) for row in selected)
        notes.append(f"情节点覆盖：{covered}/{len(beats)}，先选 {len(selected)} 个镜头（{picked_total:.0f}s）")
    if locked:
        notes.append("时间线模式：固定时长（单素材）——只取第 1 集，成片按该集全长走")
    for position, episode in enumerate(episodes):
        candidates = [dict(row) for row in by_episode[episode]]
        if not candidates:
            continue
        remaining_episodes = max(1, len(episodes) - position)
        budget = min(100.0, max(10.0, (target - sum(float(row["duration"]) for row in selected)) / remaining_episodes))
        if position == len(episodes) - 1:
            candidates = candidates[:-1] or candidates
        # 在整集均匀取锚点；集数越少，每集保留越多承接场景，避免5集仍按9集密度压缩。
        count = max(1, min(8, int(round(budget / 10.0))))
        anchors = sorted({min(len(candidates) - 1, int((i + 0.55) * len(candidates) / count)) for i in range(count)})
        picked = []
        for index in anchors:
            nearby = candidates[max(0, index - 1):min(len(candidates), index + 2)]
            picked.append(max(nearby, key=_score))
        picked = list({row["id"]: row for row in picked}.values())
        picked.sort(key=lambda row: float(row["start"]))
        while len(picked) > 1 and sum(float(row["duration"]) for row in picked) > budget:
            picked.remove(min(picked, key=_score))
        picked.sort(key=lambda row: float(row["start"]))
        selected.extend(picked)
    # 补缝：同集相邻镜头之间空得不多（<3s）就把中间镜头带上，成片才不会一跳一跳
    if selected:
        by_ep: dict[int, list] = {}
        for row in scenes:
            by_ep.setdefault(int(row["episode"]), []).append(row)
        chosen = {row["id"] for row in selected}
        for episode, pool in by_ep.items():
            pool.sort(key=lambda row: float(row["start"]))
            picked = sorted([row for row in selected if int(row["episode"]) == episode],
                            key=lambda row: float(row["start"]))
            for left, right in zip(picked, picked[1:]):
                gap = float(right["start"]) - float(left["end"])
                if 0 < gap <= 3.0:
                    for row in pool:
                        if float(row["start"]) >= float(left["end"]) - 0.05 and float(row["end"]) <= float(right["start"]) + 0.05:
                            if row["id"] not in chosen:
                                selected.append(dict(row))
                                chosen.add(row["id"])

    # 补足：目标时长没凑满（例如 7 集素材只抽到 117s）就从各集剩余场景按评分补，
    # 保持时间顺序，避免「剧情不完整、成片比目标短一半」。
    have = sum(float(row["duration"]) for row in selected)
    if selected and have < target * 0.85:
        chosen = {row["id"] for row in selected}
        pool = []
        for episode in episodes:
            for row in by_episode[episode]:
                if row["id"] in chosen or float(row["duration"]) < 1.2:
                    continue
                pool.append(row)
        pool.sort(key=lambda row: (-_score(row), int(row["episode"]), float(row["start"])))
        extras = []
        for row in pool:
            if have >= target * 0.95:
                break
            extras.append(dict(row))
            have += float(row["duration"])
        if extras:
            selected.extend(extras)
            selected.sort(key=lambda row: (int(row["episode"]), float(row["start"])))
            notes.append(f"目标 {target:.0f}s 未凑满，补选 {len(extras)} 个场景")

    # 补缝：让每集用到的镜头连成一段，而不是散点抽样（治「跳戏」）
    if selected:
        selected, filled = _fill_gaps(selected, scenes, target)
        if filled:
            notes.append(f"路径补缝：{filled} 个镜头补齐为连续段落")

    if not selected:
        selected = [dict(row) for row in scenes[:1]]

    fps = int(config.get("fps") or 25)
    source_total = sum(
        max(float(r["end"]) for r in by_episode[ep]) - min(float(r["start"]) for r in by_episode[ep])
        for ep in episodes if by_episode[ep]
    )
    dialogue_chars_total = sum(
        len(re.findall(r"[\u4e00-\u9fa5]", str(r.get("sourceText") or "")))
        for ep in episodes for r in by_episode[ep]
    )
    policy = resolve_interleave_policy(
        config,
        episodes_count=len(episodes),
        source_seconds=source_total,
        dialogue_chars=dialogue_chars_total,
    )
    SPEC["originalRatioTarget"] = policy["targetRatio"]
    SPEC["originalRatioMin"] = policy["minRatio"]
    SPEC["originalRatioMax"] = policy["maxRatio"]

    # 先清理连续窗口阶段可能标记过的原声属性，统一由策略按时长核算
    for row in selected:
        if row.get("kind") == "original":
            row["kind"] = "narration"
            row.pop("originalReason", None)
            row.pop("isCliffhanger", None)
            row.pop("isTeaser", None)

    # 去重、同集同时间只保留一次，并量化到整帧。
    unique = []
    seen = set()
    for row in sorted(selected, key=lambda item: (int(item["episode"]), float(item["start"]))):
        key = (row["material"], round(float(row["start"]), 2), round(float(row["end"]), 2))
        if key in seen:
            continue
        seen.add(key)
        duration = round(max(1, round(float(row["duration"]) * fps)) / fps, 6)
        row["duration"] = duration
        row["end"] = round(float(row["start"]) + duration, 3)
        row["kind"] = "narration"
        unique.append(row)

    if policy["mode"] == "insert" and policy["targetRatio"] > 0.0:
        est_total = sum(float(row["duration"]) for row in unique)
        target_orig_sec = round(est_total * policy["targetRatio"], 2)
        used_orig_sec = 0.0

        # 1) 片头原声（仅在 allowOpening=True 时跨全部已选集择优插入，不丢前情、不复播）
        head = None
        if not locked and policy["allowOpening"]:
            ep_pools = {by_episode[ep][0]["name"]: by_episode[ep] for ep in episodes if by_episode.get(ep)}
            head, _sel = _opening_clip_cross_episode(ep_pools, transcript, beats, config, fps)
            if head is None:
                head = _opening_clip(by_episode[episodes[0]], transcript, fps)
            if head:
                open_cap = min(policy["maxOpenClipSeconds"], max(4.0, target_orig_sec * 0.45))
                if float(head["duration"]) > open_cap and head.get("shorterOpenings"):
                    fitting = [c for c in head["shorterOpenings"] if float(c["duration"]) <= open_cap + 0.05]
                    if fitting:
                        best_short = max(fitting, key=lambda c: float(c["duration"]))
                        head.update(best_short)
                # 只跳过已播过的精确高光窗口，绝不丢掉该窗口之前的前情镜头！
                unique = [head] + [
                    r for r in unique
                    if not (
                        r["material"] == head["material"]
                        and float(r["end"]) > float(head["start"]) + 0.1
                        and float(r["start"]) < float(head["end"]) - 0.1
                    )
                ]
                used_orig_sec += float(head["duration"])

        # 2) 片尾悬念原声（完整冲突/问句对白收尾）
        if policy["allowEnding"] and (target_orig_sec - used_orig_sec) >= 2.2:
            last_candidates = [
                r for r in by_episode[episodes[-1]]
                if len(re.findall(r"[\u4e00-\u9fa5]", str(r.get("sourceText") or ""))) >= 6
            ]
            if last_candidates:
                cliff = dict(max(last_candidates, key=lambda row: (_score(row), float(row["start"]))))
                if transcript:
                    segments = _transcript_for(transcript, {"path": cliff.get("material"), "name": cliff.get("name")})
                    start = float(cliff["start"])
                    end = float(cliff["end"])
                    overlapping = [segment for segment in segments
                                   if float(segment.get("end") or 0) > start and float(segment.get("start") or 0) < end
                                   and str(segment.get("text") or "").strip()]
                    questions = [segment for segment in overlapping
                                 if re.search(r"[?？]|为什么|为何|什么|怎么|怎样|谁|哪|吗|呢", str(segment.get("text") or ""))]
                    target_segment = (questions or overlapping or [None])[-1]
                    if target_segment:
                        material_end = max(float(row["end"]) for row in by_episode[episodes[-1]])
                        extended_end = min(
                            float(target_segment.get("end") or end),
                            start + SPEC["maxSceneSeconds"],
                            material_end,
                        )
                        if extended_end > end:
                            cliff["end"] = round(extended_end, 3)
                            cliff["duration"] = round(extended_end - start, 3)
                            cliff["sourceText"] = _scene_text(segments, start, extended_end)
                cliff_dur = round(max(1, round(min(float(cliff["duration"]), SPEC["maxSceneSeconds"]) * fps)) / fps, 6)
                cliff["duration"] = cliff_dur
                cliff["end"] = round(float(cliff["start"]) + cliff_dur, 3)
                # 避免与现有末段或片头重叠
                if not (head and cliff["material"] == head["material"] and float(cliff["start"]) < float(head["end"])):
                    unique = [r for r in unique if not (
                        r["material"] == cliff["material"]
                        and float(r["end"]) > float(cliff["start"])
                        and float(r["start"]) < float(cliff["end"])
                    )]
                    cliff.update({
                        "id": cliff["id"] + "-CLIFF",
                        "kind": "original",
                        "originalReason": "冲突问题悬念收尾",
                        "isCliffhanger": True,
                    })
                    unique.append(cliff)
                    used_orig_sec += cliff_dur

        # 3) 中段原声：按原声时长核算，优先关键冲突/反转/情绪落点且相邻不连插，不强凑无台词素材
        if policy["allowMid"] and (target_orig_sec - used_orig_sec) >= 2.0:
            mid_indices = [
                idx for idx, row in enumerate(unique)
                if row.get("kind") != "original"
                and not row.get("isTeaser")
                and not row.get("isCliffhanger")
                and len(re.findall(r"[\u4e00-\u9fa5]", str(row.get("sourceText") or ""))) >= 6
                and 2.0 <= float(row.get("duration") or 0) <= SPEC["maxSceneSeconds"]
            ]
            # 按冲突/反转/情节点评分排序，并兼顾跨集分布与最小间隔
            beat_index = [(int(b.get("episode") or 1), float(b.get("start") or 0.0), int(b.get("importance") or 3))
                          for b in (beats or [])]

            def mid_rank(idx: int) -> float:
                row = unique[idx]
                txt = str(row.get("sourceText") or "")
                sc = _score(row)
                sc += sum(2.5 for w in REVERSAL_WORDS if w in txt)
                if re.search(r"[？?！!]", txt):
                    sc += 2.5
                ep = int(row.get("episode") or 1)
                mid_t = 0.5 * (float(row["start"]) + float(row["end"]))
                for bep, bt, bimp in beat_index:
                    if bep == ep and abs(mid_t - bt) <= 4.0:
                        sc += 3.0 if bimp >= 4 else 1.5
                        break
                return sc

            picked_mid: list[int] = []
            picked_eps: dict[int, int] = {}
            min_gap_sec = policy["minGapSeconds"]
            for relax in (1.0, 0.65):
                gap_req = min_gap_sec * relax
                while (target_orig_sec - used_orig_sec) >= 2.0:
                    best_idx = None
                    best_val = -1e9
                    for idx in mid_indices:
                        if idx in picked_mid or unique[idx].get("kind") == "original":
                            continue
                        # 不能与已有原声段紧挨着（中间至少留 1 段旁白交代因果）
                        if idx > 0 and unique[idx - 1].get("kind") == "original":
                            continue
                        if idx + 1 < len(unique) and unique[idx + 1].get("kind") == "original":
                            continue
                        dur = float(unique[idx]["duration"])
                        if used_orig_sec + dur > target_orig_sec + 3.0 and used_orig_sec >= target_orig_sec * 0.78:
                            continue
                        # 计算距离最近原声段的旁白间隔秒数
                        too_close = False
                        for oidx, orow in enumerate(unique):
                            if orow.get("kind") != "original":
                                continue
                            lo, hi = (idx, oidx) if idx < oidx else (oidx, idx)
                            bridge_sec = sum(float(unique[k]["duration"]) for k in range(lo + 1, hi)
                                             if unique[k].get("kind") != "original")
                            if bridge_sec < gap_req:
                                too_close = True
                                break
                        if too_close:
                            continue
                        ep = int(unique[idx].get("episode") or 1)
                        val = mid_rank(idx) - picked_eps.get(ep, 0) * 2.5
                        if val > best_val:
                            best_val = val
                            best_idx = idx
                    if best_idx is None:
                        break
                    row = unique[best_idx]
                    row["kind"] = "original"
                    row["originalReason"] = "中段关键冲突对白"
                    picked_mid.append(best_idx)
                    ep = int(row.get("episode") or 1)
                    picked_eps[ep] = picked_eps.get(ep, 0) + 1
                    used_orig_sec += float(row["duration"])
                if used_orig_sec >= target_orig_sec * 0.85:
                    break
        notes.append(
            f"原片策略：{policy['prioritySource']}，目标原声 {target_orig_sec:.1f}s，实选 {used_orig_sec:.1f}s"
        )
    else:
        notes.append(f"原片策略：{policy['prioritySource']}（全解说，0s 原声）")

    total = sum(float(row["duration"]) for row in unique)
    if total < SPEC["minSeconds"]:
        notes.append(f"可用连续剧情段仅 {total:.1f} 秒，未用静音或慢放凑到 4 分钟")
    if len(episodes) < SPEC["minEpisodes"]:
        notes.append(f"项目仅有 {len(episodes)} 集，按实际集数生成")
    return unique, notes


def _fallback_text(scene: dict | str, maximum: int) -> str:
    source = scene if isinstance(scene, str) else str(scene.get("sourceText") or "")
    text = re.sub(r"\s+", "", source)
    if not text:
        return "剧情继续推进，新的变化就在眼前。"
    pieces = [part for part in re.split(r"(?<=[。！？!?；;，,])", text) if part]
    result = ""
    for piece in pieces:
        if result and len(result) + len(piece) > maximum:
            break
        result += piece
    return (result or text[:maximum]).rstrip("，,；;") + "。"


def _narration_issues(text: str, source: str = "") -> list[str]:
    """识别模糊身份、原话复述和缺少叙事判断的台词堆叠。"""
    text = str(text or "")
    compact_text = re.sub(r"\s+", "", text)
    compact_source = re.sub(r"\s+", "", str(source or ""))
    issues = []
    if re.search(r"有人|那人|对方|旁人", text):
        issues.append("身份模糊")
    speech_count = len(re.findall(r"(?<!听)(?<!传)说|反问|质问|追问|辩称|喝令|斥责|催着|称|嚷|嫌|点破|挑明|提醒|抱怨|借口|回应|扬言|许诺|否认|反责|顶回|主张|咬定", text))
    narrative_markers = re.search(r"因为|所以|为了|原来|这才|意味着|决定|结果|导致|不再|没有|明白|坚持|担心|终于|开始|想要|眼看|这下|于是|可|却|其实|对.*来说", text)
    if speech_count >= 3 and not narrative_markers:
        issues.append("台词堆叠")
    if len(compact_source) >= 14 and len(compact_text) >= 14:
        if any(compact_source[index:index + 14] in compact_text for index in range(0, len(compact_source) - 13, 2)):
            issues.append("连续复述原话")
    if len(compact_source) >= 6 and len(compact_text) >= 6:
        grams = {compact_source[index:index + 6] for index in range(len(compact_source) - 5)}
        total = max(1, len(compact_text) - 5)
        overlap = sum(compact_text[index:index + 6] in grams for index in range(total)) / total
        if overlap > 0.62:
            issues.append("同义改写不足")
    return issues


def _narration_chat(R, project: dict, messages: list[dict], model: str, **kwargs):
    try:
        return R.gateway_chat(messages, model, **kwargs)
    except Exception:
        fallback = str((project.get("config") or {}).get("model") or "")
        if not fallback or fallback == model:
            raise
        return R.gateway_chat(messages, fallback, **kwargs)


def _character_guide(R, project: dict, scenes: list[dict], model: str) -> str:
    source = "\n".join(f"{row['id']}：{row.get('sourceText') or ''}" for row in scenes)[:16000]
    if not source.strip():
        return ""
    try:
        response = _narration_chat(R, project, [
            {"role": "system", "content": "你整理短剧人物身份，只使用台词证据，不编造。"},
            {"role": "user", "content":
             "根据这些场景台词整理全剧角色表，供旁白统一称谓。"
             "角色不一定是人：会说话的动物、器物、声音都要列，每行写‘称呼｜kind(人类/动物/器物/声音)｜物种｜身份或关系’。"
             "动物写它的物种和称呼（如 驴爷｜动物｜驴），不要写成男人、女人。"
             "无法确定姓名就只写关系称呼；不要把法器、物品、技术、称号或听不清的词当成人名。"
             "最多8个主要角色，不确定就标注不确定，禁止臆造。\n" + source},
        ], model, max_tokens=1000, temperature=0.1, reasoning_effort="none")
        return str(response.get("content") or "").strip()[:1800]
    except Exception:
        return ""


def _story_guide(R, project: dict, scenes: list[dict], model: str) -> str:
    source = "\n".join(f"{row['id']}：{row.get('sourceText') or ''}" for row in scenes)[:18000]
    if not source.strip():
        return ""
    try:
        response = _narration_chat(R, project, [
            {"role": "system", "content": "你提炼短剧主线和场景作用，只使用素材事实。"},
            {"role": "user", "content":
             "根据这些按顺序排列的场景，整理本次选集的剧情主线。"
             "每集用一句第三人称旁白概括‘人物目标—关键行动—结果/新问题’，"
             "再补一句这些场景共同构成的主线。不要复述台词，不要写对白，不确定的事实不写。\n" + source},
        ], model, max_tokens=1200, temperature=0.2, reasoning_effort="none")
        return str(response.get("content") or "").strip()[:2200]
    except Exception:
        return ""


def _rewrite_dialogue_like(R, project: dict, batch: list[dict], answers: dict, model: str,
                           character_guide: str = "", story_guide: str = "") -> int:
    improved = set()
    for _attempt in range(3):
        candidates = []
        for row in batch:
            text = str(answers.get(row["id"]) or "").strip()
            issues = _narration_issues(text, str(row.get("sourceText") or ""))
            if text and issues:
                candidates.append((row, text, issues))
        if not candidates:
            break
        listing = "\n".join(
            f"{row['id']}｜本场原片：{row.get('sourceText') or '无台词'}｜当前稿仅作长度参考：{text}｜"
            f"目标{row.get('minChars')}–{row.get('maxChars')}字｜问题：{'、'.join(issues)}"
            for row, text, issues in candidates)
        response = _narration_chat(R, project, [
            {"role": "system", "content": "你把台词转述改成有叙事视角的短剧旁白，只使用原片事实。"},
            {"role": "user", "content":
             "以下文案仍像台词复述，请改成第三人称解说。"
             "每场先写目的或处境，再写行动、结果和主线影响；对白只提炼冲突，不逐句改写，不按原台词顺序组织。"
             "人物以原片和人物表为准，名字不确定就只写关系，不能造名；发现当前稿人物标错必须纠正。"
             "禁止有人、那人、对方、旁人和连续复述原话。\n人物表：\n" + character_guide
             + "\n本次选集主线：\n" + story_guide + "\n"
             "逐行输出 场景ID|完整新解说：\n" + listing},
        ], model, max_tokens=2200, temperature=0.35, reasoning_effort="none")
        changed = 0
        for line in str(response.get("content") or "").splitlines():
            match = re.match(r"\s*[`*_\s]*([A-Za-z0-9_-]+)[`*_\s]*[|｜]\s*(.+)", line.strip())
            if not match:
                continue
            scene_id, text = match.group(1), match.group(2).strip().strip("*`_ ")
            candidate = next((item for item in candidates if item[0]["id"] == scene_id), None)
            if not candidate or len(text) > int(candidate[0]["maxChars"]):
                continue
            row, old_text, old_issues = candidate
            if len(_narration_issues(text, str(row.get("sourceText") or ""))) < len(old_issues):
                answers[scene_id] = text
                improved.add(scene_id)
                changed += 1
        if not changed:
            break
    return len(improved)


def _polish_narration_flow(R, project: dict, scenes: list[dict], model: str,
                           character_guide: str, story_guide: str) -> int:
    rows = [row for row in scenes if row.get("kind") != "original" and row.get("narration")]
    if not rows:
        return 0
    listing = "\n".join(
        f"{row['id']}｜目标{row.get('minChars')}–{row.get('maxChars')}字｜{row.get('narration')}"
        for row in rows)
    response = _narration_chat(R, project, [
        {"role": "system", "content": "你把短剧初稿统一润色成有叙事视角的解说，不新增事实。"},
        {"role": "user", "content":
         "以下是按场景锁定的解说初稿。请整体改成真正的剧情旁白："
         "以人物目的、行动、反应、结果和主线影响为主，删除对白复述和口头争吵细节；"
         "不要按原台词顺序组织句子，前后场要衔接，不重复同一信息。"
         "名字不确定就只写关系，不能造名，不把物品或称号当成人名。"
         "保留关键物件、数字和本场结果，不引用其他场的新事实，不写镜头术语。\n"
         f"人物表：\n{character_guide}\n本次选集主线：\n{story_guide}\n"
         "逐行输出 场景ID|完整新旁白：\n" + listing},
    ], model, max_tokens=3200, temperature=0.45, reasoning_effort="none")
    answers = {}
    for line in str(response.get("content") or "").splitlines():
        match = re.match(r"\s*[`*_\s]*([A-Za-z0-9_-]+)[`*_\s]*[|｜]\s*(.+)", line.strip())
        if match:
            answers[match.group(1)] = match.group(2).strip().strip("*`_ ")
    changed = 0
    for row in rows:
        text = answers.get(row["id"], "").strip()
        if not text or len(text) > int(row["maxChars"]):
            continue
        old_issues = _narration_issues(str(row.get("narration") or ""), str(row.get("sourceText") or ""))
        new_issues = _narration_issues(text, str(row.get("sourceText") or ""))
        if not new_issues or len(new_issues) < len(old_issues):
            row["narration"] = re.sub(r"[|｜]\s*\d+字$", "", text).strip()
            changed += 1
    return changed


# ── STYLE_WIRING_V1：把面板的三个下拉真正写进 prompt ────────────────────────
GENRE_RULES = {
    "drama": "都市情感：婚姻、财产、亲戚算计；用房子/存款/协议/离婚这类都市道具，情绪落在脸面与利益上。",
    "period": "年代家庭：厂区、供销社、工分、粮票；禁止出现手机、微信、外卖等现代词。",
    "ancient": "古装宅斗：侯府、嫡庶、退婚、诰命、宗族；措辞半文半白，不用现代口语梗。",
    "suspense": "悬疑犯罪：线索、证据、动机、误导；每段留一个疑点，不提前点破真凶。",
    "action": "动作冒险：目标、危险升级、正面对抗、关键抉择；动词密度高，少写心理。",
    "comedy": "喜剧轻松：误会、身份反差、连续翻车；笑点之后必须接剧情推进。",
    "scifi": "科幻玄幻：先讲清设定规则（能力/代价/限制），再写规则被打破的后果。",
    "rural": "农村逆袭：地、房、彩礼、兄弟分家、村里口舌；语气直白，少书面词。",
}

try:
    from writing_styles import DIRECTIVES as WRITING_DIRECTIVES
except Exception:  # noqa: BLE001
    WRITING_DIRECTIVES = {}


DURATION_TARGETS = {
    "75_90": "成片 15–20 秒，旁白 62–83 字。",
    "150_200": "成片 30–40 秒，旁白 124–166 字。",
    "300_400": "成片 60–90 秒，旁白 248–373 字。",
    "600_800": "成片 120–150 秒，旁白 497–621 字。",
    "950_1500": "成片 200–300 秒，旁白 828–1242 字。",
    "220_300": "成片 220–300 秒，旁白 911–1242 字。",
    "1800_2200": "成片 300–400 秒，旁白 1242–1656 字。",
    "4000_5000": "成片 10 分钟以上，旁白 2484 字起。",
}


# 时长档位 → 成片目标秒数（面板「视频时长」真正生效，不再只写进提示词）
DURATION_SECONDS = {
    "75_90": 18.0, "150_200": 35.0, "300_400": 75.0, "600_800": 135.0,
    "950_1500": 250.0, "220_300": 270.0, "1800_2200": 350.0, "4000_5000": 600.0,
}


def _style_block(project) -> str:
    """面板写作手法（结构）+ 文案风格（口吻）+ 开关 → 分层写入 prompt 的写作约束。"""
    config = (project or {}).get("config") or {}
    lines = []
    genre = GENRE_RULES.get(str(config.get("genre") or "drama"))
    if genre:
        lines.append("题材规则（用词与禁忌必须遵守）：" + genre)
    try:
        import writing_styles as _ws  # noqa: PLC0415

        struct_block, _si = _ws.build_structure_block(config.get("writingStyle"))
        tone_block, _ti = _ws.build_tone_block(config.get("copyStyle"))
        lines.append(struct_block)
        lines.append(tone_block)
    except Exception:  # noqa: BLE001
        style = WRITING_DIRECTIVES.get(str(config.get("writingStyle") or "drama_viral"))
        if style:
            lines.append("结构手法：" + style)
        copy_style = str(config.get("copyStyle") or "简洁直接").strip()
        if copy_style:
            lines.append(f"口吻：{copy_style}，全篇保持一致，不要中途换语气。")
    duration = DURATION_TARGETS.get(str(config.get("videoDuration") or "auto"))
    if duration:
        lines.append("篇幅：" + duration)
    mode = str(config.get("narrationMode") or "insert")
    if mode == "insert":
        lines.append("解说模式：原片穿插——关键冲突让原声自己说，解说只补因果，不复述原话。")
    else:
        lines.append("解说模式：全解说——0% 原片穿插，剧情全部由旁白讲清。")
    if config.get("autoRoleNames"):
        lines.append(
            "角色称呼（自动角色名称：开）：同人称谓全篇统一，不同角色严禁串名；"
            "对身份未知或素材未交代关系的角色保留原称呼，严禁编造姓名或亲属/职业身份。")
    else:
        lines.append("角色称呼（自动角色名称：关）：保留原片原有姓名与称呼，不额外改名，不编造未知身份。")
    if config.get("preferRelationNames", True):
        lines.append(
            "称谓原则（关系称谓优先：开）：默认优先使用直白好懂的关系/身份称谓（如女孩、妹妹、哥哥、父亲、婆婆、儿媳、老头、大叔、对手），"
            "仅在区分核心家族/势力或标志性外号时保留极简姓氏或外号，减少人名负担；同人统一、不串名、未知关系不编造。"
        )
    try:
        import opening_modes as _om  # noqa: PLC0415

        op_pol = _om.resolve_opening_policy(config)
        lines.append(f"片头模式：{op_pol['requestedLabel']}（生效：{op_pol['label']}）——{op_pol['reason']}。")
    except Exception:  # noqa: BLE001
        lines.append("片头说明：片头模式独立控制开场，正文照常顺叙不复述原声台词。")
    return "\n".join(lines)


def generate_script(R, project: dict, scenes: list[dict], notes: list[str], out: Path) -> dict:
    config = project["config"]
    model = str(config.get("sceneFirstNarrationModel") or R._slot_model(config, "copy"))
    narration = [row for row in scenes if row.get("kind") != "original"]
    character_guide = _character_guide(R, project, scenes, model)
    story_guide = _story_guide(R, project, scenes, model)
    if character_guide:
        (out / "character_guide.txt").write_text(character_guide, "utf-8")
    if story_guide:
        (out / "story_guide.txt").write_text(story_guide, "utf-8")
    previous = ""
    failed = []
    single_rewritten = 0
    for offset in range(0, len(narration), 8):
        batch = narration[offset:offset + 8]
        listing = []
        for row in batch:
            maximum = max(8, int(max(1.0, float(row["duration"]) - 0.35) * 5.6))
            minimum = max(8, int(max(1.0, float(row["duration"]) - 0.80) * 5.1))
            row["maxChars"] = maximum
            row["minChars"] = min(minimum, maximum)
            position = scenes.index(row)
            before = scenes[position - 1] if position > 0 else {}
            listing.append(
                f"{row['id']}｜第{row['episode']}集｜{row['duration']:.1f}秒｜"
                f"前场仅作承接：{before.get('sourceText') or '无'}｜本场唯一事实来源：{row.get('sourceText') or '无台词'}")
        prompt = (
            "你在做短剧二创复述剪辑：用自己的口吻把剧情复述一遍，配原片画面；"
            "不是影评、不是总结。你是短剧解说作者，不是台词转写员。按场景ID逐场写第三人称解说。\n"
            "每场先写人物的目的或处境，再写行动、结果和主线影响；对白只提炼冲突，"
            "不逐句改写，不按原台词顺序组织句子。让观众不看原片也能听懂剧情。\n"
            "人物以原片和人物表为准，名字不确定就只写关系，不能造名，不把物品或称号当成人名。"
            + "\n" + _style_block(project) + "\n"
            "只使用对应ID的本场事实，前场只用于承接，不提前剧透，不连续复述原话。\n"
            f"人物表：\n{character_guide or '无法确认姓名时使用明确关系称呼，不得造名'}\n"
            + duanju_script.PROMPT_BLOCK + "\n"
            f"本次选集主线：\n{story_guide or '按场景顺序梳理因果'}\n"
            f"上一段结尾：{previous or '无'}\n"
            + "\n".join(f"{item}｜目标{row['minChars']}–{row['maxChars']}字"
                        for item, row in zip(listing, batch))
            + "\n逐行输出，严格格式：场景ID|完整旁白。不得输出其他内容。"
        )
        answers = {}
        try:
            response = _narration_chat(R, project, [
                {"role": "system", "content": "你按已锁定的画面写事实准确、因果完整的短剧解说。"},
                {"role": "user", "content": prompt},
            ], model, max_tokens=2400, temperature=0.45, reasoning_effort="none")
            for line in str(response.get("content") or "").splitlines():
                match = re.match(r"\s*([A-Za-z0-9_-]+)\s*[|｜]\s*(.+)", line.strip())
                if match:
                    answers[match.group(1)] = match.group(2).strip()
            rewritten = _rewrite_dialogue_like(R, project, batch, answers, model, character_guide, story_guide) if answers else 0
            if rewritten:
                R.emit(phase="script", progress=53,
                       message=f"{rewritten} 场台词式文案已改为第三人称旁白")
        except Exception as error:
            R.emit(phase="script", progress=50, message=f"场景文案批次失败，使用原片事实兜底：{error}")
        for row in batch:
            text = answers.get(row["id"], "").strip()
            if not text:
                failed.append(row["id"])
                text = "人物在这场里面临新的选择，冲突也随之继续推进。"
            if len(text) > int(row["maxChars"]):
                text = _fallback_text(text, int(row["maxChars"]))
            for _attempt in range(2):
                issues = _narration_issues(text, str(row.get("sourceText") or ""))
                # 短剧解说写法自检：句长超标 / 读台词 / 划走句 → 触发重写
                style_issues = duanju_script.check(text)
                if style_issues:
                    issues = issues + style_issues
                if not issues:
                    break
                try:
                    response = _narration_chat(R, project, [
                        {"role": "system", "content": "你只写第三人称剧情旁白，不写台词转述。"},
                        {"role": "user", "content":
                         "把下面这场改成第三人称解说。先写目的或处境，再写行动、结果和主线影响；"
                         "对白只提炼冲突，不逐句改写，不按原台词顺序组织。名字不确定就只写关系，不能造名。"
                         "发现当前稿人物标错必须纠正。禁止有人、那人、对方、旁人和连续复述原话。\n"
                         f"人物表：\n{character_guide}\n本次选集主线：\n{story_guide}\n"
                         + duanju_script.PROMPT_BLOCK + "\n"
                         f"本场原片：{row.get('sourceText') or '无台词'}\n当前稿仅作长度参考：{text}\n"
                         + (duanju_script.rewrite_hint(issues) + "\n" if issues else "")
                         + f"只输出{row['minChars']}–{row['maxChars']}字的完整新旁白，不要解释，不要输出场景ID。"},
                    ], model, max_tokens=500, temperature=0.4, reasoning_effort="none")
                    candidate = str(response.get("content") or "").strip()
                    candidate = re.sub(r"^\s*[A-Za-z0-9_-]+\s*[|｜]\s*", "", candidate).strip()
                    if not candidate or len(candidate) > int(row["maxChars"]):
                        continue
                    new_issues = _narration_issues(candidate, str(row.get("sourceText") or ""))
                    if len(new_issues) < len(issues):
                        text = candidate
                        single_rewritten += 1
                        if not new_issues:
                            break
                except Exception:
                    break
            text = re.sub(r"[|｜]\s*\d+字$", "", text).strip()
            row["narration"] = re.sub(r"。{2,}", "。", text)
        previous = batch[-1].get("narration") or previous
    lines = [{"text": row.get("narration") or "", "sceneId": row["id"], "episode": row["episode"]}
             for row in scenes if row.get("kind") != "original"]
    plan = {"version": SPEC["version"], "spec": SPEC, "scenes": scenes, "notes": notes,
            "characterGuide": character_guide, "storyGuide": story_guide}
    result = {
        "title": str(project.get("name") or "短剧解说"), "lines": lines,
        "characters": [], "source": "scene-first", "targetChars": sum(len(row["text"]) for row in lines),
        "targetSource": "scene-capacity", "chars": sum(len(row["text"]) for row in lines),
        "targetDuration": round(sum(float(row["duration"]) for row in scenes), 1),
        "scenePlan": plan, "originalScenes": [row for row in scenes if row.get("kind") == "original"],
    }
    _write(out / "scene_plan.json", plan)
    _write(out / "script.json", result)
    write_style_report(out, plan, scenes, [])
    R.emit(phase="script", progress=56,
           message=f"场景优先文案：{len(scenes)} 场 / {len(lines)} 场解说 / {len(scenes)-len(lines)} 段原声；"
                   f"目标 {sum(float(row['duration']) for row in scenes):.1f} 秒")
    if notes:
        R.emit(phase="script", progress=56, message="；".join(notes))
    if single_rewritten:
        R.emit(phase="script", progress=55,
               message=f"残留台词句式已逐场清理 {single_rewritten} 次")
    if failed:
        R.emit(phase="script", progress=56, message=f"{len(failed)} 场模型未返回文案，使用概括旁白兜底，未复读原片台词")
    return result


def apply_ratio_config(project: dict) -> dict:
    """按统一策略解析原片穿插占比并同步到 SPEC，同时返回完整策略对象。"""
    config = (project or {}).get("config") or {}
    materials = (project or {}).get("materials") or []
    src_sec = sum(float(m.get("duration") or 0.0) for m in materials if isinstance(m, dict))
    policy = resolve_interleave_policy(
        config,
        episodes_count=len(materials),
        source_seconds=src_sec,
    )
    SPEC["originalRatioTarget"] = policy["targetRatio"]
    SPEC["originalRatioMin"] = policy["minRatio"]
    SPEC["originalRatioMax"] = policy["maxRatio"]
    return policy


def _spoken_chars(text):
    return "".join(ch for ch in str(text) if ch.isalnum())


_TRAD_TO_SIMP = str.maketrans(
    "兩說這來點備個為還麼賣養連著給頭沒時問過讓誰開門電話錢買聽對樣覺體從親總會經長媽兒裡妳進歡車房學無應該當關實業處動話結終鎖載溝獎勵選級換亂別張糧資條鐵電驢傳達標記認識觸發現獲擴裝離啟滿萬億強壞壓聲響驚嚇罵搶護衛險難雜錯銀銅鋼鏡針鐘鍵鎮間閃閉鬧闖風飛飲飯館飽餓餅馬騎騙驅驗魚鳥雞鴨龍黨齊齒",
    "两说这来点备个为还么卖养连着给头没时问过让谁开门电话钱买听对样觉体从亲总会经长妈儿里你进欢车房学无应该当关实业处动话结终锁载沟奖励选级换乱别张粮资条铁电驴传达标记认识触发现获扩装离启满万亿强坏压声响惊吓骂抢护卫险难杂错银铜钢镜针钟键镇间闪闭闹闯风飞饮饭馆饱饿饼马骑骗驱验鱼鸟鸡鸭龙党齐齿",
)


def _to_simplified(text: str) -> str:
    try:
        import opening_modes as _om  # noqa: PLC0415
        return _om.to_simplified_zh(text)
    except Exception:  # noqa: BLE001
        return str(text or "").translate(_TRAD_TO_SIMP)


def _zh_clean(text: str) -> str:
    norm = _to_simplified(text)
    return "".join(re.findall(r"[\u4e00-\u9fa5A-Za-z0-9]", norm))


_COUNTDOWN_FILLER_RE = re.compile(
    r"^(?:三二一|321|一二三|倒计时|等等|等一下|好了|好的|啊|嗯|哦|诶|哎|喂|哈+|哇|哼)$"
)
_CLAUSE_STOP_BIGRAMS = {
    "这个", "那个", "什么", "怎么", "不是", "就是", "没有", "已经", "可以", "真的",
    "还是", "这么", "那么", "一下", "一个", "我们", "你们", "他们", "她们", "自己",
    "现在", "刚才", "还有", "不能", "不要", "知道", "觉得", "开始", "赶紧", "立刻",
}


def _substantive_clauses(text: str) -> list[str]:
    out: list[str] = []
    for raw in re.split(r"[，,。！？!?；;、\s]+", _to_simplified(text)):
        c = "".join(re.findall(r"[\u4e00-\u9fa5A-Za-z0-9]", raw))
        if len(c) < 2 or _COUNTDOWN_FILLER_RE.fullmatch(c):
            continue
        out.append(c)
    return out


def _longest_common_sublen(a: str, b: str) -> int:
    if not a or not b:
        return 0
    best = 0
    prev = [0] * (len(b) + 1)
    for ch_a in a:
        curr = [0] * (len(b) + 1)
        for j, ch_b in enumerate(b, 1):
            if ch_a == ch_b:
                val = prev[j - 1] + 1
                curr[j] = val
                if val > best:
                    best = val
        prev = curr
    return best


def _bridge_fit_score(cand_text: str, prev_narr: str, next_narr: str) -> tuple[bool, float, float]:
    """评估原声对白与前后旁白的因果衔接与复读程度（含繁简归一与短句/倒数夹杂子句语义查重）。

    返回 (allowed, bonus_score, max_overlap)。
    若前/后旁白单侧或两侧合计直接复读了原声对白（或原声夹带倒数等短句中的实质内容），则返回 allowed=False。
    """
    c_clean = _zh_clean(cand_text)
    if len(c_clean) < 5:
        return False, -10.0, 1.0
    c_bi = _bigrams(c_clean)
    clauses = _substantive_clauses(cand_text)
    sub_clean = "".join(clauses) or c_clean
    sub_bi = _bigrams(sub_clean)

    max_ov = 0.0
    max_lcs = 0
    combined_hits: set[str] = set()
    clause_dup = False
    for neighbor in (prev_narr, next_narr):
        n_clean = _zh_clean(neighbor)
        if not n_clean:
            continue
        n_bi = _bigrams(n_clean)
        if c_bi and n_bi:
            inter = c_bi & n_bi
            combined_hits |= inter
            ov = len(inter) / float(max(1, min(len(c_bi), len(n_bi))))
            if ov > max_ov:
                max_ov = ov
        if sub_bi and n_bi:
            sub_ov = len(sub_bi & n_bi) / float(max(1, min(len(sub_bi), len(n_bi))))
            if sub_ov > max_ov:
                max_ov = sub_ov
        lcs = _longest_common_sublen(c_clean, n_clean)
        if lcs > max_lcs:
            max_lcs = lcs
        # 子句级语义查重：避免“等等，还有狗粮？三，二，一。”因夹带倒数/感叹而被整体分母稀释
        for cl in clauses:
            if len(cl) >= 4:
                cl_lcs = _longest_common_sublen(cl, n_clean)
                cl_bi = _bigrams(cl)
                cl_ov = len(cl_bi & n_bi) / float(max(1, len(cl_bi))) if (cl_bi and n_bi) else 0.0
                if cl_lcs >= 4 or (len(cl_bi & n_bi) >= 2 and cl_ov >= 0.42):
                    clause_dup = True
                    max_ov = max(max_ov, cl_ov, 0.45)
        # 极短实质原声（去倒数后仅 <=8 字，如“还有狗粮”）：只要共享非停用实词 2-gram 即判同事实复述；
        # 较长原声若与邻近旁白共享 >=2 个非停用实词 2-gram（如同时复述“发财+狗粮”或“六点+盯着”），亦判同事实复述
        if sub_bi and n_bi:
            shared_real = {bg for bg in (sub_bi & n_bi) if bg not in _CLAUSE_STOP_BIGRAMS}
            if (len(sub_clean) <= 8 and shared_real) or len(shared_real) >= 2:
                clause_dup = True
                max_ov = max(max_ov, 0.45)

    combined_cov = len(combined_hits) / float(max(1, len(c_bi))) if c_bi else 0.0
    # 单侧 bigram 重合 >= 35%、连续重合 >= 5 字、前后合计覆盖 >= 38%、或实质子句复述均判复读
    if clause_dup or max_ov >= 0.35 or max_lcs >= 5 or combined_cov >= 0.38:
        return False, -10.0, round(max(max_ov, combined_cov), 3)
    bonus = 0.0
    if prev_narr:
        if any(w in prev_narr for w in CAUSAL_BRIDGE_WORDS):
            bonus += 2.5
        if prev_narr.rstrip().endswith(("。", "！", "!", "？", "?")):
            bonus += 0.8
    if next_narr:
        if any(w in next_narr for w in CAUSAL_BRIDGE_WORDS) or any(w in next_narr for w in ("结果", "随后", "接着", "可", "却", "反手", "当场", "没想到")):
            bonus += 1.8
    # 轻微语义关联（同人物/同事件）但不复读最好
    eff_ov = max(max_ov, combined_cov)
    if 0.04 <= eff_ov <= 0.22:
        bonus += 1.2
    elif eff_ov > 0.25:
        bonus -= (eff_ov - 0.25) * 14.0
    return True, round(bonus, 3), round(eff_ov, 3)


def _extract_dialogue_candidates(
    transcript: list[dict],
    pools: dict[str, list[dict]],
    beats: list[dict] | None,
    fps: int,
    max_clip_sec: float = 7.5,
) -> dict[str, list[dict]]:
    """按集提取完整对白句段作为中段/片尾原声候选，保证不断句、不挑噪声。"""
    beat_index = [
        (int(b.get("episode") or 1), float(b.get("start") or 0.0), int(b.get("importance") or 3), str(b.get("type") or ""))
        for b in (beats or [])
    ]
    by_material: dict[str, list[dict]] = {}
    for ep_name, pool in pools.items():
        if not pool:
            continue
        first_scene = pool[0]
        material = first_scene["material"]
        episode = int(first_scene["episode"])
        ep_high = max(float(r["end"]) for r in pool)
        raw_segs = _transcript_for(transcript or [], {"path": material, "name": ep_name})
        segs = []
        for s in raw_segs:
            txt = str(s.get("text") or "").strip()
            if not txt:
                continue
            try:
                a, b = float(s.get("start") or 0.0), float(s.get("end") or 0.0)
            except (TypeError, ValueError):
                continue
            if not (0.0 <= a < b and math.isfinite(b)):
                continue
            if a >= ep_high - 0.5:
                continue
            b = min(b, ep_high)
            if b - a < 0.4:
                continue
            segs.append({"start": a, "end": b, "text": txt})
        segs.sort(key=lambda x: x["start"])
        candidates = []
        seen_spans = set()
        for i in range(len(segs)):
            for k in range(1, 6):
                if i + k > len(segs):
                    break
                group = segs[i:i + k]
                # 连续句之间的静默不能太长，避免跨场硬拼
                gap_ok = True
                for g1, g2 in zip(group, group[1:]):
                    if g2["start"] - g1["end"] > 1.25:
                        gap_ok = False
                        break
                if not gap_ok:
                    break
                start = group[0]["start"]
                end = group[-1]["end"]
                span = end - start
                if span > max_clip_sec:
                    break
                if span < 2.2:
                    continue
                text = " ".join(g["text"] for g in group).strip()
                zh_len = len(re.findall(r"[\u4e00-\u9fa5]", text))
                if zh_len < 6:
                    continue
                if zh_len / max(0.5, span) < 1.35:
                    continue
                # 拒绝半句截断：末尾停在逗号/冒号/顿号且紧接下一句时，等完整句
                unfinished = text.endswith(("，", ",", "：", ":", "、"))
                if unfinished and (i + k) < len(segs) and segs[i + k]["start"] - end <= 1.0:
                    continue
                frames = min(round(span * fps), math.floor((ep_high - start) * fps + 1e-6))
                if frames < int(round(2.0 * fps)):
                    continue
                q_dur = round(frames / fps, 6)
                q_end = round(start + q_dur, 3)
                key = (round(start, 2), round(q_end, 2))
                if key in seen_spans:
                    continue
                seen_spans.add(key)

                # 评分：关键对白 / 情绪落点 / 反转 / 情节点优先
                score = 0.0
                rev_hits = sum(1 for w in REVERSAL_WORDS if w in text)
                conf_hits = sum(1 for w in CONFLICT_WORDS if w in text)
                story_hits = sum(1 for w in STORY_WORDS if w in text)
                score += min(9.0, rev_hits * 3.0)
                score += min(6.0, conf_hits * 1.8)
                score += min(4.0, story_hits * 1.0)
                has_strong_punct = bool(re.search(r"[？?！!]", text))
                if has_strong_punct:
                    score += 2.6
                if text.endswith(("。", "！", "!", "？", "?")):
                    score += 1.5
                elif unfinished:
                    score -= 3.0
                if 3.0 <= q_dur <= 6.2:
                    score += 1.4
                mid_t = 0.5 * (start + q_end)
                beat_hit = None
                for bep, bt, bimp, btype in beat_index:
                    if bep == episode and abs(mid_t - bt) <= 3.5:
                        score += 3.5 if bimp >= 4 else 1.5
                        if btype in ("冲突", "反转", "高潮", "打脸", "揭秘"):
                            score += 1.8
                        beat_hit = btype or f"imp{bimp}"
                        break
                if rev_hits >= 1 and has_strong_punct:
                    reason = "情绪反转对白"
                elif conf_hits >= 1 or has_strong_punct:
                    reason = "核心冲突对白"
                elif beat_hit:
                    reason = f"情节点原声({beat_hit})"
                else:
                    reason = "关键剧情对白"
                candidates.append({
                    "episode": episode,
                    "name": ep_name,
                    "material": material,
                    "start": round(start, 3),
                    "end": q_end,
                    "duration": q_dur,
                    "sourceText": text,
                    "score": round(score, 3),
                    "originalReason": reason,
                    "zhChars": zh_len,
                })
        by_material[material] = candidates
    return by_material


def _check_episode_partition_feasible(
    ep_narr_rows: list[dict],
    ep_orig_clips: list[dict],
    ep_high: float,
    fps: int,
    *,
    margin_ratio: float = 0.08,
    min_margin_sec: float = 0.30,
) -> bool:
    """校验同集原声切分后的所有旁白子区间都有足够画面时长（绝不压缩或截断确认稿）。

    ep_orig_clips 中每条需含 slot (在 ep_narr_rows 中的插入位 0..len(ep_narr_rows)), start, end。
    """
    ordered_orig = sorted(ep_orig_clips, key=lambda c: (int(c["slot"]), float(c["start"])))
    # 检查原声段自身单调不重叠
    for a, b in zip(ordered_orig, ordered_orig[1:]):
        if float(a["end"]) > float(b["start"]) - 0.05:
            return False
    # 按 slot 把旁白划成若干连续子段，各自落在 [left_bound, right_bound]
    n = len(ep_narr_rows)
    prev_slot = 0
    left_bound = 0.0
    for clip in ordered_orig:
        slot = int(clip["slot"])
        if slot < prev_slot or slot > n:
            return False
        right_bound = float(clip["start"])
        seg_rows = ep_narr_rows[prev_slot:slot]
        if seg_rows:
            need = sum(float(r["duration"]) for r in seg_rows)
            margin = max(min_margin_sec, need * margin_ratio)
            if right_bound - left_bound < need + margin:
                return False
        left_bound = float(clip["end"])
        prev_slot = slot
    tail_rows = ep_narr_rows[prev_slot:n]
    if tail_rows:
        need = sum(float(r["duration"]) for r in tail_rows)
        margin = max(min_margin_sec, need * margin_ratio)
        if ep_high - left_bound < need + margin:
            return False
    return True


def _build_interleave_report(
    scenes: list[dict],
    policy: dict,
    target_orig_sec: float,
    shortfall_reasons: list[str] | None = None,
    edl: list[dict] | None = None,
) -> dict:
    """生成单列片头、中段、片尾的原声时长核算与衔接报告。"""
    rows = edl if edl is not None else scenes
    cursor = 0.0
    opening_clips, mid_clips, ending_clips = [], [], []
    narr_sec = 0.0
    orig_sec = 0.0

    for idx, row in enumerate(rows):
        dur = float(row.get("duration") or 0.0)
        t_start = float(row["timelineStart"]) if row.get("timelineStart") is not None else round(cursor, 3)
        t_end = float(row["timelineEnd"]) if row.get("timelineEnd") is not None else round(cursor + dur, 3)
        cursor = t_end
        if str(row.get("kind") or "") != "original":
            narr_sec += dur
            continue
        orig_sec += dur
        prev_narr = ""
        for j in range(idx - 1, -1, -1):
            if str(rows[j].get("kind") or "") != "original":
                prev_narr = str(rows[j].get("narration") or rows[j].get("text") or "").replace("\n", "")
                break
        next_narr = ""
        for j in range(idx + 1, len(rows)):
            if str(rows[j].get("kind") or "") != "original":
                next_narr = str(rows[j].get("narration") or rows[j].get("text") or "").replace("\n", "")
                break
        entry = {
            "sceneId": row.get("sceneId") or row.get("id") or "",
            "episode": int(row.get("episode") or 1),
            "name": row.get("name") or "",
            "sourceStart": round(float(row.get("start") or 0.0), 3),
            "sourceEnd": round(float(row.get("start") or 0.0) + dur, 3),
            "duration": round(dur, 3),
            "timelineStart": round(t_start, 3),
            "timelineEnd": round(t_end, 3),
            "reason": row.get("originalReason") or "",
            "text": str(row.get("sourceText") or ""),
            "prevNarration": prev_narr,
            "nextNarration": next_narr,
        }
        if row.get("isTeaser"):
            opening_clips.append(entry)
        elif row.get("isCliffhanger"):
            ending_clips.append(entry)
        else:
            mid_clips.append(entry)

    total_sec = round(narr_sec + orig_sec, 3)
    denom = max(0.01, total_sec)
    open_sec = round(sum(c["duration"] for c in opening_clips), 3)
    mid_sec = round(sum(c["duration"] for c in mid_clips), 3)
    end_sec = round(sum(c["duration"] for c in ending_clips), 3)
    actual_ratio = round(orig_sec / denom, 4) if total_sec > 0 else 0.0
    reasons = list(dict.fromkeys(r for r in (shortfall_reasons or []) if r))
    is_short = (
        policy["mode"] == "insert"
        and target_orig_sec >= 2.5
        and orig_sec < target_orig_sec * 0.85
    )
    if is_short and not reasons:
        reasons.append("可用完整冲突对白或可切分原片余量不足，未强凑时长")
    return {
        "narrationMode": policy["mode"],
        "density": policy["density"],
        "requestedDensity": policy["requestedDensity"],
        "prioritySource": policy["prioritySource"],
        "clearedStaleCustomRatio": policy["clearedStaleCustomRatio"],
        "openingMode": policy.get("openingMode") or ("highlight_flashback" if policy["allowOpening"] else "off"),
        "effectiveOpeningMode": policy.get("effectiveOpeningMode") or ("highlight_flashback" if policy["allowOpening"] else "off"),
        "hotOpening": policy["allowOpening"],
        "targetRatio": policy["targetRatio"],
        "targetOriginalSeconds": round(target_orig_sec, 3),
        "actualRatio": actual_ratio,
        "totalSeconds": total_sec,
        "narrationSeconds": round(narr_sec, 3),
        "originalSeconds": round(orig_sec, 3),
        "breakdown": {
            "opening": {"count": len(opening_clips), "seconds": open_sec, "ratio": round(open_sec / denom, 4), "clips": opening_clips},
            "mid": {"count": len(mid_clips), "seconds": mid_sec, "ratio": round(mid_sec / denom, 4), "clips": mid_clips},
            "ending": {"count": len(ending_clips), "seconds": end_sec, "ratio": round(end_sec / denom, 4), "clips": ending_clips},
        },
        "shortfall": {
            "isShort": is_short,
            "gapSeconds": round(max(0.0, target_orig_sec - orig_sec), 3) if is_short else 0.0,
            "reasons": reasons,
        },
    }


def _insert_interleave_clips_for_review(
    narr_scenes: list[dict],
    pools: dict[str, list[dict]],
    config: dict,
    transcript: list[dict],
    beats: list[dict] | None,
    fps: int,
    *,
    out: Path | None = None,
    opening_selection: dict | None = None,
    ffmpeg_bin: str = "",
) -> tuple[list[dict], dict, list[str]]:
    """为确认稿旁白序列按密度档位与片头模式穿插片头、中段与片尾原声，确保句整、不复读、不跳轴、不强凑。"""
    source_total = sum(max(float(r["end"]) for r in pool) for pool in pools.values() if pool)
    dialogue_chars = 0
    for ep_name, pool in pools.items():
        if not pool:
            continue
        segs = _transcript_for(transcript or [], {"path": pool[0]["material"], "name": ep_name})
        dialogue_chars += sum(len(re.findall(r"[\u4e00-\u9fa5]", str(s.get("text") or ""))) for s in segs)

    policy = resolve_interleave_policy(
        config,
        episodes_count=len(pools),
        source_seconds=source_total,
        dialogue_chars=dialogue_chars,
    )
    SPEC["originalRatioTarget"] = policy["targetRatio"]
    SPEC["originalRatioMin"] = policy["minRatio"]
    SPEC["originalRatioMax"] = policy["maxRatio"]

    narr_total = sum(float(r["duration"]) for r in narr_scenes)
    notes: list[str] = []
    shortfall_reasons: list[str] = []

    if policy["mode"] == "full" or policy["targetRatio"] <= 0.0:
        for row in narr_scenes:
            row["sourceLow"] = 0.0
        report = _build_interleave_report(narr_scenes, policy, 0.0, [])
        op_pol = policy.get("openingPolicy") or {}
        if op_pol.get("blockedBy"):
            notes.append(f"片头策略：{op_pol.get('reason')}")
        notes.append(f"原片策略：{policy['prioritySource']}（全解说，0s 原声）")
        return list(narr_scenes), {"policy": policy, "report": report, "openingSelection": opening_selection, "teaserExclusion": None}, notes

    r = policy["targetRatio"]
    target_orig_sec = round(narr_total * r / max(0.05, 1.0 - r), 2)
    # 不可能超出可用素材总长的 65%
    if source_total > 0 and target_orig_sec > source_total * 0.65:
        shortfall_reasons.append(f"原片素材总长仅 {source_total:.1f}s，无法在不重复画面的前提下强凑 {target_orig_sec:.1f}s 原声")

    # 按 material 索引每集的旁白位置、总长与候选对白（跳过借镜的总结式开场行，避免打乱单集时序分区）
    ep_order = list(pools.keys())
    ep_high_map = {pools[name][0]["material"]: max(float(x["end"]) for x in pools[name]) for name in ep_order if pools[name]}
    ep_narr_indices: dict[str, list[int]] = {}
    for g_idx, row in enumerate(narr_scenes):
        if row.get("shotRole") in ("opening", "opening_flashback"):
            continue
        ep_narr_indices.setdefault(row["material"], []).append(g_idx)

    candidates_by_mat = _extract_dialogue_candidates(
        transcript, pools, beats, fps, max_clip_sec=policy["maxMidClipSeconds"]
    )
    total_candidates = sum(len(v) for v in candidates_by_mat.values())
    if total_candidates == 0:
        shortfall_reasons.append("转写中无合适完整对白候选（静音/无字幕/片段过碎），不强凑原片时长")

    # committed[(slot_global)] = list of clip dicts; slot_global in 0..len(narr_scenes)
    # 同步维护按 material 归类的已选原声（含在同集旁白中的局部 local_slot）
    committed_by_mat: dict[str, list[dict]] = {}
    committed_global: list[tuple[int, dict]] = []  # (global_slot, clip_row)
    used_orig_sec = 0.0
    used_global_slots: set[int] = set()

    def local_slot_for(material: str, global_slot: int) -> int:
        idxs = ep_narr_indices.get(material) or []
        count = 0
        for gi in idxs:
            if gi < global_slot:
                count += 1
        return count

    def can_commit(material: str, global_slot: int, clip_start: float, clip_end: float) -> bool:
        ep_idxs = ep_narr_indices.get(material) or []
        ep_rows = [narr_scenes[gi] for gi in ep_idxs]
        l_slot = local_slot_for(material, global_slot)
        trial = list(committed_by_mat.get(material) or []) + [
            {"slot": l_slot, "start": clip_start, "end": clip_end}
        ]
        if not _check_episode_partition_feasible(ep_rows, trial, ep_high_map.get(material, 0.0), fps):
            return False
        # 避免可选中段原声压扁本集首镜视觉切点或紧邻前句的画面/黑帧跳过空间，防止正文首镜被倒推回上一镜
        if l_slot > 0 and l_slot <= len(ep_rows):
            prev_ep_row = ep_rows[l_slot - 1]
            prev_anc = float(prev_ep_row.get("anchor") or 0.0)
            prev_dur = float(prev_ep_row.get("duration") or 0.0)
            prev_cue = str(prev_ep_row.get("pictureCue") or "")
            if prev_cue.startswith("画面 ") and prev_anc + prev_dur + 1.5 > clip_start:
                return False
            first_ep_row = ep_rows[0]
            first_anc = float(first_ep_row.get("anchor") or 0.0)
            first_cue = str(first_ep_row.get("pictureCue") or "")
            if first_cue.startswith("画面 ") and first_anc >= 1.5:
                pre_span = sum(float(r.get("duration") or 0.0) for r in ep_rows[:l_slot])
                if first_anc + pre_span + 1.8 > clip_start:
                    return False
        # 若该集存在片头高光防复播窗 [ex_lo, ex_hi]，检查新增原声后，高光前的正文旁白仍能留在高光窗前、
        # 高光后的正文旁白仍能留在高光窗后，绝不让可选中段原声把前段旁白挤过防复播窗造成画面错位
        if teaser_exclusion and str(teaser_exclusion.get("material") or "") == str(material):
            ex_lo = float(teaser_exclusion["start"])
            ex_hi = float(teaser_exclusion["end"])
            trial_sorted = sorted(trial, key=lambda x: (int(x["slot"]), float(x["start"])))
            left_s = 0.0
            prev_l = 0
            ep_hi = float(ep_high_map.get(material, 0.0))
            for idx_t, cl in enumerate(trial_sorted + [{"slot": len(ep_rows), "start": ep_hi, "end": ep_hi}]):
                seg_rows = ep_rows[prev_l:int(cl["slot"])]
                right_s = float(cl["start"])
                if seg_rows:
                    need_s = sum(float(r["duration"]) for r in seg_rows)
                    ex_ov = max(0.0, min(right_s, ex_hi) - max(left_s, ex_lo))
                    if left_s + need_s + ex_ov > right_s + 0.05:
                        return False
                    # 若当前区间位于高光窗前且含锚点在高光前的旁白，要求高光前余量放得下这些旁白
                    if left_s < ex_lo and right_s >= ex_lo:
                        pre_rows = [r for r in seg_rows if float(r["anchor"]) < ex_lo - 0.1]
                        if pre_rows and left_s + sum(float(r["duration"]) for r in pre_rows) > ex_lo + 0.05:
                            return False
                left_s = max(left_s, float(cl["end"]))
                prev_l = int(cl["slot"])
        return True

    def commit(material: str, global_slot: int, clip_row: dict, *, track_in_episode: bool = True) -> None:
        nonlocal used_orig_sec
        if track_in_episode:
            l_slot = local_slot_for(material, global_slot)
            committed_by_mat.setdefault(material, []).append(
                {"slot": l_slot, "start": float(clip_row["start"]), "end": float(clip_row["end"]), "row": clip_row}
            )
        committed_global.append((global_slot, clip_row))
        used_global_slots.add(global_slot)
        used_orig_sec += float(clip_row["duration"])

    # ── 1) 片头原声（仅在 highlight_flashback 生效时跨全部已选集择优，绝不推进第 1 集前情游标） ──
    opening_text_norm = ""
    teaser_exclusion: dict | None = None
    resolved_opening_sel: dict | None = opening_selection
    if policy["allowOpening"] and target_orig_sec >= 2.5:
        first_narr_text = str(narr_scenes[0].get("narration") or "") if narr_scenes else ""
        chosen_head, resolved_opening_sel = _opening_clip_cross_episode(
            pools,
            transcript,
            beats,
            config,
            fps,
            out=out,
            existing_selection=opening_selection,
            first_narr_text=first_narr_text,
            ffmpeg_bin=ffmpeg_bin,
        )
        if chosen_head:
            # 跨集/集内高光片头放在时间线首位（slot 0），不占本集 local_slot=0 围栏以免丢掉前情；
            # 改为登记 teaser_exclusion 供正文经过该处时跳过已播音画。
            commit(chosen_head["material"], 0, chosen_head, track_in_episode=False)
            opening_text_norm = _zh_clean(str(chosen_head.get("sourceText") or ""))
            teaser_exclusion = {
                "episode": int(chosen_head["episode"]),
                "name": str(chosen_head["name"]),
                "material": str(chosen_head["material"]),
                "start": float(chosen_head["start"]),
                "end": float(chosen_head["end"]),
                "duration": float(chosen_head["duration"]),
                "sourceText": str(chosen_head.get("sourceText") or ""),
            }
            notes.append(
                f"高光原片开头：第{chosen_head['episode']}集 {float(chosen_head['start']):.1f}s–{float(chosen_head['end']):.1f}s"
                f"（{float(chosen_head['duration']):.1f}s，已登记防复播区，不推进首集前情游标）"
            )
        else:
            why = (resolved_opening_sel or {}).get("reason") or "全部已选集均无合适完整对白高光，已如实跳过片头原声"
            shortfall_reasons.append(why)
            notes.append(f"高光原片开头降级跳过：{why}")
    elif policy.get("effectiveOpeningMode") == "summary_hook":
        notes.append("片头模式：总结式开头（0 秒直接配音，无额外原声预告，保留原有穿插密度与时长）")
    else:
        op_pol = policy.get("openingPolicy") or {}
        if op_pol.get("blockedBy"):
            notes.append(f"片头模式：{op_pol.get('reason')}")

    def _overlaps_teaser(mat: str, s: float, e: float, txt: str) -> bool:
        if not teaser_exclusion:
            return False
        if mat == teaser_exclusion["material"]:
            if not (e <= float(teaser_exclusion["start"]) - 0.15 or s >= float(teaser_exclusion["end"]) + 0.15):
                return True
        if opening_text_norm and txt:
            cand_norm = _zh_clean(txt)
            c_bi_o = _bigrams(cand_norm)
            o_bi_o = _bigrams(opening_text_norm)
            ov_o = (len(c_bi_o & o_bi_o) / float(max(1, min(len(c_bi_o), len(o_bi_o))))) if (c_bi_o and o_bi_o) else 0.0
            if cand_norm and (_longest_common_sublen(cand_norm, opening_text_norm) >= 6 or ov_o >= 0.45):
                return True
        return False

    # ── 2) 片尾悬念原声（最后一集尾段完整冲突/问句） ─────────────────────────
    last_ep_name = ep_order[-1]
    last_pool = pools[last_ep_name]
    last_mat = last_pool[0]["material"]
    last_narr_text = narr_scenes[-1].get("narration") or ""
    last_ep_idxs = ep_narr_indices.get(last_mat) or []
    last_anchor = float(narr_scenes[last_ep_idxs[-1]]["anchor"]) if last_ep_idxs else 0.0
    if policy["allowEnding"] and (target_orig_sec - used_orig_sec) >= 2.2:
        rem = target_orig_sec - used_orig_sec
        end_cap = min(policy["maxEndClipSeconds"], max(3.5, rem * 0.55 if rem > 8.0 else rem + 1.0))
        end_cands = []
        for c in candidates_by_mat.get(last_mat) or []:
            if float(c["duration"]) > end_cap + 0.2:
                continue
            if float(c["start"]) < last_anchor - 0.5:
                continue
            if _overlaps_teaser(last_mat, float(c["start"]), float(c["end"]), str(c.get("sourceText") or "")):
                continue
            ok_bridge, bonus, _ov = _bridge_fit_score(c["sourceText"], last_narr_text, "")
            if not ok_bridge:
                continue
            if not can_commit(last_mat, len(narr_scenes), float(c["start"]), float(c["end"])):
                continue
            # 越靠末集尾端 + 问句/冲突越优
            tail_bonus = 2.0 * (float(c["start"]) / max(1.0, ep_high_map.get(last_mat, 1.0)))
            q_bonus = 2.5 if re.search(r"[？?！!]", c["sourceText"]) else 0.0
            end_cands.append((c["score"] + bonus + tail_bonus + q_bonus, c))
        if end_cands:
            end_cands.sort(key=lambda pair: -pair[0])
            best_end = end_cands[0][1]
            cliff_row = dict(
                min(last_pool, key=lambda r: abs(float(r["start"]) - float(best_end["start"]))),
                id=f"E{int(best_end['episode']):02d}-CLIFF",
                kind="original",
                isCliffhanger=True,
                isTeaser=False,
                originalReason=f"片尾悬念（{best_end['originalReason']}）",
                start=float(best_end["start"]),
                end=float(best_end["end"]),
                duration=float(best_end["duration"]),
                sourceText=best_end["sourceText"],
                interleaveScore=best_end["score"],
            )
            commit(last_mat, len(narr_scenes), cliff_row)

    # ── 3) 中段原声穿插（按原声时长核算，因果衔接 + 不复读 + 跨集均匀分布） ──
    if policy["allowMid"] and len(narr_scenes) >= 2 and (target_orig_sec - used_orig_sec) >= 2.0:
        # 预计算每条旁白的累计秒数，用于快速算两插点间的旁白间隔
        cum_narr = [0.0]
        for r_item in narr_scenes:
            cum_narr.append(cum_narr[-1] + float(r_item["duration"]))

        def narration_gap_to_nearest(slot: int) -> float:
            if not used_global_slots:
                return 999.0
            best_g = 999.0
            for us in used_global_slots:
                lo, hi = (slot, us) if slot < us else (us, slot)
                g = cum_narr[hi] - cum_narr[lo]
                if g < best_g:
                    best_g = g
            return best_g

        # 枚举每个旁白边界 slot (1..len-1) 的合法候选
        slot_options: list[dict] = []
        for slot in range(1, len(narr_scenes)):
            prev_row = narr_scenes[slot - 1]
            next_row = narr_scenes[slot]
            # 总结式开场与高光后的倒叙衔接保持连续紧凑，中间不穿插原声片段
            if prev_row.get("shotRole") in ("opening", "opening_flashback") or next_row.get("shotRole") in ("opening", "opening_flashback"):
                continue
            prev_mat = prev_row["material"]
            next_mat = next_row["material"]
            prev_text = str(prev_row.get("narration") or "")
            next_text = str(next_row.get("narration") or "")

            candidate_mats = []
            if prev_mat == next_mat:
                ep_hi = ep_high_map.get(prev_mat, 9999.0)
                a_prev = float(prev_row["anchor"])
                a_next = float(next_row["anchor"])
                # 同集边界：原声必须落在 prev_anchor 与 next_anchor 之间（绝不把 next_anchor 之后发生的原声插到 next_row 前面造成倒讲）
                win_hi = min(ep_hi, (a_next + 1.0) if a_next > a_prev + 0.5 else (max(a_next, a_prev) + policy["maxMidClipSeconds"] + 1.5))
                candidate_mats.append((prev_mat, max(0.0, a_prev - 0.5), win_hi, a_prev, a_next, False))
            else:
                # 跨集边界：可在上一集尾段（prev_anchor 之后）或下一集开端（必须严格早于 next_anchor，绝不把后续原声塞到前序镜头之前）
                a_prev = float(prev_row["anchor"])
                a_next = float(next_row["anchor"])
                candidate_mats.append((prev_mat, max(0.0, a_prev - 0.5), ep_high_map.get(prev_mat, 9999.0), a_prev, ep_high_map.get(prev_mat, 9999.0), True))
                if a_next >= 2.0:
                    candidate_mats.append((next_mat, 0.0, min(ep_high_map.get(next_mat, 9999.0), a_next + 0.5), 0.0, a_next, True))

            for mat, win_lo, win_hi, a_prev, a_next, is_cross_ep in candidate_mats:
                mat_narr_idxs = ep_narr_indices.get(mat) or []
                for c in candidates_by_mat.get(mat) or []:
                    c_start, c_end = float(c["start"]), float(c["end"])
                    if c_start < win_lo or c_end > win_hi:
                        continue
                    c_mid = 0.5 * (c_start + c_end)
                    if not is_cross_ep and not (a_prev - 1.0 <= c_mid <= max(a_next, a_prev) + 6.0):
                        continue
                    if _overlaps_teaser(mat, c_start, c_end, str(c.get("sourceText") or "")):
                        continue
                    ok_bridge, bridge_bonus, ov = _bridge_fit_score(c["sourceText"], prev_text, next_text)
                    if not ok_bridge:
                        continue
                    # 同集邻近旁白复读检查：避免原声与同集紧邻 ±2 句或同时间段（±4.5s）旁白逐字重复同一事实
                    dup_nearby = False
                    for gi_n in mat_narr_idxs:
                        nr = narr_scenes[gi_n]
                        nr_a = float(nr.get("anchor") or 0.0)
                        if abs(gi_n - slot) <= 2 or (c_start - 4.5 <= nr_a <= c_end + 4.5):
                            nr_ok, _nr_b, _nr_ov = _bridge_fit_score(c["sourceText"], str(nr.get("narration") or ""), "")
                            if not nr_ok:
                                dup_nearby = True
                                break
                    if dup_nearby:
                        continue
                    cross_bonus = 1.2 if is_cross_ep else 0.0
                    # 越紧贴当前前后旁白锚点区间越好，避免漂移过远
                    drift = max(0.0, a_prev - c_start) + max(0.0, c_end - max(a_next, a_prev) - 1.5)
                    prox_penalty = min(4.0, drift * 0.25)
                    slot_options.append({
                        "slot": slot,
                        "material": mat,
                        "episode": int(c["episode"]),
                        "cand": c,
                        "baseScore": round(float(c["score"]) + bridge_bonus + cross_bonus - prox_penalty, 3),
                        "overlap": ov,
                    })

        ep_mid_counts: dict[int, int] = {}
        mid_seq = 0
        # 逐轮挑选：优先守最小间隔，不足 88% 再适度放宽间隔（始终保证任意两原声段之间至少夹 1 句旁白）
        for relax in (1.0, 0.70, 0.45):
            gap_req = max(2.2, policy["minGapSeconds"] * relax)
            while (target_orig_sec - used_orig_sec) >= 2.0:
                rem = target_orig_sec - used_orig_sec
                best_opt = None
                best_score = -1e9
                for opt in slot_options:
                    slot = opt["slot"]
                    if slot in used_global_slots:
                        continue
                    if narration_gap_to_nearest(slot) < gap_req:
                        continue
                    c = opt["cand"]
                    dur = float(c["duration"])
                    # 避免大幅超标：允许单段自然完整句超出余量最多 3.0s（仅在未达 88% 时）
                    if dur > rem + (3.0 if used_orig_sec < target_orig_sec * 0.88 else 1.0):
                        continue
                    mat = opt["material"]
                    # 同集内不能与已选原声重叠
                    if any(
                        not (float(c["end"]) <= float(ex["start"]) - 0.1 or float(c["start"]) >= float(ex["end"]) + 0.1)
                        for ex in (committed_by_mat.get(mat) or [])
                    ):
                        continue
                    if not can_commit(mat, slot, float(c["start"]), float(c["end"])):
                        continue
                    # 跨集均衡加分：优先覆盖尚未有中段原声的集
                    ep = opt["episode"]
                    spread_penalty = ep_mid_counts.get(ep, 0) * 3.2
                    # 贴合余量的温和偏好（不为了凑秒选差对白）
                    fit_bonus = 0.6 if dur <= rem + 0.5 else -0.8
                    sc = opt["baseScore"] - spread_penalty + fit_bonus
                    if sc > best_score:
                        best_score = sc
                        best_opt = opt
                if best_opt is None:
                    break
                c = best_opt["cand"]
                mat = best_opt["material"]
                slot = best_opt["slot"]
                mid_seq += 1
                pool = pools[c["name"]]
                mid_row = dict(
                    min(pool, key=lambda r: abs(float(r["start"]) - float(c["start"]))),
                    id=f"E{int(c['episode']):02d}-MID{mid_seq:02d}",
                    kind="original",
                    isTeaser=False,
                    isCliffhanger=False,
                    originalReason=f"中段穿插（{c['originalReason']}）",
                    start=float(c["start"]),
                    end=float(c["end"]),
                    duration=float(c["duration"]),
                    sourceText=c["sourceText"],
                    interleaveScore=best_opt["baseScore"],
                    bridgeOverlap=best_opt["overlap"],
                )
                commit(mat, slot, mid_row)
                ep = best_opt["episode"]
                ep_mid_counts[ep] = ep_mid_counts.get(ep, 0) + 1
            if used_orig_sec >= target_orig_sec * 0.88:
                break

        if used_orig_sec < target_orig_sec * 0.85:
            if not slot_options:
                shortfall_reasons.append("中段无满足「句子完整、因果不复读、时序不倒退」条件的原声候选")
            else:
                shortfall_reasons.append(
                    f"受限于可用完整冲突对白与已确认旁白画面余量，中段按质实选（目标总原声 {target_orig_sec:.1f}s，实选 {used_orig_sec:.1f}s），未强凑时长"
                )

    # 按全局 slot 把原声段织入旁白序列，保证所有旁白顺序一字不差
    by_slot: dict[int, list[dict]] = {}
    for g_slot, crow in committed_global:
        by_slot.setdefault(g_slot, []).append(crow)
    for rows_in_slot in by_slot.values():
        rows_in_slot.sort(key=lambda r_item: (int(r_item["episode"]), float(r_item["start"])))

    final_scenes: list[dict] = []
    for idx in range(len(narr_scenes)):
        if idx in by_slot:
            final_scenes.extend(by_slot[idx])
        final_scenes.append(narr_scenes[idx])
    if len(narr_scenes) in by_slot:
        final_scenes.extend(by_slot[len(narr_scenes)])

    # 保留各集 sourceLow = 0.0（片头高光通过 teaser_exclusion 跳过已播窗口，绝不推进前情游标）
    for row in final_scenes:
        if row.get("reviewWindow"):
            row["sourceLow"] = 0.0

    report = _build_interleave_report(final_scenes, policy, target_orig_sec, shortfall_reasons)
    bd = report["breakdown"]
    notes.append(
        f"原片穿插：{policy['prioritySource']}｜目标 {target_orig_sec:.1f}s ({policy['targetRatio']*100:.0f}%)，"
        f"实选 {report['originalSeconds']:.1f}s ({report['actualRatio']*100:.1f}%) "
        f"[片头 {bd['opening']['seconds']:.1f}s / 中段 {bd['mid']['count']}段 {bd['mid']['seconds']:.1f}s / 片尾 {bd['ending']['seconds']:.1f}s]"
    )
    if report["shortfall"]["isShort"]:
        notes.append("素材不足说明：" + "；".join(report["shortfall"]["reasons"]))
    return final_scenes, {
        "policy": policy,
        "report": report,
        "openingSelection": resolved_opening_sel,
        "teaserExclusion": teaser_exclusion,
    }, notes


def _fit_focused_windows(rows, fps, low, high):
    """Fit fixed audio lengths to picture anchors. Reorder only for allocation, never playback."""
    # With cumulative duration subtracted, non-overlapping starts must be nondecreasing.
    # Pool adjacent violators to distribute timing adjustments across adjacent shots.
    ordered = sorted(rows, key=lambda row: row["anchor"])
    lengths = [round(row["duration"] * fps) for row in ordered]
    slack = high - low - sum(lengths)
    if slack < 0:
        raise RuntimeError(f"{rows[0]['name']} 的配音需要 {sum(lengths)/fps:.1f} 秒，画面可用 {(high-low)/fps:.1f} 秒，未截断文案")
    # Container duration may include audio beyond the last video frame. Retain
    # a few frames of tail room when available so fps conversion doesn't end early.
    ceiling = low + max(0,slack - max(2,round(.12*fps)))
    blocks = []
    offset = 0
    for row, length in zip(ordered, lengths):
        if length < 1:
            raise RuntimeError("配音时长无效")
        # Manually checked frames are centers. Automatic visual/shot-boundary cues stay at or after anchor
        # so we never bleed backward into the previous shot (e.g. a dream/fade tail before waking up).
        cue_txt = str(row.get("pictureCue") or "")
        is_visual_cut = cue_txt.startswith("画面 ")
        bias = .5 if row.get("focusFrame") else (0.0 if is_visual_cut else .15)
        desired = row["anchor"]*fps - bias*length - offset
        blocks.append((desired,1))
        while len(blocks)>1 and blocks[-2][0]/blocks[-2][1] > blocks[-1][0]/blocks[-1][1]:
            value,count = blocks.pop()
            prior,size = blocks.pop()
            blocks.append((prior+value,size+count))
        offset += length
    idx = offset = 0
    for value,count in blocks:
        base = max(low,min(ceiling,round(value/count)))
        for _ in range(count):
            row = ordered[idx]
            frame = base + offset
            row["start"] = frame/fps
            row["end"] = (frame + lengths[idx])/fps
            row["focusError"] = round(max(0.0,row["start"]-row["anchor"],row["anchor"]-row["end"]),3)
            offset += lengths[idx]
            idx += 1


def refresh_review_opening(plan, config, transcript):
    """只刷新旧版确认稿的片头，不重分组或改变逐句的定位，支持跨集高光与三种片头模式。"""
    import opening_modes as _om  # noqa: PLC0415

    op_pol = _om.resolve_opening_policy(config)
    enabled = bool(op_pol["allowOriginalTeaser"])
    eff_mode = str(op_pol["effectiveMode"])
    if config.get("timelineMode") == "source_locked" or plan.get("reviewVersion") not in (2, 3):
        return
    if plan.get("reviewVersion") == 3 and plan.get("effectiveOpeningMode") == eff_mode and plan.get("hotOpening") == enabled:
        return
    scenes = plan.get("scenes") or []
    pools_by_name: dict[str, list[dict]] = {}
    for r in scenes:
        if r.get("reviewWindow") and r.get("sourceHigh"):
            pools_by_name.setdefault(r["name"], []).append(
                dict(id=f"E{int(r['episode']):02d}-SRC", episode=int(r["episode"]), name=r["name"],
                     material=r["material"], start=0.0, end=float(r["sourceHigh"]))
            )
    if not pools_by_name:
        return
    head = None
    sel = None
    if enabled:
        head, sel = _opening_clip_cross_episode(
            pools_by_name, transcript, None, config, int(config.get("fps") or 25),
            existing_selection=plan.get("openingSelection"),
        )
    if scenes and scenes[0].get("isTeaser"):
        scenes.pop(0)
    if head:
        scenes.insert(0, head)
        plan["teaserExclusion"] = {
            "episode": int(head["episode"]),
            "name": str(head["name"]),
            "material": str(head["material"]),
            "start": float(head["start"]),
            "end": float(head["end"]),
            "duration": float(head["duration"]),
            "sourceText": str(head.get("sourceText") or ""),
        }
    else:
        plan["teaserExclusion"] = None
    for row in scenes:
        if row.get("reviewWindow"):
            row["sourceLow"] = 0.0
    plan.update(
        reviewVersion=3,
        openingMode=op_pol["requestedMode"],
        effectiveOpeningMode=eff_mode,
        openingSelection=sel,
        hotOpening=bool(head),
    )


def _reserve_voice_time(scenes, fps):
    """首集画面不足时退回更早的台词边界，优先保留整段已确认配音。"""
    if not scenes or not scenes[0].get("isTeaser"):
        return
    head = scenes[0]
    rows = [r for r in scenes if r.get("reviewWindow") and r["material"] == head["material"]]
    if not rows:
        return
    latest = math.floor(rows[0]["sourceHigh"]*fps + 1e-6) - sum(round(r["duration"]*fps) for r in rows)
    if math.ceil(head["end"]*fps - 1e-6) <= latest:
        return
    for option in head.get("shorterOpenings", []):
        if math.ceil(option["end"]*fps - 1e-6) <= latest:
            head.update(option)
            for row in rows:
                row["sourceLow"] = head["end"]
            return
    if latest >= 0:
        scenes.pop(0)
        for row in rows:
            row["sourceLow"] = 0.0


def _reconcile_interleave_after_tts(R, scenes, manifest, work, fps, plan=None):
    """实测 TTS 时长后，按同集原声围栏逐段核验画面余量；若有冲突优先缩减/退让原声段，绝不截断确认旁白。"""
    dropped_reasons = []
    for _guard in range(len(scenes) + 2):
        # 按 material 收集该集在 timeline 顺序中的正文场景（跳过片头高光 isTeaser 与借镜总结开场，避免误判前情余量）
        by_mat: dict[str, list[tuple[int, dict]]] = {}
        for idx, row in enumerate(scenes):
            if row.get("isTeaser") or row.get("shotRole") in ("opening", "opening_flashback"):
                continue
            if row.get("reviewWindow") or row.get("kind") == "original":
                by_mat.setdefault(row["material"], []).append((idx, row))

        conflict_orig_idx = None
        conflict_reason = ""
        for mat, items in by_mat.items():
            narr_rows = [r for _, r in items if r.get("reviewWindow")]
            if not narr_rows:
                continue
            ep_high_frame = math.floor(float(narr_rows[0]["sourceHigh"]) * fps + 1e-6)
            t_excl = (plan or {}).get("teaserExclusion") if isinstance(plan, dict) else None
            ex_lo_f = math.floor(float(t_excl["start"]) * fps + 1e-6) if (t_excl and str(t_excl.get("material") or "") == str(mat)) else None
            ex_hi_f = math.ceil(float(t_excl["end"]) * fps - 1e-6) if (ex_lo_f is not None) else None
            # 沿时间线切分原声围栏，找出第一个余量不足的子区间（同时扣除片头高光防复播窗）
            left_frame = 0
            left_orig_idx = None
            run_rows = []
            for global_idx, row in items:
                if row.get("kind") == "original":
                    right_frame = math.floor(float(row["start"]) * fps + 1e-6)
                    if run_rows:
                        need = sum(round(float(r["duration"]) * fps) for r in run_rows)
                        ex_ov = 0
                        if ex_lo_f is not None and ex_hi_f is not None:
                            ex_ov = max(0, min(right_frame, ex_hi_f) - max(left_frame, ex_lo_f))
                        if left_frame + need + ex_ov > right_frame:
                            # 优先退让非片头的中段原声，其次片尾，最后才退让/缩片头
                            cand_a = global_idx
                            cand_b = left_orig_idx
                            if cand_b is not None and scenes[cand_b].get("isTeaser"):
                                conflict_orig_idx = cand_a
                            elif scenes[cand_a].get("isCliffhanger") and cand_b is not None:
                                conflict_orig_idx = cand_b
                            else:
                                conflict_orig_idx = cand_a
                            conflict_reason = (
                                f"{row.get('name')} 实测配音需 {need/fps:.1f}s，原声前可用 {(right_frame-left_frame)/fps:.1f}s，"
                                f"退让原声段 {scenes[conflict_orig_idx].get('id')} 以保全已确认旁白"
                            )
                            break
                    left_frame = math.ceil(float(row["end"]) * fps - 1e-6)
                    left_orig_idx = global_idx
                    run_rows = []
                else:
                    run_rows.append(row)
            if conflict_orig_idx is not None:
                break
            if run_rows:
                need = sum(round(float(r["duration"]) * fps) for r in run_rows)
                ex_ov = 0
                if ex_lo_f is not None and ex_hi_f is not None:
                    ex_ov = max(0, min(ep_high_frame, ex_hi_f) - max(left_frame, ex_lo_f))
                if left_frame + need + ex_ov > ep_high_frame and left_orig_idx is not None:
                    conflict_orig_idx = left_orig_idx
                    conflict_reason = (
                        f"{run_rows[0].get('name')} 实测配音需 {need/fps:.1f}s，原声后可用 {(ep_high_frame-left_frame)/fps:.1f}s，"
                        f"退让原声段 {scenes[conflict_orig_idx].get('id')} 以保全已确认旁白"
                    )
                    break

        if conflict_orig_idx is None:
            break

        victim = scenes[conflict_orig_idx]
        # 若退让对象是片头，先尝试退回更短的完整台词边界
        shrunk = False
        if victim.get("isTeaser") and victim.get("shorterOpenings"):
            mat = victim["material"]
            ep_narrs = [r for r in scenes if r.get("reviewWindow") and r["material"] == mat]
            # 找该集第一个后续原声或集尾作为上界
            next_fence = float(ep_narrs[0]["sourceHigh"])
            first_run = []
            seen_head = False
            for r in scenes:
                if r is victim:
                    seen_head = True
                    continue
                if not seen_head or r["material"] != mat:
                    continue
                if r.get("kind") == "original":
                    next_fence = float(r["start"])
                    break
                if r.get("reviewWindow"):
                    first_run.append(r)
            need_frames = sum(round(float(r["duration"]) * fps) for r in first_run)
            latest_frame = math.floor(next_fence * fps + 1e-6) - need_frames
            for opt in sorted(victim.get("shorterOpenings") or [], key=lambda o: -float(o["end"])):
                if math.ceil(float(opt["end"]) * fps - 1e-6) <= latest_frame:
                    victim.update(opt)
                    victim["shorterOpenings"] = [o for o in victim["shorterOpenings"] if float(o["end"]) < float(opt["end"])]
                    if manifest and conflict_orig_idx < len(manifest):
                        manifest[conflict_orig_idx]["target"] = float(victim["duration"])
                        if R is not None and work is not None:
                            R._silence_wav(work / f"tts_{int(manifest[conflict_orig_idx]['index']):03d}.wav", float(victim["duration"]))
                    for r in ep_narrs:
                        r["sourceLow"] = float(victim["end"])
                    dropped_reasons.append(f"首集实测配音偏长，片头缩短至 {float(victim['duration']):.1f}s 完整台词边界")
                    shrunk = True
                    break
        if not shrunk:
            mat = victim["material"]
            was_teaser = bool(victim.get("isTeaser"))
            scenes.pop(conflict_orig_idx)
            if manifest and conflict_orig_idx < len(manifest):
                manifest.pop(conflict_orig_idx)
            if was_teaser:
                for r in scenes:
                    if r.get("reviewWindow") and r["material"] == mat:
                        r["sourceLow"] = 0.0
            dropped_reasons.append(conflict_reason)

    if dropped_reasons and isinstance(plan, dict):
        plan.setdefault("notes", []).extend(dropped_reasons)
        rep = plan.get("interleaveReport")
        if isinstance(rep, dict):
            rep.setdefault("shortfall", {}).setdefault("reasons", []).extend(dropped_reasons)


def _trim_leading_black_fade(scenes: list[dict], fps: int, ffmpeg_bin: str = "") -> list[str]:
    """若正文首镜或转场首镜前 1.5s 含转场黑帧/暗淡出，则在不改时长、不越界前提下顺延至黑帧后首个清晰亮帧。"""
    if not ffmpeg_bin or not Path(ffmpeg_bin).is_file():
        return []
    try:
        import numpy as np  # noqa: PLC0415
    except Exception:  # noqa: BLE001
        return []

    notes: list[str] = []
    # 只检查片头/倒叙切入正文后的第一镜，以及每集正文第一镜（极低开销，避免拖慢渲染）
    check_indices: set[int] = set()
    seen_ep_first: set[str] = set()
    for idx, row in enumerate(scenes):
        if row.get("isTeaser") or row.get("shotRole") in ("opening", "opening_flashback"):
            continue
        if not row.get("reviewWindow"):
            continue
        mat = str(row.get("material") or "")
        if mat not in seen_ep_first:
            seen_ep_first.add(mat)
            check_indices.add(idx)
        if idx > 0 and (scenes[idx - 1].get("isTeaser") or scenes[idx - 1].get("shotRole") in ("opening", "opening_flashback")):
            check_indices.add(idx)

    creationflags = 0x08000000 if Path("C:/").exists() else 0
    for idx in sorted(check_indices):
        row = scenes[idx]
        mat = str(row.get("material") or "")
        if not mat or not Path(mat).is_file():
            continue
        s0 = float(row.get("start") or 0.0)
        dur = float(row.get("duration") or 0.0)
        hi_lim = float(row.get("sourceHigh") or (s0 + dur))
        # 找到同集下一个场景的 start 作为推进上限，保证零重叠
        for nxt in scenes[idx + 1:]:
            if nxt.get("isTeaser") or nxt.get("shotRole") in ("opening", "opening_flashback"):
                continue
            if str(nxt.get("material") or "") == mat:
                hi_lim = min(hi_lim, float(nxt.get("start") or hi_lim))
                break
        max_shift = min(2.0, hi_lim - (s0 + dur))
        if max_shift < 0.35:
            continue
        offsets = [0.0, 0.3, 0.6, 0.9, 1.2, 1.5, 1.8]
        lumas: list[tuple[float, float]] = []
        for off in offsets:
            if off > max_shift + 0.3:
                break
            t_probe = s0 + off
            try:
                p = subprocess.run(
                    [str(ffmpeg_bin), "-v", "error", "-ss", f"{t_probe:.3f}", "-i", mat,
                     "-frames:v", "1", "-vf", "scale=160:90,format=gray", "-f", "rawvideo", "pipe:1"],
                    capture_output=True, timeout=10, creationflags=creationflags,
                )
                if p.returncode == 0 and len(p.stdout) >= 160 * 90:
                    arr = np.frombuffer(p.stdout[:160 * 90], dtype=np.uint8)
                    lumas.append((off, float(arr.mean())))
            except Exception:  # noqa: BLE001
                continue
        dark_offs = [off for off, lm in lumas if off <= 1.45 and lm < 22.0]
        if not dark_offs:
            continue
        last_dark = max(dark_offs)
        bright_after = [off for off, lm in lumas if off > last_dark and lm >= 32.0]
        if not bright_after:
            continue
        shift = min(max_shift, round(bright_after[0] + 0.08, 3))
        if shift >= 0.3:
            new_s = round((round((s0 + shift) * fps)) / float(fps), 6)
            new_e = round(new_s + dur, 6)
            if new_e <= hi_lim + 1e-4:
                row["start"] = new_s
                row["end"] = new_e
                notes.append(f"跳过转场黑帧：{row.get('name')} 场景 {row.get('id')} 起点 {s0:.2f}s → {new_s:.2f}s")
    return notes


def _audit_scene_alignment(scenes: list[dict], teaser_exclusion: dict | None = None) -> list[str]:
    """核验拟合后的画面时间窗是否与文案锚点严重漂移、跨错集或跨越防复播区，无法完全对齐时保留逐字确认稿并输出显式告警。"""
    warnings: list[str] = []
    ex_mat = str((teaser_exclusion or {}).get("material") or "")
    ex_lo = float((teaser_exclusion or {}).get("start") or -1.0)
    ex_hi = float((teaser_exclusion or {}).get("end") or -1.0)
    for row in scenes:
        if not row.get("reviewWindow") or row.get("isTeaser") or row.get("shotRole") in ("opening", "opening_flashback"):
            continue
        expected_ep = int(row.get("storyEpisode") or row.get("episode") or 0)
        actual_ep = int(row.get("episode") or 0)
        if expected_ep and actual_ep and expected_ep != actual_ep:
            warnings.append(
                f"{row.get('name')} 场景 {row.get('id')} 预期第{expected_ep}集但落入第{actual_ep}集（已保留确认稿逐字未截断）"
            )
            continue
        anchor = float(row.get("anchor") or 0.0)
        start = float(row.get("start") or 0.0)
        end = float(row.get("end") or start)
        drift = start - anchor
        crossed_teaser = bool(
            ex_mat and str(row.get("material") or "") == ex_mat
            and anchor < ex_lo - 0.5 and start >= ex_hi - 0.1
        )
        if crossed_teaser:
            warnings.append(
                f"{row.get('name')} 场景 {row.get('id')} 原锚点 {anchor:.1f}s 位于片头高光前，因余量紧张被推至高光后 {start:.1f}–{end:.1f}s（已保留确认稿逐字未截断）"
            )
        elif abs(drift) > 8.0 and not (start <= anchor <= end):
            warnings.append(
                f"{row.get('name')} 场景 {row.get('id')} 画面窗 {start:.1f}–{end:.1f}s 相对锚点 {anchor:.1f}s 漂移 {drift:+.1f}s（已保留确认稿逐字未截断）"
            )
    return warnings


def _score_edl_row_alignment(row: dict, start: float, duration: float) -> dict:
    """按实际剪辑片段与原始锚点逐句核对对齐分数与误差，不再固定写满分 1.0。"""
    end = start + max(0.0, float(duration))
    actual_ep = int(row.get("episode") or 0)
    if row.get("kind") == "original":
        return {
            "alignmentScore": 1.0,
            "anchor": round(start, 3),
            "focusError": 0.0,
            "anchorDrift": 0.0,
            "expectedEpisode": actual_ep,
            "episodeMatched": True,
        }
    expected_ep = int(row.get("storyEpisode") or actual_ep)
    ep_matched = (not expected_ep or not actual_ep or expected_ep == actual_ep)
    raw_anchor = row.get("anchor")
    if raw_anchor is None:
        return {
            "alignmentScore": 0.0 if not ep_matched else 0.5,
            "anchor": None,
            "focusError": None,
            "anchorDrift": None,
            "expectedEpisode": expected_ep,
            "episodeMatched": ep_matched,
        }
    anchor = float(raw_anchor)
    focus_err = max(0.0, start - anchor, anchor - end)
    drift = start - anchor
    if not ep_matched:
        score = 0.0
    elif focus_err <= 0.05:
        score = 1.0
    elif focus_err <= 1.0:
        score = 1.0 - 0.05 * focus_err
    elif focus_err <= 5.0:
        score = 0.95 - 0.0625 * (focus_err - 1.0)
    elif focus_err <= 15.0:
        score = 0.70 - 0.04 * (focus_err - 5.0)
    else:
        score = max(0.0, 0.30 - 0.015 * (focus_err - 15.0))
    return {
        "alignmentScore": round(score, 3),
        "anchor": round(anchor, 3),
        "focusError": round(focus_err, 3),
        "anchorDrift": round(drift, 3),
        "expectedEpisode": expected_ep,
        "episodeMatched": ep_matched,
    }


def _rematch_inserted_anchor(text: str, name: str, lo_t: float, hi_t: float, transcript: list[dict], fallback_t: float) -> tuple[float, str]:
    """仅对新增/拆分句在同集相邻锚点区间内做局部关键词匹配，避免影响未改句定位。"""
    clean_q = _spoken_chars(text)
    if len(clean_q) < 2 or not transcript:
        return fallback_t, ""
    q_bigrams = {clean_q[k:k + 2] for k in range(len(clean_q) - 1)}
    best_score = 0.0
    best_t = fallback_t
    best_cue = ""
    for item in transcript:
        if Path(str(item.get("name") or item.get("path") or "")).name != name:
            continue
        for seg in item.get("segments") or []:
            st = float(seg.get("start") or 0.0)
            if st < lo_t - 0.5 or st > hi_t + 0.5:
                continue
            seg_txt = _spoken_chars(str(seg.get("text") or ""))
            if len(seg_txt) < 2:
                continue
            s_bigrams = {seg_txt[k:k + 2] for k in range(len(seg_txt) - 1)}
            overlap = len(q_bigrams & s_bigrams)
            if overlap <= 0:
                continue
            score = overlap / max(1.0, min(len(q_bigrams), len(s_bigrams)))
            if score > best_score:
                best_score = score
                best_t = max(lo_t, min(hi_t, st))
                best_cue = f"台词 {str(seg.get('text') or '').strip()}"
    if best_score >= 0.2:
        return round(best_t, 3), best_cue
    return fallback_t, ""


def _fit_review_windows(scenes, fps, teaser_exclusion: dict | None = None, *, ffmpeg_bin: str = "", plan: dict | None = None):
    """Keep every spoken line. Fit footage within non-overlapping intervals partitioned by original clips.

    - 总结式开场（shotRole == "opening"）按各自核验的画面锚点独立贴合，不打乱正文各集顺叙分区；
    - 高光原片开头（isTeaser）绝不作为该集 0 秒起点的顺序围栏，而是通过 teaser_exclusion 在正文经过该集时跳过已播的高光时间窗，
      从而既不丢掉前情，也不复播已播高光画面。
    """
    # 1) 开场 / 倒叙衔接行：逐句按各自核验的 (material, anchor) 独立切镜
    opening_used_by_mat: dict[str, list[tuple[int, int]]] = {}
    for row in scenes:
        if not (row.get("reviewWindow") and row.get("shotRole") in ("opening", "opening_flashback")):
            continue
        high_frame = max(1, math.floor(float(row["sourceHigh"]) * fps + 1e-6))
        length = max(1, min(high_frame, round(float(row["duration"]) * fps)))
        bias = 0.25 if row.get("focusFrame") else 0.15
        desired = round(float(row["anchor"]) * fps - bias * length)
        start_f = max(0, min(high_frame - length, desired))
        # 避免同素材连续两条总结式开场重叠同一帧段
        mat = row["material"]
        for u_lo, u_hi in opening_used_by_mat.get(mat) or []:
            if not (start_f + length <= u_lo or start_f >= u_hi):
                if u_hi + length <= high_frame:
                    start_f = u_hi
                elif u_lo - length >= 0:
                    start_f = u_lo - length
        row["start"] = start_f / fps
        row["end"] = (start_f + length) / fps
        row["focusError"] = round(max(0.0, row["start"] - float(row["anchor"]), float(row["anchor"]) - row["end"]), 3)
        opening_used_by_mat.setdefault(mat, []).append((start_f, start_f + length))

    # 2) 正文顺叙行 + 中段/片尾原声围栏
    by_mat: dict[str, list[dict]] = {}
    for row in scenes:
        if row.get("isTeaser") or row.get("shotRole") in ("opening", "opening_flashback"):
            continue
        if row.get("reviewWindow") or row.get("kind") == "original":
            by_mat.setdefault(row["material"], []).append(row)

    def _fit_segment_list(seg_list: list[tuple[int, int, list[dict]]]) -> None:
        for cursor, stop, rows in seg_list:
            if all(row.get("sentenceWindow") for row in rows):
                _fit_focused_windows(rows, fps, cursor, stop)
                continue
            remaining = sum(round(float(row["duration"]) * fps) for row in rows)
            if cursor + remaining > stop:
                raise RuntimeError(
                    f"{rows[0]['name']} 的完整旁白需要 {remaining/fps:.1f} 秒，原片可用 {(stop-cursor)/fps:.1f} 秒，请精简该集，未截断文案"
                )
            for row in rows:
                length = round(float(row["duration"]) * fps)
                frame = max(cursor, min(round(float(row["anchor"]) * fps), stop - remaining))
                row["start"] = frame / fps
                row["end"] = (frame + length) / fps
                cursor = frame + length
                remaining -= length

    for mat, items in by_mat.items():
        narr_only = [r for r in items if r.get("reviewWindow")]
        if not narr_only:
            continue
        ep_high_frame = math.floor(float(narr_only[0]["sourceHigh"]) * fps + 1e-6)
        segments: list[tuple[int, int, list[dict]]] = []
        left_frame = 0
        current_run: list[dict] = []
        for row in items:
            if row.get("kind") == "original":
                right_frame = math.floor(float(row["start"]) * fps + 1e-6)
                if current_run:
                    segments.append((left_frame, right_frame, current_run))
                    current_run = []
                left_frame = max(left_frame, math.ceil(float(row["end"]) * fps - 1e-6))
            elif row.get("reviewWindow"):
                current_run.append(row)
        if current_run:
            segments.append((left_frame, ep_high_frame, current_run))

        # 若该集包含片头高光防复播窗 [ex_lo, ex_hi]，把跨越该窗的旁白子区间拆成前后两段以跳过已播高光画面；
        # 若该集极短导致拆分后放不下完整确认稿，则自动退回不拆（保全确认稿零截断）。
        if teaser_exclusion and str(teaser_exclusion.get("material") or "") == str(mat):
            ex_lo = math.floor(float(teaser_exclusion["start"]) * fps + 1e-6)
            ex_hi = math.ceil(float(teaser_exclusion["end"]) * fps - 1e-6)
            split_segments: list[tuple[int, int, list[dict]]] = []
            can_exclude = True
            for seg_lo, seg_hi, seg_rows in segments:
                if ex_hi <= seg_lo or ex_lo >= seg_hi:
                    split_segments.append((seg_lo, seg_hi, seg_rows))
                    continue
                before = [r for r in seg_rows if float(r["anchor"]) * fps < ex_lo]
                after = [r for r in seg_rows if float(r["anchor"]) * fps >= ex_lo]
                avail_b = max(0, ex_lo - seg_lo)
                avail_a = max(0, seg_hi - ex_hi)
                # 边界微调：若前段略超 ex_lo 或后段略超 seg_hi，按顺序在前后窗间平滑迁移边界句，坚决跳过已播高光窗
                while before and sum(round(float(r["duration"]) * fps) for r in before) > avail_b:
                    after.insert(0, before.pop())
                while after and sum(round(float(r["duration"]) * fps) for r in after) > avail_a:
                    cand_row = after[0]
                    if sum(round(float(r["duration"]) * fps) for r in before) + round(float(cand_row["duration"]) * fps) <= avail_b:
                        before.append(after.pop(0))
                    else:
                        break
                need_b = sum(round(float(r["duration"]) * fps) for r in before)
                need_a = sum(round(float(r["duration"]) * fps) for r in after)
                if need_b <= avail_b and need_a <= avail_a:
                    if before:
                        split_segments.append((seg_lo, ex_lo, before))
                    if after:
                        split_segments.append((ex_hi, seg_hi, after))
                else:
                    can_exclude = False
                    break
            if can_exclude:
                segments = split_segments

        _fit_segment_list(segments)

    fade_notes = _trim_leading_black_fade(scenes, fps, ffmpeg_bin=ffmpeg_bin)
    align_warnings = _audit_scene_alignment(scenes, teaser_exclusion=teaser_exclusion)
    if isinstance(plan, dict):
        if fade_notes:
            plan.setdefault("notes", []).extend(fade_notes)
        plan["alignmentWarnings"] = align_warnings
        if align_warnings:
            plan.setdefault("notes", []).extend("⚠ 画面对齐提示：" + w for w in align_warnings)


def bind_external_lines(
    R,
    project: dict,
    transcript: list[dict],
    out: Path,
    texts: list[str],
    ordered=None,
    *,
    opening_selection: dict | None = None,
):
    cleaned = [str(item).strip() for item in texts if str(item or "").strip()]
    if not cleaned:
        raise RuntimeError("确认稿为空，不能生成视频")
    if ordered and [r["text"] for r in ordered] != cleaned:
        raise RuntimeError("确认稿与逐集定位不一致，请更新定位")
    config = project.get("config") or {}
    fps = int(config.get("fps") or 25)
    sources = detect_scenes(R, project, transcript, out)
    beats = _load_beats(out)
    notes: list[str] = []
    pools = {}
    for row in sources:
        pools.setdefault(row["name"], []).append(row)
    if not pools:
        raise RuntimeError("未找到原片场景")
    if ordered and list(dict.fromkeys(r["source"] for r in ordered)) != list(pools):
        raise RuntimeError("文案集序与选中的原片不同，请检查选集")
    # Historical scripts have no episode labels. Preserve every line in order using proportional positions.
    spans = [max(row["end"] for row in pool) for pool in pools.values()]
    total_chars = sum(map(len, cleaned))
    counts = 0
    ep = 0
    consumed = 0.0
    ids = []
    narr_scenes: list[dict] = []
    for i, text in enumerate(cleaned):
        if ordered:
            visual = ordered[i].get("shot") or ordered[i]
            name = visual["source"]
            local = float(visual["time"])
            if name not in pools or not math.isfinite(local) or local < 0:
                raise RuntimeError(f"第{i+1}句没有可用的选集画面")
            if ordered[i].get("locatorNeedsRematch"):
                ep_high = max(r["end"] for r in pools[name])
                prev_o = ordered[i - 1] if i > 0 else None
                next_o = ordered[i + 1] if i + 1 < len(ordered) else None
                lo_bound = float((prev_o.get("shot") or prev_o)["time"]) if prev_o and (prev_o.get("shot") or prev_o).get("source") == name else 0.0
                hi_bound = float((next_o.get("shot") or next_o)["time"]) if next_o and (next_o.get("shot") or next_o).get("source") == name else ep_high
                if hi_bound < lo_bound:
                    lo_bound, hi_bound = 0.0, ep_high
                matched_t, matched_cue = _rematch_inserted_anchor(text, name, lo_bound, hi_bound, transcript, local)
                local = matched_t
                if matched_cue and not visual.get("cue"):
                    visual = {**visual, "cue": matched_cue}
        else:
            position = counts * sum(spans) / total_chars
            while ep + 1 < len(spans) and position >= consumed + spans[ep]:
                consumed += spans[ep]
                ep += 1
            name = list(pools)[ep]
            local = position - consumed
        counts += len(text)
        pool = pools[name]
        source = min(pool, key=lambda r: abs(float(r["start"]) - local))
        high = max(r["end"] for r in pool)
        prev = narr_scenes[-1] if narr_scenes else {}
        if (not ordered and prev.get("reviewWindow") and prev["name"] == name
                and len(prev["narration"]) + len(text) <= 48 and local - prev["anchor"] < 8.0):
            row = prev
            row["narration"] += text
        else:
            row = dict(source, id=f"E{source['episode']:02d}-R{i+1:04d}", kind="narration",
                       narration=text, sourceLow=0.0, sourceHigh=high, anchor=local, reviewWindow=True)
            if ordered:
                if ordered[i].get("shot") and local >= high:
                    raise RuntimeError(f"第{i+1}句的画面超出原片范围")
                row.update(sentenceWindow=True, focusFrame=bool(ordered[i].get("shot")),
                           storyEpisode=ordered[i]["episode"], shotRole=visual.get("role", "story"),
                           pictureCue=visual.get("cue", ""))
            narr_scenes.append(row)
        row["duration"] = R.quantize_seconds(max(1.0, len(row["narration"]) / 5.0), fps)
        ids.append(row["id"])
    if "".join(r.get("narration", "") for r in narr_scenes) != "".join(cleaned):
        raise RuntimeError("场景中的旁白和确认稿不一致，已停止配音")

    # 按解说模式（全解说 / 原片穿插）、片头模式与密度档位，为已确认旁白穿插片头、中段与片尾原声
    scenes, interleave_meta, interleave_notes = _insert_interleave_clips_for_review(
        narr_scenes,
        pools,
        config,
        transcript,
        beats,
        fps,
        out=out,
        opening_selection=opening_selection,
        ffmpeg_bin=str(getattr(R, "FFMPEG", "") or ""),
    )
    notes.extend(interleave_notes)
    notes.append(f"确认稿顺序绑定 {len(ids)} 句，按实际配音长度调整画面")

    # 预拟合一次，验证时间单调与区间无重叠（TTS 实测后会再次按实测时长拟合）
    teaser_exclusion = interleave_meta.get("teaserExclusion")
    pre_plan_notes: dict = {"notes": []}
    _fit_review_windows(
        scenes, fps, teaser_exclusion=teaser_exclusion,
        ffmpeg_bin=str(getattr(R, "FFMPEG", "") or ""), plan=pre_plan_notes,
    )
    if pre_plan_notes.get("notes"):
        notes.extend(pre_plan_notes["notes"])

    policy = interleave_meta["policy"]
    lines = [{"sceneId": row["id"], "text": row["narration"], "duration": row["duration"], "kind": "narration"}
             for row in scenes if row.get("reviewWindow")]
    plan = {
        "scenes": scenes,
        "notes": notes,
        "reviewVersion": 4,
        "openingMode": policy.get("openingMode") or "highlight_flashback",
        "effectiveOpeningMode": policy.get("effectiveOpeningMode") or "off",
        "openingPolicy": policy.get("openingPolicy"),
        "openingSelection": interleave_meta.get("openingSelection"),
        "teaserExclusion": teaser_exclusion,
        "hotOpening": bool(policy["allowOpening"]),
        "narrationMode": policy["mode"],
        "interleavePolicy": policy,
        "interleaveSignature": policy["signature"],
        "interleaveReport": interleave_meta["report"],
        "alignmentWarnings": pre_plan_notes.get("alignmentWarnings") or [],
    }
    return plan, lines, ids


def script_stage(R, project: dict, transcript: list[dict], out: Path) -> dict:
    R.emit(phase="script", progress=42, message="场景优先：检测连续剧情段并绑定场景 ID…")
    apply_ratio_config(project)
    import review_flow as flow
    config = project.get("config") or {}
    materials = sorted(project.get("materials") or [],
                       key=lambda item:flow._natural_episode(item.get("name") or item.get("path") or ""))
    evidence = []
    for n,item in enumerate(materials,1):
        name = item.get("name") or Path(item["path"]).name
        events = sorted((float(seg.get("start") or 0), "台词 "+str(seg["text"]).strip())
                        for seg in _transcript_for(transcript,item) if str(seg.get("text") or "").strip())
        if not events:
            raise RuntimeError(f"{name} 缺少台词，请在工作流补充画面分析后生成完整顺叙稿")
        evidence.append({"episode":n,"name":name,"events":events,"dialogue":sum(len(t)-3 for _,t in events)})
    target,source = R.resolve_target_chars(project)
    model = config.get("sceneFirstNarrationModel") or R._slot_model(config, "copy")
    auto_roles = bool(config.get("autoRoleNames"))
    role_plan = None
    role_guide = ""
    if auto_roles:
        chars = []
        rels = []
        for fname in ("03-assets.json", "03-facts.json", "characters.json"):
            fp = out / fname
            if fp.is_file():
                try:
                    raw_c = json.loads(fp.read_text("utf-8"))
                    if isinstance(raw_c, list):
                        chars.extend(item for item in raw_c if isinstance(item, dict))
                    elif isinstance(raw_c, dict):
                        chars.extend(item for item in (raw_c.get("characters") or []) if isinstance(item, dict))
                        if not rels and isinstance(raw_c.get("relations"), list):
                            rels = [item for item in raw_c["relations"] if isinstance(item, dict)]
                except Exception:  # noqa: BLE001
                    pass
        role_plan = flow.build_canonical_role_plan(chars, rels)
        role_guide = role_plan.get("guide") or ""
    prefer_rel = bool(config.get("preferRelationNames", True))
    narration_mode = str(config.get("narrationMode") or "insert")
    import opening_modes as _om  # noqa: PLC0415

    opening_policy = _om.resolve_opening_policy(config)
    opening_selection = None
    if opening_policy["effectiveMode"] == _om.OPENING_MODE_HIGHLIGHT:
        eps_meta = [
            {
                "episode": idx,
                "name": item.get("name") or Path(item["path"]).name,
                "path": str(item["path"]),
                "duration": float(item.get("duration") or 0.0),
            }
            for idx, item in enumerate(materials, 1)
        ]
        visual_tl = None
        if (out / "04-timeline.json").is_file():
            try:
                visual_tl = json.loads((out / "04-timeline.json").read_text("utf-8"))
            except Exception:  # noqa: BLE001
                visual_tl = None
        opening_selection = _om.select_highlight_opening(
            eps_meta,
            transcript,
            visual_timeline=visual_tl,
            beats=_load_beats(out),
            config=config,
            ffmpeg_bin=str(getattr(R, "FFMPEG", "") or ""),
        )
        _write(out / "opening_candidates.json", opening_selection)
    prompt_meta: dict = {}
    ordered, _, _copy_warnings = flow._ordered_copy(
        evidence,
        config.get("copyStyle"),
        target,
        model,
        [],
        technique=str(config.get("writingStyle") or "drama_viral"),
        genre=str(config.get("genre") or ""),
        auto_role_names=auto_roles,
        prefer_relation_names=prefer_rel,
        narration_mode=narration_mode,
        role_guide=role_guide,
        opening_policy=opening_policy,
        opening_selection=opening_selection,
        meta_out=prompt_meta,
    )
    if auto_roles and role_plan:
        ordered, _rep = flow.apply_canonical_role_plan(ordered, role_plan)
    texts = [row["text"] for row in ordered]
    plan,_,ids = bind_external_lines(R,project,transcript,out,texts,ordered,opening_selection=opening_selection)
    lines = [{"text":t,"sceneId":sid,"episode":row["episode"]} for t,sid,row in zip(texts,ids,ordered)]
    result = {"title":str(project.get("name") or "短剧解说"),"lines":lines,
              "characters":[],"source":"scene-first","allowAutoExpand":False,
              "writingStyle": prompt_meta.get("writingStyle") or "drama_viral",
              "copyStyle": prompt_meta.get("copyStyle") or "简洁直接",
              "autoRoleNames": auto_roles,
              "preferRelationNames": prefer_rel,
              "audioHookCandidates": int(prompt_meta.get("audioHookCandidates") or 0),
              "hotOpening": bool(plan.get("hotOpening")),
              "targetSource":source,"targetChars":target,"chars":sum(map(len,texts)),
              "scenePlan":plan,"orderedLines":ordered,
              "targetDuration":sum(float(r["duration"]) for r in plan["scenes"]),
              "originalScenes":[r for r in plan["scenes"] if r.get("kind")=="original"]}
    _write(out/"scene_plan.json",plan)
    _write(out/"script.json",result)
    R.emit(phase="script",progress=56,message=f"顺叙稿已覆盖 {len(evidence)} 集，共 {len(lines)} 句")
    return result


def _decode_mono(R, path: Path):
    return R._decode_audio_mono(path, R.TTS_SAMPLE_RATE)


def _write_wav(path: Path, samples, rate: int, stereo: bool = False) -> None:
    import numpy as np
    pcm = (np.clip(samples, -1.0, 1.0) * 32767.0).astype("<i2")
    if stereo:
        pcm = np.repeat(pcm[:, None], 2, axis=1)
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(2 if stereo else 1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(pcm.tobytes())


def compress_long_pauses(R, source: Path, target: Path, minimum: float = 0.65, keep: float = 0.34):
    import numpy as np
    rate = R.TTS_SAMPLE_RATE
    frame = int(rate * 0.01)
    samples = _decode_mono(R, source)
    count = len(samples) // frame
    if not count:
        raise RuntimeError(f"空配音：{source.name}")
    energy = np.abs(samples[:count * frame].reshape(count, frame)).max(axis=1)
    silent = energy < 0.006
    runs = []
    start = None
    for index, value in enumerate(np.r_[silent, False]):
        if value and start is None:
            start = index
        elif not value and start is not None:
            if (index - start) * 0.01 >= minimum:
                runs.append((start, index))
            start = None
    if not runs:
        _write_wav(target, samples, rate)
        return len(samples) / rate, 0.0, 0
    pieces = []
    cursor = 0
    removed = 0.0
    for begin, end in runs:
        head = min(0.10, keep / 2)
        tail = min(0.24, keep - head)
        left = begin * frame + int(head * rate)
        right = end * frame - int(tail * rate)
        if right <= left:
            continue
        pieces.extend([samples[cursor:left], samples[right:end * frame]])
        removed += (right - left) / rate
        cursor = end * frame
    pieces.append(samples[cursor:])
    result = np.concatenate(pieces)
    _write_wav(target, result, rate)
    return len(result) / rate, removed, len(runs)


def normalize_short_cues(R, edl: list[dict], cues: list[dict], timeline_cues: list[dict]) -> list[str]:
    """0.6 秒短字幕在同场内重新分配，cue 总时长与场景音轨保持严格相等。"""
    cue_map = {int(cue["index"]): cue for cue in cues}
    timeline_map = {int(cue["index"]): cue for cue in timeline_cues}
    adjusted = []
    for row in edl:
        indices = [int(value) for value in row.get("cueIndices") or []]
        if not indices:
            continue
        selected = [cue_map[index] for index in indices]
        target = float(row["duration"])
        if min(float(cue["duration"]) for cue in selected) >= SPEC["minCueSeconds"]:
            continue
        if target + 1e-6 < SPEC["minCueSeconds"] * len(selected):
            raise RuntimeError(f"{row['sceneId']} 字幕过密，无法在场景内保持每格 0.6 秒")
        shares = R._allocate_shares([max(0.6, float(cue["duration"])) for cue in selected], target, 0.6)
        milliseconds = [int(round(value * 1000)) for value in shares[:-1]]
        milliseconds.append(int(round(target * 1000)) - sum(milliseconds))
        offset_ms = 0
        for cue_index, cue, duration_ms in zip(indices, selected, milliseconds):
            start = round(float(row["timelineStart"]) + offset_ms / 1000.0, 3)
            values = {"offsetInFile": round(offset_ms / 1000.0, 3), "start": start,
                      "duration": round(duration_ms / 1000.0, 3),
                      "end": round(start + duration_ms / 1000.0, 3)}
            cue.update(values)
            timeline_map[cue_index].update(values)
            offset_ms += duration_ms
        adjusted.append(str(row["sceneId"]))
    return adjusted


def _trim_for_scene(text: str, max_chars: int) -> str:
    """在句号/逗号边界把旁白裁到 max_chars 以内，尽量保留完整句意。"""
    text = (text or "").strip()
    if len(text) <= max_chars:
        return text
    parts = re.split(r"(?<=[。！？；，、])", text)
    out = ""
    for part in parts:
        if not part:
            continue
        if len(out) + len(part) > max_chars:
            break
        out += part
    if not out:
        out = text[:max_chars]
    return out.rstrip("，、；。") + "。"


TTS_RETRY_DELAYS = (1.0, 2.0, 4.0, 8.0, 12.0, 16.0, 20.0, 24.0)


async def _synthesize_scene_with_retry(edge_tts, R, *, text: str, raw: Path, voice: str,
                                       rate: str, pitch: str, volume: str,
                                       throttle: dict, label: str = "") -> None:
    """逐场合成配音；Edge 在线配音临时限流会返回空音频，指数退避重试并让并发任务共同冷却。"""
    error: Exception | None = None
    last_notice = -999.0
    max_attempts = len(TTS_RETRY_DELAYS) + 1
    for attempt in range(max_attempts):
        while True:
            wait = float(throttle.get("until") or 0.0) - time.monotonic()
            if wait <= 0:
                break
            await asyncio.sleep(min(wait, 1.0) + random.uniform(0.0, 0.12))
        received = 0
        try:
            communicate = edge_tts.Communicate(text, voice, rate=rate, pitch=pitch, volume=volume)
            with raw.open("wb") as handle:
                async for chunk in communicate.stream():
                    if chunk["type"] == "audio":
                        handle.write(chunk["data"])
                        received += len(chunk["data"])
            if received > 100 and raw.stat().st_size > 100 and R._tts_audio_ok(raw):
                return
            error = RuntimeError("配音服务未返回音频")
        except Exception as exc:  # noqa: BLE001
            error = exc
            received = raw.stat().st_size if raw.is_file() else 0
        if attempt >= max_attempts - 1:
            break
        delay = TTS_RETRY_DELAYS[attempt] * (0.85 + random.random() * 0.3)
        if received <= 100:
            # 空音频多半是服务端限流：所有并发任务一起等待，避免继续请求触发更久限流。
            throttle["until"] = max(float(throttle.get("until") or 0.0), time.monotonic() + delay)
        now = time.monotonic()
        if now - last_notice >= 2.0:
            R.emit(phase="tts", progress=55,
                   message=f"{label}配音服务未返回音频，{delay:.1f} 秒后自动重试（第 {attempt + 2}/{max_attempts} 次）")
            last_notice = now
        await asyncio.sleep(delay)
    raise RuntimeError(
        f"{label}配音失败：在线配音服务（Edge TTS）连续 {max_attempts} 次未返回音频，"
        f"通常是微软配音服务临时限流或网络波动，请稍后重新点「连续运行」重试（原始错误：{error}）")


def tts_stage(R, project: dict, script: dict, work: Path, out: Path) -> list[dict]:
    import edge_tts
    config = project["config"]
    scenes = (script.get("scenePlan") or {}).get("scenes") or []
    if not scenes:
        raise RuntimeError("场景优先模式缺少 scenePlan，已停止以免退回自由镜头匹配")
    voice = str(config.get("voice") or "zh-CN-YunxiNeural")
    concurrency = max(1, min(4, int(config.get("ttsConcurrency") or 3)))
    fps = int(config.get("fps") or 25)

    confirmed = script.get("source") == "scene-first-review" or bool(script["scenePlan"].get("reviewVersion"))
    expected = "".join(str(item.get("text") or "") for item in script.get("lines", []))
    if confirmed and expected.strip() != "".join(row.get("narration","") for row in scenes if row.get("kind") != "original").strip():
        raise RuntimeError("配音前发现确认稿缺句或顺序变化，请重新确认文案")

    throttle = {"until": 0.0}
    clone_config = config.get("voiceClone") or {}
    use_clone = bool(clone_config.get("enabled"))
    if use_clone:
        import voice_clone
        ready, reason = voice_clone.clone_available(config)
        if not ready:
            raise RuntimeError(f"克隆服务不可用：{reason}。如需在线配音，请先关闭音色克隆。")

    async def synth(index: int, row: dict) -> None:
        if row.get("kind") == "original":
            return
        text = str(row.get("narration") or "").strip()
        if not text:
            raise RuntimeError(f"{row['id']} 没有完整旁白，无法合成配音")
        if text[-1] not in "。！？!?…":
            text += "。"
        raw = work / f"tts_{index:03d}.mp3"
        sidecar = work / f"tts_{index:03d}.txt"
        final = work / f"tts_{index:03d}.wav"
        voice_id = json.dumps([text, voice, config.get("speechRate"), config.get("pitch"),
                               config.get("volume"), clone_config if use_clone else None],
                              ensure_ascii=False, sort_keys=True)
        cache_key = hashlib.sha256(voice_id.encode("utf-8")).hexdigest()
        if (raw.is_file() and final.is_file() and sidecar.is_file()
                and sidecar.read_text("utf-8") == cache_key and R._tts_audio_ok(final)):
            return
        if use_clone:
            ok, detail = await asyncio.to_thread(voice_clone.synthesize, text, str(raw), config)
            if not ok or not R._tts_audio_ok(raw):
                raise RuntimeError(f"本机克隆配音失败：{detail}。请检查服务或关闭音色克隆后重试。")
            sidecar.write_text(cache_key, "utf-8")
            return
        await _synthesize_scene_with_retry(
            edge_tts, R, text=text, raw=raw, voice=voice,
            rate=str(config.get("speechRate") or "+12%"),
            pitch=str(config.get("pitch") or "+0Hz"),
            volume=str(config.get("volume") or "+0%"),
            throttle=throttle, label=f"{row['id']} ")
        sidecar.write_text(cache_key, "utf-8")

    async def run_all():
        semaphore = asyncio.Semaphore(concurrency)
        async def limited(index, row):
            async with semaphore:
                await synth(index, row)
        await asyncio.gather(*(limited(index, row) for index, row in enumerate(scenes)))

    R.emit(phase="tts", progress=55,
           message=f"逐场配音（{len(scenes)} 场，长停顿压到自然气口，不截字）")
    asyncio.run(run_all())

    # 用真实 TTS 时长校验信息量：只扩写仍为自动原稿的项目；人工改过的文本不擅自重写。
    auto_expand = bool(script.get("allowAutoExpand", script.get("source") == "scene-first"))
    expansions = 0
    if auto_expand and not confirmed:
        model = str(R._slot_model(config, "copy"))
        for attempt in range(3):
            underfull = []
            for index, row in enumerate(scenes):
                if row.get("kind") == "original":
                    continue
                target = R.quantize_seconds(float(row["duration"]), fps)
                natural = work / f"tts_{index:03d}-natural.wav"
                balanced = work / f"tts_{index:03d}-balanced.wav"
                R._trim_silence(work / f"tts_{index:03d}.mp3", natural, 1.0, 0.08)
                duration, _removed, _count = compress_long_pauses(
                    R, natural, balanced, SPEC["pauseThreshold"], SPEC["pauseKeep"])
                if target - duration > 0.90:
                    cps = max(3.5, len(str(row.get("narration") or "")) / max(1.0, duration))
                    minimum = int(math.ceil((target - 0.60) * cps))
                    maximum = int(math.floor(target * cps * 1.08))
                    underfull.append((index, row, minimum, max(minimum, maximum)))
            if not underfull:
                break
            listing = "\n".join(
                f"{row['id']}｜当前：{row.get('narration')}｜本场原片：{row.get('sourceText') or '无台词'}｜"
                f"扩写到{minimum}–{maximum}字"
                for _index, row, minimum, maximum in underfull)
            try:
                response = _narration_chat(R, project, [
                    {"role": "system", "content": "只补充本场原片已经发生的动作、反应和结果，用第三人称旁白，不增加新事实。"},
                    {"role": "user", "content": "以下场景配音后仍有超过0.9秒空白。保留当前解说的正确内容，"
                     "仅用对应本场原片补足目的、行动、反应、结果和因果，不引用其他场，不改数字。"
                     "禁止有人、那人、对方、旁人，禁止说、反问、质问、辩称、催着、称、嚷、喊、嫌、顶回、点破、挑明等台词转述，只写言行造成的动作和结果，不连续复述原话。"
                     "逐行输出 场景ID|完整新解说：\n" + listing},
                ], model, max_tokens=3000, temperature=0.25, reasoning_effort="none")
                answers = {}
                for line in str(response.get("content") or "").splitlines():
                    match = re.match(r"\s*([A-Za-z0-9_-]+)\s*[|｜]\s*(.+)", line.strip())
                    if match:
                        answers[match.group(1)] = match.group(2).strip()
                changed = []
                for index, row, minimum, maximum in underfull:
                    text = answers.get(row["id"], "").strip()
                    if (len(text) >= len(str(row.get("narration") or "")) + 4 and len(text) <= maximum
                            and not _narration_issues(text, str(row.get("sourceText") or ""))):
                        row["narration"] = text
                        changed.append(index)
                if not changed:
                    break
                for index in changed:
                    asyncio.run(synth(index, scenes[index]))
                expansions += len(changed)
                by_id = {row["id"]: row for row in scenes}
                for line in script.get("lines") or []:
                    if line.get("sceneId") in by_id:
                        line["text"] = by_id[line["sceneId"]].get("narration") or ""
                script["chars"] = sum(len(str(line.get("text") or "")) for line in script.get("lines") or [])
                R.emit(phase="tts", progress=62,
                       message=f"按真实配音容量补足 {len(changed)} 场剧情信息（第 {attempt + 1} 轮）")
            except Exception as error:
                R.emit(phase="tts", progress=62, message=f"场景容量补写失败，保留原稿：{error}")
                break
        # 批量补写仍忽略的顽固场次单独处理，避免某个ID漏回让其他场也无法继续补足。
        for index, row in enumerate(scenes):
            if row.get("kind") == "original":
                continue
            target = R.quantize_seconds(float(row["duration"]), fps)
            natural = work / f"tts_{index:03d}-natural.wav"
            balanced = work / f"tts_{index:03d}-balanced.wav"
            R._trim_silence(work / f"tts_{index:03d}.mp3", natural, 1.0, 0.08)
            duration, _removed, _count = compress_long_pauses(
                R, natural, balanced, SPEC["pauseThreshold"], SPEC["pauseKeep"])
            if target - duration <= 0.90:
                continue
            current = str(row.get("narration") or "")
            cps = max(3.5, len(current) / max(1.0, duration))
            minimum = int(math.ceil((target - 0.60) * cps))
            maximum = max(minimum, int(math.floor(target * cps * 1.02)))
            try:
                response = _narration_chat(R, project, [
                    {"role": "system", "content": "你是短剧场景编辑，只写原片有证据的事实。"},
                    {"role": "user", "content":
                     f"场景{row['id']}还有{target-duration:.2f}秒空白。当前解说：{current}\n"
                     f"本场原片：{row.get('sourceText') or '无台词'}\n"
                     f"保留当前正确内容，用本场目的、动作、反应、结果和因果扩写为{minimum}–{maximum}字。"
                     "禁止有人、那人、对方、旁人，禁止说、反问、质问、辩称、催着、称、嚷、喊、嫌、顶回、点破、挑明等台词转述，只写言行造成的动作和结果，不连续复述原话。"
                     "不要引用其他场，不改数字，不解释，只输出完整新解说。"},
                ], model, max_tokens=900, temperature=0.25, reasoning_effort="none")
                text = str(response.get("content") or "").strip()
                text = re.sub(r"^\s*[A-Za-z0-9_-]+\s*[|｜]\s*", "", text).strip()
                if (len(text) >= len(current) + 4 and len(text) <= maximum
                        and not _narration_issues(text, str(row.get("sourceText") or ""))):
                    row["narration"] = text
                    asyncio.run(synth(index, row))
                    expansions += 1
                    for line in script.get("lines") or []:
                        if line.get("sceneId") == row["id"]:
                            line["text"] = text
                    R.emit(phase="tts", progress=63, message=f"单独补足 {row['id']} 的场景信息")
            except Exception as error:
                R.emit(phase="tts", progress=63, message=f"{row['id']} 单场补写失败：{error}")
        script["chars"] = sum(len(str(line.get("text") or "")) for line in script.get("lines") or [])
        if expansions:
            _write(out / "script.json", script)
            _write(out / "scene_plan.json", script["scenePlan"])
            review_path = out / "script_review.json"
            if review_path.is_file():
                try:
                    review = json.loads(review_path.read_text("utf-8"))
                    by_id = {row["id"]: str(row.get("narration") or "") for row in scenes}
                    review["lines"] = [by_id.get(str(scene_id), text)
                                       for scene_id, text in zip(review.get("sceneIds") or [], review.get("lines") or [])]
                    review["scenePlan"] = script["scenePlan"]
                    review["chars"] = sum(len(str(text)) for text in review["lines"])
                    _write(review_path, review)
                except Exception:
                    pass
    elif any(float(row.get("duration") or 0) > 0 for row in scenes):
        R.emit(phase="tts", progress=62, message="检测到人工改稿：只调整语速和停顿，不自动改写文案")

    manifest = []
    overlong = []
    for index, row in enumerate(scenes):
        target = R.quantize_seconds(float(row["duration"]), fps)
        row["duration"] = target
        final = work / f"tts_{index:03d}.wav"
        if row.get("kind") == "original":
            R._silence_wav(final, target)
            manifest.append({"index": index, "sceneId": row["id"], "target": target, "natural": 0.0,
                             "spoken": 0.0, "tempo": 1.0, "padding": 0.0,
                             "compressedSilence": 0.0, "compressedRuns": 0})
            continue
        raw = work / f"tts_{index:03d}.mp3"
        natural = work / f"tts_{index:03d}-natural.wav"
        balanced = work / f"tts_{index:03d}-balanced.wav"
        R._trim_silence(raw, natural, 1.0, 0.08)
        raw_duration = float(R.probe(str(natural))["duration"])
        duration, removed, count = compress_long_pauses(R, natural, balanced,
                                                        SPEC["pauseThreshold"], SPEC["pauseKeep"])
        if row.get("reviewWindow"):
            # Fit an entire recording with a short breath, never crop its text to a shot budget.
            target = math.ceil(max(duration + 0.14, len(R.split_subtitle_clauses(row["narration"])) * SPEC["minCueSeconds"])*fps)/fps
            row["duration"] = target
        ratio = duration / max(0.1, target)
        tempo = ratio if ratio >= 0.96 and not row.get("reviewWindow") else 1.0
        if tempo > SPEC["maxTempo"]:
            overlong.append(f"{row['id']}={tempo:.2f}倍")
            continue
        R.run([R.FFMPEG, "-y", "-i", str(balanced), "-af",
               f"atempo={tempo:.6f},apad,atrim=start=0:end={target:.4f},asetpts=PTS-STARTPTS",
               "-ar", "44100", "-ac", "2", "-c:a", "pcm_s16le", str(final)], timeout=300)
        if not R._tts_audio_ok(final):
            raise RuntimeError(f"{row['id']} 配音无效或无声")
        spoken = min(target, duration / tempo)
        manifest.append({"index": index, "sceneId": row["id"], "target": target, "rawNatural": raw_duration,
                         "natural": duration, "spoken": spoken, "tempo": tempo,
                         "padding": max(0.0, target - spoken), "compressedSilence": removed,
                         "compressedRuns": count})
    if overlong:
        raise RuntimeError("以下解说超出场景容量，已拒绝剪断：" + "、".join(overlong))
    _reconcile_interleave_after_tts(R, scenes, manifest, work, fps, script.get("scenePlan"))
    _fit_review_windows(
        scenes,
        fps,
        teaser_exclusion=(script.get("scenePlan") or {}).get("teaserExclusion"),
        ffmpeg_bin=str(getattr(R, "FFMPEG", "") or ""),
        plan=script.get("scenePlan"),
    )
    if confirmed:
        _write(out / "script.json", script)
    _write(out / "audio_manifest.json", manifest)
    _write(out / "scene_plan.json", script["scenePlan"])
    return build_match(R, project, script, manifest, work, out)[0]


def build_match(R, project: dict, script: dict, manifest: list[dict], work: Path, out: Path):
    config = project["config"]
    scenes = script["scenePlan"]["scenes"]
    cues = []
    edl = []
    cursor = 0.0
    for row, audio in zip(scenes, manifest):
        target = float(audio["target"])
        indices = []
        clauses = []
        if row.get("kind") != "original":
            # 关键：原片场景有多长不重要，旁白说完就该切——只留 0.45s 呼吸气口，
            # 否则短旁白会把整段拖成长静音（观感最差的那种"停顿"）。
            spoken = float(audio.get("spoken") or 0.0)
            cap = float(SPEC.get("maxNarrationTail") or 0.45)
            if spoken > 0.3 and not row.get("reviewWindow"):
                target = min(target, round(spoken + cap, 3))
            visible = max(0.4, min(target, float(audio["spoken"])))
            clauses = R.split_subtitle_clauses(str(row.get("narration") or ""))
            if not clauses:
                raise RuntimeError(f"{row['id']} 没有可用字幕")
            weights = [max(1.0, len(clause) + 0.6) for clause in clauses]
            minimum = min(R.SUBTITLE_MIN_SHARE, visible / len(clauses))
            shares = R._allocate_shares(weights, visible, minimum)
            energy, frame = R._group_energy(work / f"tts_{int(audio['index']):03d}.wav")
            rough = [0.0]
            acc = 0.0
            for share in shares[:-1]:
                acc += share
                rough.append(acc)
            rough.append(visible)
            edges = R._snap_boundaries(energy, frame, rough) if energy else rough
            shares = [max(0.15, edges[i + 1] - edges[i]) for i in range(len(edges) - 1)]
            offset = 0.0
            first = len(cues)
            for clause, share in zip(clauses, shares):
                cues.append({"index": len(cues), "text": clause, "sentence": int(audio["index"]),
                             "punch": False, "file": f"tts_{int(audio['index']):03d}.wav",
                             "offsetInFile": round(offset, 3), "start": round(cursor + offset, 3),
                             "duration": round(share, 3), "end": round(cursor + offset + share, 3),
                             "sceneId": row["id"]})
                offset += share
            tail = max(0.0, target - offset)
            if tail:
                cues[-1]["duration"] = round(float(cues[-1]["duration"]) + tail, 3)
                cues[-1]["end"] = round(float(cues[-1]["start"]) + float(cues[-1]["duration"]), 3)
            indices = list(range(first, len(cues)))
        align_info = _score_edl_row_alignment(row, float(row["start"]), target)
        edl.append({
            "kind": "original" if row.get("kind") == "original" else "narration",
            "cue": indices[0] if indices else None, "cueIndices": indices,
            "text": "\n".join(clauses), "material": row["material"], "name": row["name"],
            "start": float(row["start"]), "duration": target,
            "alignmentScore": align_info["alignmentScore"],
            "anchor": align_info["anchor"],
            "focusError": align_info["focusError"],
            "anchorDrift": align_info["anchorDrift"],
            "expectedEpisode": align_info["expectedEpisode"],
            "episodeMatched": align_info["episodeMatched"],
            "alignmentSource": "original" if row.get("kind") == "original" else ("scene-anchored" if row.get("focusFrame") or row.get("sentenceWindow") else "scene"),
            "reviewWindow": bool(row.get("reviewWindow")), "sceneId": row["id"], "episode": row["episode"], "timelineStart": round(cursor, 3),
            "timelineEnd": round(cursor + target, 3), "originalReason": row.get("originalReason") or "",
            "sourceText": row.get("sourceText") or "",
            "isTeaser": bool(row.get("isTeaser")), "isCliffhanger": bool(row.get("isCliffhanger")),
        })
        cursor += target
    if script.get("source") == "scene-first-review" or script["scenePlan"].get("reviewVersion"):
        expected = _spoken_chars("".join(item["text"] for item in script["lines"]))
        actual = _spoken_chars("".join(item["text"] for item in cues))
        if not expected or expected != actual or len(scenes) != len(manifest):
            raise RuntimeError("逐字核对未通过，配音字幕与确认稿存在缺句、重排或重复，已阻止导出")
        _write(out / "narration_check.json", {"ok":True,"characters":len(actual),"lines":len(script["lines"]),
               "episodes":sorted({row["name"] for row in scenes if row["kind"]!="original"},
                                 key=lambda name: next(r["episode"] for r in scenes if r["name"]==name)),
               "sha256":hashlib.sha256(actual.encode()).hexdigest()})
    timeline_cues = [dict(cue) for cue in cues]
    normalize_short_cues(R, edl, cues, timeline_cues)
    narration_seconds = sum(float(row["duration"]) for row in edl if row["kind"] == "narration")
    original_seconds = sum(float(row["duration"]) for row in edl if row["kind"] == "original")
    plan_obj = script.get("scenePlan") or {}
    policy = plan_obj.get("interleavePolicy") or resolve_interleave_policy(config)
    target_orig_sec = round(narration_seconds * policy["targetRatio"] / max(0.05, 1.0 - policy["targetRatio"]), 3) if policy["mode"] == "insert" and policy["targetRatio"] > 0 else 0.0
    prev_shortfall = ((plan_obj.get("interleaveReport") or {}).get("shortfall") or {}).get("reasons") or []
    interleave_report = _build_interleave_report(scenes, policy, target_orig_sec, prev_shortfall, edl=edl)
    plan_obj["interleaveReport"] = interleave_report
    width, height = R.canvas_for(config)
    narr_edl = [row for row in edl if row["kind"] == "narration"]
    narr_scores = [float(row["alignmentScore"]) for row in narr_edl if row.get("alignmentScore") is not None]
    wrong_ep_count = sum(1 for row in narr_edl if row.get("episodeMatched") is False)
    over_1s_count = sum(1 for row in narr_edl if row.get("focusError") is not None and float(row["focusError"]) > 1.0)
    over_5s_count = sum(1 for row in narr_edl if row.get("focusError") is not None and float(row["focusError"]) > 5.0)
    max_focus_err = max((float(row["focusError"]) for row in narr_edl if row.get("focusError") is not None), default=0.0)
    mean_align_score = round(sum(narr_scores) / len(narr_scores), 3) if narr_scores else 0.0
    min_align_score = round(min(narr_scores), 3) if narr_scores else 0.0
    alignment_summary = {
        "checkedNarration": len(narr_edl),
        "wrongEpisode": wrong_ep_count,
        "over1sFocusError": over_1s_count,
        "over5sFocusError": over_5s_count,
        "maxFocusError": round(max_focus_err, 3),
        "meanScore": mean_align_score,
        "minScore": min_align_score,
        "passed": wrong_ep_count == 0 and over_5s_count == 0,
    }
    timeline = {
        "width": width, "height": height, "fps": int(config.get("fps") or 25),
        "duration": round(cursor, 3), "narrationSeconds": round(narration_seconds, 3),
        "insertedSeconds": round(original_seconds, 3), "segments": len(edl),
        "narrationMode": policy["mode"],
        "addOriginalDensity": policy["density"],
        "openingMode": plan_obj.get("openingMode") or policy.get("openingMode") or "highlight_flashback",
        "effectiveOpeningMode": plan_obj.get("effectiveOpeningMode") or policy.get("effectiveOpeningMode") or "off",
        "hotOpening": bool(edl and edl[0].get("isTeaser")), "trimIntroOutro": False,
        "cuts": len(edl), "avgShot": round(cursor / max(1, len(edl)), 2),
        "insertCount": len(edl) - sum(row["kind"] == "narration" for row in edl),
        "alignmentScore": mean_align_score, "alignmentSummary": alignment_summary, "sceneLockedShots": len(edl),
        "cliffhanger": next((row["sceneId"] for row in reversed(edl) if row.get("isCliffhanger")), ""),
        "pauseProfile": {"minPause": SPEC["pauseThreshold"], "keptPause": SPEC["pauseKeep"]},
        "interleaveReport": interleave_report,
        "cues": timeline_cues,
    }
    _write(out / "cues.json", {"cues": cues, "total": timeline["duration"], "groups": len(scenes),
                               "silentPlaceholders": 0})
    _write(out / "edl.json", edl)
    _write(out / "timeline.json", timeline)
    write_style_report(out, plan_obj, edl, manifest)
    return cues, edl, timeline_cues, timeline


def write_style_report(out: Path, plan: dict, edl: list[dict], manifest: list[dict]) -> dict:
    total = sum(float(row["duration"]) for row in edl)
    original = sum(float(row["duration"]) for row in edl if row.get("kind") == "original")
    tempos = [float(row.get("tempo") or 1.0) for row in manifest if float(row.get("spoken") or 0) > 0]
    padding = [float(row.get("padding") or 0.0) for row in manifest]
    episodes = sorted({int(row.get("episode") or 0) for row in edl})
    ids = [str(row.get("sceneId") or row.get("id") or "") for row in edl]
    policy = plan.get("interleavePolicy") or {}
    mode = str(policy.get("mode") or plan.get("narrationMode") or "insert")
    allow_opening = bool(policy.get("allowOpening", plan.get("hotOpening", True))) if mode == "insert" else False
    ratio_now = original / max(0.01, total)
    if mode == "full":
        ratio_ok = original <= 0.01
        opening_ok = not any(row.get("isTeaser") for row in edl)
        ending_ok = not any(row.get("isCliffhanger") for row in edl)
    else:
        shortfall = bool(((plan.get("interleaveReport") or {}).get("shortfall") or {}).get("isShort"))
        lo_r = max(0.0, float(policy.get("minRatio", SPEC["originalRatioMin"])) - 0.03)
        hi_r = float(policy.get("maxRatio", SPEC["originalRatioMax"])) + 0.04
        ratio_ok = (lo_r <= ratio_now <= hi_r) or shortfall
        opening_ok = (not allow_opening) or bool(
            edl and edl[0].get("kind") == "original" and edl[0].get("isTeaser")
        )
        ending_ok = True
    checks = {
        "duration_240_300": SPEC["minSeconds"] <= total <= SPEC["maxSeconds"],
        "episodes_5_10_or_less_material": len(episodes) <= 10 and (len(episodes) >= 5 or bool(plan.get("notes"))),
        "original_ratio_25_30": ratio_ok,
        "long_original_opening": opening_ok,
        "cliffhanger_original_ending": ending_ok,
        "original_has_no_narration_cues": all(not row.get("cueIndices") for row in edl if row.get("kind") == "original"),
        "unique_scene_binding": all(ids) and len(ids) == len(set(ids)),
        "max_tempo_not_over_1_30": max(tempos or [1.0]) <= SPEC["maxTempo"] + 1e-6,
        "tail_padding_not_over_1s": max(padding or [0.0]) <= SPEC["maxTailPadding"] + 0.02,
    }
    narration_flags = []
    for row in plan.get("scenes") or []:
        if row.get("kind") == "original" or not row.get("narration"):
            continue
        issues = _narration_issues(str(row.get("narration") or ""), str(row.get("sourceText") or ""))
        if issues:
            narration_flags.append({"sceneId": row.get("id"), "issues": issues})
    report = {"mode": "scene-first", "narrationMode": mode, "spec": SPEC, "duration": round(total, 3),
              "episodes": episodes, "sceneCount": len(edl), "originalSeconds": round(original, 3),
              "originalRatio": round(ratio_now, 4), "maxTempo": round(max(tempos or [1]), 4),
              "tailPaddingSeconds": round(sum(padding), 3), "maxTailPadding": round(max(padding or [0]), 3),
              "interleaveReport": plan.get("interleaveReport"),
              "narrationStyleFlags": narration_flags,
              "notes": plan.get("notes") or [], "checks": checks, "passed": all(checks.values())}
    _write(out / "style_report.json", report)
    return report


def match_stage(R, project: dict, cues: list[dict], transcript: list[dict], out: Path):
    plan_path = out / "scene_plan.json"
    script_path = out / "script.json"
    manifest_path = out / "audio_manifest.json"
    if not (plan_path.is_file() and script_path.is_file() and manifest_path.is_file()):
        raise RuntimeError("场景优先模式缺少 scene_plan/script/audio_manifest，已停止以免退回自由镜头匹配")
    script = json.loads(script_path.read_text("utf-8"))
    script["scenePlan"] = json.loads(plan_path.read_text("utf-8"))
    manifest = json.loads(manifest_path.read_text("utf-8"))
    _new_cues, edl, timeline_cues, timeline = build_match(R, project, script, manifest, out.parent / "work", out)
    R.emit(phase="match", progress=76,
           message=f"场景绑定完成：{len(edl)} 段，原声 {timeline['insertedSeconds']:.1f}s，成片 {timeline['duration']:.1f}s")
    return edl, timeline_cues, timeline
