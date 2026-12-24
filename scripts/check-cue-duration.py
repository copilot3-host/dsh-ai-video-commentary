"""核对：cue 声明的时长是否等于实际音频时长（不等就会让解说与画面错位）。"""
from __future__ import annotations

import json
import pathlib
import wave

PROJ = pathlib.Path.home() / "Documents" / "DSH AI视频解说" / "铁牛东北后妈不好惹-1-10-mwhgo039"
cfg = json.loads((PROJ / "project.json").read_text(encoding="utf-8"))["config"]
print("narrationTempo =", cfg.get("narrationTempo"),
      "| videoSpeed =", cfg.get("videoSpeed"),
      "| linePause =", cfg.get("linePause"),
      "| matchSourceLoudness =", cfg.get("matchSourceLoudness"))

cues = json.loads((PROJ / "output" / "cues.json").read_text(encoding="utf-8"))["cues"]
print(f"{'idx':>4} {'声明':>7} {'实际':>7} {'差':>7}  文本")
bad = 0
total_declared = 0.0
total_actual = 0.0
for cue in cues[:15]:
    path = PROJ / "work" / str(cue["file"])
    actual = -1.0
    try:
        with wave.open(str(path), "rb") as handle:
            actual = handle.getnframes() / handle.getframerate()
    except Exception:
        actual = -1.0
    declared = float(cue.get("duration") or 0)
    diff = actual - declared
    if abs(diff) > 0.15:
        bad += 1
    print(f"{cue['index']:>4} {declared:7.2f} {actual:7.2f} {diff:+7.2f}  {str(cue.get('text'))[:14]}")

for cue in cues:
    total_declared += float(cue.get("duration") or 0)
    path = PROJ / "work" / str(cue["file"])
    try:
        with wave.open(str(path), "rb") as handle:
            total_actual += handle.getnframes() / handle.getframerate()
    except Exception:
        pass

print(f"\n前 15 条里偏差 >0.15s：{bad} 条")
print(f"全片声明总时长 {total_declared:.1f}s / 实际音频总时长 {total_actual:.1f}s → 差 {total_actual - total_declared:+.1f}s")
