"""字幕预览改成真实比例的 9:16 画面：字号/描边/换行都按成片等比缩放。

要点：ASS 字号 = 画面高度 × ratio，所以预览帧高度 × ratio 就是等比正确的视觉大小。
    预览帧 162×288（9:16），ratio 0.072 → 20.7px，与 1920×0.072=138px 同比（×0.15）。
"""

from __future__ import annotations

import pathlib

MAIN = pathlib.Path(__file__).resolve().parents[1] / 'web/src/main.jsx'
ui = MAIN.read_text(encoding="utf-8")

if "9:16 真实比例" in ui:
    print("已改过，跳过")
    raise SystemExit(0)

I = " " * 20
old = (
    I + '<div style={{\n'
    + I + "  padding: '8px 10px', border: '1px dashed var(--line)', borderRadius: 8,\n"
    + I + "  textAlign: 'center', background: 'rgba(255,255,255,.03)'\n"
    + I + '}}>\n'
    + I + '  <span style={{\n'
    + I + '    fontWeight: 700,\n'
    + I + '    fontSize: Math.max(12, Math.min(40, Number(config.subtitle?.ratio ?? 0.072) * 300)),\n'
    + I + "    color: config.subtitle?.color || '#FFD75E',\n"
    + I + "    textShadow: '1px 1px 0 #000, -1px -1px 0 #000, 1px -1px 0 #000, -1px 1px 0 #000'\n"
    + I + '  }}>\n'
    + I + '    她拿出三千万，姜小姐笑了\n'
    + I + '  </span>\n'
    + I + '</div>'
)
if old not in ui:
    raise SystemExit("找不到预览块")

new = (
    I + '{/* 9:16 真实比例预览：字号 = 帧高 × ratio，等比于成片 */}\n'
    + I + '{(() => {\n'
    + I + '  const previewRatio = Number(config.subtitle?.ratio ?? 0.072)\n'
    + I + '  const frameW = 162\n'
    + I + '  const frameH = Math.round(frameW * 16 / 9)\n'
    + I + '  const fontSize = Math.max(7, frameH * previewRatio)\n'
    + I + '  const outline = Math.max(0.8, frameH * (Number(config.subtitle?.outline ?? 4) / 1920) * 1.0)\n'
    + I + '  const perLine = Math.max(6, Number(config.subtitle?.maxChars ?? 14))\n'
    + I + '  const sample = \'她拿出三千万，姜小姐笑了，满屋子人却没一个敢接话\'\n'
    + I + '  const lines = []\n'
    + I + '  for (let i = 0; i < sample.length && lines.length < 3; i += perLine) lines.push(sample.slice(i, i + perLine))\n'
    + I + '  const pos = String(config.subtitle?.position || \'bottom\')\n'
    + I + '  const anchor = pos === \'top\'\n'
    + I + '    ? { top: \'8%\' }\n'
    + I + '    : pos === \'middle\' ? { top: \'46%\' } : { bottom: \'15%\' }\n'
    + I + '  return (\n'
    + I + '    <div style={{ display: \'flex\', gap: 12, alignItems: \'flex-start\' }}>\n'
    + I + '      <div>\n'
    + I + '        <div style={{\n'
    + I + '          width: frameW, height: frameH, position: \'relative\', overflow: \'hidden\',\n'
    + I + '          borderRadius: 8, border: \'1px solid var(--line)\',\n'
    + I + '          background: \'linear-gradient(160deg,#2a2f3a 0%,#151821 55%,#0b0d12 100%)\'\n'
    + I + '        }}>\n'
    + I + '          <div style={{ position: \'absolute\', left: 6, top: 6, fontSize: 8, color: \'rgba(255,255,255,.45)\' }}>9:16</div>\n'
    + I + '          <div style={{\n'
    + I + '            position: \'absolute\', left: 0, right: 0, ...anchor,\n'
    + I + '            padding: \'0 6%\', textAlign: \'center\',\n'
    + I + '            fontWeight: 700, fontSize, lineHeight: 1.25,\n'
    + I + '            color: config.subtitle?.color || \'#FFD75E\',\n'
    + I + '            WebkitTextStroke: `${outline.toFixed(2)}px #000`,\n'
    + I + '            paintOrder: \'stroke fill\'\n'
    + I + '          }}>\n'
    + I + '            {lines.map((line, index) => (<div key={index}>{line}</div>))}\n'
    + I + '          </div>\n'
    + I + '          {pos === \'bottom\' ? (\n'
    + I + '            <div style={{\n'
    + I + '              position: \'absolute\', left: 0, right: 0, bottom: 0, height: \'15%\',\n'
    + I + '              borderTop: \'1px dashed rgba(255,255,255,.18)\'\n'
    + I + '            }} />\n'
    + I + '          ) : null}\n'
    + I + '        </div>\n'
    + I + '        <div className="thint" style={{ fontSize: 10.5, marginTop: 4, textAlign: \'center\' }}>\n'
    + I + '          1080×1920 预览（等比 ×{(frameH / 1920).toFixed(2)}）\n'
    + I + '        </div>\n'
    + I + '      </div>\n'
    + I + '      <div className="thint" style={{ fontSize: 11, lineHeight: 1.7 }}>\n'
    + I + '        <div>成片字号：<b>{Math.round(1920 * previewRatio)}px</b>（1080×1920）</div>\n'
    + I + '        <div>描边：{Number(config.subtitle?.outline ?? 4)}px · 加粗</div>\n'
    + I + '        <div>每行：{perLine} 字（超出自动换行）</div>\n'
    + I + '        <div>位置：{pos === \'top\' ? \'顶部\' : pos === \'middle\' ? \'中部\' : pos === \'mask\' ? \'跟随原字幕区\' : \'底部安全区\'}</div>\n'
    + I + '        <div style={{ marginTop: 4 }}>这是真实大小的等比预览，剪出来的字幕就是这个观感。</div>\n'
    + I + '      </div>\n'
    + I + '    </div>\n'
    + I + '  )\n'
    + I + '})()}'
)
ui = ui.replace(old, new, 1)

# 说明文字同步
ui = ui.replace(
    "左拖变小 / 右拖变大；像素按 1080×1920 竖屏换算，横屏等比（实际渲染按成片高度）",
    "左拖变小 / 右拖变大；右侧 9:16 预览为真实比例（字号 = 画面高 × 比例）",
    1,
)

MAIN.write_text(ui, encoding="utf-8")
print("预览已改成 9:16 真实比例")
