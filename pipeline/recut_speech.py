"""DUAN-32 原片精剪：本地人声边界、声学事件与画面指纹分析（离线，不上传素材）。

- 人声边界：优先由调用方复用分集/合并字幕；缺少字幕的集才调用本模块的本地 VAD
  （faster_whisper.vad.get_speech_timestamps，Silero VAD，16 kHz 单声道）。
- 声学事件：识别敲门/撞击等突发音效、非对白声段，供间隙压缩保护与留白。
- 画面指纹：2 fps、32x32 灰度（8x8 归一化特征）与帧差，用于跨集/集内重复画面与静默等候判断。
- 语义复核（按需）：只对候选间隙窗口或重复画面候选调用本机 ASR 服务（127.0.0.1:7860），
  带时间码文本，不伪装成外挂字幕；服务不可用时静默跳过。
- 所有结果按「源文件身份(path/size/mtime) + 参数 + 版本」缓存到数据根目录
  recut/.speech-cache/，批量预览/导出时同一集只分析一次。
"""
from __future__ import annotations

import gzip
import hashlib
import json
import os
import subprocess
import sys
import time
import urllib.request
import uuid
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_DEPS = _HERE.parent / ".pipeline-deps"
if _DEPS.is_dir() and str(_DEPS) not in sys.path:
    sys.path.insert(0, str(_DEPS))
os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("HF_HUB_DISABLE_XET", "1")
os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")

CACHE_VERSION = "duan32-speech-1"
AUDIO_SR = 16000
FRAME_HOP = 0.01            # 10 ms 能量帧
BAND_HOP = 0.25             # 0.25 s 频谱包络帧
BAND_COUNT = 12
VIDEO_FPS = 2.0
VIDEO_SIZE = 32
EVENT_GUARD = 0.35          # 声学事件前后保护秒数
MIN_SPEECH_BLIP = 0.18      # 少于该时长的 VAD 段视为极短毛刺，不单独保护
SHOT_MOTION_GUARD = 0.30    # 跨镜头裁剪时，镜头切换点前后不计入连续动作运动统计

VAD_PARAMS = {
    "threshold": 0.5,
    "min_speech_duration_ms": 140,
    "min_silence_duration_ms": 450,
    "speech_pad_ms": 120,
}

_ASR_URL = (os.environ.get("DSH_AI_VIDEO_ASR_URL") or "http://127.0.0.1:7860").rstrip("/")


def _ffmpeg() -> str:
    env = os.environ.get("DSH_AI_VIDEO_FFMPEG")
    if env:
        return env
    bundled = _HERE.parent / "bin" / "ffmpeg.exe"
    return str(bundled) if bundled.is_file() else "ffmpeg"


def _no_window() -> int:
    return 0x08000000 if os.name == "nt" else 0


def data_root() -> Path:
    raw = os.environ.get("DSH_AI_VIDEO_ROOT")
    return Path(raw) if raw else (Path.home() / "Documents" / "DSH AI视频解说")


def cache_root() -> Path:
    raw = os.environ.get("DSH_AI_VIDEO_SPEECH_CACHE")
    if raw:
        return Path(raw)
    return data_root() / "recut" / ".speech-cache"


def _identity(path: str) -> dict:
    p = Path(path)
    st = p.stat()
    return {"path": str(p.resolve()), "size": int(st.st_size), "mtimeNs": int(st.st_mtime_ns)}


def _key(payload: dict) -> str:
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


def _profile_key(path: str, need_video: bool = True) -> str | None:
    try:
        ident = _identity(path)
    except Exception:  # noqa: BLE001
        return None
    return _key({
        "v": CACHE_VERSION,
        "id": ident,
        "vad": VAD_PARAMS,
        "audio": {"sr": AUDIO_SR, "hop": FRAME_HOP, "bandHop": BAND_HOP, "bands": BAND_COUNT},
        "video": {"fps": VIDEO_FPS, "size": VIDEO_SIZE} if need_video else None,
    })


def _cache_file(kind: str, key: str) -> Path:
    return cache_root() / kind / f"{key}.json.gz"


