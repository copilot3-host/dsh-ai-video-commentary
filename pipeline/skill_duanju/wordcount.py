"""解说字数的自动确认脚本（按 duanju-jieshuo skill 的口径写）。

工作流里"解说字数"不再靠人填，而是三步：

1. **定时长**：按选集数查档位表（`planner.plan_for_episodes`），旁白秒数上限 1050s（成片 ≈ 20 分钟）；
2. **定字数**：字数 = 秒数 × 实测语速（`rate()`：环境变量 → 缓存 → edge-tts 校准 → 默认 4.6）；
3. **确认**：稿子写完后用本脚本数一遍（字数/时长/偏差/超长句/极限词），偏差 >15% 就在管线里回写重排。

用法（也可以被 runner.py 直接 import）：

    python wordcount.py 稿子.md --episodes 21
    python wordcount.py script.json --target 330 --json
"""

from __future__ import annotations

import argparse
import json
import os
import re
import statistics
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE / "scripts"

# skill 自带 timeline.py 里的可计数正则：中英文与数字都算一字
try:  # pragma: no cover - 依赖同目录脚本
    sys.path.insert(0, str(SCRIPTS))
    from timeline import COUNTABLE  # type: ignore
except Exception:  # noqa: BLE001
    COUNTABLE = re.compile(r"[\u4e00-\u9fffA-Za-z0-9]")

DEFAULT_CPS = 4.6          # 本管线 edge-tts 配音实测均值
MIN_CPS, MAX_CPS = 3.4, 6.5
CALIB_FILE = Path(os.environ.get("DSH_AI_VIDEO_ROOT") or Path.home() / "Documents" / "DSH AI视频解说") / ".skill-cps.json"
CALIB_TEXT = "这是一段用来测语速的句子，大概二十个字，念完就知道每秒几个字。"
CALIB_VOICE = "zh-CN-YunxiNeural"


# ── 语速 ────────────────────────────────────────────────────────────────
def _probe_seconds(path: str) -> float:
    ff = os.environ.get("DSH_AI_VIDEO_FFPROBE", "ffprobe")
    try:
        out = subprocess.run([ff, "-v", "error", "-show_entries", "format=duration",
                              "-of", "json", path], capture_output=True, timeout=60).stdout
        return float(json.loads(out or b"{}").get("format", {}).get("duration") or 0)
    except Exception:  # noqa: BLE001
        return 0.0


def calibrate(voice: str = CALIB_VOICE, force: bool = False) -> float:
    """用 edge-tts 实念一句话，量出真实字/秒。拿不到就返回默认值。"""
    if not force:
        cached = rate(from_cache_only=True)
        if cached:
            return cached
    try:
        import asyncio
        import edge_tts

        async def _synth() -> bytes:
            comm = edge_tts.Communicate(CALIB_TEXT, voice)
            buf = bytearray()
            async for chunk in comm.stream():
                if chunk.get("type") == "audio":
                    buf.extend(chunk["data"])
            return bytes(buf)

        audio = asyncio.run(_synth())
        if len(audio) < 2000:
            return DEFAULT_CPS
        with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as fh:
            fh.write(audio)
            tmp = fh.name
        try:
            seconds = _probe_seconds(tmp)
        finally:
            Path(tmp).unlink(missing_ok=True)
        chars = len(COUNTABLE.findall(CALIB_TEXT))
        if seconds <= 0:
            return DEFAULT_CPS
        cps = chars / seconds
        if MIN_CPS <= cps <= MAX_CPS:
            save_rate(cps, source=f"edge-tts:{voice}")
            return round(cps, 2)
    except Exception:  # noqa: BLE001
        pass
    return DEFAULT_CPS


def rate(from_cache_only: bool = False, voice: str = CALIB_VOICE) -> float:
    """当前使用的字/秒：环境变量 > 缓存 > 现测 > 默认。"""
    env = os.environ.get("DSH_AIV_CPS")
    if env:
        try:
            return max(MIN_CPS, min(MAX_CPS, float(env)))
        except ValueError:
            pass
    try:
        data = json.loads(CALIB_FILE.read_text(encoding="utf-8"))
        if data.get("cps"):
            return max(MIN_CPS, min(MAX_CPS, float(data["cps"])))
    except Exception:  # noqa: BLE001
        pass
    if from_cache_only:
        return 0.0
    return calibrate(voice=voice)


def save_rate(cps: float, source: str = "manual") -> Path:
    CALIB_FILE.parent.mkdir(parents=True, exist_ok=True)
    CALIB_FILE.write_text(json.dumps({"cps": round(cps, 2), "source": source}, ensure_ascii=False),
                          encoding="utf-8")
    return CALIB_FILE


# ── 计数与校验 ──────────────────────────────────────────────────────────
def count_chars(text: str) -> int:
    return len(COUNTABLE.findall(str(text or "")))


