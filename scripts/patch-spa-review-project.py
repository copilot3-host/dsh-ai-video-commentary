"""SPA 端：审核流改成项目视角（不再输入视频/字幕），第 6 步多风格 + 「用这份开渲」。"""

from __future__ import annotations

import pathlib

MAIN = pathlib.Path(__file__).resolve().parents[1] / 'web/src/main.jsx'
text = MAIN.read_text(encoding="utf-8")


def sub(old: str, new: str, label: str) -> None:
    global text
    if old not in text:
        print(f"MISS {label}")
        return
    text = text.replace(old, new, 1)
    print(f"patched {label}")


# 1) 组件签名 + 项目上下文
sub(
    "function ReviewPage({ api, API }) {",
    "function ReviewPage({ api, API, projectId, projectName, materials, config, onRender }) {",
    "signature",
)

# 2) 表单只留风格/字数/开关
sub(
    """  const [form, setForm] = useState({
    video: '', srt: '', name: '', genre: '', wordCount: 500,
    style: '', technique: '', vlm: true, sceneThreshold: 0.3
  })""",
    """  const [form, setForm] = useState({
    wordCount: 500, styles: ['悬念钩子', '毒舌吐槽', '快节奏高潮'], vlm: true, useFacts: true, sceneThreshold: 0.3
  })
  const [variants, setVariants] = useState([])""",
    "form-state",
)

# 3) createRun 走 projectId + styles
sub(
    """  const createRun = async () => {
    if (!form.video) { setMsg('先选源视频'); return }
    try {
      const payload = await api('/review', { method: 'POST', body: JSON.stringify(form) })""",
    """  const createRun = async () => {
    if (!projectId) { setMsg('先在上面的项目里选/建一个项目（素材页扫描）'); return }
    try {
      const payload = await api('/review', {
        method: 'POST',
        body: JSON.stringify({ ...form, projectId })
      })""",
    "create-run",
)

# 4) 新建表单 UI 换成项目卡片
old_form_start = """      {showNew ? (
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
      ) : null}"""
new_form = """      {showNew ? (
        <div style={{ display: 'grid', gap: 8, margin: '10px 0', padding: 10, border: '1px solid var(--line)', borderRadius: 8 }}>
          <div className="thint">
            项目：<b>{projectName || '（未选）'}</b> · 素材 {materials?.length || 0} 个
            {(!materials || !materials.length) ? ' → 先去「素材」页扫描/添加文件' : '（第 1 步会逐集转录）'}
          </div>
          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
            <span className="thint">解说字数</span>
            <input style={{ width: 100 }} type="number" value={form.wordCount}
              onChange={(event) => setForm({ ...form, wordCount: Number(event.target.value) || 500 })} />
            <label className="thint" style={{ display: 'flex', gap: 4, alignItems: 'center' }}>
              <input type="checkbox" checked={form.vlm}
                onChange={(event) => setForm({ ...form, vlm: event.target.checked })} /> 视觉描述（第4步）
            </label>
            <label className="thint" style={{ display: 'flex', gap: 4, alignItems: 'center' }}>
              <input type="checkbox" checked={form.useFacts}
                onChange={(event) => setForm({ ...form, useFacts: event.target.checked })} /> 人物/事件事实卡（第5步）
            </label>
          </div>
          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
            <span className="thint">第6步出这些风格的文案：</span>
            {['悬念钩子', '毒舌吐槽', '快节奏高潮', '温情叙事', '冷峻纪实', '第一人称沉浸'].map((style) => {
              const on = form.styles.includes(style)
              return (
                <label key={style} className="thint" style={{ display: 'flex', gap: 4, alignItems: 'center' }}>
                  <input type="checkbox" checked={on} onChange={() => setForm({
                    ...form,
                    styles: on ? form.styles.filter((item) => item !== style) : [...form.styles, style]
                  })} /> {style}
                </label>
              )
            })}
          </div>
          <div>
            <button type="button" className="fbtn" onClick={createRun} disabled={!projectId || !(materials || []).length}>
              创建审核流
            </button>
          </div>
        </div>
      ) : null}"""
sub(old_form_start, new_form, "form-ui")

# 5) 第6步：多风格卡片 + 用这份开渲
old_artifact = """              {rtab === 'artifact' ? ("""
new_artifact = """              {rtab === 'artifact' && stage?.key === 'copy' ? (
                <div style={{ display: 'grid', gap: 8, marginBottom: 10 }}>
                  {variants.map((item) => (
                    <div key={item.key} style={{ border: '1px solid var(--line)', borderRadius: 8, padding: 10 }}>
                      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8 }}>
                        <b style={{ fontSize: 12.5 }}>{item.style} · {item.chars} 字 · {item.sentences} 句</b>
                        <button type="button" className="fbtn" disabled={!projectId}
                          onClick={async () => {
                            try {
                              const result = await api(`/review/${encodeURIComponent(data.runId)}/apply`, {
                                method: 'POST', body: JSON.stringify({ style: item.style })
                              })
                              setMsg(`已写入 script_review.json（${result.style}，${result.lines} 句）→ 正在开渲`)
                              if (onRender) onRender('render-from-review')
                            } catch (error) {
                              setMsg(String(error.message || error))
                            }
                          }}>用这份开渲</button>
                      </div>
                      <div className="thint" style={{ marginTop: 6 }}>{item.opening}</div>
                      <pre style={{ maxHeight: 160, overflow: 'auto', fontSize: 11.5, whiteSpace: 'pre-wrap' }}>{item.text}</pre>
                    </div>
                  ))}
                </div>
              ) : null}

              {rtab === 'artifact' ? ("""
sub(old_artifact, new_artifact, "artifact-variants")

# 6) 第6步跑完后加载 variants
sub(
    """      const payload = await api(`/review/${encodeURIComponent(runId)}`)
      setData(payload.state)""",
    """      const payload = await api(`/review/${encodeURIComponent(runId)}`)
      setData(payload.state)
      const copyStage = (payload.state.stages || []).find((item) => item.key === 'copy')
      const manifest = (copyStage?.artifacts || []).find((file) => /06-copy\\.json$/i.test(String(file)))
      if (manifest) {
        fetch(`${API}/review-file?runId=${encodeURIComponent(runId)}&path=${encodeURIComponent(manifest)}`)
          .then((response) => response.json())
          .then((list) => setVariants(Array.isArray(list) ? list : []))
          .catch(() => {})
      } else {
        setVariants([])
      }""",
    "load-variants",
)

# 7) 去掉不再使用的 pickFile（保留也无害，但避免 lint 噪音）
text = text.replace("""  const pickFile = async (field) => {
    try {
      const result = await api('/choose-files', { method: 'POST', body: JSON.stringify({ multiple: false }) })
      const list = result.paths || result.files || (result.path ? [result.path] : [])
      if (list.length) setForm((prev) => ({ ...prev, [field]: list[0] }))
    } catch (error) {
      setMsg(String(error.message || error))
    }
  }

""", "", 1)

# 8) App 传入项目上下文
sub(
    """        {tab === 'review' ? <ReviewPage api={api} API={API} /> : null}""",
    """        {tab === 'review' ? (
          <ReviewPage
            api={api}
            API={API}
            projectId={project?.id || flow.projectId || ''}
            projectName={project?.name || ''}
            materials={materials}
            config={config}
            onRender={(mode) => startRun(mode)}
          />
        ) : null}""",
    "app-props",
)

MAIN.write_text(text, encoding="utf-8")
print("main.jsx 已改成项目视角")
