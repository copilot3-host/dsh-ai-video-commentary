"""修按钮对比度：裸 .fbtn 没有背景色，在深色主题下渲染成白底白字。

改动：
  1) .fbtn 加基础底色与文字色（.ghost / .primary 仍然覆盖它）；
  2) 「运行此步 / 重跑此步」用 .fbtn.primary（蓝底白字），禁用态给出可读的弱化样式；
  3) 「用这份开渲」也给 primary，和 ghost 拉开层级。
"""

from __future__ import annotations

import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]
CSS = ROOT / "web" / "src" / "styles.css"
MAIN = ROOT / "web" / "src" / "main.jsx"

css = CSS.read_text(encoding="utf-8")

old_fbtn = """.fbtn {
  height: 36px;
  border-radius: 8px;
  font-size: 13px;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  white-space: nowrap;
}"""
new_fbtn = """.fbtn {
  height: 36px;
  padding: 0 16px;
  border-radius: 8px;
  font-size: 13px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  white-space: nowrap;
  border: 1px solid rgba(255, 255, 255, 0.10);
  background: var(--blue, #3b82f6);
  color: #fff;
  font-weight: 600;
  cursor: pointer;
}

.fbtn:disabled {
  opacity: 0.45;
  cursor: not-allowed;
  color: #e5e7eb;
}"""
if old_fbtn not in css:
    print("MISS .fbtn 基础样式")
else:
    css = css.replace(old_fbtn, new_fbtn, 1)
    print("patched .fbtn 基础样式")

CSS.write_text(css, encoding="utf-8")

ui = MAIN.read_text(encoding="utf-8")

# 运行此步 / 重跑此步 → primary
old_run = """                <button type="button" className="fbtn" onClick={runStage} disabled={busy === stage?.key || stage?.status === 'running'}>"""
new_run = """                <button type="button" className="fbtn primary" onClick={runStage} disabled={busy === stage?.key || stage?.status === 'running'}>"""
if old_run in ui:
    ui = ui.replace(old_run, new_run, 1)
    print("patched 运行此步 → primary")
else:
    print("MISS 运行此步")

# 用这份开渲 → primary
old_render = """                        <button type="button" className="fbtn" disabled={!projectId}"""
new_render = """                        <button type="button" className="fbtn primary" disabled={!projectId}"""
if old_render in ui:
    ui = ui.replace(old_render, new_render, 1)
    print("patched 用这份开渲 → primary")

# 新建流程 → 保持 ghost 但显式可见
ui = ui.replace(
    """<button type="button" className="fbtn ghost" onClick={() => setShowNew((value) => !value)}>新建流程</button>""",
    """<button type="button" className="fbtn ghost" onClick={() => setShowNew((value) => !value)}>新建流程</button>""",
    1,
)

MAIN.write_text(ui, encoding="utf-8")
print("main.jsx 已更新")