def lines_text(lines) -> str:
    out = []
    for item in lines or []:
        if isinstance(item, dict):
            out.append(str(item.get("text") or ""))
        else:
            out.append(str(item))
    return "\n".join(t for t in out if t)


def sentence_stats(text: str) -> dict:
    parts = [s for s in re.split(r"[。！？!?\n]+", str(text or "")) if s.strip()]
    lengths = [count_chars(s) for s in parts]
    return {
        "sentences": len(parts),
        "avg": round(statistics.mean(lengths), 1) if lengths else 0,
        "max": max(lengths) if lengths else 0,
        "over18": sum(1 for n in lengths if n > 18),
    }


LIMIT_WORDS = ("最", "第一", "顶级", "唯一", "绝对", "全网", "100%", "国家级", "史无前例")


def verify(text: str, target_seconds: float = 0.0, cps: float | None = None,
           tol: float = 0.15) -> dict:
    """按 skill 的交付标准核对稿子：字数、时长、偏差、句长、极限词、阿拉伯数字。"""
    cps = float(cps or rate())
    chars = count_chars(text)
    seconds = chars / max(0.1, cps)
    dev = (seconds - target_seconds) / target_seconds if target_seconds else 0.0
    issues: list[str] = []
    if target_seconds and abs(dev) > tol:
        issues.append(f"时长偏差 {dev:+.0%}（{chars} 字 ≈ {seconds:.0f}s，目标 {target_seconds:.0f}s）")
    sent = sentence_stats(text)
    if sent["over18"]:
        issues.append(f"{sent['over18']} 句超过 18 字（最长 {sent['max']} 字）")
    hits = [w for w in LIMIT_WORDS if w in str(text or "")]
    if hits:
        issues.append("极限词：" + "、".join(hits))
    if re.search(r"[0-9]{3,}", str(text or "")):
        issues.append("出现阿拉伯数字，应写汉字")
    return {"ok": not issues, "chars": chars, "seconds": round(seconds, 1),
            "cps": round(cps, 2), "deviation": round(dev, 3),
            "sentence": sent, "issues": issues}


def target_for(episodes: int, cps: float | None = None) -> dict:
    """集数 → 目标时长/字数（给管线用）。"""
    try:
        from . import planner            # 作为包被 import 时（runner.py 走这条）
    except ImportError:                   # 作为脚本直接跑时
        import planner                    # type: ignore
    cps = float(cps or rate())
    plan = planner.plan_for_episodes(episodes, cps=cps)
    plan["cps"] = round(cps, 2)
    return plan


# ── CLI ────────────────────────────────────────────────────────────────
def _read_target_text(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix == ".json":
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and "lines" in data:
            return lines_text(data["lines"])
        return json.dumps(data, ensure_ascii=False)
    text = path.read_text(encoding="utf-8")
    if "## 口播稿" in text:                      # skill 交付稿：只数口播段
        body = text.split("## 口播稿", 1)[1].split("\n## ", 1)[0]
        body = re.sub(r"\[\d{1,3}:\d{2}\]", "", body)
        body = re.sub(r"【[^】]*】", "", body)
        return body
    return text


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="解说字数自动确认（duanju-jieshuo skill 口径）")
    ap.add_argument("path", nargs="?", type=Path, help="稿子 .md / script.json")
    ap.add_argument("--episodes", type=int, default=0, help="选集数：给出则自动算目标时长与字数")
    ap.add_argument("--target", type=float, default=0.0, help="直接给目标旁白秒数")
    ap.add_argument("--cps", type=float, default=0.0, help="覆盖语速（字/秒）")
    ap.add_argument("--calibrate", action="store_true", help="用 edge-tts 现测语速并写缓存")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    if args.calibrate:
        cps = calibrate(force=True)
        print(f"实测语速：{cps} 字/秒（缓存 {CALIB_FILE}）")
        if not args.path:
            return 0
    cps = args.cps or rate()

    plan = None
    if args.episodes:
        plan = target_for(args.episodes, cps=cps)
        if not args.target:
            args.target = plan["seconds"]

    if not args.path:
        if plan:
            print(json.dumps(plan, ensure_ascii=False, indent=1))
            return 0
        print("需要稿子路径，或 --episodes 只看档位")
        return 2

    text = _read_target_text(args.path)
    report = verify(text, args.target, cps=cps)
    report["file"] = str(args.path)
    if plan:
        report["plan"] = plan
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=1))
    else:
        print(f"{args.path.name}：{report['chars']} 字 ≈ {report['seconds']}s（{report['cps']} 字/秒）")
        if args.target:
            print(f"目标 {args.target:.0f}s，偏差 {report['deviation']:+.0%}")
        print(f"句长：{report['sentence']['sentences']} 句 / 均 {report['sentence']['avg']} 字 / 最长 {report['sentence']['max']} 字")
        print("通过 ✓" if report["ok"] else "问题：\n- " + "\n- ".join(report["issues"]))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
