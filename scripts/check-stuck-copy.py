"""看当前 r1114134813 第 6 步的真实状态（进程是否活着、有没有卡住）。"""
from __future__ import annotations

import json
import pathlib
import time

STATE = pathlib.Path(__file__).resolve().parent.parent / ".review-runs" / "r1114134813" / "state.json"
data = json.loads(STATE.read_text(encoding="utf-8"))
record = data["stages"]["copy"]
print({k: record.get(k) for k in ("status", "progress", "message", "pid", "startedAt", "updatedAt", "error")})

pid = int(record.get("pid") or 0)
if pid:
    import subprocess
    out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True, errors="replace").stdout
    alive = str(pid) in (out or "")
    print(f"pid {pid} 存活: {alive}")
    if alive:
        elapsed = time.time() - time.mktime(time.strptime(record["startedAt"], "%Y-%m-%dT%H:%M:%S"))
        print(f"已运行 {elapsed:.0f}s（LLM 单次 300s × 最多 2 次尝试）")
log_dir = STATE.parent
for name in ("stage-copy.log",):
    path = log_dir / name
    if path.is_file():
        text = path.read_text(encoding="utf-8", errors="replace")
        print(f"\n{name}（{len(text)} 字符）尾部：")
        print(text[-1200:])
    else:
        print(f"\n{name} 还不存在（本次是旧宿主启动的，没有落盘）")
