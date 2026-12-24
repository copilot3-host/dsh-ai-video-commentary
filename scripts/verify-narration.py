"""用新三段式生成一版文案，量化「复述率」并与字幕对比。"""
from __future__ import annotations

import json
import pathlib
import re
import sys
import time

PIPE = pathlib.Path(__file__).resolve().parents[1] / 'pipeline'
sys.path.insert(0, str(PIPE))

import review_flow as rf  # noqa: E402
import script_spec  # noqa: E402
import story_graph  # noqa: E402

RUN = pathlib.Path(__file__).resolve().parents[1] / '.review-runs/tn2'
if not (RUN / "03-assets.json").is_file():
    RUN = pathlib.Path.home() / "Documents" / "DSH AI视频解说" / "review" / "tn2"

story = json.loads((RUN / "03-assets.json").read_text(encoding="utf-8"))
subtitles = (RUN / "01-transcript.srt").read_text(encoding="utf-8", errors="replace")
print(f"story: {len(story.get('beats') or [])} 拍 / 人物 {len(story.get('characters') or [])}")


def llm(prompt, system="", temperature=0.9):
    return rf.llm_chat(prompt, system=system, temperature=temperature, timeout=300)


block = story_graph.render_beat_block(story, limit=24)
background = story_graph.render_background_block(story)
names = [str(item.get("name")) for item in (story.get("characters") or [])]

for style in ["悬念钩子"]:
    started = time.time()
    outcome = script_spec.generate(
        llm, story_block=block, background_block=background,
        subtitles=subtitles, characters=names,
        style=style, word_count=420, target_chars=420, attempts=2,
    )
    check = outcome["check"]
    print(f"\n[{style}] {check['stats']['chars']} 字 / {check['stats']['sentences']} 句 / {outcome['tries']} 稿 / {time.time()-started:.0f}s")
    print("issues:", [(item["rule"], item["detail"][:40]) for item in check["issues"]])

    body = outcome["text"]
    clean = re.sub(r"@b\d+", "", body)
    (RUN / "06-copy-newstyle.md").write_text(clean, encoding="utf-8")

    copy_grams = {re.sub(r"[^\u4e00-\u9fa5A-Za-z0-9]", "", clean)[i:i + 4]
                  for i in range(max(0, len(re.sub(r"[^\u4e00-\u9fa5A-Za-z0-9]", "", clean)) - 3))}
    src = re.sub(r"[^\u4e00-\u9fa5A-Za-z0-9]", "", subtitles)
    src_grams = {src[i:i + 4] for i in range(max(0, len(src) - 3))}
    ratio = len(copy_grams & src_grams) / max(1, len(copy_grams))
    print(f"复述率：{ratio*100:.1f}%（与字幕 4-gram 重合）")

    print("\n--- 新文案前 8 句 ---")
    for index, sentence in enumerate([s for s in re.split(r"[。！？!?\n]+", clean) if s.strip()][:8], start=1):
        print(f"  {index}. {sentence}")

    old = RUN / "06-copy-悬念钩子.md"
    if old.is_file():
        old_text = old.read_text(encoding="utf-8", errors="replace")
        oc = {re.sub(r"[^\u4e00-\u9fa5A-Za-z0-9]", "", old_text)[i:i + 4]
              for i in range(max(0, len(re.sub(r"[^\u4e00-\u9fa5A-Za-z0-9]", "", old_text)) - 3))}
        old_ratio = len(oc & src_grams) / max(1, len(oc))
        print(f"\n对比：旧版复述率 {old_ratio*100:.1f}% → 新版 {ratio*100:.1f}%")
