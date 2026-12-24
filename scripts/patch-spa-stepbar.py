"""把审核流左侧列表换成「分段进度条」：六格，每格显示在做什么、到哪一步。

结构（新）：
    [总进度条 = 完成 x/6]
    [1 转录字幕][2 校对字幕][3 判断视觉片段][4 分析时间线][5 理解视频剧情][6 生成解说文案]
      每格：序号+标题、状态点、细进度条（fill=progress%）、当前 message / 时长 / 待审核
    下面：所选节点的 4 个页签（产物/输入/摘要/日志）与审核按钮（保持不变）
"""

from __future__ import annotations

import pathlib

MAIN = pathlib.Path(__file__).resolve().parents[1] / 'web/src/main.jsx'
text = MAIN.read_text(encoding="utf-8")

if "function StepBar(" in text:
    print("已改过，跳过")
    raise SystemExit(0)

# 1) 插入 StepBar 组件（放在 ReviewPage 之前）
anchor = "class ReviewBoundary extends React.Component {"
step_bar = '''function StepBar({ stages, activeKey, onPick, counts }) {
  const total = counts?.total || stages.length || 6
  const done = counts?.withArtifact || 0
  const overall = Math.round((done / Math.max(1, total)) * 100)
  return (
    <div>
      <div style={{ display: 'flex', alignItems: 'center', gap: 10, marginBottom: 8 }}>
        <span className="thint">总进度</span>
        <div style={{ flex: 1, height: 6, borderRadius: 3, background: 'var(--line)', overflow: 'hidden' }}>
          <div style={{ width: `${overall}%`, height: '100%', background: 'var(--accent)', transition: 'width .3s' }} />
        </div>
        <span className="thint">{done}/{total} 步完成 · {overall}%</span>
      </div>

      <div style={{ display: 'grid', gridTemplateColumns: `repeat(${Math.max(1, stages.length)}, minmax(0, 1fr))`, gap: 6 }}>
        {stages.map((item) => {
          const active = item.key === activeKey
          const running = item.status === 'running'
          const failed = item.status === 'failed'
          const finished = item.status === 'done'
          const pct = running ? Math.max(4, Math.min(100, Number(item.progress) || 0))
            : finished ? 100 : 0
          const color = failed ? 'var(--danger, #ef4444)'
            : running ? '#f59e0b'
              : finished ? (item.verdict === 'inaccurate' ? 'var(--danger, #ef4444)' : 'var(--accent)')
                : '#6b7280'
          const badge = failed ? '失败' : running ? '运行中'
            : finished ? (item.verdict === 'inaccurate' ? '不准确' : item.verdict === 'accurate' ? '准确' : '已完成')
              : '等待'
          const line = running ? (item.message || '正在准备…')
            : failed ? (item.error || '失败')
              : finished ? `${item.seconds ? item.seconds + 's' : ''}${Object.keys(item.summary || {}).length ? ' · ' + Object.keys(item.summary).slice(0, 2).join('/') : ''}`
                : '还没开始'
          return (
            <div key={item.key} role="button" tabIndex={0}
              onClick={() => onPick(item.key)}
              onKeyDown={(event) => { if (event.key === 'Enter') onPick(item.key) }}
              title={line}
              style={{
                cursor: 'pointer', padding: '8px 8px 7px',
                border: `1px solid ${active ? 'var(--accent)' : 'var(--line)'}`,
                borderTop: `3px solid ${color}`,
                borderRadius: 8,
                background: active ? 'rgba(79,140,255,.10)' : 'transparent',
                boxShadow: running ? '0 0 0 2px rgba(245,158,11,.18)' : 'none'
              }}>
              <div style={{ display: 'flex', alignItems: 'baseline', gap: 6 }}>
                <span style={{ fontWeight: 700, fontSize: 12.5 }}>{item.no}. {item.title}</span>
                <span className="thint" style={{ marginLeft: 'auto', color }}>{badge}</span>
              </div>
              <div className="thint" style={{ fontSize: 11, marginTop: 2 }}>{item.subtitle}</div>
              <div style={{ height: 5, borderRadius: 3, background: 'var(--line)', overflow: 'hidden', margin: '6px 0 4px' }}>
                <div style={{
                  width: `${pct}%`, height: '100%',
                  background: color,
                  transition: 'width .4s',
                  opacity: running ? 0.95 : 1
                }} />
              </div>
              <div className="thint" style={{
                fontSize: 11, minHeight: 28, lineHeight: '14px',
                overflow: 'hidden', display: '-webkit-box', WebkitLineClamp: 2, WebkitBoxOrient: 'vertical'
              }}>{line}</div>
            </div>
          )
        })}
      </div>
    </div>
  )
}

'''
if anchor not in text:
    raise SystemExit("找不到 ReviewBoundary 锚点")
