"""给「文案匹配画面」加一个可查看/微调的接口（对标智剪那种"文案行 ↔ 画面"面板）。

后端：
    GET  /api/ai-video/projects/:id/edl          → 返回 EDL 行（文案 + 素材名 + 时间码）
    POST /api/ai-video/projects/:id/edl          → {index, delta} 把该行画面整体前/后挪
前端：工作流页加一个折叠面板，列出前 40 行，每行两个按钮 ◀ ▶（±1s）。
"""

from __future__ import annotations

import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]

# ── 1) 宿主路由 ──────────────────────────────────────────────────────────
HOST = ROOT / "dsh" / "index.js"
js = HOST.read_text(encoding="utf-8")

if "/edl" in js:
    print("宿主已有 edl 路由")
else:
    route = '''
    // ── 文案 ↔ 画面对照 / 微调 ────────────────────────────────────────────
    if (path === `${PREFIX}/projects/${id}/edl` && method === 'GET') {
      const file = join(projectDir(id), 'output', 'edl.json')
      if (!existsSync(file)) return sendJson(res, 404, { ok: false, error: '还没有 EDL，先跑一次匹配' })
      const raw = JSON.parse(await readFile(file, 'utf8'))
      const rows = Array.isArray(raw) ? raw : (raw.edl || [])
      return sendJson(res, 200, {
        ok: true,
        rows: rows.map((row, index) => ({
          index,
          kind: row.kind || '',
          material: String(row.name || basename(String(row.material || ''))),
          start: Number(row.start || 0),
          duration: Number(row.duration || 0),
          timelineStart: Number(row.timelineStart || 0),
          text: String(row.text || '').replace(/\\n/g, ' ')
        }))
      })
    }
    if (path === `${PREFIX}/projects/${id}/edl` && method === 'POST') {
      const body = await readBody(req)
      const file = join(projectDir(id), 'output', 'edl.json')
      if (!existsSync(file)) return sendJson(res, 404, { ok: false, error: '还没有 EDL' })
      const raw = JSON.parse(await readFile(file, 'utf8'))
      const rows = Array.isArray(raw) ? raw : (raw.edl || [])
      const index = Number(body.index)
      const delta = Number(body.delta)
      if (!Number.isInteger(index) || !Number.isFinite(delta) || !rows[index]) {
        return sendJson(res, 400, { ok: false, error: 'index/delta 不合法' })
      }
      const row = rows[index]
      const next = Math.max(0, Number(row.start || 0) + delta)
      row.start = Math.round(next * 1000) / 1000
      row.manualShift = true
      await writeFile(file, JSON.stringify(raw, null, 1), 'utf8')
      return sendJson(res, 200, { ok: true, index, start: row.start })
    }
'''
    anchor = "    if (path === `${PREFIX}/projects/${id}/voice` && method === 'GET') {"
    if anchor not in js:
        raise SystemExit("找不到 voice 路由锚点")
    js = js.replace(anchor, route + "\n" + anchor, 1)
    HOST.write_text(js, encoding="utf-8")
    print("宿主已加 /projects/:id/edl（GET/POST）")

# ── 2) 前端面板 ──────────────────────────────────────────────────────────
MAIN = ROOT / "web" / "src" / "main.jsx"
ui = MAIN.read_text(encoding="utf-8")

if "edlRows" in ui:
    print("面板已有 EDL 面板")
else:
    ui = ui.replace(
        "  const [asrOk, setAsrOk] = useState(null)",
        "  const [asrOk, setAsrOk] = useState(null)\n  const [edlRows, setEdlRows] = useState([])\n  const [edlOpen, setEdlOpen] = useState(false)",
        1,
    )
    # 面板插在「历史：」那一行之前
    anchor = '            {msg ? ('
    if anchor not in ui:
        raise SystemExit("找不到历史块")
    panel = '''          <div style={{ display: 'grid', gap: 6, marginTop: 8 }}>
            <button type="button" className="fbtn ghost" style={{ justifySelf: 'start' }} onClick={async () => {
              if (!pickedId) return setMsg('先选项目')
              if (!edlOpen) {
                try {
                  const data = await api(`/projects/${encodeURIComponent(pickedId)}/edl`)
                  setEdlRows(data.rows || [])
                  setEdlOpen(true)
                } catch (error) {
                  setMsg(String(error.message || error))
                }
              } else {
                setEdlOpen(false)
              }
            }}>{edlOpen ? '收起 文案↔画面' : '查看 文案↔画面'}</button>
            {edlOpen ? (
              <div style={{ maxHeight: 260, overflow: 'auto', border: '1px solid var(--line)', borderRadius: 8 }}>
                {edlRows.slice(0, 60).map((row) => (
                  <div key={row.index} style={{ display: 'flex', gap: 8, alignItems: 'center', padding: '4px 8px', borderBottom: '1px solid var(--line)', fontSize: 12 }}>
                    <span className="thint" style={{ width: 54 }}>{row.kind === 'hook' ? '钩子' : row.kind === 'original' ? '原声' : '解说'}</span>
                    <span className="thint" style={{ width: 150 }}>{row.material} @ {row.start.toFixed(1)}s</span>
                    <span style={{ flex: 1, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{row.text || '（原片原声）'}</span>
                    <button type="button" className="mini" onClick={async () => {
                      try {
                        const r = await api(`/projects/${encodeURIComponent(pickedId)}/edl`, { method: 'POST', body: JSON.stringify({ index: row.index, delta: -1 }) })
                        setEdlRows((prev) => prev.map((item) => item.index === row.index ? { ...item, start: r.start } : item))
                      } catch (error) { setMsg(String(error.message || error)) }
                    }}>◀</button>
                    <button type="button" className="mini" onClick={async () => {
                      try {
                        const r = await api(`/projects/${encodeURIComponent(pickedId)}/edl`, { method: 'POST', body: JSON.stringify({ index: row.index, delta: 1 }) })
                        setEdlRows((prev) => prev.map((item) => item.index === row.index ? { ...item, start: r.start } : item))
                      } catch (error) { setMsg(String(error.message || error)) }
                    }}>▶</button>
                  </div>
                ))}
              </div>
            ) : null}
          </div>

'''
    ui = ui.replace(anchor, panel + anchor, 1)
    MAIN.write_text(ui, encoding="utf-8")
    print("面板已加「文案↔画面」折叠面板")
