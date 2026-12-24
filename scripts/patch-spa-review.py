"""把「审核流」页签加进 AI 智能视频解说插件的 SPA（web/src/main.jsx）。"""

from __future__ import annotations

import pathlib

MAIN = pathlib.Path(__file__).resolve().parents[1] / 'web/src/main.jsx'
text = MAIN.read_text(encoding="utf-8")

if "function ReviewPage(" in text:
    print("已存在 ReviewPage，跳过")
    raise SystemExit(0)

# 1) TABS 加一项
old_tabs = """const TABS = [
  ['basic', '基本'],"""
new_tabs = """const REVIEW_STEPS = [
  { key: 'asr', no: 1, title: '转录字幕', subtitle: '语音识别' },
  { key: 'proofread', no: 2, title: '校对字幕', subtitle: '文本校验' },
  { key: 'shots', no: 3, title: '判断视觉片段', subtitle: '内容决策' },
  { key: 'timeline', no: 4, title: '分析时间线', subtitle: '视觉理解' },
  { key: 'plot', no: 5, title: '理解视频剧情', subtitle: '内容理解' },
  { key: 'copy', no: 6, title: '生成解说文案', subtitle: '文案生成' }
]
const REVIEW_STATUS = { pending: '等待', running: '执行中', done: '已完成', failed: '失败' }
const REVIEW_VERDICT = { pending: '待审核', accurate: '✓ 准确', inaccurate: '✗ 不准确' }

const TABS = [
  ['review', '审核流'],
  ['basic', '基本'],"""
if old_tabs not in text:
    raise SystemExit("找不到 TABS 锚点")
text = text.replace(old_tabs, new_tabs, 1)

# 2) tab 渲染分支：插到 tasks 分支之前
anchor = """        {tab === 'tasks' ? ("""
if anchor not in text:
    raise SystemExit("找不到 tasks 分支锚点")
branch = """        {tab === 'review' ? <ReviewPage api={api} API={API} /> : null}

""" + anchor
text = text.replace(anchor, branch, 1)

