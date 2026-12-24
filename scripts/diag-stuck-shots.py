"""诊断：哪些工作流还在跑、卡在哪个节点、跑了多久、有没有重复进程。"""
from __future__ import annotations

import json
import pathlib
import subprocess

ROOTS = [
    pathlib.Path(__file__).resolve().parents[1] / '.review-runs',
    pathlib.Path.home() / "Documents" / "DSH AI视频解说" / "review",
]

print("=== 卡住的节点 ===")
for root in ROOTS:
    if not root.is_dir():
        continue
    for path in sorted(root.glob("*/state.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        for key, record in (data.get("stages") or {}).items():
            if not isinstance(record, dict):
                continue
            if record.get("status") == "running":
                print(f"{data.get('runId')} / {key}  progress={record.get('progress')}  started={record.get('startedAt')}")
                print("   message:", record.get("message"))
                for line in (record.get("log") or [])[-4:]:
                    print("   log:", str(line)[:140])

print("\n=== python / ffmpeg 进程 ===")
result = subprocess.run(
    ["powershell", "-NoProfile", "-Command",
     "Get-CimInstance Win32_Process -Filter \"Name='python.exe' or Name='ffmpeg.exe'\" | "
     "Select-Object ProcessId,ParentProcessId,CreationDate,CommandLine | ConvertTo-Json -Depth 3"],
    capture_output=True, text=True, encoding="utf-8", errors="replace",
)
try:
    rows = json.loads(result.stdout or "[]")
    rows = rows if isinstance(rows, list) else [rows]
except Exception:
    rows = []
if not rows:
    print("（没有 python/ffmpeg 在跑）")
for row in rows:
    cmd = str(row.get("CommandLine") or "")
    if "review_flow" in cmd or "ffmpeg" in cmd.lower() or "runner.py" in cmd:
        print(f"pid={row.get('ProcessId')} ppid={row.get('ParentProcessId')} at={row.get('CreationDate')}")
        print("   ", cmd[:220])

print("\n=== 素材时长 ===")
for root in ROOTS:
    for path in sorted(root.glob("*/state.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        mats = data.get("materials") or []
        if not mats:
            continue
        print(f"{data.get('runId')}: {len(mats)} 个素材")
        for item in mats[:4]:
            print("   ", pathlib.Path(item).name, pathlib.Path(item).stat().st_size // 1024 // 1024, "MB")
