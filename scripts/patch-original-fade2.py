"""原声段淡入淡出（按真实缩进替换）。"""
from __future__ import annotations

import pathlib

P = pathlib.Path(__file__).resolve().parents[1] / 'pipeline/runner.py'
lines = P.read_text(encoding="utf-8").splitlines()

start = next(i for i, line in enumerate(lines) if '"-af", f"atrim=duration=' in line)
end = next(i for i in range(start, len(lines)) if '"-c:a", "aac", "-ar", "44100", "-ac", "2", "-b:a", "160k"' in lines[i])

new = [
    '            # 原声段淡入淡出，避免穿插处硬切爆音（解说段不加，免得削字头）',
    '            _kind = str(item.get("kind") or "").lower()',
    '            _span = frames / fps',
    '            _fade = min(0.12, max(0.05, _span / 6))',
    '            _af = f"atrim=duration={_span:.4f},asetpts=PTS-STARTPTS,aresample=44100"',
    '            if _kind == "original":',
    '                _af += f",afade=t=in:st=0:d={_fade:.3f},afade=t=out:st={max(0.0, _span - _fade):.3f}:d={_fade:.3f}"',
    '            "-af", _af,',
]
lines[start:end] = new + ['            "-c:a", "aac", "-ar", "44100", "-ac", "2", "-b:a", "160k",']
P.write_text("\n".join(lines) + "\n", encoding="utf-8")
print("已替换切片音频链：原声段淡入淡出")
