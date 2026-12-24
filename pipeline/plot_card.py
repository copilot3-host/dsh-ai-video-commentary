"""短剧剧情卡（plot card）：先认人、再认事、最后才动笔。

为什么单独一层
--------------
`shortdrama_v2` 的失败不是文笔问题，是**在没弄清谁是谁、谁给了谁什么**的情况下就开始写：

1. ASR 里「他/她」同音（「他受伤了」听成「她受伤了」），旧流程据此推断出
   「丈夫的前女友」，凭空多出一个角色，再和女主的前男友杜鸣安合并成一个人；
2. 「房产、车辆及全部存款归男方」这种方向性事实，写成「净身出户的是丈夫」，
   方向反了整段戏就理解了反；
3. 每章都让模型自己猜一遍人物关系，52 处「前男友」、0 处「前女友」，前后打架。

所以本模块先把整部剧压成一张**带证据的剧情卡**（人物、关系、事件、财产方向、钩子），
在写文案之前注入 prompt，并在写完之后用 `validate_plot_card` 兜底降级：
拿不准的字段一律写「待定」，绝不让模型自由发挥。

对外只暴露四个函数：
    build_plot_card(...)   产出（带缓存）
    normalize_plot_card()  规整模型输出
    validate_plot_card()   护栏（会就地降级）
    plot_block()           渲染成 prompt 片段
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any, Callable, Iterable

# 涉及「钱和归属」的词：这类事实必须带方向，否则只剩一句谁也给不了谁
ASSET_WORDS = (
    "房产", "房子", "房本", "车辆", "车子", "存款", "净身出户", "支票",
    "密码", "离婚证", "协议", "股份", "彩礼", "赡养费", "抚养权",
)

PLOT_CARD_PROMPT = """你在做**短剧剧情识别**，不是写解说。读下面按集排好的转写，输出一张可核对的剧情卡。

【铁规则，违反即作废】
1. 只能写转写里出现过的内容。不确定就写 "待定"，绝对不许补全、不许推断动机。
2. 「他/她」在中文里同音，ASR 经常错。**不得根据代词判断性别**；性别只能来自称呼（"老公""嫂子"）、
   自我介绍、或明确的行为证据。没有证据 → gender 写 "unknown"。
3. 一个人物一条记录，**不许合并**。只出现一次、没有任何行为的人名，视为 ASR 幻听，不要收进人物表。
4. 涉及财产/归属（房产、车、存款、协议、净身出户、离婚证）的，必须写 `direction`：
   "归男方" / "归女方" / "双方" / "待定"。方向看不出来就写 "待定"，不许猜。
5. 事件必须有集号和秒数（`episode`、`at`）。没有时间码的内容放进 `background`，不算事件。
6. 每个事件只写「状态改变」：谁知道了什么、谁失去了什么、谁做了决定。不要写"两人在说话"。
7. 每个事件必须写清 **谁做的**（`actor`）和 **对谁做的**（`target`），并且动作要和关系自洽：
   妻子的前男友不会被丈夫接回自己家，也不会是丈夫去给他道歉。转写里如果这么写，
   多半是「她/他」同音被 ASR 写错——按人物表判断，写不出主体就留空，不要猜。
8. **台词里的「你/我」必须换算成角色再判断**：
   - 「你让我在餐厅等两个小时」→ 说话的人是等待者（被抱怨的那一方才是让对方等的）；
   - 「我等你三年」「我也等过你」→ 说话的人是等待者；
   - 「你给她道歉」「让他道歉」→ 被要求道歉的人，不是要求的人。
   把这类句子单独写进 `key_facts`，`kind` 用 waiter / apology / asset / other，
   `answer` 只能填人物表里的角色（丈夫/妻子/前男友…），拿不准就把 status 写 `待定`。
9. `key_facts` 至少覆盖四件事：**谁等了 / 谁道歉 / 谁把谁带回家 / 房车存款归谁**。这四件事反复被写反。

