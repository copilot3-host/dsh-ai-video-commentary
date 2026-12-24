"""修「第六步失败·进程已退出」：心跳线程 + 更保守的收尸 + 子进程 stderr 落盘。

根因分析（r1114134813）：
  第 6 步一次 LLM 写稿最长 300s×2 次尝试 = 600s，而 _reap_stale 的 idle 阈值只有 420s，
  且面板每 1.2s 轮询一次会触发 reap → 有可能在"其实还在跑"或"刚被系统杀掉"之间误判；
  加上宿主 spawn 用的是 stdio:'ignore'，**进程为什么死完全没有日志**，只能看到一句通用报错。

改动：
  1) action_stage 起一个心跳线程，每 20s 刷新 updatedAt（长 LLM 调用期间不再"看起来卡死"）；
  2) _reap_stale：pid 还活着就绝不按 idle 收尸；只有 pid 不存在才判死；idle 阈值提到 1800s；
  3) 宿主 spawn 时把 stderr 写到 <run>/stage-<key>.log，下次崩了能直接看到 traceback。
"""

from __future__ import annotations

import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]

# ── 1) review_flow：心跳 + 保守收尸 ──────────────────────────────────────
P = ROOT / "pipeline" / "review_flow.py"
text = P.read_text(encoding="utf-8")

if "def _heartbeat(" in text:
    print("已有心跳，跳过")
else:
    # 1a) 心跳线程
    helper = '''

def _heartbeat(run_id: str, key: str, stop_event, interval: float = 20.0) -> None:
    """长任务心跳：定期刷新 updatedAt，避免被 idle 收尸误判。"""
    while not stop_event.wait(interval):
        try:
            state = load_state(run_id)
            record = state["stages"].get(key) or {}
            if record.get("status") != "running":
                return
            record["updatedAt"] = datetime.now().isoformat(timespec="seconds")
            save_state(state)
        except Exception:  # noqa: BLE001
            continue

'''
    anchor = "def _reap_stale("
    if anchor not in text:
        raise SystemExit("找不到 _reap_stale")
    text = text.replace(anchor, helper + anchor, 1)

    # 1b) 收尸逻辑：pid 活着不按 idle 判死
    old_reap = '''        if (pid and not _pid_alive(pid)) or idle > max_idle:
            record["status"] = "failed"
            record["error"] = ("进程已退出（可能被系统/杀软中断，或写 state 失败）"
                               if pid and not _pid_alive(pid) else f"超过 {int(max_idle)}s 无进展")'''
    new_reap = '''        alive = _pid_alive(pid) if pid else False
        if pid and alive:
            continue  # 进程还活着，绝不收尸
        if pid or idle > max_idle:
            record["status"] = "failed"
            record["error"] = ("进程已退出（可能被系统/杀软中断，或写 state 失败；"
                               f"详见 {run_dir(state['runId'], create=False).name}/stage-{key}.log）"
                               if pid else f"超过 {int(max_idle)}s 无进展")'''
    if old_reap not in text:
        raise SystemExit("找不到收尸判断")
    text = text.replace(old_reap, new_reap, 1)

    # 1c) idle 阈值 420 → 1800
    text = text.replace("def _reap_stale(state: dict, *, max_idle: float = 420.0) -> bool:",
                        "def _reap_stale(state: dict, *, max_idle: float = 1800.0) -> bool:", 1)

    # 1d) action_stage 起心跳
    old_start = '''    _LIVE["runId"], _LIVE["stage"] = run_id, key'''
    new_start = '''    _LIVE["runId"], _LIVE["stage"] = run_id, key
    import threading as _threading  # noqa: PLC0415

    stop_event = _threading.Event()
    _threading.Thread(target=_heartbeat, args=(run_id, key, stop_event), daemon=True).start()'''
    if old_start not in text:
        raise SystemExit("找不到 _LIVE 赋值")
    text = text.replace(old_start, new_start, 1)

    # 1e) 结束时停心跳
    old_end = '''    record["progress"] = 100.0
    record["message"] = "完成"
    record["pid"] = None'''
    new_end = '''    stop_event.set()
    record["progress"] = 100.0
    record["message"] = "完成"
    record["pid"] = None'''
    if old_end in text:
        text = text.replace(old_end, new_end, 1)

    # 异常分支也要停
    old_fail = '''    except Exception as error:  # noqa: BLE001
        record.update({"status": "failed", "error": f"{type(error).__name__}: {error}",'''
    new_fail = '''    except Exception as error:  # noqa: BLE001
        stop_event.set()
        record.update({"status": "failed", "error": f"{type(error).__name__}: {error}",'''
    if old_fail in text:
        text = text.replace(old_fail, new_fail, 1)

    P.write_text(text, encoding="utf-8")
    print("review_flow：心跳 + 保守收尸")

# ── 2) 宿主：stderr 落盘 ─────────────────────────────────────────────────
HOST = ROOT / "dsh" / "index.js"
js = HOST.read_text(encoding="utf-8")

if "stage-${stage}.log" in js:
    print("宿主已落 stderr")
else:
    old = """  return writeFile(specFile, JSON.stringify(spec), 'utf8').then(() => {
    const child = spawn(PYTHON, [REVIEW_SCRIPT, 'stage', '--json', specFile], {
      env: reviewEnv(), windowsHide: true, detached: false, stdio: 'ignore'
    })
    child.unref()
    return { ok: true, runId, stage, pid: child.pid }
  })"""
    new = """  return writeFile(specFile, JSON.stringify(spec), 'utf8').then(async () => {
    // stderr 落盘：进程为什么死，下次能直接看 traceback
    const logDir = join(reviewRootDir(), String(runId).replace(/[^0-9A-Za-z_.-]/g, ''))
    await mkdir(logDir, { recursive: true }).catch(() => {})
    const logPath = join(logDir, `stage-${stage}.log`)
    let stream = null
    try {
      stream = createWriteStream(logPath, { flags: 'a' })
    } catch { stream = null }
    const child = spawn(PYTHON, [REVIEW_SCRIPT, 'stage', '--json', specFile], {
      env: reviewEnv(), windowsHide: true, detached: false,
      stdio: ['ignore', 'ignore', stream ? 'pipe' : 'ignore']
    })
    if (stream && child.stderr) {
      child.stderr.pipe(stream)
      child.on('close', () => { try { stream.end() } catch { /* noop */ } })
    }
    child.unref()
    return { ok: true, runId, stage, pid: child.pid, log: logPath }
  })"""
    if old not in js:
        raise SystemExit("找不到 spawnReviewStage")
    js = js.replace(old, new, 1)
    # 需要 createWriteStream
    if "createWriteStream" not in js.split("\n")[16] and "import { createReadStream" in js:
        js = js.replace("import { createReadStream, existsSync, readFileSync } from 'node:fs'",
                        "import { createReadStream, createWriteStream, existsSync, readFileSync } from 'node:fs'", 1)
    HOST.write_text(js, encoding="utf-8")
    print("宿主：stage stderr → stage-<key>.log")
