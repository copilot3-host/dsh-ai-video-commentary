"""音色克隆：参考音提取 + 克隆 TTS 适配（GPT-SoVITS / CosyVoice / 通用 HTTP）。

为什么要单独一层：
    插件原来的配音只有 edge-tts 的固定音色，没法用"主角本人的声音"。真克隆需要跑一个
    克隆服务（GPT-SoVITS / CosyVoice / Fish 等），本机没有 → 这里做成**可插拔适配**：
      1) 从原片里截一段主角台词当参考音（extract_reference）；
      2) 把文本发给克隆服务拿回音频（synthesize）；
      3) 服务不可用时明确回落 edge-tts，不静默改变结果。

配置（项目 config.voiceClone）：
    {"enabled": true, "provider": "gptsovits", "url": "http://127.0.0.1:9880",
     "refAudio": "D:/ref/hero.wav", "promptText": "参考音对应的台词",
     "promptLang": "zh", "timeout": 120}
"""

from __future__ import annotations

import json
import os
import subprocess
import urllib.error
import urllib.request
from urllib.parse import urlsplit
from pathlib import Path

FFMPEG = os.environ.get("DSH_AI_VIDEO_FFMPEG", "ffmpeg")
FFPROBE = os.environ.get("DSH_AI_VIDEO_FFPROBE", "ffprobe")
_NO_WINDOW = 0x08000000 if os.name == "nt" else 0


def _run(args, **kwargs):
    if _NO_WINDOW:
        kwargs.setdefault("creationflags", _NO_WINDOW)
    return subprocess.run(args, **kwargs)


def extract_reference(video: str, start: float, end: float, target: str) -> dict:
    """从原片截一段台词做参考音：16kHz 单声道 wav（克隆服务通用格式）。"""
    if not Path(video).is_file():
        raise FileNotFoundError(f"源视频不存在: {video}")
    if end <= start:
        raise ValueError("时间区间不合法")
    span = min(20.0, max(3.0, end - start))
    target = str(Path(target).resolve())
    Path(target).parent.mkdir(parents=True, exist_ok=True)
    _run([FFMPEG, "-y", "-hide_banner", "-loglevel", "error",
          "-ss", f"{max(0.0, start):.3f}", "-t", f"{span:.3f}", "-i", video,
          "-vn", "-ac", "1", "-ar", "16000", target],
         capture_output=True, timeout=180, check=True)
    info = probe(target)
    return {"path": target, "seconds": info.get("duration"), "bytes": Path(target).stat().st_size}


def probe(path: str) -> dict:
    try:
        out = _run([FFPROBE, "-v", "error", "-show_entries", "format=duration", "-of", "json", path],
                   capture_output=True, timeout=60).stdout
        return json.loads(out.decode("utf-8", "replace") or "{}").get("format", {})
    except Exception:  # noqa: BLE001
        return {}


def _cfg(project_config: dict | None) -> dict:
    cfg = dict((project_config or {}).get("voiceClone") or {})
    cfg.setdefault("provider", "gptsovits")
    cfg.setdefault("url", "")
    cfg.setdefault("promptLang", "zh")
    cfg.setdefault("timeout", 120)
    return cfg


def clone_available(project_config: dict | None) -> tuple[bool, str]:
    cfg = _cfg(project_config)
    if not cfg.get("enabled"):
        return False, "未开启"
    if not cfg.get("url"):
        return False, "没填克隆服务地址"
    parsed = urlsplit(cfg["url"])
    if (parsed.scheme not in ("http", "https") or parsed.hostname not in ("127.0.0.1", "localhost", "::1")
            or parsed.username or parsed.password or parsed.query or parsed.fragment):
        return False, "请填写本机克隆服务地址，不要在项目中保存密钥"
    if not cfg.get("refAudio") or not Path(str(cfg["refAudio"])).is_file():
        return False, "参考音文件不存在"
    try:
        request = urllib.request.Request(cfg["url"].rstrip("/") + "/", method="GET")
        urllib.request.urlopen(request, timeout=6).read()
        return True, "服务在线"
    except urllib.error.HTTPError:
        return True, "服务在线（返回非 200，但端口通）"
    except Exception as error:  # noqa: BLE001
        return False, f"连不上：{type(error).__name__}"


def synthesize(text: str, out_path: str, project_config: dict | None) -> tuple[bool, str]:
    """把一句文本发给克隆服务，音频写到 out_path。返回 (成功, 说明)。"""
    cfg = _cfg(project_config)
    ok, why = clone_available(project_config)
    if not ok:
        return False, why
    url = cfg["url"].rstrip("/")
    text = str(text or "").strip()
    if not text:
        return False, "空文本"
    provider = str(cfg.get("provider") or "gptsovits").lower()

    try:
        if provider in ("gptsovits", "gpt-sovits", "sovits"):
            payload = {
                "text": text,
                "text_lang": cfg.get("textLang") or "zh",
                "ref_audio_path": str(cfg["refAudio"]),
                "prompt_text": cfg.get("promptText") or "",
                "prompt_lang": cfg.get("promptLang") or "zh",
                "media_type": "mp3",
                "streaming_mode": False,
            }
            request = urllib.request.Request(
                f"{url}/tts",
                data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                headers={"content-type": "application/json"},
                method="POST",
            )
        else:
            payload = {"text": text, "reference_audio": str(cfg["refAudio"]),
                       "prompt_text": cfg.get("promptText") or "",
                       "language": cfg.get("textLang") or "zh"}
            request = urllib.request.Request(
                f"{url}/tts",
                data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                headers={"content-type": "application/json"},
                method="POST",
            )
        with urllib.request.urlopen(request, timeout=int(cfg["timeout"])) as response:
            data = response.read()
        if not data or len(data) < 800:
            return False, f"返回内容过小（{len(data)} 字节）"
        Path(out_path).write_bytes(data)
        return True, f"{len(data)} 字节"
    except Exception as error:  # noqa: BLE001
        return False, f"{type(error).__name__}: {error}"
