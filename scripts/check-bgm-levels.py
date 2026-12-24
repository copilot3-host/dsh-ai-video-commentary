"""算一下新语义下滑杆每个档位对应的 BGM 实际响度（目标 -22 LUFS）。"""
from __future__ import annotations

import glob
import math
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "pipeline"))
import runner as r  # noqa: E402

TARGET = -22.0
print("曲子".ljust(30), "实测LUFS".rjust(9), "  滑杆 0.6 / 1.0 / 1.3 时的 BGM 响度")
for path in sorted(glob.glob("assets/bgm/*.mp3"))[:4]:
    lufs = r.measure_loudness(path)
    if lufs is None:
        continue
    norm = max(0.05, min(6.0, 10 ** ((TARGET - lufs) / 20)))
    cells = []
    for volume in (0.6, 1.0, 1.3):
        final = max(0.01, volume * norm)
        cells.append(f"{volume:.1f} → {lufs + 20 * math.log10(final):.1f} LUFS")
    print(pathlib.Path(path).name[:28].ljust(30), f"{lufs:8.1f}", "  " + " | ".join(cells))

print()
print("参考：解说约 -14 LUFS；目标 -22 = 比解说低 8 dB（能听清但不抢）；滑杆 1.3 ≈ -20（更明显，仍留 6 dB 余量）")
print("旁白一开口 sidechaincompress 再压 8:1，实际听感还会更退一层。")