【输出 JSON，不要任何解释】
{
  "characters": [
    {"id": "P1", "role": "丈夫", "gender": "男|女|unknown",
     "clue": "称呼/字卡/职业等证据", "want": "他想要什么（无证据写待定）"}
  ],
  "relations": [
    {"a": "P1", "b": "P2", "type": "夫妻|旧情人|上下级|母女|…", "status": "确定|待定", "evidence": "第几集第几秒的哪句台词"}
  ],
  "events": [
    {"episode": 1, "at": 12.5, "actor": "妻子", "target": "前男友",
     "who": ["P1", "P2"], "change": "一句话说清状态改变",
     "assets": ["协议"], "direction": "归男方|归女方|双方|待定"}
  ],
  "turns": [{"episode": 1, "at": 96.0, "kind": "反转|打脸|身份揭露|情绪爆发", "desc": "…"}],
  "key_facts": [
    {"kind": "waiter|apology|asset|other",
     "question": "结婚纪念日谁在餐厅等了两小时",
     "answer": "丈夫", "evidence": "第1集 104s「你让我在餐厅等两个小时」", "status": "确定|待定"}
  ],
  "hook": {"episode": 1, "at": 0.0, "type": "信息缺口|冲突|异常画面", "desc": "…"},
  "background": ["没有时间码但影响理解的信息"],
  "unknown": ["你确实认不出来的东西"]
}

