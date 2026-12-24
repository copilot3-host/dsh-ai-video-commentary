"""按真实缩进替换：项目下拉（10 空格）+ 解说字数（12 空格）。"""

from __future__ import annotations

import pathlib

MAIN = pathlib.Path(__file__).resolve().parents[1] / 'web/src/main.jsx'
ui = MAIN.read_text(encoding="utf-8")

# ── 项目下拉：10 空格缩进 ─────────────────────────────────────────────────
old_select = (
    "          <select value={pickedId} onChange={(event) => setPickedId(event.target.value)}\n"
    "            style={{ maxWidth: 260, padding: '2px 6px', fontSize: 12 }}>\n"
    '            <option value="">选择项目…</option>\n'
    "            {projects.map((item) => (\n"
    "              <option key={item.id} value={item.id}>{item.name || item.id}</option>\n"
    "            ))}\n"
    "          </select>"
)
new_select = (
    "          <select value={pickedId} onChange={(event) => setPickedId(event.target.value)}\n"
    "            style={{ maxWidth: 330, minWidth: 210, fontSize: 12.5, padding: '4px 8px' }}\n"
    "            title={projects.find((item) => item.id === pickedId)?.id || ''}>\n"
    '            <option value="">选择项目…（共 {projects.length} 个）</option>\n'
    "            {projects.map((item) => {\n"
    "              const rawName = String(item.name || item.id)\n"
    "              const short = rawName.length > 18 ? rawName.slice(0, 18) + '…' : rawName\n"
    "              const suffix = String(item.id || '').split('-').pop().slice(-6)\n"
    "              return (\n"
    "                <option key={item.id} value={item.id}\n"
    "                  style={{ background: '#1a1d24', color: '#e6e8ee' }}>\n"
    "                  {short} · {suffix}\n"
    "                </option>\n"
    "              )\n"
    "            })}\n"
    "          </select>"
)
if old_select not in ui:
    raise SystemExit("项目 select 仍未命中")
ui = ui.replace(old_select, new_select, 1)
print("项目下拉已改（深色 + 截断 + 后缀 + 总数）")

# ── 解说字数：12 空格缩进 ────────────────────────────────────────────────
old_count = (
    '            <span className="thint">解说字数</span>\n'
    "            <input style={{ width: 100 }} type=\"number\" value={form.wordCount}\n"
    "              onChange={(event) => setForm({ ...form, wordCount: Number(event.target.value) || 500 })} />"
)
new_count = (
    '            <span className="thint">解说字数</span>\n'
    "            <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>\n"
    "              <input\n"
    "                style={{ width: 104, fontSize: 14, fontWeight: 600, textAlign: 'right' }}\n"
    "                type=\"number\" min={120} max={3000} step={50}\n"
    "                value={form.wordCount}\n"
    "                onChange={(event) => setForm({ ...form, wordCount: Number(event.target.value) || 500 })} />\n"
    '              <span className="thint" style={{ fontSize: 12 }}>字 ≈ {Math.round(form.wordCount / 4.06)} 秒</span>\n'
    "            </span>"
)
if old_count not in ui:
    raise SystemExit("解说字数仍未命中")
ui = ui.replace(old_count, new_count, 1)
print("解说字数输入已改（加宽 + 加粗 + 秒数换算）")

MAIN.write_text(ui, encoding="utf-8")
