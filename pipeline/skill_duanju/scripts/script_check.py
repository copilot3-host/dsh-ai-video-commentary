#!/usr/bin/env python3
"""短剧解说口播稿校验器。

用法:
    python script_check.py 稿子.md --target 90
    python script_check.py 稿子.md --target 90 --json
    python script_check.py 稿子.md --wpm 4.2

检查项:
    硬伤(退出码 1): 时长偏差 >15%、前 20 字弱开场、极限词、诱导话术
    提醒(不影响退出码): 超长句、阿拉伯数字、书面语、问句过少、重复片段

只依赖标准库。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path

# ---------- 词表 ----------

# 广告法极限词 / 比较性宣称（"最后""最近"等正常用法不在此列）
EXTREME_WORDS = [
    "最好", "最强", "最狠", "最全", "最火", "最甜", "最美", "最惨",
    "第一", "顶级", "国家级", "世界级", "唯一", "独家", "绝无仅有",
    "绝对", "100%", "百分之百", "保证", "史无前例", "空前", "全网最",
]

# 诱导 / 导流话术
INDUCEMENT = [
    "加微信", "私信我", "扣1", "扣一", "领取资源", "私我", "扫码",
    "点击下方链接", "复制口令",
]

# 书面语 / 翻译腔，口播里念着别扭
WRITTEN_WORDS = ["然而", "因此", "综上所述", "不禁", "令人", "与此同时", "毋庸置疑", "从而"]

# 弱开场（前 20 字命中即判硬伤）
WEAK_OPENERS = ["今天给大家", "大家好", "本期", "接下来", "这部", "给大家讲", "话说", "首先"]

# 导播术语（提醒）
DIRECTOR_TERMS = ["画面", "镜头", "字幕显示", "此时响起", "BGM"]

SENTENCE_END = re.compile(r"[。！？!?；;\n]+")
CJK = re.compile(r"[\u4e00-\u9fff]")
COUNTABLE = re.compile(r"[\u4e00-\u9fffA-Za-z0-9]")
TIME_CODE = re.compile(r"\[\d{1,2}:\d{2}\]")
MARKER = re.compile(r"【[^】]*】")
PAREN = re.compile(r"[（(][^）)]*[）)]")

# 计数用的节奏标记：凡是"让耳朵停一下"的都算，前提/升级/CTA 不算
BEAT_MARKERS = ("【钩子】", "【转折】", "【反转】", "【爽点】", "【悬念】", "【吐槽】")


def extract_narration(text: str) -> str:
    """优先取 '## 口播稿' 段落，否则用全文。"""
    lines = text.splitlines()
    start = None
    for i, line in enumerate(lines):
        if line.strip().startswith("## 口播稿"):
            start = i + 1
            break
    if start is None:
        body = text
    else:
        body_lines: list[str] = []
        for line in lines[start:]:
            if line.strip().startswith("## "):
                break
            body_lines.append(line)
        body = "\n".join(body_lines)
    # 去掉代码块围栏，避免把字幕版算进去（正常不会混，防御性处理）
    body = re.sub(r"^```.*$", "", body, flags=re.M)
    return body


def clean(narration: str) -> str:
    s = TIME_CODE.sub("", narration)
    s = MARKER.sub("", s)
    s = PAREN.sub("", s)
    s = re.sub(r"^[#>*\-\s]+", "", s, flags=re.M)
    return s


def count_chars(s: str) -> int:
    return len(COUNTABLE.findall(s))


def split_sentences(s: str) -> list[str]:
    parts = [p.strip() for p in SENTENCE_END.split(s)]
    return [p for p in parts if len(COUNTABLE.findall(p)) >= 2]


def find_words(s: str, words: list[str]) -> list[str]:
    return [w for w in words if w in s]


def repeated_ngrams(s: str, n: int = 4, min_count: int = 3) -> list[tuple[str, int]]:
    cjk_only = "".join(CJK.findall(s))
    counter = Counter(cjk_only[i : i + n] for i in range(len(cjk_only) - n + 1))
    items = [(g, c) for g, c in counter.items() if c >= min_count and len(g) == n]
    items.sort(key=lambda x: (-x[1], x[0]))
    return items[:5]


def analyse(path: Path, target: float | None, rate: float) -> dict:
    raw = path.read_text(encoding="utf-8-sig")
    narration = extract_narration(raw)
    plain = clean(narration)

    chars = count_chars(plain)
    est = chars / rate if rate > 0 else 0.0
    sentences = split_sentences(plain)
    lengths = [count_chars(x) for x in sentences]
    long_sentences = [(x, count_chars(x)) for x in sentences if count_chars(x) > 18]
    questions = len(re.findall(r"[？?]", plain))
    markers = Counter(MARKER.findall(narration))
    arabic = re.findall(r"\d+", plain)

    hard: list[str] = []
    warn: list[str] = []

    if target:
        dev = (est - target) / target
        if abs(dev) > 0.15:
            hard.append(
                f"时长偏差 {dev:+.0%}（预估 {est:.1f}s / 目标 {target:.0f}s），"
                f"目标字数约 {int(target * rate)}±{int(target * rate * 0.15)}"
            )

    head = plain[:40].replace("\n", "")
    weak = find_words(head, WEAK_OPENERS)
    if weak:
        hard.append(f"前 20 字出现弱开场「{'、'.join(weak)}」：{head[:24]}")

    for w in find_words(plain, EXTREME_WORDS):
        hard.append(f"极限词「{w}」")
    for w in find_words(plain, INDUCEMENT):
        hard.append(f"诱导话术「{w}」")

    if long_sentences:
        warn.append(f"{len(long_sentences)} 句超过 18 字，最长 {max(lengths)} 字")
        for s, n in long_sentences[:3]:
            warn.append(f"  └ {n} 字：{s[:24]}{'…' if len(s) > 24 else ''}")
    if arabic:
        warn.append(f"出现阿拉伯数字 {arabic[:5]}，口播建议改汉字")
    for w in find_words(plain, WRITTEN_WORDS):
        warn.append(f"书面语「{w}」")
    for w in find_words(plain, DIRECTOR_TERMS):
        warn.append(f"导播术语「{w}」")
    if len(sentences) >= 15 and questions == 0:
        warn.append("全篇没有问句，钩子密度可能不足")

    hook_marks = sum(markers.get(m, 0) for m in BEAT_MARKERS)
    need = max(5, round((target or est) / 15))
    if hook_marks < need:
        warn.append(f"钩子/转折/爽点/悬念共 {hook_marks} 个，{target or est:.0f}s 稿建议 ≥{need}")

    reps = repeated_ngrams(plain)
    if reps:
        warn.append("重复片段：" + "、".join(f"{g}×{c}" for g, c in reps))

    return {
        "file": str(path),
        "chars": chars,
        "estimated_seconds": round(est, 1),
        "target_seconds": target,
        "deviation": round((est - target) / target, 3) if target else None,
        "sentences": len(sentences),
        "avg_sentence": round(sum(lengths) / len(lengths), 1) if lengths else 0,
        "max_sentence": max(lengths) if lengths else 0,
        "questions": questions,
        "markers": dict(markers),
        "hard": hard,
        "warn": warn,
    }


def render(result: dict, rate: float) -> str:
    out = []
    out.append(f"短剧口播稿校验 · {Path(result['file']).name}")
    dev = result["deviation"]
    dev_s = f"{dev:+.1%}" if dev is not None else "—"
    out.append(
        f"字数 {result['chars']} 字 · 预估 {result['estimated_seconds']}s"
        f"（{rate} 字/秒）· 目标偏差 {dev_s}"
    )
    out.append(
        f"句子 {result['sentences']} 句 · 平均 {result['avg_sentence']} 字"
        f" · 最长 {result['max_sentence']} 字 · 问句 {result['questions']}"
    )
    if result["markers"]:
        out.append("节奏标记：" + " ".join(f"{k}×{v}" for k, v in result["markers"].items()))
    out.append("")
    if result["hard"]:
        out.append("硬伤（必须改）")
        out.extend(f"  × {x}" for x in result["hard"])
    else:
        out.append("√ 无硬伤")
    if result["warn"]:
        out.append("")
        out.append("提醒")
        out.extend(f"  ! {x}" for x in result["warn"])
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    # Windows 控制台默认 GBK，中文报告会炸，这里统一成 UTF-8
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
        except (AttributeError, ValueError, OSError):
            pass

    ap = argparse.ArgumentParser(description="短剧解说口播稿校验")
    ap.add_argument("path", type=Path, help="稿件 .md 文件")
    ap.add_argument("--target", type=float, default=None, help="目标秒数，如 90")
    ap.add_argument("--wpm", "--rate", dest="rate", type=float, default=4.5, help="字/秒，默认 4.5")
    ap.add_argument("--json", action="store_true", help="输出 JSON")
    args = ap.parse_args(argv)

    if not args.path.is_file():
        print(f"找不到文件：{args.path}", file=sys.stderr)
        return 2

    result = analyse(args.path, args.target, args.rate)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(render(result, args.rate))
    return 1 if result["hard"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
