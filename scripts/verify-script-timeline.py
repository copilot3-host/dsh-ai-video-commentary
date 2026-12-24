"""用已保存的 story.json 复跑「写稿 + 时间线」，看规则与 8 条验收的最终结果。"""
from __future__ import annotations

import json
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

STORY = pathlib.Path(__file__).resolve().parents[2] / 'NarratoAI-analysis/story-verify.json'
OUT = STORY.parent


def llm_chat(prompt, system="", temperature=0.9):
    return rf.llm_chat(prompt, system=system, temperature=temperature, timeout=300)


def main() -> int:
    story = json.loads(STORY.read_text(encoding="utf-8"))
    drama = story["drama"]
    genre = drama["genre"]
    print(f"story: {len(story['characters'])} 人 / {len(story['relations'])} 关系 / "
          f"{len(story['beats'])} 拍 / 类型 {genre['primary']}（{genre['secondary']}）/ "
          f"片头 @{drama['hook_beat']} → 停点 @{drama['cliff_beat']}")

    block = story_graph.render_beat_block(story, limit=24)
    best = None
    for style in ["悬念钩子", "毒舌吐槽"]:
        started = time.time()
        outcome = script_spec.generate(llm_chat, story_block=block + f"\n\n口吻要求：{style}",
                                       style=style, word_count=420, target_chars=420, attempts=2)
        check = outcome["check"]
        stats = check["stats"]
        print(f"\n[{style}] {stats['chars']} 字 / {stats['sentences']} 句 / {outcome['tries']} 稿 / "
              f"{time.time() - started:.0f}s / 规则 {'全过' if check['ok'] else '余 ' + str(len(check['issues'])) + ' 条'}")
        for item in check["issues"]:
            print(f"    ✗ {item['rule']}：{item['detail']}")
        for item in check.get("warnings", []):
            print(f"    ⚠ {item['rule']}：{item['detail']}")
        print("    开头：" + stats["first"])
        print("    结尾：" + stats["last"])
        (OUT / f"copy-{style}.md").write_text(outcome["text"], encoding="utf-8")
        if best is None or len(check["issues"]) <= len(best[1]["issues"]):
            best = (outcome["text"], check, style)

    print(f"\n=== 时间线（用 {best[2]} 版，目标原片 45%）===")
    lines = timeline.split_lines(best[0])
    plan = timeline.build_edl(lines, story, target_ratio=0.45)
    print(f"总长 {plan['total']}s｜解说 {plan['narration']}s｜原片 {plan['original']}s｜"
          f"占比 {plan['ratio'] * 100:.1f}%（目标 45%）｜{len(plan['rows'])} 行")
    passed = 0
    for item in timeline.check_edl(plan, story):
        passed += 1 if item["ok"] else 0
        print(("✓ " if item["ok"] else "✗ ") + item["name"] + "：" + item["detail"])
    print(f"验收：{passed}/8 通过")
    (OUT / "edl-final.csv").write_text(timeline.to_csv(plan), encoding="utf-8-sig")
    (OUT / "edl-final.json").write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")

    picked = bgm_map.pick(genre["scores"], primary=genre["primary"], secondary=genre["secondary"])
    print("\nBGM：" + picked["note"])
    print("config 补丁：" + json.dumps(picked["patch"], ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
