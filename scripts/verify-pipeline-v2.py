"""在真实素材上验证四件事：拆场 beats / 类型打分 / 写稿硬规则 / 时间线 8 条验收。"""
from __future__ import annotations

import json
import os
import pathlib
import sys
import time

PIPE = pathlib.Path(__file__).resolve().parents[1] / 'pipeline'
sys.path.insert(0, str(PIPE))

import bgm_map  # noqa: E402
import review_flow as rf  # noqa: E402
import script_spec  # noqa: E402
import story_graph  # noqa: E402
import timeline  # noqa: E402

SRT = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else pathlib.Path(__file__).resolve().parents[1] / '.review-runs/tn2/01-transcript.srt'
OUT = pathlib.Path(__file__).resolve().parents[2] / 'NarratoAI-analysis'
OUT.mkdir(parents=True, exist_ok=True)


def llm_json(prompt, system="", temperature=0.2):
    return rf.llm_json(prompt, system=system, temperature=temperature)


def llm_chat(prompt, system="", temperature=0.9):
    return rf.llm_chat(prompt, system=system, temperature=temperature, timeout=300)


def main() -> int:
    text = rf.read_text(SRT)
    print(f"=== 素材：{SRT.name}，{len(text)} 字 ===")

    t0 = time.time()
    story = story_graph.extract(text, llm=llm_json, drama="太奶奶", on_log=lambda m: print("  " + m))
    (OUT / "story-verify.json").write_text(json.dumps(story, ensure_ascii=False, indent=2), encoding="utf-8")
    drama = story["drama"]
    genre = drama["genre"]
    print(f"\n用时 {time.time()-t0:.0f}s")
    print(f"人物 {len(story['characters'])}｜关系 {len(story['relations'])}｜beats {len(story['beats'])}｜"
          f"强拍 {story['coverage']['strong']}｜钩子 {story['coverage']['hook']}")
    print(f"类型：{genre['primary']}（副 {genre['secondary']}）")
    print("打分：" + "、".join(f"{item['dimension']}{item['score']}" for item in genre["ranked"]))
    print(f"片头 @{drama['hook_beat']} → 停点 @{drama['cliff_beat']}")

    print("\n--- 人物 ---")
    for item in story["characters"][:8]:
        print(f"  {item['id']} {item['name']}（{item['role']}）别名：{'、'.join(item['aliases']) or '无'}")

    print("\n--- 关系 ---")
    for item in story["relations"][:8]:
        print(f"  {item['a']}–{item['b']} {item['type']}：{item['note']}")

    print("\n--- beats（按重要度前 8 条）---")
    for beat in sorted(story["beats"], key=lambda b: b["importance"], reverse=True)[:8]:
        star = "★" * beat["importance"]
        print(f"  {beat['id']} [{beat['start'][:8]}–{beat['end'][:8]} {beat['seconds']}s] {star} "
              f"{beat['what']}　「{beat['line']}」({beat['type']}/{beat['emotion']})")

    print("\n=== 写稿：两版风格，带硬规则自检 ===")
    block = story_graph.render_beat_block(story, limit=24)
    best = None
    for style in ["悬念钩子", "毒舌吐槽"]:
        outcome = script_spec.generate(llm_chat, story_block=block + f"\n\n口吻要求：{style}",
                                       style=style, word_count=420, target_chars=420, attempts=2)
        check = outcome["check"]
        print(f"\n[{style}] {check['stats']['chars']} 字 / {check['stats']['sentences']} 句 / "
              f"{outcome['tries']} 稿 / {'规则全过' if check['ok'] else '余 ' + str(len(check['issues'])) + ' 条'}")
        if check["issues"]:
            for item in check["issues"]:
                print(f"    ✗ {item['rule']}：{item['detail']}")
        print("    开头：" + check["stats"]["first"])
        print("    结尾：" + check["stats"]["last"])
        if best is None or len(check["issues"]) <= len(best[1]["issues"]):
            best = (outcome["text"], check, style)

    print("\n=== 时间线：目标原片占比 45% ===")
    lines = timeline.split_lines(best[0])
    plan = timeline.build_edl(lines, story, target_ratio=0.45)
    checks = timeline.check_edl(plan, story)
    print(f"总长 {plan['total']}s｜解说 {plan['narration']}s｜原片 {plan['original']}s｜"
          f"实际占比 {plan['ratio']*100:.1f}%（目标 {plan['targetRatio']*100:.0f}%）｜{len(plan['rows'])} 行")
    for item in checks:
        print(f"  {'✓' if item['ok'] else '✗'} {item['name']}：{item['detail']}")
    (OUT / "edl-verify.csv").write_text(timeline.to_csv(plan), encoding="utf-8-sig")

    print("\n=== BGM ===")
    picked = bgm_map.pick(genre["scores"], primary=genre["primary"], secondary=genre["secondary"])
    print("  " + picked["note"])
    for cue in bgm_map.cues_for(story)[:5]:
        print(f"  卡点 {cue['at']} → {cue['action']}（{cue['why']}）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
