"""验证 12 种风格规格是否真的改变文案：抽 3 种对比开头与相似度。"""
from __future__ import annotations

import difflib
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
story = json.loads((RUN / "03-assets.json").read_text(encoding="utf-8"))
subtitles = (RUN / "01-transcript.srt").read_text(encoding="utf-8", errors="replace")
block = story_graph.render_beat_block(story, limit=20)
background = story_graph.render_background_block(story)
names = [str(item.get("name")) for item in (story.get("characters") or [])]


def llm(prompt, system="", temperature=0.9):
    return rf.llm_chat(prompt, system=system, temperature=temperature, timeout=300)


outputs = {}
for style in ["简洁直接", "幽默诙谐", "专业分析"]:
    started = time.time()
    outcome = script_spec.generate(
        llm, story_block=block, background_block=background,
        subtitles=subtitles, characters=names,
        style=style, word_count=300, target_chars=300, attempts=1,
    )
    body = re.sub(r"@b\d+", "", outcome["text"])
    outputs[style] = body
    sentences = [s for s in re.split(r"[。！？!?\n]+", body) if s.strip()]
    print(f"\n[{style}] {len(re.sub(chr(92)+'s+', '', body))} 字 / {len(sentences)} 句 / {time.time()-started:.0f}s")
    print("  开头1:", sentences[0][:60] if sentences else "")
    print("  开头2:", sentences[1][:60] if len(sentences) > 1 else "")
    print("  结尾 :", sentences[-1][:60] if sentences else "")

names_done = list(outputs)
print("\n=== 两两相似度（越低越说明风格真的不同）===")
for i in range(len(names_done)):
    for j in range(i + 1, len(names_done)):
        a = re.sub(r"[\s，。！？、；：“”‘’（）《》…—\-·]+", "", outputs[names_done[i]])
        b = re.sub(r"[\s，。！？、；：“”‘’（）《》…—\-·]+", "", outputs[names_done[j]])
        ratio = difflib.SequenceMatcher(None, a, b).ratio()
        print(f"  {names_done[i]} vs {names_done[j]}: {ratio:.3f}")
