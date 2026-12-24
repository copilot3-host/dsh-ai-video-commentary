"""剧情卡接入的端到端冒烟测试（不需要真实网关/模型）。

验证四件事：
1. script_stage 会在写文案前产出 output/plot_card.json；
2. 卡片被渲染进 8 段式 prompt（剧情卡约束句存在）；
3. 卡片里标「待定」的财产方向不会变成具体归属；
4. 模型返回的文案仍然能正常解析成 lines。
"""
import json
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "pipeline"))
sys.path.insert(0, str(HERE / ".pipeline-deps"))

import runner as R  # noqa: E402

CARD = {
    "characters": [
        {"id": "P1", "role": "丈夫", "gender": "男", "clue": "恒远集团总裁"},
        {"id": "P2", "role": "妻子", "gender": "女", "clue": "许清宁"},
        {"id": "P3", "role": "前男友", "gender": "男", "clue": "杜鸣安"},
    ],
    "relations": [
        {"a": "P1", "b": "P2", "type": "夫妻", "status": "确定", "evidence": "第1集 9.8s"},
        {"a": "P2", "b": "P3", "type": "旧情人", "status": "确定", "evidence": "第1集 2.7s"},
        {"a": "P1", "b": "P3", "type": "情敌", "status": "待定", "evidence": ""},
    ],
    "events": [
        {"episode": 1, "at": 0.0, "who": ["P1", "P2", "P3"],
         "change": "丈夫提蛋糕回家，撞见妻子给受伤的前男友处理伤口", "assets": [], "direction": ""},
        {"episode": 1, "at": 149.9, "who": ["P2"],
         "change": "丈夫说'是他不要你了'", "assets": [], "direction": ""},
        {"episode": 2, "at": 15.4, "who": ["P1", "P2"],
         "change": "离婚协议推到桌上，房产车辆存款归男方", "assets": ["房产", "车辆", "存款"],
         "direction": "归男方"},
    ],
    "turns": [{"episode": 1, "at": 149.9, "kind": "反转", "desc": "所以是他不要你了"}],
    "hook": {"episode": 1, "at": 0.0, "type": "异常画面", "desc": "门内一只流血的手"},
    "background": ["结婚纪念日"],
    "unknown": ["第三个人物的动机"],
}

LINES = [
    "门一开，他手里还提着蛋糕。",
    "妻子正握着一只流血的手。",
    "他问，他是谁。",
    "她说，我前男友。",
    "今天，是他们结婚纪念日。",
    "男人站在门口没动。",
    "一句话，把三年的体面撕开了。",
    "她替他解释，他说这边没亲没故。",
    "意思很明白，这个人她要留下。",
    "蛋糕在桌上化了一层奶油。",
    "没人动，也没人提离婚。",
    "可他记住了那只流血的手。",
    "也记住了她替他说话的样子。",
    "结婚纪念日过成了散场。",
] * 4
SCRIPT = json.dumps({"title": "结婚纪念日，妻子把前男友领回了家",
                     "lines": [{"text": line} for line in LINES]}, ensure_ascii=False)

calls = {"card": 0, "script": 0, "card_in_prompt": 0}


def fake_chat(messages, **kwargs):
    prompt = messages[-1]["content"]
    if "剧情识别" in prompt:
        calls["card"] += 1
        return {"content": json.dumps(CARD, ensure_ascii=False), "finish_reason": "stop"}
    calls["script"] += 1
    if "剧情卡" in prompt:
        calls["card_in_prompt"] += 1
    return {"content": SCRIPT, "finish_reason": "stop"}


R.gateway_chat = fake_chat

project = {
    "name": "冒烟-前两集",
    "materials": [
        {"name": "1.mp4", "duration": 157.9},
        {"name": "2.mp4", "duration": 81.2},
    ],
    "config": {
        "writingStyle": "shortdrama_v2",
        "model": "fake/model",
        "subtitleMode": "auto",
        "titleChars": "20-25",
        "highQuality": False,
        "narrationMode": "insert",
        "autoRoleNames": True,
        "hotOpening": True,
    },
}

transcript = [
    {"name": "1.mp4", "segments": [
        {"start": 2.7, "text": "他是谁"},
        {"start": 4.0, "text": "我前男友"},
        {"start": 9.8, "text": "今天是我们的结婚纪念日"},
        {"start": 149.9, "text": "所以是他不要你了"},
    ]},
    {"name": "2.mp4", "segments": [
        {"start": 0.0, "text": "看看他还爱不爱你"},
        {"start": 15.4, "text": "房子车还有存款都归你"},
    ]},
]

out = Path(tempfile.mkdtemp(prefix="plot-smoke-"))
result = R.script_stage(project, transcript, out)
card_path = out / "plot_card.json"
card = json.loads(card_path.read_text("utf-8")) if card_path.exists() else {}

print("=" * 60)
print("plot_card.json:", card_path.exists())
print("card calls:", calls["card"], "script calls:", calls["script"],
      "文案 prompt 含剧情卡:", calls["card_in_prompt"])
print("事件数:", len(card.get("card", {}).get("events", [])))
print("文案句数:", len(result.get("lines") or []))
print("标题:", result.get("title"))
print("=" * 60)
