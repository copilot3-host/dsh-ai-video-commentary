#!/usr/bin/env python
"""原片 → SRT：用插件里已缓存的 faster-whisper 模型把短剧原片转成标准字幕。

产出两份（默认 both）：
  1. 视频同目录同名 .srt —— NarratoAI 面板「选视频 → 自动猜同名字幕」直接命中；
  2. NarratoAI/resource/srt/<同名>.srt —— 面板留空时 NarratoAI 的自动回退也找得到。

用法：
  python scripts/make-srt.py "C:\\...\\原片\\某部剧"            # 整部
  python scripts/make-srt.py "C:\\...\\原片" --only 重生七零     # 目录下按关键词挑
  python scripts/make-srt.py video.mp4 --model medium --force    # 单集、换模型、覆盖

所有输出都是 UTF-8 无 BOM、CRLF 换行——NarratoAI 的 bridge 按 UTF-8 读字幕，
GBK 存的中文会整段变乱码。
"""

from __future__ import annotations

import argparse
import os
import re
import sys
import time
from pathlib import Path

VIDEO_EXT = {".mp4", ".mov", ".mkv", ".avi", ".wmv", ".flv", ".webm", ".m4v", ".ts", ".mts"}
CJK = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")


def _bootstrap_deps() -> None:
    """ASR 依赖装在插件的 .pipeline-deps 里，不设 PYTHONPATH 也能直接跑。"""
    here = Path(__file__).resolve()
    candidates = [
        here.parents[1] / ".pipeline-deps",
        here.parents[2] / "dsh-ai-video-commentary" / ".pipeline-deps",
    ]
    for candidate in candidates:
        if candidate.is_dir() and str(candidate) not in sys.path:
            sys.path.insert(0, str(candidate))


_bootstrap_deps()

# whisper 的中文偶尔会漂成繁体（“最終殘死”“江野勳得之后”），成片字幕不能这样。
# 这张表只放「繁体专用字形」，简体文本里不会出现，替换不可能伤到正常内容。
TRAD_MAP = str.maketrans({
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
    "寶": "宝", "陳": "陈", "張": "张", "劉": "刘", "楊": "杨", "趙": "赵", "黃": "黄",
    "敗": "败", "報": "报", "殘": "残", "處": "处", "兒": "儿", "瘋": "疯", "婦": "妇",
    "貴": "贵", "機": "机", "計": "计", "記": "记", "將": "将", "臉": "脸", "門": "门",
    "滅": "灭", "氣": "气", "聲": "声", "勝": "胜", "屍": "尸", "書": "书", "體": "体",
    "勳": "勋", "證": "证", "終": "终", "俠": "侠", "鬱": "郁", "緣": "缘", "騙": "骗",
    "劍": "剑", "戲": "戏", "傑": "杰", "蘭": "兰", "麗": "丽", "龍": "龙", "鳳": "凤",
    "雲": "云", "夢": "梦", "憶": "忆", "遺": "遗", "尋": "寻", "隱": "隐", "瞞": "瞒",
    "據": "据", "審": "审", "訊": "讯", "護": "护", "軍": "军", "隊": "队", "宮": "宫",
    "閣": "阁", "橋": "桥", "輛": "辆", "隻": "只", "飛": "飞", "場": "场", "碼": "码",
    "貿": "贸", "銀": "银", "財": "财", "貧": "贫", "窮": "穷", "階": "阶", "層": "层",
    "農": "农", "喪": "丧", "歎": "叹", "懼": "惧", "憂": "忧", "憐": "怜", "憫": "悯",
    "癡": "痴", "魘": "魇", "興": "兴", "嬪": "嫔", "嬸": "婶", "妳": "你", "祂": "他",
})

# 检测用的繁体专用字（比上表宽一点，命中就说明这段文本可能整片漂了）
TRAD_HINTS = set(TRAD_MAP.keys()) | set("殘決點麼")


def to_simplified(text: str) -> str:
    return text.translate(TRAD_MAP)


def log(message: str) -> None:
    print(message, flush=True)


def normalize_text(text: str) -> str:
    """压掉多余空白、去掉汉字间被模型塞的空格，并把繁体字形收敛成简体。"""
    value = re.sub(r"\s+", " ", (text or "").strip())
    value = re.sub(rf"(?<={CJK.pattern}) (?={CJK.pattern})", "", value)
    return to_simplified(value).strip()


