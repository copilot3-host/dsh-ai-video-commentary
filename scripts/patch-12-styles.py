"""文案风格扩成 12 种，每种给可执行的写作规格（确保真出不同文案）+ 写作手法下拉。

风格不是形容词，是规格：视角 / 句长 / 情绪温度 / 开场方式 / 禁用词 / 一个小样例。
build_prompt 会把规格原样塞进去，模型照规格写，不同风格才会真的写出不同东西。
"""

from __future__ import annotations

import pathlib

P = pathlib.Path(__file__).resolve().parents[1] / 'pipeline/script_spec.py'
text = P.read_text(encoding="utf-8")

if "COPY_STYLE_SPECS" in text:
    print("已改过，跳过")
    raise SystemExit(0)

specs = '''
# ── 12 种文案风格：每条都是可执行规格，不是形容词 ──────────────────────────
COPY_STYLE_SPECS: dict[str, dict[str, str]] = {
    "轻松口语化": {
        "voice": "像朋友聊天，用「你」「你看」，多用短句和语气词（啊/就/其实）",
        "sentence": "8–14 字为主，偶尔一句 3 字转折",
        "open": "先说结论，再补一句「你猜怎么着」",
        "ban": "书面语、成语堆叠、「然而」「因此」",
        "sample": "婆婆让她跪着擦地，她真跪了，跪了三年。",
    },
    "简洁直接": {
        "voice": "只给信息，不铺情绪，主谓宾齐全，不用修饰",
        "sentence": "≤12 字，一句一个事实",
        "open": "第一句就是最硬的事实（时间/身份/决定）",
        "ban": "感叹句、反问、比喻",
        "sample": "结婚第三年，她签了离婚协议。男方一分钱没给。",
    },
    "幽默诙谐": {
        "voice": "把惨事讲出笑点，用错位和自嘲，别硬凑网络热梗",
        "sentence": "10–18 字，节奏快，三句一个梗",
        "open": "用一个荒诞细节开场",
        "ban": "苦情、说教、脏话",
        "sample": "她在这个家干了三年活，工资没见着，倒是先混了个「擦地冠军」。",
    },
    "夸张戏剧": {
        "voice": "往大里说，用极致对比和夸张量词，像预告片",
        "sentence": "短促，多用「当场」「直接」「一句话」",
        "open": "把最炸的一秒放在第一句",
        "ban": "平淡陈述、统计数据",
        "sample": "她一句话，全桌人筷子都掉了。",
    },
    "严肃叙事": {
        "voice": "冷静陈述事实与后果，不评价人物好坏",
        "sentence": "14–20 字，信息密度高",
        "open": "交代时间地点人物，进入事件",
        "ban": "玩笑、夸张、感叹",
        "sample": "二〇一八年冬天，她带着女儿离开这个家，没要一分财产。",
    },
    "故事化叙述": {
        "voice": "像讲一个完整小故事：有人、有想要、有拦路、有结果",
        "sentence": "12–18 字，段落有起承转合",
        "open": "「那天」起手，直接进场景",
        "ban": "跳出故事做评论",
        "sample": "那天她端着洗脚水进屋，婆婆抬脚就把盆踢翻了。",
    },
    "感性抒情": {
        "voice": "写感受与细节，用克制的方式表达疼，不喊口号",
        "sentence": "长短交错，允许一句 20 字的抒情",
        "open": "用一个具体细节起手（手、灯、雨、碗）",
        "ban": "吐槽、网络梗、极端词",
        "sample": "她把碗一个个洗干净，手背上的水一直没擦。",
    },
    "冷静理智": {
        "voice": "像复盘：讲清因果、权衡和代价，不站队",
        "sentence": "14–20 字，多用「因为」「所以」「代价是」",
        "open": "先给判断，再给依据",
        "ban": "情绪化形容词、夸张",
        "sample": "她同意离婚，不是认输，是因为继续纠缠的成本更高。",
    },
    "讽刺批判": {
        "voice": "反讽，明褒暗贬，把荒唐处摊开给人看",
        "sentence": "10–16 字，多用引号和反问",
        "open": "先顺着对方的逻辑夸一句，再翻",
        "ban": "直接骂人、脏话",
        "sample": "多好的一家人啊，媳妇跪着擦地，婆婆坐着数落，分工明确。",
    },
    "悬疑神秘": {
        "voice": "只给线索不给答案，多用「但是」「直到」「没人知道」",
        "sentence": "8–16 字，句尾留扣",
        "open": "抛一个说不通的细节",
        "ban": "提前剧透、结论式收尾",
        "sample": "她跪着擦地那天，口袋里一直揣着一张纸，没人看见。",
    },
    "专业分析": {
        "voice": "像拆解案例：讲结构、讲动机、讲类型套路",
        "sentence": "16–24 字，术语可以有但要说人话",
        "open": "给一句定性判断（这是典型的…结构）",
        "ban": "口语化语气词、玩梗",
        "sample": "这是标准的「压制—反转」两段式开局：先把她压到最低，再让身份翻上来。",
    },
    "富有画面感": {
        "voice": "写看得见的东西：动作、光影、声音、物件，少写心理",
        "sentence": "10–16 字，一句一个镜头",
        "open": "先给一个画面（谁在做什么）",
        "ban": "抽象评价、内心独白式解释",
        "sample": "洗脚水在地上摊开一片，灯光照着她膝盖上的水痕。",
    },
}

COPY_STYLE_ORDER = list(COPY_STYLE_SPECS)


def style_spec(name: str) -> dict[str, str]:
    """取风格规格；没命中就返回空（走默认口吻）。"""
    return COPY_STYLE_SPECS.get(str(name or "").strip(), {})

'''

anchor = "def build_prompt("
if anchor not in text:
    raise SystemExit("找不到 build_prompt")
text = text.replace(anchor, specs + "\n" + anchor, 1)

# build_prompt 注入风格规格
old_lines = '''    lines = [
        "你在写**竖屏短剧解说**，不是把台词换成旁白。观众要听的是「你看懂了什么」，不是「角色说了什么」。",'''
new_lines = '''    spec = style_spec(style)
    style_block: list[str] = []
    if spec:
        style_block = [
            f"## 口吻规格：{style}（必须严格执行）",
            f"- 叙述口吻：{spec['voice']}",
            f"- 句子长度：{spec['sentence']}",
            f"- 开场方式：{spec['open']}",
            f"- 禁用：{spec['ban']}",
            f"- 参考样例（照这个调子写，不要抄内容）：{spec['sample']}",
            "",
        ]
    lines = style_block + [
        "你在写**竖屏短剧解说**，不是把台词换成旁白。观众要听的是「你看懂了什么」，不是「角色说了什么」。",'''
if old_lines not in text:
    raise SystemExit("找不到 prompt 开头")
text = text.replace(old_lines, new_lines, 1)

P.write_text(text, encoding="utf-8")
print("已加 12 种风格规格，并注入 prompt")
