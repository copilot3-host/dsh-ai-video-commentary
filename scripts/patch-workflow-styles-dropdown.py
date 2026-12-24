"""工作流页改造：风格/手法改下拉（12 种风格）、去掉「视觉描述」「事实卡」两个开关。"""

from __future__ import annotations

import pathlib

MAIN = pathlib.Path(__file__).resolve().parents[1] / 'web/src/main.jsx'
ui = MAIN.read_text(encoding="utf-8")

STYLES = ["轻松口语化", "简洁直接", "幽默诙谐", "夸张戏剧", "严肃叙事", "故事化叙述",
          "感性抒情", "冷静理智", "讽刺批判", "悬疑神秘", "专业分析", "富有画面感"]
TECHNIQUES = ["钩子-反转-留扣", "倒叙复盘", "对比并置", "阶梯加码", "白描推进"]

# ── 1) 顶部：风格胶囊 → 两个下拉（风格 + 写作手法） ──────────────────────
start = ui.find('        <span className="thint">解说文案风格</span>')
end = ui.find('      </div>', start)
if start == -1 or end == -1:
    raise SystemExit("找不到风格胶囊块")
old_block = ui[start:end]
new_block = (
    '        <span className="thint">解说文案风格</span>\n'
    '        <select value={form.styles[0] || "轻松口语化"}\n'
    '          onChange={(event) => setForm({ ...form, styles: [event.target.value] })}\n'
    '          style={{ minWidth: 150, fontSize: 12.5, padding: \'4px 8px\' }} aria-label="解说文案风格">\n'
    '          {' + repr(STYLES) + '.map((style) => (\n'
    '            <option key={style} value={style} style={{ background: \'#1a1d24\', color: \'#e6e8ee\' }}>{style}</option>\n'
    '          ))}\n'
    '        </select>\n'
    '        <span className="thint">写作手法</span>\n'
    '        <select value={form.technique || "钩子-反转-留扣"}\n'
    '          onChange={(event) => setForm({ ...form, technique: event.target.value })}\n'
    '          style={{ minWidth: 140, fontSize: 12.5, padding: \'4px 8px\' }} aria-label="写作手法">\n'
    '          {' + repr(TECHNIQUES) + '.map((item) => (\n'
    '            <option key={item} value={item} style={{ background: \'#1a1d24\', color: \'#e6e8ee\' }}>{item}</option>\n'
    '          ))}\n'
    '        </select>\n'
    '        <span className="thint">（第 6 步按这里的风格与手法生成）</span>\n'
)
ui = ui.replace(old_block, new_block, 1)

# ── 2) 去掉两个复选框 ────────────────────────────────────────────────────
old_boxes = """            <label className="thint" style={{ display: 'flex', gap: 4, alignItems: 'center' }}>
              <input type="checkbox" checked={form.vlm}
                onChange={(event) => setForm({ ...form, vlm: event.target.checked })} /> 视觉描述（第4步）
            </label>
            <label className="thint" style={{ display: 'flex', gap: 4, alignItems: 'center' }}>
              <input type="checkbox" checked={form.useFacts}
                onChange={(event) => setForm({ ...form, useFacts: event.target.checked })} /> 人物/事件事实卡（第5步）
            </label>
"""
if old_boxes in ui:
    ui = ui.replace(old_boxes, "", 1)
    print("已移除视觉描述/事实卡两个开关")
else:
    print("复选框块未命中（可能缩进不同）")

# ── 3) 新建卡片里那段「第6步出这些风格的文案」胶囊也去掉（逻辑同顶部，避免重复） ──
start2 = ui.find('          <span className="thint">第6步出这些风格的文案：</span>')
if start2 != -1:
    end2 = ui.find('          </div>', start2)
    if end2 != -1:
        ui = ui[:start2] + '          <span className="thint">第6步：按上方选定的「{form.styles[0] || \'轻松口语化\'}」+「{form.technique || \'钩子-反转-留扣\'}」生成</span>\n' + ui[end2:]
        print("已把新建卡片里的风格胶囊换成一行说明")

# ── 4) form 默认值：technique + 单风格 ───────────────────────────────────
ui = ui.replace("styles: ['悬念钩子', '毒舌吐槽', '快节奏高潮'], vlm: true, useFacts: true, sceneThreshold: 0.3",
                "styles: ['轻松口语化'], technique: '钩子-反转-留扣', vlm: true, useFacts: true, sceneThreshold: 0.3", 1)
ui = ui.replace("wordCount: 500, styles: ['悬念钩子', '毒舌吐槽', '快节奏高潮']",
                "wordCount: 500, styles: ['轻松口语化']", 1)

MAIN.write_text(ui, encoding="utf-8")
print("工作流页改造完成")