# 3) 组件本体：插到 Artifacts 之前
component_anchor = "function Artifacts({ projectId, items }) {"
component = r'''
function ReviewPage({ api, API }) {
  const [runs, setRuns] = useState([])
  const [data, setData] = useState(null)
  const [stageKey, setStageKey] = useState('asr')
  const [rtab, setRtab] = useState('artifact')
  const [note, setNote] = useState('')
  const [msg, setMsg] = useState('')
  const [busy, setBusy] = useState('')
  const [showNew, setShowNew] = useState(false)
  const [texts, setTexts] = useState({})
  const [form, setForm] = useState({
    video: '', srt: '', name: '', genre: '', wordCount: 500,
    style: '', technique: '', vlm: true, sceneThreshold: 0.3
  })

  const refreshList = async () => {
    try {
      const payload = await api('/review')
      setRuns(payload.runs || [])
      if (!data && (payload.runs || []).length) void openRun(payload.runs[0].runId)
    } catch (error) {
      setMsg(String(error.message || error))
    }
  }

  const openRun = async (runId) => {
    try {
      const payload = await api(`/review/${encodeURIComponent(runId)}`)
      setData(payload.state)
      setShowNew(false)
      setNote('')
      setTexts({})
      const stages = payload.state.stages || []
      if (!stages.some((item) => item.key === stageKey)) setStageKey('asr')
    } catch (error) {
      setMsg(String(error.message || error))
    }
  }

  useEffect(() => { void refreshList() }, [])
  useEffect(() => {
    if (!data) return undefined
    const running = (data.stages || []).some((item) => item.status === 'running')
    if (!running) return undefined
    const timer = setTimeout(() => { void openRun(data.runId) }, 2500)
    return () => clearTimeout(timer)
  }, [data])

  const stage = (data?.stages || []).find((item) => item.key === stageKey) || (data?.stages || [])[0]

  useEffect(() => {
    if (!stage) return
    setNote(stage.note || '')
    const need = (stage.artifacts || []).find((file) => /\.(srt|md|json|txt)$/i.test(String(file)))
    if (!need || texts[stage.key]) return
    fetch(`${API}/review-file?runId=${encodeURIComponent(data.runId)}&path=${encodeURIComponent(need)}`)
      .then((response) => response.text())
      .then((body) => setTexts((prev) => ({ ...prev, [stage.key]: body })))
      .catch(() => {})
  }, [stageKey, data])

  const runStage = async () => {
    if (!data || !stage) return
    setBusy(stage.key)
    setMsg(`正在跑「${stage.title}」…`)
    try {
      await api(`/review/${encodeURIComponent(data.runId)}/stage`, {
        method: 'POST', body: JSON.stringify({ stage: stage.key })
      })
      setTimeout(() => { void openRun(data.runId); setBusy('') }, 1200)
    } catch (error) {
      setMsg(String(error.message || error))
      setBusy('')
    }
  }

  const sendVerdict = async (verdict) => {
    if (!data || !stage) return
    try {
      const payload = await api(`/review/${encodeURIComponent(data.runId)}/verdict`, {
        method: 'POST', body: JSON.stringify({ stage: stage.key, verdict, note })
      })
      setData(payload.state)
    } catch (error) {
      setMsg(String(error.message || error))
    }
  }

  const resetStage = async () => {
    if (!data || !stage) return
    try {
      const payload = await api(`/review/${encodeURIComponent(data.runId)}/reset`, {
        method: 'POST', body: JSON.stringify({ stage: stage.key })
      })
      setData(payload.state)
      setTexts((prev) => ({ ...prev, [stage.key]: '' }))
    } catch (error) {
      setMsg(String(error.message || error))
    }
  }

  const createRun = async () => {
    if (!form.video) { setMsg('先选源视频'); return }
    try {
      const payload = await api('/review', { method: 'POST', body: JSON.stringify(form) })
      setMsg(`已创建 ${payload.runId}`)
      await refreshList()
      await openRun(payload.runId)
    } catch (error) {
      setMsg(String(error.message || error))
    }
  }

  const pickFile = async (field) => {
    try {
      const result = await api('/choose-files', { method: 'POST', body: JSON.stringify({ multiple: false }) })
      const list = result.paths || result.files || (result.path ? [result.path] : [])
      if (list.length) setForm((prev) => ({ ...prev, [field]: list[0] }))
    } catch (error) {
      setMsg(String(error.message || error))
    }
  }

  const counts = data?.counts || { reviewed: 0, total: 6, withArtifact: 0, inaccurate: 0 }
  const files = stage?.artifacts || []

  return (
    <div className="pane-card">
      <div className="vs-title" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
        <span>审核流 · 六段产物逐个审</span>
        <span style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
          <span className="thint">审核进度 {counts.reviewed}/{counts.total}</span>
          <span className="thint">有产物 {counts.withArtifact}</span>
          <span className="thint">不准确 {counts.inaccurate}</span>
          <button type="button" className="fbtn ghost" onClick={() => setShowNew((value) => !value)}>新建流程</button>
        </span>
      </div>

      {showNew ? (
        <div style={{ display: 'grid', gap: 8, margin: '10px 0', padding: 10, border: '1px solid var(--line)', borderRadius: 8 }}>
          <div style={{ display: 'flex', gap: 8 }}>
            <input style={{ flex: 1 }} placeholder="源视频路径" value={form.video}
              onChange={(event) => setForm({ ...form, video: event.target.value })} />
            <button type="button" className="fbtn ghost" onClick={() => pickFile('video')}>选择</button>
          </div>
          <div style={{ display: 'flex', gap: 8 }}>
            <input style={{ flex: 1 }} placeholder="字幕 SRT（留空 = 走本地 ASR）" value={form.srt}
              onChange={(event) => setForm({ ...form, srt: event.target.value })} />
            <button type="button" className="fbtn ghost" onClick={() => pickFile('srt')}>选择</button>
          </div>
          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
            <input style={{ flex: '1 1 180px' }} placeholder="作品名" value={form.name}
              onChange={(event) => setForm({ ...form, name: event.target.value })} />
            <input style={{ flex: '1 1 120px' }} placeholder="题材" value={form.genre}
              onChange={(event) => setForm({ ...form, genre: event.target.value })} />
            <input style={{ width: 110 }} type="number" value={form.wordCount}
              onChange={(event) => setForm({ ...form, wordCount: Number(event.target.value) || 500 })} />
            <input style={{ flex: '1 1 140px' }} placeholder="口吻（可留空）" value={form.style}
              onChange={(event) => setForm({ ...form, style: event.target.value })} />
            <input style={{ flex: '1 1 140px' }} placeholder="结构手法（可留空）" value={form.technique}
              onChange={(event) => setForm({ ...form, technique: event.target.value })} />
            <label className="thint" style={{ display: 'flex', gap: 4, alignItems: 'center' }}>
              <input type="checkbox" checked={form.vlm}
                onChange={(event) => setForm({ ...form, vlm: event.target.checked })} /> 视觉描述
            </label>
          </div>
          <div>
            <button type="button" className="fbtn" onClick={createRun}>创建</button>
          </div>
        </div>
      ) : null}

      {data ? (
        <div style={{ display: 'grid', gridTemplateColumns: '260px 1fr', gap: 12, marginTop: 10 }}>
          <div style={{ borderRight: '1px solid var(--line)', paddingRight: 10 }}>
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

          <div>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8 }}>
              <div>
                <div style={{ fontWeight: 700 }}>{stage ? `${stage.no}. ${stage.title}` : '—'}</div>
                <div className="thint">{stage ? `${stage.subtitle} · ${REVIEW_STATUS[stage.status] || stage.status}` : ''}
                  {stage?.error ? ` · ${stage.error}` : ''}</div>
              </div>
              <span style={{ display: 'flex', gap: 6 }}>
                <button type="button" className="fbtn ghost" onClick={resetStage}>重置</button>
                <button type="button" className="fbtn" onClick={runStage} disabled={busy === stage?.key || stage?.status === 'running'}>
                  {stage?.status === 'done' ? '重跑此步' : '运行此步'}
                </button>
              </span>
            </div>

            <div style={{ display: 'flex', gap: 8, margin: '10px 0', alignItems: 'flex-start' }}>
              <textarea style={{ flex: 1, minHeight: 54 }} placeholder="审核备注：记录具体错误、遗漏或需要调整的内容"
                value={note} onChange={(event) => setNote(event.target.value)} />
              <span style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                <button type="button" className="fbtn ghost" onClick={() => sendVerdict('pending')}>待审核</button>
                <button type="button" className="fbtn ghost" onClick={() => sendVerdict('accurate')}>✓ 准确</button>
                <button type="button" className="fbtn ghost" onClick={() => sendVerdict('inaccurate')}>✗ 不准确</button>
              </span>
            </div>

            <div style={{ display: 'flex', gap: 4, borderBottom: '1px solid var(--line)' }}>
              {[['artifact', '生成产物'], ['input', '输入参数'], ['summary', '结果摘要'], ['log', '执行日志']].map(([id, label]) => (
                <button key={id} type="button" className="fbtn ghost"
                  style={{ borderBottom: `2px solid ${rtab === id ? 'var(--accent)' : 'transparent'}`, borderRadius: 0 }}
                  onClick={() => setRtab(id)}>{label}</button>
              ))}
            </div>

            <div style={{ marginTop: 10, minHeight: 240 }}>
              {rtab === 'summary' ? (
                Object.keys(stage?.summary || {}).length ? (
                  <div style={{ display: 'grid', gridTemplateColumns: '130px 1fr', gap: '4px 10px', fontSize: 12 }}>
                    {Object.entries(stage.summary).map(([key, value]) => (
                      <React.Fragment key={key}>
                        <span className="thint">{key}</span>
                        <span style={{ wordBreak: 'break-all' }}>{String(value)}</span>
                      </React.Fragment>
                    ))}
                  </div>
                ) : <div className="thint">还没有结果摘要</div>
              ) : null}

              {rtab === 'log' ? (
                <pre style={{ maxHeight: 320, overflow: 'auto', fontSize: 11.5, whiteSpace: 'pre-wrap' }}>
                  {(stage?.log || []).join('\n') || '（无日志）'}
                </pre>
              ) : null}

              {rtab === 'input' ? (
                <div style={{ display: 'grid', gridTemplateColumns: '130px 1fr', gap: '4px 10px', fontSize: 12 }}>
                  {[['源视频', data.video], ['字幕', data.srt || '（走 ASR）'], ['作品名', data.name],
                    ['题材', data.genre], ['字数', data.wordCount], ['口吻', data.style || '默认'],
                    ['结构手法', data.technique || '默认'], ['视觉描述', data.vlm ? '开' : '关'],
                    ['人物事实卡', data.useFacts ? '开' : '关'], ['runId', data.runId]].map(([key, value]) => (
                      <React.Fragment key={key}>
                        <span className="thint">{key}</span>
                        <span style={{ wordBreak: 'break-all' }}>{String(value ?? '')}</span>
                      </React.Fragment>
                    ))}
                </div>
              ) : null}

              {rtab === 'artifact' ? (
                files.length ? (
                  <div style={{ display: 'grid', gap: 8 }}>
                    {files.map((file) => {
                      const name = String(file).split(/[\\/]/).pop()
                      const url = `${API}/review-file?runId=${encodeURIComponent(data.runId)}&path=${encodeURIComponent(file)}`
                      if (/\.(png|jpe?g|webp)$/i.test(name)) {
                        return <img key={file} src={url} alt={name} style={{ maxWidth: '100%', borderRadius: 8 }} />
                      }
                      if (/\.mp4$/i.test(name)) {
                        return <video key={file} src={url} controls style={{ width: '100%', borderRadius: 8 }} />
                      }
                      if (!/\.[a-z0-9]+$/i.test(name)) {
                        return <div key={file} className="thint">目录：{name}（抽帧 {stage?.summary?.['抽帧'] || '—'} 张）</div>
                      }
                      return (
                        <div key={file}>
                          <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
                            <b style={{ fontSize: 12 }}>{name}</b>
                            <a className="thint" href={url} target="_blank" rel="noreferrer">打开</a>
                          </div>
                          <pre style={{ maxHeight: 240, overflow: 'auto', fontSize: 11.5, whiteSpace: 'pre-wrap' }}>
                            {String(texts[stage?.key] || '').slice(0, 8000) || '读取中…'}
                          </pre>
                        </div>
                      )
                    })}
                  </div>
                ) : <div className="thint">当前步骤没有可用产物</div>
              ) : null}
            </div>
          </div>
        </div>
      ) : (
        <div className="thint" style={{ marginTop: 12 }}>
          还没有流程：点右上「新建流程」，选源视频（字幕可留空走本地 ASR），然后从第 1 步开始逐个跑。
        </div>
      )}

      {msg ? <div className="thint" style={{ marginTop: 8 }}>{msg}</div> : null}
      {runs.length > 1 ? (
        <div className="thint" style={{ marginTop: 8 }}>
          历史：{runs.slice(0, 6).map((run) => (
            <button key={run.runId} type="button" className="fbtn ghost"
              style={{ marginRight: 6, padding: '2px 8px', fontSize: 11 }}
              onClick={() => openRun(run.runId)}>
              {run.runId}（{run.reviewed}/{run.total}）
            </button>
          ))}
        </div>
      ) : null}
    </div>
  )
}

'''
if component_anchor not in text:
    raise SystemExit("找不到 Artifacts 锚点")
text = text.replace(component_anchor, component + component_anchor, 1)

MAIN.write_text(text, encoding="utf-8")
print("main.jsx 已加审核流页签 + ReviewPage")