text = text.replace(anchor, step_bar + anchor, 1)

# 2) 用 StepBar 替换左列列表
old_left = '''          <div style={{ borderRight: '1px solid var(--line)', paddingRight: 10 }}>
            {(data.stages || []).map((item) => {
              const active = item.key === stageKey
              const dot = item.status === 'done' ? (item.verdict === 'inaccurate' ? '✗' : '●')
                : item.status === 'running' ? '◐' : item.status === 'failed' ? '✕' : '○'
              const color = item.status === 'done'
                ? (item.verdict === 'inaccurate' ? 'var(--danger, #ef4444)' : 'var(--accent)')
                : item.status === 'running' ? '#f59e0b'
                  : item.status === 'failed' ? 'var(--danger, #ef4444)' : '#6b7280'
              return (
                <div key={item.key} role="button" tabIndex={0}
                  onClick={() => { setStageKey(item.key); setRtab('artifact') }}
                  onKeyDown={(event) => { if (event.key === 'Enter') { setStageKey(item.key); setRtab('artifact') } }}
                  style={{
                    display: 'flex', gap: 8, alignItems: 'flex-start', padding: '8px 6px', cursor: 'pointer',
                    borderLeft: `3px solid ${active ? 'var(--accent)' : 'transparent'}`,
                    background: active ? 'rgba(79,140,255,.12)' : 'transparent'
                  }}>
                  <span style={{ color, fontSize: 13, lineHeight: '18px' }}>{dot}</span>
                  <span style={{ flex: 1 }}>
                    <div style={{ fontWeight: 600, fontSize: 12.5 }}>{item.no}. {item.title}</div>
                    <div className="thint">{item.subtitle} · {REVIEW_STATUS[item.status] || item.status}
                      {item.seconds ? ` · ${item.seconds}s` : ''}</div>
                  </span>
                  <span className="thint">{REVIEW_VERDICT[item.verdict] || '待审核'}</span>
                </div>
              )
            })}
          </div>
'''
new_left = '''          <StepBar stages={data.stages || []} activeKey={stageKey} counts={data.counts}
            onPick={(key) => { setStageKey(key); setRtab('artifact') }} />
'''
if old_left not in text:
    raise SystemExit("找不到左列列表")
text = text.replace(old_left, new_left, 1)

# 3) 网格改成单列（进度条在上，详情在下）
old_grid = """        <div style={{ display: 'grid', gridTemplateColumns: '260px 1fr', gap: 12, marginTop: 10 }}>"""
new_grid = """        <div style={{ display: 'grid', gridTemplateColumns: '1fr', gap: 12, marginTop: 10 }}>"""
if old_grid not in text:
    raise SystemExit("找不到网格")
text = text.replace(old_grid, new_grid, 1)

# 4) 运行时轮询更快（1200ms），并自动跟随正在跑的节点
old_poll = """    const timer = setTimeout(() => { void openRun(data.runId) }, 2500)"""
new_poll = """    const runningKey = (data.stages || []).find((item) => item.status === 'running')?.key
    if (runningKey && runningKey !== stageKey) setStageKey(runningKey)
    const timer = setTimeout(() => { void openRun(data.runId) }, 1200)"""
if old_poll in text:
    text = text.replace(old_poll, new_poll, 1)
    print("轮询改 1.2s 且自动跟随运行节点")

MAIN.write_text(text, encoding="utf-8")
print("StepBar 已插入")
