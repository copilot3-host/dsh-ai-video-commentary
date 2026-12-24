"""runner.py 加 CREATE_NO_WINDOW（精确版：只改确认的 3 处，末尾逗号安全处理）。"""

from __future__ import annotations

import pathlib

P = pathlib.Path(__file__).resolve().parents[1] / 'pipeline/runner.py'
text = P.read_text(encoding="utf-8")

if "_NO_WINDOW" in text:
    print("已加过，跳过")
    raise SystemExit(0)

anchor = "def run(cmd: list[str], cwd: Path | None = None, timeout: int | None = None) -> subprocess.CompletedProcess:"
const = (
    '# Windows：子进程都要 CREATE_NO_WINDOW，否则宿主没有控制台时 ffmpeg 会自己弹一个窗\n'
    '_NO_WINDOW = 0x08000000 if __import__("os").name == "nt" else 0\n\n\n'
)
if anchor not in text:
    raise SystemExit("找不到 run() 定义")
text = text.replace(anchor, const + anchor, 1)

# 第 1 处：run() 里的统一入口
old1 = "    proc = subprocess.run(cmd, cwd=str(cwd) if cwd else None, capture_output=True, timeout=timeout)"
new1 = ("    proc = subprocess.run(cmd, cwd=str(cwd) if cwd else None, capture_output=True, timeout=timeout,\n"
        "                          creationflags=_NO_WINDOW)")
if old1 not in text:
    raise SystemExit("第 1 处未命中")
text = text.replace(old1, new1, 1)

# 第 2 处：90 秒超时的那次
old2 = "    proc = subprocess.run(cmd, capture_output=True, timeout=90)"
new2 = "    proc = subprocess.run(cmd, capture_output=True, timeout=90, creationflags=_NO_WINDOW)"
if old2 not in text:
    raise SystemExit("第 2 处未命中")
text = text.replace(old2, new2, 1)

P.write_text(text, encoding="utf-8")
print("前 2 处已加；第 3 处稍后单独看")
