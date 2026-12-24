"""DUAN-32 原片精剪：自动时长（剧情去重 / 无新信息等候）、人声边界间隙压缩与统计汇总。

被 recut.py 以最小侵入方式调用：
- hydrate_speech: 复用字幕 + 缺字幕集用本地 VAD（必要时本地 ASR 回退），分析声学事件与画面指纹（带磁盘缓存）。
- auto_story_plan: 自动时长下按剧情处理跨集回顾/重复片头尾/重复画面台词/无新信息等候；无安全剪点时如实 0 删减。
- compress_gaps_voice: 以「0.7s 候选、两侧约 0.16s 留白」压缩普通停顿；敲门/撞击/剑鸣/反转前停顿/画面运动受保护。
- build_summary: 原片/剧情去重/间隙压缩/倍速节省/预计与实际成片/零删减标签/人声来源。
"""
from __future__ import annotations

import math
import os
import re
from pathlib import Path

import recut as core
import recut_speech as speech

EVENT_GUARD = float(getattr(speech, "EVENT_GUARD", 0.35))
CONTINUE_CHARS = "，,、：:—-"
WAIT_PAD = 0.5
WAIT_MIN_GAP = 3.5
WAIT_MIN_CUT = 2.5
WAIT_MIN_SPEECH_SEGMENTS = 2


def _f(value, default=0.0):
    try:
        return float(value)
    except Exception:  # noqa: BLE001
        return default


def _merge_intervals(intervals, gap=0.02):
    items = sorted((max(0.0, float(s)), float(e)) for s, e in intervals if float(e) > float(s) + 1e-6)
    merged = []
    for s, e in items:
        if merged and s <= merged[-1][1] + gap:
            merged[-1] = (merged[-1][0], max(merged[-1][1], e))
        else:
            merged.append((s, e))
    return merged


def _overlap_len(a0, a1, b0, b1):
    return max(0.0, min(a1, b1) - max(a0, b0))


# ── 人声边界/声学档案注入 ──────────────────────────────────────────────────────


def hydrate_speech(ctx: dict, cfg: dict, config: dict) -> list[str]:
    warnings: list[str] = []
    profiles: dict[int, dict] = {}
    voice: dict[int, dict] = {}
    recog_eps: list[dict] = []
    retry = bool(cfg.get("retryRecognition"))
    mod = speech
    cues_by_ep: dict[int, list[dict]] = {}
    for cue in ctx.get("cues") or []:
        cues_by_ep.setdefault(int(cue["episode"]), []).append(cue)
    for k in cues_by_ep:
        cues_by_ep[k].sort(key=lambda c: c["start"])
    analyzed = 0
    cached_hits = 0
    for ep in ctx["episodes"]:
        ep_no = int(ep["number"])
        ep_cues = cues_by_ep.get(ep_no) or []
        prof = None
        try:
            prof = mod.episode_profile(ep["file"], float(ep.get("duration") or 0), force=retry, need_video=True)
        except Exception as error:  # noqa: BLE001
            warnings.append(f"第 {ep_no} 集本地声音/画面分析异常（{type(error).__name__}），已保守处理。")
        if prof:
            if prof.get("cached"):
                cached_hits += 1
            else:
                analyzed += 1
        profiles[ep_no] = prof or {}
        audio = (prof or {}).get("audio") or {}
        video = (prof or {}).get("video") or {}
        audio_ok = bool(audio.get("ok")) and bool(audio.get("frameDb"))
        video_ok = bool(video.get("ok")) and bool(video.get("frames8"))
        vad_speech = [(float(x[0]), float(x[1])) for x in (audio.get("speech") or [])
                      if isinstance(x, (list, tuple)) and len(x) >= 2]
        vad_sfx = [(float(x[0]), float(x[1])) for x in (audio.get("sfx") or [])
                   if isinstance(x, (list, tuple)) and len(x) >= 2]
        events = list(audio.get("events") or [])
        speech_source = str(audio.get("speechSource") or "vad")
        engine = str(audio.get("engine") or "")
        if ep_cues:
            src = "subtitle"
            label = "外挂/复用字幕"
            speech_bounds = [(float(c["start"]), float(c["end"])) for c in ep_cues]
            detail = (f"字幕文件：{ctx.get('subtitleFile')}" if ctx.get("subtitleFile")
                      else (ctx.get("subtitleBasis") or "复用字幕"))
            unlabeled = list(vad_speech)
        elif audio_ok and (vad_speech or vad_sfx or audio.get("vadOk")):
            if speech_source == "asr" and vad_speech:
                src = "asr"
                label = "本地 ASR 时间码回退"
                detail = engine or "本地 ASR（按需回退）"
            else:
                src = "vad"
                label = "本地 VAD 人声边界"
                detail = engine or "faster_whisper.vad（Silero VAD，本地离线）"
            speech_bounds = list(vad_speech)
            unlabeled = []
        else:
            src = "none"
            label = "不可用（保守不剪）"
            speech_bounds = []
            unlabeled = []
            err = str(audio.get("error") or "")
            detail = err or ("未检测到人声" if audio_ok else "缺少对白字幕/人声边界")
        vinfo = {
            "source": src, "label": label, "detail": detail, "vadOk": bool(audio.get("vadOk")),
            "speech": speech_bounds,
            "vadSpeech": unlabeled if src == "subtitle" else list(vad_speech),
            "vadSfx": vad_sfx, "events": events, "engine": engine,
            "audioOk": audio_ok, "videoOk": video_ok, "hasEnergy": audio_ok,
            "speechSource": speech_source,
            "error": str(audio.get("error") or ""),
            "cached": bool((prof or {}).get("cached")),
            "videoError": str(video.get("error") or ""),
        }
        voice[ep_no] = vinfo
        recog_eps.append({
            "episode": ep_no, "name": ep.get("name") or "", "source": src, "label": label,
            "detail": detail, "engine": engine, "speechSegments": len(speech_bounds),
            "sfxEvents": len(events), "cached": vinfo["cached"], "audioOk": audio_ok,
            "videoOk": video_ok, "error": vinfo["error"], "videoError": vinfo["videoError"],
        })
    try:
        asr_available = bool(mod.asr_available(timeout=0.6))
    except Exception:  # noqa: BLE001
        asr_available = False
    recognition = {
        "retry": retry, "skipped": False, "analyzedEpisodes": analyzed, "cachedEpisodes": cached_hits,
        "engine": next((e["engine"] for e in recog_eps if e["engine"]), ""),
        "asrAvailable": asr_available,
        "voiceSources": [
            {"episode": e["episode"], "source": e["source"], "label": e["label"],
             "detail": e["detail"], "cached": e["cached"]}
            for e in recog_eps
        ],
        "episodes": recog_eps,
        "subtitleEpisodes": [e["episode"] for e in recog_eps if e["source"] == "subtitle"],
        "vadEpisodes": [e["episode"] for e in recog_eps if e["source"] == "vad"],
        "asrEpisodes": [e["episode"] for e in recog_eps if e["source"] == "asr"],
        "unavailableEpisodes": [e["episode"] for e in recog_eps if e["source"] == "none"],
    }
    ctx["profiles"] = profiles
    ctx["voice"] = voice
    ctx["recognition"] = recognition
    ctx["speechMod"] = mod
    ctx.pop("_priorProfiles", None)
    unavail = recognition["unavailableEpisodes"]
    if unavail:
        warnings.append(
            "缺少对白字幕/人声边界（第 " + "、".join(str(x) for x in unavail) +
            " 集），这些集已保守跳过自动间隙压缩；可点「重试识别」或导入字幕后重试。"
        )
    return warnings


def skipped_recognition(ctx: dict) -> dict:
    eps = [int(ep["number"]) for ep in ctx.get("episodes") or []]
    return {
        "retry": False, "skipped": True, "analyzedEpisodes": 0, "cachedEpisodes": 0,
        "engine": "", "asrAvailable": False, "episodes": [],
        "voiceSources": [
            {"episode": n, "source": "skipped", "label": "未识别（继续保留原片）",
             "detail": "用户选择继续保留原片：不删减任何内容，仅合并/变速/调色", "cached": False}
            for n in eps
        ],
        "subtitleEpisodes": [], "vadEpisodes": [], "asrEpisodes": [], "unavailableEpisodes": [],
    }


def voice_basis_line(recognition: dict) -> str:
    rec = recognition or {}
    if rec.get("skipped"):
        return "人声边界：未识别（用户选择继续保留原片，不删减内容）"
    eps = rec.get("episodes") or []
    if not eps:
        return ""
    sub = [e["episode"] for e in eps if e.get("source") == "subtitle"]
    vad = [e["episode"] for e in eps if e.get("source") == "vad"]
    asr = [e["episode"] for e in eps if e.get("source") == "asr"]
    none = [e["episode"] for e in eps if e.get("source") == "none"]
    parts = []
    if sub:
        parts.append(f"字幕 {len(sub)} 集（第 " + "、".join(str(x) for x in sub) + " 集）")
    if vad:
        parts.append(f"本地 VAD {len(vad)} 集（第 " + "、".join(str(x) for x in vad) + " 集）")
    if asr:
        parts.append(f"本地 ASR 回退 {len(asr)} 集（第 " + "、".join(str(x) for x in asr) + " 集）")
    if none:
        parts.append(f"不可用 {len(none)} 集（第 " + "、".join(str(x) for x in none) + " 集，保守不剪）")
    tail = []
    if rec.get("engine"):
        tail.append("引擎：" + str(rec["engine"]))
    if rec.get("asrAvailable") is not None:
        tail.append("本地 ASR 语义复核服务：" + ("可用" if rec.get("asrAvailable") else "不可用"))
    if rec.get("retry"):
        tail.append("本次为强制重试（忽略旧缓存重新识别）")
    elif rec.get("cachedEpisodes"):
        tail.append(f"命中缓存 {rec.get('cachedEpisodes')} 集")
    return "人声边界：" + " / ".join(parts) + ("；" + "；".join(tail) if tail else "")


# ── 画面/声纹指纹重复检测 ──────────────────────────────────────────────────────


