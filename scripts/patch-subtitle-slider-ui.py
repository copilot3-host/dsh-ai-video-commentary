"""只改面板：字号 Seg → 左右滑杆（带实时预览与像素换算）。"""

from __future__ import annotations

import pathlib

MAIN = pathlib.Path(__file__).resolve().parents[1] / 'web/src/main.jsx'
ui = MAIN.read_text(encoding="utf-8")

if 'aria-label="字幕字号"' in ui:
    print("已改过，跳过")
    raise SystemExit(0)

old = '''              <div className="frow">
                <label>字号</label>
                <Seg
                  value={config.subtitle.size}
                  onChange={(value) => setSub({ size: value })}
                  options={SUB_SIZES.map(([id, label]) => [id, label])}
                />
              </div>'''
if old not in ui:
    raise SystemExit("找不到字号 Seg 段")

new = '''              <div className="frow" style={{ alignItems: 'flex-start' }}>
                <label>字号</label>
                <div style={{ flex: 1, display: 'grid', gap: 6 }}>
                  <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
                    <span className="thint" style={{ fontSize: 11 }}>小</span>
                    <input
                      type="range"
                      min="0.03" max="0.14" step="0.002"
                      value={Number(config.subtitle?.ratio ?? 0.072)}
                      onChange={(event) => setSub({ ratio: Number(event.target.value) })}
                      style={{ flex: 1, accentColor: 'var(--accent)' }}
                      aria-label="字幕字号"
                    />
                    <span className="thint" style={{ fontSize: 11 }}>大</span>
                    <span className="thint" style={{ minWidth: 104, textAlign: 'right' }}>
                      {Math.round(1920 * Number(config.subtitle?.ratio ?? 0.072))}px · 竖屏
                    </span>
                  </div>
                  <div style={{
                    padding: '8px 10px', border: '1px dashed var(--line)', borderRadius: 8,
                    textAlign: 'center', background: 'rgba(255,255,255,.03)'
                  }}>
                    <span style={{
                      fontWeight: 700,
                      fontSize: Math.max(12, Math.min(40, Number(config.subtitle?.ratio ?? 0.072) * 300)),
                      color: config.subtitle?.color || '#FFD75E',
                      textShadow: '1px 1px 0 #000, -1px -1px 0 #000, 1px -1px 0 #000, -1px 1px 0 #000'
                    }}>
                      她拿出三千万，姜小姐笑了
                    </span>
                  </div>
                  <span className="thint" style={{ fontSize: 11 }}>
                    左拖变小 / 右拖变大；像素按 1080×1920 竖屏换算，横屏等比（实际渲染按成片高度）
                  </span>
                </div>
              </div>'''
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
print("面板：字号滑杆已插入")
