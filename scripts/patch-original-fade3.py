"""修正上一步写坏的地方：把音频淡入淡出计算移到 cmd 列表外。"""
from __future__ import annotations

import pathlib

P = pathlib.Path(__file__).resolve().parents[1] / 'pipeline/runner.py'
lines = P.read_text(encoding="utf-8").splitlines()

# 找到 cmd += [ 起点（含 -frames:v 的那一块）与结束的 ]
start = next(i for i, line in enumerate(lines) if '"-frames:v", str(frames),' in line)
# 该块的起始应是上一条 "cmd += ["
block_start = start
while not lines[block_start].strip().startswith("cmd += ["):
    block_start -= 1
block_end = next(i for i in range(start, len(lines)) if lines[i].strip() == "]")

new_block = '''        _kind = str(item.get("kind") or "").lower()
        _span = frames / fps
        _fade = min(0.12, max(0.05, _span / 6))
        _af = f"atrim=duration={_span:.4f},asetpts=PTS-STARTPTS,aresample=44100"
        if _kind == "original":
            # 原声段淡入淡出：穿插处不再硬切爆音（解说段不加，免得削掉字头）
            _af += (f",afade=t=in:st=0:d={_fade:.3f}"
                    f",afade=t=out:st={max(0.0, _span - _fade):.3f}:d={_fade:.3f}")
        cmd += [
            "-frames:v", str(frames),
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
            # 保留原声：后面混音要做原声层，不能在这里丢掉
            "-af", _af,
            "-c:a", "aac", "-ar", "44100", "-ac", "2", "-b:a", "160k",
            str(clip),
        ]'''.splitlines()

lines[block_start:block_end + 1] = new_block
P.write_text("\n".join(lines) + "\n", encoding="utf-8")
print("已修正切片音频块")
