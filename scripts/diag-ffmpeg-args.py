"""定位 ffmpeg 打不开该素材的原因：逐个变量试。"""
from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "pipeline"))
import review_flow as rf  # noqa: E402

PROJ = pathlib.Path.home() / "Documents" / "DSH AI视频解说" / "review" / "r1112235805" / "state.json"
state = json.loads(PROJ.read_text(encoding="utf-8"))
video = state["materials"][0]
print("video:", video)
print("exists:", pathlib.Path(video).is_file())

FF = os.environ.get("DSH_AI_VIDEO_FFMPEG", "ffmpeg")
out = pathlib.Path(__file__).resolve().parents[1] / '.review-runs'
out.mkdir(parents=True, exist_ok=True)
target = str(out / "ref-test.wav")

NO_WINDOW = 0x08000000 if os.name == "nt" else 0
VARIANTS = {
    "① 无 -ss/-t（ASR 同款）":
        [FF, "-y", "-hide_banner", "-loglevel", "error", "-i", video, "-vn", "-ac", "1", "-ar", "16000", target],
    "② -ss 在 -i 之后":
        [FF, "-y", "-hide_banner", "-loglevel", "error", "-i", video, "-ss", "10", "-t", "6",
         "-vn", "-ac", "1", "-ar", "16000", target],
    "③ -ss 在 -i 之前（我原来的写法）":
        [FF, "-y", "-hide_banner", "-loglevel", "error", "-ss", "10", "-t", "6", "-i", video,
         "-vn", "-ac", "1", "-ar", "16000", target],
    "④ 输出到 AppData 临时目录":
        [FF, "-y", "-hide_banner", "-loglevel", "error", "-ss", "10", "-t", "6", "-i", video,
         "-vn", "-ac", "1", "-ar", "16000", os.path.join(os.environ.get("TEMP", "."), "ref-test.wav")],
}

for label, cmd in VARIANTS.items():
    pathlib.Path(target).unlink(missing_ok=True)
    result = subprocess.run(cmd, capture_output=True, timeout=180, creationflags=NO_WINDOW)
    tail = (result.stderr or b"").decode("utf-8", "replace").strip().splitlines()[-1:] or [""]
    size = pathlib.Path(target).stat().st_size if pathlib.Path(target).is_file() else 0
    print(f"{label}: rc={result.returncode} size={size}  {tail[0][:90]}")

print("\n=== 用 asr-cache 里已有的 wav 做参考音（最省事） ===")
cache = pathlib.Path.home() / "Documents" / "DSH AI视频解说" / "review" / "r1112235805" / "asr-cache"
print("cache dir exists:", cache.is_dir())
if cache.is_dir():
    wavs = sorted(cache.glob("*.wav"))[:3]
    print("wav 数量:", len(list(cache.glob("*.wav"))), "示例:", [p.name for p in wavs])
