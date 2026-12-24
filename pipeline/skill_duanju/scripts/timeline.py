#!/usr/bin/env python3
"""按字数给口播稿打时间码。

把每个非空行当成一段，按 字/秒 累加，在行首写入 [mm:ss]。
重复运行是幂等的：已有时间码会被重新计算。

用法:
    python timeline.py 稿子.md --rate 4.5            # 打印结果
    python timeline.py 稿子.md --rate 4.5 --in-place # 直接改文件里的"## 口播稿"段
    python timeline.py 稿子.md --rate 4.5 --json     # 每段起止时间，供剪辑用
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

COUNTABLE = re.compile(r"[\u4e00-\u9fffA-Za-z0-9]")
TIME_CODE = re.compile(r"^\s*\[\d{1,3}:\d{2}\]\s*")
MARKER = re.compile(r"【[^】]*】")
SECTION = "## 口播稿"


def stamp(seconds: float) -> str:
    m, s = divmod(int(round(seconds)), 60)
    return f"[{m:02d}:{s:02d}]"


def find_section(lines: list[str]) -> tuple[int, int] | None:
    start = None
    for i, line in enumerate(lines):
        if line.strip().startswith(SECTION):
            start = i + 1
            break
    if start is None:
        return None
    end = len(lines)
    for j in range(start, len(lines)):
        if lines[j].strip().startswith("## "):
            end = j
            break
    return start, end


def build(lines: list[str], rate: float) -> tuple[list[str], list[dict]]:
    out: list[str] = []
    cues: list[dict] = []
    elapsed = 0.0
    for line in lines:
        stripped = line.strip()
        if not stripped:
            out.append("")
            continue
        body = TIME_CODE.sub("", stripped)
        counted = MARKER.sub("", body)
        chars = len(COUNTABLE.findall(counted))
        start_s = elapsed
        elapsed += chars / rate
        out.append(f"{stamp(start_s)} {body}")
        cues.append(
            {
                "start": stamp(start_s).strip("[]"),
                "end": stamp(elapsed).strip("[]"),
                "start_seconds": round(start_s, 1),
                "end_seconds": round(elapsed, 1),
                "chars": chars,
                "text": body,
            }
        )
    return out, cues


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
        except (AttributeError, ValueError, OSError):
            pass

    ap = argparse.ArgumentParser(description="口播稿自动打时间码")
    ap.add_argument("path", type=Path)
    ap.add_argument("--rate", type=float, default=4.5, help="字/秒，默认 4.5")
    ap.add_argument("--in-place", action="store_true", help="写回文件的 口播稿 段")
    ap.add_argument("--json", action="store_true", help="输出逐段起止时间")
    args = ap.parse_args(argv)

    if not args.path.is_file():
        print(f"找不到文件：{args.path}", file=sys.stderr)
        return 2

    text = args.path.read_text(encoding="utf-8")
    lines = text.splitlines()
    span = find_section(lines)
    target = lines[span[0] : span[1]] if span else lines
    rebuilt, cues = build(target, args.rate)

    total = cues[-1]["end_seconds"] if cues else 0
    summary = f"{len(cues)} 段 / {sum(c['chars'] for c in cues)} 字 / 约 {total:.0f}s（{args.rate} 字/秒）"

    if args.json:
        print(json.dumps({"summary": summary, "cues": cues}, ensure_ascii=False, indent=2))
        return 0

    if args.in_place:
        if not span:
            print(f"文件里没有『{SECTION}』段落，未修改", file=sys.stderr)
            return 2
        new = lines[: span[0]] + rebuilt + lines[span[1] :]
        args.path.write_text("\n".join(new) + "\n", encoding="utf-8")
        print(f"已更新时间码：{summary}")
        return 0

    print("\n".join(rebuilt))
    print(f"\n{summary}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
