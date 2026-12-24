"""runner.py 加 CREATE_NO_WINDOW（修正版：不再用未导入的 os）。"""

from __future__ import annotations

import pathlib
import re

P = pathlib.Path(__file__).resolve().parents[1] / 'pipeline/runner.py'
text = P.read_text(encoding="utf-8")

if "_NO_WINDOW" in text:
    print("已加过，跳过")
    raise SystemExit(0)

anchor = "def run(cmd: list[str], cwd: Path | None = None, timeout: int | None = None) -> subprocess.CompletedProcess:"
if anchor not in text:
    raise SystemExit("找不到 run() 定义")

const = '''# Windows：子进程都要 CREATE_NO_WINDOW，否则宿主没有控制台时 ffmpeg 会自己弹一个窗
_NO_WINDOW = 0x08000000 if __import__("os").name == "nt" else 0


'''
text = text.replace(anchor, const + anchor, 1)

# 给所有还没带 creationflags 的 subprocess.run(...) 补上
pattern = re.compile(r"subprocess\.run\(((?:[^()]|\([^()]*\))*?)\)", re.S)


def patch_call(match: re.Match) -> str:
    body = match.group(1)
    if "creationflags" in body:
        return match.group(0)
    sep = ",\n" if "\n" in body else ", "
    return f"subprocess.run({body}{sep}creationflags=_NO_WINDOW)"


text, count = pattern.subn(patch_call, text)
P.write_text(text, encoding="utf-8")
print(f"runner.py 已补 creationflags（{count} 处 subprocess.run 检查完成）")
print("实际命中：", text.count("creationflags=_NO_WINDOW"))
