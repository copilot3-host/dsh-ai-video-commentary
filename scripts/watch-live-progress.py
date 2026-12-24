"""模拟前端：边跑 plot 边打印 state.json 里的 progress/message。"""
from __future__ import annotations

import json
import pathlib
import subprocess
import sys
import time

PIPE = pathlib.Path(__file__).resolve().parents[1]
STATE = PIPE / ".review-runs" / "tn2" / "state.json"
PY = sys.executable
SPEC = pathlib.Path.home() / 'AppData/Local/Temp/live-plot.json'

SPEC.write_text(json.dumps({"action": "stage", "runId": "tn2", "stage": "plot"}, ensure_ascii=False), encoding="utf-8")

proc = subprocess.Popen([PY, str(PIPE / "pipeline" / "review_flow.py"), "stage", "--json", str(SPEC)],
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

seen: list[str] = []
started = time.time()
while proc.poll() is None and time.time() - started < 200:
    time.sleep(2)
    try:
        data = json.loads(STATE.read_text(encoding="utf-8"))
    except Exception:
        continue
    record = (data.get("stages") or {}).get("plot") or {}
    line = f"{time.time() - started:5.0f}s  {record.get('status'):<8} {record.get('progress', 0):>5}%  {record.get('message', '')}"
    if line[8:] != (seen[-1][8:] if seen else ""):
        seen.append(line)
        print(line)
proc.wait()
print("\n--- 进度序列（去重后共 %d 次变化） ---" % len(seen))
for line in seen:
    print("  " + line)
