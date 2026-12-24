"""让本地 ASR 服务彻底后台化：pythonw + 无窗口子进程 + 断线自动重启重试。

回答两个问题：
  1) 你关掉的那个窗口就是它 → 改成 pythonw.exe 启动（连控制台都没有），
     且它内部的 ffmpeg 也加 CREATE_NO_WINDOW，不会再弹任何窗口；
  2) 转写中途被掐断（10054）→ 自动探测、重启服务、重试最多 3 次。
"""

from __future__ import annotations

import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[2]

# ── 1) asr-service.py：内部 ffmpeg 无窗口 + 写 pid 文件 ───────────────────
SERVICE = ROOT / "dsh-narrato-ai" / "scripts" / "asr-service.py"
svc = SERVICE.read_text(encoding="utf-8")

if "_NO_WINDOW" in svc:
    print("asr-service 已改过")
else:
    svc = svc.replace(
        "FFMPEG = find_ffmpeg()",
        "# Windows：内部 ffmpeg 不能弹窗\n_NO_WINDOW = 0x08000000 if os.name == \"nt\" else 0\nFFMPEG = find_ffmpeg()",
        1,
    )
    svc = svc.replace(
        '''    subprocess.run(
        [FFMPEG, "-hide_banner", "-loglevel", "error", "-y", "-i", str(media),
         "-vn", "-ac", "1", "-ar", "16000", "-f", "wav", str(wav)],
        check=True, capture_output=True,
    )''',
        '''    subprocess.run(
        [FFMPEG, "-hide_banner", "-loglevel", "error", "-y", "-i", str(media),
         "-vn", "-ac", "1", "-ar", "16000", "-f", "wav", str(wav)],
        check=True, capture_output=True, creationflags=_NO_WINDOW,
    )''',
        1,
    )
    # 需要 import os（若无）
    if "\nimport os" not in svc:
        svc = svc.replace("import json\n", "import json\nimport os\n", 1)
    # 启动时写 pid，便于宿主管家判断/重启
    if "ASR_PID_FILE" not in svc:
        svc = svc.replace(
            '''def main() -> int:''',
            '''ASR_PID_FILE = Path(__file__).resolve().parent.parent / ".asr-service.pid"


def main() -> int:''',
            1,
        )
        svc = svc.replace(
            '''    server = ThreadingHTTPServer((HOST, PORT), Handler)''',
            '''    try:
        ASR_PID_FILE.write_text(str(os.getpid()), encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass
    server = ThreadingHTTPServer((HOST, PORT), Handler)''',
            1,
        )
    SERVICE.write_text(svc, encoding="utf-8")
    print("asr-service：ffmpeg 无窗口 + pid 文件")

# ── 2) review_flow：pythonw 启动 + 断线重试 3 次 ─────────────────────────
P = ROOT / "dsh-ai-video-commentary" / "pipeline" / "review_flow.py"
text = P.read_text(encoding="utf-8")

if "pythonw" in text:
    print("review_flow 已用 pythonw")
else:
    # pythonw 优先
    old_py = '''    python = next((item for item in pythons if item.is_file()), Path(sys.executable))
    return script, python'''
    new_py = '''    python = next((item for item in pythons if item.is_file()), Path(sys.executable))
    # 优先 pythonw.exe：连控制台窗口都没有，关了任务栏也看不见
    pythonw = python.with_name("pythonw.exe")
    if pythonw.is_file():
        python = pythonw
    return script, python'''
    if old_py not in text:
        raise SystemExit("找不到 python 选择段")
    text = text.replace(old_py, new_py, 1)

    # 转写：3 次重试，每次先确保服务在
    old_safe = '''def asr_transcribe_safe(audio: Path, language: str = "zh") -> str:
    """带自愈的转写：先确保服务在，再试一次；失败给出可操作建议。"""
    ok, why = _ensure_asr_service()
    if not ok:
        raise RuntimeError(
            f"本地 ASR 不可用（127.0.0.1:7860）：{why}。"
            f"可手动启动：python scripts/asr-service.py；或在项目里指定现成字幕"
        )
    try:
        return asr_transcribe(audio, language=language)
    except Exception as error:  # noqa: BLE001
        raise RuntimeError(
            f"ASR 转写失败（{type(error).__name__}: {error}）。"
            f"检查 {ASR_URL} 是否正常，或改用现成字幕"
        ) from error'''
    new_safe = '''def asr_transcribe_safe(audio: Path, language: str = "zh", attempts: int = 3) -> str:
    """带自愈的转写：连不上就拉起服务，连接被掐断就重启再试（最多 attempts 次）。"""
    last_error: Exception | None = None
    for index in range(1, attempts + 1):
        ok, why = _ensure_asr_service()
        if not ok:
            last_error = RuntimeError(why)
        else:
            try:
                return asr_transcribe(audio, language=language)
            except Exception as error:  # noqa: BLE001
                last_error = error
                # 连接被重置/拒绝 → 视为服务已死，下一轮会重启
                time.sleep(1.5 * index)
                continue
        time.sleep(1.0 * index)
    raise RuntimeError(
        f"ASR 转写失败（{type(last_error).__name__ if last_error else '未知'}: {last_error}）。"
        f"已尝试 {attempts} 次自动重启；也可在项目里指定现成字幕绕过 ASR"
    ) from last_error'''
    if old_safe not in text:
        raise SystemExit("找不到 asr_transcribe_safe")
    text = text.replace(old_safe, new_safe, 1)

    P.write_text(text, encoding="utf-8")
    print("review_flow：pythonw + 3 次重试已加")
