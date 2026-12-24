"""工作流顶部加「项目管线实时进度」条：跑脚本/出片时也能看到在做什么。

用户点「生成脚本（不渲染）」跑的是插件自己的管线（/projects/:id/run → runner.py），
不进工作流的 6 步 state。这里把管线 status 拉过来，映射到步骤条上方的实时条。
"""

from __future__ import annotations

import pathlib

MAIN = pathlib.Path(__file__).resolve().parents[1] / 'web/src/main.jsx'
text = MAIN.read_text(encoding="utf-8")

if "PIPE_PHASES" in text:
    print("已加过，跳过")
    raise SystemExit(0)

# 1) 常量：管线阶段中文名 + 对应第几步
old_const = "const REVIEW_STATUS = { pending: '等待', running: '执行中', done: '已完成', failed: '失败' }"
new_const = """const REVIEW_STATUS = { pending: '等待', running: '执行中', done: '已完成', failed: '失败' }
const PIPE_PHASES = {
  starting: { label: '启动管线', step: 1 },
  probe: { label: '探测素材', step: 1 },
  asr: { label: '语音识别', step: 1 },
  script: { label: '写解说脚本', step: 6 },
  tts: { label: '配音合成', step: 6 },
  match: { label: '匹配画面', step: 4 },
  render: { label: '渲染成片', step: 4 },
  export: { label: '导出', step: 4 },
  done: { label: '完成', step: 6 },
  plan: { label: '脚本已出（待渲）', step: 6 }
}"""
if old_const not in text:
    raise SystemExit("找不到 REVIEW_STATUS 常量")
text = text.replace(old_const, new_const, 1)

# 2) ReviewPage 里加 live 状态 + 轮询项目状态
old_state = """  const [tick, setTick] = useState(0)"""
new_state = """  const [tick, setTick] = useState(0)
  const [pipe, setPipe] = useState(null)"""
if old_state not in text:
    raise SystemExit("找不到 tick 状态")
text = text.replace(old_state, new_state, 1)

old_effect_anchor = """  useEffect(() => { void refreshList() }, [])"""
new_effect = """  useEffect(() => { void refreshList() }, [])

  useEffect(() => {
    if (!projectId) return undefined
    let alive = true
    const pull = async () => {
      try {
        const status = await api(`/projects/${encodeURIComponent(projectId)}/status`)
        if (!alive) return
        const phase = String(status?.phase || '')
        if (PIPE_PHASES[phase] && !['done', 'plan', 'idle', 'failed', 'created', 'canceled'].includes(phase)) {
          setPipe({
            phase,
            label: PIPE_PHASES[phase].label,
            step: PIPE_PHASES[phase].step,
            progress: Number(status?.progress || 0),
            message: String(status?.message || '')
          })
        } else {
          setPipe(null)
        }
      } catch {
        if (alive) setPipe(null)
      }
    }
    void pull()
    const timer = setInterval(pull, 1500)
    return () => { alive = false; clearInterval(timer) }
  }, [projectId])"""
if old_effect_anchor not in text:
    raise SystemExit("找不到 refreshList effect")
text = text.replace(old_effect_anchor, new_effect, 1)

# 3) 在 StepBar 上方插入实时条
old_bar = """          <StepBar stages={data.stages || []} activeKey={stageKey} counts={data.counts} tick={tick}"""
new_bar = """          {pipe ? (
            <div style={{
              display: 'flex', alignItems: 'center', gap: 10, marginBottom: 10,
              padding: '8px 10px', border: '1px solid #f59e0b', borderRadius: 8,
              background: 'rgba(245,158,11,.10)'
            }}>
              <span style={{ fontSize: 12, fontWeight: 700, color: '#f59e0b' }}>管线运行中</span>
              <span className="thint" style={{ minWidth: 88 }}>{pipe.label}</span>
              <div style={{ flex: 1, height: 6, borderRadius: 3, background: 'var(--line)', overflow: 'hidden' }}>
                <div style={{ width: `${Math.max(2, Math.min(100, pipe.progress))}%`, height: '100%', background: '#f59e0b', transition: 'width .4s' }} />
              </div>
              <span className="thint" style={{ minWidth: 42 }}>{pipe.progress}%</span>
              <span className="thint" style={{ maxWidth: 260, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}
                title={pipe.message}>{pipe.message}</span>
            </div>
          ) : null}

          <StepBar stages={data.stages || []} activeKey={stageKey} counts={data.counts} tick={tick}"""
if old_bar not in text:
    raise SystemExit("找不到 StepBar 使用处")
text = text.replace(old_bar, new_bar, 1)

MAIN.write_text(text, encoding="utf-8")
print("实时管线进度条已加")
