"""原片混剪 / 原画原声剧情混剪（DUAN-28 重构版）。

保留旧入口与旧模式：
  even      均匀连续取段（旧模式，行为保持）
  highlight 高光优先（修复全局时间/集内时间换算、非连续集号、越界、错集、重复段）

新增默认推荐模式：
  story     剧情连贯：按时间顺序选一条看得懂的故事线，保留关键因果（修仙/鬼怪预设），
            高光分布到开头/中段/结尾；可独立开关的「对白间隙压缩」；
            整片同步变速保音高；字幕/剪辑表按实际成片时间重映射；
            可关闭的轻特效（关键镜头轻推近）与独立调色（色相/色调/饱和度/对比度）。

输出：
  out.mp4 + *_EDL.json/csv + *_subtitles.srt + *_plan.json
"""

from __future__ import annotations

import json
import math
import os
import random
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

_HERE = Path(__file__).resolve().parent
if not os.environ.get("DSH_AI_VIDEO_FFMPEG"):
    _bundled = _HERE.parent / "bin" / "ffmpeg.exe"
    if _bundled.is_file():
        os.environ["DSH_AI_VIDEO_FFMPEG"] = str(_bundled)
if not os.environ.get("DSH_AI_VIDEO_FFPROBE"):
    _bundledp = _HERE.parent / "bin" / "ffprobe.exe"
    if _bundledp.is_file():
        os.environ["DSH_AI_VIDEO_FFPROBE"] = str(_bundledp)

FFMPEG = os.environ.get("DSH_AI_VIDEO_FFMPEG", "ffmpeg")
FFPROBE = os.environ.get("DSH_AI_VIDEO_FFPROBE", "ffprobe")
_NO_WINDOW = 0x08000000 if os.name == "nt" else 0
sys.modules.setdefault("recut", sys.modules[__name__])

VCODEC = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p"]
ACODEC = ["-c:a", "aac", "-b:a", "160k", "-ar", "48000", "-ac", "2"]

EPISODE_EXTS = {".mp4", ".mov", ".mkv", ".flv", ".m4v", ".webm", ".ts", ".mts"}
MIN_GAP_CUT = 0.12
SILENCE_DB = -38.0

PACE_MODES = {
    "safe": {
        "label": "保守原声",
        "gapMin": 0.7,
        "gapMargin": 0.16,
        "allowSteadyBgm": False,
        "trimEdges": False,
        "edgeHeadPad": 0.18,
        "edgeTailPad": 0.30,
        "bgmSdMax": 3.0,
        "bgmJumpMax": 6.0,
        "bgmPeakMedMax": 4.5,
        "bgmP90Rel": -2.5,
        "bgmPeakRelMax": 6.0,
        "bgmMotionMeanMax": 0.08,
        "bgmMotionMaxMax": 0.20,
        "edgeSdMax": 8.0,
        "edgeJumpMax": 15.0,
        "edgePeakRelMax": 8.0,
        "edgeP90Rel": 4.0,
        "edgeMotionMeanMax": 0.16,
        "edgeMotionMaxMax": 0.40,
    },
    "balanced": {
        "label": "均衡紧凑（推荐）",
        "gapMin": 0.55,
        "gapMargin": 0.14,
        "allowSteadyBgm": True,
        "trimEdges": True,
        "edgeHeadPad": 0.15,
        "edgeTailPad": 0.25,
        # DUAN-42 校准：真实短剧起伏背景乐空等（still 低于人声/无瞬态/低运动），
        # 相对旧阈值放宽 sd/峰值差/p90，同时保留瞬态跳变与高强度动作保护。
        "bgmSdMax": 6.0,
        "bgmJumpMax": 11.0,
        "bgmPeakMedMax": 9.0,
        "bgmP90Rel": 2.0,
        "bgmPeakRelMax": 6.0,
        "bgmMotionMeanMax": 0.11,
        "bgmMotionMaxMax": 0.30,
        "edgeSdMax": 8.0,
        "edgeJumpMax": 15.0,
        "edgePeakRelMax": 8.0,
        "edgeP90Rel": 4.0,
        "edgeMotionMeanMax": 0.16,
        "edgeMotionMaxMax": 0.40,
    },
    "viral": {
        "label": "爆款快节奏",
        "gapMin": 0.45,
        "gapMargin": 0.11,
        "allowSteadyBgm": True,
        "trimEdges": True,
        "edgeHeadPad": 0.12,
        "edgeTailPad": 0.18,
        "bgmSdMax": 7.0,
        "bgmJumpMax": 14.0,
        "bgmPeakMedMax": 13.0,
        "bgmP90Rel": 5.0,
        "bgmPeakRelMax": 12.0,
        "bgmMotionMeanMax": 0.14,
        "bgmMotionMaxMax": 0.36,
        "edgeSdMax": 9.0,
        "edgeJumpMax": 18.0,
        "edgePeakRelMax": 12.0,
        "edgeP90Rel": 7.0,
        "edgeMotionMeanMax": 0.18,
        "edgeMotionMaxMax": 0.42,
    },
}

PRESETS = {
    "xianxia": {
        "label": "修仙",
        "speed": 1.15,
        "gapMin": 0.7,
        "gapMargin": 0.16,
        "types": {"冲突": 2.0, "反转": 2.0, "爽点": 1.8, "信息": -0.3, "反应": 0.8, "甜": 0.4, "虐": 0.6},
        "chain": [
            {"step": "被逼自证", "keywords": ["自证", "证明", "拔剑", "质问", "灵根", "废物", "逼迫"]},
            {"step": "仅剩一枚灵石", "keywords": ["灵石", "一枚", "唯一", "仅剩", "最后一枚"]},
            {"step": "嵌入", "keywords": ["嵌入", "放入", "缺口", "断剑", "塞进", "按进"]},
            {"step": "剑鸣转向", "keywords": ["剑鸣", "转向", "剑尖", "飞剑", "齐鸣", "指向"]},
        ],
    },
    "guihai": {
        "label": "鬼怪",
        "speed": 1.08,
        "gapMin": 0.7,
        "gapMargin": 0.16,
        "types": {"冲突": 1.2, "反转": 2.2, "爽点": 0.8, "信息": 1.8, "反应": 1.6, "甜": 0.4, "虐": 0.8},
        "chain": [
            {"step": "约好敲两声", "keywords": ["约好", "敲两下", "敲两", "两声", "两下"]},
            {"step": "敲门", "keywords": ["敲门", "门响", "门被敲", "咚咚", "敲了", "门外"]},
            {"step": "车上语音", "keywords": ["语音", "车上", "末班车", "手机", "还在车上", "录音"]},
            {"step": "照片从屋内滑出", "keywords": ["照片", "滑出", "滑出来", "旧照片", "门下"]},
        ],
    },
    "drama_viral": {
        "label": "爆款快剪",
        "speed": 1.22,
        "gapMin": 0.45,
        "gapMargin": 0.11,
        "paceMode": "viral",
        "types": {"冲突": 2.2, "反转": 2.2, "爽点": 2.0, "信息": -0.4, "反应": 1.0, "甜": 0.5, "虐": 0.7},
        "chain": [],
    },
    "custom": {
        "label": "自定义",
        "speed": 1.0,
        "gapMin": 0.7,
        "gapMargin": 0.16,
        "types": {},
        "chain": [],
    },
}

PACE_MODES["rough"] = {**PACE_MODES["safe"], "label": "短剧粗剪"}
PRESETS["drama_rough"] = {**PRESETS["custom"], "label": "短剧粗剪", "paceMode": "rough"}

RECAP_RE = re.compile(r"(前情|回顾|上集|上一集|之前说到|话说回来|预告|下集预告|接着上回|剧情回顾)")
TWIST_RE = re.compile(r"(原来|竟然|其实|真相|可是|然而|但是|不过|别开门|别过去|别进去|小心|突然|不对|怎么可能|没想到)")
SENTENCE_SPLIT_RE = re.compile(r"[。！？!?；;…\n]+")
PUNCT_RE = re.compile(r"[^\u4e00-\u9fa5A-Za-z0-9]")


# ── 基础工具 ────────────────────────────────────────────────────────────────


def _run(args, **kwargs):
    if _NO_WINDOW:
        kwargs.setdefault("creationflags", _NO_WINDOW)
    return subprocess.run(args, **kwargs)


def _json_out(result, default=None):
    try:
        text = (result.stdout or b"").decode("utf-8", "replace").strip()
        return json.loads(text) if text else default
    except Exception:  # noqa: BLE001
        return default


_PROBE_CACHE: dict[str, dict] = {}


def probe_media(path) -> dict:
    key = str(path)
    if key in _PROBE_CACHE:
        return _PROBE_CACHE[key]
    info = {"duration": 0.0, "has_audio": True, "has_video": True, "width": 1080, "height": 1920, "fps": 30.0}
    try:
        res = _run([FFPROBE, "-v", "error", "-show_entries",
                    "format=duration:stream=codec_type,codec_name,width,height,r_frame_rate",
                    "-of", "json", key], capture_output=True, timeout=120)
        data = json.loads((res.stdout or b"{}").decode("utf-8", "replace") or "{}")
        info["duration"] = float((data.get("format") or {}).get("duration") or 0)
        streams = data.get("streams") or []
        has_audio = any(s.get("codec_type") == "audio" for s in streams)
        videos = [s for s in streams if s.get("codec_type") == "video"]
        info["has_audio"] = has_audio
        info["has_video"] = bool(videos)
        if videos:
            info["width"] = int(videos[0].get("width") or 1080)
            info["height"] = int(videos[0].get("height") or 1920)
            rate = str(videos[0].get("r_frame_rate") or "30/1")
            try:
                num, den = rate.split("/")
                info["fps"] = float(num) / max(1.0, float(den))
            except Exception:  # noqa: BLE001
                info["fps"] = 30.0
    except Exception:  # noqa: BLE001
        pass
    _PROBE_CACHE[key] = info
    return info


def probe_duration(path) -> float:
    return float(probe_media(path).get("duration") or 0.0)


def natural_key(path: str):
    m = re.search(r"(\d+)", os.path.basename(path))
    return (int(m.group(1)) if m else 0, os.path.basename(path))


def list_episodes(src_dir: str) -> list[str]:
    files = [p for p in Path(src_dir).glob("*") if p.suffix.lower() in EPISODE_EXTS and p.is_file()]
    return [str(p) for p in sorted(files, key=natural_key)]


def _episode_number(name: str, position: int) -> int:
    base = os.path.basename(str(name or ""))
    for pat in (r"第\s*0*(\d+)\s*[集话回期]", r"^0*(\d+)(?:[^0-9]|$)", r"(\d+)"):
        m = re.search(pat, base)
        if m:
            try:
                val = int(m.group(1))
                if val > 0:
                    return val
            except Exception:  # noqa: BLE001
                pass
    return position


def _stamp(stamp) -> float:
    if isinstance(stamp, (int, float)):
        return float(stamp)
    text = str(stamp or "00:00:00,000").strip().replace(".", ",")
    parts = text.split(":")
    if len(parts) != 3:
        try:
            return float(text) or 0.0
        except Exception:  # noqa: BLE001
            return 0.0
    try:
        sec, ms = parts[2].split(",")
        return int(parts[0]) * 3600 + int(parts[1]) * 60 + int(sec) + int(ms.ljust(3, "0")[:3]) / 1000.0
    except Exception:  # noqa: BLE001
        return 0.0


def _seconds_stamp(value: float) -> str:
    total = max(0, int(round(float(value) * 1000)))
    hour, total = divmod(total, 3600000)
    minute, total = divmod(total, 60000)
    second, ms = divmod(total, 1000)
    return f"{hour:02d}:{minute:02d}:{second:02d},{ms:03d}"


def _srt_cues(text: str) -> list[dict]:
    cues = []
    for block in re.split(r"\n\s*\n", str(text or "").replace("\r\n", "\n")):
        lines = [ln.strip() for ln in block.splitlines() if ln.strip()]
        if len(lines) < 2:
            continue
        idx = 0
        if re.fullmatch(r"\d+", lines[0]):
            idx = 1
        if idx >= len(lines):
            continue
        m = re.search(r"(\d{1,2}):(\d{2}):(\d{2})[,.](\d{1,3})\s*-->\s*(\d{1,2}):(\d{2}):(\d{2})[,.](\d{1,3})", lines[idx])
        if not m:
            continue
        g = [int(x) for x in m.groups()]
        start = g[0] * 3600 + g[1] * 60 + g[2] + g[3] / 1000.0
        end = g[4] * 3600 + g[5] * 60 + g[6] + g[7] / 1000.0
        body = " ".join(lines[idx + 1:]).strip()
        if body:
            cues.append({"start": start, "end": max(start + 0.05, end), "text": body})
    return cues


def _parse_transcript_sections(text: str) -> list[dict]:
    """解析带 `# 视频 N: name` 标记的合并字幕；返回 [{section, name, start, end, text}]。"""
    clean = str(text or "").replace("\r\n", "\n")
    parts = re.split(r"(?m)^\s*#\s*视频\s*(\d+)\s*[:：]?\s*(.*)$", clean)
    out = []
    if len(parts) == 1:
        for cue in _srt_cues(clean):
            out.append({"section": 0, "name": "", **cue})
        return out
    # parts: [prefix, idx, name, body, idx, name, body...]
    prefix = parts[0]
    if prefix.strip():
        for cue in _srt_cues(prefix):
            out.append({"section": 0, "name": "", **cue})
    for i in range(1, len(parts), 3):
        try:
            idx = int(parts[i])
        except Exception:  # noqa: BLE001
            idx = 0
        name = (parts[i + 1] or "").strip()
        body = parts[i + 2] if i + 2 < len(parts) else ""
        for cue in _srt_cues(body):
            out.append({"section": idx, "name": name, **cue})
    return out


# ── 素材/时间轴上下文 ────────────────────────────────────────────────────────


def _find_project(project_id_or_dir: str) -> tuple[dict | None, Path | None]:
    """从 projectId 或目录定位 project.json 与项目目录。"""
    raw = str(project_id_or_dir or "").strip()
    if not raw:
        return None, None
    candidates = []
    p = Path(raw)
    if p.is_dir():
        if (p / "project.json").is_file():
            candidates.append(p)
        elif (p.parent / "project.json").is_file():
            candidates.append(p.parent)
    if not candidates:
        data_root = Path(os.environ.get("DSH_AI_VIDEO_ROOT") or (Path.home() / "Documents" / "DSH AI视频解说"))
        probe = data_root / raw
        if (probe / "project.json").is_file():
            candidates.append(probe)
        else:
            for d in data_root.iterdir() if data_root.is_dir() else []:
                if d.is_dir() and (d / "project.json").is_file():
                    try:
                        pj = json.loads((d / "project.json").read_text(encoding="utf-8"))
                        if str(pj.get("id") or "") == raw:
                            candidates.append(d)
                            break
                    except Exception:  # noqa: BLE001
                        continue
    for c in candidates:
        try:
            return json.loads((c / "project.json").read_text(encoding="utf-8")), c
        except Exception:  # noqa: BLE001
            continue
    return None, None


