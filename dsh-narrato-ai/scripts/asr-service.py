#!/usr/bin/env python
"""本地 ASR 服务：在 127.0.0.1:7860 上冒充 FunASR-Pack，实际用 faster-whisper 转写。

NarratoAI 的「本地 FunASR-Pack」后端会依次打 `/asr` 和 `/v1/audio/transcriptions`，
按 OpenAI verbose_json 的 `segments` 解析。这里把这两个端点都实现了，字幕转写按钮
就能在完全离线的情况下工作（FunASR-Pack 本身要几百 MB 依赖，没必要再装）。

启动：
    python scripts/asr-service.py                # 默认 127.0.0.1:7860
    ASR_PORT=7861 ASR_MODEL=medium python scripts/asr-service.py

仅标准库 + faster-whisper（复用 dsh-ai-video-commentary 的 .pipeline-deps）。
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

MAX_UPLOAD = 512 * 1024 * 1024
HOST = os.environ.get("ASR_HOST", "127.0.0.1")
PORT = int(os.environ.get("ASR_PORT", "7860"))
MODEL_NAME = os.environ.get("ASR_MODEL", "small")
CJK = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")


def _bootstrap_deps() -> None:
    here = Path(__file__).resolve()
    for candidate in (
        here.parents[2] / "dsh-ai-video-commentary" / ".pipeline-deps",
        here.parents[1] / ".pipeline-deps",
        # 桌面版：app-plugin/dsh-narrato-ai/scripts -> app-plugin/.pipeline-deps
        here.parents[2] / ".pipeline-deps",
    ):
        if candidate.is_dir() and str(candidate) not in sys.path:
            sys.path.insert(0, str(candidate))


_bootstrap_deps()

_MODEL = None
_MODEL_LOCK = threading.Lock()


def log(message: str) -> None:
    print(f"[asr-service] {message}", flush=True)


def model_dir() -> Path:
    return Path(
        os.environ.get("DSH_AI_VIDEO_MODEL_DIR")
        or Path.home() / "Documents" / "DSH AI视频解说" / ".models"
    )


def get_model():
    global _MODEL
    with _MODEL_LOCK:
        if _MODEL is None:
            from faster_whisper import WhisperModel
            os.environ.setdefault("HF_HUB_OFFLINE", "1")
            os.environ.setdefault("HF_HUB_DISABLE_XET", "1")
            os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
            started = time.time()
            log(f"加载模型 {MODEL_NAME} …")
            _MODEL = WhisperModel(MODEL_NAME, device="cpu", compute_type="int8", download_root=str(model_dir()))
            log(f"模型就绪（{time.time() - started:.1f}s）")
        return _MODEL


def find_ffmpeg() -> str:
    env = os.environ.get("DSH_AI_VIDEO_FFMPEG")
    if env and Path(env).is_file():
        return env
    for candidate in (
        Path.home() / "AppData" / "Local" / "DSH-AIVideo" / "bin" / "ffmpeg.exe",
        Path(__file__).resolve().parents[2] / "dsh-ai-video-commentary" / "bin" / "ffmpeg.exe",
        # 桌面版内置 FFmpeg：app-plugin/bin/ffmpeg.exe
        Path(__file__).resolve().parents[2] / "bin" / "ffmpeg.exe",
    ):
        if candidate.is_file():
            return str(candidate)
    return "ffmpeg"


# Windows：内部 ffmpeg 不能弹窗
_NO_WINDOW = 0x08000000 if os.name == "nt" else 0
FFMPEG = find_ffmpeg()


def decode_pcm(media: Path, workdir: Path):
    import numpy as np

    wav = workdir / "audio.wav"
    subprocess.run(
        [FFMPEG, "-hide_banner", "-loglevel", "error", "-y", "-i", str(media),
         "-vn", "-ac", "1", "-ar", "16000", "-f", "wav", str(wav)],
        check=True, capture_output=True, creationflags=_NO_WINDOW,
    )
    with wave.open(str(wav), "rb") as handle:
        frames = handle.readframes(handle.getnframes())
        rate = handle.getframerate() or 16000
    wav.unlink(missing_ok=True)
    samples = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
    duration = len(samples) / float(rate)
    return samples, duration


def tidy(text: str) -> str:
    value = re.sub(r"\s+", " ", (text or "").strip())
    value = re.sub(rf"(?<={CJK.pattern}) (?={CJK.pattern})", "", value)
    # whisper 中文常给半角标点，字幕里统一成全角（只在汉字旁边换，别动数字/英文）
    for half, full in ((",", "，"), ("?", "？"), ("!", "！"), (":", "："), (";", "；")):
        value = re.sub(rf"(?<={CJK.pattern}){re.escape(half)}", full, value)
        value = re.sub(rf"{re.escape(half)}(?={CJK.pattern})", full, value)
    return value


def transcribe(media: Path) -> dict:
    # 繁体字形收敛（whisper 中文偶尔整段漂成繁体，烧进成片会出事）
    trad = str.maketrans({
        "愛": "爱", "邊": "边", "車": "车", "傳": "传", "從": "从", "點": "点", "東": "东",
        "對": "对", "發": "发", "髮": "发", "該": "该", "個": "个", "給": "给", "關": "关",
        "國": "国", "過": "过", "還": "还", "後": "后", "話": "话", "壞": "坏", "會": "会",
        "幾": "几", "間": "间", "見": "见", "覺": "觉", "開": "开", "來": "来", "裡": "里",
        "馬": "马", "麼": "么", "沒": "没", "們": "们", "錢": "钱", "請": "请", "讓": "让",
        "時": "时", "實": "实", "雙": "双", "誰": "谁", "說": "说", "聽": "听", "統": "统",
        "頭": "头", "為": "为", "問": "问", "無": "无", "現": "现", "寫": "写", "謝": "谢",
        "樣": "样", "應": "应", "語": "语", "這": "这", "種": "种", "專": "专", "業": "业",
        "學": "学", "醫": "医", "藥": "药", "樓": "楼", "歲": "岁", "萬": "万", "億": "亿",
        "錯": "错", "題": "题", "與": "与", "師": "师", "親": "亲", "媽": "妈", "爺": "爷",
        "寶": "宝", "敗": "败", "報": "报", "殘": "残", "處": "处", "兒": "儿", "瘋": "疯",
        "婦": "妇", "貴": "贵", "機": "机", "計": "计", "記": "记", "將": "将", "臉": "脸",
        "門": "门", "滅": "灭", "氣": "气", "聲": "声", "勝": "胜", "屍": "尸", "書": "书",
        "體": "体", "證": "证", "終": "终", "俠": "侠", "鬱": "郁", "緣": "缘", "騙": "骗",
        "劍": "剑", "戲": "戏", "傑": "杰", "蘭": "兰", "麗": "丽", "龍": "龙", "鳳": "凤",
        "雲": "云", "夢": "梦", "憶": "忆", "遺": "遗", "尋": "寻", "隱": "隐", "瞞": "瞒",
        "據": "据", "審": "审", "訊": "讯", "護": "护", "軍": "军", "隊": "队", "宮": "宫",
        "閣": "阁", "橋": "桥", "輛": "辆", "隻": "只", "飛": "飞", "場": "场", "碼": "码",
        "貿": "贸", "銀": "银", "財": "财", "貧": "贫", "窮": "穷", "階": "阶", "層": "层",
        "農": "农", "喪": "丧", "歎": "叹", "懼": "惧", "憂": "忧", "憐": "怜", "憫": "悯",
        "癡": "痴", "魘": "魇", "興": "兴", "嬪": "嫔", "嬸": "婶", "妳": "你",
    })

    work = Path(tempfile.mkdtemp(prefix="asr-svc-"))
    try:
        audio, duration = decode_pcm(media, work)
    finally:
        pass
    model = get_model()
    segments, info = model.transcribe(
        audio,
        language="zh",
        initial_prompt="以下是简体中文短剧的原声台词，请用简体中文转写。",
        vad_filter=True,
        word_timestamps=False,
        beam_size=1,
        condition_on_previous_text=False,
    )
    rows = []
    for index, segment in enumerate(segments, start=1):
        text = tidy((segment.text or "").translate(trad))
        # 只留真正有字的段：whisper 在纯音乐/尖叫处会吐出 "." "啊" 这类噪声段
        if not text or not re.search(r"[A-Za-z0-9\u4e00-\u9fff]", text):
            continue
        if len(text) <= 1 and not CJK.search(text):
            continue
        rows.append({
            "id": len(rows) + 1,
            "start": round(float(segment.start), 3),
            "end": round(float(segment.end), 3),
            "text": text,
        })
    for leftover in work.iterdir():
        leftover.unlink(missing_ok=True)
    work.rmdir()
    return {
        "ok": True,
        "engine": "faster-whisper",
        "model": MODEL_NAME,
        "language": "zh",
        "duration": round(float(getattr(info, "duration", duration) or duration), 3),
        "text": "".join(row["text"] for row in rows),
        "segments": rows,
    }


def parse_multipart(content_type: str, body: bytes) -> dict:
    """极简 multipart/form-data 解析：只要 file 字段的字节。"""
    match = re.search(r"boundary=([^;]+)", content_type or "")
    if not match:
        return {}
    boundary = ("--" + match.group(1).strip().strip('"')).encode()
    parts = {}
    for chunk in body.split(boundary):
        if not chunk or chunk in (b"--\r\n", b"--"):
            continue
        chunk = chunk.lstrip(b"\r\n")
        if b"\r\n\r\n" not in chunk:
            continue
        head, payload = chunk.split(b"\r\n\r\n", 1)
        payload = payload[:-2] if payload.endswith(b"\r\n") else payload
        name_match = re.search(rb'name="([^"]+)"', head)
        file_match = re.search(rb'filename="([^"]*)"', head)
        if not name_match:
            continue
        name = name_match.group(1).decode("utf-8", "replace")
        filename = file_match.group(1).decode("utf-8", "replace") if file_match else ""
        parts[name] = {"filename": filename, "data": payload}
    return parts


class Handler(BaseHTTPRequestHandler):
    server_version = "LocalASR/1.0"

    def log_message(self, fmt, *args):  # 安静一点
        log(fmt % args)

    def _json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("content-type", "application/json; charset=utf-8")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = self.path.split("?")[0].rstrip("/") or "/"
        if path in ("/", "/health"):
            return self._json(200, {
                "ok": True,
                "service": "local-asr",
                "engine": "faster-whisper",
                "model": MODEL_NAME,
                "endpoints": ["/asr", "/v1/audio/transcriptions"],
            })
        return self._json(404, {"ok": False, "error": f"unknown path {path}"})

    def do_POST(self):
        path = self.path.split("?")[0].rstrip("/")
        if path not in ("/asr", "/v1/audio/transcriptions"):
            return self._json(404, {"ok": False, "error": f"unknown path {path}"})
        length = int(self.headers.get("content-length") or 0)
        if length <= 0 or length > MAX_UPLOAD:
            return self._json(400, {"ok": False, "error": "文件为空或过大"})
        body = self.rfile.read(length)
        parts = parse_multipart(self.headers.get("content-type", ""), body)
        upload = parts.get("file")
        if not upload or not upload["data"]:
            return self._json(400, {"ok": False, "error": "缺少 file 字段"})
        suffix = Path(upload["filename"] or "upload.mp4").suffix or ".mp4"
        work = Path(tempfile.mkdtemp(prefix="asr-up-"))
        media = work / f"input{suffix}"
        media.write_bytes(upload["data"])
        tick = time.time()
        try:
            result = transcribe(media)
        except Exception as error:  # noqa: BLE001
            log(f"转写失败: {type(error).__name__}: {error}")
            return self._json(500, {"ok": False, "error": f"{type(error).__name__}: {error}"})
        finally:
            media.unlink(missing_ok=True)
            try:
                work.rmdir()
            except OSError:
                pass
        log(f"完成 {media.name} → {len(result['segments'])} 段 / {time.time() - tick:.1f}s")
        return self._json(200, result)


ASR_PID_FILE = Path(__file__).resolve().parent.parent / ".asr-service.pid"


def main() -> int:
    try:
        ASR_PID_FILE.write_text(str(os.getpid()), encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    log(f"listening on http://{HOST}:{PORT}（model={MODEL_NAME}, ffmpeg={FFMPEG}）")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        log("收到中断，退出")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
