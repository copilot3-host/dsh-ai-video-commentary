"""多集字幕必须拼成一条连续时间轴：第 N 集的字幕按前面所有集的时长整体后移。

不修的后果（实测 r1112223545，18 集）：
    每集 SRT 都从 00:00:00 开始，直接拼在一起 → 时间码全部重叠，
    统计出"覆盖 166.31s / 26 字每秒"，beats 吸附到错集，EDL 原片顺序全乱。
"""

from __future__ import annotations

import pathlib

P = pathlib.Path(__file__).resolve().parents[1] / 'pipeline/review_flow.py'
text = P.read_text(encoding="utf-8")

if "def _shift_srt(" in text:
    print("已有偏移逻辑，跳过")
    raise SystemExit(0)

helper = '''

def _srt_seconds(stamp: str) -> float:
    match = re.match(r"(\\d{1,2}):(\\d{2}):(\\d{2})[,.](\\d{1,3})", str(stamp or ""))
    if not match:
        return 0.0
    hour, minute, second, ms = match.groups()
    return int(hour) * 3600 + int(minute) * 60 + int(second) + int(ms) / 1000.0


def _srt_stamp(value: float) -> str:
    total = max(0, int(round(float(value) * 1000)))
    hour, total = divmod(total, 3600000)
    minute, total = divmod(total, 60000)
    second, ms = divmod(total, 1000)
    return f"{hour:02d}:{minute:02d}:{second:02d},{ms:03d}"


def _shift_srt(body: str, offset: float) -> str:
    """把一段 SRT 的所有时间码整体后移 offset 秒（多集拼接用）。"""
    if offset <= 0:
        return body
    pattern = re.compile(r"(\\d{1,2}:\\d{2}:\\d{2}[,.]\\d{1,3})\\s*-->\\s*(\\d{1,2}:\\d{2}:\\d{2}[,.]\\d{1,3})")

    def repl(match):
        start = _srt_seconds(match.group(1)) + offset
        end = _srt_seconds(match.group(2)) + offset
        return f"{_srt_stamp(start)} --> {_srt_stamp(end)}"

    return pattern.sub(repl, body)

'''
anchor = "def stage_asr(state: dict, out: Path, params: dict) -> tuple[dict, list[str], list[str]]:"
if anchor not in text:
    raise SystemExit("找不到 stage_asr")
text = text.replace(anchor, helper + anchor, 1)

# 在拼接循环里按累计时长做偏移
old = '''            blocks.append(f"# 视频 {index}: {path.name}\\n\\n{body.strip()}")'''
new = '''            duration = float(probe(str(path)).get("duration") or 0) or (max(
                (_srt_seconds(m.group(0)) for m in re.finditer(r"\\d{1,2}:\\d{2}:\\d{2}[,.]\\d{1,3}", body)), default=0.0))
            body = _shift_srt(body.strip(), offset)
            blocks.append(f"# 视频 {index}: {path.name}\\n\\n{body}")
            log.append(f"  第 {index} 集从 {_srt_stamp(offset)} 起算（本集 {duration:.1f}s）")
            offsets.append({"index": index, "name": path.name, "offset": round(offset, 3),
                            "duration": round(duration, 3)})
            offset += duration'''
if old not in text:
    raise SystemExit("找不到拼接行")
text = text.replace(old, new, 1)

# 初始化 offset / offsets
old2 = '''        blocks: list[str] = []
        total_started = time.time()
        hit = 0'''
new2 = '''        blocks: list[str] = []
        offsets: list[dict] = []
        offset = 0.0
        total_started = time.time()
        hit = 0'''
if old2 not in text:
    raise SystemExit("找不到 blocks 初始化")
text = text.replace(old2, new2, 1)

# 把 offsets 记进 state（后续 EDL 做集号映射要用）
old3 = '''        target.write_text("\\n\\n".join(blocks), encoding="utf-8")
        origin = f"本地 ASR（{len(blocks)} 集，缓存命中 {hit}）"'''
new3 = '''        target.write_text("\\n\\n".join(blocks), encoding="utf-8")
        state["episodeOffsets"] = offsets
        origin = f"本地 ASR（{len(blocks)} 集，缓存命中 {hit}）"'''
if old3 not in text:
    raise SystemExit("找不到写入台词稿")
text = text.replace(old3, new3, 1)

P.write_text(text, encoding="utf-8")
print("多集时间轴偏移已加")