def _load_cache(kind: str, key: str) -> dict | None:
    f = _cache_file(kind, key)
    if not f.is_file():
        return None
    try:
        with gzip.open(f, "rt", encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:  # noqa: BLE001
        return None


def _save_cache(kind: str, key: str, data: dict) -> None:
    try:
        f = _cache_file(kind, key)
        f.parent.mkdir(parents=True, exist_ok=True)
        tmp = f.with_name(f.name + f".{os.getpid()}.tmp")
        with gzip.open(tmp, "wt", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, separators=(",", ":"))
        os.replace(tmp, f)
    except Exception:  # noqa: BLE001
        pass


def speech_disabled() -> bool:
    return str(os.environ.get("DSH_AI_VIDEO_SPEECH_DISABLED") or "").strip() in ("1", "true", "yes")


def asr_disabled() -> bool:
    return str(os.environ.get("DSH_AI_VIDEO_ASR_DISABLED") or "").strip() in ("1", "true", "yes")


# ── 音频解码与特征 ──────────────────────────────────────────────────────────

def _decode_audio(path: str):
    import numpy as np

    res = subprocess.run(
        [_ffmpeg(), "-hide_banner", "-loglevel", "error", "-i", str(path), "-vn",
         "-ac", "1", "-ar", str(AUDIO_SR), "-f", "s16le", "-"],
        capture_output=True, timeout=900, creationflags=_no_window(),
    )
    if res.returncode != 0 or not res.stdout:
        err = (res.stderr or b"").decode("utf-8", "replace")[-300:]
        raise RuntimeError("ffmpeg 解码音频失败：" + err)
    return np.frombuffer(res.stdout, dtype=np.int16).astype(np.float32) / 32768.0


def _energy_db(pcm):
    import numpy as np

    hop = int(FRAME_HOP * AUDIO_SR)
    n = len(pcm) // hop
    if n <= 0:
        return np.zeros(0, dtype=np.float32)
    fr = pcm[: n * hop].reshape(n, hop)
    rms = np.sqrt(np.mean(fr * fr, axis=1))
    return (20.0 * np.log10(np.maximum(rms, 1e-9))).astype(np.float32)


def _band_features(pcm):
    import numpy as np

    n = int(BAND_HOP * AUDIO_SR)
    nfr = len(pcm) // n
    if nfr <= 0:
        return np.zeros((0, BAND_COUNT), dtype=np.float32), np.zeros(0, dtype=np.float32)
    fr = pcm[: nfr * n].reshape(nfr, n) * np.hanning(n).astype(np.float32)
    power = np.abs(np.fft.rfft(fr, axis=1)) ** 2
    freqs = np.fft.rfftfreq(n, 1.0 / AUDIO_SR)
    edges = np.geomspace(60.0, 7000.0, BAND_COUNT + 1)
    bands = np.stack([
        power[:, (freqs >= edges[i]) & (freqs < edges[i + 1])].sum(axis=1)
        for i in range(BAND_COUNT)
    ], axis=1)
    logb = np.log10(bands + 1e-8).astype(np.float32)
    shape = logb - logb.mean(axis=1, keepdims=True)
    level = logb.mean(axis=1)
    return shape, level


def _vad_speech(pcm) -> list[tuple[float, float]]:
    from faster_whisper.vad import VadOptions, get_speech_timestamps

    opts = VadOptions(
        threshold=float(VAD_PARAMS["threshold"]),
        min_speech_duration_ms=int(VAD_PARAMS["min_speech_duration_ms"]),
        min_silence_duration_ms=int(VAD_PARAMS["min_silence_duration_ms"]),
        speech_pad_ms=int(VAD_PARAMS["speech_pad_ms"]),
    )
    ts = get_speech_timestamps(pcm, opts)
    out = []
    for item in ts or []:
        s = float(item.get("start") or 0) / AUDIO_SR
        e = float(item.get("end") or 0) / AUDIO_SR
        if e - s >= MIN_SPEECH_BLIP:
            out.append((round(s, 3), round(e, 3)))
    return out


def speech_guard_ranges(segments, min_duration: float = MIN_SPEECH_BLIP) -> list[tuple[float, float]]:
    """提取需要保护的有效 VAD 人声区间；过滤 <min_duration 的极短毛刺。"""
    out: list[tuple[float, float]] = []
    for seg in segments or []:
        try:
            s, e = float(seg[0]), float(seg[1])
        except Exception:  # noqa: BLE001
            continue
        if e - s >= float(min_duration):
            out.append((s, e))
    return out


def event_guard_ranges(events=None, vad_sfx=None, guard: float = EVENT_GUARD) -> list[tuple[float, float]]:
    """提取声学事件与非对白音效的前后保护窗口（±guard 秒）。"""
    out: list[tuple[float, float]] = []
    g = max(0.0, float(guard))
    for ev in events or []:
        if not isinstance(ev, dict):
            continue
        try:
            s, e = float(ev.get("start") or 0), float(ev.get("end") or 0)
        except Exception:  # noqa: BLE001
            continue
        if e > s - 0.001:
            out.append((s - g, e + g))
    for seg in vad_sfx or []:
        try:
            s, e = float(seg[0]), float(seg[1])
        except Exception:  # noqa: BLE001
            continue
        if e > s:
            out.append((s - g, e + g))
    return out


def _classify_segments(segments: list[tuple[float, float]], db, speech_level: float, noise_floor: float):
    """把 VAD 段分成「人声」与「非对白声段（敲门等）」，并扫描突发声事件。"""
    import numpy as np

    hop = FRAME_HOP
    n = len(db)
    speech: list[list[float]] = []
    sfx: list[list[float]] = []
    events: list[dict] = []
    active_thr = speech_level - 12.0
    for s, e in segments:
        i0 = max(0, int(round(s / hop)))
        i1 = min(n, int(round(e / hop)))
        if i1 <= i0:
            continue
        seg = db[i0:i1]
        active_ratio = float(np.mean(seg >= active_thr)) if len(seg) else 0.0
        dur = e - s
        # 真实人声在 VAD 段内是持续的；敲门/撞击等音效段的活跃占比明显偏低
        if dur <= 1.35 and active_ratio < 0.42:
            sfx.append([round(s, 3), round(e, 3)])
            events.append({"start": round(s, 3), "end": round(e, 3), "kind": "sfx"})
        else:
            speech.append([round(s, 3), round(e, 3)])
    if n >= 16 and speech_level > -100:
        thr_abs = max(-45.0, speech_level - 16.0, noise_floor + 12.0)
        speech_ranges = [(float(s), float(e)) for s, e in speech]
        sfx_mask = np.zeros(n, dtype=bool)
        for s, e in sfx:
            sfx_mask[max(0, int(s / hop)): min(n, int(e / hop))] = True
        peaks = []
        for i in range(12, n - 1):
            cur = float(db[i])
            if cur < thr_abs:
                continue
            prev = float(np.median(db[max(0, i - 12): i - 2]))
            if cur - prev < 10.0:
                continue
            t = i * hop
            near_speech_start = any(-0.08 <= (t - s) <= 0.20 for s, _ in speech_ranges)
            if near_speech_start:
                continue
            in_speech = any(s <= t <= e for s, e in speech_ranges)
            if in_speech and not sfx_mask[i]:
                continue
            peaks.append(i)
        groups: list[list[int]] = []
        for i in peaks:
            if groups and i - groups[-1][-1] <= 45:
                groups[-1].append(i)
            else:
                groups.append([i])
        for grp in groups:
            i0 = grp[0]
            peak = float(np.max(db[i0: min(n, i0 + 40)]))
            j = i0
            limit = min(n, i0 + 60)
            while j < limit and float(db[j]) > peak - 22.0 and float(db[j]) > noise_floor + 6.0:
                j += 1
            events.append({
                "start": round(i0 * hop, 3),
                "end": round(max(j, i0 + 1) * hop, 3),
                "kind": "transient",
            })
    events.sort(key=lambda x: x["start"])
    merged: list[dict] = []
    for ev in events:
        if merged and ev["start"] <= merged[-1]["end"] + 0.15:
            merged[-1]["end"] = round(max(merged[-1]["end"], ev["end"]), 3)
            if ev["kind"] not in merged[-1]["kind"]:
                merged[-1]["kind"] = merged[-1]["kind"] + "+" + ev["kind"]
        else:
            merged.append(dict(ev))
    return speech, sfx, merged


def _video_profile(path: str):
    import numpy as np

    res = subprocess.run(
        [_ffmpeg(), "-hide_banner", "-loglevel", "error", "-i", str(path), "-an",
         "-vf", f"fps={VIDEO_FPS},scale={VIDEO_SIZE}:{VIDEO_SIZE}", "-pix_fmt", "gray",
         "-f", "rawvideo", "-"],
        capture_output=True, timeout=900, creationflags=_no_window(),
    )
    if res.returncode != 0 or not res.stdout:
        err = (res.stderr or b"").decode("utf-8", "replace")[-300:]
        raise RuntimeError("ffmpeg 解码画面失败：" + err)
    arr = np.frombuffer(res.stdout, dtype=np.uint8)
    cell = VIDEO_SIZE * VIDEO_SIZE
    n = len(arr) // cell
    if n <= 0:
        return [], [], []
    v = arr[: n * cell].reshape(n, VIDEO_SIZE, VIDEO_SIZE).astype(np.float32) / 255.0
    k = VIDEO_SIZE // 8
    v8 = v.reshape(n, 8, k, 8, k).mean(axis=(2, 4)).reshape(n, 64)
    stds = v8.std(axis=1)
    nv = v8 - v8.mean(axis=1, keepdims=True)
    nv = nv / (np.linalg.norm(nv, axis=1, keepdims=True) + 1e-6)
    diffs = np.mean(np.abs(np.diff(v, axis=0)), axis=(1, 2)) if n > 1 else np.zeros(0, dtype=np.float32)
    frames8 = [[round(float(x), 3) for x in row] for row in nv]
    return frames8, [round(float(x), 4) for x in diffs], [round(float(x), 3) for x in stds]


# ── 本地 ASR 短片段复核（带时间码文本，按需调用）──────────────────────────────

def asr_available(timeout: float = 1.0) -> bool:
    if asr_disabled():
        return False
    try:
        with urllib.request.urlopen(f"{_ASR_URL}/health", timeout=timeout) as resp:
            return resp.status == 200
    except Exception:  # noqa: BLE001
        return False


def transcribe_span(path: str, start: float, end: float, *, force: bool = False) -> dict:
    """转写 [start,end] 原声音频，返回带绝对时间码的文本片段；按源身份+区间缓存。"""
    empty = {"ok": False, "engine": "", "model": "", "start": round(start, 3), "end": round(end, 3),
             "text": "", "segments": [], "error": "", "cached": False}
    if speech_disabled() or asr_disabled():
        empty["error"] = "本地语音识别已禁用"
        return empty
    try:
        ident = _identity(path)
    except Exception:  # noqa: BLE001
        empty["error"] = "源文件不存在"
        return empty
    key = _key({"v": CACHE_VERSION, "id": ident, "start": round(float(start), 2),
                "end": round(float(end), 2), "asr": "span-1"})
    if not force:
        cached = _load_cache("asr", key)
        if cached and isinstance(cached, dict):
            cached = dict(cached)
            cached["cached"] = True
            return cached
    if not asr_available():
        empty["error"] = "本地 ASR 服务不可用"
        return empty
    try:
        dur = max(0.2, min(45.0, float(end) - float(start)))
        res = subprocess.run(
            [_ffmpeg(), "-hide_banner", "-loglevel", "error", "-ss", f"{float(start):.3f}",
             "-t", f"{dur:.3f}", "-i", str(path), "-vn", "-ac", "1", "-ar", "16000", "-f", "wav", "-"],
            capture_output=True, timeout=120, creationflags=_no_window(),
        )
        if res.returncode != 0 or not res.stdout:
            empty["error"] = "音频片段提取失败"
            return empty
        boundary = f"----dsh{uuid.uuid4().hex}"
        body = bytearray()
        body += f"--{boundary}\r\n".encode()
        body += b'Content-Disposition: form-data; name="file"; filename="span.wav"\r\nContent-Type: audio/wav\r\n\r\n'
        body += res.stdout + b"\r\n"
        body += f"--{boundary}\r\n".encode()
        body += b'Content-Disposition: form-data; name="language"\r\n\r\nzh\r\n'
        body += f"--{boundary}--\r\n".encode()
        req = urllib.request.Request(
            f"{_ASR_URL}/asr", data=bytes(body), method="POST",
            headers={"content-type": f"multipart/form-data; boundary={boundary}"},
        )
        with urllib.request.urlopen(req, timeout=180) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
        segs = []
        for seg in data.get("segments") or []:
            text = str(seg.get("text") or "").strip()
            if not text:
                continue
            segs.append({
                "start": round(float(start) + float(seg.get("start") or 0), 3),
                "end": round(float(start) + float(seg.get("end") or 0), 3),
                "text": text,
            })
        out = {
            "ok": True, "engine": str(data.get("engine") or "faster-whisper"),
            "model": str(data.get("model") or ""),
            "start": round(float(start), 3), "end": round(float(start) + dur, 3),
            "text": str(data.get("text") or ""), "segments": segs, "error": "",
            "cached": False,
        }
        _save_cache("asr", key, out)
        return out
    except Exception as error:  # noqa: BLE001
        empty["error"] = f"ASR 复核失败：{type(error).__name__}: {error}"[:200]
        return empty


# ── 对外：单集分析档案（带磁盘缓存）──────────────────────────────────────────

def _blank_profile(path: str, duration: float = 0.0) -> dict:
    return {
        "ok": False, "path": str(path), "duration": float(duration or 0.0), "cached": False,
        "audio": {
            "ok": False, "decodeOk": False, "vadOk": False, "error": "", "engine": "",
            "speech": [], "sfx": [], "events": [], "frameDb": [], "hop": FRAME_HOP,
            "bandShape": [], "bandLevel": [], "bandHop": BAND_HOP,
            "speechLevelDb": None, "noiseFloorDb": None, "speechSource": "vad", "asrTextCues": [],
        },
        "video": {"ok": False, "fps": VIDEO_FPS, "size": VIDEO_SIZE, "frames8": [], "diffs": [],
                  "stds": [], "error": ""},
    }


def episode_profile_cached(path: str, duration: float = 0.0, *, need_video: bool = True) -> dict | None:
    """只读缓存；未命中返回 None（不触发分析，用于对比上一组/前序集）。"""
    key = _profile_key(path, need_video=need_video)
    if not key:
        return None
    cached = _load_cache("profile", key)
    if cached and isinstance(cached, dict):
        cached = dict(cached)
        cached["cached"] = True
        return cached
    return None


def episode_profile(path: str, duration: float = 0.0, *, force: bool = False, need_video: bool = True) -> dict:
    result = _blank_profile(path, duration)
    p = Path(str(path))
    if not p.is_file():
        result["audio"]["error"] = "源文件不存在"
        result["video"]["error"] = "源文件不存在"
        return result
    key = _profile_key(str(p), need_video=need_video)
    if not key:
        result["audio"]["error"] = "无法读取源文件身份"
        return result
    if not force:
        cached = episode_profile_cached(str(p), duration, need_video=need_video)
        if cached:
            return cached
    if speech_disabled():
        result["audio"]["error"] = "本地人声检测已禁用（隔离测试）"
        result["video"]["error"] = "本地人声检测已禁用（隔离测试）"
        return result
    started = time.time()
    try:
        import numpy as np  # noqa: F401
    except Exception as error:  # noqa: BLE001
        result["audio"]["error"] = f"缺少本地音频分析依赖 numpy：{error}"[:200]
        return result

    # ── 音频 ──
    try:
        pcm = _decode_audio(str(p))
        dur = len(pcm) / float(AUDIO_SR)
        result["duration"] = round(dur, 3)
        db = _energy_db(pcm)
        shape, level = _band_features(pcm)
        result["audio"]["decodeOk"] = True
        segs: list[tuple[float, float]] = []
        engine = "faster_whisper.vad（Silero VAD，本地离线）"
        try:
            segs = _vad_speech(pcm)
            result["audio"]["vadOk"] = True
            try:
                import faster_whisper  # noqa: PLC0415
                engine = f"faster_whisper.vad {getattr(faster_whisper, '__version__', '')}（Silero VAD，本地离线）".replace("  ", " ")
            except Exception:  # noqa: BLE001
                pass
            result["audio"]["engine"] = engine
        except Exception as error:  # noqa: BLE001
            result["audio"]["vadError"] = f"{type(error).__name__}: {error}"[:240]
        if segs:
            mask = np.zeros(len(db), dtype=bool)
            for s, e in segs:
                mask[max(0, int(s / FRAME_HOP)): min(len(db), int(e / FRAME_HOP))] = True
            speech_level = float(np.median(db[mask])) if mask.any() else float(np.percentile(db, 95))
            noise_floor = float(np.percentile(db, 10)) if len(db) else -60.0
            speech, sfx, events = _classify_segments(segs, db, speech_level, noise_floor)
            result["audio"].update({
                "speech": speech, "sfx": sfx, "events": events,
                "speechLevelDb": round(speech_level, 2), "noiseFloorDb": round(noise_floor, 2),
            })
        elif result["audio"]["vadOk"]:
            speech_level = float(np.percentile(db, 95)) if len(db) else -60.0
            noise_floor = float(np.percentile(db, 10)) if len(db) else -60.0
            # 即使 VAD 未检出人声，也扫描突发瞬态/敲击等声学事件，供间隙与片头片尾保护使用
            speech, sfx, events = _classify_segments([], db, speech_level, noise_floor)
            result["audio"].update({
                "speech": speech, "sfx": sfx, "events": events,
                "speechLevelDb": round(speech_level, 2), "noiseFloorDb": round(noise_floor, 2),
            })
        result["audio"]["frameDb"] = [round(float(v), 1) for v in db]
        result["audio"]["bandShape"] = [[round(float(v), 3) for v in row] for row in shape]
        result["audio"]["bandLevel"] = [round(float(v), 3) for v in level]
        if result["audio"]["vadOk"]:
            result["audio"]["ok"] = True
        else:
            # VAD 不可用时的本地带时间码 ASR 回退（仅本地服务）
            asr = transcribe_span(str(p), 0.0, dur, force=False)
            if asr.get("ok") and asr.get("segments"):
                result["audio"]["speech"] = [[round(float(s["start"]), 3), round(float(s["end"]), 3)]
                                             for s in asr["segments"]]
                result["audio"]["speechSource"] = "asr"
                result["audio"]["asrTextCues"] = asr["segments"]
                result["audio"]["engine"] = f"本地 ASR 回退（{asr.get('engine')} {asr.get('model')}）"
                result["audio"]["ok"] = True
            else:
                err = result["audio"].get("vadError") or "未知错误"
                extra = "；本地 ASR 回退不可用" if not asr.get("ok") else "；ASR 未返回时间码片段"
                result["audio"]["error"] = ("本地人声检测不可用：" + err + extra)[:320]
    except Exception as error:  # noqa: BLE001
        result["audio"]["error"] = f"音频分析失败：{type(error).__name__}: {error}"[:300]

    # ── 画面 ──
    if need_video:
        try:
            frames8, diffs, stds = _video_profile(str(p))
            result["video"].update({"ok": bool(frames8), "frames8": frames8, "diffs": diffs, "stds": stds})
        except Exception as error:  # noqa: BLE001
            result["video"]["error"] = f"画面分析失败：{type(error).__name__}: {error}"[:300]

    result["ok"] = bool(result["audio"]["decodeOk"] or result["video"]["ok"])
    result["createdAt"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    result["elapsedSec"] = round(time.time() - started, 2)
    if result["audio"]["decodeOk"] or result["video"]["ok"]:
        to_cache = {k: v for k, v in result.items() if k not in ("cached", "elapsedSec", "createdAt")}
        _save_cache("profile", key, to_cache)
    return result


if __name__ == "__main__":  # 自检/调试：python recut_speech.py <video>
    import json as _json

    for arg in sys.argv[1:]:
        prof = episode_profile(arg, force=True)
        audio = prof.get("audio") or {}
        print(_json.dumps({
            "file": os.path.basename(arg), "duration": prof.get("duration"),
            "audioOk": audio.get("ok"), "vadOk": audio.get("vadOk"), "engine": audio.get("engine"),
            "error": audio.get("error"), "speech": len(audio.get("speech") or []),
            "sfx": audio.get("sfx"), "events": len(audio.get("events") or []),
            "speechLevelDb": audio.get("speechLevelDb"), "noiseFloorDb": audio.get("noiseFloorDb"),
            "videoOk": (prof.get("video") or {}).get("ok"), "frames": len((prof.get("video") or {}).get("frames8") or []),
            "elapsedSec": prof.get("elapsedSec"),
        }, ensure_ascii=False))