def _grid_from_profile(prof):
    try:
        import numpy as np
    except Exception:  # noqa: BLE001
        return None
    if not isinstance(prof, dict):
        return None
    audio = prof.get("audio") or {}
    video = prof.get("video") or {}
    frames = video.get("frames8") or []
    shape = audio.get("bandShape") or []
    level = audio.get("bandLevel") or []
    if not video.get("ok") or len(frames) < 10 or len(shape) < 10 or len(level) < 10:
        return None
    V = np.asarray(frames, dtype=np.float32)
    if V.ndim != 2 or V.shape[1] != 64:
        return None
    stds = np.asarray(video.get("stds") or [0.0] * len(frames), dtype=np.float32)[: len(V)]
    n = min(len(V), len(shape) // 2, len(level) // 2)
    if n < 10:
        return None
    V = V[:n]
    stds = stds[:n]
    S = np.asarray(shape[: 2 * n], dtype=np.float32).reshape(n, 2, -1).mean(axis=1)
    L = np.asarray(level[: 2 * n], dtype=np.float32).reshape(n, 2).mean(axis=1)
    Sn = S / (np.linalg.norm(S, axis=1, keepdims=True) + 1e-6)
    return {"V": V, "std": stds, "S": Sn, "L": L, "n": int(n)}


def _match_diagonal(A, B, min_run=5, j_lo=0, j_hi=None, require_sep=0,
                    mean_thr=0.88, frame_thr=0.86):
    """在 B 中查找与 A 连续一致的片段（0.5s 网格，画面 8x8 + 声纹频谱 + 电平）。"""
    try:
        import numpy as np
    except Exception:  # noqa: BLE001
        return []
    nA = int(A["n"])
    nB = int(B["n"])
    j_hi = nB if j_hi is None else min(nB, int(j_hi))
    j_lo = max(0, int(j_lo))
    if j_hi - j_lo < min_run or nA < min_run:
        return []
    simS = B["S"] @ A["S"].T
    simV = B["V"] @ A["V"].T
    ld = np.abs(B["L"][:, None] - A["L"][None, :])
    comb = 0.55 * simS + 0.45 * simV - 0.25 * np.minimum(1.0, ld / 1.5)
    valid = (A["std"][None, :] >= 0.03) & (B["std"][:, None] >= 0.03)
    frame_ok = valid & (simS >= 0.80) & (simV >= 0.82) & (comb >= frame_thr)
    out = []
    for off in range(-(nB - 1), nA):
        if require_sep and (-off) < require_sep:
            continue
        js0 = max(j_lo, 0, -off)
        js1 = min(j_hi, nA - off)
        if js1 - js0 < min_run:
            continue
        js = np.arange(js0, js1)
        ks = js + off
        ok = frame_ok[js, ks]
        if not ok.any():
            continue
        idxs = np.flatnonzero(ok)
        splits = np.where(np.diff(idxs) > 1)[0]
        starts = np.r_[0, splits + 1]
        ends = np.r_[splits, len(idxs) - 1]
        for si, ei in zip(starts, ends):
            count = int(ei - si + 1)
            if count < min_run:
                continue
            sel = idxs[si: ei + 1]
            j0 = int(js[sel[0]])
            j1 = int(js[sel[-1]])
            k0 = int(ks[sel[0]])
            k1 = int(ks[sel[-1]])
            jj = js[sel]
            kk = ks[sel]
            sc = float(np.mean(comb[jj, kk]))
            mss = float(np.mean(simS[jj, kk]))
            msv = float(np.mean(simV[jj, kk]))
            if sc < mean_thr or mss < 0.82 or msv < 0.84:
                continue
            out.append({
                "j0": j0, "j1": j1, "k0": k0, "k1": k1,
                "score": round(sc, 3), "simS": round(mss, 3), "simV": round(msv, 3),
            })
    return out


def _load_prior_profiles(ctx: dict) -> list[dict]:
    if ctx.get("_priorProfiles") is not None:
        return ctx["_priorProfiles"]
    prior: list[dict] = []
    all_eps = ctx.get("allEpisodes") or []
    selected = {int(k) for k in (ctx.get("byNumber") or {}).keys()}
    first_pos = min((int(ep.get("position") or 0) for ep in all_eps
                     if int(ep.get("number") or -1) in selected), default=1)
    for ep in sorted(all_eps, key=lambda e: -int(e.get("position") or 0)):
        if int(ep.get("position") or 0) >= first_pos:
            continue
        prof = None
        try:
            prof = speech.episode_profile_cached(ep.get("file") or "", float(ep.get("duration") or 0), need_video=True)
        except Exception:  # noqa: BLE001
            prof = None
        if prof and (prof.get("video") or {}).get("ok") and (prof.get("audio") or {}).get("ok"):
            prior.append({"number": int(ep.get("number") or 0),
                          "duration": float(ep.get("duration") or 0), "profile": prof})
    ctx["_priorProfiles"] = prior
    return prior


def _fingerprint_dedup(ctx: dict, profiles: dict, prior: list[dict]) -> list[dict]:
    out: list[dict] = []
    eps = list(ctx["episodes"])
    grids: dict[int, dict] = {}
    for ep in eps:
        ep_no = int(ep["number"])
        g = _grid_from_profile(profiles.get(ep_no) or {})
        if g:
            grids[ep_no] = g
    earlier: list[dict] = []
    for item in prior or []:
        g = _grid_from_profile(item.get("profile") or {})
        if g:
            earlier.append({"number": int(item["number"]), "grid": g, "prior": True})

    def add_cross(earlier_item, cur_ep, cur_grid):
        ep_no = int(cur_ep["number"])
        dur = float(cur_ep.get("duration") or 0) or (cur_grid["n"] * 0.5)
        for r in _match_diagonal(earlier_item["grid"], cur_grid):
            cs = r["j0"] * 0.5
            ce = (r["j1"] + 1) * 0.5
            rdur = ce - cs
            if rdur < 2.5 - 1e-6:
                continue
            a0 = r["k0"] * 0.5
            a1 = (r["k1"] + 1) * 0.5
            head = r["j0"] <= 3
            tail = (r["j1"] >= cur_grid["n"] - 3) or (dur > 0 and ce >= dur - 2.0)
            if head:
                cs = 0.0
                kind = "head"
                title = "上集回顾/重复片头"
            elif tail:
                ce = max(ce, dur)
                kind = "tail"
                title = "重复片尾/下集预告"
            else:
                kind = "cross"
                title = "跨集重复画面/台词"
            ce = min(dur, max(cs + 1.0, ce)) if dur else max(cs + 1.0, ce)
            if ce - cs < 2.0 - 1e-6:
                continue
            out.append({
                "kind": "dedup", "subkind": kind, "episode": ep_no,
                "start": round(cs, 3), "end": round(ce, 3), "duration": round(ce - cs, 3),
                "title": title, "score": r["score"],
                "reason": (
                    f"{title}：与第 {earlier_item['number']} 集 {a0:.1f}–{a1:.1f}s 画面与声纹高度相似"
                    f"（综合 {r['score']:.2f}，画面 {r['simV']:.2f}，声音频谱 {r['simS']:.2f}），保留首次出现"
                ),
                "evidence": {
                    "type": "fingerprint", "matchedEpisode": earlier_item["number"],
                    "matchedStart": round(a0, 2), "matchedEnd": round(a1, 2),
                    "matchedSource": "prior-cache" if earlier_item.get("prior") else "group",
                    "score": r["score"], "audioShapeSim": r["simS"], "videoSim": r["simV"],
                    "runSeconds": round(rdur, 2),
                },
            })

    for ep in eps:
        ep_no = int(ep["number"])
        cur = grids.get(ep_no)
        dur = float(ep.get("duration") or 0) or (cur["n"] * 0.5 if cur else 0)
        if not cur:
            continue
        for item in earlier:
            add_cross(item, ep, cur)
        for r in _match_diagonal(cur, cur, min_run=6, require_sep=16, mean_thr=0.90, frame_thr=0.88):
            cs = r["j0"] * 0.5
            ce = (r["j1"] + 1) * 0.5
            if ce - cs < 3.0 - 1e-6 or cs < 6.0:
                continue
            a0 = r["k0"] * 0.5
            a1 = (r["k1"] + 1) * 0.5
            ce = min(dur, ce) if dur else ce
            if ce - cs < 3.0 - 1e-6:
                continue
            out.append({
                "kind": "dedup", "subkind": "intra", "episode": ep_no,
                "start": round(cs, 3), "end": round(ce, 3), "duration": round(ce - cs, 3),
                "title": "集内重复画面/台词", "score": r["score"],
                "reason": (
                    f"集内重复画面/台词：与本集 {a0:.1f}–{a1:.1f}s 画面与声纹高度相似"
                    f"（综合 {r['score']:.2f}），保留首次出现"
                ),
                "evidence": {
                    "type": "fingerprint-intra", "matchedEpisode": ep_no,
                    "matchedStart": round(a0, 2), "matchedEnd": round(a1, 2),
                    "score": r["score"], "audioShapeSim": r["simS"], "videoSim": r["simV"],
                    "runSeconds": round(ce - cs, 2),
                },
            })
        earlier.append({"number": ep_no, "grid": cur, "prior": False})
    return out


def _text_dedup(ctx: dict, voice: dict) -> list[dict]:
    all_cues = ctx.get("allCues") if ctx.get("allCues") is not None else (ctx.get("cues") or [])
    by_ep: dict[int, list[dict]] = {}
    for c in all_cues or []:
        by_ep.setdefault(int(c["episode"]), []).append(c)
    for k in by_ep:
        by_ep[k].sort(key=lambda c: float(c["start"]))
    ep_pos = {int(ep["number"]): int(ep.get("position") or 0)
              for ep in (ctx.get("allEpisodes") or ctx.get("episodes") or [])}
    out: list[dict] = []
    for ep in ctx["episodes"]:
        ep_no = int(ep["number"])
        vinfo = voice.get(ep_no) or {}
        if vinfo.get("source") != "subtitle":
            continue
        dur = float(ep.get("duration") or 0)
        my_pos = ep_pos.get(ep_no, 0)
        earlier_texts: dict[str, dict] = {}
        for other_no, rows in by_ep.items():
            if other_no == ep_no or ep_pos.get(other_no, 0) >= my_pos:
                continue
            for c in rows:
                norm = core._clean_line(c.get("text") or "").lower()
                if len(norm) >= 5:
                    earlier_texts.setdefault(norm, {"episode": other_no, "start": float(c["start"])})
        cues = by_ep.get(ep_no) or []
        if not cues:
            continue
        head_limit = min(30.0, max(12.0, dur * 0.3)) if dur else 30.0
        flagged = []
        for c in cues:
            text = str(c.get("text") or "")
            norm = core._clean_line(text).lower()
            st = float(c["start"])
            flag = None
            if len(norm) >= 5 and norm in earlier_texts:
                ref = earlier_texts[norm]
                flag = {"kind": "dup-text", "reason": f"重复台词（第 {ref['episode']} 集已出现）"}
            elif st <= head_limit and core.RECAP_RE.search(text):
                flag = {"kind": "recap-text", "reason": "前情回顾/预告提示词"}
            if flag:
                flagged.append({"cue": c, "flag": flag})
        clusters: list[list[dict]] = []
        cur: list[dict] = []
        for item in flagged:
            st = float(item["cue"]["start"])
            if cur and st - float(cur[-1]["cue"]["end"]) > 1.2:
                clusters.append(cur)
                cur = []
            cur.append(item)
        if cur:
            clusters.append(cur)
        for cl in clusters:
            cs = float(cl[0]["cue"]["start"])
            ce = float(cl[-1]["cue"]["end"])
            cdur = ce - cs
            kinds = {x["flag"]["kind"] for x in cl}
            dup_cnt = sum(1 for x in cl if x["flag"]["kind"] == "dup-text")
            if cdur < 1.2:
                continue
            if kinds == {"recap-text"} and len(cl) < 2 and cdur < 2.0:
                continue
            if dup_cnt == 0 and len(cl) < 2:
                continue
            if cdur < 1.5 and len(cl) < 2:
                continue
            cs = max(0.0, cs - 0.05)
            ce = (min(dur, ce + 0.05) if dur else ce + 0.05)
            if ce - cs < 1.3:
                continue
            text = " / ".join((x["cue"].get("text") or "").strip() for x in cl)[:90]
            reasons = []
            for x in cl:
                if x["flag"]["reason"] not in reasons:
                    reasons.append(x["flag"]["reason"])
            out.append({
                "kind": "dedup", "subkind": "text", "episode": ep_no,
                "start": round(cs, 3), "end": round(ce, 3), "duration": round(ce - cs, 3),
                "title": "重复台词/前情回顾", "line": text, "score": 1.0,
                "reason": "重复台词/前情回顾：" + "、".join(reasons) + f"（{len(cl)} 句，{ce - cs:.1f}s）",
                "evidence": {
                    "type": "subtitle-text", "lines": len(cl), "text": text,
                    "reasons": reasons[:6],
                },
            })
    return out


def _merge_dedup(raw: list[dict]) -> list[dict]:
    items = sorted(raw, key=lambda c: (int(c["episode"]), float(c["start"]), float(c["end"])))
    merged: list[dict] = []
    for c in items:
        if merged:
            m = merged[-1]
            if int(m["episode"]) == int(c["episode"]):
                gap_limit = 2.0 if m.get("subkind") == "head" else 0.5
                if float(c["start"]) <= float(m["end"]) + gap_limit:
                    m["end"] = round(max(float(m["end"]), float(c["end"])), 3)
                    m["duration"] = round(float(m["end"]) - float(m["start"]), 3)
                    if (c.get("score") or 0) > (m.get("score") or 0):
                        m["score"] = c.get("score")
                    # 合并时保留覆盖更长/相似度更高的匹配证据，避免理由里只显示短偏移匹配
                    def _ev_rank(ev):
                        ev = ev or {}
                        return (float(ev.get("runSeconds") or 0), float(ev.get("score") or 0))
                    if _ev_rank(c.get("evidence")) > _ev_rank(m.get("evidence")):
                        if c.get("evidence") is not None:
                            m["evidence"] = c["evidence"]
                        if c.get("score") is not None:
                            m["score"] = c["score"]
                        if c.get("reason"):
                            m["reason"] = c["reason"]
                    if m.get("subkind") not in ("head",) and c.get("subkind") in ("head", "tail"):
                        m["subkind"] = c["subkind"]
                        m["title"] = c["title"]
                    if m.get("subkind") == "head":
                        m["title"] = "上集回顾/重复片头"
                    evs = m.setdefault("evidenceList", [m.get("evidence") or {}])
                    evs.append(c.get("evidence") or {})
                    if c.get("line") and not m.get("line"):
                        m["line"] = c["line"]
                    if c.get("reason"):
                        reasons = m.setdefault("reasonList", [m.get("reason") or ""])
                        if c["reason"] not in reasons:
                            reasons.append(c["reason"])
                    continue
        merged.append(dict(c))
    return merged


# ── 无新信息等候检测 ──────────────────────────────────────────────────────────


def _protected_by_ep(ctx: dict, config: dict) -> dict[int, list[tuple[float, float]]]:
    by_ep = ctx.get("byNumber") or {}
    out: dict[int, list[tuple[float, float]]] = {}
    gap_cfg = config.get("gap") if isinstance(config.get("gap"), dict) else {}
    raw = config.get("protectedRanges") or gap_cfg.get("protected") or []
    for item in raw:
        if not isinstance(item, dict):
            continue
        try:
            ep_no = int(item.get("episode") or 1)
            s = float(item.get("start") if item.get("start") is not None else 0.0)
            e = float(item.get("end") if item.get("end") is not None else 0.0)
        except Exception:  # noqa: BLE001
            continue
        if e < s:
            s, e = e, s
        ep = by_ep.get(ep_no)
        if ep and ep.get("duration"):
            dur = float(ep["duration"])
            s = max(0.0, min(dur, s))
            e = max(0.0, min(dur, e))
        if e - s > 0.02:
            out.setdefault(ep_no, []).append((s, e))
    return out


def _important_by_ep(ctx: dict, candidates: list[dict]) -> dict[int, list[tuple[float, float]]]:
    out: dict[int, list[tuple[float, float]]] = {}
    by_ep = ctx.get("byNumber") or {}
    for b in ctx.get("beats") or []:
        try:
            imp = int(b.get("importance") or 0)
            ep_no = int(b.get("episode") or 0)
            s = float(b.get("localStart") or 0)
            e = float(b.get("localEnd") or 0)
        except Exception:  # noqa: BLE001
            continue
        if imp >= 4 and ep_no in by_ep and e > s + 0.02:
            out.setdefault(ep_no, []).append((s, e))
    has_beats = bool(ctx.get("hasBeats"))
    for c in candidates or []:
        try:
            # 只有真实分场拍或关键链命中才作为不可删的重要拍；
            # 无分场时由字幕临时生成的候选组不阻止重复台词/等候片段去重。
            if not has_beats and not c.get("chainSteps"):
                continue
            is_key = bool(c.get("chainSteps")) or int(c.get("importance") or 0) >= 4
            ep_no = int(c.get("episode") or 0)
            s = float(c.get("localStart") or 0)
            e = float(c.get("localEnd") or 0)
        except Exception:  # noqa: BLE001
            continue
        if is_key and ep_no in by_ep and e > s + 0.02:
            out.setdefault(ep_no, []).append((s, e))
    return out


def _wait_candidates(ctx: dict, profiles: dict, voice: dict, important_by_ep: dict,
                     protected_by_ep: dict) -> tuple[list[dict], list[dict]]:
    out: list[dict] = []
    keeps: list[dict] = []
    try:
        import numpy as np
    except Exception:  # noqa: BLE001
        np = None
    for ep in ctx["episodes"]:
        ep_no = int(ep["number"])
        prof = profiles.get(ep_no) or {}
        audio = prof.get("audio") or {}
        video = prof.get("video") or {}
        db = audio.get("frameDb") or []
        diffs = video.get("diffs") or []
        if not audio.get("ok") or len(db) < 20:
            continue
        if not video.get("ok") or not video.get("frames8") or not diffs:
            continue
        vinfo = voice.get(ep_no) or {}
        src = vinfo.get("source")
        if src not in ("subtitle", "vad", "asr"):
            continue
        speech_bounds = [(float(s), float(e)) for s, e in (vinfo.get("speech") or [])]
        if len(speech_bounds) < WAIT_MIN_SPEECH_SEGMENTS:
            continue  # 纯动作/无对白素材不按等候剪
        dur = float(ep.get("duration") or prof.get("duration") or 0)
        if dur <= 0:
            continue
        acts: list[tuple[float, float]] = []
        for s, e in speech_bounds:
            acts.append((max(0.0, s), min(dur, e)))
        for s, e in vinfo.get("vadSfx") or []:
            acts.append((max(0.0, float(s) - EVENT_GUARD), min(dur, float(e) + EVENT_GUARD)))
        for ev in vinfo.get("events") or []:
            es = _f(ev.get("start"))
            ee = _f(ev.get("end"))
            if ee > es:
                acts.append((max(0.0, es - EVENT_GUARD), min(dur, ee + EVENT_GUARD)))
        for s, e in protected_by_ep.get(ep_no, []):
            acts.append((s, e))
        for s, e in important_by_ep.get(ep_no, []):
            acts.append((s, e))
        merged = _merge_intervals([(s, e) for s, e in acts if e > s + 0.02], gap=0.05)
        db_arr = np.asarray(db, dtype=np.float32) if np is not None else None
        sl = audio.get("speechLevelDb")
        if sl is None:
            sl = float(np.percentile(db_arr, 95)) if db_arr is not None else -30.0
        sl = max(float(sl), -55.0)  # 数字静音（无任何声音基准）时按 -55dB 地板判断
        for idx in range(len(merged) - 1):
            g0 = merged[idx][1]
            g1 = merged[idx + 1][0]
            gl = g1 - g0
            if gl < WAIT_MIN_GAP:
                continue
            cs = g0 + WAIT_PAD
            ce = g1 - WAIT_PAD
            cl = ce - cs
            if cl < WAIT_MIN_CUT:
                continue
            i0 = max(0, int(round(cs / 0.01)))
            i1 = min(len(db), int(round(ce / 0.01)))
            if i1 - i0 < 20:
                continue
            if db_arr is not None:
                seg = db_arr[i0:i1]
                peak = float(seg.max())
                p90 = float(np.percentile(seg, 90))
                med = float(np.median(seg))
                sd = float(seg.std())
                maxjump = float(np.max(np.diff(seg))) if seg.size > 1 else 0.0
            else:
                seg = db[i0:i1]
                sseg = sorted(seg)
                peak = float(max(seg))
                p90 = float(sseg[int(len(sseg) * 0.9)])
                med = float(sseg[len(sseg) // 2])
                mean = sum(seg) / len(seg)
                sd = (sum((x - mean) ** 2 for x in seg) / len(seg)) ** 0.5
                maxjump = max((seg[k] - seg[k - 1] for k in range(1, len(seg))), default=0.0)
            f0 = max(0, int(cs * 2))
            f1 = min(len(diffs), int(ce * 2) + 1)
            md = diffs[f0:f1] if f1 > f0 else []
            if not md:
                continue
            mmean = float(sum(md) / len(md))
            mmax = float(max(md))
            ev_near = sum(
                1 for ev in (vinfo.get("events") or [])
                if _overlap_len(cs, ce, _f(ev.get("start")) - EVENT_GUARD, _f(ev.get("end")) + EVENT_GUARD) > 0.02
            )
            evidence = {
                "source": src, "peakDb": round(peak, 1), "p90Db": round(p90, 1),
                "medianDb": round(med, 1), "stdDb": round(sd, 1),
                "speechLevelDb": round(sl, 2), "motionMean": round(mmean, 4),
                "motionMax": round(mmax, 4), "waitGapSeconds": round(gl, 2),
                "waitCutSeconds": round(cl, 2),
            }
            fails = []
            if ev_near:
                fails.append("间隙内含音效/突发声音")
            if peak > sl - 8.0:
                fails.append(f"剪段峰值 {peak:.1f} dB 接近人声 {sl:.1f} dB")
            elif p90 > sl - 11.0:
                fails.append(f"剪段高分位 {p90:.1f} dB 仅比人声低 {sl - p90:.1f} dB")
            elif sd > 3.5:
                fails.append(f"响度起伏 {sd:.1f} dB")
            elif maxjump >= 6.0:
                fails.append(f"含瞬态（+{maxjump:.1f} dB）")
            if mmean > 0.05 or mmax > 0.12:
                fails.append(f"画面运动均值 {mmean:.3f} / 峰值 {mmax:.3f}")
            if fails:
                keeps.append({
                    "id": f"wait-e{ep_no}-{cs:.2f}-{ce:.2f}", "episode": ep_no,
                    "kind": "wait", "decision": "keep", "start": round(cs, 3),
                    "end": round(ce, 3), "duration": round(cl, 3), "title": "无新信息等候",
                    "reason": "长间隙不满足无新信息等候条件：" + "、".join(fails) + "（保留）",
                    "evidence": evidence,
                })
                continue
            out.append({
                "kind": "wait", "subkind": "wait", "episode": ep_no,
                "start": round(cs, 3), "end": round(ce, 3), "duration": round(cl, 3),
                "title": "无新信息等候", "score": 0.0,
                "reason": (f"无新信息等候：{gl:.1f}s 内无对白/音效，画面基本静止"
                           f"（运动均值 {mmean:.3f}），前后各留 {WAIT_PAD:.1f}s"),
                "evidence": evidence,
            })
    return out, keeps


def _finalize_story_cuts(dedup_list: list[dict], wait_list: list[dict], wait_keeps: list[dict],
                         ctx: dict, restored: set, important_by_ep: dict, protected_by_ep: dict):
    accepted: list[dict] = []
    decisions: list[dict] = list(wait_keeps or [])
    pos_by_ep = {int(ep["number"]): int(ep.get("position") or 0) for ep in ctx["episodes"]}
    dur_by_ep = {int(ep["number"]): float(ep.get("duration") or 0) for ep in ctx["episodes"]}
    idx_counter = {"n": 0}

    def next_idx():
        idx_counter["n"] += 1
        return idx_counter["n"]

    def process(c: dict, is_wait: bool):
        ep_no = int(c["episode"])
        dur = dur_by_ep.get(ep_no, 0.0)
        cs = max(0.0, float(c["start"]))
        ce = min(dur, float(c["end"])) if dur else float(c["end"])
        if ce - cs < 1.0:
            return
        cs = round(cs, 2)
        ce = round(ce, 3 if c.get("subkind") == "package" else 2)
        prefix = "wait" if is_wait else "dedup"
        cid = c.get("id") or f"{prefix}-e{ep_no}-{cs:.2f}-{ce:.2f}"
        title = c.get("title") or ("无新信息等候" if is_wait else "重复片段")
        base = {
            "id": cid, "episode": ep_no, "kind": "wait" if is_wait else "dedup",
            "subkind": c.get("subkind") or ("wait" if is_wait else "dup"),
            "start": cs, "end": ce, "duration": round(ce - cs, 3), "title": title,
        }
        reason_text = c.get("reason") or title

        def keep(reason):
            decisions.append({**base, "decision": "keep", "reason": reason,
                              "evidence": c.get("evidence") or {}})

        if cid in restored:
            keep("用户恢复（保留该段原声）")
            return
        if any(_overlap_len(cs, ce, ps, pe) > 0.03 for ps, pe in protected_by_ep.get(ep_no, [])):
            keep("命中用户保护段（保留原声，不删）")
            return
        if any(_overlap_len(cs, ce, bs, be) > 0.1 for bs, be in important_by_ep.get(ep_no, [])):
            keep("包含关键剧情拍/关键链（重要度≥4，保留）")
            return
        if any(_overlap_len(cs, ce, a["start"], a["end"]) > 0.08 for a in accepted if a["episode"] == ep_no):
            keep("与已删除片段重叠（合并保留规则）")
            return
        rec = {
            **base, "reason": reason_text, "evidence": c.get("evidence") or {},
            "order": (pos_by_ep.get(ep_no, 0), cs, next_idx()),
        }
        if c.get("line"):
            rec["line"] = c["line"]
        if c.get("score") is not None:
            rec["score"] = c.get("score")
        accepted.append(rec)
        decisions.append({**base, "decision": "cut", "reason": reason_text,
                          "evidence": rec["evidence"]})

    for c in dedup_list or []:
        process(c, is_wait=False)
    for c in wait_list or []:
        process(c, is_wait=True)
    accepted.sort(key=lambda x: (x.get("order", (0, 0, 0))[0], x["start"], x["order"][2]))
    for i, item in enumerate(accepted):
        item.pop("order", None)
        item["index"] = i + 1
    decisions.sort(key=lambda d: (pos_by_ep.get(int(d.get("episode") or 0), 0),
                                  _f(d.get("start")), 0 if d.get("decision") == "keep" else 1))
    return accepted, decisions


def _removed_from_story_cuts(accepted: list[dict]) -> list[dict]:
    rows = []
    for c in accepted:
        ev = c.get("evidence") or {}
        what = c.get("title") or "重复/等候片段"
        if c.get("kind") == "wait":
            what = "无新信息等候（画面静止/无对白音效）"
        elif ev.get("type") == "fingerprint":
            what = f"与第 {ev.get('matchedEpisode')} 集 {ev.get('matchedStart')}–{ev.get('matchedEnd')}s 重复"
        elif ev.get("type") == "fingerprint-intra":
            what = f"与本集 {ev.get('matchedStart')}–{ev.get('matchedEnd')}s 重复"
        elif ev.get("type") == "subtitle-text":
            what = "重复台词/前情回顾：" + str(ev.get("text") or "")[:40]
        rows.append({
            "id": c["id"], "episode": c["episode"], "start": c["start"], "end": c["end"],
            "duration": c["duration"], "title": c["title"], "what": what,
            "line": c.get("line") or "", "importance": 1, "reason": c.get("reason") or "",
            "hardExcluded": True, "kind": c.get("kind"),
        })
    return rows


def _chain_report(chain_cfg, candidates: list[dict]) -> list[dict]:
    report = []
    for item in chain_cfg or []:
        matched = [c for c in candidates if item["step"] in (c.get("chainSteps") or [])]
        best = sorted(matched, key=lambda c: (c.get("fake", False), -(c.get("score") or 0)))[0] if matched else None
        report.append({
            "step": item["step"], "found": bool(best),
            "beatId": best["id"] if best else "",
            "title": (best.get("title") or best.get("what") or "") if best else "",
            "episode": best.get("episode") if best else None,
            "localStart": best.get("localStart") if best else None,
            "fake": bool(best.get("fake")) if best else False,
        })
    return report


def _chain_line(report: list[dict]) -> str:
    return "；".join(f"{x['step']}: {'✓' if x['found'] else '未找到'}" for x in report) or "自定义预设未指定关键链"


def _full_clips(ctx: dict, reason: str) -> list[dict]:
    clips = []
    for i, ep in enumerate(ctx["episodes"], 1):
        dur = float(ep.get("duration") or 0)
        if dur <= 0:
            continue
        clips.append({
            "id": f"clip{i:02d}", "episode": ep["number"], "file": ep["file"],
            "sourceStart": 0.0, "sourceEnd": round(dur, 3), "duration": round(dur, 3),
            "reason": reason, "titles": [], "beatIds": [], "roles": [], "importance": 3,
            "isKey": False, "beats": [],
        })
    return clips


def _build_auto_clips(ctx: dict, accepted: list[dict]) -> list[dict]:
    cuts_by_ep: dict[int, list[tuple[float, float]]] = {}
    for c in accepted:
        cuts_by_ep.setdefault(int(c["episode"]), []).append((float(c["start"]), float(c["end"])))
    clips: list[dict] = []
    for ep in ctx["episodes"]:
        dur = float(ep.get("duration") or 0)
        if dur <= 0:
            continue
        ep_no = int(ep["number"])
        intervals = sorted(cuts_by_ep.get(ep_no, []))
        pieces = core._subtract_intervals((0.0, dur), intervals) if intervals else [(0.0, dur)]
        has_cut = bool(intervals)
        for s, e in pieces:
            if e - s < 0.05:
                continue
            clips.append({
                "id": f"clip{len(clips) + 1:02d}", "episode": ep_no, "file": ep["file"],
                "sourceStart": round(s, 3), "sourceEnd": round(e, 3), "duration": round(e - s, 3),
                "reason": "自动时长：按原顺序保留剧情" + ("（已去除重复/无新信息等候片段）" if has_cut else ""),
                "titles": [], "beatIds": [], "roles": [], "importance": 3,
                "isKey": False, "beats": [],
            })
    return clips


def _expand_pushin(clips: list[dict], ctx: dict, candidates: list[dict]) -> list[dict]:
    out = []
    for clip in clips:
        keys = [c for c in candidates if c["episode"] == clip["episode"] and
                (c.get("chainSteps") or int(c.get("importance") or 0) >= 4)]
        bounds = sorted({clip["sourceStart"], clip["sourceEnd"]} |
                        {t for c in keys for t in (float(c["localStart"]), float(c["localEnd"]))
                         if clip["sourceStart"] < t < clip["sourceEnd"]})
        if len(bounds) == 2:
            out.append(clip)
            continue
        for a, b in zip(bounds, bounds[1:]):
            if b - a < 0.05:
                continue
            key = any(float(c["localStart"]) <= a < float(c["localEnd"]) for c in keys)
            out.append(dict(clip, sourceStart=round(a, 3), sourceEnd=round(b, 3),
                            duration=round(b - a, 3), isKey=key))
    for i, c in enumerate(out, 1):
        c["id"] = f"clip{i:02d}"
    return out


def _distribution_of(clips: list[dict]) -> dict:
    return {"开头": 0, "中段": 0, "结尾": 0}


def auto_story_plan(ctx: dict, config: dict, preset: dict, candidates: list[dict],
                    chain_cfg: list[dict], warnings: list[str], restored: set,
                    invalid: list[dict]) -> dict:
    keep_original = bool(config.get("keepOriginal"))
    chain_report = _chain_report(chain_cfg, candidates)
    warnings = list(warnings or [])
    if keep_original:
        clips = _full_clips(ctx, "自动时长（继续保留原片）：仅合并/变速/调色，内容删减 0 秒")
        return {
            "clips": clips, "removed": [], "storyCuts": [], "storyDecisions": [],
            "chain": chain_report, "warnings": warnings,
            "basis": {
                "story": "自动时长（继续保留原片）：不按剧情删减、不剪间隙，仅合并/变速/调色，内容删减 0 秒",
                "chain": _chain_line(chain_report),
                "order": "按剧情时间顺序输出",
            },
            "distribution": _distribution_of(clips), "invalidBeats": invalid,
        }
    voice = ctx.get("voice") or {}
    profiles = ctx.get("profiles") or {}
    protected_by_ep = _protected_by_ep(ctx, config)
    important_by_ep = _important_by_ep(ctx, candidates)
    if config.get("paceMode") == "rough":
        import recut_rough
        raw = recut_rough.candidates(ctx, config, protected_by_ep, important_by_ep)
        accepted, decisions = _finalize_story_cuts(
            raw, [], [], ctx, restored, important_by_ep, protected_by_ep)
        clips = _build_auto_clips(ctx, accepted)
        return {
            "clips": clips, "removed": _removed_from_story_cuts(accepted),
            "storyCuts": accepted, "storyDecisions": decisions,
            "chain": chain_report, "warnings": warnings,
            "basis": {"story": "短剧粗剪 · 逐集核对片尾与下集开头，保留整句和连续动作",
                      "order": "按分集顺序，组内接缝核验，不单凭字幕去重"},
            "distribution": _distribution_of(clips), "invalidBeats": invalid,
        }
    prior = _load_prior_profiles(ctx)
    dedup_raw: list[dict] = []
    try:
        dedup_raw.extend(_fingerprint_dedup(ctx, profiles, prior))
    except Exception as error:  # noqa: BLE001
        warnings.append(f"画面/声纹重复检测失败（{type(error).__name__}），已跳过指纹重复检测（保守不删）。")
    try:
        dedup_raw.extend(_text_dedup(ctx, voice))
    except Exception as error:  # noqa: BLE001
        warnings.append(f"字幕重复/前情回顾检测失败（{type(error).__name__}），已跳过文本去重（保守不删）。")
    dedup_merged = _merge_dedup(dedup_raw)
    wait_raw, wait_keeps = _wait_candidates(ctx, profiles, voice, important_by_ep, protected_by_ep)
    accepted, story_decisions = _finalize_story_cuts(
        dedup_merged, wait_raw, wait_keeps, ctx, restored, important_by_ep, protected_by_ep)
    clips = _build_auto_clips(ctx, accepted)
    if config.get("effects", {}).get("pushIn") and ctx.get("hasBeats"):
        clips = _expand_pushin(clips, ctx, candidates)
    removed = _removed_from_story_cuts(accepted)
    dedup_secs = round(sum(c["duration"] for c in accepted if c.get("kind") == "dedup"), 3)
    wait_secs = round(sum(c["duration"] for c in accepted if c.get("kind") == "wait"), 3)
    if accepted:
        parts = []
        if dedup_secs > 0:
            parts.append(f"去除重复画面/台词/回顾 {dedup_secs:.2f}s（{sum(1 for c in accepted if c.get('kind') == 'dedup')} 处）")
        if wait_secs > 0:
            parts.append(f"去除无新信息等候 {wait_secs:.2f}s（{sum(1 for c in accepted if c.get('kind') == 'wait')} 处）")
        story_basis = ("自动时长：按原顺序保留完整剧情，不按秒数截断或补齐；已" + "、".join(parts))
    else:
        story_basis = ("自动时长：按原顺序保留完整剧情；未发现可安全删除的重复画面/台词/回顾或无新信息等候片段"
                       "（不按秒数截断或补齐）")
    if prior:
        story_basis += f"（已对比前序缓存 {len(prior)} 集）"
    return {
        "clips": clips, "removed": removed, "storyCuts": accepted, "storyDecisions": story_decisions,
        "chain": chain_report, "warnings": warnings,
        "basis": {
            "story": story_basis,
            "chain": _chain_line(chain_report),
            "order": "按剧情时间顺序输出；重复片段只保留首次出现；无新信息等候前后各留 0.5s",
        },
        "distribution": _distribution_of(clips), "invalidBeats": invalid,
    }


# ── 间隙压缩（本地人声边界 + 声学事件 + 画面运动） ──────────────────────────────


def compress_gaps_keep_original(ctx: dict, clips: list[dict], config: dict) -> dict:
    segments = []
    for ci, clip in enumerate(clips, 1):
        c_start = float(clip["sourceStart"])
        c_end = float(clip["sourceEnd"])
        segments.append({
            "clipId": clip.get("id") or f"clip{ci:02d}", "clipIndex": ci,
            "episode": clip["episode"], "file": clip["file"],
            "sourceStart": round(c_start, 3), "sourceEnd": round(c_end, 3),
            "duration": round(c_end - c_start, 3),
            "reason": clip.get("reason") or "选段",
            "isKey": bool(clip.get("isKey")), "beatIds": clip.get("beatIds") or [],
            "importance": clip.get("importance") or 3,
        })
    return {
        "clips": clips, "cuts": [], "segments": segments, "decisions": [], "warnings": [],
        "basis": "已选择继续保留原片：不剪任何内容（仅合并/变速/调色，内容删减 0 秒）",
        "gapEnabled": False,
    }


def _db_stats(db: list, t0: float, t1: float, edge_trim: float = 0.0, ignore_floor: float | None = None):
    try:
        import numpy as np
    except Exception:  # noqa: BLE001
        np = None
    if not db:
        return None
    i0 = max(0, int(round(t0 / 0.01)))
    i1 = min(len(db), int(round(t1 / 0.01)))
    if i1 - i0 < 8:
        return None
    if np is not None:
        arr = np.asarray(db[i0:i1], dtype=np.float32)
        orig_count = int(arr.size)
        if ignore_floor is not None:
            raw = arr
            arr = arr[arr > float(ignore_floor)]
            if arr.size == 0:
                # 整段都是数字静音/编码前导哨兵值：按极静音处理（可安全裁剪）
                return {"peak": -90.0, "p90": -90.0, "median": -90.0,
                        "std": 0.0, "maxjump": 0.0, "count": orig_count}
            if arr.size < 8:
                arr = np.maximum(raw, -90.0)
        core = arr
        if edge_trim > 0:
            k = int(round(edge_trim / 0.01))
            if arr.size > 2 * k + 2:
                core = arr[k: arr.size - k]
        return {
            "peak": float(arr.max()), "p90": float(np.percentile(arr, 90)),
            "median": float(np.median(arr)), "std": float(arr.std()),
            "maxjump": float(np.max(np.diff(core))) if core.size > 1 else 0.0,
            "count": int(arr.size),
        }
    seg = db[i0:i1]
    if ignore_floor is not None:
        orig_len = len(seg)
        raw_seg = seg
        seg = [v for v in seg if float(v) > float(ignore_floor)]
        if not seg:
            return {"peak": -90.0, "p90": -90.0, "median": -90.0,
                    "std": 0.0, "maxjump": 0.0, "count": orig_len}
        if len(seg) < 8:
            seg = [max(float(v), -90.0) for v in raw_seg]
    sseg = sorted(seg)
    mean = sum(seg) / len(seg)
    core = seg
    if edge_trim > 0:
        k = int(round(edge_trim / 0.01))
        if len(seg) > 2 * k + 2:
            core = seg[k: len(seg) - k]
    return {
        "peak": float(max(seg)), "p90": float(sseg[int(len(sseg) * 0.9)]),
        "median": float(sseg[len(sseg) // 2]),
        "std": (sum((x - mean) ** 2 for x in seg) / len(seg)) ** 0.5,
        "maxjump": max((core[k] - core[k - 1] for k in range(1, len(core))), default=0.0),
        "count": len(seg),
    }


def _motion_stats(diffs: list, t0: float, t1: float, exclude_centers=None, exclude_guard: float = 0.0):
    if not diffs:
        return None
    i0 = max(0, int(t0 * 2.0))
    i1 = min(len(diffs), int(t1 * 2.0) + 1)
    if i1 <= i0:
        return None
    centers = [float(c) for c in (exclude_centers or [])]
    seg = []
    for i in range(i0, i1):
        if centers and exclude_guard > 0:
            t = (i + 1) * 0.5
            if any(abs(t - c) <= exclude_guard for c in centers):
                continue
        seg.append(diffs[i])
    if not seg:
        return {"mean": 0.0, "max": 0.0, "count": 0}
    return {"mean": float(sum(seg) / len(seg)), "max": float(max(seg)), "count": len(seg)}


_RESTORED_ID_RE = re.compile(r"^(?:gap|edge-[a-z]+)-e(\d+)-(\d+(?:\.\d+)?)-(\d+(?:\.\d+)?)$")


def _restored_id_intervals(restored_ids) -> dict[int, list[tuple[float, float]]]:
    """从历史剪点 id（gap-e1-12.340-13.560 / edge-head-e1-...）解析用户已恢复区间。"""
    out: dict[int, list[tuple[float, float]]] = {}
    for rid in restored_ids or []:
        m = _RESTORED_ID_RE.match(str(rid))
        if not m:
            continue
        ep_no, s, e = int(m.group(1)), float(m.group(2)), float(m.group(3))
        if e > s + 0.01:
            out.setdefault(ep_no, []).append((s, e))
    return out


def _blocker_reason(prefix: str, detail: str = "") -> str:
    return f"{prefix}（{detail}）" if detail else prefix


def _significant_event_guards(events, db: list, speech_level: float,
                              min_rel_db: float = 6.0, guard: float = EVENT_GUARD) -> list[tuple[float, float]]:
    """片头/片尾收紧时只保护「关键音效」（达到人声基准 +6dB 的突发声或非对白音效段），
    避免把背景乐里的弱节拍当成必需音效而留下整段前奏/片尾。"""
    out: list[tuple[float, float]] = []
    for ev in events or []:
        if not isinstance(ev, dict):
            continue
        s, e = _f(ev.get("start")), _f(ev.get("end"))
        kind = str(ev.get("kind") or "")
        if "sfx" in kind:
            out.append((s - guard, e + guard))
            continue
        st = _db_stats(db, max(0.0, s - 0.03), e + 0.03, ignore_floor=-120.0)
        if st and st["peak"] >= speech_level + float(min_rel_db):
            out.append((s - guard, e + guard))
    return out


def compress_gaps_voice(ctx: dict, clips: list[dict], config: dict) -> dict:
    gap_cfg = config.get("gap") if isinstance(config.get("gap"), dict) else {}
    enabled = bool(config.get("gapCompress", gap_cfg.get("enabled", True)))
    pace_key = str(config.get("paceMode") or gap_cfg.get("paceMode") or "safe").strip().lower()
    pace_cfg = core.PACE_MODES.get(pace_key, core.PACE_MODES["safe"])
    gap_min = float(config.get("gapMin", gap_cfg.get("minGap", pace_cfg["gapMin"])) or pace_cfg["gapMin"])
    margin = float(config.get("gapMargin", gap_cfg.get("edgeMargin", pace_cfg["gapMargin"])) or pace_cfg["gapMargin"])
    min_cut = float(config.get("gapMinCut", gap_cfg.get("minCut", core.MIN_GAP_CUT)) or core.MIN_GAP_CUT)
    silence_db = float(config.get("gapSilenceDb", gap_cfg.get("silenceDb", core.SILENCE_DB)) or core.SILENCE_DB)
    allow_steady_bgm = bool(config.get("allowSteadyBgm", gap_cfg.get("allowSteadyBgm", pace_cfg["allowSteadyBgm"])))
    trim_edges = bool(config.get("trimEdges", gap_cfg.get("trimEdges", pace_cfg["trimEdges"])))
    edge_head_pad = float(config.get("edgeHeadPad", gap_cfg.get("edgeHeadPad", pace_cfg["edgeHeadPad"])) or pace_cfg["edgeHeadPad"])
    edge_tail_pad = float(config.get("edgeTailPad", gap_cfg.get("edgeTailPad", pace_cfg["edgeTailPad"])) or pace_cfg["edgeTailPad"])
    restored = set(str(x) for x in (config.get("restoredCuts") or gap_cfg.get("restoredCuts") or []))
    restored_id_by_ep = _restored_id_intervals(restored)
    # DUAN-42：balanced / viral 档位启用「子区间扣减」引擎（safe 保持原保守规则与兼容路径）
    subinterval_mode = pace_key in ("balanced", "viral")
    sub_min_cut = max(0.25, min_cut) if subinterval_mode else min_cut
    ev_split_min = 1.0  # 被瞬态/音效保护窗口切开的短空等不单独剪，避免贴着敲门/音效边缘剪出碎片
    warnings: list[str] = []
    decisions: list[dict] = []
    cuts: list[dict] = []
    segments: list[dict] = []
    basis_parts: list[str] = []
    blocked_by_sound = 0
    blocked_by_vad = 0
    blocked_by_twist = 0
    protected_vad_count = 0
    protected_event_count = 0
    cross_shot_cuts = 0
    steady_bgm_cuts = 0
    edge_trim_cuts = 0
    no_voice_eps: set[int] = set()
    no_cue_eps: set[int] = set()
    file_silence_failed: set[int] = set()
    legacy_used = False
    action_only_eps: set[int] = set()
    asr_used = 0
    asr_state = ctx.get("_asrReview")
    if not isinstance(asr_state, dict):
        asr_state = {"calls": 0, "max": int(config.get("asrReviewMax", 8) or 8), "available": None, "cachedHits": 0}
        ctx["_asrReview"] = asr_state

    def asr_available() -> bool:
        if asr_state.get("available") is None:
            mod = ctx.get("speechMod") or speech
            try:
                asr_state["available"] = bool(mod.asr_available(timeout=0.8))
            except Exception:  # noqa: BLE001
                asr_state["available"] = False
        return bool(asr_state.get("available"))

    by_ep = ctx["byNumber"]
    voice_by_ep = ctx.get("voice") or {}
    profiles = ctx.get("profiles") or {}
    cues_by_ep: dict[int, list[dict]] = {}
    for cue in ctx.get("cues") or []:
        cues_by_ep.setdefault(int(cue["episode"]), []).append(cue)
    for k in cues_by_ep:
        cues_by_ep[k].sort(key=lambda c: c["start"])
    protected_by_ep = _protected_by_ep(ctx, config)
    restored_by_ep: dict[int, list[tuple[float, float]]] = {}
    for dec in ctx.get("storyDecisions") or []:
        try:
            if dec.get("decision") == "keep" and "用户恢复" in str(dec.get("reason") or ""):
                restored_by_ep.setdefault(int(dec.get("episode") or 0), []).append(
                    (float(dec.get("start") or 0), float(dec.get("end") or 0)))
        except Exception:  # noqa: BLE001
            continue

    if not enabled:
        for ci, clip in enumerate(clips, 1):
            c_start = float(clip["sourceStart"])
            c_end = float(clip["sourceEnd"])
            segments.append({
                "clipId": clip.get("id") or f"clip{ci:02d}", "clipIndex": ci,
                "episode": clip["episode"], "file": clip["file"],
                "sourceStart": round(c_start, 3), "sourceEnd": round(c_end, 3),
                "duration": round(c_end - c_start, 3),
                "reason": clip.get("reason") or "选段",
                "isKey": bool(clip.get("isKey")), "beatIds": clip.get("beatIds") or [],
                "importance": clip.get("importance") or 3,
            })
        return {"clips": clips, "cuts": cuts, "segments": segments, "decisions": decisions,
                "warnings": warnings, "basis": "对白间隙压缩：已关闭（保留原速原声空隙）",
                "gapEnabled": False}

    for ci, clip in enumerate(clips, 1):
        clip_id = clip.get("id") or f"clip{ci:02d}"
        ep_no = int(clip["episode"])
        ep = by_ep.get(ep_no) or {}
        c_start = max(0.0, float(clip["sourceStart"]))
        c_end = float(clip["sourceEnd"])
        vinfo = voice_by_ep.get(ep_no) or {}
        src = vinfo.get("source") or ("none" if not cues_by_ep.get(ep_no) else "subtitle")
        prof = profiles.get(ep_no) or {}
        audio = prof.get("audio") or {}
        video = prof.get("video") or {}
        db = audio.get("frameDb") or []
        has_energy = bool(audio.get("ok")) and bool(db)
        ep_cues = [c for c in cues_by_ep.get(ep_no, []) if c["end"] > c_start + 0.02 and c["start"] < c_end - 0.02]
        shots = [b for b in ctx.get("shotsByEpisode", {}).get(ep_no, []) if c_start < b < c_end]

        def push_full(reason: str, decision_reason: str, evidence: dict | None = None):
            segments.append({
                "clipId": clip_id, "clipIndex": ci, "episode": ep_no, "file": clip["file"],
                "sourceStart": round(c_start, 3), "sourceEnd": round(c_end, 3),
                "duration": round(c_end - c_start, 3),
                "reason": clip.get("reason") or "选段",
                "isKey": bool(clip.get("isKey")), "beatIds": clip.get("beatIds") or [],
                "importance": clip.get("importance") or 3,
            })
            d = {"episode": ep_no, "gapStart": round(c_start, 3), "gapEnd": round(c_end, 3),
                 "decision": "keep", "reason": decision_reason, "clipId": clip_id,
                 "kind": "segment"}
            if evidence:
                d["evidence"] = evidence
            decisions.append(d)

        # ── 缺少分析数据（文件不存在/识别关闭/无能量帧）：沿用旧静音覆盖率规则 ──
        if not has_energy:
            legacy_used = True
            if not ep_cues:
                no_cue_eps.add(ep_no)
                if src == "none":
                    no_voice_eps.add(ep_no)
                push_full("full", "缺少本集对白字幕/人声边界，保守不剪（仅低音量不足以判断）")
                continue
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
            sil = core.detect_silence(clip["file"], c_start, c_end, silence_db)
            if not sil["ok"]:
                file_silence_failed.add(ep_no)
                warnings.append(f"第 {ep_no} 集音频静音检测失败，本段保守不剪对白间隙。")
            silence_intervals = sil.get("silences") or []
            clip_cuts: list[dict] = []
            for idx in range(len(merged_occ) - 1):
                a_end = merged_occ[idx][1]
                b_start = merged_occ[idx + 1][0]
                gap_start = max(c_start, a_end)
                gap_end = min(c_end, b_start)
                gap_len = gap_end - gap_start
                if gap_len < gap_min - 1e-6:
                    continue
                later = [c for c in ep_cues if c["start"] >= b_start - 0.12]
                next_cue = later[0] if later else None
                cut_start = gap_start + margin
                cut_end = gap_end - margin
                cand_id = f"gap-e{ep_no}-{cut_start:.3f}-{cut_end:.3f}"
                base_decision = {
                    "id": cand_id, "episode": ep_no, "gapStart": round(gap_start, 3),
                    "gapEnd": round(gap_end, 3), "gapDuration": round(gap_len, 3),
                    "cutStart": round(cut_start, 3), "cutEnd": round(cut_end, 3), "clipId": clip_id,
                }
                if cut_end - cut_start < min_cut:
                    decisions.append({**base_decision, "decision": "keep", "reason": "间隙较短，两侧留白后不足以成剪"})
                    continue
                if next_cue and core.TWIST_RE.search(next_cue.get("text") or ""):
                    decisions.append({**base_decision, "decision": "keep",
                                      "reason": "反转/关键台词前的停顿（保留节奏与悬念）"})
                    continue
                if any(_overlap_len(cut_start, cut_end, ps, pe) > 0.03 for ps, pe in protected_by_ep.get(ep_no, [])):
                    decisions.append({**base_decision, "decision": "keep", "reason": "用户保护段原声（未剪）"})
                    continue
                if any(cut_start + 0.05 < b < cut_end - 0.05 for b in shots):
                    decisions.append({**base_decision, "decision": "keep", "reason": "含镜头切换/动作变化（保留过场）"})
                    continue
                if sil.get("ok"):
                    cov = sum(_overlap_len(cut_start, cut_end, s, e) for s, e in silence_intervals)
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
                    "clipId": clip_id, "gapStart": round(gap_start, 3), "gapEnd": round(gap_end, 3),
                    "evidence": {"source": src, "mode": "silence-detect-legacy"},
                }
                cuts.append(cut)
                clip_cuts.append(cut)
                decisions.append({**base_decision, "decision": "cut", "reason": cut["reason"]})
            pieces = core._subtract_intervals((c_start, c_end), [(c["start"], c["end"]) for c in clip_cuts])
            for pi, (s, e) in enumerate(pieces, 1):
                segments.append({
                    "clipId": clip_id, "clipIndex": ci, "pieceIndex": pi, "episode": ep_no,
                    "file": clip["file"], "sourceStart": round(s, 3), "sourceEnd": round(e, 3),
                    "duration": round(e - s, 3), "reason": clip.get("reason") or "选段",
                    "isKey": bool(clip.get("isKey")), "beatIds": clip.get("beatIds") or [],
                    "importance": clip.get("importance") or 3,
                })
            continue

        # ── 本地人声边界分析路径 ──
        if src == "none":
            no_voice_eps.add(ep_no)
            push_full("full", "缺少本集对白字幕/人声边界，保守不剪（仅低音量不足以判断）")
            continue
        if src == "subtitle":
            boundary = [(max(c_start, float(c["start"])), min(c_end, float(c["end"]))) for c in ep_cues]
            boundary = [(s, e) for s, e in boundary if e > s + 0.02]
            if not boundary:
                push_full("full", "本段没有对白字幕边界（纯动作/过场片段），保守不剪")
                continue
        else:
            raw_speech = [(float(s), float(e)) for s, e in (vinfo.get("speech") or [])]
            boundary = [(max(c_start, s), min(c_end, e)) for s, e in raw_speech
                        if e > c_start + 0.02 and s < c_end - 0.02]
            boundary = [(s, e) for s, e in boundary if e > s + 0.02]
            if not boundary:
                action_only_eps.add(ep_no)
                push_full("full", "未检测到对白人声边界（纯动作/环境声片段），不剪")
                continue
        occ = list(boundary)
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
        vad_speech_all = [(float(s), float(e)) for s, e in (vinfo.get("vadSpeech") or [])]
        vad_sfx_all = [(float(s), float(e)) for s, e in (vinfo.get("vadSfx") or [])]
        events = vinfo.get("events") or []
        speech_level = audio.get("speechLevelDb")
        if speech_level is None:
            st = _db_stats(db, 0.0, float(prof.get("duration") or 0))
            speech_level = (st or {}).get("p90", -30.0)
        speech_level = max(float(speech_level), -55.0)  # 未检出人声（数字静音）时按 -55dB 地板判断
        noise_floor = float(audio.get("noiseFloorDb") if audio.get("noiseFloorDb") is not None else -60.0)
        video_ok = bool(video.get("ok")) and bool(video.get("frames8"))
        diffs = video.get("diffs") or []
        clip_cuts = []
        candidates: list[tuple[str, float, float, float, float, float, float, float, float]] = []
        if trim_edges and merged_occ:
            first_start = merged_occ[0][0]
            if first_start - c_start >= max(0.35, edge_head_pad + 0.15):
                candidates.append(("edge-head", c_start, first_start, 0.0, edge_head_pad, 0.35, max(min_cut, 0.15), c_start, first_start))
        for idx in range(len(merged_occ) - 1):
            a_end = merged_occ[idx][1]
            b_start = merged_occ[idx + 1][0]
            candidates.append(("gap", max(c_start, a_end), min(c_end, b_start), margin, margin, gap_min, min_cut, a_end, b_start))
        if trim_edges and merged_occ:
            last_end = merged_occ[-1][1]
            if c_end - last_end >= max(0.45, edge_tail_pad + 0.18):
                candidates.append(("edge-tail", last_end, c_end, edge_tail_pad, 0.0, 0.45, max(min_cut, 0.15), last_end, c_end))

        for kind, gap_start, gap_end, pad_l, pad_r, min_g, min_c, a_end, b_start in candidates:
            gap_len = gap_end - gap_start
            if gap_len < min_g - 1e-6:
                continue
            cut_start = gap_start + pad_l
            cut_end = gap_end - pad_r
            is_edge = kind in ("edge-head", "edge-tail")
            id_prefix = kind if is_edge else "gap"
            cand_id = f"{id_prefix}-e{ep_no}-{cut_start:.3f}-{cut_end:.3f}"
            base_decision = {
                "id": cand_id, "episode": ep_no, "kind": kind, "gapStart": round(gap_start, 3),
                "gapEnd": round(gap_end, 3), "gapDuration": round(gap_len, 3),
                "cutStart": round(cut_start, 3), "cutEnd": round(cut_end, 3), "clipId": clip_id,
            }
            if subinterval_mode:
                # ── DUAN-42：子区间扣减引擎（balanced / viral）──
                # 先扣除不可剪保护区间（用户保护/已恢复/有效 VAD 人声/事件与音效 ±0.35s），
                # 再对剩余纯空白 / 平稳背景乐空等子区间逐段做能量、运动与跨镜头判定。
                ev_base: dict = {"source": src, "boundary": "subtitle" if src == "subtitle" else "vad",
                                 "kind": kind, "subinterval": True}
                if src == "subtitle" and not is_edge:
                    prev_cands = [c for c in ep_cues if float(c["end"]) <= a_end + 0.12]
                    prev_cue = prev_cands[-1] if prev_cands else None
                    later = [c for c in ep_cues if float(c["start"]) >= b_start - 0.12]
                    next_cue = later[0] if later else None
                    if prev_cue is not None:
                        prev_text = str(prev_cue.get("text") or "").strip()
                        if prev_text and prev_text[-1] in CONTINUE_CHARS:
                            blocked_by_twist += 1
                            decisions.append({**base_decision, "decision": "keep",
                                              "evidence": {**ev_base, "intraSentence": prev_text[-18:]},
                                              "reason": "句内停顿（同一句台词未结束，保留换气与语气）"})
                            continue
                    if next_cue is not None and core.TWIST_RE.search(next_cue.get("text") or ""):
                        blocked_by_twist += 1
                        decisions.append({**base_decision, "decision": "keep",
                                          "evidence": {**ev_base, "twistText": str(next_cue.get("text") or "")[:24]},
                                          "reason": "反转/关键台词前的停顿（保留节奏与悬念）"})
                        continue
                if cand_id in restored:
                    decisions.append({**base_decision, "decision": "keep", "reason": "用户恢复（保留整段原声）"})
                    continue
                # 本地 ASR 语义复核（仅缺字幕集；预算上限与缓存规则沿用旧实现）
                if src != "subtitle" and not is_edge:
                    if asr_available() and asr_state["calls"] < int(asr_state.get("max") or 0):
                        mod = ctx.get("speechMod") or speech
                        w0 = max(c_start, gap_start - 2.0)
                        w1 = min(c_end, gap_end + 3.0)
                        if w1 - w0 >= 1.0:
                            try:
                                out = mod.transcribe_span(ep.get("file") or clip["file"], w0, w1)
                            except Exception as err:  # noqa: BLE001
                                out = {"ok": False, "error": type(err).__name__}
                            if isinstance(out, dict) and out.get("ok"):
                                if out.get("cached"):
                                    asr_state["cachedHits"] = int(asr_state.get("cachedHits") or 0) + 1
                                else:
                                    asr_state["calls"] = int(asr_state.get("calls") or 0) + 1
                                    asr_used += 1
                                segs = out.get("segments") or []
                                in_gap = [
                                    x for x in segs
                                    if _f(x.get("start")) >= gap_start - 0.1 and _f(x.get("end")) <= gap_end + 0.1
                                    and (_f(x.get("end")) - _f(x.get("start"))) >= 0.5
                                    and len(core._clean_line(x.get("text") or "")) >= 3
                                ]
                                before_segs = [x for x in segs if _f(x.get("end")) <= gap_start + 0.35
                                               and _f(x.get("start")) <= gap_start - 0.15]
                                before = "".join(str(x.get("text") or "") for x in before_segs[-1:]).strip() if before_segs else ""
                                after_segs = [x for x in segs if _f(x.get("end")) > gap_end + 0.35
                                              and _f(x.get("start")) >= gap_start - 0.6]
                                after = "".join(str(x.get("text") or "") for x in after_segs[:1]).strip() if after_segs else ""
                                blocked_reason = ""
                                if in_gap:
                                    blocked_reason = "间隙内检测到对白（本地 ASR 语义复核），保守不剪"
                                elif after and core.TWIST_RE.search(after):
                                    blocked_reason = "反转/关键台词前的停顿（本地 ASR 语义复核），保留节奏与悬念"
                                elif before and len(core._clean_line(before)) >= 2:
                                    tail = before.rstrip("。！？!?；;…”\"」』）) ")[-1:]
                                    if tail in tuple("，,、：:—-"):
                                        blocked_reason = "句内停顿（本地 ASR 语义复核：上一句未结束），保留换气与语气"
                                if blocked_reason:
                                    decisions.append({**base_decision, "decision": "keep",
                                                      "evidence": {**ev_base, "asr": str(out.get("text") or "")[:60]},
                                                      "reason": blocked_reason})
                                    continue
                # 1) 不可剪保护区间并集
                ep_prot = list(protected_by_ep.get(ep_no, []))
                ep_rest = list(restored_by_ep.get(ep_no, [])) + list(restored_id_by_ep.get(ep_no, []))
                vad_guards = speech.speech_guard_ranges(vad_speech_all)
                # 仅保护落在间隙内部的事件；紧贴对白边界的起音瞬态由两侧留白处理，避免吃光整段间隙
                inner_events = [ev for ev in events
                                if _f(ev.get("end")) > gap_start + 0.02 and _f(ev.get("start")) < gap_end - 0.02]
                if is_edge:
                    # 片头/片尾只保护关键音效（强瞬态 / vadSfx），弱背景乐节拍不阻挡收紧
                    sfx_ev_guards = (speech.event_guard_ranges([], vad_sfx_all, EVENT_GUARD)
                                     + _significant_event_guards(inner_events, db, speech_level))
                else:
                    sfx_ev_guards = speech.event_guard_ranges(inner_events, vad_sfx_all, EVENT_GUARD)
                raw_prot: list[tuple[float, float, str]] = []

                def _add_prot(a, b, k):
                    aa, bb = max(gap_start, float(a)), min(gap_end, float(b))
                    if bb > aa + 0.01:
                        raw_prot.append((aa, bb, k))

                for ps, pe in ep_prot:
                    _add_prot(ps, pe, "protected")
                for ps, pe in ep_rest:
                    _add_prot(ps, pe, "restored")
                for ps, pe in vad_guards:
                    _add_prot(ps, pe, "vad")
                for ps, pe in sfx_ev_guards:
                    _add_prot(ps, pe, "event")
                if any(_overlap_len(gap_start, gap_end, ps, pe) > 0.05 for ps, pe in vad_guards):
                    protected_vad_count += 1
                if any(_overlap_len(gap_start, gap_end, ps, pe) > 0.05 for ps, pe in sfx_ev_guards):
                    protected_event_count += 1
                for a, b, k in raw_prot:
                    if k == "restored":
                        decisions.append({**base_decision, "id": f"restored-e{ep_no}-{a:.3f}-{b:.3f}",
                                          "cutStart": round(a, 3), "cutEnd": round(b, 3),
                                          "decision": "keep", "reason": "用户已恢复该段（保留原声，不剪间隙）"})
                merged_prot = _merge_intervals([(a, b) for a, b, _ in raw_prot], gap=0.02)
                subs = core._subtract_intervals((gap_start, gap_end), merged_prot)
                if not subs:
                    decisions.append({**base_decision, "decision": "keep",
                                      "evidence": {**ev_base, "protectedKinds": sorted({k for _, _, k in raw_prot})},
                                      "reason": "整段均为有效人声/音效/保护范围（保留原声）"})
                    continue
                # 2) 逐子区间判定
                for sub_s, sub_e in subs:
                    cs = sub_s + pad_l
                    ce = sub_e - pad_r
                    sub_len = sub_e - sub_s
                    if ce - cs < sub_min_cut - 1e-6:
                        continue
                    sub_id = f"{id_prefix}-e{ep_no}-{cs:.3f}-{ce:.3f}"
                    sub_base = dict(base_decision, id=sub_id, cutStart=round(cs, 3), cutEnd=round(ce, 3))
                    if sub_id in restored:
                        decisions.append({**sub_base, "decision": "keep", "reason": "用户恢复（保留整段原声）"})
                        continue
                    if any(_overlap_len(cs, ce, ps, pe) > 0.03 for ps, pe in ep_prot):
                        decisions.append({**sub_base, "decision": "keep", "reason": "用户保护段原声（未剪）"})
                        continue
                    touches_event = any(
                        abs(sub_s - min(gap_end, ge2)) < 0.04 or abs(sub_e - max(gap_start, gs2)) < 0.04
                        for gs2, ge2 in sfx_ev_guards
                    )
                    if (not is_edge) and touches_event and sub_len < ev_split_min:
                        decisions.append({**sub_base, "decision": "keep",
                                          "evidence": {**ev_base, "eventSplit": True},
                                          "reason": "靠近敲击/瞬态音效的短空等（不足 1.0s），保守不剪"})
                        continue
                    shots_in_cut = [b for b in shots if cs + 0.05 < b < ce - 0.05]
                    evidence = {**ev_base}
                    if shots_in_cut:
                        evidence["crossShot"] = True
                        evidence["shots"] = [round(float(b), 2) for b in shots_in_cut[:8]]
                    if raw_prot:
                        evidence["protectedKinds"] = sorted({k for _, _, k in raw_prot})
                    st = _db_stats(db, cs, ce, edge_trim=(0.08 if is_edge else 0.03), ignore_floor=-120.0)
                    if not st:
                        decisions.append({**sub_base, "decision": "keep", "reason": "剪段音频能量数据不足，保守不剪"})
                        continue
                    peak, p90, med, sd, maxjump = st["peak"], st["p90"], st["median"], st["std"], st["maxjump"]
                    evidence.update({
                        "peakDb": round(peak, 1), "p90Db": round(p90, 1), "medianDb": round(med, 1),
                        "stdDb": round(sd, 1), "speechLevelDb": round(speech_level, 2),
                        "noiseFloorDb": round(noise_floor, 1), "maxJumpDb": round(maxjump, 1),
                    })
                    mo = (_motion_stats(diffs, cs, ce, exclude_centers=shots_in_cut,
                                        exclude_guard=float(getattr(speech, "SHOT_MOTION_GUARD", 0.30)))
                          if (video_ok and diffs) else None)
                    if mo:
                        evidence["motionMean"] = round(mo["mean"], 4)
                        evidence["motionMax"] = round(mo["max"], 4)
                        if shots_in_cut:
                            evidence["motionShotGuarded"] = True
                    else:
                        evidence["motion"] = "unavailable"
                    used_steady_bgm = False
                    strict_energy_ok = (peak <= speech_level - 6.0 and p90 <= speech_level - 9.0
                                        and sd <= 4.5 and maxjump < 9.0)
                    bgm_mm = float(pace_cfg.get("bgmMotionMeanMax", 0.11))
                    bgm_mx = float(pace_cfg.get("bgmMotionMaxMax", 0.30))
                    if is_edge:
                        edge_pk = float(pace_cfg.get("edgePeakRelMax", 8.0))
                        edge_p90 = float(pace_cfg.get("edgeP90Rel", 4.0))
                        edge_sd = float(pace_cfg.get("edgeSdMax", 8.0))
                        edge_jump = float(pace_cfg.get("edgeJumpMax", 15.0))
                        edge_mm = float(pace_cfg.get("edgeMotionMeanMax", 0.16))
                        edge_mx = float(pace_cfg.get("edgeMotionMaxMax", 0.40))
                        quiet = (peak <= speech_level - 6.0 and p90 <= speech_level - 9.0)
                        edge_ok = bool(mo) and (peak - speech_level) <= edge_pk and (p90 - speech_level) <= edge_p90 \
                            and maxjump < edge_jump and mo["mean"] <= edge_mm and mo["max"] <= edge_mx \
                            and ((sd <= edge_sd) or quiet)
                        if strict_energy_ok:
                            edge_pass = True
                        elif allow_steady_bgm and edge_ok:
                            edge_pass = True
                            used_steady_bgm = True
                            evidence["steadyBgm"] = True
                        else:
                            edge_pass = False
                            if not mo:
                                reason = "画面分析不可用，片头/片尾空等保守不剪"
                            elif (peak - speech_level) > edge_pk:
                                blocked_by_sound += 1
                                reason = (f"检测到非对白声音/背景音（片头片尾剪段峰值 {peak:.1f} dB，"
                                          f"人声基准 {speech_level:.1f} dB）：保护呼吸、敲门、剑鸣、音乐高潮等")
                            elif (p90 - speech_level) > edge_p90:
                                blocked_by_sound += 1
                                reason = (f"检测到持续背景音/音乐填充（片头片尾剪段高分位 {p90:.1f} dB），"
                                          "未达平稳空等条件，保守不剪")
                            elif maxjump >= edge_jump:
                                blocked_by_sound += 1
                                reason = f"剪段内含突发音效/瞬态（+{maxjump:.1f} dB），片头/片尾保守不剪"
                            elif sd > edge_sd and not quiet:
                                blocked_by_sound += 1
                                reason = f"剪段响度起伏较大（标准差 {sd:.1f} dB），可能含动作/音效，保守不剪"
                            else:
                                reason = (f"画面运动明显（片头片尾剪段运动均值 {mo['mean']:.3f} / 峰值 {mo['max']:.3f}），"
                                          "保留动作/表演")
                            decisions.append({**sub_base, "decision": "keep", "evidence": evidence, "reason": reason})
                            continue
                        if edge_pass and mo and not used_steady_bgm and (mo["mean"] > edge_mm or mo["max"] > edge_mx):
                            decisions.append({**sub_base, "decision": "keep", "evidence": evidence,
                                              "reason": (f"画面运动明显（片头片尾剪段运动均值 {mo['mean']:.3f} / "
                                                         f"峰值 {mo['max']:.3f}），保留动作/表演")})
                            continue
                        if edge_pass and not mo and not (peak <= speech_level - 12.0 and p90 <= speech_level - 15.0):
                            decisions.append({**sub_base, "decision": "keep", "evidence": evidence,
                                              "reason": "画面分析不可用，音频未达到更严格静默标准，保守不剪"})
                            continue
                    else:
                        bgm_sd = float(pace_cfg.get("bgmSdMax", 6.0))
                        bgm_jump = float(pace_cfg.get("bgmJumpMax", 11.0))
                        bgm_pm = float(pace_cfg.get("bgmPeakMedMax", 9.0))
                        bgm_p90_rel = float(pace_cfg.get("bgmP90Rel", 2.0))
                        bgm_pk_rel = float(pace_cfg.get("bgmPeakRelMax", 6.0))
                        if strict_energy_ok:
                            pass
                        else:
                            steady_ok = (
                                allow_steady_bgm and bool(mo)
                                and sd <= bgm_sd and maxjump < bgm_jump
                                and (peak - med) <= bgm_pm
                                and (p90 - speech_level) <= bgm_p90_rel
                                and (peak - speech_level) <= bgm_pk_rel
                                and mo["mean"] <= bgm_mm and mo["max"] <= bgm_mx
                            )
                            if steady_ok:
                                used_steady_bgm = True
                                evidence["steadyBgm"] = True
                            else:
                                if allow_steady_bgm and not mo:
                                    reason = "画面分析不可用，持续背景音段保守不剪"
                                elif (peak - speech_level) > bgm_pk_rel:
                                    blocked_by_sound += 1
                                    reason = (f"检测到非对白声音/背景音（剪段峰值 {peak:.1f} dB，"
                                              f"人声基准 {speech_level:.1f} dB）：保护呼吸、敲门、剑鸣、表情反应等")
                                elif (p90 - speech_level) > bgm_p90_rel:
                                    blocked_by_sound += 1
                                    reason = (f"检测到持续背景音/音乐填充（剪段高分位 {p90:.1f} dB，"
                                              f"仅比人声低 {speech_level - p90:.1f} dB），保守不剪")
                                elif sd > bgm_sd:
                                    blocked_by_sound += 1
                                    reason = f"剪段响度起伏较大（标准差 {sd:.1f} dB），可能含动作/音效，保守不剪"
                                elif maxjump >= bgm_jump:
                                    blocked_by_sound += 1
                                    reason = f"剪段内含突发音效/瞬态（+{maxjump:.1f} dB），保守不剪"
                                elif (peak - med) > bgm_pm:
                                    blocked_by_sound += 1
                                    reason = (f"检测到持续背景音/起伏（峰值差 {peak - med:.1f} dB），"
                                              "未达平稳背景乐安全条件，保守不剪")
                                elif mo and (mo["mean"] > bgm_mm or mo["max"] > bgm_mx):
                                    reason = (f"画面运动明显（剪段运动均值 {mo['mean']:.3f} / 峰值 {mo['max']:.3f}），"
                                              "保留动作/表演")
                                else:
                                    blocked_by_sound += 1
                                    reason = ("检测到持续背景音/起伏（未达平稳背景乐安全条件），保守不剪")
                                decisions.append({**sub_base, "decision": "keep", "evidence": evidence, "reason": reason})
                                continue
                        if mo:
                            if not used_steady_bgm and (mo["mean"] > bgm_mm or mo["max"] > bgm_mx):
                                decisions.append({**sub_base, "decision": "keep", "evidence": evidence,
                                                  "reason": (f"画面运动明显（剪段运动均值 {mo['mean']:.3f} / "
                                                             f"峰值 {mo['max']:.3f}），保留动作/表演")})
                                continue
                        else:
                            if not (peak <= speech_level - 12.0 and p90 <= speech_level - 15.0):
                                decisions.append({**sub_base, "decision": "keep", "evidence": evidence,
                                                  "reason": "画面分析不可用，音频未达到更严格静默标准，保守不剪"})
                                continue
                    # 3) 记录通过判定的子区间剪点
                    if used_steady_bgm:
                        steady_bgm_cuts += 1
                    if is_edge:
                        edge_trim_cuts += 1
                    if shots_in_cut:
                        cross_shot_cuts += 1
                    ev_text = (f"已扣除保护范围后裁剪空等；剪段峰值比人声低 {speech_level - peak:.1f} dB"
                               + (f"、平稳背景乐(波动 {sd:.1f} dB)" if used_steady_bgm else "")
                               + (f"、画面运动均值 {evidence.get('motionMean', 0):.3f}" if "motionMean" in evidence else "")
                               + (f"、跨镜头空等 {len(shots_in_cut)} 处（低运动）" if shots_in_cut else ""))
                    if kind == "edge-head":
                        reason = "收紧片头空白（裁掉无人声空等，首句前保留 %.2fs 直入冲突；%s）" % (edge_head_pad, ev_text)
                    elif kind == "edge-tail":
                        reason = "收紧片尾/跨集空白（裁掉无人声空等，末句后保留 %.2fs；%s）" % (edge_tail_pad, ev_text)
                    elif used_steady_bgm:
                        reason = "平稳背景乐空等子区间（两侧各留约 %.2fs；已扣除人声/音效/保护范围；%s）" % (margin, ev_text)
                    else:
                        reason = "普通对白间隙空等子区间（两侧各留约 %.2fs；已扣除人声/音效/保护范围；%s）" % (margin, ev_text)
                    cut = {
                        "id": sub_id, "kind": kind, "episode": ep_no,
                        "start": round(cs, 3), "end": round(ce, 3),
                        "duration": round(ce - cs, 3),
                        "reason": reason,
                        "clipId": clip_id, "gapStart": round(gap_start, 3), "gapEnd": round(gap_end, 3),
                        "evidence": evidence,
                    }
                    cuts.append(cut)
                    clip_cuts.append(cut)
                    decisions.append({**sub_base, "decision": "cut", "reason": cut["reason"], "evidence": evidence})
                continue

            if cut_end - cut_start < min_c:
                if not is_edge:
                    decisions.append({**base_decision, "decision": "keep", "reason": "间隙较短，两侧留白后不足以成剪"})
                continue
            if cand_id in restored:
                decisions.append({**base_decision, "decision": "keep", "reason": "用户恢复（保留整段原声）"})
                continue
            evidence: dict = {"source": src, "boundary": "subtitle" if src == "subtitle" else "vad", "kind": kind}
            prev_cue = None
            next_cue = None
            if src == "subtitle" and not is_edge:
                prev_cands = [c for c in ep_cues if float(c["end"]) <= a_end + 0.12]
                prev_cue = prev_cands[-1] if prev_cands else None
                later = [c for c in ep_cues if float(c["start"]) >= b_start - 0.12]
                next_cue = later[0] if later else None
                if prev_cue is not None:
                    prev_text = str(prev_cue.get("text") or "").strip()
                    if prev_text and prev_text[-1] in CONTINUE_CHARS:
                        blocked_by_twist += 1
                        evidence["intraSentence"] = prev_text[-18:]
                        decisions.append({**base_decision, "decision": "keep", "evidence": evidence,
                                          "reason": "句内停顿（同一句台词未结束，保留换气与语气）"})
                        continue
                if next_cue is not None and core.TWIST_RE.search(next_cue.get("text") or ""):
                    blocked_by_twist += 1
                    evidence["twistText"] = str(next_cue.get("text") or "")[:24]
                    decisions.append({**base_decision, "decision": "keep", "evidence": evidence,
                                      "reason": "反转/关键台词前的停顿（保留节奏与悬念）"})
                    continue
            if any(_overlap_len(cut_start, cut_end, ps, pe) > 0.03 for ps, pe in restored_by_ep.get(ep_no, [])):
                decisions.append({**base_decision, "decision": "keep", "reason": "用户已恢复该段（保留原声，不剪间隙）"})
                continue
            if any(_overlap_len(cut_start, cut_end, ps, pe) > 0.03 for ps, pe in protected_by_ep.get(ep_no, [])):
                decisions.append({**base_decision, "decision": "keep", "reason": "用户保护段原声（未剪）"})
                continue
            if any(cut_start + 0.05 < b < cut_end - 0.05 for b in shots):
                decisions.append({**base_decision, "decision": "keep", "reason": "含镜头切换/动作变化（保留过场）"})
                continue
            if src == "subtitle":
                if any(_overlap_len(cut_start, cut_end, s + 0.02, e - 0.02) > 0.05 for s, e in vad_speech_all):
                    blocked_by_vad += 1
                    decisions.append({**base_decision, "decision": "keep",
                                      "reason": "剪段内检测到未标注的人声（本地 VAD 与字幕边界不一致），保守保留"})
                    continue
            if any(_overlap_len(cut_start, cut_end, s, e) > 0.02 for s, e in vad_sfx_all):
                blocked_by_sound += 1
                decisions.append({**base_decision, "decision": "keep",
                                  "reason": "检测到非对白声音/敲门撞击等音效（保留关键声音与留白）"})
                continue
            if any(_overlap_len(cut_start, cut_end, _f(ev.get("start")) - EVENT_GUARD,
                                _f(ev.get("end")) + EVENT_GUARD) > 0.02 for ev in events):
                blocked_by_sound += 1
                decisions.append({**base_decision, "decision": "keep",
                                  "reason": "检测到非对白声音/突发音效（敲击、撞击、剑鸣等声学事件，保留关键声音与留白）"})
                continue
            st = _db_stats(db, cut_start, cut_end)
            if not st:
                decisions.append({**base_decision, "decision": "keep", "reason": "剪段音频能量数据不足，保守不剪"})
                continue
            peak, p90, med, sd, maxjump = st["peak"], st["p90"], st["median"], st["std"], st["maxjump"]
            evidence.update({
                "peakDb": round(peak, 1), "p90Db": round(p90, 1), "medianDb": round(med, 1),
                "stdDb": round(sd, 1), "speechLevelDb": round(speech_level, 2),
                "noiseFloorDb": round(noise_floor, 1), "maxJumpDb": round(maxjump, 1),
            })
            mo = _motion_stats(diffs, cut_start, cut_end) if (video_ok and diffs) else None
            if mo:
                evidence["motionMean"] = round(mo["mean"], 4)
                evidence["motionMax"] = round(mo["max"], 4)
            else:
                evidence["motion"] = "unavailable"

            used_steady_bgm = False
            strict_energy_ok = (peak <= speech_level - 6.0 and p90 <= speech_level - 9.0 and sd <= 4.5 and maxjump < 9.0)
            if not strict_energy_ok:
                steady_ok = (
                    allow_steady_bgm
                    and bool(mo)
                    and sd <= float(pace_cfg["bgmSdMax"])
                    and maxjump < float(pace_cfg["bgmJumpMax"])
                    and (peak - med) <= float(pace_cfg["bgmPeakMedMax"])
                    and p90 <= speech_level + float(pace_cfg["bgmP90Rel"])
                    and mo["mean"] <= float(pace_cfg["bgmMotionMeanMax"])
                    and mo["max"] <= float(pace_cfg["bgmMotionMaxMax"])
                )
                if steady_ok:
                    used_steady_bgm = True
                    evidence["steadyBgm"] = True
                else:
                    if peak > speech_level - 6.0:
                        blocked_by_sound += 1
                        decisions.append({**base_decision, "decision": "keep", "evidence": evidence,
                                          "reason": (f"检测到非对白声音/背景音（剪段峰值 {peak:.1f} dB，"
                                                     f"人声基准 {speech_level:.1f} dB）：保护呼吸、敲门、剑鸣、表情反应等")})
                        continue
                    if p90 > speech_level - 9.0:
                        blocked_by_sound += 1
                        decisions.append({**base_decision, "decision": "keep", "evidence": evidence,
                                          "reason": (f"检测到持续背景音/音乐填充（剪段高分位 {p90:.1f} dB，"
                                                     f"仅比人声低 {speech_level - p90:.1f} dB），保守不剪")})
                        continue
                    if sd > 4.5:
                        blocked_by_sound += 1
                        decisions.append({**base_decision, "decision": "keep", "evidence": evidence,
                                          "reason": f"剪段响度起伏较大（标准差 {sd:.1f} dB），可能含动作/音效，保守不剪"})
                        continue
                    if maxjump >= 9.0:
                        blocked_by_sound += 1
                        decisions.append({**base_decision, "decision": "keep", "evidence": evidence,
                                          "reason": f"剪段内含突发音效/瞬态（+{maxjump:.1f} dB），保守不剪"})
                        continue
                    if allow_steady_bgm and not mo:
                        decisions.append({**base_decision, "decision": "keep", "evidence": evidence,
                                          "reason": "画面分析不可用，持续背景音段保守不剪"})
                        continue
                    blocked_by_sound += 1
                    decisions.append({**base_decision, "decision": "keep", "evidence": evidence,
                                      "reason": (f"检测到持续背景音/起伏（波动 {sd:.1f} dB / 峰值差 {peak - med:.1f} dB），"
                                                 "未达平稳背景乐安全条件，保守不剪")})
                    continue

            if mo:
                if not used_steady_bgm and (mo["mean"] > 0.09 or mo["max"] > 0.22):
                    decisions.append({**base_decision, "decision": "keep", "evidence": evidence,
                                      "reason": (f"画面运动明显（剪段运动均值 {mo['mean']:.3f} / 峰值 {mo['max']:.3f}），"
                                                 "保留动作/表演")})
                    continue
            else:
                if not (peak <= speech_level - 12.0 and p90 <= speech_level - 15.0):
                    decisions.append({**base_decision, "decision": "keep", "evidence": evidence,
                                      "reason": "画面分析不可用，音频未达到更严格静默标准，保守不剪"})
                    continue

            # 本地 ASR 按需语义复核（仅缺字幕集；有预算上限，缓存命中不占预算）
            if src != "subtitle" and not is_edge:
                if asr_available() and asr_state["calls"] < int(asr_state.get("max") or 0):
                    mod = ctx.get("speechMod") or speech
                    w0 = max(c_start, gap_start - 2.0)
                    w1 = min(c_end, gap_end + 3.0)
                    if w1 - w0 >= 1.0:
                        try:
                            out = mod.transcribe_span(ep.get("file") or clip["file"], w0, w1)
                        except Exception as err:  # noqa: BLE001
                            out = {"ok": False, "error": type(err).__name__}
                        if isinstance(out, dict) and out.get("ok"):
                            if out.get("cached"):
                                asr_state["cachedHits"] = int(asr_state.get("cachedHits") or 0) + 1
                            else:
                                asr_state["calls"] = int(asr_state.get("calls") or 0) + 1
                                asr_used += 1
                            segs = out.get("segments") or []
                            in_gap = [
                                x for x in segs
                                if _f(x.get("start")) >= gap_start - 0.1 and _f(x.get("end")) <= gap_end + 0.1
                                and (_f(x.get("end")) - _f(x.get("start"))) >= 0.5
                                and len(core._clean_line(x.get("text") or "")) >= 3
                            ]
                            before_segs = [x for x in segs if _f(x.get("end")) <= gap_start + 0.35
                                           and _f(x.get("start")) <= gap_start - 0.15]
                            before = "".join(str(x.get("text") or "") for x in before_segs[-1:]).strip() if before_segs else ""
                            after_segs = [x for x in segs if _f(x.get("end")) > gap_end + 0.35
                                          and _f(x.get("start")) >= gap_start - 0.6]
                            after = "".join(str(x.get("text") or "") for x in after_segs[:1]).strip() if after_segs else ""
                            blocked_reason = ""
                            if in_gap:
                                blocked_reason = "间隙内检测到对白（本地 ASR 语义复核），保守不剪"
                            elif after and core.TWIST_RE.search(after):
                                blocked_reason = "反转/关键台词前的停顿（本地 ASR 语义复核），保留节奏与悬念"
                            elif before and len(core._clean_line(before)) >= 2:
                                tail = before.rstrip("。！？!?；;…”\"」』）) ")[-1:]
                                if tail in tuple("，,、：:—-"):
                                    blocked_reason = "句内停顿（本地 ASR 语义复核：上一句未结束），保留换气与语气"
                            if blocked_reason:
                                evidence["asr"] = str(out.get("text") or "")[:60]
                                decisions.append({**base_decision, "decision": "keep", "evidence": evidence,
                                                  "reason": blocked_reason})
                                continue
                            evidence["asr"] = "checked"
                        else:
                            evidence["asr"] = str(((out or {}).get("error") if isinstance(out, dict) else "") or "unavailable")[:80]
                else:
                    evidence["asr"] = "skipped" if not asr_available() else "budget-exhausted"

            if used_steady_bgm:
                steady_bgm_cuts += 1
            if is_edge:
                edge_trim_cuts += 1
            ev_text = (f"人声边界：{vinfo.get('label') or src}；剪段峰值比人声低 "
                       f"{speech_level - peak:.1f} dB" +
                       (f"、平稳背景乐(波动 {sd:.1f} dB)" if used_steady_bgm else "") +
                       (f"、画面运动均值 {evidence.get('motionMean', 0):.3f}" if "motionMean" in evidence else ""))
            if kind == "edge-head":
                reason = "收紧片头空白（首句前留 %.2fs 直入冲突；%s）" % (edge_head_pad, ev_text)
            elif kind == "edge-tail":
                reason = "收紧片尾/跨集空白（末句后留 %.2fs；%s）" % (edge_tail_pad, ev_text)
            elif used_steady_bgm:
                reason = "平稳背景乐空等中段（两侧各留约 %.2fs；无音效/突变/动作；%s）" % (margin, ev_text)
            else:
                reason = "普通对白间隙中段（两侧各留约 %.2fs；%s；句首句尾、重叠语音与关键音效受保护）" % (margin, ev_text)
            cut = {
                "id": cand_id, "kind": kind, "episode": ep_no,
                "start": round(cut_start, 3), "end": round(cut_end, 3),
                "duration": round(cut_end - cut_start, 3),
                "reason": reason,
                "clipId": clip_id, "gapStart": round(gap_start, 3), "gapEnd": round(gap_end, 3),
                "evidence": evidence,
            }
            cuts.append(cut)
            clip_cuts.append(cut)
            decisions.append({**base_decision, "decision": "cut", "reason": cut["reason"], "evidence": evidence})

        pieces = core._subtract_intervals((c_start, c_end), [(c["start"], c["end"]) for c in clip_cuts])
        for pi, (s, e) in enumerate(pieces, 1):
            segments.append({
                "clipId": clip_id, "clipIndex": ci, "pieceIndex": pi, "episode": ep_no,
                "file": clip["file"], "sourceStart": round(s, 3), "sourceEnd": round(e, 3),
                "duration": round(e - s, 3), "reason": clip.get("reason") or "选段",
                "isKey": bool(clip.get("isKey")), "beatIds": clip.get("beatIds") or [],
                "importance": clip.get("importance") or 3,
            })

    # ── 依据与回退提示 ──
    if no_voice_eps:
        basis_parts.append("缺少对白/人声边界的集未剪（保守回退）")
    if no_cue_eps and not no_voice_eps:
        basis_parts.append("缺少对白字幕的集/段未剪（保守回退，仅凭低音量不剪）")
    if action_only_eps:
        basis_parts.append("未检测到对白人声的纯动作/环境声片段未剪")
    if file_silence_failed:
        basis_parts.append("部分集音频静音检测失败，保守保留")
    if legacy_used:
        basis_parts.append("部分集使用旧静音覆盖率规则（缺少局部能量/画面档案）")
    if cuts:
        detail_parts = [f"节奏档位「{pace_cfg['label']}」，共剪 {len(cuts)} 处"]
        if steady_bgm_cuts:
            detail_parts.append(f"含平稳背景乐空等 {steady_bgm_cuts} 处")
        if edge_trim_cuts:
            detail_parts.append(f"收紧片头/片尾空白 {edge_trim_cuts} 处")
        if subinterval_mode and cross_shot_cuts:
            detail_parts.append(f"跨镜头低运动空等 {cross_shot_cuts} 处")
        basis_parts.append(
            f"以本地人声边界（字幕/本地 VAD）+ 局部能量峰值/瞬态/声学事件/画面运动筛候选（{'、'.join(detail_parts)}）"
        )
        if subinterval_mode:
            extra = []
            if protected_vad_count:
                extra.append(f"扣除未标注/有效 VAD 人声保护 {protected_vad_count} 处")
            if protected_event_count:
                extra.append(f"扣除音效/瞬态事件 ±{EVENT_GUARD:.2f}s 窗口 {protected_event_count} 处")
            if extra:
                basis_parts.append("子区间扣减：" + "、".join(extra))
    elif enabled and blocked_by_sound:
        warnings.append("检测到背景音乐/非对白声音填充对白间隙，无法确认是普通静音空隙；已保守保留全部间隙（仅低音量不足以自动剪）。")
        basis_parts.append("背景音/非对白声音干扰：保守回退，未自动剪任何对白间隙")
    elif enabled and not (no_voice_eps or no_cue_eps or action_only_eps):
        basis_parts.append("未找到同时满足「≥%.2fs 普通间隙 + 能量/瞬态/画面运动保护」的候选，未剪" % gap_min)
    if blocked_by_twist:
        basis_parts.append(f"反转/句内停顿保护 {blocked_by_twist} 处")
    if blocked_by_vad:
        basis_parts.append(f"字幕未覆盖但 VAD 检出的未标注人声保护 {blocked_by_vad} 处")
    elif subinterval_mode and protected_vad_count:
        basis_parts.append(f"字幕未覆盖但 VAD 检出的未标注人声保护 {protected_vad_count} 处（仅保护人声子区间，其余空等已裁剪）")
    if protected_by_ep:
        basis_parts.append("显式保护段原声保留")
    if asr_used or asr_state.get("cachedHits"):
        basis_parts.append(f"本地 ASR 候选窗口语义复核 {asr_used} 次（缓存命中 {int(asr_state.get('cachedHits') or 0)} 次）")
    if no_voice_eps:
        warnings.append(
            "缺少对白字幕/人声边界（第 " + "、".join(str(x) for x in sorted(no_voice_eps)) +
            " 集），无法定位对白间隙，已保守跳过自动压缩；可点「重试识别」或导入字幕后重试。"
        )
    return {"clips": clips, "cuts": cuts, "segments": segments, "decisions": decisions,
            "warnings": warnings, "basis": "；".join(p for p in basis_parts if p), "gapEnabled": True}


# ── 统计汇总 ──────────────────────────────────────────────────────────────────


_BLOCKER_PAREN_RE = re.compile(r"[（(].*$")


def _blocker_label(reason) -> str:
    text = str(reason or "").strip()
    if not text:
        return "其他"
    label = _BLOCKER_PAREN_RE.sub("", text).strip(" ：:，,。；;")
    return label or text


def blocker_breakdown(decisions: list[dict]) -> list[dict]:
    """把被保留/拦截的间隙按原因聚合排行：[{reason,count,seconds}]（按秒数降序）。"""
    agg: dict[str, dict] = {}
    for d in decisions or []:
        if not isinstance(d, dict) or d.get("decision") != "keep":
            continue
        label = _blocker_label(d.get("reason"))
        try:
            span = float(d.get("cutEnd") or 0) - float(d.get("cutStart") or 0)
        except Exception:  # noqa: BLE001
            span = 0.0
        if span <= 0:
            try:
                span = float(d.get("gapEnd") or 0) - float(d.get("gapStart") or 0)
            except Exception:  # noqa: BLE001
                span = 0.0
        item = agg.setdefault(label, {"reason": label, "count": 0, "seconds": 0.0})
        item["count"] += 1
        item["seconds"] += max(0.0, span)
    rows = [
        {"reason": v["reason"], "count": int(v["count"]), "seconds": round(v["seconds"], 1)}
        for v in agg.values()
    ]
    rows.sort(key=lambda x: (-x["seconds"], -x["count"], x["reason"]))
    return rows


def build_summary(config: dict, ctx: dict, clips: list[dict], story_cuts: list[dict],
                  gap_cuts: list[dict], segments_out: list[dict]) -> dict:
    original = round(sum(float(ep.get("duration") or 0) for ep in ctx.get("episodes") or []), 3)
    selected_source = round(sum(float(c.get("sourceEnd") or 0) - float(c.get("sourceStart") or 0) for c in clips or []), 3)
    auto = config.get("mode") == "story" and config.get("autoDuration") is True

    def cut_len(c):
        if c.get("duration") is not None:
            return float(c.get("duration") or 0)
        return max(0.0, float(c.get("end") or 0) - float(c.get("start") or 0))

    if auto:
        story_seconds = round(sum(cut_len(c) for c in story_cuts or []), 3)
    else:
        story_seconds = round(max(0.0, original - selected_source), 3)
    story_seconds = max(0.0, min(original, story_seconds))
    gap_seconds = round(sum(cut_len(c) for c in gap_cuts or []), 3)
    gap_seconds = max(0.0, min(gap_seconds, max(0.0, original - story_seconds)))
    content = round(story_seconds + gap_seconds, 3)
    retained_source = round(sum(float(s.get("sourceEnd") or 0) - float(s.get("sourceStart") or 0)
                                for s in segments_out or []), 3)
    estimated = round(sum(float(s.get("outputDuration") or 0) for s in segments_out or []), 3)
    speed = float(config.get("speed") or 1.0)
    speed_saved = round(max(0.0, retained_source - estimated), 3)
    zero = content <= 0.01
    if zero:
        label = "仅合并/变速/调色，内容删减 0 秒"
    else:
        word = "剧情去重" if auto else "选段未选"
        label = f"内容删减 {content:.1f} 秒（{word} {story_seconds:.1f} + 间隙压缩 {gap_seconds:.1f}）"
    recog = ctx.get("recognition") or {}
    voice_sources = [
        {"episode": x.get("episode"), "source": x.get("source"), "label": x.get("label"),
         "detail": x.get("detail")}
        for x in (recog.get("voiceSources") or [])
    ]
    if not voice_sources and auto:
        for ep in ctx.get("episodes") or []:
            has_cue = any(int(c.get("episode") or 0) == int(ep["number"]) for c in ctx.get("cues") or [])
            voice_sources.append({
                "episode": int(ep["number"]),
                "source": "subtitle" if has_cue else "none",
                "label": "外挂/复用字幕" if has_cue else "缺少对白字幕/人声识别",
                "detail": ctx.get("subtitleBasis") or "",
            })
    pacing = _build_pacing(config, ctx, original, retained_source, estimated, speed, gap_cuts, segments_out)
    cut_ratio = round(content / original * 100.0, 1) if original > 0 else 0.0
    blockers = blocker_breakdown(ctx.get("_gapDecisions") or [])
    return {
        "originalSeconds": original,
        "storyCutSeconds": story_seconds,
        "gapCutSeconds": gap_seconds,
        "contentCutSeconds": content,
        "cutRatioPercent": cut_ratio,
        "selectedSourceSeconds": selected_source,
        "retainedSourceSeconds": retained_source,
        "speedSavedSeconds": speed_saved,
        "estimatedDuration": estimated,
        "actualDuration": None,
        "actualSpeedRatio": None,
        "zeroContentCut": zero,
        "label": label,
        "keepOriginal": bool(config.get("keepOriginal")),
        "storyCutCount": len(story_cuts or []),
        "gapCutCount": len(gap_cuts or []),
        "storyWord": "剧情去重" if auto else "选段未选",
        "voiceSources": voice_sources,
        "pacing": pacing,
        "blockerBreakdown": blockers,
    }


def _build_pacing(config: dict, ctx: dict, original: float, retained_source: float,
                  estimated: float, speed: float, gap_cuts: list[dict],
                  segments_out: list[dict] | None = None) -> dict:
    """DUAN-38 剧情流畅度与节奏体检（对照 5 条爆款短剧样片实测基准）。"""
    voice_by_ep = ctx.get("voice") or {}
    eps = ctx.get("episodes") or []
    speech_before = 0.0
    speech_retained = 0.0
    long_gaps_before = 0
    lead_in_before = None
    lead_in_after = None
    segs_by_ep: dict[int, list[dict]] = {}
    for seg in segments_out or []:
        segs_by_ep.setdefault(int(seg.get("episode") or 0), []).append(seg)
    for idx, ep in enumerate(eps):
        ep_no = int(ep.get("number") or 0)
        vinfo = voice_by_ep.get(ep_no) or {}
        bounds = _merge_intervals(vinfo.get("speech") or [], gap=0.05)
        if not bounds:
            continue
        if idx == 0:
            lead_in_before = bounds[0][0]
        speech_before += sum(e - s for s, e in bounds)
        ep_segs = segs_by_ep.get(ep_no) or []
        if ep_segs:
            for bs, be in bounds:
                for seg in ep_segs:
                    ss = float(seg.get("sourceStart") or 0)
                    se = float(seg.get("sourceEnd") or 0)
                    ov = _overlap_len(bs, be, ss, se)
                    if ov > 0.0:
                        speech_retained += ov
                        if lead_in_after is None:
                            base_out = float(seg.get("outputStart") or 0)
                            lead_in_after = round(max(0.0, base_out + (max(bs, ss) - ss) / max(speed, 1.0)), 2)
        for i in range(len(bounds) - 1):
            if bounds[i + 1][0] - bounds[i][1] >= 0.7:
                long_gaps_before += 1
    steady_bgm_cnt = sum(1 for c in (gap_cuts or []) if (c.get("evidence") or {}).get("steadyBgm"))
    edge_cuts = [c for c in (gap_cuts or []) if str(c.get("kind") or "").startswith("edge-")]
    edge_trim_cnt = len(edge_cuts)
    edge_trim_s = round(sum(float(c.get("duration") or 0) for c in edge_cuts), 2)
    if lead_in_after is None and lead_in_before is not None:
        head_cut_s = sum(float(c.get("duration") or 0) for c in (gap_cuts or []) if c.get("kind") == "edge-head" and eps and int(c.get("episode") or 0) == int(eps[0].get("number") or 0))
        lead_in_after = round(max(0.0, (lead_in_before - head_cut_s) / max(speed, 1.0)), 2)
    dens_before = round(min(100.0, speech_before / max(original, 1e-6) * 100.0), 1) if original > 0 and speech_before > 0 else None
    used_retained = speech_retained if segments_out else speech_before
    dens_after = round(min(100.0, used_retained / max(retained_source, 1e-6) * 100.0), 1) if retained_source > 0 and used_retained > 0 else None
    # 估算成片 >=0.7s 停顿数：凡是被对应 gap 剪点压至 <0.7s*speed 的停顿不再计入
    cut_spans_by_ep: dict[int, list[dict]] = {}
    for c in (gap_cuts or []):
        cut_spans_by_ep.setdefault(int(c.get("episode") or 0), []).append(c)
    long_gaps_after = 0
    for ep in eps:
        ep_no = int(ep.get("number") or 0)
        bounds = _merge_intervals((voice_by_ep.get(ep_no) or {}).get("speech") or [], gap=0.05)
        ep_cuts = cut_spans_by_ep.get(ep_no) or []
        for i in range(len(bounds) - 1):
            g0, g1 = bounds[i][1], bounds[i + 1][0]
            if g1 - g0 < 0.7:
                continue
            saved = sum(_overlap_len(g0, g1, float(c.get("start") or 0), float(c.get("end") or 0)) for c in ep_cuts)
            if (g1 - g0 - saved) / max(speed, 1.0) >= 0.7:
                long_gaps_after += 1

    if dens_after is not None and dens_after >= 85.0:
        suggested = "1.12×–1.18×"
    elif dens_after is not None and dens_after >= 68.0:
        suggested = "1.18×–1.24×"
    else:
        suggested = "1.20×–1.28×"

    if (dens_after or 0) >= 75.0 and speed >= 1.12 and (lead_in_after is None or lead_in_after <= 0.65):
        rating = "紧凑流畅"
    elif (dens_after or 0) >= 60.0 and speed >= 1.06:
        rating = "自然适中"
    else:
        rating = "偏慢拖沓"

    tips: list[str] = []
    if lead_in_after is not None and lead_in_after > 0.65:
        tips.append(f"首句入声 {lead_in_after:.2f}s（爆款多在 0.1–0.6s），建议开启「收紧片头/片尾空白」直入冲突")
    if speed < 1.12 and not config.get("keepOriginal"):
        tips.append(f"当前倍速 {speed:.2f}× 偏慢，对白密集短剧可试 {suggested}")
    if long_gaps_after >= 8 and not config.get("allowSteadyBgm"):
        tips.append(f"仍有 {long_gaps_after} 处 ≥0.7s 停顿；若有持续背景乐，可切「均衡紧凑」或「爆款快节奏」")
    return {
        "paceMode": str(config.get("paceMode") or "safe"),
        "paceLabel": str(config.get("paceLabel") or "保守原声"),
        "speechDensityBefore": dens_before,
        "speechDensityAfter": dens_after,
        "leadInSeconds": lead_in_after,
        "longGapCountBefore": long_gaps_before,
        "longGapCountAfter": long_gaps_after,
        "steadyBgmCutCount": steady_bgm_cnt,
        "edgeTrimCount": edge_trim_cnt,
        "edgeTrimSeconds": edge_trim_s,
        "suggestedSpeed": suggested,
        "rating": rating,
        "tips": tips[:3],
    }
