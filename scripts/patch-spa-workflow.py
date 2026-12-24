"""镜头表改名 02-shots.json；面板改成「工作流」：去审核按钮/备注、加文案风格、绑定当前项目。"""

from __future__ import annotations

import pathlib

PIPE = pathlib.Path(__file__).resolve().parents[1] / 'pipeline/review_flow.py'
text = PIPE.read_text(encoding="utf-8")
text = text.replace('out / "03-shots.json"', 'out / "02-shots.json"')
PIPE.write_text(text, encoding="utf-8")
print("镜头表已改名 02-shots.json")

MAIN = pathlib.Path(__file__).resolve().parents[1] / 'web/src/main.jsx'
ui = MAIN.read_text(encoding="utf-8")

# 1) 页签名与标题
ui = ui.replace("['review', '审核流'],", "['review', '工作流'],")
ui = ui.replace("审核流 · 六段产物逐个审", "工作流 · 六步流水线")
ui = ui.replace("审核流渲染出错", "工作流渲染出错")
ui = ui.replace("点右上「新建流程」，选源视频（字幕可留空走本地 ASR），然后从第 1 步开始逐个跑。",
                "还没有这个项目的工作流：点右上「新建流程」，会读取当前项目的素材。")
ui = ui.replace("还没有流程：点右上「新建流程」，选源视频（字幕可留空走本地 ASR），然后从第 1 步开始逐个跑。",
                "还没有这个项目的工作流：点右上「新建流程」，会读取当前项目的素材。")

# 2) 去掉审核按钮 + 备注框（整块替换成「运行/重跑」提示行）
old_verdict = """            <div style={{ display: 'flex', gap: 8, margin: '10px 0', alignItems: 'flex-start' }}>
              <textarea style={{ flex: 1, minHeight: 54 }} placeholder="审核备注：记录具体错误、遗漏或需要调整的内容"
                value={note} onChange={(event) => setNote(event.target.value)} />
              <span style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                <button type="button" className="fbtn ghost" onClick={() => sendVerdict('pending')}>待审核</button>
                <button type="button" className="fbtn ghost" onClick={() => sendVerdict('accurate')}>✓ 准确</button>
                <button type="button" className="fbtn ghost" onClick={() => sendVerdict('inaccurate')}>✗ 不准确</button>
              </span>
            </div>"""
new_verdict = """            <div style={{ display: 'flex', gap: 8, margin: '10px 0', alignItems: 'center' }}>
              <span className="thint">
                {stage?.status === 'running' ? '正在跑，进度见上方进度条' :
                  stage?.status === 'done' ? '这一步已完成，不满意就点「重跑此步」' : '还没跑：点右上「运行此步」'}
              </span>
            </div>"""
if old_verdict in ui:
    ui = ui.replace(old_verdict, new_verdict, 1)
    print("已去掉审核按钮与备注框")
else:
    print("审核按钮块未命中")

# 3) 计数器只保留「完成 / 有产物」
ui = ui.replace("""          <span className="thint">审核进度 {counts.reviewed}/{counts.total}</span>
          <span className="thint">有产物 {counts.withArtifact}</span>
          <span className="thint">不准确 {counts.inaccurate}</span>""",
                """          <span className="thint">完成 {counts.withArtifact}/{counts.total}</span>""")

# 4) 文案风格选择器（进度条下方一行），运行时传给 copy
old_style_anchor = """      {showNew ? ("""
new_style_anchor = """      <div style={{ display: 'flex', gap: 10, alignItems: 'center', flexWrap: 'wrap', margin: '10px 0 4px' }}>
        <span className="thint">解说文案风格</span>
        {['悬念钩子', '毒舌吐槽', '快节奏高潮', '温情叙事', '冷峻纪实', '第一人称沉浸'].map((style) => {
          const on = form.styles.includes(style)
          return (
            <label key={style} className="thint" style={{
              display: 'flex', gap: 4, alignItems: 'center', padding: '2px 8px',
              border: `1px solid ${on ? 'var(--accent)' : 'var(--line)'}`, borderRadius: 999,
              cursor: 'pointer', background: on ? 'rgba(79,140,255,.12)' : 'transparent'
            }}>
              <input type="checkbox" checked={on} style={{ display: 'none' }}
                onChange={() => setForm({
                  ...form,
                  styles: on ? form.styles.filter((item) => item !== style) : [...form.styles, style]
                })} /> {style}
            </label>
          )
        })}
        <span className="thint">（选中几种就出几版；第 6 步按这里的风格生成）</span>
      </div>

      {showNew ? ("""
if old_style_anchor in ui:
    ui = ui.replace(old_style_anchor, new_style_anchor, 1)
    print("已加文案风格选择器")
else:
    print("风格选择器未命中")

# 5) 跑 copy 时把选中的风格带上
old_run = """      await api(`/review/${encodeURIComponent(data.runId)}/stage`, {
        method: 'POST', body: JSON.stringify({ stage: stage.key })
      })"""
new_run = """      const payload = { stage: stage.key }
      if (stage.key === 'copy') payload.params = { styles: form.styles }
      await api(`/review/${encodeURIComponent(data.runId)}/stage`, {
        method: 'POST', body: JSON.stringify(payload)
      })"""
if old_run in ui:
    ui = ui.replace(old_run, new_run, 1)
    print("copy 会带上选中风格")

# 6) 列表只认当前项目的工作流
old_list = """      const payload = await api('/review')
      setRuns(payload.runs || [])
      if (!data && (payload.runs || []).length) void openRun(payload.runs[0].runId)"""
new_list = """      const payload = await api('/review')
      const rows = payload.runs || []
      setRuns(rows)
      const mine = projectId ? rows.find((run) => run.projectId === projectId) : null
      if (mine && (!data || data.runId !== mine.runId)) void openRun(mine.runId)
      if (!mine && data && projectId && data.projectId && data.projectId !== projectId) setData(null)"""
if old_list in ui:
    ui = ui.replace(old_list, new_list, 1)
    print("列表已按当前项目过滤")

# 7) 新建流程卡片去掉「字数/开关」以外的旧文案，说明改成读当前项目素材
ui = ui.replace("项目：<b>{projectName || '（未选）'}</b> · 素材 {materials?.length || 0} 个",
                "当前项目：<b>{projectName || '（未选）'}</b> · 素材 {materials?.length || 0} 个")

MAIN.write_text(ui, encoding="utf-8")
print("面板已改")
