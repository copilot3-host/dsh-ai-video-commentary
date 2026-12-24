"""给审核流包一层 ErrorBoundary：以后任何一处渲染异常都只坏这一页，不会整屏黑。"""

from __future__ import annotations

import pathlib

MAIN = pathlib.Path(__file__).resolve().parents[1] / 'web/src/main.jsx'
text = MAIN.read_text(encoding="utf-8")

if "class ReviewBoundary" in text:
    print("已有 boundary，跳过")
    raise SystemExit(0)

anchor = "function ReviewPage({"
boundary = '''class ReviewBoundary extends React.Component {
  constructor(props) {
    super(props)
    this.state = { error: null }
  }

  static getDerivedStateFromError(error) {
    return { error }
  }

  componentDidCatch(error, info) {
    console.error('[review] 渲染失败', error, info)
  }

  render() {
    if (this.state.error) {
      return (
        <div className="pane-card">
          <div className="vs-title">审核流渲染出错</div>
          <pre style={{ whiteSpace: 'pre-wrap', fontSize: 12, maxHeight: 320, overflow: 'auto' }}>
            {String(this.state.error?.stack || this.state.error?.message || this.state.error)}
          </pre>
          <div className="thint">把上面这段发给我即可定位；其它页签不受影响。</div>
        </div>
      )
    }
    return this.props.children
  }
}

'''
text = text.replace(anchor, boundary + anchor, 1)

# 用 boundary 包住 ReviewPage
old_use = """        {tab === 'review' ? (
          <ReviewPage"""
new_use = """        {tab === 'review' ? (
          <ReviewBoundary>
          <ReviewPage"""
if old_use not in text:
    raise SystemExit("找不到 ReviewPage 使用处")
text = text.replace(old_use, new_use, 1)

old_tail = """            onRender={(mode) => startRun(mode)}
          />
        ) : null}"""
new_tail = """            onRender={(mode) => startRun(mode)}
          />
          </ReviewBoundary>
        ) : null}"""
if old_tail not in text:
    raise SystemExit("找不到 ReviewPage 结束处")
text = text.replace(old_tail, new_tail, 1)

MAIN.write_text(text, encoding="utf-8")
print("已加 ReviewBoundary")
