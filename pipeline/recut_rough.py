"""Local continuity checks for chronological rough cuts. Times stay in source seconds."""
from __future__ import annotations

import subprocess
from difflib import SequenceMatcher

import recut as core

FPS = 5
RATE = 8000
WINDOW = 15.0
FRAME = 1 / FPS


def _samples(ep, tail):
    import numpy as np
    duration = float(ep["duration"])
    start = max(0., duration - WINDOW) if tail else 0.
    # Sample small luma frames and the original mono waveform. Never fetch media remotely.
    def read(args):
        result = subprocess.run(
            [core.FFMPEG, "-nostdin", "-hide_banner", "-loglevel", "error",
             "-ss", f"{start:.6f}", "-i", ep["file"], "-t", str(WINDOW)] + args + ["-"],
            capture_output=True, timeout=75, check=True, creationflags=core._NO_WINDOW)
        return result.stdout
    raw = read(["-an", "-vf", f"fps={FPS},scale=32:48:flags=area", "-pix_fmt", "gray", "-f", "rawvideo"])
    frames = np.frombuffer(raw, np.uint8).reshape(-1, 48, 32).astype(np.float32) / 255.
    audio = np.frombuffer(read(["-vn", "-ac", "1", "-ar", str(RATE), "-f", "s16le"]), "<i2")
    if not len(audio) or not len(frames):
        raise ValueError("missing seam samples")
    return start, frames, audio.astype(np.float32) / 32768.


def _text(cues):
    return "".join(core.PUNCT_RE.sub("", str(c.get("text", ""))).lower() for c in cues)


def _dialogue(left, right, duration):
    # Compare groups, since ASR often splits the same sentence differently across episodes.
    tail = [c for c in left if c["end"] >= duration - WINDOW][-6:]
    head = [c for c in right if c["start"] < WINDOW][:6]
    if not tail or not head or tail[-1]["end"] < duration - 5 or head[0]["start"] > 5:
        return None
    best = None
    for i in range(len(tail)):
        a = _text(tail[i:])
        for j in range(1, len(head) + 1):
            b = _text(head[:j])
            if min(len(a), len(b)) < 5:
                continue
            sim = SequenceMatcher(None, a, b, autojunk=False).ratio()
            if sim < .82 or (min(len(a), len(b)) < 8 and sim < 1):
                continue
            rank = sim * min(len(a), len(b))
            if not best or rank > best[0]:
                best = (rank, {"leftStart": tail[i]["start"], "leftEnd": tail[-1]["end"],
                               "rightStart": head[0]["start"], "rightEnd": head[j-1]["end"],
                               "lines": j, "similarity": round(sim, 3),
                               "leftText": "".join(c["text"] for c in tail[i:])[:120],
                               "rightText": "".join(c["text"] for c in head[:j])[:120]})
    return best[1] if best else None


def _packaging(start, frames):
    """A brief flash followed by a sustained frozen image. A still reaction alone is not enough."""
    import numpy as np
    diff = np.abs(np.diff(frames, axis=0)).mean((1, 2))
    stable = len(diff)
    while stable and diff[stable-1] < .015:
        stable -= 1
    if len(diff) - stable < 5 or stable < 2:
        return None
    # Check cumulative drift, too. Slow movements may barely change any single 200ms pair.
    drift = np.abs(frames[stable:] - frames[stable]).mean((1, 2))
    if drift.max() > .08 or drift[5] > .055:
        return None
    lo = max(0, stable - 6, len(frames) - 23)
    candidates = [k for k in range(lo, stable - 1)
                  if diff[k] > .27 and max(diff[k+1:stable], default=0) > .14
                  and frames[k+1:min(stable+1, k+4)].mean((1, 2)).max() - frames[k].mean() > .18]
    if not candidates:
        return None
    return {"flash": round(start + (candidates[0]+1)*FRAME, 3),
            "hold": round(start + (stable+1)*FRAME, 3)}


