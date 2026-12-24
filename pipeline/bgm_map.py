"""类型 → BGM 一一对应（《生产线》§5.1 的表，落成可执行配置）。

插件只有 tension/warm/pulse 三套内置预设，所以这里做两件事：
    1. 把 7 种短剧类型映射到 (preset, BPM 区间, 调性, 音量, 是否闪避)；
    2. 给出"结构卡点"参数：反转前 0.3–0.5s 静音、片头第一拍重音、结尾抽 BGM。

pick_bgm(genre) 直接返回可以写进项目 config 的补丁。
"""

from __future__ import annotations

# preset 只能是插件内置的 tension / warm / pulse（也允许 file）
BGM_TABLE = {
    "甜宠": {"preset": "warm", "bpm": (95, 115), "key": "大调", "instruments": "钢琴、尤克里里、轻鼓",
             "mood": "轻快、心动", "volume": -28, "duck": True},
    "逆袭": {"preset": "pulse", "bpm": (105, 125), "key": "小调转大调", "instruments": "鼓组、弦乐、冲击音",
             "mood": "压迫→爆发", "volume": -27, "duck": True},
    "虐心": {"preset": "warm", "bpm": (60, 75), "key": "小调", "instruments": "钢琴单音、大提琴",
             "mood": "隐忍、克制的疼", "volume": -30, "duck": True},
    "悬疑": {"preset": "tension", "bpm": (70, 90), "key": "无调性 drone", "instruments": "低频、心跳、金属摩擦",
             "mood": "不安、未知", "volume": -29, "duck": True},
    "家庭": {"preset": "warm", "bpm": (75, 90), "key": "小调", "instruments": "弦乐、口琴、木吉他",
             "mood": "沉重、无奈", "volume": -29, "duck": True},
    "沙雕": {"preset": "pulse", "bpm": (120, 140), "key": "大调", "instruments": "电子、滑稽音效、拨弦",
             "mood": "荒诞、跳脱", "volume": -27, "duck": True},
    "深度": {"preset": "warm", "bpm": (70, 85), "key": "中性", "instruments": "氛围 pad、轻钢琴",
             "mood": "冷静、思考", "volume": -30, "duck": True},
}

# 结构卡点（秒）
CUES = {
    "openingHit": 0.0,        # 片头第一拍重音落在 0 秒
    "silenceBeforeTurn": 0.4,  # 反转前静音
    "duckDepthDb": 4.0,        # 旁白开口时 BGM 闪避
    "duckRelease": 0.3,
    "endingFadeOut": 0.3,      # 硬停前抽掉 BGM
}


def resolve(name: str) -> dict:
    name = str(name or "").strip()
    if name in BGM_TABLE:
        return {**BGM_TABLE[name], "type": name}
    # 复合类型/别名兜底
    for key, value in BGM_TABLE.items():
        if key and key in name:
            return {**value, "type": key}
    return {**BGM_TABLE["逆袭"], "type": "逆袭（默认兜底）"}


def pick(genre_scores: dict | None = None, primary: str = "", secondary: str = "") -> dict:
    """按类型（或 8 维分数）选 BGM，返回写进项目 config 的补丁 + 人读说明。"""
    if not primary and genre_scores:
        order = {"冲突强度": "家庭", "爽点密度": "逆袭", "情感浓度": "虐心", "悬念密度": "悬疑",
                 "喜剧密度": "沙雕", "家庭浓度": "家庭", "甜度": "甜宠", "复仇线": "逆袭"}
        ranked = sorted(genre_scores.items(), key=lambda pair: pair[1], reverse=True)
        primary = order.get(ranked[0][0], "逆袭")
        secondary = order.get(ranked[1][0], "") if len(ranked) > 1 else ""
    main = resolve(primary)
    patch = {
        "bgmMode": "builtin",
        "bgmPreset": main["preset"],
        "bgmVolume": main["volume"],
        "bgmDuck": True,
        "bgmHint": {
            "type": main["type"],
            "bpm": f"{main['bpm'][0]}–{main['bpm'][1]}",
            "key": main["key"],
            "instruments": main["instruments"],
            "mood": main["mood"],
            "cues": CUES,
        },
    }
    note = (f"{main['type']} → 预设 {main['preset']}（{main['bpm'][0]}–{main['bpm'][1]} BPM，"
            f"{main['key']}，{main['instruments']}，{main['mood']}），音量 {main['volume']} dB，闪避 {CUES['duckDepthDb']} dB")
    if secondary and secondary != primary:
        note += f"；副类型 {secondary}：后 1/3 转段落即可，不要换整套"
    return {"patch": patch, "note": note, "main": main, "secondary": secondary}


def cues_for(story: dict | None = None) -> list[dict]:
    """按 beats 给出"卡点建议"：反转前静音、爽点进鼓、结尾抽 BGM。"""
    beats = (story or {}).get("beats") or []
    marks = []
    for beat in beats:
        kind = str(beat.get("type") or "")
        when = str(beat.get("start") or "")
        if kind == "反转":
            marks.append({"at": when, "action": "silence", "seconds": CUES["silenceBeforeTurn"],
                          "why": f"{beat.get('id')} 反转前静音"})
        elif kind == "爽点":
            marks.append({"at": when, "action": "hit", "why": f"{beat.get('id')} 爽点进鼓 + whoosh"})
    cliff = ((story or {}).get("drama") or {}).get("cliff_beat")
    if cliff:
        marks.append({"at": "ending", "action": "fade-bgm", "seconds": CUES["endingFadeOut"],
                      "why": f"结尾硬停（{cliff}）前抽掉 BGM"})
    return marks[:12]
