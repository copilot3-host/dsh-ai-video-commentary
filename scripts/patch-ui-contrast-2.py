"""优化两处看不清：① 项目下拉白底黑字 → 深色 + 短标签；② 解说字数输入框太窄/数字发暗。"""

from __future__ import annotations

import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]

# ── 1) 全局：select/option/input 深色（原生控件在深色主题下会渲染成白底） ──
CSS = ROOT / "web" / "src" / "styles.css"
css = CSS.read_text(encoding="utf-8")
if "select option" not in css:
    css += """

/* 深色主题下原生下拉/输入框不跟随，手动压成暗色 */
select {
  background: #1a1d24;
  color: #e6e8ee;
  border: 1px solid var(--line);
  border-radius: 6px;
  padding: 3px 6px;
  color-scheme: dark;
}
select option {
  background: #1a1d24;
  color: #e6e8ee;
}
select:focus,
input:focus,
textarea:focus {
  outline: 1px solid var(--accent);
  outline-offset: 1px;
}
input[type="number"],
input[type="text"],
textarea {
  color: #e6e8ee;
  background: #1a1d24;
  border: 1px solid var(--line);
  border-radius: 6px;
  padding: 4px 8px;
  font-size: 13px;
}
input[type="number"]::-webkit-outer-spin-button,
input[type="number"]::-webkit-inner-spin-button {
  opacity: 0.55;
}
"""
    CSS.write_text(css, encoding="utf-8")
    print("styles.css：下拉/输入框深色样式已加")

# ── 2) 项目下拉：深色 + 截断项目名 + 短 id 后缀 + 显示条数 ────────────────
MAIN = ROOT / "web" / "src" / "main.jsx"
ui = MAIN.read_text(encoding="utf-8")

old_select = """              <select value={pickedId} onChange={(event) => setPickedId(event.target.value)}
                style={{ maxWidth: 260, padding: '2px 6px', fontSize: 12 }}>
                <option value="">选择项目…</option>
                {projects.map((item) => (
                  <option key={item.id} value={item.id}>{item.name || item.id}</option>
                ))}
              </select>"""
new_select = """              <select value={pickedId} onChange={(event) => setPickedId(event.target.value)}
                style={{ maxWidth: 320, minWidth: 200, fontSize: 12.5, padding: '4px 8px' }}
                title={projects.find((item) => item.id === pickedId)?.id || ''}>
                <option value="">选择项目…（共 {projects.length} 个）</option>
                {projects.map((item) => {
                  const rawName = String(item.name || item.id)
                  const short = rawName.length > 18 ? rawName.slice(0, 18) + '…' : rawName
                  const suffix = String(item.id || '').split('-').pop().slice(-6)
                  return (
                    <option key={item.id} value={item.id} style={{ background: '#1a1d24', color: '#e6e8ee' }}>
                      {short} · {suffix}
                    </option>
                  )
                })}
              </select>"""
if old_select not in ui:
    raise SystemExit("找不到项目 select")
ui = ui.replace(old_select, new_select, 1)

# ── 3) 解说字数：加宽 + 单位 + 大字号 ────────────────────────────────────
old_count = """              <span className="thint">解说字数</span>
              <input style={{ width: 100 }} type="number" value={form.wordCount}
                onChange={(event) => setForm({ ...form, wordCount: Number(event.target.value) || 500 })} />"""
new_count = """              <span className="thint">解说字数</span>
              <span style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
                <input
                  style={{ width: 96, fontSize: 14, fontWeight: 600, textAlign: 'right' }}
                  type="number" min={120} max={3000} step={50}
                  value={form.wordCount}
                  onChange={(event) => setForm({ ...form, wordCount: Number(event.target.value) || 500 })} />
                <span className="thint" style={{ fontSize: 12 }}>字 ≈ {Math.round(form.wordCount / 4.06)} 秒</span>
              </span>"""
if old_count not in ui:
    raise SystemExit("找不到解说字数输入")
ui = ui.replace(old_count, new_count, 1)

MAIN.write_text(ui, encoding="utf-8")
print("面板：项目下拉 + 解说字数 已改")