def _compare(tail, head):
    """Require moving picture and aligned original audio, never a text or static-image match alone."""
    import numpy as np
    start, left, a = tail
    _, right, b = head
    result = {"packaging": _packaging(start, left), "frames": [len(left), len(right)]}
    if min(len(left), len(right)) < 6 or min(len(a), len(b)) < RATE:
        return result
    # Correlate at sample precision first. Validate across time so one loud effect cannot win.
    size = len(a) + len(b) - 1
    corr = np.fft.irfft(np.fft.rfft(a, size) * np.fft.rfft(b[::-1], size), size)
    lag = int(corr.argmax()) - len(b) + 1
    if lag < -RATE or lag >= len(a) - RATE:
        return result
    hop = RATE // FPS
    first = max(0, (-lag + hop - 1)//hop)
    count = min((len(a)-lag)//hop, len(b)//hop, len(right)) - first
    if count < 6:
        return result
    x = a[lag+first*hop:lag+(first+count)*hop].reshape(count, hop)
    y = b[first*hop:(first+count)*hop].reshape(count, hop)
    denom = np.linalg.norm(x, axis=1) * np.linalg.norm(y, axis=1)
    sound = (x*y).sum(1) / np.maximum(denom, 1e-8)
    sound[denom < hop * .000004] = 0
    matches = []
    for shift in {int(np.floor(lag/hop)), int(np.ceil(lag/hop))}:
        n = min(count, len(left) - shift - first)
        if n < 6:
            continue
        # Ignore the common letterbox and bottom subtitle band.
        lf = left[first+shift:first+shift+n, 4:39, 2:-2]
        rf = right[first:first+n, 4:39, 2:-2]
        def norm(f):
            v = f.reshape(len(f), -1)
            v = v - v.mean(1, keepdims=True)
            return v / (np.linalg.norm(v, axis=1, keepdims=True) + .001)
        vision = (norm(lf) * norm(rf)).sum(1)
        valid = vision > .84
        # Permit one weak sample inside a supported run, never bridge two scenes.
        linked = valid.copy()
        linked[1:-1] |= valid[:-2] & valid[2:] & (vision[1:-1] > .74)
        edges = np.flatnonzero(np.diff(np.r_[False, linked, False]))
        for lo, hi in edges.reshape(-1, 2):
            if hi-lo < 6:
                continue
            motion = np.abs(np.diff(rf[lo:hi], axis=0)).mean((1, 2))
            if (motion > .012).sum() < 2 or (sound[lo:hi] > .38).sum() < 3:
                continue
            a0, a1 = (first+int(lo))/FPS, (first+int(hi))/FPS
            offset = start + lag/RATE
            matches.append({"leftStart": round(offset+a0, 3), "leftEnd": round(offset+a1, 3),
                            "rightStart": a0, "rightEnd": a1,
                            "video": round(float(vision[lo:hi].mean()), 3),
                            "audio": round(float(sound[lo:hi].mean()), 3),
                            "sustained": bool((sound[lo:hi] > .38).mean() >= .85),
                            "seconds": round(a1-a0, 3)})
    if matches:
        result["match"] = max(matches, key=lambda m: (m["seconds"], m["video"]))
    return result


def _pair(left, right, retry):
    import recut_speech as speech
    key = speech._key({"rough": 2, "left": speech._identity(left["file"]),
                       "right": speech._identity(right["file"]), "window": WINDOW, "fps": FPS})
    data = None if retry else speech._load_cache("rough", key)
    if not data:
        data = _compare(_samples(left, True), _samples(right, False))
        if min(data["frames"]) >= 5:
            speech._save_cache("rough", key, data)
    return data, key


def _voice(info):
    return sorted(set((float(s), float(e)) for k in ("speech", "vadSpeech")
                      for s, e in info.get(k, []) if e > s))


def _tail_cut(ep, info, pack):
    duration = float(ep["duration"])
    if not pack or not _voice(info):
        return None
    # A flash may overlap a last syllable. In that case shorten only the frozen tail.
    released = max(e for s, e in _voice(info)) + .24
    for s, e in info.get("vadSfx", []):
        released = max(released, e + .35)
    for ev in info.get("events", []):
        released = max(released, float(ev["end"]) + .35)
    point = pack["flash"] - .12
    if released > point:
        point = max(released, pack["hold"] + .12)
    if duration - point < 1.02 or point < 1:
        return None
    return {"episode": ep["number"], "start": round(point, 2), "end": duration,
            "subkind": "package", "title": "片尾包装",
            "reason": "收掉片尾闪光与定格，保留末句和反应" if point < pack["flash"] else "末句或音效延续至闪光，只收紧其后的定格",
            "evidence": {"type": "flash-hold", **pack, "protectedUntil": round(released, 3)}}


def _safe_head(info, end, duration, pad=.12):
    if end < 1 or duration - end < 1:
        return False
    for s, e in _voice(info) + list(info.get("vadSfx", [])):
        if s-pad < end < e+pad:
            return False
    return not any(float(e["start"])-.12 < end < float(e["end"])+.12 for e in info.get("events", []))


def _auto_end(m, right, lc, rc, info, tail_start):
    if not m or m["rightStart"] > .001 or m["seconds"] < 1.4:
        return None
    if not m["sustained"] or m["audio"] < .72 or m["video"] < .92 or abs(m["leftEnd"] - tail_start) > .21:
        return None
    end = m["rightEnd"]
    if not _safe_head(info, end, float(right["duration"])):
        return None
    # Do not discard a new line over recycled footage or cut through a sentence on either side.
    old = [c for c in lc if c["end"] > m["leftStart"] and c["start"] < m["leftEnd"]]
    new = [c for c in rc if c["start"] < end]
    if new and _text(new) != _text(old):
        return None
    if any(c["start"] < m["leftStart"]-.1 for c in old):
        return None
    return end


def candidates(ctx, cfg, protected, important):
    import recut_speech as speech
    eps, voice = ctx["episodes"], ctx["voice"]
    cues = {ep["number"]: [] for ep in eps}
    for c in ctx.get("cues", []):
        if c["episode"] in cues:
            cues[c["episode"]].append(c)
    for rows in cues.values():
        rows.sort(key=lambda c: c["start"])
    joins, cuts = [], []
    approvals = set(cfg.get("approvedReplays", []))
    for left, right in zip(eps, eps[1:]):
        a, b = left["number"], right["number"]
        d = float(left["duration"])
        lc, rc = cues[a], cues[b]
        li, ri = voice.get(a, {}), voice.get(b, {})
        dialog = _dialogue(lc, rc, d)
        row = {"left": a, "right": b, "dialogue": dialog, "note": "未确认重播，保留连续动作", "review": False}
        joins.append(row)
        try:
            data, key = _pair(left, right, cfg.get("retryRecognition"))
        except (OSError, ValueError, ImportError, subprocess.SubprocessError, RuntimeError):
            row.update(review=True, note="接缝取样失败，原样保留")
            continue
        row.update(data)
        if min(data["frames"]) < 5 or not all(
                i.get("audioOk") and i.get("videoOk") and i.get("source") != "none"
                and i.get("vadOk", True) for i in (li, ri)):
            row.update(review=True, note="人声或画面证据不足，原样保留")
            continue
        def locked(n, s, e):
            return any(u < e and v > s for u, v in protected.get(n, []) + important.get(n, []))
        tail = _tail_cut(left, li, data.get("packaging"))
        if (tail and not locked(a, tail["start"], d) and not any(
                c["episode"] == a and c["end"] > tail["start"] - 1 for c in cuts)):
            cuts.append(tail)
        else:
            tail = None
        m = data.get("match")
        end = _auto_end(m, right, lc, rc, ri, tail["start"] if tail else d)
        if end is not None and (locked(b, 0, end) or any(
                c["episode"] == a and c["start"] == 0 and c["end"] > m["leftStart"] for c in cuts)):
            end = None
        if end is not None:
            row["note"] = "重播已恢复或受保护，保留两侧"
            cuts.append({"episode": b, "start": 0., "end": end, "subkind": "replay", "title": "跨集重播",
                         "reason": f"与第{a}集 {m['leftStart']:.2f}–{m['leftEnd']:.2f}s 声画吻合，保留上集完整段落",
                         "evidence": {"type": "av-replay", "matchedEpisode": a, **m}})
        elif dialog or m:
            row.update(review=True, note="有相似动作或原声，边界未完全吻合，保留两侧" if m else
                       "台词相似，可能换机位或有新反应，保留两侧")
            # Alternate takes remain untouched until the editor chooses this specific occurrence.
            if dialog and dialog["rightStart"] <= .6 and dialog["lines"] >= 2:
                until = dialog["rightEnd"]
                releases = [e for s, e in ri.get("vadSpeech", []) if s < until and e <= until+.4]
                point = round(max([until] + releases) + .16, 2)
                if (_safe_head(ri, point, right["duration"]) and not locked(b, 0., point)
                        and not any(c["start"] < point for c in rc[dialog["lines"]:])
                        and ri.get("vadSpeech") and not any(s < point and e > until+.4 for s, e in ri["vadSpeech"])):
                    ident = "take-" + speech._key([key, dialog, point])[:20]
                    row.update(choiceId=ident, choiceEnd=point)
                    if ident in approvals:
                        cuts.append({"episode": b, "start": 0., "end": point, "subkind": "take",
                                     "title": "已选上集版本", "reason": "人工选择保留上集整段对白，去掉下集重复版本",
                                     "evidence": {"type": "chosen-take", "matchedEpisode": a, **dialog}})
    ctx["roughJoins"] = joins
    return cuts


def report(ctx, segments, cuts):
    by_ep = {s["episode"]: s for s in segments}
    joins = ctx["roughJoins"]
    for row in joins:
        l, r = row["left"], row["right"]
        row["outputTime"] = by_ep[r]["outputStart"]
        row["outPoint"] = by_ep[l]["sourceEnd"]
        row["inPoint"] = by_ep[r]["sourceStart"]
        row["changes"] = [c["title"] for c in cuts if
                          (c["episode"] == l and c["subkind"] == "package") or
                          (c["episode"] == r and c["subkind"] in ("replay", "take"))]
        if row["inPoint"] > 0:
            row.update(review=False, note="保留上集版本，从下集的新内容继续")
    return {"fps": FPS, "window": WINDOW, "joins": joins,
            "reviewCount": sum(1 for j in joins if j["review"]),
            "packagingCount": sum(c["subkind"] == "package" for c in cuts),
            "replayCount": sum(c["subkind"] in ("replay", "take") for c in cuts)}


def check_render(rough, path):
    """Read the encoded audio around each join. Large level changes need listening, not automatic gain."""
    import math
    from array import array
    for row in rough["joins"]:
        t = row["outputTime"]
        try:
            proc = subprocess.run([
                core.FFMPEG, "-nostdin", "-hide_banner", "-loglevel", "error", "-ss", f"{max(0,t-.1):.4f}",
                "-i", str(path), "-t", "0.20", "-vn", "-ac", "1", "-ar", str(RATE), "-f", "s16le", "-",
            ], capture_output=True, timeout=15, check=True, creationflags=core._NO_WINDOW)
            samples = array("h", proc.stdout)
            n = RATE//10
            if len(samples) < 2*n-8:
                raise ValueError("short audio")
            def level(values):
                return 10*math.log10(max(1, sum(x*x for x in values)/len(values))/32768**2)
            a, b = level(samples[:n]), level(samples[n:])
            row["levelDeltaDb"] = round(b-a, 1)
            if max(a,b) > -38 and abs(a-b) > 14:
                row.update(audioNote="接缝前后音量变化较大，建议试听", review=True)
        except (OSError, subprocess.SubprocessError, ValueError):
            row.update(audioNote="成片接缝声音未能核验", review=True)
    rough["reviewCount"] = sum(1 for j in rough["joins"] if j["review"])