def stamp(seconds: float) -> str:
    total_ms = max(0, int(round(float(seconds) * 1000)))
    hours, rest = divmod(total_ms, 3_600_000)
    minutes, rest = divmod(rest, 60_000)
    secs, millis = divmod(rest, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{millis:03d}"


def to_srt(segments: list[dict]) -> str:
    out = []
    index = 0
    for seg in segments:
        text = normalize_text(seg["text"])
        if not text or not CJK.search(text) and len(text) < 2:
            continue
        start, end = float(seg["start"]), float(seg["end"])
        if end <= start:
            end = start + 0.6
        index += 1
        out.append(f"{index}\r\n{stamp(start)} --> {stamp(end)}\r\n{text}\r\n")
    return "\r\n".join(out)


def find_ffmpeg() -> str:
    """插件自带 ffmpeg 优先，其次 LOCALAPPDATA 下的运行时。"""
    env = os.environ.get("DSH_AI_VIDEO_FFMPEG")
    if env and Path(env).is_file():
        return env
    roots = [
        Path.home() / "AppData" / "Local" / "DSH-AIVideo" / "bin" / "ffmpeg.exe",
        Path(__file__).resolve().parents[1] / "bin" / "ffmpeg.exe",
    ]
    for candidate in roots:
        if candidate.is_file():
            return str(candidate)
    return "ffmpeg"


def decode_pcm(video: Path, ffmpeg: str, workdir: Path):
    """用 ffmpeg 解成 16k 单声道 float32 numpy 数组。

    绕开 PyAV：这里装的 av 19 与 faster-whisper 1.0.3 的 `metadata_errors` 参数不兼容，
    直接喂 numpy 反而更稳（顺带省一次 av 解码的开销）。
    """
    import numpy as np
    import subprocess
    import wave

    wav = workdir / (video.stem + ".wav")
    cmd = [
        ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
        "-i", str(video), "-vn", "-ac", "1", "-ar", "16000", "-f", "wav", str(wav),
    ]
    subprocess.run(cmd, check=True, capture_output=True)
    with wave.open(str(wav), "rb") as handle:
        frames = handle.readframes(handle.getnframes())
    wav.unlink(missing_ok=True)
    samples = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
    return samples


def collect(targets: list[str], only: str | None) -> list[Path]:
    files: list[Path] = []
    for raw in targets:
        path = Path(raw).expanduser()
        if path.is_file() and path.suffix.lower() in VIDEO_EXT:
            files.append(path)
            continue
        if not path.is_dir():
            log(f"[skip] 不存在: {path}")
            continue
        for full in sorted(path.rglob("*")):
            if not full.is_file() or full.suffix.lower() not in VIDEO_EXT:
                continue
            if only and only not in str(full):
                continue
            files.append(full)
    return files


def main() -> int:
    parser = argparse.ArgumentParser(description="原片 → SRT（faster-whisper）")
    parser.add_argument("targets", nargs="+", help="视频文件或目录")
    parser.add_argument("--model", default="small", help="small / medium / large-v3（本地已缓存）")
    parser.add_argument("--model-dir", default="", help="模型缓存目录，默认 ~/Documents/DSH AI视频解说/.models")
    parser.add_argument("--only", default="", help="只处理路径里含这个关键词的文件")
    parser.add_argument("--force", action="store_true", help="已有 .srt 也重新转")
    parser.add_argument("--out-mode", default="both", choices=["beside", "resource", "both"], help="写到哪")
    parser.add_argument("--resource-dir", default="", help="NarratoAI 的 resource/srt 目录，默认自动找")
    parser.add_argument("--limit", type=int, default=0, help="最多处理几个（调试用）")
    parser.add_argument("--dry-run", action="store_true", help="只列要处理的文件")
    parser.add_argument(
        "--initial-prompt",
        default="以下是简体中文短剧的原声台词，请用简体中文转写。",
        help="喂给模型的引导语，逼它输出简体中文",
    )
    parser.add_argument("--fix-existing", action="store_true", help="不跑 ASR，只把已有 .srt 里的繁体字收敛成简体")
    args = parser.parse_args()

    files = collect(args.targets, args.only or None)
    if args.limit:
        files = files[: args.limit]
    if not files:
        log("没有匹配到视频文件")
        return 1
    log(f"待转写 {len(files)} 个文件")

    resource_dir = Path(args.resource_dir) if args.resource_dir else None
    if resource_dir is None and args.out_mode in ("resource", "both"):
        for base in Path(__file__).resolve().parents:
            candidate = base / "NarratoAI" / "resource" / "srt"
            if (base / "NarratoAI" / "resource").is_dir():
                resource_dir = candidate
                break
    if resource_dir is not None and args.out_mode in ("resource", "both"):
        resource_dir.mkdir(parents=True, exist_ok=True)
        log(f"resource 副本目录: {resource_dir}")

    if args.dry_run:
        for path in files:
            log(f"[dry] {path}")
        return 0

    if args.fix_existing:
        touched = 0
        for path in files:
            srt_beside = path.with_suffix(".srt")
            if not srt_beside.exists():
                continue
            text = srt_beside.read_text(encoding="utf-8")
            fixed = to_simplified(text)
            if fixed == text:
                continue
            srt_beside.write_bytes(fixed.encode("utf-8"))
            if resource_dir is not None and args.out_mode in ("resource", "both"):
                (resource_dir / f"{path.stem}.srt").write_bytes(fixed.encode("utf-8"))
            touched += 1
            log(f"[conv] {srt_beside.name}")
        log(f"繁体收敛完成：{touched} 个文件")
        return 0

    from faster_whisper import WhisperModel  # 延迟导入，--dry-run 不需要它

    model_dir = Path(
        args.model_dir
        or os.environ.get("DSH_AI_VIDEO_MODEL_DIR")
        or Path.home() / "Documents" / "DSH AI视频解说" / ".models"
    )
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    os.environ.setdefault("HF_HUB_DISABLE_XET", "1")
    os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")

    started = time.time()
    log(f"加载模型 {args.model}（缓存 {model_dir}）…")
    model = WhisperModel(
        args.model,
        device="cpu",
        compute_type="int8",
        download_root=str(model_dir),
    )
    log(f"模型就绪（{time.time() - started:.1f}s）")

    import tempfile

    ffmpeg = find_ffmpeg()
    log(f"ffmpeg: {ffmpeg}")
    workdir = Path(tempfile.mkdtemp(prefix="make-srt-"))

    done = 0
    failed = 0
    for path in files:
        srt_beside = path.with_suffix(".srt")
        if srt_beside.exists() and not args.force:
            log(f"[skip] 已有字幕: {path.name}")
            done += 1
            continue
        tick = time.time()
        try:
            audio = decode_pcm(path, ffmpeg, workdir)
            segments, info = model.transcribe(
                audio,
                language="zh",
                initial_prompt=args.initial_prompt or None,
                vad_filter=True,
                word_timestamps=False,
                beam_size=1,
                condition_on_previous_text=False,
            )
            rows = [
                {"start": float(s.start), "end": float(s.end), "text": s.text or ""}
                for s in segments
                if (s.text or "").strip()
            ]
            body = to_srt(rows)
            if not body:
                log(f"[warn] 没转出内容: {path.name}")
                failed += 1
                continue
            payload = body.encode("utf-8")
            if args.out_mode in ("beside", "both"):
                srt_beside.write_bytes(payload)
            if args.out_mode in ("resource", "both") and resource_dir is not None:
                (resource_dir / f"{path.stem}.srt").write_bytes(payload)
            cost = time.time() - tick
            ratio = cost / max(0.1, float(getattr(info, "duration", 0) or 0))
            log(f"[ok] {path.name} · {len(rows)} 段 · {cost:.0f}s · {ratio * 100:.0f}% 实时")
            done += 1
        except Exception as error:  # noqa: BLE001
            failed += 1
            log(f"[fail] {path.name}: {type(error).__name__}: {error}")
    log(f"完成：{done}/{len(files)}，失败 {failed}，总耗时 {time.time() - started:.0f}s")
    return 0 if failed == 0 else 2


if __name__ == "__main__":
    sys.exit(main())
