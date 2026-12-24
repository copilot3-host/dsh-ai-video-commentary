"""修「节点永远停在运行中」：save_state 重试 + 进程心跳 + 陈旧 running 自动收尸。

现象（实测）：r1112223545 的 shots 节点 22:59:37 之后 state.json 不再更新，
目录里留下 state.json.tmp，进程已退出，面板却一直显示"运行中"直到 3000 秒。

根因：
  1) save_state 用 os.replace 覆盖 state.json，Windows 上如果此时有读者（面板轮询）或杀软
     持有文件句柄，replace 会抛 PermissionError；节点末尾那次 save 在 try 之外 → 进程直接退出，
     state 里停在 running / progress=90。
  2) 没有任何心跳判断，界面无法分辨"真在跑"和"进程已死"。
"""

from __future__ import annotations

import pathlib

P = pathlib.Path(__file__).resolve().parents[1] / 'pipeline/review_flow.py'
text = P.read_text(encoding="utf-8")

if "def _pid_alive(" in text:
    print("已修过，跳过")
    raise SystemExit(0)

# 1) save_state 加重试与就地回退
old = '''def save_state(state: dict) -> None:
    path = run_dir(state["runId"]) / "state.json"
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)'''
new = '''def save_state(state: dict) -> None:
    """写 state.json：Windows 上 os.replace 可能被读者/杀软挡住 → 重试，最后就地写。"""
    path = run_dir(state["runId"]) / "state.json"
    text = json.dumps(state, ensure_ascii=False, indent=2)
    tmp = path.with_suffix(".json.tmp")
    for attempt in range(6):
        try:
            tmp.write_text(text, encoding="utf-8")
            os.replace(tmp, path)
            return
        except PermissionError:
            time.sleep(0.08 * (attempt + 1))
        except OSError:
            time.sleep(0.12 * (attempt + 1))
    try:
        path.write_text(text, encoding="utf-8")
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass'''
if old not in text:
    raise SystemExit("找不到 save_state")
text = text.replace(old, new, 1)

# 2) 进程存活判断 + 收尸
helper = '''

def _pid_alive(pid: int) -> bool:
    if not pid:
        return False
    try:
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"],
                             capture_output=True, text=True, encoding="utf-8",
                             errors="replace", timeout=15).stdout
        return str(pid) in (out or "")
    except Exception:  # noqa: BLE001
        return False


def _reap_stale(state: dict, *, max_idle: float = 420.0) -> bool:
    """running 但进程已退出、或超过 max_idle 秒没有任何更新 → 判失败，避免界面永远卡住。"""
    changed = False
    now = time.time()
    for key, record in (state.get("stages") or {}).items():
        if not isinstance(record, dict) or record.get("status") != "running":
            continue
        pid = int(record.get("pid") or 0)
        stamp = record.get("updatedAt") or record.get("startedAt") or ""
        idle = 0.0
        if stamp:
            try:
                idle = now - datetime.fromisoformat(stamp).timestamp()
            except ValueError:
                idle = 0.0
        if (pid and not _pid_alive(pid)) or idle > max_idle:
            record["status"] = "failed"
            record["error"] = ("进程已退出（可能被系统/杀软中断，或写 state 失败）"
                               if pid and not _pid_alive(pid) else f"超过 {int(max_idle)}s 无进展")
            record.setdefault("log", []).append(f"⚠ {record['error']}")
            record["finishedAt"] = datetime.now().isoformat(timespec="seconds")
            changed = True
    if changed:
        try:
            save_state(state)
        except Exception:  # noqa: BLE001
            pass
    return changed

'''
anchor = "def action_start(spec: dict) -> dict:"
if anchor not in text:
    raise SystemExit("找不到 action_start")
text = text.replace(anchor, helper + anchor, 1)

# 3) action_stage：记 pid、运行前先收尸、末尾保存包 try
old3 = '''    record = state["stages"][key]
    if record["status"] == "running":
        raise RuntimeError("这一步正在跑")
    _LIVE["runId"], _LIVE["stage"] = run_id, key'''
new3 = '''    _reap_stale(state)
    state = load_state(run_id)
    record = state["stages"][key]
    if record["status"] == "running":
        raise RuntimeError("这一步正在跑")
    _LIVE["runId"], _LIVE["stage"] = run_id, key'''
if old3 not in text:
    raise SystemExit("找不到 stage 检查")
text = text.replace(old3, new3, 1)

old4 = '''    record.update({"status": "running", "verdict": "pending", "error": None, "log": [],
                   "startedAt": datetime.now().isoformat(timespec="seconds"), "finishedAt": None})'''
new4 = '''    record.update({"status": "running", "verdict": "pending", "error": None, "log": [],
                   "progress": 0.0, "message": "开始", "pid": os.getpid(),
                   "startedAt": datetime.now().isoformat(timespec="seconds"),
                   "updatedAt": datetime.now().isoformat(timespec="seconds"),
                   "finishedAt": None})'''
if old4 not in text:
    raise SystemExit("找不到 record.update")
text = text.replace(old4, new4, 1)

old5 = '''    record["progress"] = 100.0
    record["message"] = "完成"
    _LIVE["runId"], _LIVE["stage"] = "", ""
    save_state(state)
    return {"ok": True, "runId": run_id, "stage": key, "state": public_state(state)}'''
new5 = '''    record["progress"] = 100.0
    record["message"] = "完成"
    record["pid"] = None
    _LIVE["runId"], _LIVE["stage"] = "", ""
    try:
        save_state(state)
    except Exception as error:  # noqa: BLE001
        # 收尾写盘失败也不能让节点停在 running
        record["status"] = "done"
        record["error"] = None
        try:
            save_state(state)
        except Exception:  # noqa: BLE001
            pass
    return {"ok": True, "runId": run_id, "stage": key, "state": public_state(state)}'''
if old5 not in text:
    raise SystemExit("找不到收尾保存")
text = text.replace(old5, new5, 1)

# 4) action_state：读的时候顺手收尸
old6 = '''def action_state(spec: dict) -> dict:
    return {"ok": True, "state": public_state(load_state(spec.get("runId") or "")),
            "reviewRoot": str(review_root())}'''
new6 = '''def action_state(spec: dict) -> dict:
    state = load_state(spec.get("runId") or "")
    _reap_stale(state)
    state = load_state(spec.get("runId") or "")
    return {"ok": True, "state": public_state(state), "reviewRoot": str(review_root())}'''
if old6 in text:
    text = text.replace(old6, new6, 1)

P.write_text(text, encoding="utf-8")
print("已加：save 重试 / pid 心跳 / 陈旧 running 收尸")
