"""排查「资产确认」慢在哪：看该节点耗时、每步子调用日志、字幕规模。"""
from __future__ import annotations

import json
import pathlib

ROOTS = [
    pathlib.Path(__file__).resolve().parents[1] / '.review-runs',
    pathlib.Path.home() / "Documents" / "DSH AI视频解说" / "review",
]

for root in ROOTS:
    if not root.is_dir():
        continue
    for path in sorted(root.glob("*/state.json"), key=lambda p: p.stat().st_mtime, reverse=True):
        data = json.loads(path.read_text(encoding="utf-8"))
        assets = (data.get("stages") or {}).get("assets") or {}
        if assets.get("status") not in ("done", "running", "failed"):
            continue
        print(f"\n### {data.get('runId')}  assets={assets.get('status')}  {assets.get('seconds')}s  "
              f"素材 {len(data.get('materials') or [])} 集")
        print("   summary:", json.dumps(assets.get("summary"), ensure_ascii=False))
        log = assets.get("log") or []
        print(f"   log 共 {len(log)} 行：")
        for line in log[:24]:
            print("     ", str(line)[:150])
        # 字幕规模
        srt = path.parent / "01-transcript.srt"
        if srt.is_file():
            body = srt.read_text(encoding="utf-8", errors="replace")
            eps = body.count("# 视频 ")
            print(f"   字幕：{len(body)} 字 / {eps} 集 / 约 {body.count('-->')} 条")