def _find_run_for_project(project_id: str, project_dir: str = "") -> Path | None:
    try:
        import review_flow as rf  # noqa: PLC0415
        roots = rf._all_roots()
    except Exception:  # noqa: BLE001
        data_root = Path(os.environ.get("DSH_AI_VIDEO_ROOT") or (Path.home() / "Documents" / "DSH AI视频解说"))
        local = os.environ.get("LOCALAPPDATA")
        roots = [data_root / "review"]
        if local:
            roots.append(Path(local) / "DSH-AIVideo" / "review")
        roots.append(_HERE.parent / ".review-runs")
    best = None
    best_time = -1.0
    for root in roots:
        if not root or not root.is_dir():
            continue
        for d in root.iterdir():
            state_path = d / "state.json"
            if not state_path.is_file():
                continue
            try:
                st = json.loads(state_path.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001
                continue
            if project_id and str(st.get("projectId") or "") == str(project_id):
                mt = state_path.stat().st_mtime
                if mt > best_time:
                    best, best_time = d, mt
            elif project_dir and str(st.get("projectDir") or "") == str(project_dir):
                mt = state_path.stat().st_mtime
                if mt > best_time:
                    best, best_time = d, mt
    return best


def _parse_global_hint(text: str) -> float:
    return _stamp(text)


def resolve_context(config: dict) -> dict:
    """汇总素材、集号、全局偏移、字幕与分场信息。"""
    cfg = config or {}
    run_dir = Path(str(cfg.get("runDir") or "")) if cfg.get("runDir") else None
    if run_dir and not run_dir.is_dir():
        run_dir = None
    project = None
    project_dir = None
    if cfg.get("projectId") or cfg.get("projectDir"):
        project, project_dir = _find_project(str(cfg.get("projectId") or cfg.get("projectDir") or ""))
    if not run_dir and project:
        run_dir = _find_run_for_project(str(project.get("id") or cfg.get("projectId") or ""),
                                        str(project_dir or ""))
    if not run_dir and project_dir:
        cand = Path(project_dir) / "review"
        if cand.is_dir():
            subs = [d for d in cand.iterdir() if (d / "state.json").is_file()]
            if subs:
                run_dir = max(subs, key=lambda d: (d / "state.json").stat().st_mtime)

    state = {}
    if run_dir and (run_dir / "state.json").is_file():
        try:
            state = json.loads((run_dir / "state.json").read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            state = {}

    files: list[str] = []
    explicit_dir = str(cfg.get("dir") or "").strip()
    if explicit_dir:
        if Path(explicit_dir).is_file() and Path(explicit_dir).suffix.lower() in EPISODE_EXTS:
            files = [explicit_dir]
        else:
            files = list_episodes(explicit_dir)
    if not files and state.get("materials"):
        files = [str(x) for x in state.get("materials") if x]
    if not files and project:
        for item in project.get("materials") or []:
            path = item.get("path") if isinstance(item, dict) else item
            if path:
                files.append(str(path))
        if not files and project.get("config", {}).get("video"):
            files = [str(project["config"]["video"])]
    files = [str(Path(f)) for f in files if str(f)]
    files.sort(key=natural_key)

    # 某些旧项目 materials 里可能是混剪而非剧集；保持宽松但优先存在文件
    existing = [f for f in files if Path(f).is_file()]
    if existing:
        files = existing

    durations = []
    for f in files:
        d = 0.0
        if project:
            for item in project.get("materials") or []:
                if isinstance(item, dict) and os.path.basename(str(item.get("path") or "")) == os.path.basename(f):
                    d = float(item.get("duration") or 0)
        if d <= 0:
            d = probe_duration(f)
        durations.append(round(d, 3))

    # episodeOffsets：优先按文件名匹配，其次按位置，缺省用累计时长
    offset_items = state.get("episodeOffsets") or []
    offset_by_name = {}
    offset_by_index = {}
    for item in offset_items:
        if not isinstance(item, dict):
            continue
        nm = str(item.get("name") or "").strip().lower()
        if nm:
            offset_by_name[nm] = item
        try:
            offset_by_index[int(item.get("index") or 0)] = item
        except Exception:  # noqa: BLE001
            pass
    episodes = []
    episode_list = []
    cum = 0.0
    for pos, (f, d) in enumerate(zip(files, durations), 1):
        name = os.path.basename(f)
        number = _episode_number(name, pos)
        item = offset_by_name.get(name.lower()) or offset_by_index.get(pos)
        if item is not None and (item.get("offset") is not None):
            offset = float(item.get("offset") or 0.0)
            dur = float(item.get("duration") or 0.0) or d
        else:
            offset = cum
            dur = d
        if dur <= 0:
            dur = max(0.0, offset + 0.0 - offset) if False else d
        ep = {
            "number": number,
            "position": pos,
            "file": f,
            "name": name,
            "offset": round(offset, 3),
            "duration": round(dur, 3),
            "globalEnd": round(offset + dur, 3),
        }
        episodes.append(ep)
        episode_list.append(ep)
        cum = max(cum, offset + dur)
    by_number = {}
    for ep in episodes:
        by_number.setdefault(ep["number"], ep)
    by_name = {}
    for ep in episodes:
        by_name[ep["name"].lower()] = ep
    by_pos = {ep["position"]: ep for ep in episodes}

    # ── 字幕 ──
    cues: list[dict] = []
    subtitle_basis = ""
    transcript_paths = []
    if run_dir:
        for nm in ("02-corrected.srt", "01-transcript.srt"):
            p = run_dir / nm
            if p.is_file():
                transcript_paths.append(p)
    if cfg.get("srt"):
        p = Path(str(cfg["srt"]))
        if p.is_file():
            transcript_paths.insert(0, p)
    used_transcript = None
    if transcript_paths:
        path = transcript_paths[0]
        raw = path.read_text(encoding="utf-8-sig", errors="replace")
        rows = _parse_transcript_sections(raw)
        has_sections = any(r.get("section") for r in rows)
        if rows:
            used_transcript = str(path)
            total_span = sum(ep["duration"] for ep in episodes) or 0.0
            explicit_single_ep = None
            if str(path) == str(cfg.get("srt") or "") and not has_sections and len(episodes) > 1:
                stem_low = path.stem.lower()
                for cand in episodes:
                    if Path(cand["name"]).stem.lower() == stem_low:
                        explicit_single_ep = cand
                        break
                if explicit_single_ep is None:
                    digits = re.findall(r"\d+", stem_low)
                    if digits:
                        num = int(digits[-1])
                        for cand in episodes:
                            if int(cand["number"]) == num:
                                explicit_single_ep = cand
                                break
                if explicit_single_ep is None:
                    max_end = max((float(r["end"]) for r in rows), default=0.0)
                    first_dur = float(episodes[0]["duration"] or 0)
                    if first_dur and max_end <= first_dur + 0.5:
                        explicit_single_ep = episodes[0]
            for row in rows:
                ep = None
                if has_sections and row.get("section"):
                    ep = by_name.get(str(row.get("name") or "").strip().lower())
                    if ep is None:
                        ep = by_pos.get(int(row.get("section") or 0))
                if ep is None and explicit_single_ep is not None:
                    ep = explicit_single_ep
                if ep is None:
                    # 单文件或未标记：按全局时间落入的集区间判断
                    gs = row["start"]
                    if has_sections:
                        # 带 # 视频 标记的合并字幕时间码是全局时间，按集窗口分配
                        for cand in episodes:
                            if cand["offset"] - 0.05 <= gs < cand["globalEnd"] + 0.05:
                                ep = cand
                                break
                    elif len(episodes) == 1:
                        ep = episodes[0]
                    else:
                        # 无标记多集：若时间落在累计时长内按全局解释
                        if total_span and gs <= total_span + 0.5:
                            for cand in episodes:
                                if cand["offset"] - 0.05 <= gs < cand["globalEnd"] + 0.05:
                                    ep = cand
                                    break
                        else:
                            ep = episodes[0]
                if ep is None:
                    continue
                # 合并字幕/带标记字幕的时间是全局时间；单集或显式单独 srt 视为集内时间
                global_times = (bool(has_sections) or (len(episodes) > 1 and used_transcript and Path(used_transcript).parent == run_dir)) and explicit_single_ep is None
                local_start = row["start"] - ep["offset"] if global_times else row["start"]
                local_end = row["end"] - ep["offset"] if global_times else row["end"]
                local_start = max(0.0, min(ep["duration"] or local_end, local_start)) if ep["duration"] else max(0.0, local_start)
                local_end = max(local_start + 0.05, local_end)
                if ep["duration"]:
                    local_end = min(ep["duration"], local_end)
                cues.append({
                    "episode": ep["number"],
                    "start": round(local_start, 3),
                    "end": round(local_end, 3),
                    "text": row["text"],
                    "globalStart": round(local_start + ep["offset"], 3),
                })
            subtitle_basis = f"复用字幕文件：{Path(used_transcript).name}（{'全局时间+集偏移换算' if global_times else '集内时间'}）"
    if not cues:
        # 回退：剧集同名 srt（1.mp4 -> 1.srt）
        found = 0
        for ep in episodes:
            stem = Path(ep["file"]).stem
            for cand in (Path(ep["file"]).with_suffix(".srt"), Path(ep["file"]).parent / f"{stem}.srt"):
                if cand.is_file():
                    for cue in _srt_cues(cand.read_text(encoding="utf-8-sig", errors="replace")):
                        s = max(0.0, cue["start"])
                        e = min(ep["duration"], cue["end"]) if ep["duration"] else cue["end"]
                        if e > s + 0.03:
                            cues.append({"episode": ep["number"], "start": round(s, 3), "end": round(e, 3),
                                         "text": cue["text"], "globalStart": round(s + ep["offset"], 3)})
                    found += 1
                    break
        if cues:
            subtitle_basis = f"复用同目录分集字幕（{found} 集）"
    if cues:
        cues.sort(key=lambda c: (by_number.get(c["episode"], {}).get("position", 0), c["start"]))
    else:
        subtitle_basis = "缺少对白字幕/人声识别结果"

    # ── 分场 beats ──
    raw_beats = []
    beats_path = run_dir / "03-assets.json" if run_dir else None
    if beats_path and beats_path.is_file():
        try:
            story = json.loads(beats_path.read_text(encoding="utf-8"))
            raw_beats = story.get("beats") or []
        except Exception:  # noqa: BLE001
            raw_beats = []
    beats = []
    invalid_beats = []
    for i, b in enumerate(raw_beats, 1):
        if not isinstance(b, dict):
            continue
        try:
            ep_no = int(b.get("episode") or 1)
        except Exception:  # noqa: BLE001
            ep_no = 1
        ep = by_number.get(ep_no)
        if ep is None and 1 <= ep_no <= len(episodes):
            # 模型按字幕分节序号输出集号（非连续文件名时也能对上）
            ep = by_pos.get(ep_no)
        bid = str(b.get("id") or f"b{i:02d}")
        base = {
            "id": bid,
            "episode": ep_no,
            "title": str(b.get("title") or "").strip(),
            "what": str(b.get("what") or "").strip(),
            "line": str(b.get("line") or "").strip(),
            "type": str(b.get("type") or "").strip(),
            "emotion": str(b.get("emotion") or "").strip(),
            "importance": max(1, min(5, int(b.get("importance") or 3))),
            "hook": bool(b.get("hook")),
            "startStamp": str(b.get("start") or ""),
            "endStamp": str(b.get("end") or ""),
        }
        if ep is None:
            invalid_beats.append({**base, "reason": "错集：素材中没有这一集"})
            continue
        gs = _stamp(b.get("start"))
        ge = _stamp(b.get("end"))
        # 若带 local 标记则视为集内时间
        if b.get("localStart") is not None:
            ls = float(b.get("localStart") or 0)
            le = float(b.get("localEnd") or (ls + float(b.get("seconds") or 0)))
        else:
            ls = gs - ep["offset"]
            le = ge - ep["offset"]
        dur = ep["duration"] or 0.0
        tol = 0.75
        if ls < -tol or (dur and ls >= dur - 0.15):
            invalid_beats.append({**base, "reason": "越界或错集：全局时间不属于本集范围"})
            continue
        if dur:
            le = min(dur, le)
            ls = max(0.0, min(dur - 0.1, ls))
        if le <= ls + 0.15:
            le = min(dur, ls + max(0.5, _stamp(b.get("seconds")) or 1.5)) if dur else ls + 1.5
        if le <= ls + 0.1:
            invalid_beats.append({**base, "reason": "时长无效"})
            continue
        beats.append({
            **base,
            "file": ep["file"],
            "localStart": round(ls, 3),
            "localEnd": round(le, 3),
            "duration": round(le - ls, 3),
            "globalStart": round(ls + ep["offset"], 3),
            "globalEnd": round(le + ep["offset"], 3),
            "epPos": ep["position"],
        })
    beats.sort(key=lambda b: (b["epPos"], b["localStart"], b["localEnd"]))

    # ── 镜头/场景边界（可选，用来自动保护动作/过场） ──
    shots_by_episode: dict[int, list[float]] = {}
    shots_path = run_dir / "02-shots.json" if run_dir else None
    if shots_path and shots_path.is_file():
        try:
            shots_doc = json.loads(shots_path.read_text(encoding="utf-8"))
            for sh in shots_doc.get("shots") or []:
                if not isinstance(sh, dict):
                    continue
                ep_no = None
                try:
                    ep_no = int(sh.get("episode") or 0)
                except Exception:  # noqa: BLE001
                    ep_no = 0
                if not ep_no and sh.get("source"):
                    ep = by_name.get(os.path.basename(str(sh["source"])).lower())
                    ep_no = ep["number"] if ep else 0
                if not ep_no:
                    continue
                # shots 的 start/end 是全局轴；localStart 是集内轴
                if sh.get("localStart") is not None:
                    boundary = float(sh.get("start") if float(sh.get("start") or 0) <= (by_number.get(ep_no, {}).get("duration") or 1e9) else sh.get("localStart")) or float(sh.get("localStart"))
                else:
                    ep = by_number.get(ep_no)
                    boundary = float(sh.get("start") or 0) - (ep["offset"] if ep else 0.0)
                if boundary and boundary > 0:
                    shots_by_episode.setdefault(ep_no, []).append(round(boundary, 3))
            for k in shots_by_episode:
                shots_by_episode[k] = sorted(set(shots_by_episode[k]))
        except Exception:  # noqa: BLE001
            shots_by_episode = {}

    return {
        "dir": explicit_dir or (str(Path(files[0]).parent) if files else ""),
        "runDir": str(run_dir) if run_dir else "",
        "projectId": str((project or {}).get("id") or cfg.get("projectId") or ""),
        "projectDir": str(project_dir) if project_dir else "",
        "episodes": episodes,
        "allEpisodes": [dict(ep) for ep in episodes],
        "allCues": [dict(c) for c in cues],
        "byNumber": by_number,
        "byName": by_name,
        "byPos": by_pos,
        "cues": cues,
        "beats": beats,
        "invalidBeats": invalid_beats,
        "shotsByEpisode": shots_by_episode,
        "subtitleBasis": subtitle_basis,
        "subtitleFile": Path(used_transcript).name if used_transcript else "",
        "beatsBasis": (f"分场数据：03-assets.json（{len(beats)} 拍有效/{len(raw_beats)} 拍）" if raw_beats else "缺少 03-assets.json 分场信息"),
        "hasBeats": bool(raw_beats),
    }


# ── 旧模式规划（保持兼容并修复时间换算）─────────────────────────────────────


def plan_even(files: list[str], durations: list[float], target_seconds: float,
              seg_min: float, seg_max: float) -> list[dict]:
    """每集均匀取点，段内连续；总时长逼近 target。"""
    total = sum(durations)
    if total <= 0:
        raise RuntimeError("素材时长探测失败")
    if not files:
        raise RuntimeError("目录里没有视频文件")
    avg = min(seg_max, max(seg_min, 9.0))
    count = max(len(files), int(round(target_seconds / avg)))
    per_ep_counts = []
    for d in durations:
        k = max(1, int(round(count * (d / total))))
        k = min(k, max(1, int(d // seg_min)))
        per_ep_counts.append(k)
    while sum(per_ep_counts) > count + len(files):
        i = per_ep_counts.index(max(per_ep_counts))
        per_ep_counts[i] -= 1
    while sum(per_ep_counts) < count - len(files):
        i = per_ep_counts.index(min(per_ep_counts))
        per_ep_counts[i] += 1
    seg_len = max(seg_min, min(seg_max, target_seconds / max(1, sum(per_ep_counts))))
    rows = []
    for idx, (f, d, k) in enumerate(zip(files, durations, per_ep_counts), 1):
        if d < seg_min + 0.5:
            continue
        for j in range(k):
            start = (d * (j + 0.5) / k) - seg_len / 2.0
            start = max(0.0, min(start, d - seg_len))
            rows.append({"episode": idx, "file": f, "start": round(start, 2),
                         "end": round(min(d, start + seg_len), 2)})
    return rows


def _episode_table_from_state(state: dict, materials: list[str]) -> list[dict]:
    """从 state/materials 构建稳健的集表：支持非连续集号，按文件名匹配偏移。"""
    offsets = state.get("episodeOffsets") or []
    by_name = {}
    by_idx = {}
    for item in offsets:
        if not isinstance(item, dict):
            continue
        nm = str(item.get("name") or "").strip().lower()
        if nm:
            by_name[nm] = item
        try:
            by_idx[int(item.get("index") or 0)] = item
        except Exception:  # noqa: BLE001
            pass
    files = sorted([str(x) for x in materials if x], key=natural_key)
    table = []
    cum = 0.0
    for pos, f in enumerate(files, 1):
        name = os.path.basename(f)
        number = _episode_number(name, pos)
        item = by_name.get(name.lower()) or by_idx.get(pos)
        if item is not None:
            offset = float(item.get("offset") or 0.0)
            dur = float(item.get("duration") or 0.0)
        else:
            offset = cum
            dur = 0.0
        if dur <= 0:
            dur = probe_duration(f)
        row = {"number": number, "position": pos, "file": f, "name": name,
               "offset": round(offset, 3), "duration": round(dur, 3)}
        table.append(row)
        cum = max(cum, offset + dur)
    return table


def _fix_beat_rows(beats: list[dict], table: list[dict], seg_min: float = 0.0, seg_max: float = 1e9,
                   target_seconds: float = 1e9, min_importance: int = 4) -> list[dict]:
    """把全局时间拍换成集内入出点；过滤错集/越界/重复，按剧情正序输出。"""
    by_number: dict[int, dict] = {}
    by_pos: dict[int, dict] = {}
    for ep in table:
        by_number.setdefault(int(ep["number"]), ep)
        by_pos[int(ep["position"])] = ep
    pool = [b for b in beats if isinstance(b, dict)]
    strong = [b for b in pool if int(b.get("importance") or 0) >= min_importance]
    if strong:
        pool = strong
    rows = []
    for b in pool:
        try:
            ep_no = int(b.get("episode") or 1)
        except Exception:  # noqa: BLE001
            continue
        ep = by_number.get(ep_no)
        if ep is None and 1 <= ep_no <= len(table):
            ep = by_pos.get(ep_no)
        if ep is None:
            continue
        dur_ep = float(ep.get("duration") or 0)
        if b.get("localStart") is not None:
            gs = float(b.get("localStart") or 0)
            ge = float(b.get("localEnd") or (gs + float(b.get("seconds") or 0)))
        else:
            gs = _stamp(b.get("start"))
            ge = _stamp(b.get("end"))
            gs -= float(ep.get("offset") or 0)
            ge -= float(ep.get("offset") or 0)
        tol = 0.75
        if gs < -tol:
            continue
        if dur_ep > 0 and gs >= dur_ep - 0.1:
            continue
        if dur_ep > 0:
            gs = max(0.0, min(dur_ep - 0.05, gs))
            ge = min(dur_ep, ge)
        if ge <= gs + 0.05:
            ge = gs + max(0.5, float(b.get("seconds") or 1.5))
            if dur_ep > 0:
                ge = min(dur_ep, ge)
        length = ge - gs
        if length <= 0.05:
            continue
        clip_len = max(seg_min, min(seg_max, length)) if seg_min or seg_max < 1e8 else length
        rows.append({
            "episode": ep_no,
            "file": ep["file"],
            "start": round(gs, 3),
            "end": round(min(ge, gs + clip_len), 3),
            "beat": b.get("id"),
            "beatData": b,
            "importance": int(b.get("importance") or 0),
            "epPos": int(ep.get("position") or 0),
        })
    rows.sort(key=lambda r: (r["epPos"], r["start"], r["end"]))
    # 去重/去掉重叠：同一集里重叠的重复段只保留先出现（或较长的）一段
    deduped: list[dict] = []
    for row in rows:
        duplicate = False
        for prev in deduped:
            if prev["episode"] != row["episode"]:
                continue
            overlap = min(prev["end"], row["end"]) - max(prev["start"], row["start"])
            if overlap > 0.12:
                duplicate = True
                break
        if not duplicate:
            deduped.append(row)
    # 按时长目标截断
    out = []
    acc = 0.0
    for row in deduped:
        length = row["end"] - row["start"]
        if out and acc + length > target_seconds + 0.5:
            continue
        out.append(row)
        acc += length
        if acc >= target_seconds:
            break
    return out


def plan_highlight(run_dir: str, target_seconds: float, seg_min: float, seg_max: float) -> list[dict]:
    story = json.loads((Path(run_dir) / "03-assets.json").read_text(encoding="utf-8"))
    state = json.loads((Path(run_dir) / "state.json").read_text(encoding="utf-8"))
    materials = state.get("materials") or []
    if not materials and state.get("video"):
        materials = [state["video"]]
    table = _episode_table_from_state(state, materials)
    rows = _fix_beat_rows(story.get("beats") or [], table, seg_min=seg_min, seg_max=seg_max,
                          target_seconds=target_seconds, min_importance=4)
    result = []
    for row in rows:
        b = row.get("beatData") or {}
        result.append({
            "episode": row["episode"],
            "file": row["file"],
            "start": row["start"],
            "end": row["end"],
            "beat": row.get("beat"),
            "importance": row["importance"],
            "what": b.get("what"),
            "line": b.get("line"),
        })
    return result


# ── 新剧情连贯规划 ───────────────────────────────────────────────────────────


def _preset_key(name: str) -> str:
    text = str(name or "").strip().lower()
    if text in ("drama_rough", "rough", "短剧粗剪"):
        return "drama_rough"
    if text in ("drama_viral", "viral", "fast", "爆款", "爆款快剪", "快剪"):
        return "drama_viral"
    if text in ("xianxia", "xiuxian", "修仙", "仙侠"):
        return "xianxia"
    if text in ("guihai", "ghost", "怪谈", "鬼怪", "灵异"):
        return "guihai"
    return "custom" if text in ("", "custom", "自定义") else "xianxia"


def _roles_for(text: str, beat_type: str) -> list[str]:
    t = str(beat_type or "")
    roles = []
    if any(k in text for k in ("质问", "逼", "冲突", "反对", "判", "怒", "吵", "责", "不信")):
        roles.append("冲突")
    if any(k in text for k in ("约好", "约定", "提醒", "线索", "铺垫", "信息", "听说", "原来约定")):
        roles.append("铺垫")
    if any(k in text for k in ("选择", "决定", "放入", "嵌入", "拔剑", "敲", "拿出", "按进", "塞进")):
        roles.append("关键选择")
    if any(k in text for k in ("剑鸣", "转向", "滑出", "真相", "发现", "竟然", "反转", "结果", "照片")):
        roles.append("结果")
    if any(k in text for k in ("反应", "表情", "惊", "哭", "愣", "笑", "颤抖", "害怕", "愤怒")):
        roles.append("反应")
    if not roles:
        if t in ("冲突", "反转", "爽点"):
            roles.append("冲突" if t == "冲突" else "结果")
        elif t == "信息":
            roles.append("铺垫")
        else:
            roles.append("推进")
    return roles


def _clean_line(text: str) -> str:
    return PUNCT_RE.sub("", str(text or "")).strip()


def _chain_matches(text: str, chain: list[dict]) -> list[str]:
    steps = []
    for item in chain:
        if any(k in text for k in item["keywords"]):
            steps.append(item["step"])
    return steps


def _overlap(a0, a1, b0, b1) -> float:
    return max(0.0, min(a1, b1) - max(a0, b0))


def _union_length(intervals: list[tuple[float, float]]) -> float:
    if not intervals:
        return 0.0
    segs = sorted(intervals)
    total = 0.0
    cs, ce = segs[0]
    for s, e in segs[1:]:
        if s <= ce + 1e-6:
            ce = max(ce, e)
        else:
            total += ce - cs
            cs, ce = s, e
    total += ce - cs
    return total


def _story_candidates(ctx: dict, preset: dict) -> tuple[list[dict], list[dict], list[dict], str]:
    """生成候选拍（含字幕反查补齐关键链），返回 (candidates, invalid, chain, basis_note)。"""
    chain_cfg = preset.get("chain") or []
    candidates: list[dict] = []
    invalid: list[dict] = []
    note = ""
    by_number = ctx["byNumber"]

    def make_candidate(b: dict, idx: int) -> dict:
        text = " ".join([str(b.get("title") or ""), str(b.get("what") or ""), str(b.get("line") or "")])
        roles = _roles_for(text, b.get("type") or "")
        return {**b,
                "id": str(b.get("id") or f"c{idx:02d}"),
                "roles": roles,
                "chainSteps": [],
                "keywordSteps": _chain_matches(text, chain_cfg),
                "text": text,
                "score": 0.0,
                "hardExcluded": False,
                "excludeReason": "",
                "fake": False}

    # 真实 beats
    for i, b in enumerate(ctx.get("beats") or [], 1):
        candidates.append(make_candidate(b, i))
    invalid.extend(ctx.get("invalidBeats") or [])
    basis_note = "分场数据 03-assets.json" if candidates else ""

    # 分场缺失：用字幕对白段生成候选（保守但连贯）
    if not candidates and ctx.get("cues"):
        cues_by_ep: dict[int, list[dict]] = {}
        for c in ctx["cues"]:
            cues_by_ep.setdefault(c["episode"], []).append(c)
        made = 0
        for ep_no, ep_cues in cues_by_ep.items():
            ep = by_number.get(ep_no)
            if not ep:
                continue
            ep_cues.sort(key=lambda c: c["start"])
            group = []

            def flush():
                nonlocal group, made
                if not group:
                    return
                text = " ".join(c["text"] for c in group)
                s = max(0.0, group[0]["start"] - 0.10)
                e = min(ep["duration"] or group[-1]["end"] + 0.25, group[-1]["end"] + 0.20)
                has_q = any(re.search(r"[？?]|吗|呢|为什么|怎么|谁|什么", c["text"]) for c in group)
                has_twist = bool(TWIST_RE.search(text))
                is_recap = bool(RECAP_RE.search(text))
                made += 1
                base = {
                    "id": f"s{ep['position']:02d}-{made:02d}",
                    "episode": ep_no,
                    "title": text[:18],
                    "what": text[:60],
                    "line": group[0]["text"][:30],
                    "type": "反转" if has_twist else ("信息" if has_q else "推进"),
                    "emotion": "",
                    "importance": 5 if has_twist else (4 if has_q else 3),
                    "hook": False,
                    "file": ep["file"],
                    "localStart": round(s, 3),
                    "localEnd": round(e, 3),
                    "duration": round(e - s, 3),
                    "globalStart": round(s + ep["offset"], 3),
                    "globalEnd": round(e + ep["offset"], 3),
                    "epPos": ep["position"],
                    "isRecap": is_recap,
                }
                candidates.append(make_candidate(base, made))
                group = []

            prev_start = None
            for c in ep_cues:
                if group:
                    gap = c["start"] - group[-1]["end"]
                    dur = c["end"] - group[0]["start"]
                    if gap > 1.8 or dur > 9.0:
                        flush()
                if not group:
                    prev_start = c["start"]
                group.append(c)
            flush()
        basis_note = "无分场信息：按字幕对白段生成候选（保守回退）"

    # 关键剧情链分配：每组选最匹配的一拍（标题/描述/台词综合命中 + 优先互不重复）
    def assign_chain(items: list[dict]) -> dict[str, dict]:
        for c in items:
            c["chainSteps"] = []
        chosen: dict[str, dict] = {}
        for item in chain_cfg:
            step = item["step"]
            best = None
            best_score = 0.0
            for c in items:
                if c.get("hardExcluded") or RECAP_RE.search(c.get("text") or ""):
                    continue
                title = str(c.get("title") or "")
                text = c.get("text") or ""
                score = 0.0
                if c.get("forcedStep") == step:
                    score += 100.0
                if step in title:
                    score += 7.0
                elif step in text:
                    score += 5.0
                for kw in item["keywords"]:
                    if kw in title:
                        score += 2.5 + min(len(kw), 4) * 0.6
                    elif kw in text:
                        score += 1.6 + min(len(kw), 4) * 0.4
                if score <= 0:
                    continue
                if c.get("chainSteps"):
                    score -= 2.5  # 优先每个关键节拍由不同拍承担
                if score > best_score:
                    best, best_score = c, score
            if best is not None:
                best["chainSteps"].append(step)
                chosen[step] = best
        return chosen

    assign_chain(candidates)
    if chain_cfg and ctx.get("cues"):
        covered = set()
        for c in candidates:
            for s in c.get("chainSteps") or []:
                covered.add(s)
        for item in chain_cfg:
            step = item["step"]
            if step in covered:
                continue
            match_cue = None
            for cue in ctx["cues"]:
                if any(k in cue["text"] for k in item["keywords"]):
                    match_cue = cue
                    break
            if not match_cue:
                continue
            ep = by_number.get(match_cue["episode"])
            if not ep:
                continue
            s = max(0.0, match_cue["start"] - 0.35)
            e = min(ep["duration"] or match_cue["end"] + 0.5, match_cue["end"] + 0.45)
            text = match_cue["text"]
            base = {
                "id": f"k-{step}",
                "episode": ep["number"],
                "title": step,
                "what": text[:60],
                "line": text[:30],
                "type": "关键线索",
                "emotion": "",
                "importance": 5,
                "hook": False,
                "file": ep["file"],
                "localStart": round(s, 3),
                "localEnd": round(e, 3),
                "duration": round(e - s, 3),
                "globalStart": round(s + ep["offset"], 3),
                "globalEnd": round(e + ep["offset"], 3),
                "epPos": ep["position"],
                "fake": True,
            }
            cand = make_candidate(base, len(candidates) + 1)
            cand["forcedStep"] = step
            if step not in cand["roles"]:
                cand["roles"].insert(0, step)
            candidates.append(cand)
            covered.add(step)

    candidates.sort(key=lambda c: (c.get("epPos", 0), float(c.get("localStart") or 0), float(c.get("localEnd") or 0)))

    # 合并/去除重叠重复拍，标记回顾与重复台词
    merged: list[dict] = []
    for cand in candidates:
        dup = None
        for prev in merged:
            if prev["episode"] != cand["episode"]:
                continue
            ov = _overlap(prev["localStart"], prev["localEnd"], cand["localStart"], cand["localEnd"])
            shorter = min(prev["localEnd"] - prev["localStart"], cand["localEnd"] - cand["localStart"])
            if ov > 0.05 and (ov >= 0.5 * max(0.1, shorter) or abs(prev["localStart"] - cand["localStart"]) < 0.2):
                dup = prev
                break
        if dup is not None:
            # 保留信息更丰富/更高重要度的一条；另一条记为重叠重复段（保留在未选列表便于查看/恢复）
            keep = cand if (cand["importance"], len(cand["text"])) > (dup["importance"], len(dup["text"])) else dup
            loser = dup if keep is cand else cand
            loser["hardExcluded"] = True
            loser["excludeReason"] = "重复段/前后重叠"
            merged.append(cand)
            continue
        merged.append(cand)

    seen_lines: dict[str, dict] = {}
    for cand in merged:
        line = _clean_line(cand.get("line"))
        text = cand.get("text") or ""
        if cand.get("isRecap") or RECAP_RE.search(text):
            cand["hardExcluded"] = True
            cand["excludeReason"] = "片头回顾/预告（无新剧情）"
        elif not cand.get("chainSteps") and cand.get("importance", 3) <= 2 and not re.search(r"[？?]|吗|为什么|怎么|谁", text):
            cand["hardExcluded"] = True
            cand["excludeReason"] = "过场/无新信息"
        if len(line) >= 3:
            if line in seen_lines and seen_lines[line].get("episode") == cand.get("episode"):
                cand["hardExcluded"] = True
                cand["excludeReason"] = "重复台词（无新信息）"
            elif line not in seen_lines:
                seen_lines[line] = cand
    assign_chain(merged)
    for c in merged:
        if c.get("chainSteps"):
            for s in c["chainSteps"]:
                if s not in c["roles"]:
                    c["roles"].insert(0, s)
    return merged, invalid, chain_cfg, basis_note


def _score_candidates(candidates: list[dict], preset: dict) -> None:
    types = preset.get("types") or {}
    for c in candidates:
        if c.get("hardExcluded"):
            c["score"] = -99.0
            continue
        score = float(c.get("importance") or 3) * 2.4
        score += float(types.get(c.get("type") or "", 0.0))
        if c.get("hook"):
            score += 0.4
        if c.get("chainSteps"):
            score += 5.0 + 1.0 * len(c["chainSteps"])
        score += 0.5 * len([s for s in (c.get("keywordSteps") or []) if s not in (c.get("chainSteps") or [])])
        if "冲突" in c.get("roles", []):
            score += 1.2
        if "关键选择" in c.get("roles", []):
            score += 1.6
        if "结果" in c.get("roles", []):
            score += 1.4
        if "铺垫" in c.get("roles", []):
            score += 0.6
        if re.search(r"[？?]|吗|为什么|怎么|谁", c.get("text") or ""):
            score += 0.5
        c["score"] = round(score, 3)


def _build_story_clips(selected: list[dict], ctx: dict, merge_gap: float = 2.2,
                       max_clip: float = 42.0, pad_head: float = 0.08, pad_tail: float = 0.12) -> list[dict]:
    by_number = ctx["byNumber"]
    selected = sorted(selected, key=lambda c: (c.get("epPos", 0), float(c.get("localStart") or 0)))
    groups: list[list[dict]] = []
    for c in selected:
        if groups:
            g = groups[-1]
            last = g[-1]
            if (last["episode"] == c["episode"] and
                    float(c["localStart"]) - float(last["localEnd"]) <= merge_gap and
                    float(c["localEnd"]) - float(g[0]["localStart"]) <= max_clip):
                g.append(c)
                continue
        groups.append([c])
    clips = []
    for gi, g in enumerate(groups, 1):
        ep = by_number.get(g[0]["episode"])
        if not ep:
            continue
        s = float(g[0]["localStart"])
        e = float(g[-1]["localEnd"])
        dur_ep = float(ep["duration"] or 0)
        # 轻微前后卷，避免切在语音起音上；不与相邻片段重叠
        start = max(0.0, s - pad_head)
        end = min(dur_ep or e + pad_tail, e + pad_tail)
        roles = []
        titles = []
        for c in g:
            for r in c.get("roles") or []:
                if r not in roles:
                    roles.append(r)
            if c.get("title") and c["title"] not in titles:
                titles.append(c["title"])
        reason_parts = []
        label_seq = []
        for c in g:
            label = str(c.get("title") or "").strip()
            if not label:
                label = (c.get("roles") or [""])[0]
            if label and label not in label_seq:
                label_seq.append(label)
        if not label_seq:
            label_seq = roles[:5]
        if label_seq:
            reason_parts.append("剧情连贯：" + "→".join(label_seq[:5]))
        if any("关键选择" in (c.get("roles") or []) for c in g) or any(re.search(r"[？?]", c.get("text") or "") for c in g):
            reason_parts.append("保留完整问答/因果")
        clips.append({
            "id": f"clip{gi:02d}",
            "episode": ep["number"],
            "file": ep["file"],
            "sourceStart": round(start, 3),
            "sourceEnd": round(end, 3),
            "duration": round(end - start, 3),
            "reason": "；".join(reason_parts) or "剧情连贯选段",
            "titles": titles[:6],
            "beatIds": [c["id"] for c in g],
            "roles": roles,
            "importance": max(int(c.get("importance") or 0) for c in g),
            "isKey": any(int(c.get("importance") or 0) >= 4 or c.get("chainSteps") for c in g),
            "beats": g,
        })
    return clips


def story_plan(ctx: dict, config: dict, preset: dict) -> dict:
    """剧情连贯选段。返回 {clips, removed, chain, warnings, basis, distribution}。"""
    warnings: list[str] = []
    auto = config.get("autoDuration") is True
    target = float(config.get("target") or 120)
    speed = float(config.get("speed") or preset.get("speed") or 1.0)
    source_budget = max(5.0, target * speed)
    restored = set(str(x) for x in (config.get("restoreBeats") or []))
    candidates, invalid, chain_cfg, basis_note = _story_candidates(ctx, preset)
    _score_candidates(candidates, preset)

    if not candidates and not auto:
        warnings.append("没有分场信息，也没有字幕对白；无法判断剧情连贯，改用均匀连续取段（旧模式回退）。")
        files = [ep["file"] for ep in ctx["episodes"]]
        durs = [ep["duration"] for ep in ctx["episodes"]]
        rows = plan_even(files, durs, source_budget, float(config.get("segMin") or 5),
                         float(config.get("segMax") or 14))
        if config.get("groupCount"):
            fraction = min(1.0, source_budget / max(sum(durs), 0.001))
            rows = [{"episode": i, "start": duration * (1 - fraction) / 2,
                     "end": duration * (1 + fraction) / 2}
                    for i, duration in enumerate(durs, 1) if duration > 0]
        pos_to_ep = {ep["position"]: ep for ep in ctx["episodes"]}
        clips = []
        for i, r in enumerate(rows, 1):
            ep = pos_to_ep.get(int(r.get("episode") or 0)) or ctx["episodes"][0]
            clips.append({
                "id": f"clip{i:02d}", "episode": ep["number"], "file": ep["file"],
                "sourceStart": float(r["start"]), "sourceEnd": float(r["end"]),
                "duration": round(float(r["end"]) - float(r["start"]), 3),
                "reason": "保守回退：无字幕/分场信息，均匀连续取段",
                "titles": [], "beatIds": [], "roles": [], "importance": 3,
                "isKey": False, "beats": [],
            })
        return {
            "clips": clips, "removed": [], "chain": [], "warnings": warnings,
            "basis": {"story": "无分场/无字幕：均匀连续回退", "chain": "未检测"},
            "distribution": {}, "invalidBeats": invalid,
        }

    # 没有真实分场、只有字幕对白段时：若目标时长足以容纳整部素材，保留完整分集，
    # 不做破坏连贯性的删段，只由后续对白间隙压缩提速（保守回退）。
    if auto:
        return _story_ext().auto_story_plan(ctx, config, preset, candidates, chain_cfg, warnings, restored, invalid)
    if not ctx.get("hasBeats"):
        total_src = sum(float(ep.get("duration") or 0) for ep in ctx["episodes"])
        if auto or (total_src > 0 and source_budget >= total_src * 0.92):
            clips = []
            for i, ep in enumerate(ctx["episodes"], 1):
                dur = float(ep.get("duration") or 0)
                if dur <= (0 if auto else 0.2):
                    continue
                clips.append({
                    "id": f"clip{i:02d}", "episode": ep["number"], "file": ep["file"],
                    "sourceStart": 0.0, "sourceEnd": round(dur, 3),
                    "duration": round(dur, 3),
                    "reason": "自动时长：按原顺序保留剧情" if auto else "无分场信息：保留完整分集以维持剧情连贯，仅压缩普通对白间隙",
                    "titles": [], "beatIds": [], "roles": [], "importance": 3,
                    "isKey": False, "beats": [],
                })
            chain_report = []
            for item in chain_cfg:
                matched = [c for c in candidates if item["step"] in (c.get("chainSteps") or [])]
                best = sorted(matched, key=lambda c: (c.get("fake", False), -(c.get("score") or 0)))[0] if matched else None
                chain_report.append({
                    "step": item["step"], "found": bool(best),
                    "beatId": best["id"] if best else "",
                    "title": (best.get("title") or best.get("what") or "") if best else "",
                    "episode": best.get("episode") if best else None,
                    "localStart": best.get("localStart") if best else None,
                    "fake": bool(best.get("fake")) if best else False,
                })
            if auto and config.get("effects", {}).get("pushIn") and ctx.get("hasBeats"):
                expanded = []
                for clip in clips:
                    keys = [c for c in candidates if c["episode"] == clip["episode"] and
                            (c.get("chainSteps") or c.get("importance", 0) >= 4)]
                    bounds = sorted({0, clip["sourceEnd"]} | {t for c in keys for t in
                                    (c["localStart"], c["localEnd"]) if 0 < t < clip["sourceEnd"]})
                    for a, b in zip(bounds, bounds[1:]):
                        key = any(c["localStart"] <= a < c["localEnd"] for c in keys)
                        expanded.append(dict(clip, id=f"clip{len(expanded)+1:02d}", sourceStart=a,
                                             sourceEnd=b, duration=b-a, isKey=key))
                clips = expanded
            if not auto:
                warnings.append("缺少 03-assets.json 分场信息：已按字幕确认对白边界并保留完整分集，不做删段；对白间隙压缩按字幕+音频静音检测保守执行。")
            return {
                "clips": clips, "removed": [], "chain": chain_report, "warnings": warnings,
                "basis": {
                    "story": "自动时长：保留分集顺序，不按秒数截取或补齐" if auto else "无分场信息：保留完整分集（不删段），仅做对白间隙压缩（保守回退）",
                    "chain": "；".join(f"{x['step']}: {'✓' if x['found'] else '未找到'}" for x in chain_report) or "自定义预设未指定关键链",
                    "order": "按剧情时间顺序输出",
                },
                "distribution": {"开头": 0, "中段": 0, "结尾": 0},
                "invalidBeats": invalid,
            }

    # 选中的拍集合
    selected: list[dict] = []
    selected_ids: set[str] = set()

    def intervals_of(items: list[dict]) -> list[tuple[float, float]]:
        return [(float(c.get("epPos") or 0), float(c["localStart"])) for c in items]

    def union_all(items: list[dict]) -> float:
        by_ep: dict[int, list[tuple[float, float]]] = {}
        for c in items:
            by_ep.setdefault(int(c.get("epPos") or 0), []).append((float(c["localStart"]), float(c["localEnd"])))
        return sum(_union_length(v) for v in by_ep.values())

    def try_add(c: dict, force: bool = False) -> bool:
        nonlocal selected
        if c["id"] in selected_ids:
            return True
        if c.get("hardExcluded") and not force and c["id"] not in restored:
            return False
        probe = selected + [c]
        if union_all(probe) <= source_budget + 0.6 or force:
            selected = probe
            selected_ids.add(c["id"])
            return True
        return False

    # 1) 强制：用户恢复的误删拍 + 预设关键剧情链
    restored_cands = [c for c in candidates if c["id"] in restored]
    for c in restored_cands:
        try_add(c, force=True)
    chain_report = []
    chain_beats: dict[str, dict] = {}
    for item in chain_cfg:
        matched = [c for c in candidates if item["step"] in (c.get("chainSteps") or [])]
        if not matched:
            chain_report.append({"step": item["step"], "found": False, "beatId": "", "title": "", "time": ""})
            continue
        # 优先使用非 fake、最接近时间顺序的匹配
        best = sorted(matched, key=lambda c: (c.get("fake", False), -(c.get("score") or 0)))[0]
        chain_beats[item["step"]] = best
        # 关键链拍即使超预算也优先保留（完整段落优先）
        if not try_add(best, force=True):
            # force=True 总是加入
            pass
        chain_report.append({
            "step": item["step"], "found": True, "beatId": best["id"],
            "title": best.get("title") or best.get("what") or "",
            "episode": best.get("episode"), "localStart": best.get("localStart"),
            "fake": bool(best.get("fake")),
        })

    # 2) 铺垫/前置：反转/结果/关键选择前，尽量补一拍因果铺垫
    prereq_ids = set()
    for c in list(selected):
        if not any(r in ("结果", "反转", "关键选择") for r in (c.get("roles") or [])):
            continue
        prev = None
        for cand in candidates:
            if cand["episode"] != c["episode"] or cand["id"] == c["id"] or cand.get("hardExcluded"):
                continue
            if cand["localEnd"] <= c["localStart"] + 0.05:
                if prev is None or cand["localEnd"] > prev["localEnd"]:
                    prev = cand
        if prev is not None and prev["id"] not in selected_ids and (c["localStart"] - prev["localEnd"]) <= 25.0:
            prereq_ids.add(prev["id"])
            try_add(prev, force=False)

    # 3) 高光分布：开头/中段/结尾各优先保一处强拍
    all_valid = [c for c in candidates if not c.get("hardExcluded")]
    if all_valid:
        gmin = min(float(c.get("globalStart") or c.get("localStart") or 0) for c in all_valid)
        gmax = max(float(c.get("globalEnd") or c.get("localEnd") or 0) for c in all_valid)
        span = max(1.0, gmax - gmin)
        zones = [0.0, 1.0 / 3.0, 2.0 / 3.0, 1.0001]
        for zi in range(3):
            zone_cands = []
            for c in all_valid:
                g = float(c.get("globalStart") or c.get("localStart") or 0)
                t = (g - gmin) / span
                if zones[zi] <= t < zones[zi + 1]:
                    zone_cands.append(c)
            zone_cands.sort(key=lambda c: (-(c.get("score") or 0), c.get("epPos", 0), c.get("localStart", 0)))
            for c in zone_cands:
                if c["id"] in selected_ids:
                    break
                if try_add(c, force=False):
                    break

    # 如果选中的总源时长仍明显小于预算，按分数补入更多完整拍
    remaining = [c for c in candidates if not c.get("hardExcluded") and c["id"] not in selected_ids]
    remaining.sort(key=lambda c: (-(c.get("score") or 0), c.get("epPos", 0), c.get("localStart", 0)))
    for c in remaining:
        if union_all(selected) >= source_budget:
            break
        try_add(c, force=False)

    # 4) 必要过场：预算还有余量时，把夹在两个已选段之间、间隔较小的过场拍补上
    if union_all(selected) < source_budget * 0.98:
        selected_sorted = sorted(selected, key=lambda c: (c.get("epPos", 0), c.get("localStart", 0)))
        for c in candidates:
            if c["id"] in selected_ids or c.get("hardExcluded"):
                continue
            # 只补紧邻已选段的短过场
            adjacent = any(
                s["episode"] == c["episode"] and
                (0 <= c["localStart"] - s["localEnd"] <= 8.0 or 0 <= s["localStart"] - c["localEnd"] <= 8.0)
                for s in selected_sorted)
            if adjacent and (c.get("duration") or 0) <= 12.0:
                if not try_add(c, force=False):
                    break

    # 5) 预算超了：移除最低分的非强制拍，保证完整段落优先
    mandatory_ids = set(chain_beats.keys()) | {c["id"] for c in restored_cands}
    mandatory_ids = {chain_beats[s]["id"] for s in chain_beats} if chain_beats else set()
    mandatory_ids |= {c["id"] for c in restored_cands}
    while union_all(selected) > source_budget * 1.03:
        removable = [c for c in selected if c["id"] not in mandatory_ids]
        if not removable:
            break
        worst = min(removable, key=lambda c: (c.get("score") or 0, -(c.get("importance") or 0)))
        selected = [c for c in selected if c["id"] != worst["id"]]
        selected_ids.discard(worst["id"])

    selected_sorted = sorted(selected, key=lambda c: (c.get("epPos", 0), c.get("localStart", 0)))
    clips = _build_story_clips(selected_sorted, ctx)
    # 合并相邻拍后片段含必要过场/衔接空隙，若源片段明显超出目标预算，先移除非关键拍（优先保留完整重点段落）
    max_clip_src = source_budget * 1.12
    guard = 0
    while clips and sum(float(c.get("duration") or 0) for c in clips) > max_clip_src and guard < 40:
        guard += 1
        removable = [c for c in selected if c["id"] not in mandatory_ids]
        if not removable:
            break
        worst = min(removable, key=lambda c: (c.get("score") or 0, -(c.get("importance") or 0), c.get("localStart") or 0))
        selected = [c for c in selected if c["id"] != worst["id"]]
        selected_ids.discard(worst["id"])
        selected_sorted = sorted(selected, key=lambda c: (c.get("epPos", 0), c.get("localStart", 0)))
        clips = _build_story_clips(selected_sorted, ctx)

    # 记录未选中的拍及原因
    selected_id_set = {c["id"] for c in selected}
    removed = []
    for c in candidates:
        if c["id"] in selected_id_set:
            continue
        if c.get("hardExcluded"):
            reason = c.get("excludeReason") or "无新信息/重复"
        elif c["id"] in prereq_ids:
            reason = "超出目标时长（优先保留关键因果段落）"
        else:
            reason = "超出目标时长/可由其他高光替代（时长紧优先完整重点段落）"
        removed.append({
            "id": c["id"], "episode": c.get("episode"),
            "start": c.get("localStart"), "end": c.get("localEnd"),
            "duration": c.get("duration"), "title": c.get("title") or "",
            "what": c.get("what") or "", "line": c.get("line") or "",
            "importance": c.get("importance") or 0, "reason": reason,
            "hardExcluded": bool(c.get("hardExcluded")),
        })
    for b in invalid:
        removed.append({
            "id": b.get("id"), "episode": b.get("episode"), "start": None, "end": None,
            "duration": None, "title": b.get("title") or "", "what": b.get("what") or "",
            "line": b.get("line") or "", "importance": b.get("importance") or 0,
            "reason": b.get("reason") or "错集/越界", "hardExcluded": True,
        })

    # 分布统计
    distribution = {}
    if clips:
        gmin = min(float(c.get("globalStart") or 0) for c in selected_sorted)
        gmax = max(float(c.get("globalEnd") or 0) for c in selected_sorted)
        span = max(1.0, gmax - gmin)
        for name, lo, hi in (("开头", 0.0, 1 / 3), ("中段", 1 / 3, 2 / 3), ("结尾", 2 / 3, 1.0001)):
            n = 0
            for c in selected_sorted:
                g = float(c.get("globalStart") or 0)
                if lo <= (g - gmin) / span < hi:
                    n += 1
            distribution[name] = n
    chain_missing = [x["step"] for x in chain_report if not x["found"]]
    if chain_missing and ctx.get("hasBeats"):
        warnings.append("未在分场/字幕中找到预设关键剧情链：" + "、".join(chain_missing) + "（不编造剧情，仅按现有素材选段）。")
    if len(clips) and clips[0].get("sourceStart", 0) > 0:
        pass
    basis = {
        "story": basis_note,
        "chain": ("；".join(f"{x['step']}: {'✓' if x['found'] else '未找到'}" for x in chain_report)
                  if chain_report else "自定义预设未指定关键链"),
        "order": "按剧情时间顺序输出；不把结局/谜底提前",
    }
    return {
        "clips": clips, "removed": removed, "chain": chain_report,
        "warnings": warnings, "basis": basis, "distribution": distribution,
        "invalidBeats": invalid,
    }


# ── 音频静音检测 & 对白间隙压缩 ────────────────────────────────────────────────


_SILENCE_CACHE: dict[tuple, dict] = {}


def detect_silence(path: str, clip_start: float, clip_end: float, noise_db: float = SILENCE_DB) -> dict:
    key = (path, round(clip_start, 3), round(clip_end, 3), noise_db)
    if key in _SILENCE_CACHE:
        return _SILENCE_CACHE[key]
    dur = max(0.05, clip_end - clip_start)
    ok = False
    silences = []
    raw = ""
    try:
        res = _run([FFMPEG, "-hide_banner", "-nostats", "-ss", f"{clip_start:.3f}", "-t", f"{dur:.3f}",
                    "-i", path, "-vn", "-af", f"silencedetect=noise={noise_db}dB:d=0.08",
                    "-f", "null", "-"], capture_output=True, timeout=300)
        raw = (res.stderr or b"").decode("utf-8", "replace")
        starts = [float(m.group(1)) for m in re.finditer(r"silence_start:\s*(-?[\d.]+)", raw)]
        ends = [float(m.group(1)) for m in re.finditer(r"silence_end:\s*(-?[\d.]+)", raw)]
        for i, s in enumerate(starts):
            e = ends[i] if i < len(ends) else dur
            s = max(0.0, s) + clip_start
            e = min(dur, e) + clip_start
            if e > s + 0.04:
                silences.append((s, e))
        if starts and len(ends) < len(starts):
            # 结尾静音到片段结束
            s = max(0.0, starts[-1]) + clip_start
            e = clip_end
            if e > s + 0.04:
                silences.append((s, e))
        ok = res.returncode == 0
    except Exception:  # noqa: BLE001
        ok = False
    result = {"ok": ok, "silences": silences, "raw_tail": raw[-300:], "noiseDb": noise_db}
    _SILENCE_CACHE[key] = result
    return result


def _subtract_intervals(base: tuple[float, float], cuts: list[tuple[float, float]]) -> list[tuple[float, float]]:
    pieces = [base]
    for cs, ce in sorted(cuts):
        next_pieces = []
        for s, e in pieces:
            if ce <= s + 1e-6 or cs >= e - 1e-6:
                next_pieces.append((s, e))
                continue
            if cs > s + 1e-6:
                next_pieces.append((s, min(cs, e)))
            if ce < e - 1e-6:
                next_pieces.append((max(ce, s), e))
        pieces = next_pieces
    return [(s, e) for s, e in pieces if e - s > 0.03]


def _compress_gaps_legacy(ctx: dict, clips: list[dict], config: dict) -> dict:
    """对白间隙压缩：只缩普通长空隙的中段；保护句首句尾、重叠语音、敲门/剑鸣等非对白声音。"""
    gap_cfg = config.get("gap") if isinstance(config.get("gap"), dict) else {}
    enabled = bool(config.get("gapCompress", gap_cfg.get("enabled", True)))
    gap_min = float(config.get("gapMin", gap_cfg.get("minGap", 0.7)) or 0.7)
    margin = float(config.get("gapMargin", gap_cfg.get("edgeMargin", 0.16)) or 0.16)
    min_cut = float(config.get("gapMinCut", gap_cfg.get("minCut", MIN_GAP_CUT)) or MIN_GAP_CUT)
    silence_db = float(config.get("gapSilenceDb", gap_cfg.get("silenceDb", SILENCE_DB)) or SILENCE_DB)
    restored = set(str(x) for x in (config.get("restoredCuts") or gap_cfg.get("restoredCuts") or []))
    protected_in = config.get("protectedRanges") or gap_cfg.get("protected") or []
    warnings: list[str] = []
    decisions: list[dict] = []
    cuts: list[dict] = []
    segments: list[dict] = []
    basis_parts: list[str] = []
    blocked_by_sound = 0

    by_ep = ctx["byNumber"]
    cues_by_ep: dict[int, list[dict]] = {}
    for cue in ctx.get("cues") or []:
        cues_by_ep.setdefault(int(cue["episode"]), []).append(cue)
    for k in cues_by_ep:
        cues_by_ep[k].sort(key=lambda c: c["start"])

    protected_by_ep: dict[int, list[tuple[float, float]]] = {}
    for item in protected_in:
        if not isinstance(item, dict):
            continue
        try:
            ep_no = int(item.get("episode") or 1)
            s = float(item.get("start") if item.get("start") is not None else 0)
            e = float(item.get("end") if item.get("end") is not None else 0)
        except Exception:  # noqa: BLE001
            continue
        if e < s:
            s, e = e, s
        if e - s <= 0.02:
            continue
        ep = by_ep.get(ep_no)
        if ep and ep["duration"]:
            s = max(0.0, min(ep["duration"], s))
            e = max(0.0, min(ep["duration"], e))
        if e - s > 0.02:
            protected_by_ep.setdefault(ep_no, []).append((s, e))

    if not enabled:
        basis_parts.append("对白间隙压缩：已关闭（保留原速原声空隙）")
        for ci, clip in enumerate(clips, 1):
            segments.append({
                "clipId": clip.get("id") or f"clip{ci:02d}", "clipIndex": ci,
                "episode": clip["episode"], "file": clip["file"],
                "sourceStart": float(clip["sourceStart"]), "sourceEnd": float(clip["sourceEnd"]),
                "duration": round(float(clip["sourceEnd"]) - float(clip["sourceStart"]), 3),
                "reason": clip.get("reason") or "选段",
                "isKey": bool(clip.get("isKey")), "beatIds": clip.get("beatIds") or [],
                "importance": clip.get("importance") or 3,
            })
        return {"clips": clips, "cuts": cuts, "segments": segments, "decisions": decisions,
                "warnings": warnings, "basis": "；".join(basis_parts), "gapEnabled": False}

    no_cue_eps = set()
    file_silence_failed = set()
    for ci, clip in enumerate(clips, 1):
        clip_id = clip.get("id") or f"clip{ci:02d}"
        ep_no = int(clip["episode"])
        ep = by_ep.get(ep_no)
        c_start = max(0.0, float(clip["sourceStart"]))
        c_end = float(clip["sourceEnd"])
        ep_cues = [c for c in cues_by_ep.get(ep_no, []) if c["end"] > c_start + 0.02 and c["start"] < c_end - 0.02]
        if not ep_cues:
            no_cue_eps.add(ep_no)
            # 缺少对白边界：保守不剪
            segments.append({
                "clipId": clip_id, "clipIndex": ci, "episode": ep_no, "file": clip["file"],
                "sourceStart": round(c_start, 3), "sourceEnd": round(c_end, 3),
                "duration": round(c_end - c_start, 3), "reason": clip.get("reason") or "选段",
                "isKey": bool(clip.get("isKey")), "beatIds": clip.get("beatIds") or [],
                "importance": clip.get("importance") or 3,
            })
            decisions.append({
                "episode": ep_no, "gapStart": c_start, "gapEnd": c_end, "decision": "keep",
                "reason": "缺少本集对白字幕/人声边界，保守不剪（仅低音量不足以判断）",
                "clipId": clip_id,
            })
            continue
        # 语音区间（含重叠合并）+ 显式保护段
        occ = [(max(c_start, c["start"]), min(c_end, c["end"])) for c in ep_cues]
        occ = [(s, e) for s, e in occ if e > s + 0.02]
        for ps, pe in protected_by_ep.get(ep_no, []):
            s, e = max(c_start, ps), min(c_end, pe)
            if e > s + 0.02:
                occ.append((s, e))
        occ.sort()
        merged_occ: list[tuple[float, float]] = []
        for s, e in occ:
            if merged_occ and s <= merged_occ[-1][1] + 0.02:
                merged_occ[-1] = (merged_occ[-1][0], max(merged_occ[-1][1], e))
            else:
                merged_occ.append((s, e))

        sil = detect_silence(clip["file"], c_start, c_end, silence_db)
        if not sil["ok"]:
            file_silence_failed.add(ep_no)
            warnings.append(f"第 {ep_no} 集音频静音检测失败，本段保守不剪对白间隙。")
        silence_intervals = sil["silences"]
        shots = [b for b in ctx.get("shotsByEpisode", {}).get(ep_no, []) if c_start < b < c_end]
        clip_cuts: list[dict] = []
        for idx in range(len(merged_occ) - 1):
            a_end = merged_occ[idx][1]
            b_start = merged_occ[idx + 1][0]
            gap_start = max(c_start, a_end)
            gap_end = min(c_end, b_start)
            gap_len = gap_end - gap_start
            if gap_len < gap_min - 1e-6:
                continue
            # 找到 gap 后的下一句台词，用于反转/关键台词前停顿保护
            next_cue = None
            for c in ep_cues:
                if abs(c["start"] - b_start) <= 0.12 or (c["start"] >= b_start - 0.05 and c["end"] <= gap_end + 30):
                    if next_cue is None or c["start"] < next_cue["start"]:
                        if c["start"] >= b_start - 0.12:
                            next_cue = c
                            break
            if next_cue is None:
                # 若 b_start 来自保护段，找其后的第一句
                later = [c for c in ep_cues if c["start"] >= b_start - 0.12]
                next_cue = later[0] if later else None
            cut_start = gap_start + margin
            cut_end = gap_end - margin
            cand_id = f"gap-e{ep_no}-{cut_start:.3f}-{cut_end:.3f}"
            base_decision = {
                "id": cand_id, "episode": ep_no, "gapStart": round(gap_start, 3),
                "gapEnd": round(gap_end, 3), "gapDuration": round(gap_len, 3),
                "cutStart": round(cut_start, 3), "cutEnd": round(cut_end, 3),
                "clipId": clip_id,
            }
            if cut_end - cut_start < min_cut:
                decisions.append({**base_decision, "decision": "keep", "reason": "间隙较短，两侧留白后不足以成剪"})
                continue
            if next_cue and TWIST_RE.search(next_cue.get("text") or "") and not any(
                    abs(next_cue["start"] - b_start) <= 0.12 and False for _ in [0]):
                # 只有当 gap 后紧邻的是反转/关键台词之前的停顿才保护
                decisions.append({**base_decision, "decision": "keep",
                                  "reason": "反转/关键台词前的停顿（保留节奏与悬念）"})
                continue
            # 显式保护段（由于 occ 已包含，一般不会进入这里；兜底）
            if any(_overlap(cut_start, cut_end, ps, pe) > 0.03 for ps, pe in protected_by_ep.get(ep_no, [])):
                decisions.append({**base_decision, "decision": "keep", "reason": "用户保护段原声（未剪）"})
                continue
            # 镜头切换/动作变化在候选剪段内：保留过场
            if any(cut_start + 0.05 < b < cut_end - 0.05 for b in shots):
                decisions.append({**base_decision, "decision": "keep", "reason": "含镜头切换/动作变化（保留过场）"})
                continue
            # 音频静音覆盖检查
            if sil["ok"]:
                cov = sum(_overlap(cut_start, cut_end, s, e) for s, e in silence_intervals)
                coverage = cov / max(1e-6, cut_end - cut_start)
                if coverage < 0.86:
                    blocked_by_sound += 1
                    decisions.append({**base_decision, "decision": "keep",
                                      "reason": "检测到非对白声音/背景音（保护呼吸、敲门、剑鸣、表情反应等）"})
                    continue
            else:
                decisions.append({**base_decision, "decision": "keep", "reason": "音频静音检测失败，保守不剪"})
                continue
            if cand_id in restored:
                decisions.append({**base_decision, "decision": "keep", "reason": "用户恢复（保留整段原声）"})
                continue
            cut = {
                "id": cand_id, "kind": "gap", "episode": ep_no,
                "start": round(cut_start, 3), "end": round(cut_end, 3),
                "duration": round(cut_end - cut_start, 3),
                "reason": "普通对白间隙中段（两侧各留约 %.2fs；句首句尾、重叠语音与关键音效受保护）" % margin,
                "clipId": clip_id,
                "gapStart": round(gap_start, 3), "gapEnd": round(gap_end, 3),
            }
            cuts.append(cut)
            clip_cuts.append(cut)
            decisions.append({**base_decision, "decision": "cut", "reason": cut["reason"]})

        # 把本 clip 减去剪点，得到待渲染片段
        pieces = _subtract_intervals((c_start, c_end), [(c["start"], c["end"]) for c in clip_cuts])
        if not pieces:
            continue
        for pi, (s, e) in enumerate(pieces, 1):
            segments.append({
                "clipId": clip_id, "clipIndex": ci, "pieceIndex": pi,
                "episode": ep_no, "file": clip["file"],
                "sourceStart": round(s, 3), "sourceEnd": round(e, 3),
                "duration": round(e - s, 3),
                "reason": clip.get("reason") or "选段",
                "isKey": bool(clip.get("isKey")), "beatIds": clip.get("beatIds") or [],
                "importance": clip.get("importance") or 3,
            })

    # 依据说明
    if no_cue_eps:
        basis_parts.append("缺少对白字幕的集/段未剪（保守回退，仅凭低音量不剪）")
    if file_silence_failed:
        basis_parts.append("部分集音频静音检测失败，保守保留")
    if cuts:
        basis_parts.append(f"以字幕对白边界为主、结合音频静音检测（{silence_db}dB）与镜头边界筛候选，共剪 {len(cuts)} 处普通间隙中段")
    elif enabled and blocked_by_sound:
        warnings.append("检测到背景音乐/非对白声音填充对白间隙，无法确认是普通静音空隙；已保守保留全部间隙（仅低音量不足以自动剪）。")
        basis_parts.append("背景音/非对白声音干扰：保守回退，未自动剪任何对白间隙")
    elif enabled:
        basis_parts.append("未找到同时满足「≥%.2fs 普通间隙 + 静音检测 + 无镜头/反转保护」的候选，未剪" % gap_min)
    if protected_by_ep:
        basis_parts.append("显式保护段原声保留")
    if not cues_by_ep:
        warnings.append("缺少对白字幕/人声边界，无法定位对白间隙，已保守跳过自动压缩。")
        basis_parts.append("缺少对白边界，未自动压缩对白间隙")
    return {"clips": clips, "cuts": cuts, "segments": segments, "decisions": decisions,
            "warnings": warnings, "basis": "；".join(p for p in basis_parts if p), "gapEnabled": True}


# ── 字幕/剪辑表重映射 ────────────────────────────────────────────────────────


def remap_cues(ctx: dict, segments_out: list[dict], speed: float) -> list[dict]:
    cues = ctx.get("cues") or []
    by_ep: dict[int, list[dict]] = {}
    for c in cues:
        by_ep.setdefault(int(c["episode"]), []).append(c)
    out = []
    for c in cues:
        ep_no = int(c["episode"])
        for seg in segments_out:
            if int(seg["episode"]) != ep_no:
                continue
            s = max(float(c["start"]), float(seg["sourceStart"]))
            e = min(float(c["end"]), float(seg["sourceEnd"]))
            if e - s < 0.05:
                continue
            base_out = float(seg.get("outputStart", seg.get("outStart", 0.0)))
            os_ = base_out + (s - float(seg["sourceStart"])) / speed
            oe = base_out + (e - float(seg["sourceStart"])) / speed
            out.append({"start": round(os_, 3), "end": round(max(os_ + 0.05, oe), 3), "text": c["text"],
                        "episode": ep_no, "sourceStart": round(s, 3), "sourceEnd": round(e, 3)})
    out.sort(key=lambda x: (x["start"], x["end"]))
    # 合并同一句被剪开后的相邻碎片（如果恰好连续）
    merged = []
    for item in out:
        if merged and merged[-1]["text"] == item["text"] and abs(merged[-1]["end"] - item["start"]) < 0.08:
            merged[-1]["end"] = max(merged[-1]["end"], item["end"])
            continue
        merged.append(dict(item))
    return merged


def write_srt(cues: list[dict], path: Path) -> None:
    lines = []
    for i, c in enumerate(cues, 1):
        lines.append(str(i))
        lines.append(f"{_seconds_stamp(c['start'])} --> {_seconds_stamp(c['end'])}")
        lines.append(c["text"])
        lines.append("")
    path.write_text("\n".join(lines), encoding="utf-8")


def _ass_time(value: float) -> str:
    total = max(0, int(round(float(value) * 100)))
    hour, total = divmod(total, 360000)
    minute, total = divmod(total, 6000)
    second, cs = divmod(total, 100)
    return f"{hour}:{minute:02d}:{second:02d}.{cs:02d}"


def write_ass(cues: list[dict], path: Path, width: int, height: int) -> None:
    font_size = max(16, int(round(height * 0.030)))
    margin_v = int(round(height * 0.115))  # 避开平台底部控件/字幕安全区
    margin_h = int(round(width * 0.055))
    header = [
        "[Script Info]",
        "ScriptType: v4.00+",
        f"PlayResX: {width}",
        f"PlayResY: {height}",
        "WrapStyle: 2",
        "ScaledBorderAndShadow: yes",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        f"Style: Default,Microsoft YaHei,{font_size},&H00FFFFFF,&H000000FF,&H00000000,&H64000000,0,0,0,0,100,100,0,0,1,{max(2, int(round(height * 0.0017)))},0,2,{margin_h},{margin_h},{margin_v},1",
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    rows = []
    for c in cues:
        text = str(c["text"]).replace("\n", "\\N").replace("{", "\\{").replace("}", "\\}")
        rows.append(f"Dialogue: 0,{_ass_time(c['start'])},{_ass_time(c['end'])},Default,,0,0,0,,{text}")
    path.write_text("\n".join(header + rows) + "\n", encoding="utf-8-sig")


def _timeline(segments: list[dict], speed: float) -> list[dict]:
    out = []
    t = 0.0
    for seg in segments:
        dur_src = float(seg["sourceEnd"]) - float(seg["sourceStart"])
        dur_out = dur_src / speed
        out.append({
            **seg,
            "outputStart": round(t, 3),
            "outputEnd": round(t + dur_out, 3),
            "outputDuration": round(dur_out, 3),
        })
        t += dur_out
    return out


# ── 渲染 ────────────────────────────────────────────────────────────────────


def _build_filter(segments_out: list[dict], speed: float, width: int, height: int,
                  effects: dict, color: dict, burn: bool, has_bgm: bool,
                  expected_dur: float) -> tuple[list[str], str]:
    """构建单次 ffmpeg 滤镜图：逐段精确裁剪 → 拼接 → 整片变速 → 调色/推近 → 字幕/淡入淡出。"""
    inputs = []
    chains = []
    concat_pads = []
    for i, seg in enumerate(segments_out):
        dur = float(seg["sourceEnd"]) - float(seg["sourceStart"])
        inputs += ["-ss", f"{float(seg['sourceStart']):.3f}", "-t", f"{dur:.3f}", "-i", str(seg["file"])]
        v = (f"[{i}:v]trim=duration={dur:.4f},setpts=PTS-STARTPTS,fps=30,"
             f"scale={width}:{height}:force_original_aspect_ratio=increase,"
             f"crop={width}:{height},setsar=1")
        if effects.get("pushIn") and seg.get("isKey"):
            max_zoom = 1.0 + max(0.0, min(0.12, float(effects.get("strength") or 0.04)))
            frames = max(2, int(round(dur * 30)))
            rate = (max_zoom - 1.0) / frames
            v += (f",zoompan=z='min(1+{rate:.6f}*on,{max_zoom:.4f})':"
                  f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=1:s={width}x{height}:fps=30")
        v += f"[v{i}]"
        audio_src = f"{i}:a"
        a = (f"[{audio_src}]atrim=duration={dur:.4f},asetpts=PTS-STARTPTS,"
             f"aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo[a{i}]")
        chains.append(v)
        chains.append(a)
        concat_pads.append(f"[v{i}][a{i}]")
    n = len(segments_out)
    chains.append("".join(concat_pads) + f"concat=n={n}:v=1:a=1[vc][ac]")
    # 整片同步变速（画面/音频同一倍率，音频 atempo 保音高）
    chains.append(f"[vc]setpts=(PTS-STARTPTS)/{speed:.6f},fps=30[vsp]")
    chains.append(f"[ac]atempo={speed:.6f},aresample=48000[asp]")
    # 调色（独立可调，默认不改变原色）
    vfilters = []
    try:
        sat = float(color.get("saturation", 1.0))
    except Exception:  # noqa: BLE001
        sat = 1.0
    try:
        con = float(color.get("contrast", 1.0))
    except Exception:  # noqa: BLE001
        con = 1.0
    try:
        hue = float(color.get("hue", 0.0))
    except Exception:  # noqa: BLE001
        hue = 0.0
    try:
        temp = float(color.get("temperature", color.get("tint", 0.0)))
    except Exception:  # noqa: BLE001
        temp = 0.0
    sat = max(0.0, min(2.0, sat))
    con = max(0.4, min(2.0, con))
    hue = max(-180.0, min(180.0, hue))
    temp = max(-1.0, min(1.0, temp))
    if abs(sat - 1.0) > 1e-3 or abs(con - 1.0) > 1e-3:
        vfilters.append(f"eq=saturation={sat:.4f}:contrast={con:.4f}")
    if abs(hue) > 1e-3:
        vfilters.append(f"hue=h={hue:.3f}")
    if abs(temp) > 1e-3:
        vfilters.append(f"colorbalance=rs={temp:.4f}:gs=0:bs={-temp:.4f}")
    vcur = "vsp"
    for f in vfilters:
        chains.append(f"[{vcur}]{f}[vcol]")
        vcur = "vcol"
    # 字幕烧录（ASS 精确控制安全区）
    if burn:
        chains.append(f"[{vcur}]ass=subs.ass[vsub]")
        vcur = "vsub"
    fade_out_dur = min(0.45, max(0.15, expected_dur * 0.12))
    fo = max(0.0, expected_dur - fade_out_dur)
    chains.append(f"[{vcur}]fade=t=in:st=0:d=0.22,fade=t=out:st={fo:.3f}:d={fade_out_dur:.3f},format=yuv420p[vout]")

    # 音频：响度归一化（单次），可选 BGM，最后淡入淡出
    chains.append("[asp]loudnorm=I=-14:TP=-1.5:LRA=11,aresample=48000[al]")
    acur = "al"
    if has_bgm:
        bg_index = n
        inputs += ["-stream_loop", "-1", "-i", str(burn and "" or "")] if False else []
    return inputs, ";".join(chains)


def _canvas_for_plan(plan: dict, preview: bool) -> tuple[int, int]:
    """按原片实测尺寸决定画布：保持原片尺寸/宽高比，预览只按比例缩小。"""
    segments = plan.get("segmentsOut") or plan.get("segments") or []
    for seg in segments:
        file = str(seg.get("file") or "").strip()
        if not file:
            continue
        info = probe_media(file)
        width = int(info.get("width") or 0)
        height = int(info.get("height") or 0)
        if width <= 0 or height <= 0:
            continue
        if preview:
            # 长边缩到 960，保持原片宽高比（16:9 原片 -> 960x540）
            scale = 960.0 / max(width, height)
            width = max(2, int(round(width * scale / 2)) * 2)
            height = max(2, int(round(height * scale / 2)) * 2)
        else:
            # yuv420p 要求偶数尺寸
            width -= width % 2
            height -= height % 2
        return width, height
    return (540, 960) if preview else (1080, 1920)


def render_plan(plan: dict, out_path: str, work_dir: str, preview: bool = False,
                bgm: str = "", bgm_gain_db: float = -26.0, progress=None) -> dict:
    work = Path(work_dir)
    work.mkdir(parents=True, exist_ok=True)
    out_path = str(out_path)
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    segments = plan.get("segmentsOut") or plan.get("segments") or []
    if not segments:
        raise RuntimeError("没有可渲染的片段")
    speed = float(plan.get("speed") or 1.0)
    effects = plan.get("effects") or {}
    color = plan.get("color") or {}
    burn = bool((plan.get("subtitles") or {}).get("burn"))
    width, height = _canvas_for_plan(plan, preview)
    expected = float(plan.get("estimatedDuration") or 0.0)
    rough = bool((plan.get("summary") or {}).get("roughCut"))

    # 预览也使用与成片一致的素材裁剪与时间轴（只降低输出分辨率/编码档位）
    inputs = []
    chains = []
    pads = []
    q_total = 0.0
    for i, seg in enumerate(segments):
        dur = float(seg["sourceEnd"]) - float(seg["sourceStart"])
        # 按 30fps 帧栅格对齐每段画面/音频时长，避免逐段拼接产生累计音画漂移
        frames = max(1, int(round(dur * 30)))
        qdur = frames / 30.0
        q_total += qdur
        inputs += ["-ss", f"{float(seg['sourceStart']):.3f}", "-t", f"{dur:.3f}", "-i", str(seg["file"])]
        # A container may end 1–2 frames after its last picture. Fill only that shortfall.
        pad = "tpad=stop_mode=clone:stop=3," if rough else ""
        v = (f"[{i}:v]trim=duration={dur:.4f},setpts=PTS-STARTPTS,fps=30,{pad}trim=end_frame={frames},"
             f"setpts=PTS-STARTPTS,scale={width}:{height}:force_original_aspect_ratio=increase,"
             f"crop={width}:{height},setsar=1")
        if effects.get("pushIn") and seg.get("isKey"):
            max_zoom = 1.0 + max(0.0, min(0.12, float(effects.get("strength") or 0.04)))
            rate = (max_zoom - 1.0) / max(2, frames)
            v += (f",zoompan=z='min(1+{rate:.6f}*on,{max_zoom:.4f})':"
                  f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=1:s={width}x{height}:fps=30")
        v += f"[v{i}]"
        a = (f"[{i}:a]atrim=duration={dur:.4f},asetpts=PTS-STARTPTS,apad=whole_dur={qdur:.5f},"
             f"atrim=duration={qdur:.5f},asetpts=PTS-STARTPTS,aresample=48000,"
             f"aformat=sample_fmts=fltp:channel_layouts=stereo[a{i}]")
        if rough and qdur >= .05:
            # Only ramp the immediate join. Keep natural first/last words at full level.
            ramps = (",afade=t=in:d=0.006" if i else "")
            if i + 1 < len(segments):
                ramps += f",afade=t=out:st={qdur-.006:.6f}:d=0.006"
            a = a.replace(f"[a{i}]", ramps + f"[a{i}]")
        chains.append(v)
        chains.append(a)
        pads.append(f"[v{i}][a{i}]")
    n = len(segments)
    if q_total > 0:
        # 以帧对齐后的实际拼接时长为准计算淡出与成片预计时长
        expected = q_total / max(1e-6, speed)
    chains.append("".join(pads) + f"concat=n={n}:v=1:a=1[vc][ac]")
    chains.append(f"[vc]setpts=(PTS-STARTPTS)/{speed:.6f},fps=30[vsp]")
    tempo = "" if rough and speed == 1 else f"atempo={speed:.6f},"
    chains.append(f"[ac]{tempo}aresample=48000[asp]")

    try:
        sat = float(color.get("saturation", 1.0))
        con = float(color.get("contrast", 1.0))
        hue = float(color.get("hue", 0.0))
        temp = float(color.get("temperature", color.get("tint", 0.0)))
    except Exception:  # noqa: BLE001
        sat, con, hue, temp = 1.0, 1.0, 0.0, 0.0
    sat = max(0.0, min(2.0, sat))
    con = max(0.4, min(2.0, con))
    hue = max(-180.0, min(180.0, hue))
    temp = max(-1.0, min(1.0, temp))
    vcur = "vsp"
    if abs(sat - 1.0) > 1e-3 or abs(con - 1.0) > 1e-3:
        chains.append(f"[{vcur}]eq=saturation={sat:.4f}:contrast={con:.4f}[vcol1]")
        vcur = "vcol1"
    if abs(hue) > 1e-3:
        chains.append(f"[{vcur}]hue=h={hue:.3f}[vcol2]")
        vcur = "vcol2"
    if abs(temp) > 1e-3:
        chains.append(f"[{vcur}]colorbalance=rs={temp:.4f}:gs=0:bs={-temp:.4f}[vcol3]")
        vcur = "vcol3"
    if burn:
        # 用预览分辨率生成 ASS，避免字幕比例变化
        ass_path = work / "subs.ass"
        cues = plan.get("cuesOut") or []
        write_ass(cues, ass_path, width, height)
        chains.append(f"[{vcur}]ass=subs.ass[vsub]")
        vcur = "vsub"
    fade_out_dur = min(0.45, max(0.15, expected * 0.12))
    fo = max(0.0, expected - fade_out_dur)
    video_fade = "" if rough else f"fade=t=in:st=0:d=0.22,fade=t=out:st={fo:.3f}:d={fade_out_dur:.3f},"
    chains.append(f"[{vcur}]{video_fade}format=yuv420p[vout]")
    chains.append("[asp]loudnorm=I=-14:TP=-1.5:LRA=11,aresample=48000[al]")

    has_bgm = bool(bgm and Path(bgm).is_file())
    if has_bgm:
        gain = max(-60.0, min(0.0, float(bgm_gain_db)))
        inputs += ["-stream_loop", "-1", "-i", str(bgm)]
        chains.append(f"[{n}:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,volume={gain}dB,atrim=duration={expected:.3f}[bg]")
        chains.append("[al][bg]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[amix]")
        acur = "amix"
    else:
        acur = "al"
    audio_fade = "anull" if rough else f"afade=t=in:st=0:d=0.16,afade=t=out:st={fo:.3f}:d={fade_out_dur:.3f}"
    chains.append(f"[{acur}]{audio_fade}[aout]")

    staged = work / ("preview_staged.mp4" if preview else "final_staged.mp4")
    vcodec = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "26" if preview else "20", "-pix_fmt", "yuv420p"]
    args = [FFMPEG, "-hide_banner", "-loglevel", "error", "-y", *inputs,
            "-filter_complex", ";".join(chains),
            "-map", "[vout]", "-map", "[aout]", *vcodec, *ACODEC,
            "-movflags", "+faststart", "-t", f"{expected:.3f}", str(staged)]
    res = _run(args, cwd=str(work), capture_output=True, timeout=1800)
    if res.returncode != 0 or not staged.is_file():
        err = (res.stderr or b"").decode("utf-8", "replace")
        raise RuntimeError("ffmpeg 渲染失败：" + err[-700:])
    if progress:
        progress(100, 100)
    if Path(staged).resolve() != Path(out_path).resolve():
        Path(out_path).parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(staged), out_path)
    media = probe_media(out_path)
    actual = float(media.get("duration") or 0)
    # 校验音画轨时长差
    av_diff = 0.0
    try:
        r = _run([FFPROBE, "-v", "error", "-show_entries", "stream=codec_type,duration", "-of", "json", out_path],
                 capture_output=True, timeout=120)
        st = json.loads((r.stdout or b"{}").decode("utf-8", "replace") or "{}").get("streams") or []
        vd = [float(s.get("duration") or 0) for s in st if s.get("codec_type") == "video"]
        ad = [float(s.get("duration") or 0) for s in st if s.get("codec_type") == "audio"]
        if vd and ad:
            av_diff = abs(vd[0] - ad[0])
    except Exception:  # noqa: BLE001
        pass
    return {"file": out_path, "duration": round(actual, 3), "estimatedDuration": round(expected, 3),
            "avDurationDiff": round(av_diff, 3), "width": width, "height": height,
            "hasAudio": bool(media.get("has_audio")), "bytes": Path(out_path).stat().st_size}


# ── 配置归一化 / 主流程 ───────────────────────────────────────────────────────


def _normalize_config(spec: dict, legacy_build: bool = False) -> dict:
    s = dict(spec or {})
    preset_name = s.get("preset") or s.get("storyPreset") or "xianxia"
    preset_key = _preset_key(preset_name)
    preset = PRESETS[preset_key]
    mode = str(s.get("mode") or ("even" if legacy_build else "story")).lower()
    if mode not in ("story", "even", "highlight"):
        mode = "story"
    rough = mode == "story" and (preset_key == "drama_rough" or s.get("paceMode") == "rough")
    if rough:
        preset_key, preset = "drama_rough", PRESETS["drama_rough"]
    speed_raw = s.get("speed")
    speed = float(speed_raw) if speed_raw is not None else float(preset["speed"] if mode == "story" else 1.12)
    speed = max(1.0, min(2.0, speed))
    target = s.get("target", s.get("targetSeconds", s.get("target_seconds")))
    target = float(target) if target is not None else (120.0 if mode == "story" else 210.0)
    target = max(15.0, min(900.0, target))
    gap = s.get("gap") if isinstance(s.get("gap"), dict) else {}
    gap_enabled = s.get("gapCompress", s.get("enableGapCompress", gap.get("enabled", mode == "story")))
    default_pace = str(preset.get("paceMode") or "safe")
    pace_raw = str(s.get("paceMode", s.get("pace_mode", gap.get("paceMode", default_pace))) or default_pace).strip().lower()
    pace_key = pace_raw if pace_raw in PACE_MODES else default_pace
    if rough:
        pace_key = "rough"
    elif pace_key == "rough":
        pace_key = "safe"
    pace_cfg = PACE_MODES[pace_key]
    gap_min_default = float(pace_cfg["gapMin"] if pace_key != "safe" else preset["gapMin"])
    gap_margin_default = float(pace_cfg["gapMargin"] if pace_key != "safe" else preset["gapMargin"])
    allow_steady_bgm = bool(s.get("allowSteadyBgm", s.get("allow_steady_bgm", gap.get("allowSteadyBgm", pace_cfg["allowSteadyBgm"]))))
    trim_edges = bool(s.get("trimEdges", s.get("trim_edges", gap.get("trimEdges", pace_cfg["trimEdges"]))))
    edge_head_pad = max(0.05, min(0.6, float(s.get("edgeHeadPad", gap.get("edgeHeadPad", pace_cfg["edgeHeadPad"])) or pace_cfg["edgeHeadPad"])))
    edge_tail_pad = max(0.05, min(0.8, float(s.get("edgeTailPad", gap.get("edgeTailPad", pace_cfg["edgeTailPad"])) or pace_cfg["edgeTailPad"])))
    effects = s.get("effects") if isinstance(s.get("effects"), dict) else {}
    color = s.get("color") if isinstance(s.get("color"), dict) else {}
    subtitles = s.get("subtitles") if isinstance(s.get("subtitles"), dict) else {}
    burn = s.get("burnSubtitles", s.get("subtitleBurn", subtitles.get("burn", True)))
    cfg = {
        "stage": str(s.get("stage") or "export").lower(),
        "mode": mode,
        "preset": preset_key,
        "presetLabel": preset["label"],
        "paceMode": pace_key,
        "paceLabel": pace_cfg["label"],
        "allowSteadyBgm": allow_steady_bgm,
        "trimEdges": trim_edges,
        "edgeHeadPad": round(edge_head_pad, 3),
        "edgeTailPad": round(edge_tail_pad, 3),
        "target": target,
        "speed": round(speed, 4),
        "segMin": max(2.0, min(20.0, float(s.get("segMin", 5) or 5))),
        "segMax": max(4.0, min(40.0, float(s.get("segMax", 14) or 14))),
        "dir": str(s.get("dir") or ""),
        "runDir": str(s.get("runDir") or ""),
        "projectId": str(s.get("projectId") or ""),
        "projectDir": str(s.get("projectDir") or ""),
        "srt": str(s.get("srt") or ""),
        "outDir": str(s.get("outDir") or ""),
        "outFile": str(s.get("outFile") or ""),
        "bgm": str(s.get("bgm") or ""),
        "bgmGainDb": float(s.get("bgmGainDb", -26) if s.get("bgmGainDb") is not None else -26),
        "gapCompress": bool(gap_enabled),
        "gapMin": max(0.3, min(3.0, float(s.get("gapMin", gap.get("minGap", gap_min_default)) or gap_min_default))),
        "gapMargin": max(0.04, min(0.8, float(s.get("gapMargin", gap.get("edgeMargin", gap_margin_default)) or gap_margin_default))),
        "gapMinCut": max(0.04, min(1.0, float(s.get("gapMinCut", gap.get("minCut", MIN_GAP_CUT)) or MIN_GAP_CUT))),
        "gapSilenceDb": float(s.get("gapSilenceDb", gap.get("silenceDb", SILENCE_DB)) if s.get("gapSilenceDb", gap.get("silenceDb")) is not None else SILENCE_DB),
        "protectedRanges": s.get("protectedRanges") or gap.get("protected") or [],
        "restoredCuts": s.get("restoredCuts") or gap.get("restoredCuts") or [],
        "restoreBeats": s.get("restoreBeats") or [],
        "keepOriginal": bool(s.get("keepOriginal", s.get("keep_original", False))),
        "retryRecognition": bool(s.get("retryRecognition", s.get("retry_recognition", False))),
        "effects": {
            "pushIn": bool(effects.get("pushIn", s.get("pushIn", False))),
            "strength": max(0.0, min(0.12, float(effects.get("strength", s.get("pushStrength", 0.04)) or 0.04))),
        },
        "color": {
            "hue": float(color.get("hue", s.get("hue", 0)) or 0),
            "temperature": float(color.get("temperature", color.get("tint", s.get("temperature", 0))) or 0),
            "saturation": float(color.get("saturation", s.get("saturation", 1.0)) if color.get("saturation", s.get("saturation", 1.0)) is not None else 1.0),
            "contrast": float(color.get("contrast", s.get("contrast", 1.0)) if color.get("contrast", s.get("contrast", 1.0)) is not None else 1.0),
        },
        "subtitles": {"burn": bool(burn)},
    }
    if rough:
        choices = s.get("approvedReplays")
        cfg.update(gapCompress=False, trimEdges=False, allowSteadyBgm=False,
                   approvedReplays=[x for x in choices if isinstance(x, str)] if isinstance(choices, list) else [])
        cfg["subtitles"]["burn"] = bool(s.get("burnSubtitles", s.get("subtitleBurn", subtitles.get("burn", False))))
    return cfg


def compute_plan(config: dict, legacy_build: bool = False) -> dict:
    cfg = _normalize_config(config, legacy_build=legacy_build)
    # 保留原片时不能按旧接口的默认目标时长循环填充短素材。
    cfg["autoDuration"] = cfg["mode"] == "story" and (
        cfg["keepOriginal"] or config.get("autoDuration") is True or cfg["paceMode"] == "rough"
    )
    if cfg["autoDuration"]:
        cfg["target"] = None
    ctx = resolve_context(cfg)
    size = config.get("groupSize")
    if size in (2, 3):
        index = int(config.get("groupIndex", 1))
        total = len(ctx["episodes"])
        if index < 1 or (index-1)*size >= total:
            raise ValueError("超出素材分组范围")
        ctx["episodes"] = ctx["episodes"][(index-1)*size:index*size]
        for pos, ep in enumerate(ctx["episodes"], 1):
            ep["position"] = pos
        ctx["byPos"] = {ep["position"]: ep for ep in ctx["episodes"]}
        ctx["byName"] = {ep["name"].lower(): ep for ep in ctx["episodes"]}
        ctx["byNumber"] = {ep["number"]: ep for ep in ctx["episodes"]}
        for key in ("cues", "beats"):
            ctx[key] = [row for row in ctx[key] if row.get("episode") in ctx["byNumber"]]
        ctx["hasBeats"] = bool(ctx["beats"])
        cfg["groupCount"] = (total+size-1)//size
        cfg["groupEnd"] = min(index*size,total)
    if not ctx["episodes"]:
        raise RuntimeError("没有可用的分集视频文件")
    preset = PRESETS[cfg["preset"]]
    speed = cfg["speed"]
    warnings: list[str] = []
    basis: dict = {
        "subtitles": ctx["subtitleBasis"],
        "beats": ctx["beatsBasis"],
        "gap": "",
        "story": "",
    }
    removed = []
    chain = []
    distribution = {}
    basis_extra = {}
    story_cuts: list[dict] = []
    story_decisions: list[dict] = []
    if cfg["mode"] == "story":
        if cfg.get("keepOriginal"):
            ctx["recognition"] = _story_ext().skipped_recognition(ctx)
        else:
            warnings.extend(_story_ext().hydrate_speech(ctx, cfg, config))

    if cfg["mode"] == "story":
        story = story_plan(ctx, cfg, preset)
        story_cuts = story.get("storyCuts") or []
        story_decisions = story.get("storyDecisions") or []
        ctx["storyDecisions"] = story_decisions
        clips = story["clips"]
        removed = story["removed"]
        chain = story["chain"]
        distribution = story["distribution"]
        warnings.extend(story["warnings"])
        basis.update({k: v for k, v in (story.get("basis") or {}).items() if k in ("story", "chain", "order")})
        basis_extra = {"order": "剧情时间顺序"}
        if ctx.get("recognition"):
            basis["voice"] = _story_ext().voice_basis_line(ctx["recognition"])
        if not clips:
            raise RuntimeError("没有选出任何片段")
    elif cfg["mode"] == "highlight":
        table = [{"number": ep["number"], "position": ep["position"], "file": ep["file"],
                  "name": ep["name"], "offset": ep["offset"], "duration": ep["duration"]} for ep in ctx["episodes"]]
        source = ctx["beats"]
        rows = _fix_beat_rows(source, table, seg_min=cfg["segMin"], seg_max=cfg["segMax"],
                              target_seconds=cfg["target"] * speed, min_importance=4)
        if not rows:
            warnings.append("高光拍不足或越界，已回退均匀取段。")
            files = [ep["file"] for ep in ctx["episodes"]]
            durs = [ep["duration"] for ep in ctx["episodes"]]
            rows2 = plan_even(files, durs, cfg["target"] * speed, cfg["segMin"], cfg["segMax"])
            pos_to_ep = {ep["position"]: ep for ep in ctx["episodes"]}
            clips = []
            for i, r in enumerate(rows2, 1):
                ep = pos_to_ep.get(int(r.get("episode") or 0)) or ctx["episodes"][0]
                clips.append({"id": f"clip{i:02d}", "episode": ep["number"], "file": ep["file"],
                              "sourceStart": float(r["start"]), "sourceEnd": float(r["end"]),
                              "duration": round(float(r["end"]) - float(r["start"]), 3),
                              "reason": "高光不足回退均匀取段", "beatIds": [], "isKey": False,
                              "importance": 3, "titles": [], "roles": []})
        else:
            pos_by_num = {ep["number"]: ep for ep in ctx["episodes"]}
            clips = []
            for i, r in enumerate(rows, 1):
                b = r.get("beatData") or {}
                clips.append({
                    "id": f"clip{i:02d}", "episode": r["episode"], "file": r["file"],
                    "sourceStart": float(r["start"]), "sourceEnd": float(r["end"]),
                    "duration": round(float(r["end"]) - float(r["start"]), 3),
                    "reason": f"高光优先：重要度 {r.get('importance')} {('· ' + str(b.get('title') or b.get('what') or '')) if (b.get('title') or b.get('what')) else ''}".strip(),
                    "beatIds": [r.get("beat")] if r.get("beat") else [],
                    "isKey": int(r.get("importance") or 0) >= 4,
                    "importance": int(r.get("importance") or 3),
                    "titles": [b.get("title") or ""], "roles": _roles_for(str(b.get("what") or b.get("line") or ""), str(b.get("type") or "")),
                })
        basis["story"] = "高光优先（复用 03-assets.json，修正全局/集内时间换算）"
    else:
        files = [ep["file"] for ep in ctx["episodes"]]
        durs = [ep["duration"] for ep in ctx["episodes"]]
        rows = plan_even(files, durs, cfg["target"] * speed, cfg["segMin"], cfg["segMax"])
        pos_to_ep = {ep["position"]: ep for ep in ctx["episodes"]}
        clips = []
        for i, r in enumerate(rows, 1):
            ep = pos_to_ep.get(int(r.get("episode") or 0)) or ctx["episodes"][0]
            clips.append({"id": f"clip{i:02d}", "episode": ep["number"], "file": ep["file"],
                          "sourceStart": float(r["start"]), "sourceEnd": float(r["end"]),
                          "duration": round(float(r["end"]) - float(r["start"]), 3),
                          "reason": "均匀连续取段（旧模式）", "beatIds": [], "isKey": False,
                          "importance": 3, "titles": [], "roles": []})
        basis["story"] = "均匀连续（旧模式）"

    gap = compress_gaps(ctx, clips, cfg)
    warnings.extend(gap.get("warnings") or [])
    basis["gap"] = gap.get("basis") or ""
    gap_cuts = gap.get("cuts") or []
    segments = gap.get("segments") or []
    if not segments:
        raise RuntimeError("没有可渲染的片段")
    segments_out = _timeline(segments, speed)
    cues_out = remap_cues(ctx, segments_out, speed)
    total_source_all = round(sum(float(ep["duration"] or 0) for ep in ctx["episodes"]), 3)
    selected_source = round(sum(float(c["sourceEnd"]) - float(c["sourceStart"]) for c in clips), 3)
    cut_seconds = round(sum(float(c["duration"]) for c in gap.get("cuts") or []), 3)
    estimated = round(sum(float(s["outputDuration"]) for s in segments_out), 3)
    ctx["_gapDecisions"] = gap.get("decisions") or []
    summary = _story_ext().build_summary(cfg, ctx, clips, story_cuts, gap_cuts, segments_out)
    if "roughJoins" in ctx:
        import recut_rough
        summary["roughCut"] = recut_rough.report(ctx, segments_out, story_cuts)
        summary["label"] = f"短剧粗剪 · 接缝删减 {summary['contentCutSeconds']:.2f} 秒，集内连续保留"
    # DUAN-42：非保留原片且内容删减不足 3% 时给出明确去水警示，并附主要拦截原因/秒数
    cut_ratio = float(summary.get("cutRatioPercent") or 0.0)
    if not cfg.get("keepOriginal") and "roughJoins" not in ctx and cut_ratio < 3.0:
        top = summary.get("blockerBreakdown") or []
        top_txt = "、".join(f"{x.get('reason')} {float(x.get('seconds') or 0):.1f}秒（{int(x.get('count') or 0)}处）"
                            for x in top[:3])
        msg = (f"内容删减不足 3%（内容删减 {float(summary.get('contentCutSeconds') or 0):.1f} 秒，"
               f"占原片 {cut_ratio:.1f}%）。")
        if top_txt:
            msg += f"主要拦截原因：{top_txt}。"
        if cfg.get("paceMode") != "viral":
            msg += "可尝试「爆款快剪」档位或检查素材人声/音效保护。"
        warnings.append(msg)
    if (not cfg["autoDuration"] and cfg["mode"] == "story" and cfg["target"] < total_source_all * speed * 0.92 and
            abs(estimated - cfg["target"]) > max(6.0, cfg["target"] * 0.18)):
        warnings.append(f"预计成片 {estimated:.1f}s 与目标 {cfg['target']:.0f}s 偏差较大：素材内容/关键剧情段落受限，已优先保留完整段落。")

    warnings = list(dict.fromkeys(warnings))
    plan = {
        "ok": True,
        "stage": cfg["stage"],
        "mode": cfg["mode"],
        "preset": cfg["preset"],
        "presetLabel": cfg["presetLabel"],
        "paceMode": cfg["paceMode"],
        "paceLabel": cfg["paceLabel"],
        "speed": speed,
        "targetSeconds": cfg["target"],
        "originalDuration": total_source_all,
        "selectedSourceSeconds": selected_source,
        "cutSeconds": cut_seconds,
        "summary": summary,
        "storyCuts": story_cuts,
        "storyDecisions": story_decisions,
        "recognition": ctx.get("recognition") or {},
        "keepOriginal": bool(cfg.get("keepOriginal")),
        "retryRecognition": bool(cfg.get("retryRecognition")),
        "estimatedDuration": estimated,
        "source": {
            "dir": ctx["dir"], "runDir": ctx["runDir"],
            "projectId": ctx["projectId"], "projectDir": ctx["projectDir"],
            "episodes": [{"number": ep["number"], "name": ep["name"], "offset": ep["offset"],
                          "duration": ep["duration"], "file": ep["file"]} for ep in ctx["episodes"]],
        },
        "clips": [{k: v for k, v in c.items() if k != "beats"} | {"beatIds": c.get("beatIds") or []} for c in clips],
        "cuts": gap.get("cuts") or [],
        "gapDecisions": gap.get("decisions") or [],
        "gapEnabled": bool(gap.get("gapEnabled")),
        "segments": [{k: v for k, v in s.items() if k != "beats"} for s in segments_out],
        "segmentsOut": segments_out,
        "edl": build_edl(segments_out, gap.get("cuts") or [], speed, story_cuts),
        "cuesOut": cues_out,
        "removed": removed,
        "chain": chain,
        "distribution": distribution,
        "warnings": warnings,
        "basis": basis,
        "protectedRanges": cfg["protectedRanges"],
        "restoredCuts": cfg["restoredCuts"],
        "restoreBeats": cfg["restoreBeats"],
        "effects": cfg["effects"],
        "color": cfg["color"],
        "subtitles": {"burn": cfg["subtitles"]["burn"], "cues": len(cues_out), "source": ctx["subtitleBasis"]},
        "bgm": cfg["bgm"],
        "bgmGainDb": cfg["bgmGainDb"],
        "config": cfg,
    }
    return plan


def build_edl(segments_out: list[dict], cuts: list[dict], speed: float, story_cuts: list[dict] | None = None) -> list[dict]:
    rows = []
    for i, seg in enumerate(segments_out, 1):
        rows.append({
            "index": i, "type": "保留", "episode": seg["episode"],
            "sourceStart": seg["sourceStart"], "sourceEnd": seg["sourceEnd"],
            "sourceDuration": round(float(seg["sourceEnd"]) - float(seg["sourceStart"]), 3),
            "outputStart": seg["outputStart"], "outputEnd": seg["outputEnd"],
            "outputDuration": seg["outputDuration"], "speed": speed,
            "reason": seg.get("reason") or "",
            "file": seg["file"],
        })
    for i, cut in enumerate(cuts, 1):
        rows.append({
            "index": f"C{i}", "type": "删减", "episode": cut["episode"],
            "sourceStart": cut["start"], "sourceEnd": cut["end"],
            "sourceDuration": cut["duration"],
            "outputStart": None, "outputEnd": None, "outputDuration": 0.0,
            "speed": speed, "reason": cut.get("reason") or "",
            "file": "",
        })
    for i, cut in enumerate(story_cuts or [], 1):
        rows.append({
            "index": f"S{i}", "type": "删减", "episode": cut["episode"],
            "sourceStart": cut["start"], "sourceEnd": cut["end"],
            "sourceDuration": cut["duration"],
            "outputStart": None, "outputEnd": None, "outputDuration": 0.0,
            "speed": speed, "reason": cut.get("reason") or "剧情去重/删等候",
            "file": "", "kind": cut.get("kind") or "story",
        })
    return rows


def write_outputs(plan: dict, out_path: str, preview: bool = False,
                  actual_duration: float | None = None) -> dict:
    base = Path(out_path).with_suffix("")
    speed = float(plan.get("speed") or 1.0)
    segments_out = plan.get("segmentsOut") or []
    cues_out = plan.get("cuesOut") or []
    # 实际成片时长与计划有偏差时，按实际时长线性校正字幕/剪辑表（以实际成片时间为准）
    actual = float(actual_duration if actual_duration is not None else plan.get("estimatedDuration") or 0)
    est = float(plan.get("estimatedDuration") or 0)
    ratio = (actual / est) if (est > 0 and actual > 0 and abs(actual - est) > 0.04) else 1.0
    if abs(ratio - 1.0) > 1e-6:
        for s in segments_out:
            s["outputStart"] = round(float(s["outputStart"]) * ratio, 3)
            s["outputEnd"] = round(float(s["outputEnd"]) * ratio, 3)
            s["outputDuration"] = round(float(s["outputDuration"]) * ratio, 3)
        for c in cues_out:
            c["start"] = round(float(c["start"]) * ratio, 3)
            c["end"] = round(float(c["end"]) * ratio, 3)
    edl = build_edl(segments_out, plan.get("cuts") or [], speed, plan.get("storyCuts") or [])
    srt_path = Path(str(base) + "_subtitles.srt")
    write_srt(cues_out, srt_path)
    edl_json_path = Path(str(base) + "_EDL.json")
    edl_csv_path = Path(str(base) + "_EDL.csv")
    plan_json_path = Path(str(base) + "_plan.json")
    summary = dict(plan.get("summary") or {})
    if summary:
        if "roughCut" in summary:
            import recut_rough
            frames = 0
            for join, seg in zip(summary["roughCut"]["joins"], segments_out):
                frames += max(1, round((seg["sourceEnd"]-seg["sourceStart"])*30))
                join["outputTime"] = round(frames / 30 / speed, 3)
            recut_rough.check_render(summary["roughCut"], out_path)
        summary["actualDuration"] = round(actual, 3)
        summary["estimatedDuration"] = round(est, 3)
        summary["avDurationDiff"] = plan.get("_avDiff", 0.0)
        retained = float(summary.get("retainedSourceSeconds") or 0)
        if retained > 0 and actual > 0:
            summary["actualSpeedRatio"] = round(retained / actual, 2)
    plan["summary"] = summary
    payload = {
        "file": out_path, "preview": preview, "duration": round(actual, 3),
        "estimatedDuration": round(est, 3), "speed": speed,
        "mode": plan.get("mode"), "preset": plan.get("preset"),
        "originalDuration": plan.get("originalDuration"),
        "selectedSourceSeconds": plan.get("selectedSourceSeconds"),
        "cutSeconds": plan.get("cutSeconds"),
        "summary": summary,
        "storyCuts": plan.get("storyCuts") or [],
        "storyDecisions": plan.get("storyDecisions") or [],
        "recognition": plan.get("recognition") or {},
        "keepOriginal": bool(plan.get("keepOriginal")),
        "clips": [{"episode": s["episode"], "start": s["sourceStart"], "end": s["sourceEnd"],
                   "outputStart": s["outputStart"], "outputEnd": s["outputEnd"], "reason": s.get("reason")}
                  for s in segments_out],
        "cuts": plan.get("cuts") or [],
        "edl": edl,
        "subtitles": {"file": str(srt_path), "cues": cues_out, "burned": bool((plan.get("subtitles") or {}).get("burn"))},
        "effects": plan.get("effects"), "color": plan.get("color"),
        "warnings": plan.get("warnings") or [],
    }
    edl_json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    with open(edl_csv_path, "w", encoding="utf-8-sig", newline="") as f:
        f.write("序号,类型,集数,源入点(s),源出点(s),源时长(s),成片入点(s),成片出点(s),成片时长(s),速度,原因\r\n")
        for r in edl:
            f.write(",".join([
                str(r["index"]), r["type"], str(r["episode"]),
                f"{r['sourceStart']:.3f}", f"{r['sourceEnd']:.3f}", f"{r['sourceDuration']:.3f}",
                "" if r["outputStart"] is None else f"{r['outputStart']:.3f}",
                "" if r["outputEnd"] is None else f"{r['outputEnd']:.3f}",
                f"{r['outputDuration']:.3f}", f"{r['speed']}", '"' + str(r["reason"]).replace('"', '""') + '"'
            ]) + "\r\n")
    full_plan = {k: v for k, v in plan.items() if k not in ("segmentsOut",)}
    full_plan["result"] = payload
    plan_json_path.write_text(json.dumps(full_plan, ensure_ascii=False, indent=2), encoding="utf-8")
    return {
        "ok": True, "file": out_path, "duration": round(actual, 3),
        "estimatedDuration": round(est, 3), "speed": speed,
        "clips": len(segments_out), "cuts": len(plan.get("cuts") or []),
        "mode": plan.get("mode"), "preset": plan.get("presetLabel"),
        "edlJson": str(edl_json_path), "edlCsv": str(edl_csv_path),
        "subtitles": str(srt_path), "planJson": str(plan_json_path),
        "summary": summary,
        "storyCuts": plan.get("storyCuts") or [],
        "recognition": plan.get("recognition") or {},
        "keepOriginal": bool(plan.get("keepOriginal")),
        "avDurationDiff": plan.get("_avDiff", 0.0),
        "warnings": plan.get("warnings") or [],
        "timeline": [
            {"index": i, "episode": s["episode"], "sourceStart": s["sourceStart"],
             "sourceEnd": s["sourceEnd"], "outputStart": s["outputStart"],
             "outputEnd": s["outputEnd"], "reason": s.get("reason")}
            for i, s in enumerate(segments_out, 1)
        ],
    }


def run(spec: dict) -> dict:
    """`/recut` 统一入口：stage=plan 只返回方案；stage=preview/export 渲染并返回结果。"""
    plan = compute_plan(spec, legacy_build=False)
    prefix = ""
    if plan["config"].get("groupCount"):
        prefix = "第%03d集-" % int(spec.get("groupIndex", 1))
        for key in ("groupCount","groupEnd"):
            plan[key] = plan["config"][key]
    stage = plan["stage"]
    out_dir = Path(str(plan["config"].get("outDir") or "").strip() or (Path(os.environ.get("DSH_AI_VIDEO_ROOT") or (Path.home() / "Documents" / "DSH AI视频解说")) / "recut"))
    out_dir.mkdir(parents=True, exist_ok=True)
    if stage == "plan":
        result = {k: v for k, v in plan.items() if k not in ("segmentsOut", "cuesOut")}
        result["ok"] = True
        result["stage"] = "plan"
        result["plannedOutDir"] = str(out_dir)
        result["plannedOutFile"] = str(out_dir / _safe_name(f"原片混剪-{plan['presetLabel']}-{plan['mode']}.mp4"))
        result["subtitles"] = {**plan["subtitles"], "cues": plan["cuesOut"]}
        return result
    preview = stage == "preview"
    base_name = _safe_name(f"{'预览' if preview else '原片混剪'}-{plan['presetLabel']}-{time.strftime('%Y%m%d-%H%M%S')}")
    target_name = str(plan["config"].get("outFile") or "").strip() or f"{base_name}.mp4"
    out_path = out_dir / (prefix + target_name)
    out_path = _unique_path(out_path)
    work_dir = out_dir / (prefix + ("work-preview" if preview else "work-final"))
    if work_dir.exists():
        shutil.rmtree(work_dir, ignore_errors=True)
    work_dir.mkdir(parents=True, exist_ok=True)
    # 字幕文件始终先写到 work，供烧录与最终输出
    write_srt(plan["cuesOut"], work_dir / "subs.srt")
    render_info = render_plan(plan, str(out_path), str(work_dir), preview=preview,
                              bgm=str(plan.get("config", {}).get("bgm") or ""),
                              bgm_gain_db=float(plan.get("bgmGainDb") or -26))
    plan["_avDiff"] = render_info.get("avDurationDiff", 0.0)
    plan["_preview"] = preview
    result = write_outputs(plan, str(out_path), preview=preview, actual_duration=render_info.get("duration"))
    result["preview"] = preview
    result["avDurationDiff"] = render_info.get("avDurationDiff", 0.0)
    result["warnings"] = plan.get("warnings") or []
    result["selectedSourceSeconds"] = plan.get("selectedSourceSeconds")
    result["cutSeconds"] = plan.get("cutSeconds")
    result["originalDuration"] = plan.get("originalDuration")
    result["gapDecisions"] = plan.get("gapDecisions") or []
    result["gapEnabled"] = plan.get("gapEnabled")
    result["basis"] = plan.get("basis")
    result["chain"] = plan.get("chain") or []
    result["distribution"] = plan.get("distribution") or {}
    result["removed"] = plan.get("removed") or []
    result["storyDecisions"] = plan.get("storyDecisions") or []
    result["storyCuts"] = plan.get("storyCuts") or []
    result["recognition"] = plan.get("recognition") or {}
    result["keepOriginal"] = bool(plan.get("keepOriginal"))
    result["source"] = plan.get("source")
    return result


def _safe_name(name: str) -> str:
    return re.sub(r'[\\/:*?"<>|\x00-\x1f]+', "-", str(name or "原片混剪")).strip(" -.") or "原片混剪"


def _unique_path(path: Path) -> Path:
    if not path.exists():
        return path
    stem, suffix = path.stem, path.suffix
    for i in range(2, 1000):
        cand = path.with_name(f"{stem}-{i}{suffix}")
        if not cand.exists():
            return cand
    return path.with_name(f"{stem}-{int(time.time() * 1000)}{suffix}")


def unique_out_dir(root: str | Path) -> str:
    """生成精确到秒/毫秒且带随机后缀的输出目录，避免同分钟连续试剪相互覆盖。"""
    root = Path(root)
    stamp = time.strftime("%Y%m%d-%H%M%S") + f"-{int(time.time() * 1000) % 1000:03d}"
    base = root / f"{stamp}-{random.randint(1000, 9999)}"
    while base.exists():
        base = root / f"{stamp}-{random.randint(1000, 9999)}"
    return str(base)


# ── 旧签名兼容 build() ────────────────────────────────────────────────────────


def _story_ext():
    import recut_story
    return recut_story


def compress_gaps(ctx: dict, clips: list[dict], config: dict) -> dict:
    """DUAN-32：story 模式走本地人声边界/声学事件/画面运动路径；旧模式与兼容调用保持原逻辑。"""
    ext = _story_ext()
    if config.get("keepOriginal"):
        return ext.compress_gaps_keep_original(ctx, clips, config)
    if ctx.get("voice") is not None:
        return ext.compress_gaps_voice(ctx, clips, config)
    return _compress_gaps_legacy(ctx, clips, config)


def build(src_dir: str, out_path: str, work_dir: str, target_seconds: float = 210.0,
          speed: float = 1.12, seg_min: float = 5.0, seg_max: float = 14.0,
          mode: str = "even", run_dir: str = "", bgm: str = "", bgm_gain_db: float = -26.0,
          **kwargs) -> dict:
    """兼容旧调用；支持新参数：preset、gap_compress/gapCompress、gap_min、gap_margin、
    protected/protectedRanges、restored_cuts、restore_beats、effects、color、burn_subtitles、
    projectId/project_dir、srt、stage。"""
    spec = {
        "dir": src_dir, "mode": mode, "runDir": run_dir, "target": target_seconds,
        "speed": speed, "segMin": seg_min, "segMax": seg_max, "bgm": bgm, "bgmGainDb": bgm_gain_db,
        "outFile": os.path.basename(out_path),
        "outDir": str(Path(out_path).parent),
    }
    aliases = {
        "preset": "preset", "story_preset": "preset",
        "gap_compress": "gapCompress", "gapCompress": "gapCompress", "enable_gap_compress": "gapCompress",
        "gap_min": "gapMin", "gapMin": "gapMin",
        "gap_margin": "gapMargin", "gapMargin": "gapMargin",
        "protected": "protectedRanges", "protectedRanges": "protectedRanges", "protected_ranges": "protectedRanges",
        "restored_cuts": "restoredCuts", "restoredCuts": "restoredCuts",
        "restore_beats": "restoreBeats", "restoreBeats": "restoreBeats",
        "effects": "effects", "color": "color",
        "burn_subtitles": "burnSubtitles", "burnSubtitles": "burnSubtitles",
        "projectId": "projectId", "project_id": "projectId", "projectDir": "projectDir", "project_dir": "projectDir",
        "srt": "srt", "stage": "stage",
        "keepOriginal": "keepOriginal", "keep_original": "keepOriginal",
        "retryRecognition": "retryRecognition", "retry_recognition": "retryRecognition",
    }
    for k, v in kwargs.items():
        if v is None:
            continue
        if k in aliases:
            spec[aliases[k]] = v
        elif k in ("gap", "subtitles"):
            spec[k] = v
    if (spec.get("stage") or "export") == "plan":
        plan = compute_plan(spec, legacy_build=False)
        return {k: v for k, v in plan.items() if k not in ("segmentsOut", "cuesOut")}
    plan = compute_plan(spec, legacy_build=False)
    out_path = str(out_path)
    work = Path(work_dir)
    work.mkdir(parents=True, exist_ok=True)
    write_srt(plan["cuesOut"], work / "subs.srt")
    render_info = render_plan(plan, out_path, str(work), preview=False,
                              bgm=str(spec.get("bgm") or ""), bgm_gain_db=float(spec.get("bgmGainDb") or -26))
    plan["_avDiff"] = render_info.get("avDurationDiff", 0.0)
    result = write_outputs(plan, out_path, preview=False, actual_duration=render_info.get("duration"))
    # 旧调用方需要的关键字段
    return {
        "ok": True, "file": result["file"], "duration": result["duration"],
        "clips": result["clips"], "speed": result["speed"], "edl": result["edlJson"],
        "edlCsv": result["edlCsv"], "subtitles": result["subtitles"],
        "planJson": result["planJson"], "warnings": result["warnings"],
        "mode": result["mode"], "preset": result["preset"],
        "originalDuration": plan.get("originalDuration"),
        "selectedSourceSeconds": plan.get("selectedSourceSeconds"),
        "cutSeconds": plan.get("cutSeconds"),
        "avDurationDiff": result.get("avDurationDiff", 0.0),
        "timeline": result.get("timeline") or [],
        "cuts": plan.get("cuts") or [],
        "gapDecisions": plan.get("gapDecisions") or [],
        "basis": plan.get("basis") or {},
        "chain": plan.get("chain") or [],
        "removed": plan.get("removed") or [],
        "gapEnabled": plan.get("gapEnabled"),
        "summary": result.get("summary"),
        "storyCuts": plan.get("storyCuts") or [],
        "recognition": plan.get("recognition") or {},
    }
