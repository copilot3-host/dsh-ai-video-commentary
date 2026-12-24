"""按真实缩进（16 空格）替换字号 Seg 为滑杆。"""

from __future__ import annotations

import pathlib

MAIN = pathlib.Path(__file__).resolve().parents[1] / 'web/src/main.jsx'
ui = MAIN.read_text(encoding="utf-8")

if 'aria-label="字幕字号"' in ui:
    print("已改过")
    raise SystemExit(0)

I = " " * 16
old = (
    I + '<div className="frow">\n'
    + I + '  <label>字号</label>\n'
    + I + '  <Seg\n'
    + I + '    value={config.subtitle.size}\n'
    + I + '    onChange={(value) => setSub({ size: value })}\n'
    + I + '    options={SUB_SIZES.map(([id, label]) => [id, label])}\n'
    + I + '  />\n'
    + I + '</div>'
)
if old not in ui:
    raise SystemExit("仍然找不到 Seg 段")

new = (
    I + '<div className="frow" style={{ alignItems: \'flex-start\' }}>\n'
    + I + '  <label>字号</label>\n'
    + I + '  <div style={{ flex: 1, display: \'grid\', gap: 6 }}>\n'
    + I + '    <div style={{ display: \'flex\', gap: 8, alignItems: \'center\' }}>\n'
    + I + '      <span className="thint" style={{ fontSize: 11 }}>小</span>\n'
    + I + '      <input\n'
    + I + '        type="range"\n'
    + I + '        min="0.03" max="0.14" step="0.002"\n'
    + I + '        value={Number(config.subtitle?.ratio ?? 0.072)}\n'
    + I + '        onChange={(event) => setSub({ ratio: Number(event.target.value) })}\n'
    + I + '        style={{ flex: 1, accentColor: \'var(--accent)\' }}\n'
    + I + '        aria-label="字幕字号"\n'
    + I + '      />\n'
    + I + '      <span className="thint" style={{ fontSize: 11 }}>大</span>\n'
    + I + '      <span className="thint" style={{ minWidth: 104, textAlign: \'right\' }}>\n'
    + I + '        {Math.round(1920 * Number(config.subtitle?.ratio ?? 0.072))}px · 竖屏\n'
    + I + '      </span>\n'
    + I + '    </div>\n'
    + I + '    <div style={{\n'
    + I + '      padding: \'8px 10px\', border: \'1px dashed var(--line)\', borderRadius: 8,\n'
    + I + '      textAlign: \'center\', background: \'rgba(255,255,255,.03)\'\n'
    + I + '    }}>\n'
    + I + '      <span style={{\n'
    + I + '        fontWeight: 700,\n'
    + I + '        fontSize: Math.max(12, Math.min(40, Number(config.subtitle?.ratio ?? 0.072) * 300)),\n'
    + I + '        color: config.subtitle?.color || \'#FFD75E\',\n'
    + I + '        textShadow: \'1px 1px 0 #000, -1px -1px 0 #000, 1px -1px 0 #000, -1px 1px 0 #000\'\n'
    + I + '      }}>\n'
    + I + '        她拿出三千万，姜小姐笑了\n'
    + I + '      </span>\n'
    + I + '    </div>\n'
    + I + '    <span className="thint" style={{ fontSize: 11 }}>\n'
    + I + '      左拖变小 / 右拖变大；像素按 1080×1920 竖屏换算，横屏等比（实际渲染按成片高度）\n'
    + I + '    </span>\n'
    + I + '  </div>\n'
    + I + '</div>'
)
ui = ui.replace(old, new, 1)

old_prev = "const ratio = (SUB_SIZES.find(([id]) => id === subtitle.size) || SUB_SIZES[1])[2]"
new_prev = "const ratio = Number(subtitle.ratio ?? (SUB_SIZES.find(([id]) => id === subtitle.size) || SUB_SIZES[1])[2])"
if old_prev in ui:
    ui = ui.replace(old_prev, new_prev, 1)

ui = ui.replace(
    "subtitle: { color: '#FFD75E', size: 'large', outline: 4, position: 'bottom', maxChars: 14 }",
    "subtitle: { color: '#FFD75E', size: 'large', outline: 4, position: 'bottom', maxChars: 14, ratio: 0.072 }",
    1,
)
ui = ui.replace(
    "subtitle: { color: '#FFFFFF', size: 'large', outline: 3, position: 'bottom', maxChars: 16 }",
    "subtitle: { color: '#FFFFFF', size: 'large', outline: 3, position: 'bottom', maxChars: 16, ratio: 0.072 }",
    1,
)

MAIN.write_text(ui, encoding="utf-8")
print("面板：字号滑杆已插入（16 空格缩进匹配）")
