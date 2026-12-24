"""缩短句间停顿：0.45s → 0.20s（用户反馈有卡顿感）。

实测（mwganff1p5 的 voice.m4a，-45dB/0.12s 阈值）：
    89 个停顿，中位 0.48s，最大 0.57s，累计 38.8 秒
来源：
    DRAMA_LINE_PAUSE = 0.45      （短剧档 line_pause，实际生效的就是它）
    SUBTITLE_SENTENCE_GAP = 0.30 （非短剧档 / 兜底）
    TTS_TAIL_KEEP 0.10 + TTS_HEAD_KEEP 0.04 ≈ 0.14 的自然气口

目标：中位停顿 ≈ 0.2s，保留 0.14 的自然气口，听感连贯但不糊。
"""

from __future__ import annotations

import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]

P = ROOT / "pipeline" / "runner.py"
text = P.read_text(encoding="utf-8")

changed = []

if "DRAMA_LINE_PAUSE = 0.45" in text:
    text = text.replace("DRAMA_LINE_PAUSE = 0.45", "DRAMA_LINE_PAUSE = 0.20", 1)
    changed.append("DRAMA_LINE_PAUSE 0.45→0.20")

if "SUBTITLE_SENTENCE_GAP = 0.30" in text:
    text = text.replace(
        "SUBTITLE_SENTENCE_GAP = 0.30  # 句与句之间留白（用户要求空隙再大一点）",
        "SUBTITLE_SENTENCE_GAP = 0.18  # 句间留白（0.30 太断，用户反馈有卡顿感）",
        1,
    )
    changed.append("SUBTITLE_SENTENCE_GAP 0.30→0.18")

# line_pause 上限从 1.2 收到 0.6，避免 UI 误设过大
text = text.replace("line_pause = max(0.0, min(1.2, line_pause))",
                    "line_pause = max(0.0, min(0.6, line_pause))", 1)

P.write_text(text, encoding="utf-8")
print("runner 已改：" + "；".join(changed))

# ── 面板：句间停顿滑杆（0.05–0.60） ─────────────────────────────────────
MAIN = ROOT / "web" / "src" / "main.jsx"
ui = MAIN.read_text(encoding="utf-8")

if 'aria-label="句间停顿"' in ui:
    print("面板已有停顿滑杆")
else:
    anchor = '''              <div className="frow">
                <label>成片加速</label>'''
    if anchor not in ui:
        # 退而求其次：插在「语速」之后
        anchor = '''              <div className="frow">
                <label>语速</label>'''
    if anchor not in ui:
        raise SystemExit("找不到插入点")
    block = '''              <div className="frow">
                <label>句间停顿</label>
                <div style={{ flex: 1, display: 'flex', gap: 8, alignItems: 'center' }}>
                  <span className="thint" style={{ fontSize: 11 }}>紧凑</span>
                  <input
                    type="range" min="0.05" max="0.60" step="0.01"
                    value={Number(config.linePause ?? 0.20)}
                    onChange={(event) => set({ linePause: Number(event.target.value) })}
                    style={{ flex: 1, accentColor: 'var(--accent)' }}
                    aria-label="句间停顿"
                  />
                  <span className="thint" style={{ fontSize: 11 }}>拖沓</span>
                  <span className="thint" style={{ minWidth: 76, textAlign: 'right' }}>
                    {Number(config.linePause ?? 0.20).toFixed(2)}s
                  </span>
                </div>
              </div>
'''
    ui = ui.replace(anchor, block + anchor, 1)
    MAIN.write_text(ui, encoding="utf-8")
    print("面板：加「句间停顿」滑杆（默认 0.20s）")
