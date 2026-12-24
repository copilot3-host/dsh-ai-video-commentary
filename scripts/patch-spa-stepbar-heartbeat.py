"""进度条上再加两个东西：运行时显示「已跑 Ns」，以及慢节点的心跳（每秒重渲染）。"""

from __future__ import annotations

import pathlib

MAIN = pathlib.Path(__file__).resolve().parents[1] / 'web/src/main.jsx'
text = MAIN.read_text(encoding="utf-8")

# 1) StepBar：badge 带上百分比与已跑秒数
old_badge = """          const badge = failed ? '失败' : running ? '运行中'
            : finished ? (item.verdict === 'inaccurate' ? '不准确' : item.verdict === 'accurate' ? '准确' : '已完成')
              : '等待'"""
new_badge = """          const elapsed = running && item.startedAt
            ? Math.max(0, Math.round((Date.now() - new Date(item.startedAt).getTime()) / 1000))
            : 0
          const badge = failed ? '失败'
            : running ? `运行中 ${pct}%${elapsed ? ` · ${elapsed}s` : ''}`
              : finished ? (item.verdict === 'inaccurate' ? '不准确' : item.verdict === 'accurate' ? '准确' : '已完成')
                : '等待'"""
if old_badge in text:
    text = text.replace(old_badge, new_badge, 1)
    print("badge 已带百分比与秒数")
else:
    print("badge 未命中")

# 2) ReviewPage：运行中每秒 tick，让 elapsed 会走
old_state = """  const [variants, setVariants] = useState([])"""
new_state = """  const [variants, setVariants] = useState([])
  const [tick, setTick] = useState(0)"""
if old_state in text:
    text = text.replace(old_state, new_state, 1)

old_effect = """  useEffect(() => {
    if (!data) return undefined
    const running = (data.stages || []).some((item) => item.status === 'running')"""
new_effect = """  useEffect(() => {
    const anyRunning = (data?.stages || []).some((item) => item.status === 'running')
    if (!anyRunning) return undefined
    const beat = setInterval(() => setTick((value) => value + 1), 1000)
    return () => clearInterval(beat)
  }, [data])

  useEffect(() => {
    if (!data) return undefined
    const running = (data.stages || []).some((item) => item.status === 'running')"""
if old_effect in text:
    text = text.replace(old_effect, new_effect, 1)
    print("心跳已加")

# 3) StepBar 接收 tick（触发重渲染）
text = text.replace(
    "function StepBar({ stages, activeKey, onPick, counts }) {",
    "function StepBar({ stages, activeKey, onPick, counts, tick }) {", 1)
text = text.replace(
    "<StepBar stages={data.stages || []} activeKey={stageKey} counts={data.counts}",
    "<StepBar stages={data.stages || []} activeKey={stageKey} counts={data.counts} tick={tick}", 1)

MAIN.write_text(text, encoding="utf-8")
print("done")
