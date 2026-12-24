"""宿主：把 review 阶段的 stderr 写到 <run>/stage-<key>.log（缩进按真实文本匹配）。"""

from __future__ import annotations

import pathlib

HOST = pathlib.Path(__file__).resolve().parents[1] / 'dsh/index.js'
js = HOST.read_text(encoding="utf-8")

if "stage-${stage}.log" in js:
    print("已改过")
    raise SystemExit(0)

old = """  return writeFile(specFile, JSON.stringify(spec), 'utf8').then(() => {
    // 不要 detached：DETACHED_PROCESS 会让 python 没有控制台，它再启的 ffmpeg 会各自弹窗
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
    try { stream = createWriteStream(logPath, { flags: 'a' }) } catch { stream = null }
    // 不要 detached：DETACHED_PROCESS 会让 python 没有控制台，它再启的 ffmpeg 会各自弹窗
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
    raise SystemExit("still not matched")
js = js.replace(old, new, 1)

# run-all 那条也落盘
old2 = """    const child = spawn(PYTHON, [REVIEW_SCRIPT, action, '--json', specFile], {
      env: reviewEnv(), windowsHide: true, detached: false, stdio: 'ignore'
    })
    child.unref()
    return { ok: true, action, pid: child.pid, spec: specFile }"""
new2 = """    let stream = null
    try {
      const logDir = join(reviewRootDir(), String(spec.runId || 'unknown').replace(/[^0-9A-Za-z_.-]/g, ''))
      await mkdir(logDir, { recursive: true })
      stream = createWriteStream(join(logDir, `stage-${tag || action}.log`), { flags: 'a' })
    } catch { stream = null }
    const child = spawn(PYTHON, [REVIEW_SCRIPT, action, '--json', specFile], {
      env: reviewEnv(), windowsHide: true, detached: false,
      stdio: ['ignore', 'ignore', stream ? 'pipe' : 'ignore']
    })
    if (stream && child.stderr) {
      child.stderr.pipe(stream)
      child.on('close', () => { try { stream.end() } catch { /* noop */ } })
    }
    child.unref()
    return { ok: true, action, pid: child.pid, spec: specFile }"""
if old2 in js:
    js = js.replace(old2, new2, 1)
    # spawnReviewAction 的 then 回调要 async
    js = js.replace(
        "  return writeFile(specFile, JSON.stringify(spec), 'utf8').then(() => {\n    let stream = null",
        "  return writeFile(specFile, JSON.stringify(spec), 'utf8').then(async () => {\n    let stream = null",
        1,
    )

# 引入 createWriteStream
if "createWriteStream," not in js:
    js = js.replace("import { createReadStream, existsSync, readFileSync } from 'node:fs'",
                    "import { createReadStream, createWriteStream, existsSync, readFileSync } from 'node:fs'", 1)

HOST.write_text(js, encoding="utf-8")
print("宿主：stderr → stage-<key>.log（含 run-all）")
