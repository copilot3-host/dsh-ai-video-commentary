"""按行定位替换 reviewRootDir（不依赖精确文本），并加 resolveRunRoot。"""
from __future__ import annotations

import pathlib
import re

HOST = pathlib.Path(__file__).resolve().parents[1] / 'dsh/index.js'
lines = HOST.read_text(encoding="utf-8").splitlines(keepends=True)

if any("function resolveRunRoot(" in line for line in lines):
    print("已改过")
    raise SystemExit(0)

start = next(i for i, line in enumerate(lines) if "function reviewRootDir() {" in line)
end = next(i for i in range(start + 1, len(lines)) if lines[i].rstrip("\r\n") == "  }")

new_block = '''  function reviewRootDir() {
    try {
      const marked = readFileSync(REVIEW_ROOT_MARKER, 'utf8').trim()
      // 只在目录真实存在时采用：marker 曾因编码问题写成乱码路径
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
  }
'''

lines[start:end + 1] = [new_block]
text = "".join(lines)

# 把 join(reviewRootDir(), <runId...>) 换成 resolveRunRoot
pattern = re.compile(r"join\(reviewRootDir\(\),\s*(String\(runId\)[^,]*?|runId)\s*,")
text, n = pattern.subn(lambda m: f"join(resolveRunRoot({m.group(1)}),", text)
text = text.replace("join(reviewRootDir(), String(runId).replace(/[^0-9A-Za-z_.-]/g, ''))",
                    "join(resolveRunRoot(runId), String(runId).replace(/[^0-9A-Za-z_.-]/g, ''))")

HOST.write_text(text, encoding="utf-8")
print(f"reviewRootDir 已替换；resolveRunRoot 已加；join 替换 {n} 处")
