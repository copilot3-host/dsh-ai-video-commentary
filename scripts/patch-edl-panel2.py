"""按行号插入「文案↔画面」面板（不依赖字符串锚点）。"""
from __future__ import annotations

import pathlib

P = pathlib.Path(__file__).resolve().parents[1] / 'web/src/main.jsx'
lines = P.read_text(encoding="utf-8").splitlines()

if any("edlOpen" in line for line in lines):
    print("面板已存在")
    raise SystemExit(0)

# 1) 状态声明
state_idx = next(i for i, line in enumerate(lines) if "const [asrOk, setAsrOk] = useState(null)" in line)
lines.insert(state_idx + 1, "  const [edlRows, setEdlRows] = useState([])")
lines.insert(state_idx + 2, "  const [edlOpen, setEdlOpen] = useState(false)")

# 2) 面板：插在带 {msg ? 的那一行之前
msg_idx = next(i for i, line in enumerate(lines) if "{msg ?" in line)
indent = " " * (len(lines[msg_idx]) - len(lines[msg_idx].lstrip()))

panel = f'''{indent}<div style={{{{ display: 'grid', gap: 6, marginTop: 8 }}}}>
{indent}  <button type="button" className="fbtn ghost" style={{{{ justifySelf: 'start' }}}} onClick={{async () => {{
{indent}    if (!pickedId) return setMsg('先选项目')
{indent}    if (edlOpen) {{ setEdlOpen(false); return }}
{indent}    try {{
{indent}      const data = await api(`/projects/${{encodeURIComponent(pickedId)}}/edl`)
{indent}      setEdlRows(data.rows || [])
{indent}      setEdlOpen(true)
{indent}    }} catch (error) {{ setMsg(String(error.message || error)) }}
{indent}  }}}}>{{edlOpen ? '收起 文案↔画面' : '查看 文案↔画面'}}</button>
{indent}  {{edlOpen ? (
{indent}    <div style={{{{ maxHeight: 260, overflow: 'auto', border: '1px solid var(--line)', borderRadius: 8 }}}}>
{indent}      {{edlRows.slice(0, 60).map((row) => (
{indent}        <div key={{row.index}} style={{{{ display: 'flex', gap: 8, alignItems: 'center', padding: '4px 8px', borderBottom: '1px solid var(--line)', fontSize: 12 }}}}>
{indent}          <span className="thint" style={{{{ width: 44 }}}}>{{row.kind === 'hook' ? '钩子' : row.kind === 'original' ? '原声' : '解说'}}</span>
{indent}          <span className="thint" style={{{{ width: 150 }}}}>{{row.material}} @ {{row.start.toFixed(1)}}s</span>
{indent}          <span style={{{{ flex: 1, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}}}>{{row.text || '（原片原声）'}}</span>
{indent}          <button type="button" className="mini" onClick={{async () => {{
{indent}            try {{
{indent}              const r = await api(`/projects/${{encodeURIComponent(pickedId)}}/edl`, {{ method: 'POST', body: JSON.stringify({{ index: row.index, delta: -1 }}) }})
{indent}              setEdlRows((prev) => prev.map((item) => item.index === row.index ? {{ ...item, start: r.start }} : item))
{indent}            }} catch (error) {{ setMsg(String(error.message || error)) }}
{indent}          }}}}>◀</button>
{indent}          <button type="button" className="mini" onClick={{async () => {{
{indent}            try {{
{indent}              const r = await api(`/projects/${{encodeURIComponent(pickedId)}}/edl`, {{ method: 'POST', body: JSON.stringify({{ index: row.index, delta: 1 }}) }})
{indent}              setEdlRows((prev) => prev.map((item) => item.index === row.index ? {{ ...item, start: r.start }} : item))
{indent}            }} catch (error) {{ setMsg(String(error.message || error)) }}
{indent}          }}}}>▶</button>
{indent}        </div>
{indent}      ))}}
{indent}    </div>
{indent}  ) : null}}
{indent}</div>
'''.splitlines()

lines[msg_idx:msg_idx] = panel
P.write_text("\n".join(lines) + "\n", encoding="utf-8")
print(f"面板已插入（插在 {msg_idx + 1} 行前，共 {len(panel)} 行）")
