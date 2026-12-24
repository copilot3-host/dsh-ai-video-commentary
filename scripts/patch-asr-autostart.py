"""ASR 连不上（WinError 10061）→ 自动拉起本地 ASR 服务并重试；拉不起来就报可操作的错。

背景：审核流第 1 步走的是本地 ASR 服务（127.0.0.1:7860）。那是个独立进程，
电脑重启/手动关掉之后就没人监听了，于是 urlopen 直接 10061 拒绝连接。
"""

from __future__ import annotations

import pathlib

P = pathlib.Path(__file__).resolve().parents[1] / 'pipeline/review_flow.py'
text = P.read_text(encoding="utf-8")

if "_ensure_asr_service" in text:
    print("已改过，跳过")
    raise SystemExit(0)

helper = '''

# ── 本地 ASR 服务自愈（7860 没人监听时自动拉起） ────────────────────────────
def _asr_health(timeout: float = 2.0) -> bool:
    try:
        with urllib.request.urlopen(f"{ASR_URL}/health", timeout=timeout) as response:
            return response.status == 200
    except Exception:  # noqa: BLE001
        return False


def _asr_candidates() -> tuple[Path | None, Path | None]:
    """返回 (服务脚本, 启动用的 python)。都找不到就返回 (None, None)。"""
    script_env = os.environ.get("DSH_AI_VIDEO_ASR_SERVICE")
    here = Path(__file__).resolve().parent
    scripts = []
    if script_env:
        scripts.append(Path(script_env))
    for base in (here.parent, here.parent.parent, here.parent.parent.parent):
        scripts.append(base / "dsh-narrato-ai" / "scripts" / "asr-service.py")
    script = next((item for item in scripts if item.is_file()), None)
    if script is None:
        return None, None

    py_env = os.environ.get("DSH_AI_VIDEO_ASR_PYTHON")
    pythons = []
    if py_env:
        pythons.append(Path(py_env))
    # NarratoAI 的 venv 才有 faster-whisper
    for base in (script.parent.parent.parent.parent, script.parent.parent.parent):
        pythons.append(base / "NarratoAI" / ".venv" / "Scripts" / "python.exe")
        pythons.append(base / ".venv" / "Scripts" / "python.exe")
    python = next((item for item in pythons if item.is_file()), Path(sys.executable))
    return script, python


def _ensure_asr_service(wait_seconds: float = 45.0) -> tuple[bool, str]:
    """确保 7860 可用；必要时后台拉起服务。返回 (可用, 说明)。"""
    if _asr_health():
        return True, "服务已在运行"
    script, python = _asr_candidates()
    if script is None:
        return False, "找不到 asr-service.py，且 127.0.0.1:7860 没有服务"
    try:
        flags = 0x00000008 | _NO_WINDOW  # DETACHED_PROCESS | CREATE_NO_WINDOW
        subprocess.Popen(
            [str(python), str(script)],
            cwd=str(script.parent.parent),
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=flags,
        )
    except Exception as error:  # noqa: BLE001
        return False, f"启动 ASR 服务失败：{type(error).__name__}: {error}"
    deadline = time.time() + wait_seconds
    while time.time() < deadline:
        time.sleep(1.5)
        if _asr_health():
            return True, f"已自动拉起 ASR 服务（{script.name}）"
    return False, f"ASR 服务启动后 {int(wait_seconds)}s 内仍未就绪"


def asr_transcribe_safe(audio: Path, language: str = "zh") -> str:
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
        ) from error

'''
anchor = "def srt_from_segments(segments: list) -> str:"
if anchor not in text:
    raise SystemExit("找不到 srt_from_segments 锚点")
text = text.replace(anchor, helper + anchor, 1)

# stage_asr 里改用带自愈的版本
old_call = '                body = asr_transcribe(audio, language=state.get("languageCode") or "zh")'
if old_call not in text:
    raise SystemExit("找不到 stage_asr 的转写调用")
text = text.replace(old_call, '                body = asr_transcribe_safe(audio, language=state.get("languageCode") or "zh")', 1)

P.write_text(text, encoding="utf-8")
print("review_flow：ASR 自愈已接入")
