"""字幕字号滑杆：左拖变小、右拖变大，并且真正作用于成片 ASS。

链路：
    UI 滑杆 → config.subtitle.ratio（0.03–0.14，占画面高度比例）
      → 项目 config → runner.build_ass 里优先用 ratio（不再乘 1.25 的默认放大）
      → ASS Fontsize → 烧进视频

    ratio 0.072 ≈ 1080×1920 下 138px；0.045 ≈ 86px；0.10 ≈ 192px。
"""

from __future__ import annotations

import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]

# ── 1) runner：ratio 优先、跳过自动对齐原字幕 ──────────────────────────────
RUNNER = ROOT / "pipeline" / "runner.py"
text = RUNNER.read_text(encoding="utf-8")

old = '''ratio = SUBTITLE_SIZE_RATIO.get(str(style.get("size") or "medium").lower(), SUBTITLE_SIZE_RATIO["medium"])
# 解说字幕默认放大 25%（可在项目 config.subtitleScale 覆盖）
scale = float(style.get("scale") or 1.25)
font_size = max(12, int(round(height * ratio * max(0.6, min(2.0, scale)))))'''
new = '''# 滑杆给的 ratio 是"最终比例"，优先级最高；没给才用档位 + 默认放大 1.25
explicit_ratio = None
try:
    if style.get("ratio") not in (None, ""):
        explicit_ratio = max(0.03, min(0.14, float(style["ratio"])))
except (TypeError, ValueError):
    explicit_ratio = None
if explicit_ratio:
    ratio = explicit_ratio
    scale = 1.0
else:
    ratio = SUBTITLE_SIZE_RATIO.get(str(style.get("size") or "medium").lower(), SUBTITLE_SIZE_RATIO["medium"])
    scale = float(style.get("scale") or 1.25)
font_size = max(12, int(round(height * ratio * max(0.6, min(2.0, scale)))))'''
if old not in text:
    raise SystemExit("找不到 ratio/scale 计算段")
text = text.replace(old, new, 1)

old2 = '''# 字号对齐原字幕：原字高 × 0.82 ≈ 覆盖得住又不溢出（用户实测：新字幕大小要和原字一致）
if cover_height > 0:'''
new2 = '''# 字号对齐原字幕：原字高 × 0.82 ≈ 覆盖得住又不溢出（滑杆给了确定值时不接管）
if cover_height > 0 and not explicit_ratio:'''
if old2 not in text:
    raise SystemExit("找不到 cover_height 分支")
text = text.replace(old2, new2, 1)
RUNNER.write_text(text, encoding="utf-8")
print("runner：ratio 优先，滑杆值直达 ASS Fontsize")

# ── 2) 面板：Seg → 滑杆 + 实时预览 + 像素换算 ─────────────────────────────
MAIN = ROOT / "web" / "src" / "main.jsx"
ui = MAIN.read_text(encoding="utf-8")

old_seg = '''              <div className="frow">
                <label>字号</label>
                <Seg
                  value={config.subtitle.size}
                  onChange={(value) => setSub({ size: value })}
                  options={SUB_SIZES.map(([id, label]) => [id, label])}
                />
              </div>'''
new_seg = '''              <div className="frow" style={{ alignItems: 'flex-start' }}>
                <label>字号</label>
                <div style={{ flex: 1, display: 'grid', gap: 4 }}>
                  <div style={{ display: 'flex', gap: 10, alignItems: 'center' }}>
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
                    <span className="thint" style={{ minWidth: 96, textAlign: 'right' }}>
                      {Math.round(1920 * Number(config.subtitle?.ratio ?? 0.072))}px · 竖屏
                    </span>
                  </div>
                  <div style={{
                    padding: '6px 10px', border: '1px dashed var(--line)', borderRadius: 8,
                    textAlign: 'center', background: 'rgba(255,255,255,.03)'
                  }}>
                    <span style={{
                      fontWeight: 700,
                      fontSize: Math.max(12, Math.min(38, Number(config.subtitle?.ratio ?? 0.072) * 300)),
                      color: config.subtitle?.color || '#FFD75E',
                      textShadow: '1px 1px 0 #000, -1px -1px 0 #000, 1px -1px 0 #000, -1px 1px 0 #000'
                    }}>
                      她拿出三千万，姜小姐笑了
                    </span>
                  </div>
                  <span className="thint" style={{ fontSize: 11 }}>
                    拖动即改；换算按 1080×1920 竖屏，实际渲染按成片高度等比（4:3 / 16:9 同样生效）
                  </span>
                </div>
              </div>'''
if old_seg not in ui:
    raise SystemExit("找不到字号 Seg 段")
ui = ui.replace(old_seg, new_seg, 1)

# 预览组件优先用滑杆值
old_prev = "const ratio = (SUB_SIZES.find(([id]) => id === subtitle.size) || SUB_SIZES[1])[2]"
new_prev = "const ratio = Number(subtitle.ratio ?? (SUB_SIZES.find(([id]) => id === subtitle.size) || SUB_SIZES[1])[2])"
if old_prev in ui:
    ui = ui.replace(old_prev, new_prev, 1)

# 默认配置带 ratio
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
print("面板：字号改成滑杆 + 实时预览")