【转写】
{corpus}
"""


def _clip(text: Any, limit: int) -> str:
    value = str(text or "").strip()
    return value if len(value) <= limit else value[:limit].rstrip() + "…"


def _as_float(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number >= 0 else None


def _as_int(value: Any) -> int | None:
    try:
        number = int(float(value))
    except (TypeError, ValueError):
        return None
    return number if number >= 1 else None


def episode_corpus(project: dict, transcript: list[dict], limit: int = 18000) -> str:
    """把转写按集号排好、带上秒数，喂给模型（时序错了，识别一定错）。"""
    order: dict[str, int] = {}
    for material in project.get("materials") or []:
        name = str(material.get("name") or "")
        digits = re.findall(r"\d+", name)
        order[name] = int(digits[0]) if digits else 999
    rows: list[str] = []
    for item in sorted(transcript, key=lambda x: order.get(str(x.get("name")), 999)):
        name = str(item.get("name") or "")
        label = order.get(name, 999)
        head = f"【第{label}集】" if label != 999 else "【未编号】"
        lines = []
        for segment in item.get("segments") or []:
            text = str(segment.get("text") or "").strip()
            if not text:
                continue
            start = _as_float(segment.get("start")) or 0.0
            lines.append(f"{start:6.1f}s {text}")
        if lines:
            rows.append(head + "\n" + "\n".join(lines))
    corpus = "\n".join(rows)
    return corpus[:limit]


def _fingerprint(project: dict, transcript: list[dict]) -> str:
    payload = "|".join(
        f"{item.get('name')}:" + "/".join(str(seg.get("text") or "") for seg in item.get("segments") or [])
        for item in transcript
    )
    payload += "|" + "|".join(str(m.get("name")) for m in project.get("materials") or [])
    return hashlib.md5(payload.encode("utf-8")).hexdigest()


def normalize_plot_card(data: dict) -> dict:
    """把模型输出规整成固定结构；非法项保留但标待定，不静默丢弃。"""
    data = data if isinstance(data, dict) else {}
    characters: list[dict] = []
    seen_ids: set[str] = set()
    for index, item in enumerate(data.get("characters") or [], start=1):
        if not isinstance(item, dict):
            continue
        ident = str(item.get("id") or f"P{index}").strip() or f"P{index}"
        while ident in seen_ids:
            ident += "_"
        seen_ids.add(ident)
        gender = str(item.get("gender") or "unknown").strip()
        if gender not in ("男", "女", "unknown"):
            gender = "unknown"
        characters.append({
            "id": ident,
            "role": _clip(item.get("role") or "对方", 12),
            "gender": gender,
            "clue": _clip(item.get("clue"), 60),
            "want": _clip(item.get("want") or "待定", 40),
        })

    relations: list[dict] = []
    for item in data.get("relations") or []:
        if not isinstance(item, dict):
            continue
        status = "确定" if str(item.get("status")).strip() == "确定" else "待定"
        relations.append({
            "a": str(item.get("a") or "").strip(),
            "b": str(item.get("b") or "").strip(),
            "type": _clip(item.get("type") or "待定", 12),
            "status": status,
            "evidence": _clip(item.get("evidence"), 80),
        })

    events: list[dict] = []
    background: list[str] = []
    for item in data.get("events") or []:
        if not isinstance(item, dict):
            continue
        episode = _as_int(item.get("episode"))
        at = _as_float(item.get("at"))
        change = _clip(item.get("change"), 90)
        if not change:
            continue
        if episode is None or at is None:
            background.append(change)          # 没有时间码 → 不进事件链
            continue
        assets = [str(word) for word in (item.get("assets") or []) if str(word).strip()]
        direction = str(item.get("direction") or "").strip()
        if direction not in ("归男方", "归女方", "双方", "待定"):
            direction = "待定"
        events.append({
            "episode": episode,
            "at": round(at, 1),
            "who": [str(who) for who in (item.get("who") or []) if str(who).strip()],
            "actor": _clip(item.get("actor"), 8),
            "target": _clip(item.get("target"), 8),
            "change": change,
            "assets": [w for w in assets if any(word in w for word in ASSET_WORDS)] or assets,
            "direction": direction,
        })
    events.sort(key=lambda e: (e["episode"], e["at"]))

    turns: list[dict] = []
    for item in data.get("turns") or []:
        if not isinstance(item, dict):
            continue
        desc = _clip(item.get("desc"), 70)
        at = _as_float(item.get("at"))
        if desc and at is not None:
            turns.append({
                "episode": _as_int(item.get("episode")) or 1,
                "at": round(at, 1),
                "kind": _clip(item.get("kind") or "反转", 10),
                "desc": desc,
            })
    turns.sort(key=lambda t: (t["episode"], t["at"]))

    facts: list[dict] = []
    for item in data.get("key_facts") or []:
        if not isinstance(item, dict):
            continue
        question = _clip(item.get("question"), 60)
        answer = _clip(item.get("answer"), 12)
        if not question or not answer:
            continue
        kind = str(item.get("kind") or "other").strip()
        if kind not in ("waiter", "apology", "asset", "other"):
            kind = "other"
        facts.append({
            "kind": kind,
            "question": question,
            "answer": answer,
            "evidence": _clip(item.get("evidence"), 80),
            "status": "确定" if str(item.get("status")).strip() == "确定" else "待定",
        })

    hook_raw = data.get("hook") if isinstance(data.get("hook"), dict) else {}
    hook = {
        "episode": _as_int(hook_raw.get("episode")) or 1,
        "at": round(_as_float(hook_raw.get("at")) or 0.0, 1),
        "type": _clip(hook_raw.get("type") or "信息缺口", 10),
        "desc": _clip(hook_raw.get("desc"), 80),
    }

    return {
        "characters": characters,
        "relations": relations,
        "events": events,
        "turns": turns,
        "key_facts": facts,
        "hook": hook,
        "background": ([_clip(text, 100) for text in (data.get("background") or []) if str(text).strip()]
                       + background),
        "unknown": [_clip(text, 100) for text in (data.get("unknown") or []) if str(text).strip()],
    }


def validate_plot_card(card: dict, bible_roles: Iterable[str] | None = None) -> list[str]:
    """护栏：就地降级并返回违规清单（用于日志，不用于中断流程）。

    - 人物表外的角色 → 关系/事件里标记 orphan，渲染时禁止出现；
    - 性别 unknown 的人物 → 渲染时只能用「对方」；
    - 财产类事件缺方向 → direction 待定 + 一条违规；
    - 关系两端不在人物表 → status 待定。
    """
    problems: list[str] = []
    roles = {str(role).strip() for role in (bible_roles or []) if str(role).strip()}
    ids = {item["id"] for item in card.get("characters") or []}

    if roles:
        for item in card["characters"]:
            if item["role"] not in roles and item["role"] not in ("对方", "那个人"):
                item["orphan"] = True
                problems.append(f"人物表外角色：{item['role']}")
    for item in card.get("characters") or []:
        if item["gender"] == "unknown" and item.get("clue") and ("她" in item["clue"] or "他" in item["clue"]):
            problems.append(f"性别只靠代词推断（已降级）：{item['role']}")

    for rel in card.get("relations") or []:
        if not rel["a"] or not rel["b"] or rel["a"] not in ids or rel["b"] not in ids:
            rel["status"] = "待定"
            problems.append(f"关系两端不在人物表：{rel['a']}↔{rel['b']}")
        if rel["status"] == "待定" and not rel["evidence"]:
            problems.append(f"关系无证据：{rel['a']}↔{rel['b']}")

    for fact in card.get("key_facts") or []:
        labels = {item["role"] for item in card.get("characters") or []} | {"对方", "那个人"}
        if fact["answer"] not in labels:
            fact["status"] = "待定"
            problems.append(f"硬事实的答案不在人物表：{fact['question'][:16]} → {fact['answer']}")
        if fact["status"] == "确定" and not fact["evidence"]:
            fact["status"] = "待定"
            problems.append(f"硬事实没有证据：{fact['question'][:16]}")

    for event in card.get("events") or []:
        if event.get("assets") and event.get("direction") == "待定":
            problems.append(f"财产方向未定（第{event['episode']}集 {event['at']}s）：{event['change'][:20]}")
        for who in event.get("who") or []:
            if who not in ids:
                problems.append(f"事件引用了不存在的人物：{who}")
        actor = str(event.get("actor") or "")
        target = str(event.get("target") or "")
        change = str(event.get("change") or "")
        if "丈夫" in actor and "前男友" in target and re.search(r"带|接|领|收留|回家", change):
            event["actor"] = "待定"
            problems.append(
                f"动作与关系冲突（丈夫不会把妻子的前男友接回家）：第{event['episode']}集 {event['at']}s")
    return problems


def card_is_empty(card: dict | None) -> bool:
    if not card:
        return True
    if card.get("key_facts"):
        return False          # 只有用户硬事实也算可用（识别失败时仍然能约束文案）
    return not (card.get("characters") and (card.get("events") or card.get("relations")))


def plot_block(card: dict | None, limit: int = 1500) -> str:
    """渲染成 prompt 片段。空卡片返回空串，prompt 就退回旧行为（绝不半截话）。"""
    if card_is_empty(card):
        return ""
    card = dict(card)
    for key, default in (("characters", []), ("relations", []), ("events", []), ("turns", []),
                         ("key_facts", []), ("hook", {}), ("unknown", [])):
        card.setdefault(key, default)
    parts: list[str] = ["【剧情卡·已核对｜只能写这里的事实，卡上没有的一律不许编】"]

    rows = []
    for item in card["characters"]:
        if item.get("orphan"):
            continue
        gender = item["gender"] if item["gender"] in ("男", "女") else "性别未定"
        clue = f"，{item['clue']}" if item.get("clue") else ""
        rows.append(f"{item['role']}（{gender}{clue}）")
    if rows:
        parts.append("人物：" + "｜".join(rows))

    rel_rows = []
    label_of = {item["id"]: item["role"] for item in card["characters"]}
    for rel in card["relations"]:
        if rel["status"] == "待定":
            continue
        left = label_of.get(rel["a"], rel["a"])
        right = label_of.get(rel["b"], rel["b"])
        rel_rows.append(f"{left}↔{right}＝{rel['type']}")
    if rel_rows:
        parts.append("关系：" + "；".join(rel_rows))
    if any(rel["status"] == "待定" for rel in card["relations"]):
        parts.append("待定关系：卡上标了待定的关系，成片里只能写「那位」「对方」，不许写明是什么关系")

    hard = [fact for fact in card.get("key_facts") or [] if fact["status"] == "确定"]
    if hard:
        parts.append("硬事实（台词里的你/我已经换算成角色，写反就是错）：")
        for fact in hard[:8]:
            parts.append(f"  {fact['question']} → {fact['answer']}")
    pending = [fact for fact in card.get("key_facts") or [] if fact["status"] != "确定"]
    if pending:
        parts.append("待定事实（不许写死是谁）：" + "；".join(fact["question"] for fact in pending[:4]))

    if card["events"]:
        parts.append("时间线（按集）：")
        for event in card["events"]:
            prefix = ""
            if event.get("actor") and event["actor"] != "待定":
                prefix = f"{event['actor']}" + (f"→{event['target']}：" if event.get("target") else "：")
            line = f"  第{event['episode']}集 {event['at']:.0f}s {prefix}{event['change']}"
            if event.get("direction") and event["direction"] != "待定":
                line += f"（{event['direction']}）"
            parts.append(line)

    directions = [
        f"第{e['episode']}集 {e['at']:.0f}s 涉及{('、'.join(e['assets'])) or '财产'}，方向：{e['direction']}"
        for e in card["events"] if e.get("assets")
    ]
    if directions:
        parts.append("财产归属：" + "；".join(directions))
        if any(e.get("assets") and e["direction"] == "待定" for e in card["events"]):
            parts.append("有财产条目方向待定：这类句子只能写「协议」「房子」，不许写谁归谁")
    else:
        asset_facts = [fact for fact in card["key_facts"]
                       if fact.get("kind") == "asset" and fact["status"] == "确定"]
        if asset_facts:
            parts.append("财产归属：" + "；".join(
                f"{fact['question']} → {fact['answer']}" for fact in asset_facts))
        else:
            parts.append("财产归属：本段未核到，禁止自行判断谁净身出户、谁给了谁什么")

    if card["turns"]:
        parts.append("反转点：" + "；".join(
            f"第{t['episode']}集 {t['at']:.0f}s {t['kind']}" for t in card["turns"][:6]))
    if card["hook"].get("desc"):
        parts.append(f"开场钩子：第{card['hook']['episode']}集 {card['hook']['at']:.0f}s {card['hook']['desc']}")
    if card["unknown"]:
        parts.append("认不出来的（不许猜）" + "；".join(card["unknown"][:4]))

    text = "\n".join(parts)
    return text if len(text) <= limit else text[:limit].rstrip() + "\n…（剧情卡过长，已截断，以时间线前段为准）"


def build_plot_card(
    project: dict,
    transcript: list[dict],
    out: Path,
    model: str,
    chat: Callable[..., dict],
    *,
    bible_roles: Iterable[str] | None = None,
    force: bool = False,
) -> dict:
    """产出剧情卡（缓存 output/plot_card.json）。任何异常都返回空卡，不阻断出片。"""
    cache = Path(out) / "plot_card.json"
    fingerprint = _fingerprint(project, transcript)
    if cache.exists() and not force:
        try:
            cached = json.loads(cache.read_text("utf-8"))
            if cached.get("fingerprint") == fingerprint and cached.get("card"):
                return cached["card"]
        except Exception:  # noqa: BLE001
            pass
    corpus = episode_corpus(project, transcript)
    if not corpus.strip():
        return {}
    try:
        response = chat(
            [{"role": "system", "content": "你是短剧剧本统筹，只输出 JSON，不解释。"},
             {"role": "user", "content": PLOT_CARD_PROMPT.replace("{corpus}", corpus)}],
            model=model, max_tokens=4000, temperature=0.1, reasoning_effort="none",
        )
        text = str(response.get("content") or "").strip()
        text = text[text.find("{"):text.rfind("}") + 1]
        card = normalize_plot_card(json.loads(text))
        validate_plot_card(card, bible_roles)
        cache.write_text(json.dumps({"fingerprint": fingerprint, "card": card},
                                    ensure_ascii=False, indent=1), "utf-8")
        return card
    except Exception:  # noqa: BLE001
        return {}


def load_shots(path: str | Path) -> list[dict]:
    """可选：读 extract.py 产出的 shots.json，把镜头时间码挂到剧情卡上。

    没有关键帧视觉时，镜头表至少能证明「这一段确实有画面在第几秒」，
    避免解说写出原片里根本不存在的动作。
    """
    try:
        data = json.loads(Path(path).read_text("utf-8"))
        return [shot for shot in data.get("shots") or [] if shot.get("start") is not None]
    except Exception:  # noqa: BLE001
        return []
