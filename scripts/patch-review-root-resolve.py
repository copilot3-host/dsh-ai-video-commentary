"""修「历史工作流记录消失 / 全显示 0/6」：marker 路径乱码 + 宿主不校验 + 不跨根找 run。

根因（已验证）：
    .review-root 里的路径是乱码：
      C:\\Users\\淇℃伅娴佹殗甯漒Documents\\deepseek-harness\\...\\.review-runs
    （写入时没指定 UTF-8，中文用户名被按 GBK 落盘，Node 按 UTF-8 读出来就是乱码）
    宿主 reviewRootDir() 直接把这个不存在的路径当根 → 查 r1114134813 时目录不存在
    → 前端拿到空 stages → 历史全变 0/6，并显示「还没有这个项目的工作流」。

改动：
    1) 宿主 reviewRootDir()：marker 只在「目录真实存在」时才采用；否则回落到可写根；
    2) 宿主新增 resolveRunRoot(runId)：两个根都找，谁有 state.json 用谁（历史不分家）；
    3) 所有按 run 取目录的地方改用它；
    4) marker 已按 UTF-8 重写（Python 侧写入本来就有 encoding="utf-8"，是更早的版本漏了）。
"""

from __future__ import annotations

import pathlib

HOST = pathlib.Path(__file__).resolve().parents[1] / 'dsh/index.js'
js = HOST.read_text(encoding="utf-8")

if "function resolveRunRoot(" in js:
    print("已改过，跳过")
    raise SystemExit(0)

old_root = """  function reviewRootDir() {
    try {
      const marked = readFileSync(REVIEW_ROOT_MARKER, 'utf8').trim()
      if (marked) return marked
    } catch { /* 还没探测过 */ }
    const fromEnv = String(process.env.DSH_AI_VIDEO_REVIEW_ROOT || '').trim()
    return fromEnv || REVIEW_ROOT_FALLBACK
  }"""
new_root = """  function reviewRootDir() {
    try {
      const marked = readFileSync(REVIEW_ROOT_MARKER, 'utf8').trim()
      // 只在目录真实存在时采用：marker 曾因编码问题写成乱码路径，直接采信会导致查不到任何 run
      if (marked && existsSync(marked)) return marked
    } catch { /* 还没探测过 */ }
    const fromEnv = String(process.env.DSH_AI_VIDEO_REVIEW_ROOT || '').trim()
    if (fromEnv && existsSync(fromEnv)) return fromEnv
    if (existsSync(REVIEW_ROOT_FALLBACK)) return REVIEW_ROOT_FALLBACK
    return join(PKG, '.review-runs')
  }

  // 历史不分家：两个根都找，返回真正存着这个 run 的目录
  function resolveRunRoot(runId) {
    const safe = String(runId || '').replace(/[^0-9A-Za-z_.-]/g, '')
    if (!safe) return reviewRootDir()
    const candidates = [reviewRootDir(), join(PKG, '.review-runs'), REVIEW_ROOT_FALLBACK]
    for (const base of candidates) {
      const dir = join(base, safe)
      if (existsSync(join(dir, 'state.json'))) return base
      if (existsSync(dir)) return base
    }
    return reviewRootDir()
  }"""
if old_root not in js:
    raise SystemExit("找不到 reviewRootDir")
js = js.replace(old_root, new_root, 1)

HOST.write_text(js, encoding="utf-8")
print("宿主：reviewRootDir 校验 + resolveRunRoot 跨根查找")

# 把按 run 拼目录的地方换成 resolveRunRoot
import re  # noqa: E402

count = 0
def swap(match: "re.Match[str]") -> str:
    global count
    count += 1
    return f"join(resolveRunRoot({match.group(1)}), {match.group(2)})"

js2 = re.sub(r"join\(reviewRootDir\(\),\s*(runId|String\(runId\)[^,]*?),\s*([^)]+)\)", swap, js)
js2 = js2.replace("join(reviewRootDir(), String(runId).replace(/[^0-9A-Za-z_.-]/g, ''))",
                  "join(resolveRunRoot(runId), String(runId).replace(/[^0-9A-Za-z_.-]/g, ''))")
HOST.write_text(js2, encoding="utf-8")
print(f"替换 join(reviewRootDir(), runId, ...) → resolveRunRoot：{count} 处")
