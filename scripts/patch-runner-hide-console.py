"""runner.py 也一样：ffmpeg 子进程加 CREATE_NO_WINDOW，出片时不再弹黑窗。"""

from __future__ import annotations

import pathlib
import re

P = pathlib.Path(__file__).resolve().parents[1] / 'pipeline/runner.py'
text = P.read_text(encoding="utf-8")

if "_NO_WINDOW" in text:
    print("已加过，跳过")
    raise SystemExit(0)

# 1) 常量插在第一个 import 之后的安全位置
anchor = "def run(cmd: list[str], cwd: Path | None = None, timeout: int | None = None) -> subprocess.CompletedProcess:"
if anchor not in text:
    raise SystemExit("找不到 run() 定义")

const = '''# Windows：所有子进程都要 CREATE_NO_WINDOW，否则宿主没有控制台时 ffmpeg 会自己弹一个窗
_NO_WINDOW = 0x08000000 if os.name == "nt" else 0


'''
text = text.replace(anchor, const + anchor, 1)

# 2) 三处 subprocess.run 加 creationflags
text = text.replace(
    "    proc = subprocess.run(cmd, cwd=str(cwd) if cwd else None, capture_output=True, timeout=timeout)",
    "    proc = subprocess.run(cmd, cwd=str(cwd) if cwd else None, capture_output=True, timeout=timeout,\n"
    "                          creationflags=_NO_WINDOW)" if os.name == "nt" else
    "    proc = subprocess.run(cmd, cwd=str(cwd) if cwd else None, capture_output=True, timeout=timeout,\n"
    "                          creationflags=_NO_WINDOW)",
    1,
)
text = text.replace(
    "    proc = subprocess.run(cmd, capture_output=True, timeout=90)",
    "    proc = subprocess.run(cmd, capture_output=True, timeout=90, creationflags=_NO_WINDOW)",
    1,
)
text = text.replace(
    "    proc = subprocess.run(",
    "    proc = subprocess.run(",
    1,
)

# 3) 多行调用：在 capture_output 后补参数（只处理剩下还没带 flags 的）
def add_flags(match: re.Match) -> str:
    body = match.group(0)
    if "creationflags" in body:
        return body
    return body.replace("capture_output=True", "capture_output=True, creationflags=_NO_WINDOW", 1)

text = re.sub(r"subprocess\.run\((?:[^()]|\([^()]*\))*?\)", add_flags, text)

P.write_text(text, encoding="utf-8")
count = text.count("creationflags=_NO_WINDOW")
print(f"runner.py 已加 creationflags：{count} 处")
