"""按 16 空格缩进插入「解说速度」滑钮（语速之后）。"""

from __future__ import annotations

import pathlib

MAIN = pathlib.Path(__file__).resolve().parents[1] / 'web/src/main.jsx'
ui = MAIN.read_text(encoding="utf-8")

if "解说速度" in ui:
    print("已有解说速度滑钮")
    raise SystemExit(0)

I = " " * 16
anchor = (
    I + '<div className="frow">\n'
    + I + '  <label>语速</label>\n'
    + I + '  <Select className="pselect" value={config.rate} onChange={(value) => set({ rate: value })} options={RATES} ariaLabel="语速" />\n'
    + I + '</div>'
)
if anchor not in ui:
    raise SystemExit("找不到语速块（16 空格）")

slider = (
    I + '<div className="frow">\n'
    + I + '  <label>解说速度</label>\n'
    + I + '  <div style={{ flex: 1, display: \'flex\', gap: 8, alignItems: \'center\' }}>\n'
    + I + '    <span className="thint" style={{ fontSize: 11 }}>慢</span>\n'
    + I + '    <input\n'
    + I + '      type="range" min="0.80" max="1.40" step="0.02"\n'
    + I + '      value={Number(config.narrationTempo ?? 1.0)}\n'
    + I + '      onChange={(event) => set({ narrationTempo: Number(event.target.value) })}\n'
    + I + '      style={{ flex: 1, accentColor: \'var(--accent)\' }}\n'
    + I + '      aria-label="解说速度"\n'
    + I + '    />\n'
    + I + '    <span className="thint" style={{ fontSize: 11 }}>快</span>\n'
    + I + '    <span className="thint" style={{ minWidth: 138, textAlign: \'right\' }}>\n'
    + I + '      ×{Number(config.narrationTempo ?? 1.0).toFixed(2)} · 约 {(4.06 * Number(config.narrationTempo ?? 1.0)).toFixed(1)} 字/秒\n'
    + I + '    </span>\n'
    + I + '  </div>\n'
    + I + '</div>\n'
)
ui = ui.replace(anchor, anchor + "\n" + slider, 1)
MAIN.write_text(ui, encoding="utf-8")
print("配音页已插入「解说速度」滑钮")
