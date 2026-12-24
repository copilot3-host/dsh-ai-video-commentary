"""消灭弹窗：Python 侧所有子进程加 CREATE_NO_WINDOW，宿主 spawn 不再 detached。

现象：跑工作流时弹出一个控制台窗口（标题是路径）。
原因：宿主用 detached:true 启 python（DETACHED_PROCESS 没有控制台），python 再启 ffmpeg /
      ffprobe / tasklist 时，这些控制台程序会**各自新建一个控制台窗口**并显示出来。
修法：
      1) python 侧统一用 _run()，带 creationflags=CREATE_NO_WINDOW；
      2) 宿主 spawnReviewStage 去掉 detached（windowsHide 足够，且父进程活着不会丢子进程）。
"""

from __future__ import annotations

import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]

# ── 1) Python 侧 ───────────────────────────────────────────────────────────
PIPE = ROOT / "pipeline" / "review_flow.py"
text = PIPE.read_text(encoding="utf-8")

if "CREATE_NO_WINDOW" in text:
    print("python 侧已修，跳过")
else:
    replaced = text.count("subprocess.run(")
    text = text.replace("subprocess.run(", "_run(")
    helper = '''
_NO_WINDOW = 0x08000000 if os.name == "nt" else 0


def _run(args, **kwargs):
    """所有子进程统一从这里走：Windows 上加 CREATE_NO_WINDOW，避免弹控制台。"""
    if _NO_WINDOW:
        kwargs.setdefault("creationflags", _NO_WINDOW)
    return subprocess.run(args, **kwargs)

'''
    anchor = "def _ffmpeg_can_write(directory: Path) -> bool:"
    if anchor not in text:
        raise SystemExit("找不到 _ffmpeg_can_write 锚点")
    text = text.replace(anchor, helper + anchor, 1)
    PIPE.write_text(text, encoding="utf-8")
    print(f"python 侧已把 {replaced} 处 subprocess.run 换成 _run()")

# ── 2) 宿主侧 ──────────────────────────────────────────────────────────────
HOST = ROOT / "dsh" / "index.js"
js = HOST.read_text(encoding="utf-8")
old = """    const child = spawn(PYTHON, [REVIEW_SCRIPT, 'stage', '--json', specFile], {
      env: reviewEnv(), windowsHide: true, detached: true, stdio: 'ignore'
    })
    child.unref()"""
new = """    // 不要 detached：DETACHED_PROCESS 会让 python 没有控制台，它再启的 ffmpeg 会各自弹窗
    const child = spawn(PYTHON, [REVIEW_SCRIPT, 'stage', '--json', specFile], {
      env: reviewEnv(), windowsHide: true, detached: false, stdio: 'ignore'
    })
    child.unref()"""
if old in js:
    js = js.replace(old, new, 1)
    HOST.write_text(js, encoding="utf-8")
    print("宿主 spawnReviewStage 已去掉 detached")
else:
    print("宿主 spawn 片段未命中（可能已改）")
