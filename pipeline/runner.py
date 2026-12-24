#!/usr/bin/env python3
"""AI 智能视频解说 — 本地管线 runner（幻剪面板全功能版）。

由 DSH 插件 Host 调用：
    python runner.py --project <project-dir>

读取 <project-dir>/project.json，产物写到 <project-dir>/output/，
stdout 每行一个 JSON 事件（Host 直接流给 UI）。

阶段：probe -> asr -> script -> tts -> match -> render -> export -> done
（MODE=plan 时 probe -> asr -> script 后以 phase='plan' 结束）

事件字段：phase / stage / progress / message / artifacts
stage 取值：probe|asr|script|tts|match|render|export|done

Env:
    DSH_AI_VIDEO_FFMPEG / DSH_AI_VIDEO_FFPROBE   binaries
    DSH_AI_VIDEO_GATEWAY / DSH_AI_VIDEO_GATEWAY_KEY  OpenAI-compatible gateway
    DSH_AI_VIDEO_MODEL_DIR                       whisper model cache
    DSH_AI_VIDEO_MODE                            full | plan | render-only
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import math
import os
import random
import re
import shutil
import subprocess
import sys
import time
import traceback
import tempfile
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from asr_inputs import cache_key
from model_choice import model_choice  # noqa: E402
import model_provider as mp  # noqa: E402


def _slot_model(config: dict | None, slot: str = "copy") -> str:
    """旧一键路径三槽位回退：显式槽位 > 旧 config.model > 环境变量。"""
    cfg = config or {}
    key = {"vision": "visionModel", "plot": "plotModel", "copy": "copyModel"}.get(slot, "copyModel")
    for candidate in (cfg.get(key), cfg.get("model")):
        normalized = mp.normalize_model_id(candidate or "")
        if normalized:
            return normalized
    kind = "text" if slot == "copy" else slot
    return mp.normalize_model_id(model_choice(kind, mp.SLOT_FALLBACK.get(slot, mp.DEFAULT_COPY_MODEL)))

FFMPEG = os.environ.get("DSH_AI_VIDEO_FFMPEG", "ffmpeg")
FFPROBE = os.environ.get("DSH_AI_VIDEO_FFPROBE", "ffprobe")
GATEWAY = os.environ.get("DSH_AI_VIDEO_GATEWAY", "").rstrip("/")
GATEWAY_KEY = os.environ.get("DSH_AI_VIDEO_GATEWAY_KEY", "")
MODEL_DIR = os.environ.get("DSH_AI_VIDEO_MODEL_DIR", "")
MODE = os.environ.get("DSH_AI_VIDEO_MODE", "full")
LEARNING_PATH = os.environ.get("DSH_AI_VIDEO_LEARNING", "")


def learning_block() -> str:
    """读「人工修正沉淀」的易错点（Host 写 learning.json），注入所有文案 prompt。

    用户在脚本预览里改过的每一处，Host 会归到「主语/事实/数字/长度/口语」几类里，
    这里只取 tip + 一条例句，让模型下次别再犯同类错误。
    """
    if not LEARNING_PATH:
        return ""
    path = Path(LEARNING_PATH)
    if not path.exists():
        return ""
    try:
        data = json.loads(path.read_text("utf-8"))
    except Exception:  # noqa: BLE001
        return ""
    rules = [rule for rule in data.get("rules") or [] if str(rule.get("tip") or "").strip()]
    if not rules:
        return ""
    lines = ["【人工修正沉淀｜同类错误别再犯】"]
    for rule in rules[:8]:
        tip = str(rule.get("tip") or "").strip()
        examples = rule.get("examples") or []
        example = ""
        if examples:
            first = examples[0]
            before = str(first.get("before") or "").strip()
            after = str(first.get("after") or "").strip()
            if before and after:
                example = f"（例：{before} → {after}）"
        lines.append(f"- {tip}{example}")
    return "\n".join(lines)


# 短剧爆款解说（drama_viral）风格引擎：规则、prompt、原声穿插决策、评分都在这里。
# 与 runner 同目录执行（Host 的 cwd 是 pipeline/），导入失败时自动降级回旧路径。
try:
    from drama_profile import (  # noqa: E402
        DRAMA_BUDGET,
        DRAMA_EFFECTIVE_CPS,
        DRAMA_FULL_CHAR_CAP,
        DRAMA_FULL_MIN_RATIO,
        DRAMA_FULL_ORIGINAL_RATIO,
        DRAMA_FULL_OVERSHOOT,
        DRAMA_LINE_PAUSE,
        DRAMA_ORIGINAL_MAX,
        DRAMA_ORIGINAL_MIN,
        DRAMA_SYSTEM_PROMPT,
        DRAMA_TEMPO,
        BIBLE_PROMPT,
        assign_beats,
        balance_density,
        bible_block,
        build_drama_full_prompt,
        build_drama_script_prompt,
        build_full_chapters,
        is_full_story,
        normalize_bible,
        parse_drama_raw,
        score_script,
        should_insert_original,
        split_chapter,
        split_long_lines,
        target_chars_for_drama,
    )

    _DRAMA_OK = True
except Exception:  # noqa: BLE001
    _DRAMA_OK = False
    DRAMA_SYSTEM_PROMPT = ""
    DRAMA_BUDGET = 0.10   # skill v3：原片占比硬上限 10%
    DRAMA_LINE_PAUSE = 0.20
    DRAMA_ORIGINAL_MIN = 3.0
    DRAMA_ORIGINAL_MAX = 8.0
    DRAMA_TEMPO = 1.0
    DRAMA_EFFECTIVE_CPS = 5.15
    DRAMA_FULL_MIN_RATIO = 0.55
    DRAMA_FULL_OVERSHOOT = 1.10
    DRAMA_FULL_ORIGINAL_RATIO = 0.06
    DRAMA_FULL_CHAR_CAP = 5400
    is_full_story = lambda seconds: False          # noqa: E731
    build_full_chapters = lambda *a, **k: []        # noqa: E731
    build_drama_full_prompt = lambda *a, **k: ""    # noqa: E731
    split_chapter = lambda chapter: [chapter]       # noqa: E731

# ── skill v3 口径覆盖（必须在 import 之后，否则被 drama_profile 的旧值盖掉）──
# drama_profile.DRAMA_BUDGET = 0.2（参考片原声占比），skill v3 要求 ≤10%。
# 之前把它写进 except 兜底分支里，等于没生效——成片原声占了 20%，时长自然超。
DRAMA_BUDGET = min(float(DRAMA_BUDGET or 0.10), 0.10)

# 剧情卡（人物/事件/财产方向先核对，再动笔）。独立 try：这一层失败只降级，不影响出片。
try:
    from plot_card import build_plot_card, card_is_empty, plot_block  # noqa: E402

    _PLOT_OK = True
except Exception:  # noqa: BLE001
    _PLOT_OK = False
    build_plot_card = lambda *a, **k: {}            # noqa: E731
    plot_block = lambda *a, **k: ""                 # noqa: E731
    card_is_empty = lambda *a, **k: True            # noqa: E731

# hf-mirror 不提供 HuggingFace 的 Xet 传输后端；hf_hub 走 Xet 时可能长时间无响应。
# 默认强制普通 HTTP 下载（环境显式设置时不覆盖），并关闭 Windows 符号链接告警。
os.environ.setdefault("HF_HUB_DISABLE_XET", "1")
os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")

LANG_MAP = {
    "zh": "zh", "yue": "yue", "en": "en", "jp": "ja", "kor": "ko", "fra": "fr",
    "de": "de", "spa": "es", "ru": "ru", "it": "it", "th": "th", "vie": "vi",
    "fil": "tl", "hi": "hi", "nl": "nl", "ukr": "uk", "tur": "tr", "id": "id",
    "ar": "ar", "sr": "sr", "ms": "ms", "pt": "pt",
}

# Compatibility shim: faster-whisper passes `metadata_errors=` to av.open(), which
# newer PyAV builds (observed 19.x) no longer accept. PyAV's open() is a C builtin
# without an inspectable signature, so patch unconditionally and drop the keyword.
try:  # pragma: no cover - environment dependent
    import av as _av

    _av_open = _av.open

    def _open_compat(*args, **kwargs):  # type: ignore[no-untyped-def]
        kwargs.pop("metadata_errors", None)
        return _av_open(*args, **kwargs)

    _av.open = _open_compat  # type: ignore[assignment]
except Exception:
    pass

# ── 写作手法（spec §6.1 十二项，name + desc） ─────────────────────────────────
WRITING_STYLES: dict[str, dict[str, str]] = {
    "drama_viral": {
        "name": "短剧爆款解说(抖音)",
        "desc": "倒叙钩子开场 → 规则交代 → 被压迫史(具体账目) → 真相揭露 → 重生觉醒 → 反杀布局 → 爽点兑现 → 狠话收尾。句均 12 字、每百字 3+ 推进词、原声只在爆点处穿插，按抖音 2–3 分钟高完播短剧解说标定。",
    },
    "shortdrama_v2": {
        "name": "短剧解说式v2(短剧)",
        "desc": "提炼全片高光制成开篇钩子，再以快节奏的线性叙事铺陈剧情并引爆核心反转，旨在打造一个结构紧凑、悬念丛生的短剧解说。",
    },
    "shortdrama_v1": {
        "name": "短剧解说式v1",
        "desc": "顺叙讲清人物关系与冲突，节奏稳，适合长剧分集。",
    },
    "movie_fast": {
        "name": "影视快剪式",
        "desc": "三句话抓住主线，用高信息密度旁白覆盖画面，强调爽点。",
    },
    "movie_deep": {
        "name": "影视深度式",
        "desc": "以人物动机和主题解读为主，语言克制，适合长视频。",
    },
    "doc_nature": {
        "name": "纪录片旁白式",
        "desc": "客观、舒缓、信息准确，避免夸张和网络用语。",
    },
    "knowledge": {
        "name": "科普讲解式",
        "desc": "先抛问题再给结论，用类比解释概念，结尾回到生活场景。",
    },
    "suspense": {
        "name": "悬疑推理式",
        "desc": "用疑问句推进，隐藏关键信息，结尾反转揭晓。",
    },
    "emotion": {
        "name": "情感共鸣式",
        "desc": "抓情绪节点，第二人称代入，句式短促。",
    },
    "humor": {
        "name": "幽默吐槽式",
        "desc": "反差、玩梗、拟人化吐槽，但不能低俗。",
    },
    "commentary": {
        "name": "观点评论式",
        "desc": "有明确立场，先立论再举证，允许反问。",
    },
    "story": {
        "name": "故事讲述式",
        "desc": "按起因—发展—高潮—结局讲完整故事，像说书。",
    },
    "ad_short": {
        "name": "带货种草式",
        "desc": "痛点—产品—利益点—行动号召，节奏快。",
    },
}

# 旧 project.json 里出现过的写法 id，映射到新的 12 项（向后兼容）
WRITING_STYLE_ALIASES = {
    "speech": "story",
    "serious": "doc_nature",
    "emotional": "emotion",
    "analysis": "commentary",
}
DEFAULT_WRITING_STYLE = "drama_viral"

# ── 幻剪 AI 智能视频解说：服务端枚举（/v1/api/video_explain/get_setting_options 实测） ──
WRITING_MODES: dict[str, dict[str, str]] = {
    "short": {
        "name": "短剧解说式",
        "desc": "提炼全片高光做开篇钩子，再以快节奏线性叙事铺陈剧情并引爆核心反转，结构紧凑、悬念丛生。",
        "directive": "按短剧解说写：3 秒内抛出最炸的反差钩子，句均 12 字左右，每句都推进冲突；最大反转留到结尾前，收尾留缺口引导看全集。",
    },
    "movie": {
        "name": "影视解说式",
        "desc": "以电影化旁白讲清人物、动机与主线，信息密度高，强调名场面与主题。",
        "directive": "按影视解说写：先立人物与处境，再讲冲突升级，最后落到结局与余味；语言有画面感，少用网络梗。",
    },
    "narrative": {
        "name": "叙事解说式",
        "desc": "按时间顺序完整讲故事，起承转合清楚，适合长剧与连续追更。",
        "directive": "按顺叙讲故事：起因—发展—高潮—结局，人物关系随出场交代，不要打乱时间线。",
    },
    "creative": {
        "name": "创意解说式",
        "desc": "用比喻、设问、反差等创意手法重构剧情，语言有记忆点。",
        "directive": "用创意化表达：比喻、设问、反差、排比适度使用，每段有一个可记住的句子；但不得编造转写里没有的剧情。",
    },
    "meme_narrative": {
        "name": "梗叙事解说式",
        "desc": "网感梗叙事，弹幕既视感，适合狗血、沙雕、强反转短剧。",
        "directive": "用网感梗叙事：适度玩梗（全稿不超过 3 个），梗后面必须接一句正经剧情推进，不能全程玩梗。",
    },
    "topic_introduction": {
        "name": "话题引入式",
        "desc": "先抛出一个话题或问题，再用剧情作为论据展开，结尾回扣话题。",
        "directive": "先抛话题/问题（如“为什么越懂事的人越容易被欺负”），用这段剧情当论据展开，结尾回扣话题并引导看全集。",
    },
    "role_perspective": {
        "name": "角色视角式",
        "desc": "以剧中某个角色的第一视角讲述，代入感强。",
        "directive": "选一个核心角色，用他/她的第一人称视角讲这段剧情；只写这个角色知道的事，不知道的不要编。",
    },
    "time_line_disorder": {
        "name": "时间线打乱式",
        "desc": "倒叙/插叙打乱时间线，先给结果再回溯原因，制造悬念。",
        "directive": "打乱时间线：先给最震撼的结果或画面，再回溯前因，最后回到当下；每次跳时间都要用一句话说清跳到哪里，避免观众迷路。",
    },
}

COPY_STYLE_NAMES = {
    "speech": "轻松口语化", "simple": "简洁直接", "humor": "幽默诙谐",
    "tragedy": "夸张戏剧", "serious": "严肃叙事", "story": "故事化叙述",
    "emotional": "感性抒情", "rational": "冷静理智", "criticism": "讽刺批判",
    "mystery": "悬疑神秘", "analysis": "专业分析", "visual": "富有画面感",
}
COPY_STYLE_IDS = {v: k for k, v in COPY_STYLE_NAMES.items()}

# 幻剪时长档：id -> (秒下限, 秒上限, 字下限, 字上限)
# 字数口径按 skill v3：成片 T 秒 × (1 − 原片 8%) × 4.5 字/秒 ≈ T × 4.14
VIDEO_DURATIONS = {
    "auto": (0, 0, 0, 0),
    "75_90": (15, 20, 62, 83),
    "150_200": (30, 40, 124, 166),
    "300_400": (60, 90, 248, 373),
    "600_800": (120, 150, 497, 621),
    "950_1500": (200, 300, 828, 1242),
    "220_300": (220, 300, 911, 1242),
    "1800_2200": (300, 400, 1242, 1656),
    "4000_5000": (600, 99999, 2484, 4200),
}

TITLE_FORMULAS = {
    "自动": "自动选择最适合的标题公式",
    "三段式冲突标题": "三段式冲突：A 做了 B，结果 C（身份/行为/反转）",
    "合集解说式标题": "合集解说式：第 N 集/全集/大结局 + 最大悬念",
    "高概念钩子标题": "高概念钩子：一个极端设定 + 一个反问",
    "灵魂拷问式标题": "灵魂拷问：用一句“为什么/凭什么/换作是你”发问",
    "身份/动机反转标题": "身份或动机反转：看似 X，其实是 Y",
    "情感/命运对比标题": "情感/命运对比：两个人的命运/前后境遇对照",
}
TITLE_WORD_COUNTS = ["5-10", "10-15", "15-20", "20-25", "25-30", "30-35"]

TEXT_MODEL_TIERS = {
    "high-model-plus": {"name": "全能旗舰", "unit_chars": 300},
    "high-model-pro": {"name": "深度推理", "unit_chars": 150},
    "high-model-vip": {"name": "旗舰推理", "unit_chars": 100},
    "fast-model-flash": {"name": "性能极速", "unit_chars": 600},
}

CHARS_PER_SECOND = 4.5  # 成片配音语速（字/秒，按 skill v3），用于字数 <-> 时长换算
SCRIPT_SYSTEM_PROMPT = "你是专业的短视频解说编剧，只输出要求的 JSON。"

INSERT_EVERY = 6          # 每 N 句旁白后插 1 段原声（legacy：无转写时的均摊兜底）
ORIGINAL_MIN = 2.5        # 原声段最短
ORIGINAL_MAX = 4.0        # 原声段最长
ORIGINAL_PREFERRED = 3.2  # 原声段首选时长
HOOK_DURATION = 3.0       # 爆款开头原片时长（legacy 兜底）

# v3：语义匹配 + 完整句原片穿插（有转写时生效）
INSERT_EVERY_V3 = 5       # 每 N 个旁白镜头插 1 段完整原片（config.insertEvery，clamp 3–8）
ORIGINAL_MIN_V3 = 3.0     # 原片段最短
ORIGINAL_MAX_V3 = 8.0     # 原片段最长
ORIGINAL_PREFERRED_V3 = 5.5
HOOK_MIN_V3 = 2.5         # hook 完整句时长下限
HOOK_MAX_V3 = 6.0         # hook 完整句时长上限
HOOK_KEYWORDS = ("离婚", "出轨", "背叛", "滚", "死", "打", "哭", "凭什么", "钱", "孩子", "婚", "骗", "走")
# 短剧爆款档的镜头长度：一句一镜，相邻两句只有在「画面连续」时才并成长镜头，
# 长镜头让画面有足够时间交代清楚，避免 1.8s 一切、每格都对不上解说。
# 实测（1212 项目 66 句）：上限 2.2s→59 镜/2.31s，5.5s+6s 间隔→44 镜/3.10s，对齐分 0.27→0.32。
DRAMA_SHOT_MAX = 5.5       # 合并后单镜头上限
DRAMA_SHOT_JOIN_GAP = 6.0  # 两段画面首尾相差超过这个秒数就不合并（不是同一场戏）

# 原片硬字幕/水印打码带（占画面高度比例）；auto 覆盖 66%–74% 硬字幕与 76%–78% 水印
MASK_REGION_PRESETS = {"auto": (0.655, 0.09), "lower": (0.72, 0.10)}
MASK_TOP_RANGE = (0.30, 0.95)
MASK_HEIGHT_RANGE = (0.06, 0.35)

SUBTITLE_SIZE_RATIO = {"small": 0.045, "medium": 0.0574, "large": 0.07}
SUBTITLE_ALIGNMENT = {"bottom": 2, "middle": 5, "top": 8}

INDEX_QUALITY_MODEL = {"normal": "small", "high": "medium", "ultra": "large-v3"}

# 合规过滤词表（safetyReview=true 时生效，命中替换为 …）
SAFETY_WORDS = [
    "血腥", "血流成河", "屠戮", "杀戮", "屠杀", "残肢", "割喉", "爆头", "断肢",
    "尸体", "内脏外露", "肢解", "活埋", "虐待", "致残",
    "色情", "情色", "裸露", "强奸", "猥亵", "淫秽", "性交", "肉欲",
    "暴恐", "恐怖袭击", "恐怖分子", "炸弹", "爆炸物", "劫持人质", "枪击", "自杀",
]

# (aspect, resolution) -> (width, height)
CANVAS_MAP = {
    ("16:9", "1080P"): (1920, 1080),
    ("16:9", "720P"): (1280, 720),
    ("9:16", "1080P"): (1080, 1920),
    ("9:16", "720P"): (720, 1280),
    ("1:1", "1080P"): (1080, 1080),
    ("1:1", "720P"): (720, 720),
    ("4:3", "1080P"): (1440, 1080),
    ("4:3", "720P"): (960, 720),
}

# ── 默认配置（spec §5 第 20 条口径：开关类默认 false） ────────────────────────
DEFAULT_SUBTITLE = {
    "burn": True,
    "font": "Microsoft YaHei",
    "size": "medium",
    "color": "#FFD75E",
    # 描边 4：3px 在 1080 宽的白/浅色路面上几乎看不见（实测 4:01 白字贴灰底对比不足）
    "outline": 4,
    "outlineColor": "#000000",
    "position": "mask",
    "maxChars": 0,   # 0 = 按画布自动（横屏 18 / 竖屏 9）
    "bilingual": False,
    # v3.1 默认成片风格：原片字幕只模糊字幕行本身 + 新字幕压在码上
    "maskOriginal": True,
    "maskMode": "blur",       # blur | mosaic（默认常规模糊，更干净）
    "maskRegion": "auto",     # auto（自动检测紧范围）| lower | custom
    "maskTop": 0.655,         # 兜底字幕行范围
    "maskHeight": 0.09,
    "maskInsetX": 0.06,       # 兜底时左右留白（占画面宽度比例）
}

DEFAULT_CONFIG = {
    "title": "", "tags": [],
    "sourceMode": "auto", "customScript": "",
    "narrationMode": "insert",
    "writingStyle": DEFAULT_WRITING_STYLE, "copyStyle": "简洁直接",
    "openingMode": "highlight_flashback",
    "hotOpening": True, "autoRoleNames": False,
    "titleMode": "auto", "titleChars": "20-25", "titleText": "",
    "contentGuide": "",
    "sourceLang": "zh", "outputLang": "zh",
    "subtitleMode": "auto", "trimIntroOutro": False,
    "indexQuality": "high", "model": "",
    "highQuality": False, "safetyReview": False, "projectCount": 1,
    "characterAnalysis": False, "factCheck": True, "roleTags": True,
    "lockedScript": "",
    "aspect": "source", "resolution": "1080P", "fps": 25,
    "videoDuration": "auto",
    "template": "none", "exportDir": "", "targetChars": 0,
    # 片尾 + 成片目录：默认落在 ~/Desktop/短剧解说 下（用户固定投放位置）
    "outroPath": str(Path.home() / "Desktop" / "短剧解说" / "片尾.mp4"),
    "outroEnabled": True,
    "insertEvery": 5,  # v3：每 N 个旁白镜头插 1 段完整原片（clamp 3–8）
    "whisperModel": "auto",
    "voice": "zh-CN-YunxiNeural", "rate": "+0%", "pitch": "+0Hz", "volume": "+25%",
    "narrationVolume": 1.0, "ducking": True, "bgmDuck": True,
    "matchSourceLoudness": True,   # 解说音量自动对齐原片人声（LUFS）
    "narrationTargetOffsetDb": 1.5,  # 解说比原片人声高 1.5 dB，压在原声之上才听得清
    # 成片响度收口到平台口径（只重编码音频轨，画面不动）
    "normalizeLoudness": True,
    # 镜头连续性硬约束：同一素材的相邻镜头不许重叠/倒带，连续镜头数与单集占比都有上限
    "maxSameMaterialRun": 6,
    "shotQuotaRatio": 0.25,
    # 素材耗尽时的最后一档：不要求内容相似，只要求「位置在上一镜之后」。
    # 收尾最容易挤爆，这时连续播放比精确相关更重要。
    "continuityOrderOnlyFallback": True,
    # 片尾卡与主片之间留白，别把最后一句的尾音压掉
    "outroGapSeconds": 0.4,
    # 语义对齐次序自洽：模型按字面相似挑段落，会给出跨几分钟的乱序映射
    # （实测 97 句里 12 句落到几分钟外，下游就成了「同一集里倒带」）。
    # 只丢不造：被丢的句子回退字面匹配，由插值锚点约束在合理位置。
    "alignMonotoneFix": True,
    "alignMonotoneTolerance": 20.0,   # 同一场戏内的轻微回退（≤20s）视为允许
    # 尾部「装不下」的命中点不采信：旁白镜头 1:1 吃素材，是硬下界不是调参
    "alignTailCapacityCheck": True,
    # 剩下的素材不足这么多秒时，收尾按顺序铺满，不再按相似度挑
    "tailOrderLockSeconds": 60.0,
    # 爆款开头：直接用短剧第 1 集 0–N 秒当开场原声（不解说、不垫 BGM）
    "openingFromFirst": True,
    "openingSeconds": 24,
    "subtitle": DEFAULT_SUBTITLE,
    "bgmMode": "none", "bgmPreset": "tension", "bgm": "",
    "bgmVolume": 1.0, "bgmGainDb": 0, "bgmFadeIn": 0.8, "bgmFadeOut": 1.2,
    "bgmSkipHook": True,          # BGM 从解说正文开始，不盖住爆款开头的原声
    "openByRelationLines": 0,     # 0=首次出现直接「角色+人名」；>0 则前 N 句只留身份
    # ── 幻剪 video_explain_setting 全字段（2026-11-06 逆向） ──
    "timelineMode": "normal",                 # normal | source_locked（固定时长解说）
    "narrateMode": "full",                    # full | fragment（原片穿插）
    "narrateFragmentMaterialCount": 1,
    "explainCopySource": "auto",              # auto | custom
    "copyStyleId": "simple",
    "videoType": "短剧",
    "videoSubtitleSource": "auto",            # auto | local | none
    "videoLanguage": "zh",
    "textModelId": "fast-model-flash",
    "referenceText": "",
    "videoBackground": "",
    "videoSerialInfo": "",
    "highMatchMode": False,
    "securityReviewMode": False,
    "highQualityContentMode": False,
    "originalSoundSetting": {"mode": "duck", "volume": 0.35},
    "addOriginalDensity": "auto",             # auto | low | middle | high
    "autoRoleRename": False,
    "videoBurstStart": False,
    "titleCreationFormula": "自动",
    "titleWordCount": "",
    "enableMaterialTrimLimit": False,
    "materialTrimHeadSec": 0.0,
    "materialTrimTailSec": 0.0,
    "simpleGenerateMode": False,
    "writingModeExtendData": {},
}

# 事件 phase -> stage（spec §5 第 17 条）
STAGE_BY_PHASE = {
    "probe": "probe",
    "asr": "asr",
    "script": "script",
    "plan": "script",
    "tts": "tts",
    "match": "match",
    "render": "render",
    "export": "export",
    "done": "done",
}
_STATE: dict[str, str] = {"stage": "probe"}


# ═══════════════════════════════════════════════════════════════════════════
# 基础工具
# ═══════════════════════════════════════════════════════════════════════════

SOURCE_ASPECTS = ("source", "original", "跟随原片", "保持原片", "原片")


def source_canvas(materials) -> tuple[int, int] | None:
    """从原片素材的实测尺寸推断画布：保持原片尺寸，仅做 yuv420p 需要的偶数对齐。"""
    if isinstance(materials, dict):
        candidates = list(materials.values())
    else:
        candidates = list(materials or [])
    for material in candidates:
        width = int(material.get("width") or 0)
        height = int(material.get("height") or 0)
        if width > 0 and height > 0:
            return max(2, width - width % 2), max(2, height - height % 2)
    return None


def canvas_for(config: dict, materials=None) -> tuple[int, int]:
    """按 config.aspect / config.resolution 返回成片画布 (width, height)。

    aspect=source（跟随原片）时，直接采用原片实测尺寸，不再强制 9:16。
    """
    aspect = str(config.get("aspect") or "16:9").strip().lower().replace("：", ":")
    if aspect in SOURCE_ASPECTS:
        source = source_canvas(materials)
        if source:
            return source
        # 没探测到原片尺寸时退回横屏 16:9（短剧原片绝大多数是横版）
        return CANVAS_MAP[("16:9", "1080P")]
    resolution = str(config.get("resolution") or "1080P").strip().upper()
    if resolution in ("720", "720P", "HD"):
        resolution = "720P"
    elif resolution in ("1080", "1080P", "FHD"):
        resolution = "1080P"
    for key in ((aspect, resolution), (aspect, "1080P")):
        if key in CANVAS_MAP:
            return CANVAS_MAP[key]
    return CANVAS_MAP[("16:9", "1080P")]


def text_chars(lines: list[dict]) -> int:
    """统计文案实际字数（忽略空白）。"""
    total = 0
    for line in lines:
        total += len(re.sub(r"\s+", "", str(line.get("text") or "")))
    return total


def dynamic_max_tokens(share_chars: int) -> int:
    """按本次要求字数动态放大 max_tokens（推理模型的 reasoning 也计入 completion）。"""
    return max(4000, min(16000, math.ceil(share_chars * 2.8) + 2000))


def materials_total_duration(project: dict) -> float:
    total = 0.0
    for material in project.get("materials", []):
        duration = float(material.get("duration") or 0)
        if duration <= 0:
            try:
                duration = probe(material["path"])["duration"]
            except Exception:
                duration = 0.0
        total += max(0.0, duration)
    return total


def parse_episode_number(name: str) -> int | None:
    """从文件名里取集数：`001_剧名-第1集.mp4` / `第12集` / `EP12`。"""
    stem = Path(str(name or "")).stem
    for pattern in (r"第\s*(\d{1,4})\s*集", r"\bEP?\s*(\d{1,4})\b", r"^(\d{1,4})[_\-\s\.]", r"^(\d{1,4})$"):
        match = re.search(pattern, stem, flags=re.IGNORECASE)
        if match:
            return int(match.group(1))
    return None


def parse_episode_spec(spec: str) -> set[int]:
    """`1-5,8,12~14` → {1..5,8,12,13,14}。"""
    wanted: set[int] = set()
    for part in re.split(r"[,，、;；\s]+", str(spec or "").strip()):
        if not part:
            continue
        rng = re.match(r"^(\d{1,4})\s*[-~至]\s*(\d{1,4})$", part)
        if rng:
            low, high = int(rng.group(1)), int(rng.group(2))
            wanted.update(range(min(low, high), max(low, high) + 1))
        elif part.isdigit():
            wanted.add(int(part))
    return wanted


def filter_materials_by_episodes(materials: list[dict], spec: str) -> list[dict]:
    """按选集过滤素材；有明确选集但匹配不到时返回空，禁止偷偷使用全部素材。"""
    wanted = parse_episode_spec(spec)
    if not wanted:
        return materials
    return [
        material for material in materials
        if parse_episode_number(material.get("name") or material.get("path") or "") in wanted
    ]


def snap_opening_duration(transcript: list[dict], material_path: str, seconds: float, max_extra: float = 4.0) -> float:
    """把爆款开头的切点顺延到「这句话说完」，避免最后一句被砍。

    优先取跨过 seconds 的那句的结束时间；落在句间空隙就取下一句的结束。
    最多再拖 max_extra 秒，防止一直连到下一句。
    """
    entry = next((item for item in transcript or [] if str(item.get("path")) == str(material_path)), None)
    if not entry:
        return seconds
    segments = [
        (float(seg.get("start") or 0), float(seg.get("end") or 0))
        for seg in entry.get("segments") or []
        if float(seg.get("end") or 0) > 0
    ]
    if not segments:
        return seconds
    end = None
    for start, stop in segments:
        if start <= seconds < stop:
            end = stop
            break
        if start >= seconds:
            end = stop
            break
    if end is None:
        return seconds
    return min(max(seconds, end), seconds + max_extra)


def opening_until_intro_end(
    transcript: list[dict],
    material_path: str,
    min_seconds: float = 12.0,
    max_seconds: float = 60.0,
    gap: float = 1.5,
) -> float:
    """爆款开头不再按固定秒数切：跟着第一集开场的原片解说走，遇到明显停顿就收尾。

    短剧第 1 集开头通常是一段专门用来钩人的旁白/冲突，讲完会有一个明显停顿（换场景/起音乐）。
    从 0 秒开始连续累积 ASR 段，遇到 gap 秒以上的空隙且已过 min_seconds 就停。
    """
    entry = next((item for item in transcript or [] if str(item.get("path")) == str(material_path)), None)
    if not entry:
        return min_seconds
    segments = sorted(
        (
            (float(seg.get("start") or 0), float(seg.get("end") or 0))
            for seg in entry.get("segments") or []
            if float(seg.get("end") or 0) > 0
        ),
        key=lambda pair: pair[0],
    )
    if not segments:
        return min_seconds
    end = 0.0
    for start, stop in segments:
        if start - end > gap and end >= min_seconds:
            break
        end = max(end, stop)
        if end >= max_seconds:
            break
    return max(min_seconds, min(end + 0.8, max_seconds))


def resolve_target_chars(project: dict) -> tuple[int, str]:
    """返回 (目标字数, 来源)。幻剪 videoDuration 优先，其次 targetChars，最后按时长推算。"""
    config = project.get("config", {})
    duration = str(config.get("videoDuration") or "auto").strip()
    if duration in VIDEO_DURATIONS and duration != "auto":
        _, _, low, high = VIDEO_DURATIONS[duration]
        base = int(round((low + high) / 2))
        # 爆款开头要占掉前 N 秒，旁白目标相应扣掉，成片总时长才不会爆
        if bool(config.get("openingFromFirst", True)):
            try:
                opening = 30.0
            except (TypeError, ValueError):
                opening = 24.0
            base = max(200, base - int(round(opening * 4.5)))
        return base, f"videoDuration={duration}"
    configured = int(config.get("targetChars") or 0)
    if configured > 0:
        return configured, "config"
    total = materials_total_duration(project)
    if is_drama_viral(config) and _DRAMA_OK:
        # 短剧：按 skill v3 反推字数 —— 成片秒数（按集数查体量表）× (1 − 原片占比) × 4.5
        try:
            from skill_duanju import skill_v3 as _skill_v3

            episodes = len(project.get("materials") or [])
            ratio = _skill_v3.clamp_ratio(config.get("originalRatio") or _skill_v3.RATIO_DEFAULT)
            plan = _skill_v3.plan(episodes=episodes, source_seconds=total, ratio=ratio)
            return int(plan["chars"]), (
                f"auto:skill_v3上限:{plan['source']}/成片{plan['filmSeconds']:.0f}s"
                f"/解说{plan['seconds']:.0f}s/原片{plan['ratio']*100:.0f}%"
            )
        except Exception:
            return target_chars_for_drama(total, 0), "auto:drama"
    auto = int(round(total * 0.75))
    return max(600, min(15000, auto)), "auto"


def _subtitle_style_marker(scope) -> "Path | None":
    """字幕样式「已按新版默认迁移过」的标记文件。

    之前把 #FFD75E / medium 一律当成「没选过」直接覆盖成白色大号 —— 结果是用户在
    面板里重新选金色也永远不生效（改完还是白字）。改成一次性迁移：第一次渲染时把
    旧默认值升级掉并落标记，之后面板里的值就是用户的选择，不再被覆盖。
    """
    if scope is None:
        return None
    try:
        return Path(scope) / ".subtitle-style-v2"
    except TypeError:
        return None


def normalize_config(project: dict, scope=None) -> dict:
    """把旧 project.json（缺字段）补齐成 spec §5 的完整配置。"""
    raw = project.get("config") or {}
    config = dict(DEFAULT_CONFIG)
    for key, value in raw.items():
        if key == "subtitle" or value is None:
            continue
        config[key] = value
    subtitle = dict(DEFAULT_SUBTITLE)
    for key, value in (raw.get("subtitle") or {}).items():
        if value is not None:
            subtitle[key] = value
    # 短剧爆款档的成片观感按参考片标定：白字、大一号、描边 4、固定在中下部。
    # 存量项目里存着旧默认值（#FFD75E / medium / 3px），那批只升级一次；
    # 迁移之后面板里存什么就用什么（用户改成金色也能真正生效）。
    if is_drama_viral(config):
        marker = _subtitle_style_marker(scope)
        already = bool(marker and marker.is_file())
        if not already:
            explicit = raw.get("subtitle") or {}
            legacy = {"color": "#FFD75E", "size": "medium", "outline": 3, "maskCenterY": None}
            for key, value in (("color", "#FFFFFF"), ("size", "large"),
                              ("outline", 4), ("maskCenterY", 0.66)):
                current = explicit.get(key)
                if current in (None, "", legacy[key]):
                    subtitle[key] = value
            if marker is not None:
                try:
                    marker.write_text('{"version":2}', "utf-8")
                except Exception:  # noqa: BLE001
                    pass
    config["subtitle"] = subtitle
    # 固定时长解说（幻剪 timeline_mode=source_locked）：单素材、全解说、AI 自动文案
    if str(config.get("timelineMode") or "normal") == "source_locked":
        config["sourceMode"] = "auto"
        config["explainCopySource"] = "auto"
        config["narrationMode"] = "full"
        config["narrateMode"] = "full"
        config["hotOpening"] = False
        config["videoBurstStart"] = False
        config["highQuality"] = False
        config["highQualityContentMode"] = False
        config["simpleGenerateMode"] = True
        config["videoDuration"] = "auto"
        config["enableMaterialTrimLimit"] = False
    # 幻剪字段 -> 内部引擎字段（兼容旧项目；新字段显式存在时一律以新字段为准，禁止旧默认 False 覆盖新开关）
    if "sourceMode" not in raw and raw.get("explainCopySource") == "custom":
        config["sourceMode"] = "custom"
    if "narrationMode" not in raw and raw.get("narrateMode") == "fragment":
        config["narrationMode"] = "insert"
    if "highQuality" not in raw and raw.get("highQualityContentMode") is not None:
        config["highQuality"] = bool(raw.get("highQualityContentMode"))
    if "safetyReview" not in raw and raw.get("securityReviewMode") is not None:
        config["safetyReview"] = bool(raw.get("securityReviewMode"))
    if "autoRoleNames" not in raw and raw.get("autoRoleRename") is not None:
        config["autoRoleNames"] = bool(raw.get("autoRoleRename"))
    if "hotOpening" not in raw and raw.get("videoBurstStart") is not None:
        config["hotOpening"] = bool(raw.get("videoBurstStart"))
    # 片头模式规范化（openingMode 优先；老项目缺省时按 hotOpening / videoBurstStart 兼容映射）
    try:
        import opening_modes as _om  # noqa: PLC0415

        _raw_open_in = raw if ("openingMode" in raw or "opening_mode" in raw or "hotOpening" in raw or "videoBurstStart" in raw) else config
        _norm_open, _open_src = _om.normalize_opening_mode(_raw_open_in, default_hot_opening=True)
        config["openingMode"] = _norm_open
        if str(config.get("timelineMode") or "normal") == "source_locked":
            config["hotOpening"] = False
        else:
            config["hotOpening"] = (_norm_open == _om.OPENING_MODE_HIGHLIGHT)
    except Exception:  # noqa: BLE001
        if "openingMode" not in config:
            config["openingMode"] = "highlight_flashback" if config.get("hotOpening", True) else "off"
    if raw.get("titleWordCount"):
        config["titleChars"] = str(raw.get("titleWordCount"))
    if raw.get("videoSubtitleSource"):
        config["subtitleMode"] = {"auto": "auto", "local": "existing", "none": "none"}.get(
            str(raw.get("videoSubtitleSource")), config.get("subtitleMode", "auto")
        )
    if raw.get("videoLanguage"):
        config["sourceLang"] = str(raw.get("videoLanguage"))
    # 写作手法与文案风格统一经 writing_styles 规范化并记录旧配置回退（不改历史稿）
    try:
        import writing_styles as _ws  # noqa: PLC0415

        ws_info = _ws.resolve_writing_style(config.get("writingStyle"))
        tone_info = _ws.resolve_tone(config.get("copyStyle"))
        config["writingStyle"] = str(ws_info["id"])
        config["copyStyle"] = str(tone_info["name"])
        if ws_info.get("fallbackFrom"):
            config["legacyWritingStyleFallback"] = str(ws_info["fallbackFrom"])
        if tone_info.get("fallbackFrom"):
            config["legacyCopyStyleFallback"] = str(tone_info["fallbackFrom"])
    except Exception:  # noqa: BLE001
        if raw.get("writingStyle") in WRITING_MODES:
            config["writingStyle"] = str(raw.get("writingStyle"))
    # 短剧默认使用「场景优先」：先锁定连续场景，再逐场写稿、配音和绑定画面。
    # 自定义文案、纯字幕、固定时长/来源锁定与锁定文案不强制切换，保持原有生产路径。
    writing_style = str(config.get("writingStyle") or "").strip()
    canonical_style = WRITING_STYLE_ALIASES.get(writing_style, writing_style)
    scene_first_style = canonical_style in SHORT_DRAMA_STYLES or (
        "短剧" in str(config.get("videoType") or "") and canonical_style not in WRITING_STYLES
        and (writing_style not in WRITING_MODES or writing_style == "short")
    )
    scene_first_default = (
        scene_first_style
        and str(config.get("sourceMode") or "auto").lower() not in ("custom", "subtitle", "subtitles")
        and str(config.get("timelineMode") or "normal") != "source_locked"
        and not str(config.get("lockedScript") or "").strip()
        and str(config.get("subtitleMode") or "auto") not in ("existing", "none")
    )
    config["sceneFirstMode"] = bool(raw.get("sceneFirstMode")) if "sceneFirstMode" in raw else scene_first_default
    # 显式切到低/中/高密度档时，清除旧残留自定义比例干扰
    if str(config.get("addOriginalDensity") or "").strip().lower() in ("low", "middle", "high"):
        config["originalRatioPct"] = None
        config["originalRatio"] = None
    if config["sceneFirstMode"]:
        # 保留用户在「全解说 / 原片穿插」及「片头模式 / 自动爆款开头」上的明确选择，仅在未显式设置时给默认
        if "narrationMode" not in raw and "narrateMode" not in raw:
            config["narrationMode"] = "insert"
        if "openingMode" not in raw and "opening_mode" not in raw and "hotOpening" not in raw and "videoBurstStart" not in raw:
            config["openingMode"] = "highlight_flashback"
            config["hotOpening"] = True
        config["outroEnabled"] = False
    return config


def _binding_matches(review: dict) -> bool:
    """校验 review 里的 scenePlan 是否真的是这版文案的绑定（改过稿就要重绑）。"""
    plan = review.get("scenePlan") or {}
    scenes = plan.get("scenes") or []
    if not scenes:
        return False
    bound = "".join(str(row.get("narration") or "") for row in scenes)
    lines = "".join(str(item or "") for item in (review.get("lines") or []))
    norm = lambda text: "".join(ch for ch in text if ch.strip() and ch not in "。！？!?，,、；;：: \n\t")
    return norm(bound) == norm(lines)


def _find_sibling_review(project_dir: Path) -> Path | None:
    """仅恢复同一项目且完整素材路径相同的记录。

    """
    root = Path(os.environ.get("DSH_AI_VIDEO_ROOT") or (project_dir.parent))
    review_root = root / "review"
    if not review_root.is_dir():
        return None
    try:
        project = json.loads((project_dir / "project.json").read_text(encoding="utf-8-sig"))
    except Exception:  # noqa: BLE001
        project = {}
    # Old names and basenames alone are ambiguous across multiple projects.
    paths = {str(Path(str(m.get("path") if isinstance(m, dict) else m)).resolve()).casefold()
             for m in project.get("materials", [])}
    for f in sorted(review_root.glob("*/state.json"), key=lambda f:f.stat().st_mtime,reverse=True):
        try:
            state = json.loads(f.read_text("utf-8-sig"))
            script = f.with_name("script_review.json")
            source = {str(Path(m).resolve()).casefold() for m in state.get("materials",[])}
            if state.get("projectId") == project_dir.name and source == paths and paths and script.is_file():
                if json.loads(script.read_text("utf-8-sig")).get("runId") == state.get("runId"):
                    return script
        except (OSError, ValueError, TypeError):
            continue
    return None


def resolve_scene_review_binding(config: dict, review: dict, text_count: int) -> tuple[dict | None, list[str], bool]:
    """区分需要场景重建的旧版人工稿与新版损坏绑定，禁止静默退回自由匹配。"""
    scene_plan = review.get("scenePlan")
    scene_ids = [str(value) for value in (review.get("sceneIds") or [])]
    if not config.get("sceneFirstMode"):
        return scene_plan, scene_ids, False
    if not scene_plan and not scene_ids:
        return None, [], True
    if not scene_plan or len(scene_ids) != text_count:
        raise RuntimeError("人工稿缺少完整的场景 ID 绑定，已停止开渲；请重新生成脚本预览后再修改")
    if not _binding_matches(review):
        # scenePlan 是上一版稿子留下的（改稿后没重绑）：当作没有绑定，重新绑定
        return None, [], True
    return scene_plan, scene_ids, False


def resolve_writing_style(config: dict) -> dict[str, str]:
    """返回规范化后的 {id, name, desc, directive, fallbackFrom}，统一指向 writing_styles 真源。"""
    try:
        import writing_styles as _ws  # noqa: PLC0415

        info = _ws.resolve_writing_style(config.get("writingStyle"))
        return {
            "id": str(info["id"]),
            "name": str(info["name"]),
            "desc": str(info["desc"]),
            "directive": str(info["directive"]),
            "fallbackFrom": str(info.get("fallbackFrom") or ""),
        }
    except Exception:  # noqa: BLE001
        raw = str(config.get("writingStyle") or "drama_viral").strip()
        style = dict(WRITING_STYLES.get(raw, WRITING_STYLES["drama_viral"]))
        style["id"] = raw if raw in WRITING_STYLES else "drama_viral"
        return style


def resolve_duration_label(config: dict) -> str:
    duration = str(config.get("videoDuration") or "auto")
    labels = {
        "auto": "自动时长", "75_90": "15~20秒", "150_200": "30~40秒",
        "300_400": "60~90秒", "600_800": "120~150秒", "950_1500": "200~300秒",
        "1800_2200": "300~400秒", "4000_5000": "10分钟以上",
    }
    return labels.get(duration, "自动时长")


def resolve_title_word_count(config: dict) -> str:
    value = str(config.get("titleWordCount") or config.get("titleChars") or "20-25")
    return value if re.fullmatch(r"\d+\s*-\s*\d+", value) else "20-25"


VIRAL_WRITING_STYLES = {"drama_viral", "highlight_flashback", "anomaly_ladder", "info_gap_roast"}


def is_drama_viral(config: dict) -> bool:
    """是否走「短剧爆款解说（抖音）」引擎（含 DUAN-37 上架的四套爆款结构）。"""
    return str(config.get("writingStyle") or "").strip() in VIRAL_WRITING_STYLES


# 剧情卡对所有短剧类写作手法都生效（v2/v1 不走 drama_profile，但一样会把人物写混）
SHORT_DRAMA_STYLES = VIRAL_WRITING_STYLES | {"shortdrama_v2", "shortdrama_v1"}


def is_short_drama_style(config: dict) -> bool:
    style = str(config.get("writingStyle") or "").strip()
    if style in SHORT_DRAMA_STYLES:
        return True
    return "短剧" in str(config.get("videoType") or "")


def resolve_whisper_model(config: dict) -> tuple[str, str]:
    """indexQuality 决定 whisper 模型；whisperModel 显式给出且非 auto 时以用户为准。"""
    quality = str(config.get("indexQuality") or "normal").strip().lower()
    mapped = INDEX_QUALITY_MODEL.get(quality, "small")
    explicit = str(config.get("whisperModel") or "").strip()
    if explicit and explicit.lower() != "auto":
        return explicit, "config.whisperModel"
    return mapped, f"indexQuality={quality}"


def whisper_model_cached(model_size: str) -> bool:
    """判断某个 faster-whisper 模型是否已完整缓存（优先复用 fetch_model 的离线检查）。"""
    try:
        from fetch_model import model_cached

        if model_cached(model_size):
            return True
    except Exception:  # noqa: BLE001 - 旧缓存目录/特殊仓库名走下面的兜底扫描
        pass
    if not MODEL_DIR:
        return False
    snapshots = Path(MODEL_DIR) / f"models--Systran--faster-whisper-{model_size}" / "snapshots"
    if not snapshots.is_dir():
        return False
    for snapshot in snapshots.iterdir():
        model_bin = snapshot / "model.bin"
        try:
            if model_bin.is_file() and model_bin.stat().st_size > 10 * 1024 * 1024:
                return True
        except OSError:
            continue
    return False


def load_whisper_model(model_size: str):
    """加载 faster-whisper 模型（首次会下载）。

    下载/初始化期间每 5s emit 一条等待进度：既能让面板显示“还在动”，
    也避免用户以为卡死而重复点生成。失败时给出可操作的中文提示。
    """
    import threading
    import time

    from faster_whisper import WhisperModel

    cached = whisper_model_cached(model_size)
    if not cached:
        # 优先用内置下载助手：hf-mirror 直连 + 断点续传 + sha256 校验。
        # hf_hub 的 Xet 后端在镜像上可能长时间 0 字节挂起（本机已复现）。
        try:
            from fetch_model import ensure_model  # 同目录模块

            emit(phase="asr", progress=25, message=f"本地缺少 {model_size} 模型，开始下载（hf-mirror 直连，可断点续传）")
            last_emit = [0.0]

            def _fetch_log(message: str) -> None:
                now = time.time()
                text = str(message).strip()
                if text.startswith("[OK]") or now - last_emit[0] >= 3.0:
                    last_emit[0] = now
                    emit(phase="asr", progress=25, message=text)

            ensure_model(model_size, log_callback=_fetch_log)
            cached = whisper_model_cached(model_size)
        except Exception as error:  # noqa: BLE001
            emit(phase="asr", progress=25, message=f"模型预下载失败（{error}），回退 hf_hub 下载")

    started = time.time()
    stop = threading.Event()

    def heartbeat() -> None:
        while not stop.wait(5.0):
            waited = int(time.time() - started)
            if cached:
                message = f"加载语音识别模型 {model_size}（本地缓存）… 已等待 {waited}s"
            else:
                message = (
                    f"下载语音识别模型 {model_size}（首次约 1.5GB，来源 hf-mirror）… "
                    f"已等待 {waited}s；网速慢时耗时较长，可取消后把「素材索引质量」改为「标准」"
                )
            emit(phase="asr", progress=25, message=message)

    thread = threading.Thread(target=heartbeat, daemon=True)
    thread.start()
    try:
        model = WhisperModel(
            model_size,
            device="cpu",
            compute_type="int8",
            download_root=MODEL_DIR or None,
        )
    except Exception as error:  # noqa: BLE001
        raise RuntimeError(
            f"语音识别模型 {model_size} 加载/下载失败：{error}。"
            f"请检查网络（HF_ENDPOINT={os.environ.get('HF_ENDPOINT') or 'https://hf-mirror.com'}），"
            "或在「素材索引质量」选择「标准」（small 模型本地已缓存）。"
        ) from error
    finally:
        stop.set()
        thread.join(timeout=1.0)
    emit(phase="asr", progress=25, message=f"语音识别模型 {model_size} 就绪（{time.time() - started:.1f}s）")
    return model


def resolve_burn(config: dict) -> bool:
    """subtitle.burn + subtitleMode=existing 强制不烧录。"""
    if str(config.get("subtitleMode") or "auto").strip().lower() == "existing":
        return False
    return bool((config.get("subtitle") or {}).get("burn", True))


def bgm_duck(config: dict) -> bool:
    """bgmDuck 优先，兼容 UI 的 ducking 字段。"""
    if "bgmDuck" in config:
        return bool(config.get("bgmDuck"))
    return bool(config.get("ducking", True))


def sanitize_filename(name: str) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", str(name or "")).strip(" .")
    return cleaned or "video"


def emit(**event) -> None:
    """输出一行 JSON 事件；自动补 stage（spec §5 第 17 条）。"""
    phase = event.get("phase")
    stage = event.pop("stage", None)
    if stage is None:
        stage = STAGE_BY_PHASE.get(str(phase or ""))
    if stage:
        _STATE["stage"] = stage
    event["stage"] = stage or _STATE["stage"]
    event.setdefault("ts", None)
    print(json.dumps(event, ensure_ascii=False), flush=True)


def log(message: str) -> None:
    emit(message=message)


def _error_tail(data: bytes, limit: int = 700) -> str:
    """ffmpeg 的 stderr 前十行是构建信息，报错时只保留真正的错误行。"""
    text = data.decode("utf-8", "replace")
    banner = ("--enable-", "configuration:", "libavutil", "libavcodec", "libavformat",
              "libavfilter", "libswscale", "libswresample", "built with", "Copyright (c)")
    lines = [line for line in text.splitlines() if line.strip() and not line.lstrip().startswith(banner)]
    joined = " ".join(lines).strip()
    return (joined or text.strip())[-limit:]


# Windows：子进程都要 CREATE_NO_WINDOW，否则宿主没有控制台时 ffmpeg 会自己弹一个窗
_NO_WINDOW = 0x08000000 if __import__("os").name == "nt" else 0


def run_capture(args: list[str], timeout: int = 600) -> bytes:
    """执行命令并返回 stdout 原始字节（用于音频能量分析）。"""
    proc = subprocess.run(args, capture_output=True, timeout=timeout,
                          creationflags=0x08000000 if os.name == "nt" else 0)
    if proc.returncode != 0:
        raise RuntimeError(f"{Path(args[0]).name} 失败({proc.returncode})")
    return proc.stdout


def run(cmd: list[str], cwd: Path | None = None, timeout: int | None = None) -> subprocess.CompletedProcess:
    proc = subprocess.run(cmd, cwd=str(cwd) if cwd else None, capture_output=True, timeout=timeout,
                          creationflags=_NO_WINDOW)
    if proc.returncode != 0:
        raise RuntimeError(f"{Path(cmd[0]).name} 失败({proc.returncode}): {_error_tail(proc.stderr)}")
    return proc


def probe(path: str) -> dict:
    proc = run([FFPROBE, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", path])
    data = json.loads(proc.stdout.decode("utf-8", "replace") or "{}")
    video = next((s for s in data.get("streams", []) if s.get("codec_type") == "video"), {})
    audio = next((s for s in data.get("streams", []) if s.get("codec_type") == "audio"), {})
    return {
        "duration": float(data.get("format", {}).get("duration") or video.get("duration") or 0.0),
        "width": int(video.get("width") or 0),
        "height": int(video.get("height") or 0),
        "codec": video.get("codec_name") or "",
        "has_audio": bool(audio),
    }


def split_sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[。！？!?；;\n])", text)
    out = []
    for part in parts:
        part = part.strip().strip('"').strip()
        if part:
            out.append(part)
    if not out and text.strip():
        out = [text.strip()]
    return out


def build_artifacts(out: Path, only: tuple[str, ...] | None = None) -> list[dict]:
    """按实际存在的产物生成 artifacts 列表（spec §5 第 18 条）。

    only 用于 plan / script_only：只上报本次真的产出的文件，避免把上一次
    full 运行留下的 final.mp4 / edl.json 当作本次产物。
    """
    specs = [
        ("final.mp4", "video"),
        ("cover.jpg", "image"),
        ("subtitles.ass", "text"),
        ("script.json", "text"),
        ("transcript.json", "text"),
        ("materials.json", "text"),
        ("edl.json", "text"),
        ("cues.json", "text"),
        ("timeline.json", "text"),
        ("align_map.json", "text"),
        ("align_map_status.json", "text"),
        ("scene_plan.json", "text"),
        ("audio_manifest.json", "text"),
        ("style_report.json", "text"),
    ]
    artifacts = []
    for name, kind in specs:
        if only is not None and name not in only:
            continue
        if (out / name).exists():
            artifacts.append({"name": name, "path": f"output/{name}", "kind": kind})
    if only is None:
        for ed_key, ed_label in (("starmap", "星图版"), ("alias", "别名分佣版")):
            ed_rel = f"editions/{ed_key}/final.mp4"
            if (out / ed_rel).exists():
                artifacts.append({"name": f"{ed_label}-final.mp4", "path": f"output/{ed_rel}", "kind": "video", "edition": ed_key})
            pub_rel = f"editions/{ed_key}/publish.json"
            if (out / pub_rel).exists():
                artifacts.append({"name": f"{ed_label}-publish.json", "path": f"output/{pub_rel}", "kind": "text", "edition": ed_key})
        if (out / "editions" / "manifest.json").exists():
            artifacts.append({"name": "editions-manifest.json", "path": "output/editions/manifest.json", "kind": "text"})
    return artifacts


# ═══════════════════════════════════════════════════════════════════════════
# 网关与 JSON 解析
# ═══════════════════════════════════════════════════════════════════════════

def gateway_chat(
    messages: list[dict],
    model: str,
    max_tokens: int = 4000,
    temperature: float = 0.8,
    reasoning_effort: str | None = None,
) -> dict:
    """调用 OpenAI 兼容网关，返回 {content, finish_reason, usage}。

    注意：推理模型在 max_tokens 不够时 message.content 为空、reasoning_content 被截断，
    绝不能把 reasoning_content 当作正文使用。
    """
    model = mp.normalize_model_id(model) or model_choice("text")
    if mp.is_cli_model(model):
        # 本机 CLI 强模型桥接：把 system/user 消息压成纯文本 prompt 走 stdin
        system_parts = [str(item.get("content") or "") for item in messages if item.get("role") == "system"]
        user_parts = [str(item.get("content") or "") for item in messages if item.get("role") != "system"]
        content = mp.cli_chat(model, "\n\n".join(user_parts), system="\n\n".join(system_parts),
                              timeout=300)
        return {"content": content, "finish_reason": "stop", "usage": {}}
    route_gw, route_key, upstream_model = mp.resolve_gateway_route(model, GATEWAY, GATEWAY_KEY)
    payload_data = {
        "model": upstream_model,
        "messages": messages,
        "max_tokens": max_tokens,
        "temperature": temperature,
        "stream": False,
    }
    # 网关默认开推理：仅对实测支持关闭推理的模型传 "none"；MiniMax 绝不传
    mp.apply_reasoning_policy(payload_data, upstream_model, reasoning_effort or "")
    payload = json.dumps(payload_data, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        mp.completion_url(route_gw, upstream_model),
        data=payload,
        headers=mp.gateway_headers(route_key),
        method="POST",
    )
    with mp.open_gateway(request, timeout=300) as response:
        data = json.loads(response.read().decode("utf-8", "replace"))
    choice = (data.get("choices") or [{}])[0]
    message = choice.get("message") or {}
    content = message.get("content")
    if isinstance(content, list):
        content = "".join(part.get("text", "") for part in content if isinstance(part, dict))
    return {
        "content": str(content or "").strip(),
        "finish_reason": str(choice.get("finish_reason") or ""),
        "usage": data.get("usage") or {},
    }


def extract_json(text: str) -> dict | None:
    text = text.strip()
    text = re.sub(r"^```(?:json)?\s*", "", text)
    text = re.sub(r"\s*```$", "", text)
    for candidate in (text, text[text.find("{"): text.rfind("}") + 1] if "{" in text else ""):
        if not candidate:
            continue
        try:
            parsed = json.loads(candidate)
            if isinstance(parsed, dict):
                return parsed
        except Exception:
            continue
    return None


def analyze_character_facts(config: dict, transcript_text: str, model: str) -> str:
    """从转写里提取人物关系与「谁做了什么」的事实清单，供文案生成/校验使用。"""
    corpus = (transcript_text or "").strip()
    if not corpus:
        return ""
    prompt = f"""你是短剧剧情分析。阅读下面的素材台词转写，输出「人物关系与关键事实清单」，供解说文案遵守。

要求：
1. 人物只用身份称呼：丈夫（也可叫男人）、妻子、妻子的前男友（不要写真实姓名）。
2. 逐条写清关系与动作的主语：谁等了谁、谁给谁道歉、谁提出假离婚、谁卖房、谁追出去、谁去了外地等。
3. 台词里的第一人称不能直接当成旁白事实；要结合上下文判断说话人，判断不了就写「不确定」，不要猜。
4. 只写转写能确认的内容，不要编造；不要输出分析过程。
5. 每条一行，8–15 条，尽量短。

素材台词：
{corpus[:12000]}
"""
    try:
        response = gateway_chat(
            [{"role": "user", "content": prompt}],
            model,
            max_tokens=1600,
            temperature=0.2,
            reasoning_effort="none",
        )
    except Exception:  # noqa: BLE001
        return ""
    facts = str(response.get("content") or "").strip()
    facts = re.sub(r"^```.*?\n|```$", "", facts, flags=re.S).strip()
    return facts[:1800]


def clarify_relationship_terms(lines: list[dict]) -> list[dict]:
    """统一关系词：旧爱→前男友；首次出现前男友时写成「妻子的前男友」。"""
    clarified: list[dict] = []
    first_mention = True
    for line in lines:
        text = str(line.get("text") or "")
        text = text.replace("旧爱", "前男友")
        # 关系纠正：前男友是妻子的前任，不是丈夫的前妻；同时清掉模型带出的真实姓名
        text = text.replace("我是他前妻", "我是她前男友")
        if "假离婚" in text or "前男友" in text:
            text = text.replace("他前妻", "她前男友")
        text = text.replace("杜明安", "前男友").replace("程远", "丈夫")
        if first_mention and "前男友" in text and "妻子的前男友" not in text:
            position = text.find("前男友")
            if "妻子" in text[:position]:
                # 同句已经出现「妻子」，再写「她的前男友」会变成“把受伤的她的前男友”这种病句
                first_mention = False
            else:
                text = text[:position] + "妻子的前男友" + text[position + len("前男友"):]
                first_mention = False
        elif "前男友" in text:
            first_mention = False
        clarified.append({**line, "text": text})
    return clarified


def fact_check_lines(lines: list[dict], facts: str, config: dict, model: str) -> list[dict]:
    """按人物事实清单校正文案里主语/关系写错的句子，其它句子保持原样。"""
    if not facts.strip() or not lines:
        return lines
    numbered = "\n".join(f"{index + 1}. {line.get('text') or ''}" for index, line in enumerate(lines))
    prompt = f"""下面是一部短剧的解说文案，以及必须遵守的人物关系与事实清单。
请逐条检查：只修改与事实不符、把动作主语写错（例如把丈夫做的事写成妻子）、或人物关系写错的句子。
没有问题的句子必须原样保留；不要润色、不要改长度风格、不要合并或拆分句子。

人物关系与事实清单：
{facts.strip()[:1500]}

文案（共 {len(lines)} 条）：
{numbered}

只输出 JSON：{{"lines": ["第1条", "第2条", ...]}}，条数必须正好 {len(lines)} 条。
"""
    try:
        response = gateway_chat(
            [{"role": "user", "content": prompt}],
            model,
            max_tokens=max(1600, len(lines) * 60),
            temperature=0.1,
            reasoning_effort="none",
        )
        data = extract_json(str(response.get("content") or ""))
        corrected = data.get("lines") if isinstance(data, dict) else None
        if not isinstance(corrected, list) or len(corrected) != len(lines):
            return lines
        result = []
        for original, text in zip(lines, corrected):
            cleaned = str(text or "").strip()
            result.append({**original, "text": cleaned or str(original.get("text") or "")})
        return result
    except Exception:  # noqa: BLE001
        return lines


def repair_overloaded_lines(
    lines: list[dict],
    config: dict,
    model: str,
    *,
    cps: float = 5.15,
    hard_seconds: float = 5.0,
    char_limit: int = 33,
    max_issues: int = 10,
) -> tuple[list[dict], int]:
    """定向修复：只把仍然不合格的句子喂回模型重写，命中行替换，其余不动。

    判定口径（与 NarratoAI 的「字数/5 = 所需秒数」一致）：
      · 超过 char_limit 字（硬上限的两倍左右）→ 过长
      · 字数 / 语速 > hard_seconds → 一句话撑不满自己的画面
      · 与上一句前 4 字相同 → 连续同主语开场
    """
    if not lines or not config.get("repairOverloaded", True):
        return lines, 0
    issues: list[tuple[int, str, str]] = []
    prev_head = ""
    for index, line in enumerate(lines):
        text = str(line.get("text") or "").strip()
        if not text:
            continue
        chars = len(re.sub(r"\s+", "", text))
        seconds = chars / max(1.0, cps)
        head = text[:4]
        reason = ""
        if chars > char_limit:
            reason = f"{chars} 字，超过单句上限 {char_limit} 字"
        elif seconds > hard_seconds:
            reason = f"需要 {seconds:.1f} 秒，单句最多承载 {hard_seconds:.0f} 秒"
        elif prev_head and head == prev_head:
            reason = "和上一句用同一个主语开头"
        if reason:
            issues.append((index, text, reason))
        prev_head = head
    if not issues:
        return lines, 0

    picked = issues[:max_issues]
    rows = []
    for index, text, reason in picked:
        before = str(lines[index - 1].get("text") or "") if index > 0 else "（开头）"
        rows.append(
            f"- 第 {index + 1} 句｜问题：{reason}\n"
            f"  上文：{before}\n"
            f"  原句：{text}"
        )
    prompt = (
        "下面是一部短剧解说文案里需要返工的句子。只重写这几句，其它句子不要管。\n"
        f"要求：① 保持原意和它在段落里的作用（钩子/转折/爽点/收尾）；② **每句不超过 20 字**"
        f"（超过 {char_limit} 字一律算不合格，宁可再拆一句也不要写长）；③ 更口语，用动作推进；"
        "④ 不要出现编号、引号、括号说明、★ 标记；⑤ 不要引入原文没有的新事实。\n\n"
        + "\n".join(rows)
        + "\n\n只输出 JSON：{\"lines\": [{\"index\": 原句编号, \"text\": \"改写后的句子\"}]}"
    )
    try:
        response = gateway_chat(
            [{"role": "user", "content": prompt}],
            model,
            max_tokens=max(600, len(picked) * 120),
            temperature=0.6,
            reasoning_effort="none",
        )
        data = extract_json(str(response.get("content") or ""))
    except Exception:  # noqa: BLE001
        return lines, 0

    items = data.get("lines") if isinstance(data, dict) else None
    if not isinstance(items, list):
        return lines, 0
    result = [dict(line) for line in lines]
    changed = 0
    parsed: list[tuple[int, str]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        try:
            position = int(item.get("index")) - 1
        except (TypeError, ValueError):
            continue
        if not (0 <= position < len(result)):
            continue
        text = re.sub(r"^[★*\-\d.、()（）\s]+", "", str(item.get("text") or "")).strip()
        text = text.strip("“”\"'")
        if not text or len(text) < 4:
            continue
        old = str(result[position].get("text") or "")
        if len(text) > max(char_limit * 3, len(old)):  # 明显跑偏的改写直接丢
            continue
        parsed.append((position, text))

    # 倒序替换：一行可能被拆成多行，倒序处理才不会打乱还没处理的索引
    for position, text in sorted(parsed, key=lambda pair: pair[0], reverse=True):
        pieces = split_replacement_text(text, limit=20)
        if not pieces:
            continue
        if pieces == [str(result[position].get("text") or "")]:
            continue
        result[position:position + 1] = [{**result[position], "text": piece} for piece in pieces]
        changed += 1
    return result, changed


def split_replacement_text(text: str, limit: int = 20) -> list[str]:
    """把模型给的改写句按句末/逗号切成 ≤limit 的行；切不开就原样返回一行。"""
    body = str(text or "").strip()
    if not body:
        return []
    raw = [part for part in re.split(r"(?<=[。！？!?…；;])|(?<=[，,])", body) if part and part.strip()]
    pieces: list[str] = []
    buffer = ""
    for part in raw:
        buffer += part
        core = re.sub(r"\s+", "", buffer)
        if len(core) >= limit - 4 or part.endswith(("。", "！", "？", "!", "?", "…")):
            cleaned = buffer.strip().rstrip("，,；;、 ")
            if cleaned:
                pieces.append(cleaned)
            buffer = ""
    if buffer.strip().rstrip("，,；;、 "):
        pieces.append(buffer.strip().rstrip("，,；;、 "))
    # 仍然超长的再硬拆一次
    final: list[str] = []
    for piece in pieces:
        if len(piece) <= limit + 8:
            final.append(piece)
            continue
        rest = piece
        while len(rest) > limit:
            window = rest[:limit + 1]
            cut = -1
            for index in range(len(window) - 1, 5, -1):
                if window[index - 1] in "，,；;、":
                    cut = index
                    break
            if cut < 5:
                cut = limit
            final.append(rest[:cut].rstrip("，,；;、 "))
            rest = rest[cut:].lstrip("，,；;、 ")
        if rest:
            final.append(rest)
    return [piece for piece in final if piece]


def analyze_characters(config: dict, transcript_text: str, model: str) -> list[dict]:
    """从转写 + 用户填写的视频背景里提取角色表（姓名/性别/身份/关系/别名）。"""
    corpus = (transcript_text or "").strip()
    if not corpus:
        return []
    background = str(config.get("videoBackground") or "").strip()
    prompt = f"""你是短剧角色分析。根据素材台词与用户提供的背景，输出角色表 JSON。

要求：
1. 只列台词里真实出现的人，用最常用的姓名；别名放 aliases。
2. 性别只能填「男」或「女」，必须根据称谓/关系判断，不能猜反。
3. role 写身份（如：恒远集团总裁、妻子、前男友），relation 写关系（如：许清宁的丈夫）。
4. 用户提供的背景优先级最高，冲突时以用户为准。
5. **称谓不是人名**：「郑阿姨」「王叔」「许总」「妈」这类是称呼。谁有真名就用真名当 name，称谓放进 aliases；
   全剧只用称谓、始终没出现真名的人，才可以拿称谓当 name，并在 relation 写清「谁这样叫他」。
6. **打招呼不等于身份**：台词里出现「郑阿姨中秋快乐」是来客在向东道主问好，
   打招呼的人（来客）不是郑阿姨；不要把「被称呼的人」错认成「说话的人」。
7. 门口/门外出现的人，先按台词判断「他是谁来做什么」（例如：女儿的男朋友第一次上门）再定 role。
8. 只输出 JSON：{{"characters":[{{"name":"", "gender":"男|女", "role":"", "relation":"", "aliases":[""]}}]}}

用户提供的背景：
{background or '（无）'}

素材台词：
{corpus[:12000]}
"""
    try:
        response = gateway_chat(
            [{"role": "user", "content": prompt}],
            model,
            max_tokens=1200,
            temperature=0.1,
            reasoning_effort="none",
        )
    except Exception:  # noqa: BLE001
        return []
    data = extract_json(str(response.get("content") or ""))
    items = data.get("characters") if isinstance(data, dict) else None
    if not isinstance(items, list):
        return []
    # 用户背景里写了「方承远（男…」这类规范姓名时，以它为准（修正 ASR 的方程远/方成元等变体）
    canonical = re.findall(r"([\u4e00-\u9fa5]{2,4})[（(]\s*(男|女)", background)
    canonical_names = {name for name, _ in canonical}
    characters = []
    for item in items:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        if not name:
            continue
        aliases = [str(alias).strip() for alias in (item.get("aliases") or []) if str(alias).strip()]
        if canonical_names and name not in canonical_names:
            import difflib
            best = max(
                canonical_names,
                key=lambda candidate: difflib.SequenceMatcher(None, candidate, name).ratio(),
            )
            if difflib.SequenceMatcher(None, best, name).ratio() >= 0.6:
                aliases.append(name)
                name = best
        gender = str(item.get("gender") or "").strip()
        characters.append({
            "name": name,
            "gender": gender if gender in ("男", "女") else "",
            "role": str(item.get("role") or "").strip(),
            "relation": str(item.get("relation") or "").strip(),
            "aliases": aliases,
        })
    return characters[:6]


def character_prompt_block(characters: list[dict]) -> str:
    if not characters:
        return ""
    rows = []
    for item in characters:
        parts = [item["name"]]
        if item.get("gender"):
            parts.append(item["gender"])
        if item.get("role"):
            parts.append(item["role"])
        if item.get("relation"):
            parts.append(item["relation"])
        if item.get("aliases"):
            parts.append("别名：" + "/".join(item["aliases"]))
        rows.append("；".join(parts))
    return (
        "【角色表（必须遵守）】\n"
        + "\n".join(f"- {row}" for row in rows)
        + "\n称呼优先级：人名 > 角色 > 他/她。每个角色第一次出现写「角色+人名」（丈夫方承远、妻子许清宁、前男友杜鸣安），"
        "之后优先用人名，需要点明关系时才用角色词，「他/她」只用于同一句内避免重复。"
        "禁止使用「男主/女主/男配/女配/男二/女二/反派/配角」这类剧本术语。"
        "台词里的「你/我」要先换算成角色再判断：说「你让我等两个小时」的人是等待方，不是被说的人。"
        "动作必须和关系自洽（妻子的前男友不会被丈夫接回自己家）。"
    )


def build_role_tags(characters: list[dict], timeline_cues: list[dict], width: int, height: int) -> list[dict]:
    """每个角色第一次出现在字幕里的时间点，生成左上角角色名牌（依次出现，不叠在一起）。"""
    tags = []
    for character in characters:
        name = character.get("name") or ""
        keys = [name] + list(character.get("aliases") or [])
        role_text = str(character.get("role") or "") + str(character.get("relation") or "")
        for keyword in ("丈夫", "妻子", "前男友", "前妻", "助理", "董事长", "总裁"):
            if keyword in role_text:
                keys.append(keyword)
        hit = None
        for cue in timeline_cues:
            text = str(cue.get("text") or "")
            if any(key and key in text for key in keys):
                hit = cue
                break
        if not hit:
            continue
        title = character.get("role") or character.get("relation") or ""
        tags.append({
            "name": name,
            "title": title,
            "start": float(hit.get("start") or 0) + 0.2,
            "duration": 2.4,
            "x": 60,
            "y": 240,
        })
    tags.sort(key=lambda tag: tag["start"])
    last_end = 0.0
    for tag in tags:
        tag["start"] = max(tag["start"], last_end + 0.2)
        last_end = tag["start"] + tag["duration"]
    return tags[:3]


def apply_character_names(
    lines: list[dict],
    characters: list[dict],
    keep_identity: int = 0,
) -> list[dict]:
    """把身份词换成姓名，并保证「每个角色第一次出现 = 角色+人名」。

    用户口径：称呼占比 **人名 > 角色 > 他/她**；但每个角色**首次出现**必须写成
    「丈夫方承远 / 妻子许清宁 / 前男友杜鸣安」，让观众一次认清关系。
    `keep_identity>0` 时前 N 句只留身份（个别项目需要纯关系开场）。
    """
    if not characters:
        return lines
    male = next((c for c in characters if c.get("gender") == "男"
                 and any(key in (c.get("role") or "") + (c.get("relation") or "") for key in ("丈夫", "总裁", "董事长"))), None)
    female = next((c for c in characters if c.get("gender") == "女"
                   and "妻子" in (c.get("role") or "") + (c.get("relation") or "")), None)
    ex = next((c for c in characters if "前男友" in (c.get("role") or "") + (c.get("relation") or "")), None)
    mapping = []
    if male:
        mapping += [("丈夫", male["name"]), ("男人", male["name"])]
    if female:
        mapping += [("妻子", female["name"])]
    ex_name = ex["name"] if ex else ""
    if ex_name:
        mapping.append(("前男友", ex_name))
    if not mapping:
        return lines
    role_of_name: dict[str, str] = {}
    for keyword, name in mapping:
        role_of_name.setdefault(name, keyword)
    introduced: set[str] = set()
    # 幂等：已经出现过「角色+人名」的人，不再重复补前缀（两次命名替换叠加会产出「前男友前男友」）
    for line in lines:
        text = str(line.get("text") or "")
        for keyword, name in mapping:
            if f"{keyword}{name}" in text:
                introduced.add(name)
    result = []
    for index, line in enumerate(lines):
        text = str(line.get("text") or "")
        if index < max(0, int(keep_identity)):
            # 纯关系开场：把姓名换回身份词
            for keyword, name in mapping:
                text = text.replace(str(name), keyword)
            result.append({**line, "text": text})
            continue
        for keyword, name in mapping:
            if keyword not in text:
                continue
            if keyword == "前男友":
                # 「我前男友」是台词原话，保留不动
                pattern = re.compile(r"(?<!我)前男友")
                if not pattern.search(text):
                    continue
                if name not in introduced:
                    text = pattern.sub(f"前男友{name}", text)
                    introduced.add(name)
                else:
                    text = pattern.sub(name, text)
                continue
            if name not in introduced:
                text = text.replace(keyword, f"{keyword}{name}")
                introduced.add(name)
            else:
                text = text.replace(keyword, name)
        for name, role in role_of_name.items():
            if name in text and name not in introduced:
                text = text.replace(name, f"{role}{name}", 1)
                introduced.add(name)
        result.append({**line, "text": text})
    return result


# ── 称呼与动作逻辑：成片里不许出现剧本术语，动作必须和关系自洽（2026-11-07） ──
ROLE_TERM_ALIASES: dict[str, tuple[str, str]] = {
    "男主": ("lead_male", "丈夫"),
    "男一": ("lead_male", "丈夫"),
    "男一号": ("lead_male", "丈夫"),
    "女主": ("lead_female", "妻子"),
    "女一": ("lead_female", "妻子"),
    "女一号": ("lead_female", "妻子"),
    "男配": ("support_male", "那个人"),
    "男二": ("support_male", "那个人"),
    "女配": ("support_female", "那个人"),
    "女二": ("support_female", "那个人"),
    "反派": ("other", "那个人"),
    "配角": ("other", "那个人"),
}


def role_term_mapping(characters: list[dict] | None = None) -> dict[str, str]:
    """把「男配/女主」这类剧本术语映射成成片可用的身份称呼。

    用户实测：正片里出现「男配承认知道」，观众根本不知道男配是谁。
    这里按角色表把术语落回身份（丈夫/妻子/前男友），没有角色表就落回「那个人」。
    """
    chars = [item for item in (characters or []) if isinstance(item, dict)]

    def pick(predicate, fallback: str) -> str:
        for item in chars:
            text = f"{item.get('role') or ''}{item.get('relation') or ''}"
            if predicate(text, item):
                for keyword in ("丈夫", "妻子", "前男友", "前女友", "老公", "老婆", "助理", "秘书",
                                "总裁", "董事长", "哥哥", "弟弟", "姐姐", "妹妹"):
                    if keyword in text:
                        return keyword
                label = str(item.get("role") or item.get("relation") or "").strip()
                return label[:6] or fallback
        return fallback

    lead_male = pick(lambda t, c: c.get("gender") == "男"
                     and any(k in t for k in ("丈夫", "老公", "总裁", "董事长")), "丈夫")
    lead_female = pick(lambda t, c: c.get("gender") == "女"
                       and any(k in t for k in ("妻子", "老婆", "太太")), "妻子")
    support_male = pick(lambda t, c: c.get("gender") == "男"
                        and any(k in t for k in ("前男友", "弟弟", "哥哥")), "那个人")
    support_female = pick(lambda t, c: c.get("gender") == "女"
                          and any(k in t for k in ("前女友", "妹妹", "姐姐")), "那个人")
    resolved = {
        "lead_male": lead_male,
        "lead_female": lead_female,
        "support_male": support_male,
        "support_female": support_female,
        "other": "那个人",
    }
    return {term: resolved[bucket] for term, (bucket, _) in ROLE_TERM_ALIASES.items()}


def sanitize_role_terms(lines: list[dict], characters: list[dict] | None = None) -> tuple[list[dict], int]:
    """把文案里的剧本术语换成身份称呼，返回 (新文案, 替换处数)。"""
    mapping = role_term_mapping(characters)
    count = 0
    result = []
    for line in lines:
        text = str(line.get("text") or "")
        for term, label in mapping.items():
            if term in text:
                count += text.count(term)
                text = text.replace(term, label)
        result.append({**line, "text": text})
    return result, count


def _actor_patterns(characters: list[dict] | None) -> tuple[re.Pattern, re.Pattern]:
    """按角色表拼「谁 + 把/接 + 前男友」的正则，名字和身份都要能匹配。"""
    subjects = ["丈夫", "男人", "老公"]
    targets = ["前男友", "旧爱", "旧情人"]
    for item in characters or []:
        text = f"{item.get('role') or ''}{item.get('relation') or ''}"
        name = str(item.get("name") or "").strip()
        if not name:
            continue
        if any(k in text for k in ("丈夫", "老公", "总裁", "董事长")):
            subjects.append(name)
        if "前男友" in text:
            targets.append(name)
    subj = "|".join(sorted({s for s in subjects if s}, key=len, reverse=True))
    targ = "|".join(sorted({t for t in targets if t}, key=len, reverse=True))
    pat_ba = re.compile(rf"({subj})([^。！？]{{0,6}}?)(?:把|将)([^。！？]{{0,10}}?)({targ})")
    pat_verb = re.compile(rf"({subj})([^。！？]{{0,10}}?)(?:带|接|领|收留|留)([^。！？]{{0,6}}?)({targ})")
    return pat_ba, pat_verb


def fix_actor_consistency(
    lines: list[dict],
    characters: list[dict] | None = None,
    enabled: bool = True,
) -> tuple[list[dict], int]:
    """把做错主体的动作改回来。

    实测错误：「丈夫把杜鸣安带回了家」——妻子的前男友不可能被丈夫接回自己家，
    观众一眼看出不成立。凡是「丈夫/男人（含男主姓名）+ 把/接/带 + 前男友（含姓名）」的句子，主体改为妻子。
    """
    if not enabled:
        return lines, 0
    wife = "妻子"
    for item in characters or []:
        text = f"{item.get('role') or ''}{item.get('relation') or ''}"
        if item.get("gender") == "女" and any(k in text for k in ("妻子", "老婆", "太太")):
            wife = "妻子"
            break
    pat_ba, pat_verb = _actor_patterns(characters)
    count = 0
    result = []
    for line in lines:
        text = str(line.get("text") or "")
        if not text:
            result.append({**line, "text": text})
            continue
        changed = 0

        def swap(match: re.Match) -> str:
            nonlocal changed
            changed += 1
            return wife + match.group(0)[len(match.group(1)):]

        new_text = pat_ba.sub(swap, text)
        new_text = pat_verb.sub(swap, new_text)
        if changed:
            count += changed
        result.append({**line, "text": new_text})
    return result, count


def audit_asset_lines(lines: list[dict], card: dict | None) -> tuple[list[dict], int]:
    """按剧情卡的财产方向核对「谁净身出户」，写反了就换主体。"""
    if not card:
        return lines, 0
    directions = [str(event.get("direction")) for event in card.get("events") or []
                  if event.get("assets") and str(event.get("direction")) in ("归男方", "归女方")]
    if not directions:
        return lines, 0
    owner = max(set(directions), key=directions.count)
    wrong, right = ("丈夫", "妻子") if owner == "归男方" else ("妻子", "丈夫")
    count = 0
    result = []
    for line in lines:
        text = str(line.get("text") or "")
        if "净身出户" in text and wrong in text:
            count += text.count(wrong)
            text = text.replace(wrong, right)
        result.append({**line, "text": text})
    return result, count


def apply_key_facts(
    lines: list[dict],
    card: dict | None,
    characters: list[dict] | None = None,
) -> tuple[list[dict], int]:
    """用剧情卡的硬事实改写写反的句子（谁等 / 谁道歉 / 谁把谁带回家 / 财产归谁）。

    实测：结婚纪念日明明是丈夫在餐厅等了两小时，解说写成「妻子等了两个小时」——
    台词「你让我在餐厅等两个小时」里的「你」是妻子、「我」才是等待的人。
    卡上的 key_facts 已经换算成角色，这里只做主语替换，不再让模型自由发挥。
    """
    facts = [fact for fact in (card or {}).get("key_facts") or [] if fact.get("status") == "确定"]
    if not facts:
        return lines, 0
    heads: list[str] = []
    for item in characters or []:
        name = str(item.get("name") or "").strip()
        text = f"{item.get('role') or ''}{item.get('relation') or ''}"
        role = next((word for word in ("丈夫", "妻子", "前男友", "前女友", "男人", "女人")
                     if word in text), "")
        if role and name:
            heads.append(role + name)
        if name:
            heads.append(name)
    heads += ["丈夫", "妻子", "前男友", "女人", "男人", "他", "她"]
    heads = sorted({head for head in heads if head}, key=len, reverse=True)
    triggers = {
        "waiter": ("餐厅", "等"),
        "apology": ("道歉",),
        "asset": ("房", "车", "存款", "净身出户", "协议"),
    }
    count = 0
    result = []
    for line in lines:
        text = str(line.get("text") or "")
        for fact in facts:
            words = triggers.get(str(fact.get("kind")), ())
            if words and not any(word in text for word in words):
                continue
            if fact["kind"] == "waiter" and not (("餐厅" in text) or ("等" in text and "小时" in text)):
                continue
            answer = str(fact.get("answer") or "").strip()
            if not answer:
                continue
            if any(text.startswith(form) for form in _fact_answer_forms(answer)):
                continue
            for head in heads:
                if text.startswith(head):
                    text = answer + text[len(head):]
                    if fact["kind"] == "waiter":
                        # 主语换过之后，「等了他/她」里的性别代词已经不可信，统一写「对方」
                        text = text.replace("等了他", "等了对方").replace("等了她", "等了对方")
                    count += 1
                    break
        result.append({**line, "text": text})
    return result, count


_DOUBLE_TOKEN = re.compile(r"([\u4e00-\u9fa5]{2,6})\1")


def dedupe_repeats(lines: list[dict]) -> tuple[list[dict], int]:
    """清掉角色词/姓名的重复字块（实测：「前男友前男友带回了家」「妻子许清宁许清宁」）。

    两次命名替换叠加时会产出这种重复，成片里一眼就是 bug，所以最后统一压一遍。
    """
    count = 0
    result = []
    for line in lines:
        text = str(line.get("text") or "")
        for _ in range(3):
            new_text = _DOUBLE_TOKEN.sub(r"\1", text)
            if new_text == text:
                break
            count += 1
            text = new_text
        result.append({**line, "text": text})
    return result, count


FACT_KIND_HINTS = {
    "餐厅": "waiter", "等": "waiter",
    "道歉": "apology",
    "房": "asset", "存款": "asset", "净身": "asset", "协议": "asset", "车": "asset",
}


def parse_fact_overrides(text: str) -> list[dict]:
    """用户写的剧情硬事实 → key_facts。每行一条，用 `=` 或 `：` 分隔问题与答案。

    例：`餐厅等两小时=丈夫方承远`、`房车存款归=方承远`
    用户设定优先级最高：模型识别错了也按这条改。
    """
    facts: list[dict] = []
    for raw in str(text or "").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        for sep in ("=", "：", ":"):
            if sep in line:
                question, answer = line.split(sep, 1)
                break
        else:
            continue
        question, answer = question.strip(), answer.strip()
        if not question or not answer:
            continue
        kind = next((kind for word, kind in FACT_KIND_HINTS.items() if word in question), "other")
        facts.append({
            "kind": kind,
            "question": question,
            "answer": answer,
            "evidence": "用户设定",
            "status": "确定",
        })
    return facts


def merge_fact_overrides(card: dict | None, overrides: list[dict]) -> dict:
    """把用户设定并进剧情卡：同一条问题以用户为准。"""
    card = dict(card or {})
    if not overrides:
        return card
    existing = [fact for fact in card.get("key_facts") or []
                if fact.get("question") not in {item["question"] for item in overrides}]
    card["key_facts"] = overrides + existing
    return card


def _fact_answer_forms(answer: str) -> list[str]:
    """答案可能是「丈夫」也可能是「丈夫方承远」，拆成可替换的几种写法。"""
    answer = str(answer or "").strip()
    forms = [answer] if answer else []
    for word in ("丈夫", "妻子", "前男友", "前女友"):
        if answer.startswith(word) and len(answer) > len(word):
            forms.append(word)
        elif answer.endswith(word) and len(answer) > len(word):
            forms.append(word)
    return forms


def fix_pronoun_duplication(
    lines: list[dict],
    characters: list[dict] | None = None,
) -> tuple[list[dict], int]:
    """清掉「许清宁她把杜鸣安他带回了家」这种「名字 + 他/她」叠用。

    来源：模型先写「她把…」/「他当场…」，命名替换又把主语换成姓名，代词没删。
    只处理「姓名/角色 + 她/他 + 谓语」和「她她/他他」，句中的「我问他」这类不动。
    """
    names: list[str] = []
    for item in characters or []:
        name = str(item.get("name") or "").strip()
        if name:
            names.append(name)
        role = role_of_character(item)
        if role:
            names.append(role)
    names += ["丈夫", "妻子", "前男友", "前女友", "男人", "女人"]
    names = sorted({name for name in names if len(name) >= 2}, key=len, reverse=True)
    count = 0
    clause_sep = re.compile(r"([。！？，、；：])")
    result = []
    for line in lines:
        text = str(line.get("text") or "")
        for name in names:
            pattern = re.compile(
                re.escape(name) + r"(她|他)(?=[\u4e00-\u9fa5，。！？、；：]|$)")
            new_text, hits = pattern.subn(name, text)
            if hits:
                count += hits
                text = new_text
        # 名字被截断/同音（方承远 → 程远）时名单匹配不到，按「分句开头 2–3 个汉字 + 他/她」兜底。
        # 前缀里不许再带代词（挡掉「他问她」「我们知道他」这类），避免把宾语删掉。
        parts = clause_sep.split(text)
        for index, part in enumerate(parts):
            if not part or clause_sep.fullmatch(part):
                continue
            match = re.match(r"^([\u4e00-\u9fa5]{2,3})(她|他)(?!们)([\u4e00-\u9fa5]{2,})", part)
            if not match:
                continue
            prefix = match.group(1)
            if re.search(r"[他她我你]", prefix) or prefix.endswith(("们", "的", "了", "着")):
                continue
            count += 1
            parts[index] = prefix + match.group(3)
        text = "".join(parts)
        new_text, hits = re.subn(r"(她|他)\1", r"\1", text)
        if hits:
            count += hits
            text = new_text
        result.append({**line, "text": text})
    return result, count


def thin_repeated_subjects(
    lines: list[dict],
    characters: list[dict] | None = None,
) -> tuple[list[dict], int]:
    """把「满仓说，满仓说」这类堆叠主语删掉，改成中文流水句的零主语承接。

    用户实测：解说里每句都顶着同一个名字，听着别扭。规则：
      · 相邻两句同一个主语 → 第二句删主语（「满仓说，这店不租了」→「这店不租了」）；
      · 句首「名字/角色 + 说/道 + 逗号冒号」→ 删掉说话标签，台词直接留；
      · 只删句首，句中主语不动（删句中会改变谁对谁做）。
    """
    tokens: list[str] = []
    for item in characters or []:
        name = str(item.get("name") or "").strip()
        text = f"{item.get('role') or ''}{item.get('relation') or ''}"
        role = next((word for word in ("丈夫", "妻子", "前男友", "前女友", "男人", "女人")
                     if word in text), "")
        if role:
            tokens.append(role)
        if name:
            tokens.append(name)
            if role:
                tokens.append(role + name)
    tokens += ["丈夫", "妻子", "前男友", "女人", "男人"]
    tokens = sorted({token for token in tokens if token}, key=len, reverse=True)
    if not tokens:
        return lines, 0
    pattern = re.compile(r"^(" + "|".join(re.escape(token) for token in tokens) + r")(说|道)?[，,：:]?\s*")
    count = 0
    previous_subject = ""
    result = []
    for line in lines:
        text = str(line.get("text") or "")
        match = pattern.match(text)
        if not match:
            result.append({**line, "text": text})
            previous_subject = ""
            continue
        subject = match.group(1)
        rest = text[match.end():].strip()
        # 只在该句有实际内容、且不是「他/她」单独指代时才删
        if len(rest) >= 4 and not rest.startswith(("的", "了", "是")):
            if match.group(2) or subject == previous_subject:
                text = rest
                count += 1
        previous_subject = subject
        result.append({**line, "text": text})
    return result, count


def subject_density(lines: list[dict], characters: list[dict] | None = None) -> tuple[int, int]:
    """统计「句首带主语」的句子数 / 总句数，用于进度提示。"""
    tokens = [str(item.get("name") or "").strip() for item in characters or [] if item.get("name")]
    tokens += ["丈夫", "妻子", "前男友", "男人", "女人", "他", "她"]
    tokens = [token for token in tokens if token]
    heads = 0
    total = 0
    for line in lines:
        text = str(line.get("text") or "").strip()
        if not text:
            continue
        total += 1
        if any(text.startswith(token) for token in tokens):
            heads += 1
    return heads, total


ROLE_KEYWORDS = (
    "丈夫", "妻子", "前男友", "前女友", "前夫", "前妻",
    "房东", "老板", "总裁", "董事长", "助理", "秘书",
    "师傅", "师父", "徒弟", "客户", "主家", "邻居",
    "母亲", "妈妈", "父亲", "爸爸", "婆婆", "岳母",
    "哥哥", "弟弟", "姐姐", "妹妹", "儿子", "女儿",
)


def role_of_character(item: dict) -> str:
    """角色表里取一个成片可用的身份词（丈夫/妻子/徒弟/客户…）。

    优先看 relation 的末尾：`张师傅的徒弟` → 徒弟、`李满仓的师父` → 师父。
    直接按关键词扫描会把「张师傅的徒弟」判成「师傅」（先命中前缀），把两个人写成同一个身份。
    """
    relation = str(item.get("relation") or "").strip()
    tail = relation.split("的")[-1].strip() if relation else ""
    if tail in ROLE_KEYWORDS:
        return tail
    for keyword in ROLE_KEYWORDS:
        if keyword in tail:
            return keyword
    text = f"{item.get('role') or ''}{relation}"
    for keyword in ROLE_KEYWORDS:
        if keyword in text:
            return keyword
    role = str(item.get("role") or "").strip()
    return role[:6] if role else ""


GENERIC_ROLE_ALIASES = {
    "师父", "师傅", "老公", "老婆", "丈夫", "妻子", "男人", "女人",
    "他", "她", "妈", "爸", "叔", "姨", "哥", "姐", "老板", "房东",
}


def name_to_role_map(characters: list[dict] | None) -> dict[str, str]:
    """姓名 + 别名 → 身份词。

    别名必须进表，否则「满仓」这种简称替换不掉；但「师父/师傅/老公」这类通用称呼
    本身就可能被别人用来叫另一个人，做别名会误替换（实测：师父→师傅 把标题写乱）。
    """
    mapping: dict[str, str] = {}
    for item in characters or []:
        role = role_of_character(item)
        if not role:
            continue
        keys = [item.get("name")] + list(item.get("aliases") or [])
        for key in keys:
            name = str(key or "").strip()
            if len(name) < 2 or name in GENERIC_ROLE_ALIASES:
                continue
            mapping.setdefault(name, role)
    return mapping


def strip_names(text: str, mapping: dict[str, str]) -> str:
    """把人名换成身份词（标题不许出现人名，用「丈夫/妻子/前男友」）。"""
    out = str(text or "")
    for name in sorted(mapping, key=len, reverse=True):
        out = out.replace(name, mapping[name])
    # 替换后可能出现「徒弟徒弟」「丈夫丈夫」，压掉
    for _ in range(3):
        new_text = re.sub(r"([\u4e00-\u9fa5]{2,6})\1", r"\1", out)
        if new_text == out:
            break
        out = new_text
    return out


# ── 发布文案：标题 / 文案 / 细分话题 ──────────────────────────────────────────
# 发布页不是解说稿的摘要：标题和文案要短、有反差，话题按题材细分，避免清一色 #短剧。
_GENERIC_PUBLISH_TOPICS = {
    "短剧", "短剧解说", "短剧推荐", "好剧推荐", "百亿好剧好看计划",
    "dou来看好剧", "热门短剧", "下饭短剧", "解压短剧", "追剧", "剧情",
}
_PUBLISH_TOPIC_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("修仙", ("修仙", "仙尊", "仙门", "宗门", "掌门", "弟子", "灵根", "灵气", "筑基",
             "元婴", "渡劫", "飞升", "丹药", "法宝", "秘境", "三界", "神界", "神丹", "仙术", "修炼")),
    ("恐怖故事", ("恐怖", "惊悚", "灵异", "诡异", "凶宅", "怨灵", "厉鬼", "女鬼", "诅咒",
                "棺材", "冥婚", "阴森", "尸体", "鬼")),
    ("民间故事", ("民间故事", "民间", "传说", "老辈", "山神", "狐仙", "狐妖", "庙", "算命",
                "赶尸", "祖宗", "村落", "村口", "乡下", "老家")),
    ("婆媳关系", ("婆婆", "婆媳", "儿媳", "公婆", "婆家", "娘家", "亲家")),
    ("重生逆袭", ("重生", "上一世", "复活", "逆袭", "打脸", "翻盘", "复仇", "废物", "退婚")),
    ("穿越年代", ("穿越", "七零", "八零", "九零", "知青", "生产队", "供销社", "大院", "年代")),
    ("古装权谋", ("皇帝", "皇后", "王爷", "世子", "公主", "太子", "圣旨", "朝堂", "侯门", "宅斗", "宫斗")),
    ("豪门恩怨", ("豪门", "总裁", "集团", "继承人", "千金", "赘婿", "离婚", "前夫", "前妻", "家产")),
    ("甜宠撩婚", ("甜宠", "闪婚", "先婚后爱", "宠妻", "契约", "暗恋", "告白")),
    ("悬疑探案", ("悬疑", "探案", "凶手", "案件", "失踪", "线索", "证据", "秘密")),
    ("战神归来", ("战神", "兵王", "龙王", "殿主", "统帅", "退役", "隐藏身份")),
    ("神医鉴宝", ("神医", "医术", "针灸", "鉴宝", "古董", "赌石")),
    ("乡村创业", ("养猪", "养蚕", "种地", "创业", "发家", "致富", "养殖", "摆摊", "做生意")),
    ("末世求生", ("末世", "丧尸", "求生", "避难所", "物资", "末日", "囤货")),
)
_GENRE_CONFIG_TOPICS = {
    "period": "年代情感", "ancient": "古装权谋", "family": "家庭伦理",
    "urban": "都市情感", "scifi": "奇幻脑洞", "rural": "乡村创业",
}
_CATEGORY_TOPIC_MAP = {
    "家庭伦理": "家庭伦理", "家长里短": "家庭伦理", "乡村": "乡村创业", "群像": "群像",
    "都市": "都市情感", "古装": "古装权谋", "甜宠": "甜宠撩婚", "逆袭": "重生逆袭",
    "复仇": "重生逆袭", "虐恋": "虐恋情感", "悬疑": "悬疑探案", "穿越": "穿越年代",
    "重生": "重生逆袭", "战神": "战神归来", "玄幻": "修仙", "修仙": "修仙", "仙侠": "修仙",
    "言情": "都市情感", "霸总": "豪门恩怨", "神医": "神医鉴宝", "萌宝": "萌宝日常",
    "年代": "年代情感", "职场": "职场逆袭", "婆媳": "婆媳关系", "鬼怪": "恐怖故事",
    "恐怖": "恐怖故事", "惊悚": "恐怖故事", "灵异": "恐怖故事", "民间故事": "民间故事",
    "智斗婆婆": "智斗婆婆", "婆媳关系": "婆媳关系", "漫剧": "", "短剧": "", "剧情": "",
}


def _clean_publish_topic(raw: str) -> str:
    topic = str(raw or "").strip().lstrip("#＃").strip()
    topic = re.sub(r"[\s，。！？、,.!?@#＃:：;；\"“”'‘’《》【】\[\]()（）]+", "", topic)
    if not (2 <= len(topic) <= 8):
        return ""
    if topic in _GENERIC_PUBLISH_TOPICS:
        return ""
    if re.search(r"红果|番茄|百亿|打开|搜索|下载|免费|全集|链接|评论|主页|私信", topic):
        return ""
    return topic


def detect_publish_genre_topics(project: dict, script: dict, config: dict) -> list[str]:
    """按题材/人物关系/剧情关键词提取细分话题（模型不可用时的兜底，也给模型做类型参考）。"""
    config = config or {}
    raw_cats: list[str] = []
    val = config.get("categories")
    if isinstance(val, list):
        raw_cats.extend(str(v or "") for v in val)
    elif val:
        raw_cats.extend(re.split(r"[|｜,，、/\s]+", str(val)))
    fanqie = config.get("fanqieMeta") if isinstance(config.get("fanqieMeta"), dict) else {}
    if isinstance(fanqie.get("categories"), list):
        raw_cats.extend(str(v or "") for v in fanqie.get("categories") or [])
    if fanqie.get("category"):
        raw_cats.extend(re.split(r"[|｜,，、·/\s]+", str(fanqie.get("category") or "")))
    text = " ".join(
        [str(project.get("name") or ""), str(script.get("title") or "")]
        + [str(line.get("text") or "") for line in script.get("lines") or []]
    )

    ranked: list[tuple[int, int, str]] = []
    order = 0
    genre_key = str(config.get("genre") or "").strip().lower()
    mapped = _GENRE_CONFIG_TOPICS.get(genre_key)
    if mapped:
        ranked.append((1000, order, mapped))
        order += 1
    for cat in raw_cats:
        clean = str(cat or "").strip()
        if not clean:
            continue
        tag = _CATEGORY_TOPIC_MAP.get(clean)
        if not tag:
            for key, value in _CATEGORY_TOPIC_MAP.items():
                if key and key in clean and value:
                    tag = value
                    break
        if tag:
            ranked.append((900, order, tag))
            order += 1
    for tag, words in _PUBLISH_TOPIC_RULES:
        hits = sum(text.count(word) for word in words)
        if hits:
            ranked.append((hits, order, tag))
            order += 1
    if sum(text.count(word) for word in ("婆婆", "婆媳", "儿媳", "公婆", "亲家")) >= 2 and re.search(
        r"斗|治|怼|反击|算盘|拿捏|立规矩|后悔|求饶|服软|撕破|翻脸", text
    ):
        ranked.append((800, order, "智斗婆婆"))

    topics: list[str] = []
    for _, _, tag in sorted(ranked, key=lambda item: (-item[0], item[1])):
        if tag and tag not in topics:
            topics.append(tag)
        if len(topics) >= 6:
            break
    return topics


def _trim_publish_text(text: str, limit: int) -> str:
    text = str(text or "").strip()
    if len(text) <= limit:
        return text
    body = text[:limit]
    for index in range(len(body) - 1, max(4, len(body) // 2) - 1, -1):
        if body[index] in "，。！？；,.!?;":
            return body[: index + 1].strip()
    return body.rstrip("，。、；,.!?！？ ")


def _generate_publish_copy_with_model(
    project: dict,
    script: dict,
    config: dict,
    mapping: dict[str, str],
    genre_hint: list[str],
) -> dict | None:
    """调用文案模型写短标题、短文案和细分话题；失败返回 None 走兜底。"""
    lines = [
        re.sub(r"[★☆]", "", str(line.get("text") or "")).strip()
        for line in script.get("lines") or []
    ]
    lines = [line for line in lines if line]
    excerpt = "\n".join(lines)[:2600]
    if not excerpt:
        return None
    chars = script.get("characters") or []
    cast_bits = []
    for item in chars[:10]:
        if not isinstance(item, dict):
            continue
        relation = str(item.get("relation") or "").strip()
        role = str(item.get("role") or "").strip()
        if relation or role:
            cast_bits.append(" / ".join(bit for bit in (role, relation) if bit))
    cast_text = "；".join(cast_bits)[:300] or "（未单独列出，按解说稿中的身份关系称呼）"
    genre_text = "、".join(genre_hint[:4]) if genre_hint else "未限定"
    prompt = f"""请给下面这部短剧解说的发布页写一组能吸引点击的短文案：
- 标题（title）：10–20 字，必须写出**反差**（被看不起/被欺压/离谱要求 → 反手/隐藏身份/局面反转），像爆款短剧标题那样有钩子；不要平铺剧情，不要照抄解说稿第一句，不写“第几集/本视频/这部剧”。
- 发布文案（description）：25–60 字，1–2 句，和标题不重复；只抓最强反差或悬念，口语、有冲突感，不要长篇复述剧情，不要流水账。
- 话题（topics）：4–6 个**细分短剧题材/人物关系话题**，每个 2–6 字，不带 #；例如 修仙、恐怖故事、民间故事、智斗婆婆、婆媳关系、重生逆袭、穿越年代、豪门恩怨、古装权谋、悬疑惊悚、乡村故事、战神归来、甜宠。禁止泛词（短剧、短剧推荐、好剧推荐、百亿好剧好看计划、dou来看好剧），禁止平台名和导流词。
- 标题和文案都不许出现真实人名，用身份/关系称呼（如 婆婆、儿媳、女主、丈夫、前夫、千金、总裁）；严格基于解说稿，不编造未出现的剧情或结局。

【解说稿】
{excerpt}

【人物关系线索】
{cast_text}

【题材参考】
{genre_text}

只输出 JSON，不要解释：{{"title":"...","description":"...","topics":["...","..."]}}"""
    try:
        response = gateway_chat(
            [
                {"role": "system", "content": "你是短剧短视频运营，擅长写强反差、短促抓人的发布标题和文案，只输出 JSON。"},
                {"role": "user", "content": prompt},
            ],
            model=_slot_model(config, "copy"),
            max_tokens=700,
            temperature=0.85,
            reasoning_effort="none",
        )
    except Exception:  # noqa: BLE001
        return None
    data = extract_json(response.get("content") or "")
    if not isinstance(data, dict):
        return None

    title = re.sub(r"\s+", "", str(data.get("title") or "")).strip("《》\"“”'‘’ ")
    title = strip_names(title, mapping) if mapping else title
    title = re.sub(r"[。！!]+$", "", title).strip()
    if not (8 <= len(title) <= 30):
        return None
    if len(title) > 24:
        title = _trim_publish_text(title, 24).rstrip("，。！？、；,.!?; ")

    description = str(data.get("description") or "").strip()
    description = strip_names(description, mapping) if mapping else description
    description = re.sub(r"[#＃]\S+", "", description)
    description = re.sub(r"@\S+", "", description)
    description = re.sub(r"\s+", "", description)
    if len(description) < 10:
        return None
    if len(description) > 68:
        description = _trim_publish_text(description, 68)
    if not description.endswith(("。", "！", "？", "!", "?", "…")):
        description += "。"

    topics: list[str] = []
    raw_topics = data.get("topics")
    if isinstance(raw_topics, str):
        raw_topics = re.split(r"[,，、\s#＃]+", raw_topics)
    if isinstance(raw_topics, list):
        for raw in raw_topics:
            topic = _clean_publish_topic(raw)
            if topic and topic not in topics:
                topics.append(topic)
            if len(topics) >= 5:
                break
    if not topics:
        return None
    return {
        "title": title,
        "description": description,
        "topics": topics,
        "source": "model",
    }


def build_publish(
    project: dict,
    script: dict,
    config: dict,
    *,
    use_model: bool = False,
) -> dict:
    """发布文案：主标题 + 描述 + 话题标签。

    用户口径：**主标题不许出现人名**，用身份词；发布标题/文案要短、有反差，
    不要拿整段解说稿当简介；话题除任务要求外要带短剧细分题材，不能清一色 #短剧。
    调用方传入 use_model=True 时用文案模型生成短标题/短文案/细分话题，失败自动回退。
    """
    config = config or {}
    characters = script.get("characters") or []
    mapping = name_to_role_map(characters)
    lines = [
        re.sub(r"[★☆]", "", str(line.get("text") or "")).strip()
        for line in script.get("lines") or []
    ]
    lines = [line for line in lines if line]
    sanitized = [strip_names(line, mapping) for line in lines]

    title = strip_names(str(script.get("title") or "").strip(), mapping)
    has_name = any(name in str(script.get("title") or "") for name in mapping)
    if not title or has_name or len(title) < 10:
        # 用前两句拼关系式标题：谁做了什么 + 谁怎么反应
        def clean(part: str) -> str:
            return str(part or "").rstrip("，。！？、；： ")

        bits = [clean(item) for item in sanitized[:2] if clean(item)]
        title = "，".join(bits)[:30].rstrip("，。")
    # 描述里同样不要人名
    body = sanitized[:]
    if title and body and (body[0] in title or title in body[0] or body[0][:8] in title):
        body = body[1:]
    description = "".join(body[:3])
    if len(description) < 40:
        description += "".join(body[3:6])
    description = description[:120].rstrip("，,。") + "。" if description else ""
    copy_source = "fallback"

    genre_topics = detect_publish_genre_topics(project, script, config)
    model_topics: list[str] = []
    if use_model:
        generated = _generate_publish_copy_with_model(project, script, config, mapping, genre_topics)
        if generated:
            title = generated["title"] or title
            description = generated["description"] or description
            model_topics = list(generated["topics"])
            copy_source = generated["source"]

    topic_names: list[str] = []
    for topic in model_topics + genre_topics:
        clean_topic = _clean_publish_topic(topic)
        if clean_topic and clean_topic not in topic_names:
            topic_names.append(clean_topic)
        if len(topic_names) >= 5:
            break
    # 细分话题优先；一个细分都没有时才退回两个通用题材话题（仍不只堆 #短剧）
    if not topic_names:
        topic_names = ["短剧解说", "反转剧情"]
    tags = ["#短剧"] + [f"#{topic}" for topic in topic_names]
    name = re.sub(r"-\w+$", "", str(project.get("name") or "")).strip()
    # 项目名多半是「111」「测试」这类临时名，只有像剧名（4–12 个汉字）才当话题
    if re.fullmatch(r"[\u4e00-\u9fa5]{4,12}", name) and name not in title:
        tags.append(f"#{name}")
    hashtags: list[str] = []
    for tag in tags:
        if tag not in hashtags:
            hashtags.append(tag)
    tail = " ".join(hashtags)
    publish = {
        "title": title,
        "description": description,
        "hashtags": hashtags,
        "text": f"{title}\n\n{description} {tail}".strip(),
        "titleChars": len(title),
        "descChars": len(description),
        "copySource": copy_source,
    }
    # 星图任务发布要求（话题标签 / @提及用户）写入默认发布文案（标准版与星图版都会带上）
    try:
        import editions as _editions  # noqa: PLC0415
        publish = _editions.apply_task_requirements_to_publish(publish, config.get("taskRequirements"))
    except Exception:  # noqa: BLE001
        pass
    return publish


def soften_character_names(lines: list[dict], characters: list[dict]) -> list[dict]:
    """同一个人在同一句里出现两次时，第二次改用他/她。

    称呼优先级（用户口径）：**人名 > 角色 > 他/她**。所以这里只处理句内重复，
    不再跨句把姓名换成代词——跨句换代词会让成片里全是「他/她」，观众分不清谁是谁。
    """
    if not characters:
        return lines
    pronouns = {c["name"]: ("他" if c.get("gender") == "男" else "她")
                for c in characters if c.get("name") and c.get("gender") in ("男", "女")}
    if not pronouns:
        return lines
    ordered = sorted(pronouns, key=len, reverse=True)
    result = []
    for line in lines:
        text = str(line.get("text") or "")
        # 同一句里第二次出现同一个人时，才缩成代词（人名优先，代词最末）
        for name in ordered:
            if text.count(name) > 1:
                first, rest = text.split(name, 1)
                text = first + name + rest.replace(name, pronouns[name])
        result.append({**line, "text": text})
    return result


def enforce_known_facts(lines: list[dict], background: str) -> list[dict]:
    """从用户填写的背景里提取「谁做了什么」的硬事实，直接纠正模型写反的主语。"""
    background = str(background or "")
    if not background.strip():
        return lines
    subject = ""
    for pattern in (
        r"在餐厅(?:苦)?等[了]?两(?:个)?小时的是([\u4e00-\u9fa5]{2,4})",
        r"([\u4e00-\u9fa5]{2,4})在餐厅(?:苦)?等[了]?两(?:个)?小时",
    ):
        match = re.search(pattern, background)
        if match:
            subject = match.group(1)
            break
    if not subject:
        return lines
    result = []
    for line in lines:
        text = str(line.get("text") or "")
        if ("餐厅" in text or "苦等" in text) and re.search(r"两(?:个)?(?:小时|钟头|钟)", text):
            if subject not in text:
                stripped = re.sub(r"^(女人|妻子|她|许清宁|男人|丈夫|他|方承远)[，,]?", "", text).strip()
                text = subject + stripped
        result.append({**line, "text": text})
    return result


def _json_string_value(value: str) -> str:
    try:
        return str(json.loads(f'"{value}"'))
    except Exception:
        return value


def parse_script_raw(raw: str) -> tuple[str | None, list[dict] | None]:
    """尽力从模型输出里解析 {title, lines:[{text}]}；支持被截断的 JSON。"""
    raw = raw or ""
    title: str | None = None
    lines: list[dict] | None = None
    parsed = extract_json(raw)
    if isinstance(parsed, dict):
        candidate_title = str(parsed.get("title") or "").strip()
        title = candidate_title or None
        items = parsed.get("lines") or []
        parsed_lines = []
        for item in items:
            # 兼容两种模型输出：["句子", ...] 与 [{"text": "句子"}, ...]
            if isinstance(item, str):
                text = item.strip()
                if text:
                    parsed_lines.append({"text": text})
                continue
            if not isinstance(item, dict):
                continue
            line = {"text": str(item.get("text") or "").strip()}
            # 短剧爆款档：保留段落归属与原声爆点标记（其它档不写这两个字段，无副作用）
            beat = str(item.get("beat") or "").strip()
            if beat:
                line["beat"] = beat
            if item.get("punch"):
                line["punch"] = True
            parsed_lines.append(line)
        lines = [line for line in parsed_lines if line["text"]] or None
    if lines is None:
        # 兜底：从截断的 JSON 中按顺序正则提取 "text":"..."
        recovered = []
        for match in re.finditer(r'"text"\s*:\s*"((?:[^"\\]|\\.)*)"', raw):
            text = _json_string_value(match.group(1)).strip()
            if text:
                recovered.append({"text": text})
        lines = recovered or None
    if title is None:
        match = re.search(r'"title"\s*:\s*"((?:[^"\\]|\\.)*)"', raw)
        if match:
            title = _json_string_value(match.group(1)).strip() or None
    return title, lines


# ═══════════════════════════════════════════════════════════════════════════
# probe
# ═══════════════════════════════════════════════════════════════════════════

def probe_stage(project: dict, out: Path) -> dict:
    """探测素材并把缺失的 duration 回填到 project['materials']。"""
    config = project.get("config", {})
    if str(config.get("timelineMode") or "normal") == "source_locked":
        materials = project.get("materials") or []
        if len(materials) > 1:
            raise RuntimeError("固定时长解说只支持 1 个素材（timelineMode=source_locked），请只保留一个素材后重试")
        if materials_total_duration(project) > 20 * 60 + 1:
            raise RuntimeError("固定时长解说支持单个素材 ≤20 分钟，当前素材过长")
    emit(phase="probe", progress=3, message="检查素材")
    info: dict[str, dict] = {}
    probes: list[dict] = []
    for material in project.get("materials") or []:
        try:
            data = probe(material["path"])
        except Exception as error:  # noqa: BLE001
            emit(phase="probe", progress=5, message=f"素材不可读 {material.get('name')}: {error}")
            data = {
                "duration": float(material.get("duration") or 0),
                "width": int(material.get("width") or 0),
                "height": int(material.get("height") or 0),
                "codec": "",
                "has_audio": False,
            }
        if float(material.get("duration") or 0) <= 0 and data["duration"] > 0:
            material["duration"] = data["duration"]
        # 把探测到的原片尺寸写回素材，供 aspect=source 推断画布
        if data.get("width"):
            material["width"] = data["width"]
        if data.get("height"):
            material["height"] = data["height"]
        info[material["path"]] = data
        probes.append({"path": material["path"], **data})
    (out / "materials.json").write_text(json.dumps(probes, ensure_ascii=False, indent=1), "utf-8")
    emit(phase="probe", progress=8, message=f"素材就绪：{len(probes)} 个")
    return info


# ═══════════════════════════════════════════════════════════════════════════
# ASR
# ═══════════════════════════════════════════════════════════════════════════

def needs_asr(config: dict) -> tuple[bool, str]:
    """是否需要转写（spec §5 第 4 条 + 自定义文案优化）。"""
    if MODE == "render-only":
        return False, "render-only 模式"
    if str(config.get("subtitleMode") or "auto").lower() == "none":
        return False, "subtitleMode=none（素材无字幕）"
    if str(config.get("sourceMode") or "auto").lower() == "custom" and not (config.get("subtitle") or {}).get("bilingual"):
        return False, "自定义文案不需要转写"
    return True, ""


def transcript_key(material: dict, config: dict) -> str:
    model, _ = resolve_whisper_model(config)
    return cache_key(Path(material["path"]), model, str(config.get("sourceLang") or "zh"))


def reusable_transcript(project: dict, out: Path) -> list[dict]:
    try:
        entries = json.loads((out / "transcript.json").read_text("utf-8"))
        materials = project.get("materials", [])
        if not entries or len(entries) != len(materials):
            return []
        if all(entry["cacheKey"] == transcript_key(material, project["config"])
               for entry, material in zip(entries, materials)):
            return entries
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return []


def asr_stage(project: dict, work: Path, out: Path) -> list[dict]:
    config = project.get("config", {})
    need, reason = needs_asr(config)
    if not need:
        (out / "transcript.json").write_text("[]", "utf-8")
        emit(phase="asr", progress=40, message=f"跳过语音识别（{reason}）")
        return []

    try:
        from faster_whisper import WhisperModel
    except Exception as error:  # noqa: BLE001
        raise RuntimeError(
            "未安装 faster-whisper。请在插件目录执行 scripts/setup-python.ps1 "
            f"或 pip install faster-whisper edge-tts（{error}）"
        ) from error

    model_size, model_source = resolve_whisper_model(config)
    language = LANG_MAP.get(str(config.get("sourceLang") or "zh"), None)
    local_hint = "本地已缓存" if whisper_model_cached(model_size) else "首次需下载，约 1.5GB"
    emit(phase="asr", progress=25, message=f"加载语音识别模型 {model_size}（{model_source}，{local_hint}）")
    model = load_whisper_model(model_size)
    if language and language != "en" and getattr(getattr(model, "model", None), "is_multilingual", True) is False:
        raise ValueError(f"当前 Whisper 模型只支持英语，无法转写 {language}。请选择多语种模型。")

    materials = project.get("materials", [])
    results = []
    total = len(materials) or 1
    for index, material in enumerate(materials):
        try:
            key = transcript_key(material, config)
        except OSError:
            key = None  # The existing per-material error handling can skip a missing file.
        emit(phase="asr", progress=25 + int(15 * index / total), message=f"转写 {material.get('name')} ({index + 1}/{total})")

        def _transcribe(use_vad: bool):
            segs, info_obj = model.transcribe(
                material["path"],
                language=language,
                vad_filter=use_vad,
                # 不启用词级时间戳：faster-whisper 在空段/纯静音上会触发
                # find_alignment 的 IndexError（本次报错的根因），且下游并未使用 words。
                word_timestamps=False,
                beam_size=1,
                condition_on_previous_text=False,
            )
            rows = []
            for segment in segs:
                text = (segment.text or "").strip()
                if not text:
                    continue
                rows.append({
                    "start": float(segment.start),
                    "end": float(segment.end),
                    "text": text,
                    "words": [],
                })
            return rows, info_obj

        try:
            material_segments, info = _transcribe(True)
        except Exception as error:  # noqa: BLE001
            emit(phase="asr", progress=25 + int(15 * index / total),
                 message=f"转写 {material.get('name')} 失败（{type(error).__name__}），关闭 VAD 重试")
            try:
                material_segments, info = _transcribe(False)
            except Exception as retry_error:  # noqa: BLE001
                raise RuntimeError(f"转写失败，无法完整分析：{material['path']}") from retry_error
        results.append({
            "name": material.get("name"),
            "cacheKey": key if info is not None else None,
            "path": material["path"],
            "language": getattr(info, "language", language),
            "duration": float(getattr(info, "duration", 0) or material.get("duration") or 0),
            "segments": material_segments,
        })
        emit(phase="asr", progress=25 + int(15 * (index + 1) / total), message=f"转写完成 {material.get('name')}")
    (out / "transcript.json").write_text(json.dumps(results, ensure_ascii=False, indent=1), "utf-8")
    return results


# ═══════════════════════════════════════════════════════════════════════════
# 文案
# ═══════════════════════════════════════════════════════════════════════════

def split_corpus(text: str, parts: int) -> list[str]:
    """按转写顺序把语料切成 parts 段（尽量按行边界、字数均衡）。"""
    if parts <= 1:
        return [text]
    lines = [line for line in text.split("\n") if line.strip()]
    if len(lines) < parts:
        size = max(1, math.ceil(len(text) / parts))
        chunks = [text[i:i + size] for i in range(0, len(text), size)]
        chunks = [chunk for chunk in chunks if chunk.strip()]
        return chunks or [text]
    target = len(text) / parts
    chunks: list[str] = []
    current: list[str] = []
    count = 0
    for line in lines:
        current.append(line)
        count += len(line)
        if count >= target and len(chunks) < parts - 1:
            chunks.append("\n".join(current))
            current = []
            count = 0
    if current:
        chunks.append("\n".join(current))
    while len(chunks) < parts:
        chunks.append(chunks[-1] if chunks else text)
    return chunks[:parts]


def build_script_prompt(
    config: dict,
    share_chars: int,
    corpus_text: str,
    *,
    part_index: int = 1,
    part_total: int = 1,
    previous_tail: str = "",
    material_names: list[str] | None = None,
    facts: str = "",
    plot_text: str = "",
    learning_text: str = "",
) -> str:
    """拼装文案 prompt：写作手法/语种/字幕模式/角色/内容引导/合规约束全部注入。"""
    if is_drama_viral(config) and _DRAMA_OK:
        prompt = build_drama_script_prompt(
            config,
            share_chars,
            corpus_text,
            part_index=part_index,
            part_total=part_total,
            previous_tail=previous_tail,
            material_names=material_names,
            no_dialogue=str(config.get("subtitleMode") or "auto").lower() == "none",
            plot_text=plot_text,
            learning_text=learning_text,
        )
        # 叠加竖屏短剧解说 skill v3 的硬规则（五条原则 / 三拍 / 物证 / 禁用语 / 字幕 ≤12）
        try:
            from skill_duanju import skill_v3 as _skill_v3

            ratio = _skill_v3.clamp_ratio(config.get("originalRatio") or _skill_v3.RATIO_DEFAULT)
            film = _skill_v3.film_seconds_for_chars(int(share_chars), ratio)
            skills = _skill_v3.prompt_block(_skill_v3.plan(target_seconds=film, ratio=ratio))
            prompt = prompt + "\n\n" + skills
        except Exception:
            pass
        # ── 叠加 DUAN-37：结构手法 / 语气口吻 / 关系称谓优先 ──
        try:
            import writing_styles as _ws  # noqa: PLC0415

            _s_id = str(config.get("writingStyle") or "drama_viral").strip()
            if _s_id != "drama_viral" or str(config.get("copyStyle") or "").strip() == "爆款说书（强钩子）":
                _sb, _si = _ws.build_structure_block(_s_id)
                _tb, _ti = _ws.build_tone_block(config.get("copyStyle"))
                prompt = prompt + "\n\n" + _sb + "\n\n" + _tb
            if config.get("preferRelationNames", True):
                prompt = prompt + "\n\n" + _ws.RELATION_PRIORITY_RULE
        except Exception:  # noqa: BLE001
            pass
        return prompt
    style = resolve_writing_style(config)
    struct_block = f"写作手法：{style['name']}——{str(style.get('directive') or style['desc']).strip()}"
    copy_style = str(config.get("copyStyle") or "简洁直接")
    tone_block = f"文案风格：{copy_style}。"
    try:
        import writing_styles as _ws  # noqa: PLC0415

        struct_block, _si = _ws.build_structure_block(config.get("writingStyle"))
        tone_block, _ti = _ws.build_tone_block(config.get("copyStyle"))
        copy_style = str(_ti["name"])
    except Exception:  # noqa: BLE001
        if copy_style in COPY_STYLE_NAMES:
            copy_style = COPY_STYLE_NAMES[copy_style]
    narration = str(config.get("narrationMode") or config.get("narrateMode") or "insert").lower()
    if narration == "insert":
        narration = "fragment"
    mode_text = "全解说（全程旁白解说）" if narration == "full" else "原片穿插（旁白与原声交替，留白处由原声承担）"
    output_lang = str(config.get("outputLang") or "zh")
    subtitle_mode = str(config.get("subtitleMode") or "auto").lower()
    hot = bool(config.get("hotOpening"))
    no_dialogue = subtitle_mode == "none"
    is_first = part_index == 1
    is_last = part_index == part_total

    rules = [
        struct_block,
        tone_block,
        f"解说模式：{mode_text}。",
        f"目标时长：{resolve_duration_label(config)}。",
        f"视频类型：{config.get('videoType') or '短剧'}。",
        f"输出语种：{output_lang}；句子要短、适合念出来，每句 8~40 字。",
        f"本次字数要求：{share_chars} 字左右（允许 ±15%）。",
        "每句对应一个画面段落，按剧情顺序推进，不要写镜头术语。",
        "只写可直接朗读的解说词：不要写「原声：」「旁白：」「解说：」这类标签，也不要把整段对白原文塞进一句。",
        "人物称呼必须固定且关系明确：涉及「前男友/前女友/旧爱」时，必须写明是谁的前任；首次出现前男友写成「妻子的前男友」。",
        "每个动作的施动者要想清楚，不能把丈夫做的事安到妻子身上（或反过来）；拿不准谁做的就不要写具体动作。",
        "【主语节奏】中文靠动作推进：相邻两句不许用同一个主语开头；同一个人连着出现时，第二句起省掉主语、"
        "直接用动词起句（「搬走了」「当场翻脸」）；每 10 句同一个名字做句首最多 2 次；"
        "不写「XX说：…」，台词直接上引号或写成动作。",
        "称呼优先级：人名 > 角色 > 他/她。每个角色第一次出现写「角色+人名」（丈夫方承远），之后优先用人名。",
        "禁止「男主/女主/男配/女配/男二/女二/反派/配角」这类剧本术语，一律写身份或姓名。",
        "动作要和关系自洽：妻子的前男友不会被丈夫接回自己家，也不会是丈夫去给他道歉；拿不准就写被动句。",
        "房、车、存款归谁只按素材原话写，看不出方向就只写「协议」「房子」，不许写谁净身出户。",
    ]
    if facts.strip():
        rules.append(
            "【人物关系与事实清单（必须逐条遵守，不得改写或违背）】\n" + facts.strip()[:1200]
        )
    if plot_text.strip():
        rules.append(
            "【剧情卡·已核对（卡上没有的人物、事件、财产方向一律不许写；"
            "标「待定」的只能写「对方」「那位」）】\n" + plot_text.strip()
        )
    if learning_text.strip():
        rules.append(learning_text.strip()[:1200])
    if narration == "fragment":
        density = str(config.get("addOriginalDensity") or "auto").lower()
        every = {"low": 8, "middle": 5, "high": 3}.get(density) or int(config.get("insertEvery") or 5)
        rules.append(f"原片穿插：每 {max(1, every)} 个旁白镜头之间留一段原声画面，旁白要接得住上一段原声、也要给下一段留半句钩。")
    formula = str(config.get("titleCreationFormula") or "自动")
    word_count = resolve_title_word_count(config)
    rules.append(f"标题：按「{formula}」公式写，标题 {word_count} 字（{TITLE_FORMULAS.get(formula, '自动选择最合适的标题公式')}）。")
    if no_dialogue:
        rules.append("这段素材没有任何可用台词（无字幕素材），请按画面主题写「空镜解说」：描述画面、情绪与信息点，不要编造对白，也不要说“他说/她说”。")
    if config.get("autoRoleNames"):
        rules.append(
            "【角色称呼（自动角色名称：开）】为每位有明确身份依据的角色定一个固定且互不重复的统一称谓，全篇同一角色只用一个称呼；"
            "不同角色严禁串名；对身份未知或素材未交代关系的角色保留原称呼，严禁编造姓名或亲属/职业身份。"
        )
    else:
        rules.append("【角色称呼（自动角色名称：关）】保留原片字幕与画面中出现的原有姓名或称呼，不额外改名，不编造未知身份。")
    if hot and narration != "full":
        rules.append("【片头说明】成片开头若存在合适原片素材，会由时间线独立插入一段原声高光；旁白仍按结构独立完整起笔，不要复述片头原声，也不写“大家好”这类开场。")
    else:
        rules.append("【片头说明】成片无额外原片高光片头，直接从第一句旁白进入剧情，不写“大家好”这类开场。")
    if config.get("safetyReview"):
        rules.append("合规约束：不得出现血腥、色情、暴恐、违法犯罪细节等违规描写，不得出现真实人名与品牌，用词克制。")

    if part_total == 1:
        if is_last:
            rules.append("结尾要有反转或悬念收束，不要平淡收场。")
    else:
        rules.append(f"这是全文的第 {part_index}/{part_total} 部分，只写本部分的剧情，不要写总结。")
        if is_first:
            pass
        elif previous_tail:
            rules.append(f"承接上一段剧情继续推进（上一段结尾：{previous_tail}），不要重复上一段内容。")
        if is_last:
            rules.append("本部分是最后一部分，负责收尾反转，把结局交代清楚。")

    guide_parts = []
    for key, label in (
        ("videoBackground", "视频背景/人物关系/平台偏好"),
        ("videoSerialInfo", "剧集信息（第几集、前后剧情）"),
        ("contentGuide", "内容引导"),
    ):
        value = str(config.get(key) or "").strip()
        if value:
            guide_parts.append(f"{label}：{value}")
    guide = "\n".join(guide_parts)
    guide_block = ""
    if guide:
        guide_block = f"\n创作依据（必须遵守，不得与之矛盾）：\n{guide}\n"
    reference = str(config.get("referenceText") or "").strip()
    if reference:
        guide_block += f"\n参考文案（只学风格与节奏，禁止照抄原句）：\n{reference[:3000]}\n"

    if no_dialogue:
        names = "、".join(material_names or []) or "（未提供）"
        corpus_block = f"素材画面清单（无台词，仅用于理解题材）：{names}"
    else:
        corpus_block = f"素材语音转写（可能包含识别错误，请自行理解剧情后重写，不要照抄）：\n{corpus_text}"

    tail_block = ""
    if part_total > 1 and previous_tail and not is_first:
        tail_block = f"\n上一段结尾（仅用于衔接上下文，不要重复）：{previous_tail}\n"
    numbered = "\n".join(f"{index}. {rule}" for index, rule in enumerate(rules, 1))
    return f"""你是一名短视频解说编剧。请根据下面素材信息，写一版可直接用于配音的解说文案。

要求：
{numbered}
{guide_block}
只输出 JSON，格式：{{"title":"标题","lines":[{{"text":"第一句"}},{{"text":"第二句"}}]}}
{tail_block}
{corpus_block}
"""


def build_expand_prompt(config: dict, need_chars: int, existing_lines: list[dict], corpus_text: str) -> str:
    current = text_chars(existing_lines)
    tail = " ".join(str(line.get("text") or "") for line in existing_lines[-2:]).strip()
    return f"""你是一名短视频解说编剧，正在补全一版解说文案。
当前文案共 {current} 字，还差约 {need_chars} 字才能达到目标，请根据下面的素材语音转写补写 {need_chars} 字左右的新句子。

要求：
1. 只补写尚未覆盖的剧情内容，不要重复已有文案，不要写总结。
2. 句子要短、适合念出来，每句 8~40 字。
3. 承接已有文案结尾：{tail}
4. 只输出 JSON，格式：{{"lines":[{{"text":"补写句1"}},{{"text":"补写句2"}}]}}

素材语音转写（可能包含识别错误，请自行理解剧情）：
{corpus_text}
"""


def build_polish_prompt(config: dict, lines: list[dict]) -> str:
    """highQuality 的二次润色/去重调用。"""
    style = resolve_writing_style(config)
    body = "\n".join(f"{index + 1}. {line.get('text')}" for index, line in enumerate(lines))
    low, high = max(1, len(lines) - 1), len(lines) + 2
    return f"""下面是一版短视频解说文案的初稿，请做一次润色去重。

要求：
1. 删掉重复表达与同义句，合并啰嗦的句子。
2. 保持剧情顺序与原意，不新增剧情，不写总结。
3. 句子仍然要短、适合配音，每句 8~40 字。
4. 句数保持在 {low}~{high} 句之间。
5. 写作手法参考：{style['desc']}

只输出 JSON：{{"lines":[{{"text":"..."}}]}}

初稿：
{body}
"""


def generate_script_part(
    prompt: str,
    share_chars: int,
    model: str,
    label: str,
    system: str | None = None,
    reasoning_effort: str | None = "none",
    parser=None,
) -> tuple[str | None, list[dict]]:
    """生成一段文案；max_tokens 不够导致 length/空内容时放大 50% 重试（最多 2 次）。

    system 可覆盖默认人设；reasoning_effort 默认 "none"——网关默认开推理时，
    reasoning 会吃掉 max_tokens，导致 content 为空（finish_reason=length）。
    parser 可覆盖解析器：短剧爆款档用纯文本解析（parse_drama_raw），比长 JSON 稳。
    """
    parse = parser or parse_script_raw
    max_tokens = dynamic_max_tokens(share_chars)
    last_lines: list[dict] | None = None
    last_reason = ""
    attempt = 0
    while True:
        response = gateway_chat(
            [
                {"role": "system", "content": system or SCRIPT_SYSTEM_PROMPT},
                {"role": "user", "content": prompt},
            ],
            model=model,
            max_tokens=max_tokens,
            reasoning_effort=reasoning_effort,
        )
        content = response["content"]
        finish = response["finish_reason"]
        title, lines = parse(content) if content else (None, None)
        if lines:
            last_lines = lines
        if lines and finish != "length":
            return title, lines
        last_reason = f"finish_reason={finish or 'unknown'}, content_len={len(content)}, max_tokens={max_tokens}"
        attempt += 1
        if attempt > 2:
            break
        previous = max_tokens
        max_tokens = min(32000, int(round(max_tokens * 1.5)))
        emit(
            phase="script",
            progress=46,
            message=f"文案{label}输出不足（{last_reason}），max_tokens {previous}→{max_tokens} 重试",
        )
    if last_lines:
        emit(phase="script", progress=47, message=f"文案{label}重试后仍被截断（{last_reason}），使用已解析的 {len(last_lines)} 句")
        return None, last_lines
    raise RuntimeError(f"文案{label}生成失败：{last_reason}")


def polish_lines(lines: list[dict], config: dict, model: str, label: str,
                 system: str | None = None, effort: str | None = "none") -> list[dict]:
    """highQuality：每段生成后做一次润色去重；失败只告警不中断。"""
    if not lines:
        return lines
    before = text_chars(lines)
    try:
        _, polished = generate_script_part(
            build_polish_prompt(config, lines), before, model, f"{label}-润色",
            system=system, reasoning_effort=effort,
        )
    except Exception as error:  # noqa: BLE001
        emit(phase="script", progress=47, message=f"{label}润色失败，跳过（{error}）")
        return lines
    if not polished:
        emit(phase="script", progress=47, message=f"{label}润色返回空，跳过")
        return lines
    after = text_chars(polished)
    if after < 0.5 * before or after > 1.8 * before:
        emit(phase="script", progress=47, message=f"{label}润色后字数异常（{before}→{after}），保留原稿")
        return lines
    emit(phase="script", progress=47, message=f"{label}润色去重：{before} 字 → {after} 字")
    return polished


def trim_lines(lines: list[dict], limit: int) -> list[dict]:
    """按句边界从尾部裁剪，保留开头钩子句。"""
    trimmed = list(lines)
    while len(trimmed) > 1 and text_chars(trimmed) > limit:
        trimmed.pop()
    return trimmed


# ── 字幕文案的语义分段 ────────────────────────────────────────────────────────
SUBTITLE_SENTENCE_END = "。！？!?…"
SUBTITLE_CLAUSE_END = "，,；;、：: "


def subtitle_per_line_chars(config: dict) -> int:
    """按版式/字幕配置估算单行字数（与 build_ass 的 per_line 同口径）。"""
    style = dict(config.get("subtitle") or {})
    configured = int(style.get("maxChars") or 0)
    if configured > 0:
        return max(4, min(20, configured))
    aspect = str(config.get("aspect") or "16:9")
    return 9 if aspect == "9:16" else 18


def resegment_script_lines(lines: list[dict], max_chars: int = 27, min_chars: int = 6) -> list[dict]:
    """把 AI 文案重新按语义分段。

    原则：一条字幕 = 一个完整句子（句号/问号/叹号结尾），**不按逗号拆句**；
    只有超过「三行字幕」容量的超长句才在逗号处断开。这样一句话不会被拆到
    两条字幕、跨两个画面。
    """
    max_chars = max(12, int(max_chars))
    # 每条文本记住它来自原型的哪些 line（合并时 punch/beat 跟着走，供原声穿插使用）
    texts: list[tuple[str, list[dict]]] = []
    for line in lines:
        text = re.sub(r"\s+", "", str(line.get("text") or ""))
        text = re.sub(r"^(原声|旁白|解说)\s*[:：]\s*", "", text)
        if text:
            texts.append((text, [line]))

    # 1) 把没有句末标点的碎片拼回句子（模型偶尔返回被硬切的行）
    sentences: list[tuple[str, list[dict]]] = []
    buffer, buffer_lines = "", []
    for text, owners in texts:
        buffer += text
        buffer_lines.extend(owners)
        if buffer and buffer[-1] in SUBTITLE_SENTENCE_END:
            sentences.append((buffer, buffer_lines))
            buffer, buffer_lines = "", []
    if buffer:
        if sentences:
            sentences[-1] = (sentences[-1][0] + buffer, sentences[-1][1] + buffer_lines)
        else:
            sentences.append((buffer, buffer_lines))

    # 2) 仅对超长句在逗号/分号处断开，避免一行字幕超过 3 行显示容量
    chunks: list[tuple[str, list[dict]]] = []
    for sentence, owners in sentences:
        rest = sentence
        while len(rest) > max_chars:
            window = rest[: max_chars + 1]
            cut = -1
            for index in range(len(window), 0, -1):
                if window[index - 1] in SUBTITLE_CLAUSE_END:
                    cut = index
                    break
            if cut <= 2:
                cut = max_chars
            chunks.append((rest[:cut].strip(), owners))
            rest = rest[cut:].strip()
        if rest:
            chunks.append((rest, owners))

    # 3) 只有明显的碎片（如单独一个名字）才并到相邻句，完整短句保留
    merged: list[tuple[str, list[dict]]] = []
    for chunk, owners in chunks:
        if merged and len(chunk) < min_chars and len(merged[-1][0]) + len(chunk) <= max_chars:
            merged[-1] = (merged[-1][0] + chunk, merged[-1][1] + owners)
        else:
            merged.append((chunk, owners))

    result: list[dict] = []
    for text, owners in merged:
        if not text:
            continue
        line: dict = {"text": text}
        beat = next((str(o.get("beat")) for o in owners if o.get("beat")), "")
        if beat:
            line["beat"] = beat
        if any(o.get("punch") for o in owners):
            line["punch"] = True
        result.append(line)
    return result


def subtitle_wrap_lines(text: str, per_line: int, max_lines: int = 3) -> list[str]:
    """兼容旧调用：新成片字幕固定单行，这里直接返回整句（由 ASS 字号自适应）。"""
    cleaned = re.sub(r"\s+", "", str(text or "")).strip()
    return [cleaned] if cleaned else []


_SUBTITLE_EDGE_PUNCT = "，,。！？!?；;：:、…—~～\"'“”‘’()（）[]【】《》<>· \t"


def strip_subtitle_punct(text: str) -> str:
    """去掉字幕首尾的标点/空白（用户要求：首尾标点直接去掉更美观）。"""
    cleaned = str(text or "").strip().strip(_SUBTITLE_EDGE_PUNCT).strip()
    for quote in ("“", "”", "‘", "’", "\""):
        cleaned = cleaned.replace(quote, "")
    return cleaned.strip()


def wrap_subtitle_text(text: str, per_line: int) -> str:
    """把超过每行字数的字幕折成两行（ASS 用 \\N），优先在停顿处断。

    之前 127 条字幕里 46 条（36%）超过 9 字、最长 14 字，逼得「全片统一字号」
    按最长句把整片字号压到 69px（大号设置等于白设），画面还容易贴边溢出。
    """
    line = str(text or "").replace("\\N", "").replace("\n", "").strip()
    if per_line <= 0 or len(line) <= per_line:
        return line
    target = len(line) / 2.0
    cut = None
    best = None
    for position, char in enumerate(line):
        if char in "，、。？！；：,.;:!?":
            score = abs((position + 1) - target)
            if best is None or score < best:
                best = score
                cut = position + 1
    if cut is None or not (2 <= cut <= len(line) - 2):
        cut = int(round(target))
    cut = max(2, min(len(line) - 2, cut))
    return line[:cut] + "\\N" + line[cut:]


def split_subtitle_chunks(text: str, per_line: int) -> list[str]:
    """把超过每行字数的字幕拆成连续的单行短句（不换行、不显示 \\N）。

    解说字幕固定单行显示：长句按每行字数均衡拆成多条单行字幕依次上屏，
    字号按滑杆/原字高保持，不再为最长句压小字号，也不出现多行字幕块。
    """
    line = str(text or "").replace("\\N", "").replace("\n", "").strip()
    if not line:
        return []
    if per_line <= 0 or len(line) <= per_line:
        return [line]
    needed = int(math.ceil(len(line) / float(per_line)))
    if needed <= 1:
        return [line]
    if needed == 2:
        parts = wrap_subtitle_text(line, per_line).split("\\N")
        return [part for part in parts if part]
    per = int(math.ceil(len(line) / float(needed)))
    parts = [line[index:index + per] for index in range(0, len(line), per)]
    return [part for part in parts if part]


SUBTITLE_SOFT_HEADS = (
    "把让给跟和到从对被打才就又还都也却可而但然于结果谁知原来其实所以因为随后紧接"
    "这此时没想转当顺干直只偏上回中里外后前等正刚且并再要得向往在若虽"
)
SUBTITLE_SOFT_TOLERANCE = 2.0    # 单条字幕允许比 max_chars 长这么多倍，超了才二次切


def _subtitle_soft_cut(clause: str, max_chars: int) -> int:
    """在虚词/连接词前找切点（字幕二切用），取**最靠近中点**的那个，找不到返回 -1。"""
    low = max(3, max_chars // 3)
    high = min(len(clause) - 3, max_chars + 2)
    if high <= low:
        return -1
    target = (low + high) / 2
    best, best_score = -1, None
    for index in range(low, high + 1):
        if clause[index] in SUBTITLE_SOFT_HEADS:
            score = abs(index - target)
            if best_score is None or score < best_score:
                best, best_score = index, score
    return best


def split_subtitle_clauses(text: str, max_chars: int = 14) -> list[str]:
    """按标点把一句文案拆成单行字幕。

    之前对超过 max_chars 的子句直接按字数对半切，切点不看词边界，于是
    「原来猪天天闻着隔壁院子的薄荷味撞栏」被切成「原来猪天天闻着隔」+
    「壁院子的薄荷味撞」，配音也就按这个断句念，观众听到的就是断错句。
    现在：① max_chars*1.35 以内一律不切（宁可字幕稍长，ASS 会自适应字号/折行）；
    ② 超了才切，切点优先选虚词/连接词前；③ 两字以内的碎片并回邻句。
    """
    parts = re.split(r"[，,。！？!?；;：:、…]+", str(text or ""))
    clauses: list[str] = []
    soft_limit = max(int(round(max_chars * SUBTITLE_SOFT_TOLERANCE)), max_chars + 3) if max_chars > 0 else 0
    for part in parts:
        cleaned = strip_subtitle_punct(part)
        if not cleaned:
            continue
        if soft_limit <= 0 or len(cleaned) <= soft_limit:
            clauses.append(cleaned)
            continue
        pos = 0
        while pos < len(cleaned):
            rest = cleaned[pos:]
            if len(rest) <= soft_limit:
                clauses.append(rest)
                break
            cut = _subtitle_soft_cut(rest, max_chars)
            if cut <= 1:
                cut = max_chars
            clauses.append(rest[:cut])
            pos += cut
    merged: list[str] = []
    for clause in clauses:
        if merged and len(clause) <= 2 and len(merged[-1]) + len(clause) <= soft_limit:
            merged[-1] += clause
        else:
            merged.append(clause)
    return merged


_PUNCT_CHARS = "，,。！？!?；;：:、…—~～\"'“”‘’()（）[]【】《》<>· \t\n"


def strip_all_punct(text: str) -> str:
    """去掉所有标点/空白，用来校验「只补标点、没改字」。"""
    return re.sub(r"[\s" + re.escape(_PUNCT_CHARS) + r"]", "", str(text or ""))


def punctuate_runon_lines(lines: list[dict], model: str, max_items: int = 40) -> tuple[list[dict], int]:
    """给「一口气写下来、没有标点」的长句补标点（只动标点，不动字）。

    模型偶尔写成 25–30 字不带逗号的流水句。没有标点就只能按字数硬切，
    切点必然落在词中间——用户听到的就是「上门求彭国强挪挪，猪圈话说的客客气气」。
    把这种句子单独喂回模型补标点，再用补好的标点断句，断点就落在语义处。
    补完会逐句比对「去掉标点后的正文」，改过字的直接退回原句，不会改流量文案。
    """
    if not model:
        return lines, 0
    targets: list[tuple[int, str]] = []
    for index, line in enumerate(lines):
        text = str(line.get("text") or "").strip()
        if not text:
            continue
        core = strip_all_punct(text)
        if len(core) < 12:
            continue
        # 两种情况都要补：① 结尾没有句号 ② 一句到底一个逗号都没有（长流水句）
        lacks_end = text[-1] not in "。！？!?…"
        lacks_inner = not re.search(r"[，,、；;：:]", text[:-1])
        if lacks_end or lacks_inner:
            targets.append((index, text))
    if not targets:
        return lines, 0
    picked = targets[:max_items]
    rows = "\n".join(f"{position + 1}. {text}" for position, (_index, text) in enumerate(picked))
    prompt = (
        "给下面每句话补中文标点：该断的地方补「，」，一句说完的地方补「。」。\n"
        "硬性要求：**只加标点，不许改字、不许增删任何文字，也不要把一句话拆成两句**。\n"
        "只输出 JSON：{\"lines\": [{\"index\": 行号, \"text\": \"补好标点的整句\"}]}\n\n"
        + rows
    )
    try:
        response = gateway_chat(
            [{"role": "user", "content": prompt}],
            model,
            max_tokens=max(800, len(picked) * 90),
            temperature=0.2,
            reasoning_effort="none",
        )
        data = extract_json(str(response.get("content") or ""))
    except Exception:  # noqa: BLE001
        return lines, 0
    items = data.get("lines") if isinstance(data, dict) else None
    if not isinstance(items, list):
        return lines, 0
    result = [dict(line) for line in lines]
    changed = 0
    for item in items:
        if not isinstance(item, dict):
            continue
        try:
            position = int(item.get("index")) - 1
        except (TypeError, ValueError):
            continue
        if not (0 <= position < len(picked)):
            continue
        index, original = picked[position]
        text = str(item.get("text") or "").strip()
        if not text or strip_all_punct(text) != strip_all_punct(original):
            continue  # 改字了：宁可不补，也不让文案跑偏
        result[index]["text"] = text
        changed += 1
    return result, changed


def transcript_fallback_lines(transcript: list[dict], target_chars: int) -> list[dict]:
    """AI 彻底失败时的兜底：从完整转写按顺序拼接句子到接近目标字数。"""
    sentences: list[str] = []
    for item in transcript:
        for segment in item.get("segments", []):
            sentences.extend(split_sentences(str(segment.get("text") or "")))
    if not sentences:
        return []
    goal = max(1, int(round(target_chars * 0.85)))
    lines: list[dict] = []
    total = 0
    for sentence in sentences:
        lines.append({"text": sentence})
        total += len(re.sub(r"\s+", "", sentence))
        if total >= goal:
            break
    return lines


def enforce_target(lines: list[dict], target_chars: int, transcript_text: str, model: str, config: dict) -> list[dict]:
    """合并后校验字数：不足则最多 2 次补写，超出则按句裁剪，最终落在 [0.75, 1.3]*target。"""
    lines = [dict(line) for line in lines]
    chars = text_chars(lines)
    if chars > 1.25 * target_chars:
        lines = trim_lines(lines, max(target_chars, int(round(target_chars * 1.1))))
        chars = text_chars(lines)
        emit(phase="script", progress=51, message=f"文案超长，已按句裁剪至 {chars} 字（目标 {target_chars} 字）")
    for attempt in range(2):
        chars = text_chars(lines)
        if chars >= 0.75 * target_chars:
            break
        need = max(80, int(round(target_chars - chars)))
        prompt = build_expand_prompt(config, need, lines, transcript_text)
        try:
            _, extra = generate_script_part(prompt, need, model, f"补写{attempt + 1}")
        except Exception as error:  # noqa: BLE001
            emit(phase="script", progress=51, message=f"文案补写失败：{error}")
            break
        if not extra:
            break
        lines.extend(extra)
        chars = text_chars(lines)
        emit(phase="script", progress=51, message=f"文案字数不足，第 {attempt + 1} 次补写后 {chars} 字（目标 {target_chars} 字）")
        if chars > int(round(target_chars * 1.25)):
            lines = trim_lines(lines, max(target_chars, int(round(target_chars * 1.1))))
            chars = text_chars(lines)
    chars = text_chars(lines)
    if not (0.75 * target_chars <= chars <= 1.3 * target_chars):
        emit(
            phase="script",
            progress=52,
            message=f"警告：文案 {chars} 字未落在目标区间 [{int(0.75 * target_chars)}, {int(1.3 * target_chars)}]（目标 {target_chars} 字）",
        )
    return lines


def parse_title_range(value) -> tuple[int, int]:
    """'20-25' -> (20, 25)；异常值回落到 20-25。"""
    numbers = [int(item) for item in re.findall(r"\d+", str(value or ""))]
    if len(numbers) >= 2:
        low, high = numbers[0], numbers[1]
    elif len(numbers) == 1:
        low = high = numbers[0]
    else:
        low, high = 20, 25
    if low > high:
        low, high = high, low
    return max(4, low), max(low, high)


def cut_title(text: str, low: int, high: int) -> str:
    """截标题：优先落在标点上，宁可短一点也不要留半句话。

    搜索区间放宽到 [low-8, high+8]：模型常写出 28–32 字的标题，硬切到 25 会切在
    「还让丈夫给这个」这种半句上；往前退到最近的句号反而是个完整标题。
    """
    body = str(text or "").strip("，。、,.!?！？ ")
    if len(body) <= high:
        return body
    upper = min(len(body), high + 8)
    lower = max(2, low - 8)
    for index in range(upper, lower - 1, -1):
        if body[index - 1] in "，。、；：,.!?！？;:":
            return body[:index].strip("，。、,.!?！？ ")
    return body[:high].strip("，。、,.!?！？ ")


def compose_title(model_title: str | None, lines: list[dict], config: dict, project: dict) -> str:
    """titleMode=auto 校验模型标题字数，不符则用首句补足/截断；manual 用 titleText。"""
    mode = str(config.get("titleMode") or "auto").lower()
    manual = str(config.get("titleText") or "").strip()
    if mode == "manual" and manual:
        return manual
    low, high = parse_title_range(resolve_title_word_count(config))
    candidate = re.sub(r"\s+", "", str(model_title or ""))
    if low <= len(candidate) <= high:
        return candidate
    # 优先用首句拼（首句一定念得通），拼不出够长的再把模型标题截短
    built = ""
    for line in lines:
        built += re.sub(r"\s+", "", str(line.get("text") or ""))
        if len(built) >= low:
            break
    built = cut_title(built, low, high)
    if len(built) >= max(2, low - 8):
        return built
    if candidate:
        return cut_title(candidate, low, high)
    return str(project.get("name") or "解说项目")


def safety_filter(lines: list[dict], config: dict) -> tuple[list[dict], int]:
    """safetyReview：命中词表替换为 …，返回 (新句表, 命中次数)。"""
    if not config.get("safetyReview"):
        return lines, 0
    hits = 0
    filtered: list[dict] = []
    for line in lines:
        text = str(line.get("text") or "")
        for word in SAFETY_WORDS:
            if word in text:
                hits += text.count(word)
                text = text.replace(word, "…")
        filtered.append({**line, "text": text})
    return filtered, hits


def custom_script_lines(config: dict) -> list[dict]:
    """sourceMode=custom：按句号/问号/换行分句。"""
    text = str(config.get("customScript") or "").strip()
    if not text:
        return []
    return [{"text": sentence} for sentence in split_sentences(text)]


ROLE_LABELS = {"女主": "女人", "男主": "丈夫", "前女友": "前女友", "前男友": "前男友"}


def build_character_bible(project: dict, transcript: list[dict], out: Path) -> dict:
    """通读全剧台词，产出一张人物表（缓存到 output/bible.json）。

    多集剧不分章建表，模型每章都会自己猜谁是谁，「前女友」「前男友」迟早写混
    （实测：丈夫带回的前女友被写成「前男友」，跟女主的前男友杜鸣安合成一个人）。
    """
    cache = out / "bible.json"
    order = {}
    for material in project.get("materials") or []:
        name = material.get("name") or ""
        digits = re.findall(r"\d+", name)
        order[name] = int(digits[0]) if digits else 999
    # 指纹要含台词正文：人称纠正后同一份转写的字数没变，只按条数做指纹会复用到旧人物表
    fingerprint = hashlib.md5(
        "|".join(
            f"{item.get('name')}:{'/'.join(str(seg.get('text') or '') for seg in item.get('segments') or [])}"
            for item in transcript
        ).encode("utf-8")
    ).hexdigest()
    if cache.exists():
        try:
            data = json.loads(cache.read_text("utf-8"))
            if data.get("fingerprint") == fingerprint and data.get("roles"):
                return data
        except Exception:  # noqa: BLE001
            pass
    rows = []
    for item in sorted(transcript, key=lambda x: order.get(x.get("name"), 999)):
        body = " ".join(str(seg.get("text") or "") for seg in item.get("segments") or [])
        rows.append(f"【第{order.get(item.get('name'))}集】{body}")
    corpus = "\n".join(rows)
    try:
        response = gateway_chat(
            [{"role": "system", "content": "你是剧本统筹，擅长理清短剧人物关系。只输出 JSON。"},
             {"role": "user", "content": BIBLE_PROMPT.format(corpus=corpus[:16000])}],
            model=_slot_model(project.get("config", {}), "plot"),
            max_tokens=3000, temperature=0.1, reasoning_effort="none",
        )
        text = str(response.get("content") or "").strip()
        text = text[text.find("{"):text.rfind("}") + 1]
        data = normalize_bible(json.loads(text))
        if not data.get("roles"):
            raise RuntimeError("人物表为空")
        # 台词里只出现 1 次的「名字」多半是 ASR 幻听（实测把「秦刚」挂成了前女友），
        # 留着它会拿真名去替换正文，反而把关系写错——只保留出现 ≥2 次的别称
        for role in data["roles"]:
            role["names"] = [name for name in role.get("names") or [] if corpus.count(name) >= 2]
        keys = {str(role.get("key")) for role in data["roles"]}
        if "前男友" in corpus and "前男友" not in keys:
            data["roles"].append({"key": "前男友", "names": [], "gender": "男",
                                  "relation": "女主的前男友"})
        data["fingerprint"] = fingerprint
        cache.write_text(json.dumps(data, ensure_ascii=False, indent=1), "utf-8")
        emit(phase="script", progress=44,
             message=f"人物表：{'、'.join(role['key'] for role in data['roles'][:6])}")
        return data
    except Exception as error:  # noqa: BLE001
        emit(phase="script", progress=44, message=f"人物表生成失败（{error}），按通用规则写")


def _fix_relationship_terms(lines: list[dict], bible: dict | None) -> list[dict]:
    """确定性纠正人物称呼：不许出现人物表里没有的角色，真名一律换成身份称呼。

    教训（2026-11-06）：ASR 的「他/她」同音，不能据此推断性别。
    我曾按「她受伤了」推断出「男主的前女友」，结果整部剧多出一个不存在的人物，
    用户直接指出「哪里又来的前女友」。现在只信人物表：表里没有的角色一律不写。
    """
    if not bible or not bible.get("roles"):
        return lines
    roles = {str(role.get("key")): role for role in bible["roles"]}
    # 人物表里没有、但剧里不需要的「角色词」→ 归到已有的最近角色
    fallback = {}
    if "前女友" not in roles and "前男友" in roles:
        fallback["前女友"] = "前男友"      # 本剧只有女主的前男友这一个人
    if "前夫" not in roles and "男主" in roles:
        pass                              # 假离婚后叫「前夫」是合理的，不动
    fixed = 0
    for line in lines:
        text = str(line.get("text") or "")
        for wrong, right in fallback.items():
            if wrong in text:
                text = text.replace(wrong, right)
                fixed += 1
        line["text"] = text
    if fixed:
        emit(phase="script", progress=57,
             message=f"人物纠正：{fixed} 句出现了人物表里没有的角色，已归位")

    # 真名 → 身份称呼
    replacements: list[tuple[str, str]] = []
    for key, role in roles.items():
        label = ROLE_LABELS.get(key, key)
        for name in role.get("names") or []:
            if len(name) >= 2:
                replacements.append((name, label))
    replacements.sort(key=lambda item: -len(item[0]))
    for line in lines:
        text = str(line.get("text") or "")
        for name, label in replacements:
            text = text.replace(name, label)
        line["text"] = text
    return lines


def generate_full_story_lines(
    project: dict,
    config: dict,
    transcript: list[dict],
    target_chars: int,
    model: str,
    system: str | None,
    effort: str | None,
    parser,
    out: Path | None = None,
    plot_text: str = "",
    learning_text: str = "",
) -> tuple[str | None, list[dict]]:
    """多集剧：按集顺序一章一章讲完，而不是压成 2 分钟摘要。

    每章只讲该段时间里的剧情（章内按时间顺序一场戏一场戏推进），
    章与章之间传上一章结尾保证连贯；某章产出不足目标的 55% 就按集对半重写，
    避免模型偷懒把几集压成一句。
    """
    transcript = copy.deepcopy(transcript)
    chapters = build_full_chapters(project.get("materials") or [], transcript)
    if not chapters:
        return None, []
    no_dialogue = str(config.get("subtitleMode") or "auto").lower() == "none"
    bible = build_character_bible(project, transcript, out)
    bible_text = bible_block(bible)
    emit(
        phase="script",
        progress=45,
        message=(
            f"长剧全解说：{len(chapters)} 章按集顺序讲完"
            f"（目标 {target_chars} 字 ≈ {target_chars / max(0.1, DRAMA_EFFECTIVE_CPS) / 60:.1f} 分钟）"
        ),
    )
    title: str | None = None
    lines: list[dict] = []
    chapter_spans: list[tuple[int, int]] = []
    state = {"tail": "", "done": 0}

    def run_chapter(chapter: dict, share: int, depth: int = 0) -> None:
        nonlocal title
        label = f"{chapter['index']}/{chapter['total']} 章（{chapter['episode_label']}）"
        prompt = build_drama_full_prompt(
            config, share, chapter,
            previous_tail=state["tail"], no_dialogue=no_dialogue,
            bible_text=bible_text, plot_text=plot_text, learning_text=learning_text,
        )
        try:
            part_title, part_lines = generate_script_part(
                prompt, share, model, label,
                system=system, reasoning_effort=effort, parser=parser,
            )
        except Exception as error:  # noqa: BLE001
            emit(phase="script", progress=47, message=f"文案{label}生成失败：{error}")
            return
        part_lines = part_lines or []
        got = text_chars(part_lines)
        # 产出太少 = 这一段剧情被压掉了。按集对半重写，宁可多两次请求也不许漏剧情。
        if got < share * DRAMA_FULL_MIN_RATIO and depth < 1:
            halves = split_chapter(chapter)
            if len(halves) == 2:
                emit(
                    phase="script",
                    progress=47,
                    message=f"{label} 只写了 {got} 字（目标 {share}），剧情被压掉，拆成上下半重写",
                )
                run_chapter(halves[0], max(120, share // 2), depth + 1)
                run_chapter(halves[1], max(120, share - share // 2), depth + 1)
                return
        if not part_lines:
            emit(phase="script", progress=47, message=f"文案{label}为空，跳过")
            return
        if part_title and not title:
            title = part_title
        lines.extend(part_lines)
        state["tail"] = " ".join(str(line.get("text") or "") for line in part_lines[-2:]).strip()
        state["done"] += 1
        emit(
            phase="script",
            progress=46 + int(10 * state["done"] / max(1, len(chapters))),
            message=f"{label} 完成：{got} 字，累计 {text_chars(lines)} 字",
        )

    for chapter in chapters:
        start_index = len(lines)
        # 下单时先把模型的「习惯性超写」压掉，落点才在 20 分钟以内
        run_chapter(chapter, max(160, int(round(target_chars * chapter["ratio"] / DRAMA_FULL_OVERSHOOT))))
        chapter_spans.append((start_index, len(lines)))
    # 模型普遍超写 15–20%：裁回「按剧情推算」的目标，成片才不会被顶到接近 20 分钟
    cap = min(DRAMA_FULL_CHAR_CAP, int(round(target_chars * 1.02)))
    lines = _fix_relationship_terms(lines, bible)
    lines = _fit_film_cap(lines, chapter_spans, cap)
    lines = _unify_role_terms(lines)
    return title, lines


def _unify_role_terms(lines: list[dict]) -> list[dict]:
    """同一个角色被叫成「前男友」又「前女友」时统一成一个（观众会以为是两个人）。"""
    for major_form, minor_form in (("前男友", "前女友"),):
        major = sum(str(line.get("text") or "").count(major_form) for line in lines)
        minor = sum(str(line.get("text") or "").count(minor_form) for line in lines)
        if not major or not minor:
            continue
        if major < minor:
            major_form, minor_form, major, minor = minor_form, major_form, minor, major
        if major >= 3 * minor:
            for line in lines:
                line["text"] = str(line.get("text") or "").replace(minor_form, major_form)
            emit(phase="script", progress=57,
                 message=f"称谓统一：「{minor_form}」→「{major_form}」（{minor} 处）")
    return lines


def _fit_film_cap(lines: list[dict], chapter_spans: list[tuple[int, int]], cap_chars: int) -> list[dict]:
    """成片超过 20 分钟就把字数压回来，但按章等比压，保证剧情顺序和结局都在。

    只在超限时触发；每章内部优先丢掉最短的过渡句（「他愣住了」这类），
    保留带数字、带原声标记、带感叹/问号的句子。
    """
    total = text_chars(lines)
    if total <= cap_chars or not lines:
        return lines
    kept: list[dict] = []
    for start, end in chapter_spans:
        chunk = lines[start:end]
        if not chunk:
            continue
        # 按「字数」分配预算，不能按句数——按句数裁会优先留下长句，字数根本降不下来
        budget = text_chars(chunk) * cap_chars / total
        ranked = sorted(
            range(len(chunk)),
            key=lambda i: (
                1 if chunk[i].get("punch") else 0,
                len(str(chunk[i].get("text") or "")),
                1 if any(mark in str(chunk[i].get("text") or "") for mark in "？?！!") else 0,
            ),
            reverse=True,
        )
        chosen: list[int] = []
        used = 0.0
        for index in ranked:
            length = len(str(chunk[index].get("text") or ""))
            if used + length > budget:
                continue
            chosen.append(index)
            used += length
        kept.extend(chunk[i] for i in sorted(chosen))
    emit(
        phase="script",
        progress=57,
        message=f"成片超 20 分钟，按章等比压到 {text_chars(kept)} 字（原 {total} 字，保留全部章节与结局）",
    )
    return kept


def ai_script_lines(
    project: dict,
    config: dict,
    transcript_text: str,
    target_chars: int,
    transcript: list[dict] | None = None,
    out: Path | None = None,
    facts: str = "",
    plot_text: str = "",
    learning_text: str = "",
) -> tuple[str | None, list[dict]]:
    """分块（或单段）生成 AI 文案，highQuality 时阈值 600 且每段润色。"""
    limit = 600 if config.get("highQuality") else 900
    model = _slot_model(config, "copy")
    drama = bool(is_drama_viral(config) and _DRAMA_OK)
    system = DRAMA_SYSTEM_PROMPT if drama else None
    effort = str(config.get("reasoningEffort") or "none")
    parser = parse_drama_raw if drama else None
    names = [str(material.get("name") or "") for material in project.get("materials", [])]
    title: str | None = None
    lines: list[dict] = []
    source_seconds = materials_total_duration(project)
    # 多集剧：走「按集顺序讲完整部」的分章生成，不走 8 段式摘要结构
    if drama and transcript and is_full_story(source_seconds):
        return generate_full_story_lines(
            project, config, transcript, target_chars, model, system, effort, parser, out,
            plot_text=plot_text, learning_text=learning_text,
        )
    if target_chars > limit:
        parts = max(2, math.ceil(target_chars / limit))
        chunks = split_corpus(transcript_text, parts) if transcript_text else [""] * parts
        per_part = max(120, int(round(target_chars / len(chunks))))
        emit(phase="script", progress=45, message=f"分块生成文案：{len(chunks)} 段 × 约 {per_part} 字（阈值 {limit} 字）")
        previous_tail = ""
        for index, chunk in enumerate(chunks):
            label = f"第 {index + 1}/{len(chunks)} 段"
            prompt = build_script_prompt(
                config, per_part, chunk,
                part_index=index + 1, part_total=len(chunks),
                previous_tail=previous_tail, material_names=names, facts=facts,
                plot_text=plot_text, learning_text=learning_text,
            )
            try:
                part_title, part_lines = generate_script_part(
                    prompt, per_part, model, label,
                    system=system, reasoning_effort=effort, parser=parser,
                )
            except Exception as error:  # noqa: BLE001
                emit(phase="script", progress=47, message=f"文案{label}生成失败：{error}")
                continue
            if drama and part_lines:
                part_lines = assign_beats(part_lines, index + 1, len(chunks))
            if config.get("highQuality"):
                part_lines = polish_lines(part_lines, config, model, label, system=system, effort=effort)
            if part_title and not title:
                title = part_title
            lines.extend(part_lines)
            previous_tail = " ".join(str(line.get("text") or "") for line in part_lines[-2:]).strip()
            emit(
                phase="script",
                progress=46 + int(8 * (index + 1) / len(chunks)),
                message=f"分段文案 {index + 1}/{len(chunks)} 完成，累计 {text_chars(lines)} 字",
            )
        if not lines:
            raise RuntimeError("所有分段均未生成可用文案")
    else:
        prompt = build_script_prompt(config, target_chars, transcript_text, material_names=names,
                                     facts=facts, plot_text=plot_text, learning_text=learning_text)
        title, lines = generate_script_part(
            prompt, target_chars, model, "单段",
            system=system, reasoning_effort=effort, parser=parser,
        )
        if not lines:
            raise RuntimeError("模型未返回可用文案")
        if drama:
            lines = assign_beats(lines, 1, 1)
        if config.get("highQuality"):
            lines = polish_lines(lines, config, model, "单段", system=system, effort=effort)
    return title, lines


def script_stage(project: dict, transcript: list[dict], out: Path) -> dict:
    config = project.get("config", {})
    if config.get("sceneFirstMode"):
        import scene_first  # noqa: PLC0415
        return scene_first.script_stage(sys.modules[__name__], project, transcript, out)
    source_mode = str(config.get("sourceMode") or "auto").lower()
    target_chars, target_source = resolve_target_chars(project)
    # 文案时长估算要跟实际语速一致（短剧爆款档带 atempo，否则提示的时长会偏长 40%）
    cps = CHARS_PER_SECOND
    if is_drama_viral(config) and _DRAMA_OK:
        cps = CHARS_PER_SECOND  # 不做变速：语速恒为常量，估算与实际一致
    emit(
        phase="script",
        progress=45,
        message=f"生成解说文案（目标 {target_chars} 字，预计时长 ~{target_chars / cps:.0f}s）",
    )

    corpus = []
    for item in transcript:
        for segment in item.get("segments", []):
            if segment.get("text"):
                corpus.append(segment["text"])
    transcript_text = "\n".join(corpus)
    if len(transcript_text) > 24000:
        transcript_text = transcript_text[:24000]

    # 人物关系/事实清单：先让模型从台词里提取「谁对谁做了什么」，再注入文案 prompt
    facts = ""
    characters: list[dict] = []
    if transcript_text.strip():
        background = str(config.get("videoBackground") or "").strip()
        if background and config.get("factCheck", True):
            facts = background
        if config.get("characterAnalysis", False):
            try:
                emit(phase="script", progress=44, message="分析人物关系与关键事实…")
                auto_facts = analyze_character_facts(config, transcript_text, _slot_model(config, "plot"))
                if auto_facts:
                    facts = (facts + "\n" + auto_facts).strip()
                    emit(phase="script", progress=44, message="人物关系已提取并纳入文案约束")
            except Exception as error:  # noqa: BLE001
                emit(phase="script", progress=44, message=f"人物关系分析失败（忽略）：{error}")
        if config.get("roleTags", True):
            try:
                chars_cache = out / "characters.json"
                char_fp = hashlib.sha1(
                    (transcript_text[:12000] + "\u0000" + str(config.get("videoBackground") or ""))
                    .encode("utf-8", "ignore")
                ).hexdigest()
                cached_chars: list[dict] = []
                if chars_cache.exists() and not config.get("forceCharacters"):
                    try:
                        raw = json.loads(chars_cache.read_text("utf-8"))
                        if isinstance(raw, dict) and raw.get("fingerprint") == char_fp:
                            cached_chars = raw.get("characters") or []
                        elif isinstance(raw, list) and raw:
                            # 旧格式（裸列表）：当作可用缓存，补指纹后继续用
                            cached_chars = raw
                            chars_cache.write_text(
                                json.dumps({"fingerprint": char_fp, "characters": raw},
                                           ensure_ascii=False, indent=1), "utf-8")
                    except Exception:  # noqa: BLE001
                        cached_chars = []
                if cached_chars:
                    characters = cached_chars
                    emit(phase="script", progress=44,
                         message=f"角色表复用（台词未变，{len(characters)} 人；forceCharacters 可重算）")
                else:
                    characters = analyze_characters(config, transcript_text, _slot_model(config, "plot"))
                    chars_cache.write_text(
                        json.dumps({"fingerprint": char_fp, "characters": characters},
                                   ensure_ascii=False, indent=1), "utf-8")
                block = character_prompt_block(characters)
                if block:
                    facts = (facts + "\n" + block).strip()
                    names = "、".join(item.get("name", "") for item in characters if item.get("name"))
                    emit(phase="script", progress=44, message=f"角色表：{names}")
            except Exception as error:  # noqa: BLE001
                emit(phase="script", progress=44, message=f"角色表分析失败（忽略）：{error}")

    # 剧情卡：短剧档先把「谁是谁、谁给了谁什么」钉死，再让模型动笔。
    # 失败/为空都只降级，prompt 退回旧行为，绝不让出片卡在识别上。
    plot_text = ""
    card: dict = {}
    if _PLOT_OK and is_short_drama_style(config) and transcript:
        try:
            emit(phase="script", progress=44, message="剧情识别：核对人物、事件与财产方向…")
            card = build_plot_card(
                project,
                transcript,
                out,
                _slot_model(config, "plot"),
                gateway_chat,
            )
            # 用户写的剧情硬事实优先级最高：模型识别错了也按用户设定改
            overrides = parse_fact_overrides(str(config.get("factOverrides") or ""))
            if overrides:
                card = merge_fact_overrides(card, overrides)
                emit(phase="script", progress=44,
                     message=f"剧情硬事实：用户设定 {len(overrides)} 条，已覆盖识别结果")
            if card_is_empty(card):
                emit(phase="script", progress=44, message="剧情卡为空，按通用规则写")
            else:
                plot_text = plot_block(card)
                emit(
                    phase="script",
                    progress=44,
                    message=(
                        f"剧情卡：{len(card['characters'])} 人 / {len(card['relations'])} 关系 / "
                        f"{len(card['events'])} 事件，已注入文案约束"
                    ),
                )
        except Exception as error:  # noqa: BLE001
            emit(phase="script", progress=44, message=f"剧情识别失败（忽略）：{error}")

    title: str | None = None
    source = "ai"
    locked = str(config.get("lockedScript") or "").strip()
    if locked:
        lines = [{"text": line.strip()} for line in locked.splitlines() if line.strip()]
        source = "locked"
        title = project.get("name")
        emit(phase="script", progress=55, message=f"使用锁定文案（{len(lines)} 句，不再让模型改写）")
    elif source_mode == "custom":
        lines = custom_script_lines(config)
        if not lines:
            emit(phase="script", progress=46, message="自定义文案为空，回退为 AI 生成")
            source_mode = "auto"
        else:
            source = "custom"
            title = project.get("name")
            emit(phase="script", progress=55, message=f"使用自定义文案（{len(lines)} 句）")
    if source not in ("custom", "locked"):
        try:
            title, lines = ai_script_lines(project, config, transcript_text, target_chars, transcript,
                                           out, facts=facts, plot_text=plot_text,
                                           learning_text=learning_block())
            # 全解说长剧档：分章生成已经保证覆盖全剧，再走「超长就裁句」会把结局砍掉
            if not (is_drama_viral(config) and _DRAMA_OK
                    and is_full_story(materials_total_duration(project))):
                lines = enforce_target(lines, target_chars, transcript_text, _slot_model(config, "copy"), config)
            source = "ai"
        except Exception as error:  # noqa: BLE001
            emit(phase="script", progress=48, message=f"AI 文案失败：{error}")
            lines = transcript_fallback_lines(transcript, target_chars)
            fallback_chars = text_chars(lines)
            emit(phase="script", progress=49, message=f"AI 文案失败，已用转写原文兜底（{fallback_chars} 字）")
            if lines and fallback_chars > int(round(target_chars * 1.3)):
                lines = trim_lines(lines, int(round(target_chars * 1.3)))
            source = "fallback"

    if not lines:
        raise RuntimeError(
            "文案为空：AI 未产出内容，且没有可用的转写兜底文本"
            f"（sourceMode={source_mode}, subtitleMode={config.get('subtitleMode')}，"
            "请检查网关或改用自定义文案）"
        )
    lines, hits = safety_filter(lines, config)
    # 密度换算成秒：一句需要的旁白时间 = 字数 / 有效语速；超过「单句可承载上限」就按标点拆开，
    # 免得匹配阶段出现「52 字塞进 6 秒画面」（NarratoAI 的 字数/5=秒数 同一条口径）。
    if is_drama_viral(config) and _DRAMA_OK:
        # 解说一律原速：任何 atempo 都会改变音频长度，导致时间轴与成片时长不准
        tempo_for_density = 1.0
        lines, split_count = balance_density(
            lines,
            cps=CHARS_PER_SECOND * tempo_for_density,
            hard_seconds=float(config.get("lineHardSeconds") or 5.0),
        )
        if split_count:
            emit(phase="script", progress=53,
                 message=f"密度校验：{split_count} 句超过单句承载时长，已按标点拆开（共 {len(lines)} 句）")
    if config.get("safetyReview"):
        emit(phase="script", progress=54, message=f"安全审查：命中 {hits} 处敏感词，已替换为 …")
    if source in ("ai", "fallback", "locked") and lines:
        # 按语义重新分段：一条字幕=一个完整语义单元，避免一句话被拆到两条字幕/两个画面
        per_line = subtitle_per_line_chars(config)
        before = len(lines)
        lines = resegment_script_lines(lines, max_chars=200)
        if len(lines) != before:
            emit(phase="script", progress=55, message=f"文案按语义分段：{before} 句 → {len(lines)} 条字幕")
        # 剧本术语 → 身份称呼（「男配承认知道」这种不能进成片）
        lines, term_fixes = sanitize_role_terms(lines, characters)
        if term_fixes:
            emit(phase="script", progress=55,
                 message=f"角色术语归位：{term_fixes} 处（男配/女主 → 身份称呼）")
        # 剧情卡硬事实：谁等 / 谁道歉 / 谁把谁带回家 / 房车存款归谁（台词已经换算成角色）
        if card:
            lines, fact_fixes = apply_key_facts(lines, card, characters)
            if fact_fixes:
                emit(phase="script", progress=55, message=f"硬事实校验：修正 {fact_fixes} 句主语（等/道歉/归属）")
        # 动作主体必须和关系自洽：妻子的前男友不会被丈夫接回自己家
        lines, actor_fixes = fix_actor_consistency(
            lines, characters, enabled=not bool(config.get("relaxActorLogic")))
        if actor_fixes:
            emit(phase="script", progress=55, message=f"动作主体修正：{actor_fixes} 句（谁做的写反了）")
        # 财产方向按剧情卡核对：净身出户写反就换主体
        if card:
            lines, asset_fixes = audit_asset_lines(lines, card)
            if asset_fixes:
                emit(phase="script", progress=55, message=f"财产方向校验：修正 {asset_fixes} 处主语")
        if characters:
            lines = apply_character_names(
                lines, characters, keep_identity=int(config.get("openByRelationLines") or 0))
        else:
            lines = clarify_relationship_terms(lines)
        if characters:
            named = sum(str(item.get("text") or "").count(str(c.get("name") or "")) for c in characters)
            roles = sum(str(item.get("text") or "").count(label)
                        for item in lines for label in ("丈夫", "妻子", "前男友", "男人", "女人"))
            pronouns = sum(str(item.get("text") or "").count(word) for item in lines for word in ("他", "她"))
            if named or roles or pronouns:
                emit(phase="script", progress=55,
                     message=f"称呼占比：人名 {named} ｜ 角色 {roles} ｜ 代词 {pronouns}（目标 人名>角色>代词）")
        if facts and config.get("factCheck", True):
            checked = fact_check_lines(lines, facts, config, _slot_model(config, "copy"))
            if checked and len(checked) == len(lines):
                changed = sum(1 for old, new in zip(lines, checked) if old.get("text") != new.get("text"))
                lines = checked
                if changed:
                    emit(phase="script", progress=55, message=f"人物事实校验：修正 {changed} 句（主语/关系）")
        if characters:
            lines = apply_character_names(
                lines, characters, keep_identity=int(config.get("openByRelationLines") or 0))
            lines = soften_character_names(lines, characters)
        # 用户填写的硬事实优先：直接纠正「谁等了两个小时」这类模型反复写反的主语
        lines = enforce_known_facts(lines, str(config.get("videoBackground") or ""))
        # 命名替换叠加会产出「前男友前男友」「妻子许清宁许清宁」，最后统一压一遍
        lines, deduped = dedupe_repeats(lines)
        if deduped:
            emit(phase="script", progress=55, message=f"重复字块清理：{deduped} 处（前男友前男友 这类）")
        # 主语瘦身：中文流水句靠动作推进，相邻句不重复同一主语
        lines, thinned = thin_repeated_subjects(lines, characters)
        if thinned:
            emit(phase="script", progress=55, message=f"主语瘦身：{thinned} 句去掉重复主语（满仓说、满仓说 → 零主语）")
        # 名字 + 他/她 叠用：「许清宁她把杜鸣安他带回了家」→「许清宁把杜鸣安带回了家」
        lines, pronoun_fixed = fix_pronoun_duplication(lines, characters)
        if pronoun_fixed:
            emit(phase="script", progress=55,
                 message=f"人称叠用清理：{pronoun_fixed} 处（许清宁她 → 许清宁）")
        heads, total = subject_density(lines, characters)
        if total:
            emit(phase="script", progress=55,
                 message=f"主语密度：{heads}/{total} 句以主语开头（{heads * 100 // max(1, total)}%，目标 ≤50%）")
        # 短剧爆款档：再做一次硬拆短句（模型普遍写不到 20 字以内）
        if is_drama_viral(config) and _DRAMA_OK:
            # 先给「一口气写下来、没有标点」的流水句补标点：没有标点就硬拆，
            # 必然切在词中间（「…挪挪猪圈话说得客客气气」被切成「…挪挪」+「猪圈话说得…」）
            lines, punct_fixed = punctuate_runon_lines(lines, _slot_model(config, "copy"))
            if punct_fixed:
                emit(phase="script", progress=55,
                     message=f"补标点：{punct_fixed} 句流水句补上逗号（断句落到语义处）")
            before_split = len(lines)
            lines = split_long_lines(lines)
            if len(lines) != before_split:
                emit(phase="script", progress=55,
                     message=f"短句化：{before_split} 句 → {len(lines)} 句（每句 ≤20 字）")
            # 定向修复：确定性拆分之后仍不合格的句子，单独喂回模型重写（只替换命中行）
            lines, repaired = repair_overloaded_lines(
                lines,
                config,
                _slot_model(config, "copy"),
                cps=CHARS_PER_SECOND * tempo_for_density,
                hard_seconds=float(config.get("lineHardSeconds") or 5.0),
            )
            if repaired:
                emit(phase="script", progress=56,
                     message=f"定向修复：重写 {repaired} 句（超长 / 密度超载 / 同主语开场）")

    # 字数自动确认：按 skill 口径数一遍（字数 / 时长 / 偏差 / 超长句 / 极限词），超 15% 就地裁
    narration: dict = {}
    if lines:
        try:
            from skill_duanju import wordcount as _skill_words
            target_seconds = float(target_chars) / max(0.1, cps)
            narration = _skill_words.verify(_skill_words.lines_text(lines), target_seconds, cps=cps)
            if narration.get("deviation", 0) > 0.15:
                keep = int(round(target_chars * 1.05))
                trimmed = trim_lines(lines, keep)
                if trimmed and len(trimmed) < len(lines):
                    lines = trimmed
                    narration = _skill_words.verify(_skill_words.lines_text(lines),
                                                    target_seconds, cps=cps)
                    emit(phase="script", progress=57,
                         message=f"字数自动确认：原稿超出目标，已裁到 {narration['chars']} 字")
            emit(phase="script", progress=57,
                 message=(f"字数自动确认：{narration['chars']} 字 ≈ {narration['seconds']:.0f}s"
                          f"（目标 {target_seconds:.0f}s，偏差 {narration['deviation']:+.0%}，"
                          f"{narration['cps']} 字/秒）"))
        except Exception as error:  # noqa: BLE001
            narration = {}
            emit(phase="script", progress=57, message=f"字数确认跳过（不影响出片）：{error}")

    result = {
        "title": compose_title(title, lines, config, project),
        "lines": lines,
        "characters": characters,
        "source": source,
        "targetChars": target_chars,
        "targetSource": target_source,
        "chars": text_chars(lines),
        "targetDuration": round(text_chars(lines) / cps, 1),
        "narration": narration,
        "safetyHits": hits,
    }
    # 短剧爆款档：每轮生成都和参考片对一次表，评分写盘（训练闭环的观测点）
    if is_drama_viral(config) and _DRAMA_OK:
        try:
            report = score_script(lines)
            result["styleReport"] = report
            (out / "style_report.json").write_text(
                json.dumps(report, ensure_ascii=False, indent=2), "utf-8"
            )
            weak = [name for name, item in report["dims"].items() if item["ratio"] < 0.8]
            emit(
                phase="script",
                progress=55,
                message=(
                    f"风格评分 {report['score']}/100（句均 {report['avgLine']} 字，"
                    f"推进词 {report['signalPer100']}/百字）"
                    + (f"；偏弱：{'、'.join(weak)}" if weak else "；各项达标")
                ),
            )
        except Exception as error:  # noqa: BLE001
            emit(phase="script", progress=55, message=f"风格评分失败（不影响成片）：{error}")
    (out / "script.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), "utf-8")
    emit(
        phase="script",
        progress=56,
        message=f"文案完成：{len(result['lines'])} 句 / {result['chars']} 字（目标 {target_chars} 字，预计时长 ~{result['chars'] / cps:.1f}s）",
    )
    return result


# ═══════════════════════════════════════════════════════════════════════════
# TTS
# ═══════════════════════════════════════════════════════════════════════════

TTS_GROUP_CHARS = 90      # 每段配音的字数上限（单句合成时仅作分组提示）
TTS_GROUP_SENTENCES = 1   # 逐句合成，句间固定留白（比 edge-tts 默认句尾停顿更可控）
SUBTITLE_SENTENCE_GAP = 0.18  # 句间留白（0.30 太断，用户反馈有卡顿感）
SUBTITLE_MIN_SHARE = 0.85     # 单条字幕最短显示时长


def _allocate_shares(weights: list[float], total: float, minimum: float) -> list[float]:
    """按权重分配时长，并保证每条不短于 minimum（不足时从其它条挪）。"""
    count = len(weights)
    if count == 0:
        return []
    if total <= minimum * count:
        return [round(total / count, 3)] * count
    shares = [0.0] * count
    remaining = set(range(count))
    budget = total
    while remaining:
        weight_sum = sum(weights[index] for index in remaining)
        fixed = False
        for index in list(remaining):
            share = budget * weights[index] / weight_sum if weight_sum else budget / len(remaining)
            if share < minimum:
                shares[index] = minimum
                budget -= minimum
                remaining.discard(index)
                fixed = True
                break
        if not fixed:
            for index in remaining:
                shares[index] = budget * weights[index] / weight_sum
            break
    return [round(share, 3) for share in shares]


def _group_tts_sentences(lines: list[dict]) -> list[list[tuple[int, str]]]:
    """把句子按字数/条数分组，合成一段连贯配音（减少逐句之间的静音）。"""
    groups: list[list[tuple[int, str]]] = []
    current: list[tuple[int, str]] = []
    chars = 0
    for index, line in enumerate(lines):
        text = str(line.get("text") or "").strip()
        if not text:
            continue
        if current and (chars + len(text) > TTS_GROUP_CHARS or len(current) >= TTS_GROUP_SENTENCES):
            groups.append(current)
            current = []
            chars = 0
        current.append((index, text))
        chars += len(text)
    if current:
        groups.append(current)
    return groups


TTS_SAMPLE_RATE = 44100
TTS_TAIL_KEEP = 0.10     # 能量落下去后，再多保留这么久的自然尾音（避免字尾被削平）
TTS_HEAD_KEEP = 0.04     # 起音前保留的气口
TTS_FADE_OUT = 0.012     # 收尾淡出，避免硬切出「咔」的一声


def _decode_audio_mono(path: Path, rate: int = TTS_SAMPLE_RATE):
    """解码成 float32 单声道 numpy 数组（-1..1）。"""
    import av  # 局部导入：只有配音阶段用得到
    import numpy as np

    container = av.open(str(path))
    stream = container.streams.audio[0]
    resampler = av.AudioResampler(format="s16", layout="mono", rate=rate)
    chunks = []
    for frame in container.decode(stream):
        for resampled in resampler.resample(frame):
            chunks.append(resampled.to_ndarray())
    container.close()
    if not chunks:
        return np.zeros(0, dtype="float32")
    return np.concatenate(chunks, axis=1).reshape(-1).astype("float32") / 32768.0




def _tts_audio_ok(path: Path, min_db: float = -45.0) -> bool:
    """配音文件是否真的有声音（解码成功且不是静音）。"""
    audio = _decode_audio_mono(path, TTS_SAMPLE_RATE)
    if audio is None or getattr(audio, "size", 0) == 0:
        return False
    try:
        import numpy as np  # noqa: PLC0415

        peak = float(np.abs(audio).max())
        return peak > 10 ** (min_db / 20.0)
    except Exception:  # noqa: BLE001
        db = measure_loudness(str(path))
        return db is not None and db > min_db

def _trim_silence(src: Path, dst: Path, tempo: float = 1.0, pad: float | None = None) -> None:
    """裁掉首尾静音并补留白。

    2026-11-06 实测：原来用 `silenceremove` 反向裁尾，会把最后一个字的语音一起切掉
    ——一段 1.70s 才念完的句子被裁到 1.38s，砍掉 0.32s 真语音且切口很响，
    听感就是「最后一个字没说完就跳下一句」。改成按能量自己找语音边界：
    取最后一个能量高于阈值的 10ms 窗口，再多留 TTS_TAIL_KEEP 秒自然尾音，末尾淡出，然后补留白。

    tempo≠1 时才走 ffmpeg（atempo 只在 0.5–2.0 有效）；短剧档 tempo=1，全程走精确路径。
    """
    import wave

    import numpy as np

    pad_dur = SUBTITLE_SENTENCE_GAP if pad is None else max(0.0, float(pad))
    rate = TTS_SAMPLE_RATE
    audio = _decode_audio_mono(src, rate)
    if audio.size == 0:
        _silence_wav(dst, pad_dur)
        return

    window = int(rate * 0.01)
    count = max(1, audio.size // window)
    energy = np.abs(audio[: count * window]).reshape(count, window).max(axis=1)
    loud = np.where(energy > 0.006)[0]          # ≈ -44dB
    if loud.size:
        start = max(0, int(loud[0] * window - TTS_HEAD_KEEP * rate))
        end = min(audio.size, int((loud[-1] + 1) * window + TTS_TAIL_KEEP * rate))
    else:
        start, end = 0, audio.size

    piece = audio[start:end].copy()
    fade = min(int(TTS_FADE_OUT * rate), piece.size)
    if fade > 0:
        piece[-fade:] *= np.linspace(1.0, 0.0, fade, dtype="float32")

    pcm = np.concatenate([piece, np.zeros(int(round(pad_dur * rate)), dtype="float32")])
    stereo = np.repeat((np.clip(pcm, -1.0, 1.0) * 32767.0).astype("<i2")[:, None], 2, axis=1)

    if abs(tempo - 1.0) > 0.01:
        tmp = dst.with_suffix(".tmp.wav")
        with wave.open(str(tmp), "wb") as handle:
            handle.setnchannels(2)
            handle.setsampwidth(2)
            handle.setframerate(rate)
            handle.writeframes(stereo.tobytes())
        run([FFMPEG, "-y", "-i", str(tmp),
             "-af", f"atempo={max(0.5, min(2.0, tempo)):.3f},apad=pad_dur={pad_dur:.3f}",
             # 必须 PCM：这条分支原来写 aac，却用 .wav 命名 → 后面按 wav 解码失败，整条旁白变静音
             "-c:a", "pcm_s16le", "-ar", str(rate), "-ac", "2", str(dst)], timeout=300)
        tmp.unlink(missing_ok=True)
        return

    with wave.open(str(dst), "wb") as handle:
        handle.setnchannels(2)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(stereo.tobytes())




def _group_energy(path: Path, frame: float = 0.01) -> tuple[list[float], float]:
    """返回 (每帧能量列表, 帧长)。用于把切点吸附到静音处。"""
    import numpy as np  # noqa: PLC0415

    try:
        proc = run_capture([FFMPEG, "-v", "error", "-i", str(path), "-f", "s16le",
                            "-ac", "1", "-ar", "16000", "-"], timeout=600)
        data = np.frombuffer(proc, dtype=np.int16).astype(np.float32) / 32768.0
    except Exception:  # noqa: BLE001
        return [], frame
    step = max(1, int(16000 * frame))
    count = data.size // step
    if count <= 0:
        return [], frame
    energy = np.abs(data[: count * step]).reshape(count, step).max(axis=1).tolist()
    return energy, frame


def _snap_boundaries(energy: list[float], frame: float, rough: list[float],
                     window: float = 0.35) -> list[float]:
    """把每个粗略切点吸附到 ±window 内能量最低的帧，保持单调。"""
    if not energy:
        return rough
    span = int(window / frame)
    snapped = [rough[0]]
    for point in rough[1:-1]:
        center = int(point / frame)
        lo = max(1, center - span)
        hi = min(len(energy) - 1, center + span)
        best_index, best_value = center, None
        for index in range(lo, hi + 1):
            value = energy[index]
            if best_value is None or value < best_value:
                best_index, best_value = index, value
        position = best_index * frame
        snapped.append(max(snapped[-1] + 0.15, position))
    snapped.append(rough[-1])
    return snapped

def tts_stage(project: dict, script: dict, work: Path, out: Path) -> list[dict]:
    """按段落合成连贯配音，再按标点拆成单行字幕 cues（首尾标点已去掉）。"""
    if (project.get("config") or {}).get("sceneFirstMode"):
        import scene_first  # noqa: PLC0415
        return scene_first.tts_stage(sys.modules[__name__], project, script, work, out)
    import asyncio

    try:
        import edge_tts
    except Exception as error:  # noqa: BLE001
        raise RuntimeError(f"未安装 edge-tts（{error}）") from error

    config = project.get("config", {})
    # 音色克隆：开启且服务在线才用，任何异常都回落 edge-tts
    try:
        from voice_clone import clone_available, synthesize as clone_synthesize
    except Exception:  # noqa: BLE001
        clone_available = None  # type: ignore
        clone_synthesize = None  # type: ignore
    clone_ok, clone_why = (False, "未启用")
    if clone_available is not None:
        try:
            clone_ok, clone_why = clone_available(config)
        except Exception as error:  # noqa: BLE001
            clone_ok, clone_why = False, f"{type(error).__name__}"
    if (config.get("voiceClone") or {}).get("enabled") and not clone_ok:
        raise RuntimeError(f"克隆服务不可用：{clone_why}。如需在线配音，请先关闭音色克隆。")
    print(json.dumps({"phase": "tts", "voiceClone": {"enabled": bool((config.get("voiceClone") or {}).get("enabled")),
                                                     "ok": clone_ok, "why": clone_why}},
                     ensure_ascii=False), flush=True)
    voice = str(config.get("voice") or "zh-CN-XiaoxiaoNeural")
    # 不做变速：TTS 一律原速合成，这样「字数 ÷ 4.5」才等于真实时长
    rate = "+0%"
    pitch = str(config.get("pitch") or "+0Hz")
    volume = str(config.get("volume") or "+0%")
    lines = script.get("lines", [])
    if not lines:
        raise RuntimeError("文案为空，无法合成配音")
    concurrency = max(1, min(4, int(config.get("ttsConcurrency") or 3)))
    silent_count = 0

    # 后期变速（atempo）：短剧爆款档默认 1.18，叠 TTS 自身 rate 逼近参考片语速
    # 解说速度已下线：统一 1.0，避免 atempo 改变音频长度导致时间轴错位
    tempo = 1.0 or float(config.get("narrationTempo") or 0) or (
        DRAMA_TEMPO if (is_drama_viral(config) and _DRAMA_OK) else 1.0
    )
    tempo = max(0.8, min(1.6, tempo))
    effective_cps = CHARS_PER_SECOND * tempo
    # 句间停顿：短剧档放大到 0.45s。短句多，0.30s 会「话赶话」连成一串。
    line_pause = float(config.get("linePause") or 0) or (
        DRAMA_LINE_PAUSE if (is_drama_viral(config) and _DRAMA_OK) else SUBTITLE_SENTENCE_GAP
    )
    line_pause = max(0.0, min(0.6, line_pause))

    def estimate(text: str) -> float:
        return max(0.6, len(text) / effective_cps)

    groups = _group_tts_sentences(lines)
    if not groups:
        raise RuntimeError("文案为空，无法合成配音")

    async def synth_group(group: list[tuple[int, str]], index: int) -> tuple[int, Path]:
        nonlocal silent_count
        # 句子之间保留句号（自然停顿），避免解说太紧凑；段内不再额外插入静音
        spoken = "。".join(text.strip().rstrip("。！？!?…，,") for _, text in group).strip() + "。"
        raw = work / f"tts_{index:03d}.mp3"
        last_error: Exception | None = None
        retry_delays = (1.0, 2.0, 4.0, 8.0, 12.0, 16.0, 20.0)
        for attempt in range(len(retry_delays) + 1):
            async with semaphore:
                try:
                    if clone_ok and clone_synthesize is not None:
                        ok_clone, detail = await asyncio.to_thread(
                            clone_synthesize, spoken, str(raw), config
                        )
                        if ok_clone:
                            if _tts_audio_ok(raw):
                                return index, raw
                            detail = "克隆服务返回的音频无声或无法解码"
                        raise RuntimeError(f"克隆配音失败：{detail}")
                    communicate = edge_tts.Communicate(spoken, voice, rate=rate, pitch=pitch, volume=volume)
                    with raw.open("wb") as handle:
                        async for chunk in communicate.stream():
                            if chunk["type"] == "audio":
                                handle.write(chunk["data"])
                    if raw.exists() and raw.stat().st_size > 0:
                        trimmed = work / f"tts_{index:03d}.wav"
                        _trim_silence(raw, trimmed, tempo, line_pause)
                        if not _tts_audio_ok(trimmed):
                            raise RuntimeError(f"合成结果无声（{trimmed.name}）")
                        return index, trimmed
                    last_error = RuntimeError("合成结果为空")
                except Exception as error:  # noqa: BLE001
                    last_error = error
            if attempt < len(retry_delays):
                await asyncio.sleep(retry_delays[attempt] * (0.85 + random.random() * 0.3))
        silent = estimate(spoken)
        file = work / f"tts_{index:03d}.m4a"
        try:
            run([FFMPEG, "-y", "-f", "lavfi", "-i", "anullsrc=r=24000:cl=mono",
                 "-t", f"{silent:.2f}", "-c:a", "aac", str(file)], timeout=120)
            silent_count += 1
            emit(phase="tts", progress=60, message=f"警告：第 {index + 1} 段配音失败，已用静音占位（{last_error}）")
            return index, file
        except Exception as error:  # noqa: BLE001
            raise RuntimeError(f"第 {index + 1} 段配音失败且静音占位失败（{last_error} / {error}）") from error

    async def run_all() -> dict[int, Path]:
        tasks = [asyncio.create_task(synth_group(group, index)) for index, group in enumerate(groups)]
        results: dict[int, Path] = {}
        total_tasks = len(tasks)
        step = max(1, total_tasks // 5)
        done = 0
        for future in asyncio.as_completed(tasks):
            index, file = await future
            results[index] = file
            done += 1
            if done % step == 0 or done == total_tasks:
                emit(phase="tts", progress=55 + int(10 * done / max(1, total_tasks)),
                     message=f"配音 {done}/{total_tasks} 段")
        return results

    semaphore = asyncio.Semaphore(concurrency)
    emit(phase="tts", progress=55,
         message=f"合成连贯配音（{voice}，{len(groups)} 段 / {len(lines)} 句，并发 {concurrency}）")
    files = asyncio.run(run_all())

    def probe_group(index: int, text: str) -> tuple[int, float]:
        try:
            duration = probe(str(files[index]))["duration"]
        except Exception:
            duration = 0.0
        return index, duration if duration > 0 else estimate(text)

    group_texts = ["。".join(text.strip().rstrip("。！？!?…，,") for _, text in group) + "。" for group in groups]
    with ThreadPoolExecutor(max_workers=min(8, len(groups))) as pool:
        durations = dict(pool.map(lambda pair: probe_group(*pair), list(enumerate(group_texts))))

    cues: list[dict] = []
    cursor = 0.0
    for group_index, group in enumerate(groups):
        duration = max(0.4, durations.get(group_index) or 0.4)
        clauses: list[tuple[int, str]] = []
        for sentence_index, sentence in group:
            for clause in split_subtitle_clauses(sentence):
                clauses.append((sentence_index, clause))
        if not clauses:
            continue
        # 单句：字幕占「句长 - 句间留白」，留白段不显示字幕（音频里已是静音）
        visible = max(0.6, duration - line_pause)
        weights = [max(1.0, len(clause) + 0.6) for _, clause in clauses]
        minimum = min(SUBTITLE_MIN_SHARE, visible / max(1, len(clauses)))
        shares = _allocate_shares(weights, visible, minimum)
        # 用实际音频能量把切点吸到静音处（按字数比例切会切到字中间）
        energy, frame = _group_energy(files[group_index])
        rough = [0.0]
        acc = 0.0
        for share in shares[:-1]:
            acc += share
            rough.append(acc)
        rough.append(visible)
        edges = _snap_boundaries(energy, frame, rough) if energy else rough
        shares = [max(0.15, edges[i + 1] - edges[i]) for i in range(len(edges) - 1)]
        offset = 0.0
        group_first_index = len(cues)
        for position, (sentence_index, clause) in enumerate(clauses):
            share = shares[position]
            punch = bool(lines[sentence_index].get("punch")) if sentence_index < len(lines) else False
            cues.append({
                "index": len(cues),
                "text": clause,
                "sentence": sentence_index,
                "punch": punch,
                "file": files[group_index].name,
                "offsetInFile": round(offset, 3),
                "start": round(cursor, 3),
                "duration": round(share, 3),
                "end": round(cursor + share, 3),
            })
            offset += share
            cursor += share
        # 句尾留白：**必须并到本句最后一条字幕的时长里**。
        # 以前只把 cursor 往前推、不改 cue.duration，而 build_voice_track 是按
        # cue.duration 从段落音轨里切片拼的 —— 留白直接被切掉，成片里听不到任何停顿，
        # 一长串短句连读就是「话赶话」。并进来之后音频、时间轴、字幕三者才一致。
        tail = max(0.0, duration - visible)
        if tail > 0 and cues and len(cues) > group_first_index:
            last = cues[-1]
            last["duration"] = round(float(last["duration"]) + tail, 3)
            last["end"] = round(float(last["start"]) + float(last["duration"]), 3)
        offset += tail
        cursor += tail

    total = round(cursor, 3)
    (out / "cues.json").write_text(
        json.dumps({"cues": cues, "total": total, "groups": len(groups), "silentPlaceholders": silent_count},
                   ensure_ascii=False, indent=1),
        "utf-8",
    )
    emit(phase="tts", progress=70, message=f"配音完成：{len(groups)} 段连贯旁白 / {len(cues)} 条单行字幕，总时长 {total:.1f}s")
    return cues


# ═══════════════════════════════════════════════════════════════════════════
# 字幕
# ═══════════════════════════════════════════════════════════════════════════

def ass_color(value) -> str:
    """#RRGGBB -> ASS &H00BBGGRR。"""
    raw = str(value or "").strip().lstrip("#")
    if len(raw) == 3:
        raw = "".join(char * 2 for char in raw)
    if not re.fullmatch(r"[0-9a-fA-F]{6}", raw):
        raw = "FFFFFF"
    return f"&H00{raw[4:6]}{raw[2:4]}{raw[0:2]}".upper()


def resolve_per_line(style: dict, width: int, height: int, font_size: int, margin_lr: int) -> int:
    """每行字数：优先 style.maxChars，0/缺省时按画布自动（横屏 18 / 竖屏 9）。"""
    configured = int(style.get("maxChars") or 0)
    fit = max(6, int((width - 2 * margin_lr) / max(1, font_size)))
    auto = 18 if width >= height else 9
    wanted = configured if configured > 0 else auto
    return max(4, min(wanted, max(4, fit)))


def bilingual_source_map(edl: list[dict], transcript: list[dict]) -> dict[int, str]:
    """按 EDL 的素材时间窗口，取时间重叠最近的转写段作为字幕第二行。"""
    by_path: dict[str, list[dict]] = {}
    for item in transcript:
        by_path.setdefault(str(item.get("path") or ""), []).extend(item.get("segments", []))
    sources: dict[int, str] = {}
    for entry in edl:
        if entry.get("kind") != "narration" or entry.get("cue") is None:
            continue
        segments = by_path.get(str(entry.get("material") or ""), [])
        start = float(entry.get("start") or 0)
        end = start + float(entry.get("duration") or 0)
        picked = [seg for seg in segments if float(seg.get("end") or 0) > start and float(seg.get("start") or 0) < end]
        if not picked and segments:
            nearest = min(segments, key=lambda seg: abs(float(seg.get("start") or 0) - start))
            picked = [nearest]
        text = " ".join(str(seg.get("text") or "").strip() for seg in picked).strip()
        if text:
            sources[int(entry["cue"])] = text
    return sources


def _bilingual_text(translated: str, source: str, per_line: int) -> str:
    if not source:
        return translated
    src = re.sub(r"\s+", " ", source).strip()
    if len(src) > per_line:
        src = src[:per_line] + "…"
    return f"{translated}\\N{src}"


def resolve_mask_region(style: dict, width: int, height: int) -> dict | None:
    """兜底打码带：仅在自动检测失败时使用（按字幕行的紧范围，不再用大色块）。

    auto = top 0.655 / height 0.09（约 65.5%–74.5%，只覆盖一行字幕）；
    lower = 0.72 / 0.10；custom 用 maskTop/maskHeight。比例 clamp 0.3–0.95 / 0.06–0.35。
    """
    if not style or not style.get("maskOriginal"):
        return None
    mode = str(style.get("maskMode") or "blur").lower()
    if mode not in ("mosaic", "blur"):
        mode = "blur"
    region = str(style.get("maskRegion") or "auto").lower()
    if region == "custom":
        try:
            top = float(style.get("maskTop") if style.get("maskTop") is not None else 0.60)
        except (TypeError, ValueError):
            top = 0.60
        try:
            ratio = float(style.get("maskHeight") if style.get("maskHeight") is not None else 0.22)
        except (TypeError, ValueError):
            ratio = 0.22
    else:
        top, ratio = MASK_REGION_PRESETS.get(region, MASK_REGION_PRESETS["auto"])
    top = max(MASK_TOP_RANGE[0], min(MASK_TOP_RANGE[1], top))
    ratio = max(MASK_HEIGHT_RANGE[0], min(MASK_HEIGHT_RANGE[1], ratio))
    try:
        inset = float(style.get("maskInsetX") if style.get("maskInsetX") is not None else 0.06)
    except (TypeError, ValueError):
        inset = 0.06
    inset = max(0.0, min(0.20, inset))
    y = int(round(height * top))
    h = int(round(height * ratio))
    x = int(round(width * inset))
    # yuv420p 裁剪/叠加保持偶数坐标与偶数宽高
    y = max(0, min(height - 2, y - (y % 2)))
    h = max(2, min(height - y, h - (h % 2)))
    x = max(0, min(width - 2, x - (x % 2)))
    w = max(2, min(width - x, (width - 2 * x) - ((width - 2 * x) % 2)))
    return {"x": x, "y": y, "w": w, "h": h, "mode": mode, "top": top, "height": ratio, "insetX": inset}


# ── 原片硬字幕自动定位（只模糊字幕本身，不糊大色块） ───────────────────────────
MASK_DETECT = {"out_w": 270, "out_h": 480, "frames": 8, "roi_top": 0.54, "roi_bottom": 0.92}


def _sample_gray_frames(material: str, start: float, duration: float) -> list:
    """用 ffmpeg 抽 N 张低分辨率灰度图（numpy 数组）；失败返回空列表。"""
    try:
        import numpy as np
    except Exception:  # noqa: BLE001
        return []
    out_w, out_h = MASK_DETECT["out_w"], MASK_DETECT["out_h"]
    span = max(0.4, float(duration))
    # 约 1.5 帧/秒（最少 6、最多 20 帧）：字幕行通常持续 >=0.8 秒，避免段内某句字幕被抽漏
    count = max(6, min(20, int(math.ceil(span * 1.5))))
    vf = f"fps={count}/{span:.3f},scale={out_w}:{out_h},format=gray"
    cmd = [
        FFMPEG, "-v", "error",
        "-ss", f"{max(0.0, float(start)):.3f}", "-t", f"{span:.3f}",
        "-i", material, "-vf", vf, "-f", "rawvideo", "-",
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=90, creationflags=_NO_WINDOW)
    except Exception:  # noqa: BLE001
        return []
    if proc.returncode != 0:
        return []
    frame_size = out_w * out_h
    total = len(proc.stdout) // frame_size
    if total < 1:
        return []
    data = np.frombuffer(proc.stdout[: total * frame_size], dtype=np.uint8)
    return list(data.reshape(total, out_h, out_w))


def _subtitle_box_valid(box, out_w: int, out_h: int) -> bool:
    """过滤误检：字幕行是扁宽亮字，排除细小高光、竖向亮物和大块亮面。"""
    if not box:
        return False
    left, top, right, bottom = box
    height_px = bottom - top + 1
    width_px = right - left + 1
    if height_px < max(5, int(round(out_h * 0.012))) or height_px > int(round(out_h * 0.050)):
        return False
    if width_px < max(8, int(out_w * 0.10)) or width_px > int(out_w * 0.96):
        return False
    if width_px < height_px * 1.5:
        return False
    return True


def _detect_subtitle_box(frame) -> tuple[int, int, int, int] | None:
    """在单帧里定位白色硬字幕行，返回 (left, top, right, bottom)（检测图坐标）。"""
    try:
        import numpy as np
    except Exception:  # noqa: BLE001
        return None
    out_h, out_w = frame.shape[0], frame.shape[1]
    roi_top = int(out_h * MASK_DETECT["roi_top"])
    roi_bottom = int(out_h * MASK_DETECT["roi_bottom"])
    roi = frame[roi_top:roi_bottom, :].astype(np.int16)
    if roi.size == 0:
        return None
    bright = roi >= 190
    gy = np.abs(np.diff(roi, axis=0, prepend=roi[:1, :]))
    gx = np.abs(np.diff(roi, axis=1, prepend=roi[:, :1]))
    text = bright & ((gy + gx) >= 55)
    if int(text.sum()) < 25:
        return None
    rows = text.sum(axis=1)
    hot = np.where(rows >= max(4, int(out_w * 0.012)))[0]
    if hot.size < 2:
        return None
    # 连续行分组，取边缘像素最多的一组（字幕通常一行；多行时取最高分组）
    groups: list[tuple[int, int]] = []
    group_start = group_prev = int(hot[0])
    for value in hot[1:]:
        value = int(value)
        if value - group_prev <= 2:
            group_prev = value
            continue
        groups.append((group_start, group_prev))
        group_start = group_prev = value
    groups.append((group_start, group_prev))
    best = None
    for top, bottom in groups:
        if bottom - top < 2:
            continue
        score = int(rows[top:bottom + 1].sum())
        if best is None or score > best[0]:
            best = (score, top, bottom)
    if best is None:
        return None
    _, top, bottom = best
    band = text[top:bottom + 1, :]
    cols = band.sum(axis=0)
    hot_cols = np.where(cols >= 1)[0]
    if hot_cols.size < 8:
        return None
    left = int(np.percentile(hot_cols, 1))
    right = int(np.percentile(hot_cols, 99))
    height_px = bottom - top + 1
    width_px = right - left + 1
    if height_px < max(5, int(round(out_h * 0.012))) or height_px > int(round(out_h * 0.050)):
        return None
    if width_px < max(8, int(out_w * 0.10)) or width_px > int(out_w * 0.96):
        return None
    if width_px < height_px * 1.5:
        return None
    center = (left + right) / 2.0
    if abs(center - out_w / 2.0) > out_w * 0.28:
        return None
    return left, roi_top + top, right, roi_top + bottom


def _pick_percentile(values: list, q: float):
    ordered = sorted(values)
    index = max(0, min(len(ordered) - 1, int(round((len(ordered) - 1) * q))))
    return ordered[index]


def _vertical_band_from_boxes(boxes: list, height: int) -> dict:
    """由同一字幕行的框计算紧贴字行的上下边界与字号参考。"""
    out_h = MASK_DETECT["out_h"]
    tops = [box[1] for box in boxes]
    bottoms = [box[3] for box in boxes]
    centers = [(box[1] + box[3]) / 2.0 for box in boxes]
    heights = [box[3] - box[1] + 1 for box in boxes]
    top_src = _pick_percentile(tops, 0.05)
    bottom_src = _pick_percentile(bottoms, 0.95)
    pad_y = max(3, int(round(height * 0.005)))
    y0 = int(round(top_src / out_h * height)) - pad_y
    y1 = int(round((bottom_src + 1) / out_h * height)) + pad_y
    y = max(0, min(height - 6, (y0 // 2) * 2))
    y1 = max(y + 6, min(height, y1))
    h_px = max(6, min(height - y, ((y1 - y) // 2) * 2))
    center_y = _pick_percentile(centers, 0.5) / out_h
    glyph_height = _pick_percentile(heights, 0.5) / out_h + 0.023
    return {
        "y": y, "h": h_px,
        "centerY": max(0.0, min(1.0, center_y)),
        "glyphHeight": max(0.016, min(0.20, glyph_height)),
    }


def _horizontal_span_from_boxes(boxes: list, width: int, pad_ratio: float = 0.025) -> tuple[int, int]:
    """按字幕文字实际左右边界加少量留白，不再整行全宽模糊。"""
    out_w = MASK_DETECT["out_w"]
    left_src = min(box[0] for box in boxes)
    right_src = max(box[2] for box in boxes)
    pad_x = int(round(width * pad_ratio))
    min_margin = int(round(width * 0.03))
    x0 = int(round(left_src / out_w * width)) - pad_x
    x1 = int(round((right_src + 1) / out_w * width)) + pad_x
    x0 = max(min_margin, min(width - min_margin - 8, x0))
    x1 = min(width - min_margin, max(x0 + 8, x1))
    x = (x0 // 2) * 2
    w_px = max(8, min(width - x, ((x1 - x) // 2) * 2))
    return x, w_px


def _rect_from_row(row: dict, x: int, w_px: int) -> dict:
    return {
        "x": int(x), "y": int(row["y"]), "w": int(w_px), "h": int(row["h"]),
        "detected": True,
        "centerY": float(row["centerY"]),
        "glyphHeight": float(row["glyphHeight"]),
    }


def _cluster_subtitle_rows(boxes_by_segment: dict, narration_total: int,
                           width: int, height: int) -> list[dict]:
    """把有效字幕框按所在行聚类：同一部剧不同集字幕位置不同时分成多行，互不合并。

    同一行会在很多片段反复出现；云层/金光/水印等误检只零星出现，按片段覆盖数过滤。
    """
    out_w, out_h = MASK_DETECT["out_w"], MASK_DETECT["out_h"]
    entries = []
    for segment_index, boxes in boxes_by_segment.items():
        for box in boxes:
            if _subtitle_box_valid(box, out_w, out_h):
                entries.append((len(entries), segment_index, box))
    if not entries:
        return []
    half = max(3, int(round(out_h * 0.025)))
    min_support = max(2, int(math.ceil(narration_total * 0.08)))
    clusters: list[dict] = []
    remaining = list(entries)
    while remaining:
        buckets: dict[int, list] = {}
        for entry in remaining:
            box = entry[2]
            center = (box[1] + box[3]) / 2.0
            key = int(round(center / 2.0)) * 2
            buckets.setdefault(key, []).append(entry)
        best = None
        for anchor in sorted(buckets):
            items = [entry for key in range(anchor - half, anchor + half + 1, 2)
                     for entry in buckets.get(key, [])]
            segments = {entry[1] for entry in items}
            score = (len(segments), len(items))
            if best is None or score > best[0]:
                best = (score, anchor, items)
        if best is None:
            break
        (segment_count, item_count), anchor, items = best
        if segment_count < min_support or item_count < 2:
            break
        boxes = [entry[2] for entry in items]
        band = _vertical_band_from_boxes(boxes, height)
        clusters.append({
            "index": len(clusters),
            "anchor": anchor,
            "lo": anchor - half,
            "hi": anchor + half,
            "segments": segment_count,
            "samples": item_count,
            "band": band,
            "boxes": boxes,
        })
        chosen_ids = {entry[0] for entry in items}
        remaining = [entry for entry in remaining if entry[0] not in chosen_ids]
    return clusters


def _cluster_index_for_center(clusters: list[dict], center: float) -> int | None:
    chosen = None
    best_dist = None
    for cluster in clusters:
        if cluster["lo"] <= center <= cluster["hi"]:
            dist = abs(center - cluster["anchor"])
            if best_dist is None or dist < best_dist:
                chosen = cluster["index"]
                best_dist = dist
    return chosen


def _segment_subtitle_rect(boxes: list, width: int, height: int) -> dict | None:
    """单段兜底（项目片段太少、没有形成跨段行共识时）：至少 2 帧同一行才打码。"""
    out_w, out_h = MASK_DETECT["out_w"], MASK_DETECT["out_h"]
    valid = [box for box in boxes if _subtitle_box_valid(box, out_w, out_h)]
    if len(valid) < 2:
        return None
    centers = [(box[1] + box[3]) / 2.0 for box in valid]
    anchor = _pick_percentile(centers, 0.5)
    half = max(3, int(round(out_h * 0.025)))
    band_boxes = [box for box in valid if abs((box[1] + box[3]) / 2.0 - anchor) <= half]
    if len(band_boxes) < 2:
        band_boxes = valid
    row = _vertical_band_from_boxes(band_boxes, height)
    pad_ratio = 0.025 if len(band_boxes) >= 3 else 0.03
    x, w_px = _horizontal_span_from_boxes(band_boxes, width, pad_ratio)
    return _rect_from_row(row, x, w_px)


def detect_subtitle_rects(edl: list[dict], width: int, height: int) -> list[dict | None]:
    """为每个解说段定位原字幕打码框：只给真的有原字幕的段打码，位置和宽度都紧贴文字。"""
    rects: list[dict | None] = [None] * len(edl)
    narration = [index for index, item in enumerate(edl) if item.get("kind") == "narration"]
    if not narration:
        return rects
    out_w, out_h = MASK_DETECT["out_w"], MASK_DETECT["out_h"]
    boxes_by_segment: dict[int, list] = {}
    for index in narration:
        item = edl[index]
        frames = _sample_gray_frames(str(item["material"]), float(item["start"]), float(item["duration"]))
        boxes_by_segment[index] = [box for box in (_detect_subtitle_box(frame) for frame in frames) if box]
    clusters = _cluster_subtitle_rows(boxes_by_segment, len(narration), width, height)
    if not clusters:
        for index in narration:
            rects[index] = _segment_subtitle_rect(boxes_by_segment[index], width, height)
        return rects
    cluster_by_index = {cluster["index"]: cluster for cluster in clusters}
    for index in narration:
        hits: dict[int, list] = {}
        for box in boxes_by_segment[index]:
            if not _subtitle_box_valid(box, out_w, out_h):
                continue
            center = (box[1] + box[3]) / 2.0
            cid = _cluster_index_for_center(clusters, center)
            if cid is None:
                continue
            hits.setdefault(cid, []).append(box)
        if not hits:
            # 抽帧里完全没有原字幕（纯空镜/无对白画面）就不打码，避免雾化正常画面
            continue
        chosen_id = max(
            hits, key=lambda cid: (len(hits[cid]), cluster_by_index[cid]["segments"])
        )
        chosen_boxes = hits[chosen_id]
        cluster = cluster_by_index[chosen_id]
        # 抽到的字幕行越少，横向多留一点余量，避免该段里较短/较长的另一句漏边
        pad_ratio = 0.025 if len(chosen_boxes) >= 3 else (0.03 if len(chosen_boxes) == 2 else 0.035)
        x, w_px = _horizontal_span_from_boxes(chosen_boxes, width, pad_ratio)
        rect = _rect_from_row(cluster["band"], x, w_px)
        rect["segments"] = cluster["segments"]
        rects[index] = rect
    return rects



_NUMBER_KEYWORD = re.compile(r"\\d+(?:\\.\\d+)?\\s*(?:万亿|万|亿|千|百)?\\s*(?:元|块|万块|亿|天|年|岁|次|个|条|集|秒)?")


_NUMBER_KEYWORD = re.compile(r"\d+(?:\.\d+)?\s*(?:万亿|万|亿|千|百)?\s*(?:元|块|万块|亿|天|年|岁|次|个|条|集|秒)?")


def _highlight_keywords(text: str, keywords: list[str] | None, color: str = "#FFD75E") -> str:
    """把数字/人名包成彩色：{\\c&HBBGGRR&}词{\\r}。"""
    if not text or "{" in text:
        return text
    if isinstance(keywords, str):
        keywords = [keywords]
    words = [word for word in (keywords or []) if word and len(word) >= 2]
    parts = [re.escape(word) for word in sorted(set(words), key=len, reverse=True)]
    parts.append(_NUMBER_KEYWORD.pattern)
    pattern = "|".join(parts)
    ass = ass_color(color)

    def wrap(match: re.Match) -> str:
        token = match.group(0)
        return f"{{\\c{ass}}}{token}{{\\r}}" if token.strip() else token

    try:
        return re.sub(pattern, wrap, text, count=6)
    except Exception:
        return text


# 片名只留剧名：结尾的「（1-10）」「第 1 集」「-1-16-44943」等集数标记一律去掉
_EPISODE_SUFFIXES = (
    # （1-10）/(1-10)/【第1-5集】
    re.compile(r"[（(【\[]\s*(?:第\s*)?\d{1,4}(?:\s*[-–—~至到]\s*\d{1,4})?\s*[集话話]?\s*[)）】\]]\s*$"),
    # 第1集 / 第1-5集 / 第一集
    re.compile(r"第\s*[0-9一二三四五六七八九十百]{1,4}\s*(?:[-–—~至到]\s*[0-9一二三四五六七八九十百]{1,4}\s*)?[集话話]\s*$"),
    # EP01 / E01 / EP1-5
    re.compile(r"(?:EP|Ep|ep|E)\s*\d{1,4}(?:\s*[-–—~]\s*\d{1,4})?\s*$"),
    # 项目名自动拼在结尾的 -1-10 / _1_5 / -1-16-44943
    re.compile(r"[\s\-_·—–]+\d{1,10}(?:\s*[-–—~至到]\s*\d{1,10})*(?:\s*[\-_·—–]\s*\d{1,10})*\s*$"),
)


def resolve_drama_title(config: dict, out: Path, materials: list[dict] | None = None, project_name: str = "") -> str:
    """提取对应短剧名称并包上《》书名号（跳过 AI解说-xxxx 这类默认任务名）。"""
    def _clean_name(raw: str) -> str:
        s = str(raw or "").replace("《", "").replace("》", "").strip()
        if not s or re.match(r"^(?:AI解说|ai解说|r\d{8,})[-_0-9a-zA-Z]*$", s, re.IGNORECASE):
            return ""
        # 去掉项目文件夹自带的 8 位短 hash 后缀，如 失控的大车-mwxr5gad -> 失控的大车
        s = re.sub(r"-[0-9a-z]{6,10}$", "", s).strip()
        # 成片顶部只显示《剧名》，不显示集数（项目目录常带 -1-10、（1-10）、第 1 集等后缀）
        while True:
            before = s
            for pattern in _EPISODE_SUFFIXES:
                s = pattern.sub("", s).strip()
            s = s.strip(" -_·—–~")
            if s == before:
                break
        return s

    candidates: list[str] = []
    if isinstance(config, dict):
        candidates.append(str(config.get("dramaTitle") or ""))
        candidates.append(str(config.get("title") or ""))

    # 优先从审核流 05b-story.json / 03-assets.json 取剧名
    try:
        review_file = out / "script_review.json"
        if review_file.is_file():
            rev = json.loads(review_file.read_text(encoding="utf-8-sig"))
            run_id = str(rev.get("runId") or "").strip()
            if run_id:
                for base in (out.parent.parent / "review" / run_id,):
                    for fn in ("05b-story.json", "03-assets.json"):
                        fp = base / fn
                        if fp.is_file():
                            story = json.loads(fp.read_text(encoding="utf-8"))
                            candidates.append(str((story.get("drama") or {}).get("title") or ""))
                            break
    except Exception:  # noqa: BLE001
        pass

    # 其次从项目目录名、或素材所在文件夹名提取（如 .../原片/失控的大车/1.mp4 -> 失控的大车）
    candidates.extend([project_name, out.parent.name])
    for item in (materials or []):
        p = str((item or {}).get("path") or "") if isinstance(item, dict) else str(item or "")
        if p:
            parent_name = Path(p).parent.name
            if parent_name and parent_name not in ("原片", "素材", "videos", "clips"):
                candidates.append(parent_name)
                break

    for raw in candidates:
        cleaned = _clean_name(raw)
        if cleaned:
            return f"《{cleaned}》"
    return ""


def build_ass(
    cues: list[dict],
    out: Path,
    width: int = 1920,
    height: int = 1080,
    style: dict | None = None,
    bilingual_rows: dict[int, str] | list[str] | None = None,
    role_tags: list[dict] | None = None,
    keywords: list[str] | None = None,
    highlight: str | None = None,
    drama_title: str = "",
    total_duration: float = 0.0,
    left_badge_text: str = "",
    cue_center_map: dict | None = None,
) -> None:
    """按成片画布 + 字幕样式生成 ASS（字体/字号/颜色/描边/位置/每行字数/双语）。"""
    style = style or {}
    font = str(style.get("font") or "Microsoft YaHei").strip() or "Microsoft YaHei"
    # 滑杆给的 ratio 是"最终比例"，优先级最高；没给才用档位 + 默认放大 1.25
    explicit_ratio = None
    try:
        if style.get("ratio") not in (None, ""):
            explicit_ratio = max(0.03, min(0.14, float(style["ratio"])))
    except (TypeError, ValueError):
        explicit_ratio = None
    if explicit_ratio:
        ratio = explicit_ratio
        scale = 1.0
    else:
        ratio = SUBTITLE_SIZE_RATIO.get(str(style.get("size") or "medium").lower(), SUBTITLE_SIZE_RATIO["medium"])
        scale = float(style.get("scale") or 1.25)
    font_size = max(12, int(round(height * ratio * max(0.6, min(2.0, scale)))))
    primary = ass_color(style.get("color") or "#FFFFFF")
    outline_color = ass_color(style.get("outlineColor") or "#000000")
    try:
        outline = int(style.get("outline", 4))
    except (TypeError, ValueError):
        outline = 4
    outline = max(0, min(8, outline))
    raw_position = str(style.get("position") or "bottom").lower()
    alignment = SUBTITLE_ALIGNMENT.get(raw_position, 2)
    margin_lr = max(24, int(round(width * 80 / 1920)))
    margin_v = max(24, int(round(height * 72 / 1080)))
    mask = resolve_mask_region(style, width, height)
    cover_center = 0.0
    try:
        cover_center = float(style.get("coverCenterY") or style.get("maskCenterY") or 0.0)
    except (TypeError, ValueError):
        cover_center = 0.0
    cover_height = 0.0
    try:
        cover_height = float(style.get("coverHeight") or 0.0)
    except (TypeError, ValueError):
        cover_height = 0.0

    # 字号对齐原字幕：原字高 × 0.82 ≈ 覆盖得住又不溢出（用户实测：新字幕大小要和原字一致）
    if cover_height > 0 and not explicit_ratio:
        font_size = max(24, min(int(round(height * 0.12)), int(round(height * cover_height * 0.82))))
    # 解说字幕固定单行：长句按「每行字数」拆成连续单行字幕依次显示（不换行、不用 \N）
    configured_per_line = int(style.get("maxChars") or 0) or (18 if width >= height else 9)
    available = max(1, width - 2 * margin_lr)
    if explicit_ratio:
        # 滑杆模式：字号由用户指定，不因长句压小；只受画布 18% 上限约束
        font_size = max(24, min(font_size, int(round(height * 0.18))))
    fit_chars = max(1, int(available / max(1.0, font_size * 1.02)))
    wrap_chars = max(1, min(configured_per_line, fit_chars))
    # 位置：仅「跟随原字幕区（打码）」对齐检测到的原字幕中心；
    # 用户明确选 bottom/middle/top 时保持所选位置，不再被 coverCenterY 强行覆盖。
    cover_y_px = None
    if raw_position == "mask":
        center_y = cover_center if cover_center > 0 else (
            mask["top"] + mask["height"] / 2.0 if mask else 0.0
        )
        if center_y > 0:
            center_y = max(0.15, min(0.92, center_y))
            cover_y_px = int(round(height * center_y))
            alignment = 2
            margin_v = int(round(height * (1.0 - center_y) - font_size * 0.5))
            margin_v = max(16, min(int(height * 0.65), margin_v))
    per_line = resolve_per_line(style, width, height, font_size, margin_lr)
    bilingual = bool(style.get("bilingual"))
    border_style = 1

    # 顶部居中短剧名称（黄色字体 + 黑色描边 + 自适应单行不换行）
    clean_title = str(drama_title or "").strip()
    if clean_title and not (clean_title.startswith("《") and clean_title.endswith("》")):
        clean_title = f"《{clean_title.strip('《》')}》"
    title_margin_lr = max(24, int(round(width * 0.05)))
    title_margin_v = max(24, int(round(height * 0.045)))
    title_avail = max(1, width - 2 * title_margin_lr)
    base_title_fs = max(32, int(round(width * 0.068)))
    title_fs = (
        max(24, min(base_title_fs, int(title_avail / (max(1, len(clean_title)) * 1.05))))
        if clean_title else base_title_fs
    )
    title_outline = max(3, int(round(title_fs * 0.08)))
    title_style_line = (
        f"Style: TopTitle,{font},{title_fs},&H0000FFFF,&H000000FF,&H00000000,&H80000000,"
        f"-1,0,0,0,100,100,0,0,1,{title_outline},2,8,{title_margin_lr},{title_margin_lr},{title_margin_v},1\n"
    )
    badge_duration = max(
        float(total_duration or 0.0),
        max((float(c.get("start") or 0) + max(0.6, float(c.get("duration") or 0)) for c in cues), default=0.0),
    )
    badge_style_line = ""
    badge_event_line = ""
    if str(left_badge_text or "").strip() and badge_duration > 0:
        import editions as _editions  # noqa: PLC0415
        badge_style_line, badge_event_line = _editions.build_left_badge_ass_style_and_event(
            left_badge_text, width, height, font, badge_duration
        )

    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {width}
PlayResY: {height}
WrapStyle: 2

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,{font},{font_size},{primary},&H000000FF,{outline_color},&H80000000,-1,0,0,0,100,100,0,0,{border_style},{outline},2,{alignment},{margin_lr},{margin_lr},{margin_v},1
{title_style_line}{badge_style_line}
[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""

    def stamp(seconds: float) -> str:
        hours = int(seconds // 3600)
        minutes = int((seconds % 3600) // 60)
        secs = seconds % 60
        return f"{hours}:{minutes:02d}:{secs:05.2f}"

    def source_for(cue: dict) -> str:
        if not bilingual_rows:
            return ""
        if isinstance(bilingual_rows, dict):
            return str(bilingual_rows.get(int(cue.get("index", -1))) or "")
        index = int(cue.get("index", 0))
        return str(bilingual_rows[index]) if 0 <= index < len(bilingual_rows) else ""

    rows = []
    for cue in cues:
        text = strip_subtitle_punct(cue.get("text") or "")
        if not text:
            continue
        duration = max(0.6, float(cue.get("duration") or 0))
        start = float(cue.get("start") or 0)
        end = start + duration
        source = source_for(cue) if bilingual else ""
        if source:
            # 双语模式固定「译文 + 原文」两行展示，不再拆条（避免每条重复一遍原文）
            segments = [(text, start, end)]
        else:
            chunks = split_subtitle_chunks(text, wrap_chars) if wrap_chars > 0 else [text]
            total_chars = sum(len(chunk) for chunk in chunks) or 1
            segments = []
            cursor = start
            consumed = 0
            for chunk_index, chunk in enumerate(chunks):
                if chunk_index == len(chunks) - 1:
                    seg_end = end
                else:
                    consumed += len(chunk)
                    seg_end = start + duration * (consumed / float(total_chars))
                segments.append((chunk, cursor, seg_end))
                cursor = seg_end
        hook = bool(cue.get("hook"))
        cue_y_px = cover_y_px
        if cue_center_map:
            scene_id = str(cue.get("sceneId") or "")
            if scene_id and scene_id in cue_center_map:
                try:
                    center_ratio = float(cue_center_map[scene_id])
                    if center_ratio > 0:
                        cue_y_px = int(round(height * max(0.08, min(0.92, center_ratio))))
                except (TypeError, ValueError):
                    cue_y_px = cover_y_px
        for chunk, seg_start, seg_end in segments:
            display = chunk
            if source:
                display = _bilingual_text(display, source, per_line)
            if highlight:
                display = _highlight_keywords(display, keywords, highlight)
            if hook:
                # 钩子口播上屏：放在画面上方（原片自带硬字幕在中下部，放下面必然打架）
                display = (f"{{\\an8\\pos({width // 2},{int(round(height * 0.16))})}}"
                           + display)
            elif cue_y_px is not None:
                # 单行字幕居中压在该段原字幕模糊带中心（同一部剧多集字幕行不同也各自对齐）
                display = f"{{\\an5\\pos({width // 2},{cue_y_px})}}" + display
            rows.append(f"Dialogue: 0,{stamp(seg_start)},{stamp(seg_end)},Default,,0,0,0,,{display}")
    for tag in role_tags or []:
        title = str(tag.get("title") or "").strip()
        name = str(tag.get("name") or "").strip()
        display_lines = [line for line in (title, name) if line]
        if not display_lines:
            continue
        start = max(0.0, float(tag.get("start") or 0))
        end = start + max(1.0, float(tag.get("duration") or 3.0))
        text = "\\N".join(display_lines)
        color = ass_color("#FFD75E")
        display = (
            f"{{\\an7\\pos({int(tag.get('x') or 60)},{int(tag.get('y') or 240)})"
            f"\\fs52\\c{color}\\bord4\\shad0}}{text}"
        )
        rows.append(f"Dialogue: 1,{stamp(start)},{stamp(end)},Default,,0,0,0,,{display}")
    if clean_title:
        title_end = max(
            float(total_duration or 0.0),
            max((float(c.get("start") or 0) + max(0.6, float(c.get("duration") or 0)) for c in cues), default=0.0),
        )
        if title_end > 0:
            rows.append(f"Dialogue: 2,0:00:00.00,{stamp(title_end)},TopTitle,,0,0,0,,{clean_title}")
    if badge_event_line:
        rows.append(badge_event_line)
    (out / "subtitles.ass").write_text(header + "\n".join(rows) + "\n", "utf-8")


# ═══════════════════════════════════════════════════════════════════════════
# 素材匹配 / EDL / 时间轴
# ═══════════════════════════════════════════════════════════════════════════

def material_window(
    material: dict, trim: bool,
    head_sec: float | None = None, tail_sec: float | None = None,
) -> tuple[float, float]:
    """素材可用区间 [A, B]；优先使用显式片头/片尾秒数，否则 trimIntroOutro 用 10%（≤3s）。"""
    duration = float(material.get("duration") or 0)
    if duration <= 0.2:
        duration = 5.0
    if head_sec is not None or tail_sec is not None:
        low = max(0.0, float(head_sec or 0))
        high = duration - max(0.0, float(tail_sec or 0))
    elif trim:
        edge = min(3.0, duration * 0.1)
        low, high = edge, duration - edge
    else:
        low, high = 0.0, duration
    if high - low < 0.6:  # 素材过短：退化为可读区间
        low, high = min(0.2, duration * 0.05), max(duration, 0.6)
    return round(low, 3), round(high, 3)


def trim_params(config: dict) -> tuple[float | None, float | None]:
    """返回 (片头秒, 片尾秒)；未开启显式限制时返回 (None, None)。"""
    if not config.get("enableMaterialTrimLimit"):
        return None, None
    head = float(config.get("materialTrimHeadSec") or 0)
    tail = float(config.get("materialTrimTailSec") or 0)
    return head, tail


def place_narration(windows: list[tuple[float, float]], cursors: list[float], slot: int, duration: float) -> tuple[float, float]:
    """在素材可用区间内为旁白选起点；越界回绕到 A+0.5。"""
    low, high = windows[slot]
    span = high - low
    if duration > span:
        # 约束无法满足（素材可用区间比句子短）：保音频同步，起点仍落在 [A, B)
        start = low
    else:
        start = cursors[slot]
        if start + duration > high:
            start = low + 0.5
        if start + duration > high:
            start = max(low, high - duration)
    cursors[slot] = min(high, start + duration + 0.15)
    return round(start, 3), round(duration, 3)


def place_original(windows: list[tuple[float, float]], cursors: list[float], slot: int) -> tuple[float, float] | None:
    """取一段 2.5–4.0s 原声；剩余不足 2.5s 则跳过。"""
    low, high = windows[slot]
    start = cursors[slot]
    remaining = high - start
    if remaining < ORIGINAL_MIN:
        return None
    duration = min(ORIGINAL_MAX, max(ORIGINAL_MIN, min(ORIGINAL_PREFERRED, remaining)))
    cursors[slot] = min(high, start + duration + 0.15)
    return round(start, 3), round(duration, 3)


def make_hook(materials: list[dict], windows: list[tuple[float, float]], cursors: list[float]) -> dict:
    """hotOpening：EDL 首位插 3 秒原片高光（保留原音）。"""
    low, high = windows[0]
    duration = min(HOOK_DURATION, max(1.0, high - low))
    cursors[0] = min(high, low + duration + 0.15)
    return {
        "kind": "hook",
        "cue": -1,
        "text": "",
        "material": materials[0]["path"],
        "name": materials[0].get("name"),
        "start": round(low, 3),
        "duration": round(duration, 3),
    }


# ═══════════════════════════════════════════════════════════════════════════
# v3：语义镜头匹配（bigram 相关性 + 位置先验 + 镜头合并 + 完整句原片穿插）
# ═══════════════════════════════════════════════════════════════════════════

_NORMALIZE_TEXT_RE = re.compile(r"[^0-9A-Za-z\u4e00-\u9fff]+")


def normalize_text(text: str) -> str:
    """去标点/空白并小写，供中文 bigram 相关性使用。"""
    return _NORMALIZE_TEXT_RE.sub("", str(text or "")).lower()


# ═══════════════════════════════════════════════════════════════════════════
# 语义对齐：让模型把每句解说对回原片的具体台词位置
#
# 为什么不能只靠字面：解说文案是对剧情的改写，一句话里往往同时出现「前男友」「离婚证」，
# 字面重合分不清该给哪个画面（实测「把离婚证拍在桌上」配了个蛋糕特写）。
# 把全片台词编号喂给模型，让它逐句点段号，命中率从约 2/12 提到 7/12。
# ═══════════════════════════════════════════════════════════════════════════

ALIGN_SYSTEM_PROMPT = "你是短剧剪辑师的助理，擅长把解说词对回原片的台词位置。只输出编号对，不解释。"
ALIGN_MAX_SEGMENTS = 1400
ALIGN_BATCH_SENTENCES = 80        # 一次让模型对多少句；400 句一次给会被漏掉一半
ALIGN_WINDOW_LOW = 0.72           # 候选段的时间窗（相对按进度推算的源片位置）
ALIGN_WINDOW_HIGH = 1.30


def build_align_catalog(segment_list: list[dict]) -> str:
    rows = []
    for segment in segment_list[:ALIGN_MAX_SEGMENTS]:
        text = normalize_text(segment.get("text") or "")
        if not text:
            continue
        rows.append(f"{segment['id']}|{segment.get('name') or ''}|{float(segment['start']):.1f}|{segment['text']}")
    return "\n".join(rows)


def build_align_prompt(sentences: list[tuple[int, str]], catalog: str) -> str:
    script_lines = "\n".join(f"{sid}|{text}" for sid, text in sentences)
    return f"""下面是一部短剧的**全部原片台词**（每行：段号|素材|秒|台词）：

{catalog}

下面是这部短剧的**解说词**（每行：序号|解说）：

{script_lines}

任务：给每一句解说，找出它描述的那个画面在**原片台词**里对应的段号。

规则：
1. 抓住解说里的**具体动作和物件**（把离婚证拍在桌上、给前男友贴创可贴、签字、甩支票），
   在原片台词里找正在说这件事、或刚说完这件事的那一段。
2. **如果解说里出现了具体物件名（离婚证、创可贴、支票、行李箱、房本、密码），
   必须优先选台词里明确提到这件东西的段**，不要选只是同一场景的段。
3. 一句话只给一个段号；实在找不到就给 -。
4. 段号必须是上面台词列表里出现过的数字，不要编。
5. 顺序上大致递增（剧情往前推），但**以内容对得上为准**，允许前后跳。

输出格式（一行一个，不要写别的）：
序号 段号
例如：
1 137
2 138
3 -
"""


def parse_align_pairs(raw: str, valid_ids: set[int]) -> dict[int, int]:
    mapping: dict[int, int] = {}
    for line in str(raw or "").splitlines():
        match = re.match(r"^\s*(\d+)\s*[\s,，:：\-–]*\s*(\d+|-)\s*$", line.strip())
        if not match:
            continue
        if match.group(2) == "-":
            continue
        segment_id = int(match.group(2))
        if segment_id in valid_ids:
            mapping[int(match.group(1))] = segment_id
    return mapping



# ── 审核流程转写恢复 ─────────────────────────────────────────────────────

def _review_srt_seconds(value: str) -> float | None:
    match = re.match(r"^(\d+):(\d+):(\d+)[,.](\d+)$", value.strip())
    if not match:
        return None
    hours, minutes, seconds, fraction = match.groups()
    return (int(hours) * 3600 + int(minutes) * 60 + int(seconds)
            + int(fraction) / (10 ** len(fraction)))


def load_review_transcript(project: dict, out: Path) -> list[dict]:
    """把审核流程的 01-transcript.srt 恢复成 runner 使用的 transcript.json。

    审核流程的 ASR 产物保存在 review/<runId>，而确认开渲发生在项目 output。
    没有这座桥时 transcript=[]，match_stage 会退化成顺序铺素材，pinned_shots 也随之失效。
    """
    review_file = out / "script_review.json"
    if not review_file.is_file():
        return []
    try:
        review = json.loads(review_file.read_text(encoding="utf-8-sig"))
        run_id = str(review.get("runId") or "").strip()
        if not run_id:
            return []
        review_dir = out.parent.parent / "review" / run_id
        source = review_dir / "01-transcript.srt"
        if not source.is_file():
            env_rev = str(os.environ.get("DSH_AI_VIDEO_REVIEW_ROOT") or "").strip()
            if env_rev:
                review_dir = Path(env_rev) / run_id
                source = review_dir / "01-transcript.srt"
        if not source.is_file():
            return []
        text = source.read_text(encoding="utf-8-sig")
        offset_by_name = {}
        state_file = review_dir / "state.json"
        if state_file.is_file():
            state = json.loads(state_file.read_text(encoding="utf-8-sig"))
            offset_by_name = {
                str(item.get("name") or "").lower(): float(item.get("offset") or 0.0)
                for item in (state.get("episodeOffsets") or [])
            }
    except (OSError, ValueError, TypeError):
        return []

    materials = list(project.get("materials") or [])
    by_name = {}
    for material in materials:
        path = str(material.get("path") or "")
        name = str(material.get("name") or Path(path).name)
        by_name[name.lower()] = material
        by_name[Path(path).name.lower()] = material

    # 兼容 state.json 不在的情况：按素材自然序累计分集偏移。
    fallback_offset = 0.0
    for material in sorted(materials, key=lambda item: natural_sort_key(item.get("name") or item.get("path") or "")):
        path = str(material.get("path") or "")
        name = str(material.get("name") or Path(path).name)
        offset_by_name.setdefault(name.lower(), fallback_offset)
        offset_by_name.setdefault(Path(path).name.lower(), fallback_offset)
        fallback_offset += max(0.0, float(material.get("duration") or 0))

    headers = list(re.finditer(r"(?m)^#\s*视频\s+\d+\s*[:：]\s*(.+?)\s*$", text))
    results = []
    for position, header in enumerate(headers):
        material_name = header.group(1).strip()
        material = (by_name.get(material_name.lower())
                    or by_name.get(Path(material_name).name.lower()))
        if not material:
            continue
        section_end = headers[position + 1].start() if position + 1 < len(headers) else len(text)
        section = text[header.end():section_end]
        segments = []
        for block in re.split(r"\r?\n\r?\n", section.strip()):
            lines = [line.strip() for line in block.splitlines() if line.strip()]
            time_index = next((index for index, line in enumerate(lines) if "-->" in line), -1)
            if time_index < 0:
                continue
            match = re.match(
                r"^(\d+:\d+:\d+[,.]\d+)\s*-->\s*(\d+:\d+:\d+[,.]\d+)",
                lines[time_index],
            )
            if not match:
                continue
            start = _review_srt_seconds(match.group(1))
            end = _review_srt_seconds(match.group(2))
            spoken = " ".join(lines[time_index + 1:]).strip()
            if start is None or end is None or end <= start or not spoken:
                continue
            # 审核 SRT 是多集拼接后的绝对时间；runner 需要每集本地时间。
            offset = offset_by_name.get(material_name.lower(), 0.0)
            local_start = max(0.0, start - offset)
            local_end = max(0.0, end - offset)
            duration = float(material.get("duration") or 0)
            if duration > 0:
                local_start = min(local_start, duration)
                local_end = min(local_end, duration)
            if local_end - local_start <= 0.05:
                continue
            segments.append({"start": local_start, "end": local_end, "text": spoken, "words": []})
        if segments:
            results.append({
                "name": material.get("name") or Path(str(material.get("path") or "")).name,
                "path": material.get("path"),
                "language": "zh",
                "duration": float(material.get("duration") or 0),
                "segments": segments,
            })
    if results:
        (out / "transcript.json").write_text(
            json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
        emit(phase="asr", progress=40,
             message=f"从审核流程恢复转写：{len(results)} 个素材 / {sum(len(item['segments']) for item in results)} 段")
    return results


# ── 文案 ↔ 画面对应表（review 流程在「确认文案」时写出 pinned_shots.json）──────

def load_pinned_shots(out: Path) -> list[dict]:
    """读对应表，并保留原文用于校验；改稿后的旧表绝不能按比例硬套。"""
    for candidate in (out / "pinned_shots.json", out.parent / "pinned_shots.json"):
        if not candidate.is_file():
            continue
        try:
            data = json.loads(candidate.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            continue
        rows = data.get("rows") if isinstance(data, dict) else data
        clean = []
        for row in rows or []:
            try:
                path = str(row.get("path") or "")
                t = float(row.get("t") or 0)
            except (TypeError, ValueError):
                continue
            if path:
                clean.append({
                    "path": path,
                    "name": Path(path).name,
                    "t": t,
                    "text": str(row.get("text") or ""),
                    "no": int(row.get("no") or len(clean) + 1),
                })
        if clean:
            return clean

    # 没有对应表时，可从第 6 步审核流补建；原文也会保留下来做一致性校验。
    try:
        review_file = out / "script_review.json"
        if review_file.is_file():
            review = json.loads(review_file.read_text(encoding="utf-8-sig"))
            run_id = str(review.get("runId") or "")
            if run_id:
                import review_flow  # noqa: PLC0415

                payload = review_flow.action_copy_map(
                    {"runId": run_id, "style": str(review.get("style") or "")})
                rows = payload.get("rows") or []
                derived = [{"name": Path(str(row.get("path") or "")).name, "path": row.get("path"),
                            "t": float(row.get("t") or 0.0),
                            "text": str(row.get("text") or ""),
                            "no": int(row.get("no") or index + 1)}
                           for index, row in enumerate(rows) if row.get("path")]
                if derived:
                    (out / "pinned_shots.json").write_text(
                        json.dumps({"runId": run_id, "rows": rows}, ensure_ascii=False, indent=1),
                        encoding="utf-8")
                    return derived
    except Exception:  # noqa: BLE001
        pass
    return []


def _script_lines_from_cues(cues: list[dict]) -> list[str]:
    sentences: dict[int, str] = {}
    for position, cue in enumerate(cues):
        sid = int(cue.get("sentence", position))
        sentences[sid] = sentences.get(sid, "") + str(cue.get("text") or "")
    return [sentences[sid] for sid in sorted(sentences)]


def pinned_matches_script(pinned: list[dict], cues: list[dict]) -> bool:
    """对应表必须和当前文案逐句一致；增删改任何一句都使整表失效。"""
    if not pinned or not cues:
        return False
    def spoken(text):
        return "".join(ch for ch in str(text).casefold() if ch.isalnum())
    expected = [spoken(row.get("text") or "") for row in pinned]
    current = [spoken(text) for text in _script_lines_from_cues(cues)]
    return bool(all(expected) and all(current)) and expected == current


def apply_pinned_alignment(aligned: dict, pinned: list[dict], segment_list: list[dict],
                           cues: list[dict]) -> dict:
    """按稳定的句子序号应用对应表，不再按句数比例拉伸旧镜头。"""
    if not pinned or not segment_list or not cues:
        return aligned
    if not pinned_matches_script(pinned, cues):
        return {}
    by_name: dict[str, list[dict]] = {}
    for segment in segment_list:
        by_name.setdefault(str(segment.get("name") or ""), []).append(segment)
    if not by_name:
        return aligned

    order: list[int] = []
    for cue in cues:
        try:
            sid = int(cue.get("sentence", 0))
        except (TypeError, ValueError):
            continue
        if sid not in order:
            order.append(sid)
    if not order or len(order) != len(pinned):
        return {}

    picked: dict[int, dict] = {}
    last_used_t: dict[str, float] = {}
    for index, sid in enumerate(order):
        row = pinned[index]
        candidates = by_name.get(row["name"]) or []
        if not candidates:
            continue
        target_t = float(row.get("t") or 0.0)
        # 优先选包含 target_t 的镜头；没有包含的再选起点最近的镜头（绝不跨场景强推）
        containing = [
            seg for seg in candidates
            if float(seg.get("start") or 0.0) <= target_t < float(seg.get("end") or float(seg.get("start") or 0.0) + float(seg.get("duration") or 0.0))
        ]
        chosen = containing[0] if containing else min(candidates, key=lambda seg: abs(float(seg.get("start") or 0.0) - target_t))
        seg_copy = dict(chosen)
        seg_start = float(seg_copy.get("start") or 0.0)
        seg_end = float(seg_copy.get("end") or seg_start + float(seg_copy.get("duration") or 0.0))
        # 仅当同一集连续两句几乎完全重合（<0.8s）时小幅错开，避免跨场景漂移
        prev_t = last_used_t.get(row["name"], -1e9)
        if abs(target_t - prev_t) < 0.8:
            target_t = min(max(seg_start, prev_t + 1.5), max(seg_start, seg_end - 1.0))
        if seg_start <= target_t < seg_end - 0.5:
            seg_copy["start"] = round(target_t, 2)
            seg_copy["duration"] = round(max(0.8, seg_end - target_t), 2)
        last_used_t[row["name"]] = float(seg_copy.get("start") or target_t)
        picked[sid] = seg_copy
    return picked


def effective_cue_duration(cue: dict) -> float:
    """字幕、画面和旁白音轨共用的有效时长，禁止各处使用不同最小值。"""
    return max(0.6, float(cue.get("duration") or 0.0))


def _trim_overfull_tail(
    known: list[tuple[int, float]],
    durations: dict[int, float],
    total_source: float,
    slack: float = 1.2,
) -> tuple[list[tuple[int, float]], list[tuple[int, float]]]:
    """剔掉「后面剩下的素材根本铺不下剩下的解说」的尾部命中点。

    这不是启发式调参，是硬性下界：旁白镜头的时长由配音决定，
    一句话 2.4 秒就要 2.4 秒画面，所以「某句之后还有 N 秒口播」就至少还要 N 秒素材。
    实测某项目模型把 6 句钉在全片 98% 处（970.2s / 987.8s），
    后面只剩 17.6 秒，却有 40 秒口播要铺——装不下，画面只能在同一集里来回倒，
    成片结尾永远对不上。这种命中点不是「位置」，是噪声，整段不采信。

    返回 (保留, 剔除)。剔除从第一个装不下的点起，往后全部退出采信。
    """
    total = sum(durations.values())
    if not known or total <= 0 or total_source <= 0:
        return list(known), []
    cumulative: dict[int, float] = {}
    acc = 0.0
    for sid in sorted(durations):
        cumulative[sid] = acc
        acc += durations[sid]
    kept: list[tuple[int, float]] = []
    dropped: list[tuple[int, float]] = []
    overflow = False
    for sid, value in known:
        need = max(0.0, total - cumulative.get(sid, 0.0)) * slack
        if not overflow and total_source - value + 1e-6 >= need:
            kept.append((sid, value))
        else:
            overflow = True
            dropped.append((sid, value))
    return kept, dropped


def _monotone_align_keep(
    known: list[tuple[int, float]],
    tolerance: float = 20.0,
) -> tuple[set[int], list[tuple[int, float, float]]]:
    """挑出「次序自洽」的最大子集：保留最多的命中句，同时 abs 基本不往回走。

    语义对齐是把几十句一次性丢给模型挑段落，模型按「字面像不像」挑，
    会把某句配到几分钟后的一句同义台词上。实测 97 句里 12 句这样跑偏：
    句2 落到 599s、下一句又回 54s，句79 落到 83s（前一句已经在 933s）。
    这些乱序到下游就是「同一集里来回倒带」，而且模型锁定后任何重排都不许动它。

    只丢不造：被丢掉的句子退回字面匹配，由插值锚点约束在相邻命中点之间，
    比硬留一个错答案更安全。用最长上升子序列（不是「只许前进」的刀切），
    所以真正的短距离闪回（≤ tolerance）和整体跳跃都不会被误杀。

    返回 (保留句号集合, [(句号, 落点, 丢弃时前一句已到的位置), ...])。
    """
    points = [(int(sid), float(value)) for sid, value in known]
    count = len(points)
    if count <= 1:
        return {sid for sid, _ in points}, []
    best = [1] * count
    prev = [-1] * count
    for i in range(count):
        for j in range(i):
            if points[j][1] <= points[i][1] + tolerance and best[j] + 1 > best[i]:
                best[i] = best[j] + 1
                prev[i] = j
    tail = max(range(count), key=lambda index: (best[index], -index))
    keep: set[int] = set()
    cursor = tail
    while cursor != -1:
        keep.add(points[cursor][0])
        cursor = prev[cursor]
    dropped: list[tuple[int, float, float]] = []
    frontier = -1.0
    for sid, value in points:
        if sid in keep:
            frontier = max(frontier, value)
        else:
            dropped.append((sid, value, frontier))
    return keep, dropped


def build_sentence_anchors(
    cues: list[dict],
    aligned_by_sentence: dict[int, dict],
    total_source: float,
) -> dict[int, float]:
    """给每句解说算一个「它大概在原片第几秒」的锚点。

    语义对齐不可能 100% 覆盖（模型会对某些句回「-」）。以前缺口走的是
    「从上个镜头往后找」的兜底，一旦开头缺失就会一路漂到后面的集数——
    实测 34 句未命中，把开场戏配到了第 15/21/23 集。
    这里改成：已命中的用模型给的位置，缺口用相邻命中点线性插值；
    开头缺口用进度比例推、并且不许超过第一个命中点。
    """
    durations: dict[int, float] = {}
    for cue in cues:
        sid = int(cue.get("sentence", 0))
        durations[sid] = durations.get(sid, 0.0) + effective_cue_duration(cue)
    ordered = sorted(durations)
    total = sum(durations.values()) or 1.0
    progress: dict[int, float] = {}
    acc = 0.0
    for sid in ordered:
        progress[sid] = (acc + durations[sid] / 2.0) / total
        acc += durations[sid]
    known = [(sid, float(aligned_by_sentence[sid]["abs_start"]))
             for sid in ordered if sid in aligned_by_sentence]
    # 尾段「装不下」的命中点直接退出采信（旁白镜头 1:1 吃素材，这是硬下界）
    known, _overfull = _trim_overfull_tail(known, durations, total_source)
    known_map = dict(known)
    anchors: dict[int, float] = {}
    for sid in ordered:
        if sid in known_map:
            anchors[sid] = known_map[sid]
            continue
        prev = next(((k, p) for k, p in reversed(known) if k < sid), None)
        nxt = next(((k, p) for k, p in known if k > sid), None)
        expected = progress[sid] * total_source
        if prev and nxt:
            span = max(1e-6, progress[nxt[0]] - progress[prev[0]])
            ratio = max(0.0, min(1.0, (progress[sid] - progress[prev[0]]) / span))
            anchors[sid] = prev[1] + (nxt[1] - prev[1]) * ratio
        elif prev:
            span = max(1e-6, 1.0 - progress[prev[0]])
            anchors[sid] = prev[1] + (progress[sid] - progress[prev[0]]) / span * max(0.0, total_source - prev[1])
        elif nxt:
            anchors[sid] = min(expected, nxt[1])
        else:
            anchors[sid] = expected
    # 锚点必须单调：命中点本身可能有轻微回退（同一场戏里挑到了前一句），
    # 插值会把这个回退原样传下去，下游「在锚点附近找画面」就会来回跳。
    # 这里压平——相等是允许的，倒退不行。
    floor = 0.0
    for sid in ordered:
        if anchors[sid] < floor:
            anchors[sid] = floor
        floor = anchors[sid]
    return anchors


def llm_align_script(
    cues: list[dict],
    segment_list: list[dict],
    out: Path,
    config: dict,
) -> dict[int, int]:
    """返回 {句子序号: 段号}；只有完整成功的对齐才允许进入复用缓存。"""
    sentences: dict[int, str] = {}
    for cue in cues:
        sid = int(cue.get("sentence", 0))
        sentences[sid] = sentences.get(sid, "") + str(cue.get("text") or "")
    ordered = sorted(sentences.items())
    model = _slot_model(config, "plot")
    fingerprint_payload = {
        "promptVersion": "align-v3-2026-11-26",
        "model": model,
        "sentences": ordered,
        "segments": [
            {key: segment.get(key) for key in ("id", "path", "start", "end", "abs_start", "text")}
            for segment in segment_list[:ALIGN_MAX_SEGMENTS]
        ],
    }
    fingerprint = hashlib.sha256(
        json.dumps(fingerprint_payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()
    cache = out / "align_map.json"
    if cache.exists():
        try:
            cached = json.loads(cache.read_text("utf-8"))
            if cached.get("fingerprint") == fingerprint and cached.get("status") == "complete":
                emit(phase="match", progress=71,
                     message=f"复用完整语义对齐（{len(cached.get('map') or {})} 句）")
                return {int(k): int(v) for k, v in (cached.get("map") or {}).items()}
        except Exception:  # noqa: BLE001
            pass

    emit(phase="match", progress=70,
         message=f"语义对齐：让模型把 {len(ordered)} 句解说分批对到 {len(segment_list)} 段原片台词")
    spans = [(float(s["abs_start"]), float(s.get("duration") or 0)) for s in segment_list]
    source_end = max((start + dur for start, dur in spans), default=0.0) or 1.0
    durations: dict[int, float] = {}
    for cue in cues:
        sid = int(cue.get("sentence", 0))
        durations[sid] = durations.get(sid, 0.0) + effective_cue_duration(cue)
    total_narration = sum(durations.values()) or 1.0
    mapping: dict[int, int] = {}
    failed_batches: list[int] = []
    succeeded_batches = 0
    cursor_narration = 0.0
    for offset in range(0, len(ordered), ALIGN_BATCH_SENTENCES):
        batch_number = offset // ALIGN_BATCH_SENTENCES + 1
        batch = ordered[offset:offset + ALIGN_BATCH_SENTENCES]
        batch_narration = sum(durations[sid] for sid, _ in batch)
        start_abs = cursor_narration / total_narration * source_end
        end_abs = (cursor_narration + batch_narration) / total_narration * source_end
        cursor_narration += batch_narration
        center = (start_abs + end_abs) / 2.0
        low = max(0.0, start_abs - 120.0)
        high = min(source_end, end_abs + 150.0)
        subset = [s for s in segment_list if low <= float(s["abs_start"]) <= high]
        if len(subset) < 20:
            subset = [s for s in segment_list
                      if abs(float(s["abs_start"]) - center) <= max(150.0, source_end * 0.25)] or segment_list
        prompt = build_align_prompt(batch, build_align_catalog(subset))
        try:
            response = None
            for attempt in range(3):
                try:
                    response = gateway_chat(
                        [{"role": "system", "content": ALIGN_SYSTEM_PROMPT},
                         {"role": "user", "content": prompt}],
                        model=model,
                        max_tokens=6000,
                        temperature=0.2,
                        reasoning_effort="none",
                    )
                    break
                except urllib.error.HTTPError as error:
                    if error.code in (400, 401, 403, 404, 422):
                        if error.code in (401, 403):
                            raise PermissionError("语义对齐网关认证失败，请检查 DSH 宿主网关密钥") from error
                        raise
                    if attempt >= 2:
                        raise
                except (urllib.error.URLError, TimeoutError):
                    if attempt >= 2:
                        raise
                time.sleep(1.0 * (attempt + 1))
            if response is None or not str(response.get("content") or "").strip():
                raise RuntimeError("语义对齐返回空内容")
            part = parse_align_pairs(response["content"], {int(s["id"]) for s in subset})
            mapping.update(part)
            succeeded_batches += 1
        except PermissionError:
            raise
        except Exception as error:  # noqa: BLE001
            failed_batches.append(batch_number)
            emit(phase="match", progress=70,
                 message=f"语义对齐第 {batch_number} 批失败（{error}），该批回退字面匹配；本批不会写入成功缓存")

    # status 说的是「每一批请求都成功了吗」（决定能不能进复用缓存）。
    # 覆盖率是另一件事：模型对没有对应台词的句子会回「-」，那是正常结果，
    # 不该被记成 complete 就当成「全片都对上了」——以前就是这么掩盖了 15 句缺口。
    total_sentences = len(ordered)
    status = "complete" if not failed_batches else "partial"
    status_payload = {
        "fingerprint": fingerprint,
        "status": status,
        "model": model,
        "failedBatches": failed_batches,
        "succeededBatches": succeeded_batches,
        "mapped": len(mapping),
        "total": total_sentences,
        "coverage": round(len(mapping) / total_sentences, 4) if total_sentences else 0.0,
        "fullyMapped": len(mapping) >= total_sentences,
        "unmapped": [sid for sid, _ in ordered if sid not in mapping],
        "map": {str(k): v for k, v in mapping.items()},
    }
    (out / "align_map_status.json").write_text(
        json.dumps(status_payload, ensure_ascii=False, indent=1), "utf-8")
    if status == "complete":
        cache.write_text(json.dumps(status_payload, ensure_ascii=False, indent=1), "utf-8")
    else:
        emit(phase="match", progress=71,
             message=f"语义对齐仅部分成功（失败批次 {failed_batches}），已禁用本次结果缓存")
    emit(phase="match", progress=71,
         message=f"语义对齐完成：{len(mapping)}/{len(ordered)} 句已锁定原片位置")
    if len(mapping) < len(ordered):
        # 说清楚缺口去哪了：这些句子不会凭空空转，而是「进度插值定位置 + 字面匹配选画面」
        emit(phase="match", progress=71,
             message=(f"语义对齐覆盖 {len(mapping)}/{len(ordered)} 句："
                      f"{len(ordered) - len(mapping)} 句原片里没有对应台词，"
                      "已按剧情进度插值定位、再用字面匹配选画面"))
    return mapping


def _anchor_correct(
    mapping: dict[int, int],
    sentences: dict[int, str],
    segment_by_id: dict[int, dict],
    segment_list: list[dict],
    idf_bigram: dict[str, float],
    idf_char: dict[str, float],
) -> tuple[dict[int, int], int]:
    """物件校验：模型给的段如果压根没提解说里的关键物件，换一段真提到了的。

    例：「给前男友贴创可贴」模型给了「她受伤了」，而台词里唯一提到「创可贴」的段在别处，
    这时以物件为准换过去。
    """
    corrected = dict(mapping)
    fixed = 0
    for sid, text in sentences.items():
        segment_id = mapping.get(sid)
        if not segment_id:
            continue
        segment = segment_by_id.get(segment_id)
        if not segment:
            continue
        grams = text_bigrams(text)
        rare = sorted(grams, key=lambda gram: idf_bigram.get(gram, 0.0), reverse=True)[:3]
        rare = {gram for gram in rare if idf_bigram.get(gram, 0.0) >= 4.0}
        if not rare:
            continue
        if rare & (segment.get("bigrams") or set()):
            continue
        chars = _content_chars(text)
        best: tuple[float, dict] | None = None
        for candidate in segment_list:
            if not (rare & (candidate.get("bigrams") or set())):
                continue
            relevance = _relevance(grams, chars, candidate, idf_bigram, idf_char)
            if best is None or relevance > best[0]:
                best = (relevance, candidate)
        if best and best[0] > 0.15:
            corrected[sid] = int(best[1]["id"])
            fixed += 1
    return corrected, fixed



def text_bigrams(text: str) -> set[str]:
    norm = normalize_text(text)
    if len(norm) < 2:
        return {norm} if norm else set()
    return {norm[index:index + 2] for index in range(len(norm) - 1)}


# 语义匹配时忽略的高频虚词：保留名词/动词/专名，避免「的他了是」这类字符把分数稀释。
_STOP_CHARS = set(
    "的了呢吗吧啊呀哦嗯嘛呗哇"
    "他她它我你您们这那哪哪个些"
    "是不在有就都又还也而却所以因为如果"
    "然后时候一什么怎样很太更最"
    "着过把被给对于向从用让使得地得"
)


def _content_chars(text: str) -> set[str]:
    """用于 unigram 相似度的实词字符集（去标点/去高频虚词）。"""
    return {char for char in normalize_text(text) if char not in _STOP_CHARS}


def natural_sort_key(name: str) -> list:
    """文件名自然排序（1,2,…,10），避免 Host 字典序把分集顺序打乱。"""
    return [int(part) if part.isdigit() else part.lower() for part in re.split(r"(\d+)", str(name or ""))]


def is_self_made_material(material: dict) -> bool:
    """素材索引与镜头窗口必须共用同一个过滤口径。"""
    name = str(material.get("name") or material.get("path") or "")
    lowered = name.lower()
    markers = ("原声混剪", "混剪", "解说", "成片", "final", "output", "highlights")
    return any(marker in name for marker in markers) or "final" in lowered


def build_source_index(project: dict, transcript: list[dict]) -> tuple[list[dict], dict[str, float], float]:
    """把多素材转写拼成一条绝对时间轴，segment 绝对时间 = 素材 offset + seg.start。

    素材按文件名自然排序（1,2,…,10）作为剧情顺序；Host 扫描的字典序（1,10,11,2,…）
    不等同叙事顺序，直接用于语义匹配会把剧情打乱。
    """
    materials = list(project.get("materials") or [])
    # 剔除「本管线自己导出的成片」：混剪/解说成片里也有一模一样的台词，
    # 留在素材里会被语义匹配当成最佳来源，导致 56/79 个镜头都取自同一条成片（画面重复、带转场断点）。
    kept = [m for m in materials if not is_self_made_material(m)]
    if len(kept) != len(materials):
        dropped = [str(m.get("name") or m.get("path")) for m in materials if is_self_made_material(m)]
        emit(phase="match", progress=72,
             message=f"素材里剔除了 {len(dropped)} 条自制成片（不作为画面来源）："
                     + "、".join(dropped[:4]))
        materials = kept
    materials.sort(key=lambda material: natural_sort_key(material.get("name") or material.get("path") or ""))
    offsets: dict[str, float] = {}
    cursor = 0.0
    for material in materials:
        path = str(material.get("path") or "")
        if path not in offsets:
            offsets[path] = cursor
        cursor += max(0.0, float(material.get("duration") or 0))
    total_source = cursor

    by_path: dict[str, list[dict]] = {}
    for item in transcript or []:
        by_path.setdefault(str(item.get("path") or ""), []).append(item)

    segments: list[dict] = []
    for material_index, material in enumerate(materials):
        path = str(material.get("path") or "")
        offset = offsets.get(path, 0.0)
        material_duration = max(0.0, float(material.get("duration") or 0))
        raw: list[dict] = []
        for item in by_path.get(path) or []:
            raw.extend(item.get("segments") or [])
        if not raw:
            continue
        norms = [normalize_text(segment.get("text")) for segment in raw]
        for segment_index, segment in enumerate(raw):
            start = float(segment.get("start") or 0)
            end = float(segment.get("end") or 0)
            text = str(segment.get("text") or "").strip()
            if not text or end <= start:
                continue
            if material_duration > 0:
                start = min(start, material_duration)
                end = min(end, material_duration)
            if end - start <= 0.05:
                continue
            context = norms[segment_index]
            if segment_index > 0:
                context += norms[segment_index - 1]
            if segment_index + 1 < len(norms):
                context += norms[segment_index + 1]
            next_gap = 0.0
            if segment_index + 1 < len(raw):
                next_gap = max(0.0, float(raw[segment_index + 1].get("start") or 0) - end)
            segments.append({
                "id": len(segments),
                "material_index": material_index,
                "path": path,
                "name": material.get("name"),
                "start": round(start, 3),
                "end": round(end, 3),
                "duration": round(end - start, 3),
                "abs_start": round(offset + start, 3),
                "abs_end": round(offset + end, 3),
                "abs_mid": round(offset + (start + end) / 2, 3),
                "text": text,
                "bigrams": text_bigrams(context),
                "chars": _content_chars(context),
                "next_gap": round(next_gap, 3),
            })
    segments.sort(key=lambda item: (item["abs_start"], item["material_index"]))
    return segments, offsets, total_source


def _overlap(a_start: float, a_end: float, b_start: float, b_end: float) -> float:
    return max(0.0, min(a_end, b_end) - max(a_start, b_start))


def _position_prior(segment: dict, expected: float, total_source: float) -> float:
    span = max(60.0, total_source * 0.18)
    return max(0.0, 1.0 - abs(segment["abs_mid"] - expected) / span)


def build_idf_tables(segments: list[dict]) -> tuple[dict[str, float], dict[str, float]]:
    """按素材转写算 bigram / 单字的稀有度权重。

    原先的 `_relevance` 里单字重合占 0.55，而「他/的/了/是」这类常用字几乎每句都有，
    会把分数虚抬一大截（对齐分普遍 0.2–0.3，大半是这个噪声）。
    稀有词（离婚证、彩礼、揭穿）才是「这一格画面就在讲这件事」的强信号。
    """
    df_bigram: dict[str, int] = {}
    df_char: dict[str, int] = {}
    for segment in segments:
        for gram in set(segment.get("bigrams") or ()):
            df_bigram[gram] = df_bigram.get(gram, 0) + 1
        for char in set(segment.get("chars") or ()):
            df_char[char] = df_char.get(char, 0) + 1
    total = max(1, len(segments))
    idf_bigram = {gram: math.log(1.0 + total / (1.0 + count)) for gram, count in df_bigram.items()}
    idf_char = {char: math.log(1.0 + total / (1.0 + count)) for char, count in df_char.items()}
    return idf_bigram, idf_char


def _relevance(
    cue_grams: set[str],
    cue_chars: set[str],
    segment: dict,
    idf_bigram: dict[str, float] | None = None,
    idf_char: dict[str, float] | None = None,
) -> float:
    """中文台词相关性：bigram 精确重合（措辞一致时高）+ unigram 实词重合（改写/同义时兜底）。

    传入 idf 表时按稀有度加权：常用字权重趋近 0，稀有词主导打分。
    """
    if not cue_grams and not cue_chars:
        return 0.0
    seg_chars = segment.get("chars") or set()
    seg_grams = segment.get("bigrams") or set()
    if idf_bigram and idf_char:
        weight_grams = sum(idf_bigram.get(gram, 0.0) for gram in cue_grams) or 1e-6
        weight_chars = sum(idf_char.get(char, 0.0) for char in cue_chars) or 1e-6
        bigram = sum(idf_bigram.get(gram, 0.0) for gram in cue_grams & seg_grams) / weight_grams
        unigram = sum(idf_char.get(char, 0.0) for char in cue_chars & seg_chars) / weight_chars
        return 0.65 * bigram + 0.35 * unigram
    bigram = len(cue_grams & seg_grams) / len(cue_grams) if cue_grams else 0.0
    unigram = len(cue_chars & seg_chars) / len(cue_chars) if cue_chars else 0.0
    return 0.45 * bigram + 0.55 * unigram


def align_cue_to_source(
    cue: dict,
    segment_list: list[dict],
    used_ids: set[int],
    prev_abs: float | None,
    total_source: float,
    expected: float,
    window_radius: float,
    cue_grams: set[str],
    cue_chars: set[str],
    prev_segment: dict | None = None,
    avoid_starts: set[float] | None = None,
    need_duration: float = 0.0,
    idf_bigram: dict[str, float] | None = None,
    idf_char: dict[str, float] | None = None,
) -> dict:
    """为一条 cue 选最佳源 segment。

    v3.1 调参：语义相关（unigram+bigram）为主（0.82），进度先验为辅（0.18）；
    允许在同一段剧情内小幅回溯（不再硬性禁止回退），避免「hook/倒叙」把后续句子
    逼到后面章节、造成画面与解说错位。候选池 = 「上一条对齐位置前方/后方窗口」
    与「预期进度窗口」的并集，既允许回溯也允许跨集追进度。
    """
    back_radius = 2.0
    # 递进优先：半径从 60–120 秒收到 45 秒内，避免语义一相似就跳到别处
    forward_radius = max(25.0, min(45.0, total_source * 0.04))
    candidates = segment_list
    if prev_abs is not None:
        near = [
            segment for segment in segment_list
            if prev_abs - back_radius <= segment["abs_start"] <= prev_abs + forward_radius
        ]
        if len(near) < 6:
            # 前面素材用完了：允许一次更大的向前跳跃，但仍不允许大幅回溯
            near = [
                segment for segment in segment_list
                if prev_abs - back_radius <= segment["abs_start"]
            ] or segment_list
        candidates = near
    # 内容优先：解说讲什么，就要什么画面——候选池是整条素材时间轴，
    # 「离上一镜近」「剧情进度合适」都只当加分项。
    # （旧实现只给 ±30% 总时长的窗口，三分钟之后进度跑到结尾，前面的集就用不到了，
    #   于是后半段画面全挤在最后几集，看起来就是「三分钟以后对不上」。）
    # 进度带：解说按剧情往前推，画面也必须在「这一句该出现的位置」附近选；
    # 只有相关性极强的锚点（道具/台词原句）才允许跳出带外。
    if expected and total_source:
        band = max(45.0, total_source * 0.12)
        inside = [seg for seg in candidates if abs(float(seg["abs_start"]) - float(expected)) <= band]
        strong = [
            seg for seg in candidates
            if _relevance(cue_grams, cue_chars, seg, idf_bigram, idf_char) >= 0.55
        ]
        merged: list[dict] = []
        seen_seg: set[int] = set()
        for seg in inside + strong:
            if int(seg["id"]) in seen_seg:
                continue
            seen_seg.add(int(seg["id"]))
            merged.append(seg)
        if len(merged) >= 3:
            candidates = merged

    avoid = avoid_starts or set()
    best: dict | None = None
    for segment in candidates:
        relevance = _relevance(cue_grams, cue_chars, segment, idf_bigram, idf_char)
        position = _position_prior(segment, expected, total_source)
        if prev_abs is not None:
            # 内容说话：相关性为主，邻近和进度只做排序微调
            distance = float(segment["abs_start"]) - prev_abs
            closeness = max(0.0, 1.0 - abs(distance) / max(30.0, total_source * 0.5))
            score = 0.66 * relevance + 0.16 * closeness + 0.18 * position
        else:
            score = 0.88 * relevance + 0.12 * position
        # 进度护栏：解说讲到后半段，画面却被内容相似的前几集吸走，
        # 成片就会「三分钟以后对不上」。离解说进度太远的候选直接压价。
        if abs(float(segment["abs_start"]) - float(expected)) > total_source * 0.22:
            score *= 0.5
        if prev_segment is not None:
            if segment["material_index"] == prev_segment["material_index"]:
                # 与上一镜头时间重叠 = 观众看到同一格再放一遍（「画面卡住」的元凶）
                prev_end = float(prev_segment.get("abs_end") or 0.0)
                if float(segment["abs_start"]) < prev_end - 0.2:
                    score *= 0.30
                gap = segment["abs_start"] - prev_segment["abs_end"]
                score += 0.05 if -0.05 <= gap <= 3.0 else 0.01
                # 同一段静止画面连用两格 = 观众看不出这里切了镜头（蛋糕特写重复那次），
                # 紧邻同一时刻的候选直接压下去，逼它换一段画面。
                # 镜头变长之后 2.5s 内的画面基本还是同一格，阈值从 1.5s 提到 2.5s
                if abs(segment["abs_start"] - prev_segment["abs_start"]) < 2.5:
                    score *= 0.30
            else:
                material_gap = segment["material_index"] - prev_segment["material_index"]
                if material_gap == 1:
                    score += 0.03
                if material_gap < -1:
                    score *= 0.55       # 跨集倒退：只有语义明显更强才允许（闪回/复述）
                elif material_gap > 3:
                    score *= 0.85       # 一次跳太多集：轻度抑制，保持剧情连续
        if need_duration > 0.5:
            # 一句解说配一个镜头：段落本身够长，画面才不会为了凑时长而飘走
            length = float(segment.get("abs_end", 0.0)) - float(segment.get("abs_start", 0.0))
            if length > 0:
                fit = min(1.0, length / need_duration)
                score += 0.06 * (fit - 1.0)
        if prev_abs is not None:
            if segment["abs_start"] < prev_abs - 5.0:
                score *= 0.88          # 小幅回溯可接受，大跨度回溯仍降权
            elif segment["abs_start"] > prev_abs + forward_radius:
                score *= 0.90
        if avoid:
            nearest = min(abs(float(segment["abs_start"]) - float(used)) for used in avoid)
            if nearest < 1.5:
                score *= 0.12          # 几乎同一格：解说连着讲也别原地循环
            elif nearest < 4.0:
                score *= 0.45          # 太近：像卡带
            elif nearest < 8.0:
                score *= 0.8
        if segment["id"] in used_ids:
            score *= 0.75              # 同一段素材重复选中就压价：重复画面观众一眼看得出来
        if best is None or score > best["score"]:
            best = {"segment": segment, "relevance": relevance, "score": score}
    # 低分救回：本窗口里没有一句台词对得上时（解说在描述画面动作/道具），
    # 允许到更远的未来里找「内容真对得上」的镜头——源片台词常常几十秒后才出现一次。
    # 只有相关性明显更高才带走，避免画面乱跳。
    if prev_abs is not None:
        local_rel = best["relevance"] if best else 0.0
        if local_rel < 0.22:
            wide_best: tuple[float, dict] | None = None
            wide_limit = max(120.0, forward_radius)
            for segment in segment_list:
                if segment["id"] in used_ids:
                    continue
                if segment["abs_start"] < prev_abs - wide_limit:
                    continue
                if segment["abs_start"] > prev_abs + wide_limit:
                    continue
                relevance = _relevance(cue_grams, cue_chars, segment, idf_bigram, idf_char)
                if wide_best is None or relevance > wide_best[0]:
                    wide_best = (relevance, segment)
            if wide_best and wide_best[0] > local_rel + 0.12:
                best = {"segment": wide_best[1], "relevance": wide_best[0],
                        "score": 0.74 * wide_best[0]}

    # 稀有词锚定：解说里出现「创可贴」「离婚证」这类原片台词明说过的词时，
    # 对应画面往往在时间轴上离上一镜头很远（插叙/闪回），被「只能往前推」的窗口挡在门外。
    # 只要它明显更相关，就允许跳过去——「说到什么就给什么」比镜头顺序更重要。
    if idf_bigram and cue_grams:
        rare = sorted(cue_grams, key=lambda gram: idf_bigram.get(gram, 0.0), reverse=True)[:3]
        rare = {gram for gram in rare if idf_bigram.get(gram, 0.0) > 0}
        if rare:
            anchor_best: tuple[float, dict] | None = None
            for segment in segment_list:
                if segment["id"] in used_ids:
                    continue
                if not (rare & (segment.get("bigrams") or set())):
                    continue
                relevance = _relevance(cue_grams, cue_chars, segment, idf_bigram, idf_char)
                if anchor_best is None or relevance > anchor_best[0]:
                    anchor_best = (relevance, segment)
            if anchor_best and (best is None or anchor_best[0] > best["relevance"] + 0.10):
                best = {"segment": anchor_best[1], "relevance": anchor_best[0],
                        "score": 0.82 * anchor_best[0]}
    # 硬性防重复：选中的起点如果和已用画面撞在 1.5 秒内，换成「离已用画面最远」的候选。
    if best is not None and avoid:
        def _dist(seg: dict) -> float:
            return min(abs(float(seg["abs_start"]) - float(used)) for used in avoid)
        if _dist(best["segment"]) < 1.5:
            fresh = [seg for seg in candidates if _dist(seg) >= 1.5]
            if not fresh:
                fresh = [seg for seg in segment_list if _dist(seg) >= 1.5]
            if fresh:
                def _fresh_score(seg: dict) -> float:
                    rel = _relevance(cue_grams, cue_chars, seg, idf_bigram, idf_char)
                    if prev_abs is None:
                        return rel
                    reach = max(30.0, total_source * 0.5)
                    near = max(0.0, 1.0 - abs(float(seg["abs_start"]) - prev_abs) / reach)
                    return 0.55 * rel + 0.45 * near
                pick = max(fresh, key=_fresh_score)
                best = {"segment": pick,
                        "relevance": _relevance(cue_grams, cue_chars, pick, idf_bigram, idf_char),
                        "score": best.get("score", 0.0)}

    if best is None or best["relevance"] < 0.08:
        floor = (prev_abs - 3.0) if prev_abs is not None else None
        pool = [
            segment for segment in segment_list
            if segment["id"] not in used_ids and (floor is None or segment["abs_start"] >= floor)
        ]
        if not pool:
            pool = [segment for segment in segment_list if floor is None or segment["abs_start"] >= floor] or segment_list
        # 完全对不上台词时，宁可「留在原场景」也别顺着往下滑一格——
        # 顺推会让画面和解说各走各的（讲通知书却给到妈妈的手指）。
        if prev_abs is not None:
            # 「留在原场景」也要往前走：贴着上一格选会变成同一帧连播（观众说的画面卡住）。
            stay = [
                segment for segment in pool
                if prev_abs + 1.2 <= segment["abs_start"] <= prev_abs + 8.0
            ]
            if stay:
                fallback = min(stay, key=lambda segment: abs(segment["abs_start"] - (prev_abs + 2.0)))
            else:
                fallback = min(pool, key=lambda segment: abs(segment["abs_mid"] - expected))
        else:
            fallback = min(pool, key=lambda segment: abs(segment["abs_mid"] - expected))
        best = {
            "segment": fallback,
            "relevance": _relevance(cue_grams, cue_chars, fallback, idf_bigram, idf_char),
            "score": 0.3 * _position_prior(fallback, expected, total_source),
        }
    used_ids.add(best["segment"]["id"])
    return best


def build_segment_windows(segment_list: list[dict], min_duration: float, max_duration: float) -> list[dict]:
    """把相邻转写段合并成完整句窗口（真实 ASR 段普遍 <3s，单段凑不出 3–8s 原片句）。

    窗口从某段起点开始、向后扩到时长落入 [min_duration, max_duration]；
    complete = 以。！？…结尾；pause = 下一段前有自然停顿或已到素材末尾。
    """
    by_material: dict[int, list[dict]] = {}
    for segment in segment_list:
        by_material.setdefault(segment["material_index"], []).append(segment)
    windows: list[dict] = []
    for material_index, material_segments in by_material.items():
        material_segments.sort(key=lambda item: item["start"])
        count = len(material_segments)
        for start_index in range(count):
            start_segment = material_segments[start_index]
            texts: list[str] = []
            for end_index in range(start_index, count):
                segment = material_segments[end_index]
                duration = float(segment["end"]) - float(start_segment["start"])
                if duration > max_duration + 1e-6:
                    break
                texts.append(segment["text"])
                if duration < min_duration - 1e-6:
                    continue
                text = "".join(texts)
                if len(normalize_text(text)) < 2:
                    continue
                last = material_segments[end_index]
                windows.append({
                    "material_index": material_index,
                    "path": start_segment["path"],
                    "name": start_segment["name"],
                    "start": round(float(start_segment["start"]), 3),
                    "end": round(float(last["end"]), 3),
                    "duration": round(duration, 3),
                    "abs_start": round(float(start_segment["abs_start"]), 3),
                    "abs_end": round(float(last["abs_end"]), 3),
                    "abs_mid": round((float(start_segment["abs_start"]) + float(last["abs_end"])) / 2, 3),
                    "text": text,
                    "complete": bool(re.search(r"[。！？!?…]$", last["text"])),
                    "pause": last.get("next_gap", 0.0) >= 0.25 or end_index == count - 1,
                })
    windows.sort(key=lambda item: item["abs_start"])
    return windows


ORIGINAL_BOUNDARY_GAP = 0.45      # 段与段之间≥0.45 秒的空档，才算「这句话说完了」
ORIGINAL_SOFT_GAP = 0.30          # 配合句末语气词时，0.30 秒的空档也算断句
ORIGINAL_MICRO_GAP = 0.12         # 语气词 + 这个小空档，够判断是一次真正的收尾
ORIGINAL_OVERFLOW = 1.35          # 为了等到句末，允许比 max_duration 长这么多倍
SENTENCE_TAIL_PARTICLES = "了啦吧吗呢啊呀哦嘛哈呗咯嘞哇"


def boundary_score(text: str, next_gap: float, last_segment: bool) -> float:
    """给「这一段结尾是不是一句话的结束」打分（ASR 文本没有标点，只能看空档 + 语气词）。

    实测数据（19 分钟素材 / 517 个段间空档）：62.7% 的空档是 0（连续说话），
    ≥0.45 秒的只占 20%，所以单看空档会把「逗号停顿」当成句末，
    把「翻成了两层小楼外加…」这种半句当成整句。加语气词条件后，
    只有「语气词 + 小停顿」或「明显大停顿」才算收尾。
    """
    body = str(text or "").strip()
    if not body:
        return 0.0
    score = 0.0
    if re.search(r"[。！？!?…]$", body):
        score += 2.0
    if next_gap >= 0.70:
        score += 2.0
    elif next_gap >= ORIGINAL_BOUNDARY_GAP:
        score += 1.5
    elif next_gap >= ORIGINAL_SOFT_GAP:
        score += 1.0
    elif next_gap >= ORIGINAL_MICRO_GAP:
        score += 0.5
    if body[-1] in SENTENCE_TAIL_PARTICLES and next_gap >= ORIGINAL_MICRO_GAP:
        score += 0.8
    if last_segment:
        score += 1.0
    return score


def build_sentence_windows(
    segment_list: list[dict],
    min_duration: float,
    max_duration: float,
    min_score: float = 1.5,
) -> list[dict]:
    """按「整句」切原片窗口：起点和收尾都落在句界上。

    老的 build_segment_windows 是「凑够时长就停」：起点固定、长度落在
    [min,max] 就合法，于是窗口经常从半句开始、停在半句上——成片里就是
    原片说到一半突然切回解说、或者一开口就是半句话。

    这里先把每集 ASR 段按 boundary_score 切成句子（段尾达到句末标准就收），
    再把过短的句子并到下一句（保证 ≥ min_duration），最后每个「整句」出一个窗口：
    起点＝句首、收尾＝句末。凑不够 min_duration 的孤句直接不要——
    宁可这段不插原声，也不要插半句话。
    """
    by_material: dict[int, list[dict]] = {}
    for segment in segment_list:
        by_material.setdefault(int(segment["material_index"]), []).append(segment)
    windows: list[dict] = []
    for material_index, segments in by_material.items():
        segments.sort(key=lambda item: float(item["start"]))
        count = len(segments)
        if not count:
            continue

        def gap_after(j: int) -> float:
            if j + 1 >= count:
                return 99.0
            return float(segments[j + 1]["start"]) - float(segments[j]["end"])

        # 1) 切句：优先撞真正的句末；一段台词太长（中间全是 0 空档）时，
        #    退而求其次切在「这场对话里最大的那个停顿」上，并标记 forced
        sentences: list[tuple[int, int, bool]] = []
        a = 0
        soft_cap = max_duration * ORIGINAL_OVERFLOW
        while a < count:
            best_j, best_score = a, -1.0
            j = a
            while j < count:
                score = boundary_score(str(segments[j].get("text") or ""), gap_after(j), j == count - 1)
                if score > best_score:
                    best_score, best_j = score, j
                duration = float(segments[j]["end"]) - float(segments[a]["start"])
                if score >= min_score:
                    best_j = j
                    break
                if duration > soft_cap:
                    break
                j += 1
            end_index = best_j if best_score >= min_score else max(best_j, a)
            end_index = min(end_index, count - 1)
            forced = boundary_score(
                str(segments[end_index].get("text") or ""), gap_after(end_index), end_index == count - 1
            ) < min_score
            sentences.append((a, end_index, forced))
            a = end_index + 1

        # 2) 太短的句子并到下一句（保证 ≥ min_duration；不把 forced 句和整句混在一起）
        units: list[tuple[int, int, bool]] = []
        for a, b, forced in sentences:
            duration = float(segments[b]["end"]) - float(segments[a]["start"])
            if units:
                pa, pb, pforced = units[-1]
                prev_duration = float(segments[pb]["end"]) - float(segments[pa]["start"])
                if (prev_duration < min_duration - 1e-6 and not pforced
                        and prev_duration + duration <= soft_cap):
                    units[-1] = (pa, b, forced)
                    continue
            units.append((a, b, forced))
        # 3) 末尾太短的并回上一句
        if len(units) >= 2:
            la, lb, _lf = units[-1]
            last_duration = float(segments[lb]["end"]) - float(segments[la]["start"])
            if last_duration < min_duration - 1e-6:
                pa, _pb, pforced = units[-2]
                units[-2] = (pa, lb, pforced)
                units.pop()

        for a, b, forced in units:
            start_segment = segments[a]
            last = segments[b]
            duration = float(last["end"]) - float(start_segment["start"])
            if duration < 1.0:
                continue
            text = "".join(str(seg.get("text") or "") for seg in segments[a:b + 1])
            if len(normalize_text(text)) < 2:
                continue
            next_gap = gap_after(b)
            score = boundary_score(str(last.get("text") or ""), next_gap, b == count - 1)
            start_gap = (float(start_segment["start"]) - float(segments[a - 1]["end"])) if a > 0 else 99.0
            windows.append({
                "material_index": material_index,
                "path": start_segment["path"],
                "name": start_segment.get("name"),
                "start": round(float(start_segment["start"]), 3),
                "end": round(float(last["end"]), 3),
                "duration": round(duration, 3),
                "abs_start": round(float(start_segment["abs_start"]), 3),
                "abs_end": round(float(start_segment["abs_start"]) + duration, 3),
                "abs_mid": round((float(start_segment["abs_start"]) + float(last["end"])) / 2, 3),
                "text": text,
                # complete：收尾真的落在句末（会有停顿/语气词）；forced：退而求其次切在最大停顿上
                "complete": not forced,
                "forced": forced,
                "pause": next_gap >= ORIGINAL_MICRO_GAP,
                "boundary_gap": round(next_gap, 3),
                "start_gap": round(start_gap, 3),
                "boundary_score": round(score, 2),
            })
    windows.sort(key=lambda item: item["abs_start"])
    return windows


TEASER_WORDS = (
    "离婚", "离婚证", "出轨", "小三", "背叛", "滚", "滚出去", "跪下", "耳光", "撕",
    "打", "签字", "骗子", "凭什么", "净身出户", "不要脸", "假的", "孩子", "钱", "婚",
)


def build_teaser_windows(
    segment_list: list[dict],
    min_seconds: float = 9.0,
    max_seconds: float = 20.0,
) -> list[dict]:
    """给开场钩子造候选：只在**大停顿**上收尾，保证这句台词说完整。

    两个坑（2026-11-06 实测）：
    1. 转写里每段的时间戳是「这句台词开始的时间」，`duration` 全是 0——
       按固定 0.4 秒累加会把切点落在话中间，听起来就是「说着说着突然中断」；
    2. ASR 文本没有标点，判不出句子结束，只能看段与段之间的空白：
       普通换气 1–1.8 秒，**一个意思说完通常在 2.2 秒以上**。
    """
    by_material: dict[int, list[dict]] = {}
    for segment in segment_list:
        by_material.setdefault(int(segment["material_index"]), []).append(segment)
    windows: list[dict] = []
    for material_index, segments in by_material.items():
        segments.sort(key=lambda item: float(item["start"]))
        count = len(segments)
        # 估每段实际说话时长：取「到下一段的间隔」和「按字数估算」的较小值
        spans: list[float] = []
        for index, segment in enumerate(segments):
            start_at = float(segment["start"])
            if index + 1 < count:
                gap = max(0.0, float(segments[index + 1]["start"]) - start_at)
            else:
                gap = 3.0
            spoken = max(0.9, min(gap, len(normalize_text(segment.get("text") or "")) / 5.0))
            spans.append(spoken)
        for i in range(count):
            origin = float(segments[i]["start"])
            for j in range(i, count):
                # 用「墙钟时长」算：从第 i 段开说到第 j 段说完（含中间的停顿），
                # 否则算出来的是「说话秒数」，实际会跨到两倍长
                acc = float(segments[j]["start"]) + spans[j] - origin
                if acc < min_seconds:
                    continue
                if acc > max_seconds:
                    break
                if j + 1 < count:
                    gap = (float(segments[j + 1]["start"]) - float(segments[j]["start"])
                           - spans[j])
                else:
                    gap = 99.0
                if gap < 2.2:          # 只有大停顿才算「话说完」
                    continue
                text = " ".join(str(seg.get("text") or "") for seg in segments[i:j + 1])
                if len(normalize_text(text)) < 8:
                    break
                windows.append({
                    "material_index": material_index,
                    "path": segments[i]["path"],
                    "name": segments[i].get("name"),
                    "start": float(segments[i]["start"]),
                    "duration": round(acc, 3),
                    "abs_start": float(segments[i]["abs_start"]),
                    "abs_end": float(segments[i]["abs_start"]) + acc,
                    "text": text,
                    "voiced_end": round(float(segments[j]["start"]) + spans[j], 3),
                    "complete": True,
                    "pause": True,
                })
                break
    return windows


def pick_teaser_clip(
    original_windows: list[dict],
    used_spans: list[tuple[float, float]],
    min_seconds: float = 4.5,
    max_seconds: float = 7.0,
) -> dict | None:
    """开场钩子：从全片挑一段冲突最猛的原片段，用原声直接开场。

    参考片那种「先甩一记狠的再讲」的做法——第一秒就要有吵架/撕文件/下跪，
    没有这种画面，观众根本不会停下来听解说。允许跨集取（钩子本来就是预告），
    但长度压在 4.5–7 秒，说完就转回正文。
    """
    best: tuple[float, dict] | None = None
    for window in original_windows:
        text = str(window.get("text") or "")
        if len(normalize_text(text)) < 6:
            continue
        if float(window.get("duration") or 0) < 3.0:
            continue
        if any(_overlap(window["abs_start"], window["abs_end"], start, end) > 0.1
               for start, end in used_spans):
            continue
        score = sum(1.0 for word in TEASER_WORDS if word in text)
        score += sum(0.6 for mark in "！!？?" if mark in text)
        duration = float(window["duration"])
        if min_seconds <= duration <= max_seconds:
            score += 0.8
        else:
            score -= 0.4
        # 开场把话说完比什么都重要：句尾收住的窗口优先
        if window.get("complete"):
            score += 2.0
        else:
            score -= 1.0
        if best is None or score > best[0]:
            best = (score, window)
    if best is None or best[0] < 1.2:
        return None
    window = dict(best[1])
    natural = float(window["duration"])
    if window.get("complete") and natural > max_seconds:
        # 这句话本来就是完整的：宁可多留一点尾巴，也不要为了凑时长切成半句
        window["duration"] = round(min(natural, max_seconds * 1.4), 3)
    else:
        window["duration"] = round(max(min_seconds, min(max_seconds, natural)), 3)
    window["abs_end"] = window["abs_start"] + window["duration"]
    return window


def pick_hook_window(hook_windows: list[dict], total_source: float) -> dict | None:
    """hotOpening：素材 1–3 中含冲突/悬念关键词的 2.5–6s 完整句，取分最高。

    优先从素材 1（剧情开头）取，保证 hook 后旁白能顺着往下讲；素材 1 无候选时再到 2、3。
    """
    scored: list[tuple[float, dict]] = []
    for window in hook_windows:
        if window["material_index"] > 2:
            continue
        hits = sum(1 for keyword in HOOK_KEYWORDS if keyword in window["text"])
        duration_pref = 1.0 - min(1.0, abs(window["duration"] - 3.5) / 3.0)
        early = max(0.0, 1.0 - window["abs_start"] / max(60.0, total_source * 0.03))
        bonus = 1.2 if window["complete"] else 0.0
        scored.append((hits * 2.0 + duration_pref * 0.6 + early * 1.2 + bonus, window))
    for material_index in (0, 1, 2):
        pool = [pair for pair in scored if pair[1]["material_index"] == material_index]
        if pool:
            pool.sort(key=lambda pair: pair[0], reverse=True)
            return pool[0][1]
    return None


def pick_original_window(
    original_windows: list[dict],
    search_from: float,
    floor_abs: float,
    ahead_max: float,
    used_spans: list[tuple[float, float]],
    narration_spans: list[tuple[float, float]],
    keep_materials: set[int] | None = None,
    loose_windows: list[dict] | None = None,
) -> dict | None:
    """从当前剧情位置向后找 3–8s、≥5 字的完整原片段，不与已用窗口重叠；找不到返回 None。

    keep_materials：只在这些素材（集）里挑。原声穿插必须和正在讲的这一段同一条剧情线，
    否则观众会看到「讲的是第 8 集，突然插一段第 20 集的吵架」，剧情直接断掉。

    loose_windows：老口径（凑够时长就停，可能停在半句）的窗格。只在
    「完整句」窗口一个都挑不出来时才用，保证原片穿插优先「把话说完」。
    """

    def select(pool: list[dict]) -> dict | None:
        for ahead in (ahead_max, ahead_max * 2.0):
            candidates = []
            for window in pool:
                if keep_materials and window.get("material_index") not in keep_materials:
                    continue
                if window["abs_start"] < floor_abs or window["abs_start"] > search_from + ahead:
                    continue
                if len(normalize_text(window["text"])) < 5:
                    continue
                if any(_overlap(window["abs_start"], window["abs_end"], start, end) > 0.4
                       for start, end in used_spans):
                    continue
                if any(_overlap(window["abs_start"], window["abs_end"], start, end) > 1.0
                       for start, end in narration_spans):
                    continue
                candidates.append(window)
            if not candidates:
                continue
            best: tuple[float, dict] | None = None
            for window in candidates:
                distance = abs(window["abs_start"] - search_from)
                if window["abs_start"] < search_from:
                    distance += 5.0  # 小回退加罚
                duration_pref = 1.0 - min(1.0, abs(window["duration"] - ORIGINAL_PREFERRED_V3) / 3.0)
                punctuation = 1.2 if window["complete"] else 0.0
                natural_pause = 0.6 if (not window["complete"] and window["pause"]) else 0.0
                score = punctuation + natural_pause + duration_pref * 0.8 - min(distance, 900.0) / 900.0
                if best is None or score > best[0]:
                    best = (score, window)
            return best[1]
        return None

    # ① 只挑「话说完」的窗口 ② 退到全部窗口 ③ 最后才用老口径里「至少有一次换气」的窗口
    picked = select([window for window in original_windows if window.get("complete")])
    if picked is None:
        picked = select(original_windows)
    if picked is None and loose_windows:
        picked = select([window for window in loose_windows if window.get("pause")])
    return picked


def entry_cue_indices(entry: dict) -> list[int]:
    """EDL 条目覆盖的 cue 列表（v3 合并镜头带 cueIndices，旧 EDL 回落到 cue）。

    hook 段也要认：爆款开头现在挂第一整句的口播，音轨和字幕都得按它来切。
    """
    if str(entry.get("kind")) not in ("narration", "hook"):
        return []
    indices = entry.get("cueIndices")
    if indices:
        result = []
        for value in indices:
            try:
                result.append(int(value))
            except (TypeError, ValueError):
                continue
        if result:
            return result
    if entry.get("cue") is not None and int(entry["cue"]) >= 0:
        return [int(entry["cue"])]
    return []




def _enforce_story_band(edl: list[dict], segment_list: list[dict],
                        total_source: float, offsets: dict[str, float],
                        band_ratio: float = 0.12) -> int:
    """把整条旁白按「顺序 + 内容」重排画面（最后一道保险）。

    规则：
      1. 从头往后扫，每个镜头只在「上一镜头之后（允许回退 15 秒）」的未用素材里挑；
      2. 挑选标准 = 内容相关为主，离解说进度近为辅；
      3. 后备池用完了才允许复用，且不许和上一镜头撞在同一格。
    这样旁白讲到哪，画面就走到哪：既不会三分钟之后全对不上，也不会反复放同一段。
    """
    rows = [row for row in edl if str(row.get("kind")) == "narration"]
    if len(rows) < 4 or not segment_list or total_source <= 0:
        return 0
    idf_bigram, idf_char = build_idf_tables(segment_list)
    used: set[int] = set()
    last_abs = 0.0          # 从片头开始往前推，第一句必须落在开头那段剧情里
    moved = 0
    for position, row in enumerate(rows):
        if str(row.get("alignmentSource") or "fallback") in ("model", "pinned"):
            # 已确认的答案只参与剧情游标，不得被这一道兜底重排覆盖。
            locked_path = str(row.get("material") or "")
            locked_abs = float(offsets.get(locked_path, 0.0)) + float(row.get("start") or 0.0)
            last_abs = max(last_abs, locked_abs)
            nearest = min(
                segment_list,
                key=lambda seg: (
                    0 if str(seg.get("path") or "") == locked_path else 1,
                    abs(float(seg.get("abs_start") or 0.0) - locked_abs),
                ),
            )
            used.add(int(nearest["id"]))
            continue
        target = (position + 0.5) / len(rows) * float(total_source)
        # 有语义锚点就用锚点：均匀进度只是「第几句 / 总句数」的比例猜测，
        # 解说一浓缩（前几集讲很久、结尾几集几句话带过）就会整体错位，
        # 收尾更是被按回中段，成片结尾对不上就是这么来的。
        anchor = float(row.get("anchorAbs") or 0.0)
        if anchor > 0.0:
            target = min(float(total_source), anchor)
        grams = text_bigrams(str(row.get("text") or ""))
        chars = _content_chars(str(row.get("text") or ""))
        # 目标位置优先：第 i 句按进度落在 (i+0.5)/N 处，只在目标附近的小窗口里挑，
        # 窗口内用相关性决定选哪一格。目标单调 → 画面天然不会倒退。
        step = float(total_source) / max(1, len(rows))
        target_abs = max(float(last_abs) + 0.2, target)
        pool: list[dict] = []
        for half in (6.0, 12.0, 25.0, 60.0):
            pool = [
                seg for seg in segment_list
                if int(seg["id"]) not in used
                and abs(float(seg["abs_start"]) - target_abs) <= half
            ]
            if len(pool) >= 2:
                break
        if not pool:
            pool = [
                seg for seg in segment_list
                if int(seg["id"]) not in used and float(seg["abs_start"]) >= float(last_abs) + 0.2
            ]
        if not pool:
            pool = [seg for seg in segment_list if int(seg["id"]) not in used] or segment_list

        def _score(seg: dict) -> float:
            rel = _relevance(grams, chars, seg, idf_bigram, idf_char)
            prox = max(0.0, 1.0 - abs(float(seg["abs_start"]) - target_abs) / max(10.0, step * 3.0))
            return 0.70 * rel + 0.30 * prox

        best = max(pool, key=_score)
        best_abs = float(best["abs_start"])
        # 只在这一格确实离上一镜头太近（同一帧）时才顺延
        if abs(best_abs - last_abs) < 1.0 and len(pool) > 1:
            alt = max((seg for seg in pool if abs(float(seg["abs_start"]) - best_abs) >= 1.0),
                      key=_score, default=best)
            best = alt
            best_abs = float(best["abs_start"])
        local = max(0.0, best_abs - float(offsets.get(str(best["path"]), 0.0)))
        changed = (str(row.get("material") or "") != str(best["path"])
                   or abs(float(row.get("start") or 0.0) - local) > 0.2)
        row["material"] = str(best["path"])
        row["name"] = str(best.get("name") or "")
        row["start"] = round(local, 3)
        row["storyBandFixed"] = True
        used.add(int(best["id"]))
        last_abs = best_abs
        if changed:
            moved += 1

    # 第二遍：原片穿插段也必须在时间线上「跟着走」。
    # 以前它们是按爆点/预算全局挑的，结果 21 集结尾插完又跳回 17 集，
    # 观众看到的就是「穿插时间线错乱」。
    abs_of = lambda row: float(offsets.get(str(row.get("material") or ""), 0.0)) + float(row.get("start") or 0.0)
    cursor = 0.0
    for position, row in enumerate(edl):
        if str(row.get("kind")) != "original":
            if str(row.get("kind")) in ("narration", "hook"):
                cursor = max(cursor, abs_of(row))
            continue
        # 下一段旁白的位置 = 这一刀的右边界
        right = float(total_source)
        for nxt in edl[position + 1:]:
            if str(nxt.get("kind")) in ("narration", "hook"):
                right = max(cursor + 1.0, abs_of(nxt))
                break
        candidates = [
            seg for seg in segment_list
            if int(seg["id"]) not in used
            and cursor + 0.2 <= float(seg["abs_start"]) <= max(cursor + 1.0, right)
        ]
        if not candidates:
            candidates = [
                seg for seg in segment_list
                if int(seg["id"]) not in used and float(seg["abs_start"]) >= cursor + 0.2
            ]
        if not candidates:
            continue
        pick = min(candidates, key=lambda seg: float(seg["abs_start"]))
        local = max(0.0, float(pick["abs_start"]) - float(offsets.get(str(pick["path"]), 0.0)))
        row["material"] = str(pick["path"])
        row["name"] = str(pick.get("name") or "")
        row["start"] = round(local, 3)
        # 文本标签跟着画面一起换，避免「文案↔画面」面板里写着别处的台词
        picked_text = str(pick.get("text") or "").strip()
        if picked_text:
            row["text"] = picked_text
        row["storyBandFixed"] = True
        used.add(int(pick["id"]))
        cursor = float(pick["abs_start"]) + float(row.get("duration") or 0.0)
        moved += 1
    return moved

def _dedupe_shot_reuse(edl: list[dict], materials: list[dict], fps: int = 25) -> int:
    """同一 (素材, 起点) 被多句解说重复使用时，把后面的镜头沿该素材往后挪。

    只改 start，不动 duration；挪不下（到素材末尾）就原样保留。
    """
    # 有些行是同一个 dict 的引用（对齐阶段 copy 出来的），先断开引用再改，
    # 否则挪一格等于全挪，画面看起来还是同一帧。
    seen_ids: set[int] = set()
    for position, row in enumerate(edl):
        if id(row) in seen_ids:
            edl[position] = dict(row)
        else:
            seen_ids.add(id(row))
    lengths: dict[str, float] = {}
    for item in materials or []:
        path = str(item.get("path") or "")
        lengths[path] = max(0.0, float(item.get("duration") or 0.0))
    used: set[tuple[str, int]] = set()
    shifted = 0
    for row in edl:
        if str(row.get("kind")) != "narration":
            continue
        path = str(row.get("material") or "")
        start = float(row.get("start") or 0.0)
        dur = float(row.get("duration") or 0.0)
        limit = lengths.get(path) or 0.0
        key = (path, int(round(start * 2)))          # 0.5 秒粒度
        if key in used:
            moved = None
            probe = start + 1.0
            while probe + dur <= (limit - 0.05 if limit else probe + dur):
                cand = (path, int(round(probe * 2)))
                if cand not in used:
                    moved = probe
                    break
                probe += 0.5
            if moved is None:
                used.add(key)
                continue
            row["start"] = round(moved, 3)
            row["deduped"] = True
            shifted += 1
            used.add((path, int(round(moved * 2))))
        else:
            used.add(key)
    return shifted


def _enforce_shot_continuity(edl: list[dict], segment_list: list[dict],
                             offsets: dict[str, float],
                             material_windows: list[tuple[float, float]],
                             material_durations: list[float],
                             fps: int = 25, config: dict | None = None,
                             same_material_only: bool = False) -> dict:
    """同一素材的相邻镜头必须往前走：不重叠、不倒带；连续镜头数和单集占比都要有上限。

    2026-11-26 成片实测：98 个镜头里 32 处相邻镜头画面重叠 ≥70%、11 处时间倒退
    （最狠的一处在 93.4s 倒退 33 秒），10.mp4 一个素材吃掉 42 个镜头、连续 63.7 秒不换集。
    观众看到的就是「剪了一刀但画面没变」和「画面倒着放」。

    只改 start 和素材归属，**绝不改 duration**——时间轴/字幕/配音都按 duration 拼。

    same_material_only：对应表（pinned）模式用。用户亲手选定的「这句配哪一集」是确认过的
    答案，可以修「同一集里画面往回放」，但不能把他选的集换成别的集，也不按配额逼他换集；
    这一集放不下就宁可留着那处回退，也不动他的选择。
    """
    config = config or {}
    rows = [row for row in edl if str(row.get("kind") or "") == "narration"]
    report = {"pushed": 0, "switched": 0, "kept": 0, "relaxed": 0}
    if len(rows) < 3 or not segment_list:
        return report
    try:
        max_run = max(2, min(20, int(config.get("maxSameMaterialRun") or 6)))
    except (TypeError, ValueError):
        max_run = 6
    try:
        quota_ratio = max(0.10, min(0.60, float(config.get("shotQuotaRatio") or 0.25)))
    except (TypeError, ValueError):
        quota_ratio = 0.25
    quota = max(3, int(round(len(rows) * quota_ratio)))
    idf_bigram, idf_char = build_idf_tables(segment_list)

    windows: dict[str, tuple[float, float]] = {}
    for item in segment_list:
        path = str(item.get("path") or "")
        if not path or path in windows:
            continue
        index = int(item.get("material_index") or 0)
        if 0 <= index < len(material_windows):
            windows[path] = material_windows[index]

    counts: dict[str, int] = {}
    last_end: dict[str, float] = {}
    run_path = ""
    run_len = 0
    for row in rows:
        path = str(row.get("material") or "")
        name = str(row.get("name") or "")
        duration = float(row.get("duration") or 0.0)
        start = float(row.get("start") or 0.0)
        if duration <= 0.1:
            continue
        low, high = windows.get(path) or (0.0, 0.0)
        if high <= 0.0:
            high = max(start + duration, material_durations[0] if material_durations else start + duration)
        if path == run_path:
            run_len += 1
        else:
            run_path, run_len = path, 1

        # 对应表模式不按「连续镜头数/单集占比」逼用户换集——那是他自己挑的
        need_switch = False if same_material_only else (
            run_len > max_run or counts.get(path, 0) >= quota)
        floor = last_end.get(path)
        if not need_switch and floor is not None and start < floor - 1e-3:
            # 同一素材已经放到这里了，新镜头只能从这一帧之后开始
            if floor + duration <= high - 1e-3:
                start = floor
                report["pushed"] += 1
            else:
                need_switch = True

        if need_switch:
            anchor_abs = float(offsets.get(path, 0.0)) + start
            text = str(row.get("text") or "")
            grams = text_bigrams(text)
            chars = _content_chars(text)
            protected = str(row.get("alignmentSource") or "") in ("model", "pinned")
            # 第一档门槛要够高：宁可在同一场戏里小幅回倒，也不要跳到别的集去
            # （门槛放到 0.18 会把「家人们看见没」配到另一集的路人镜头上）。
            gate = 0.50 if protected else 0.30

            def _pick(threshold: float, span: float) -> dict | None:
                chosen = None
                chosen_score = 0.0
                for segment in segment_list:
                    seg_path = str(segment.get("path") or "")
                    if same_material_only and seg_path != path:
                        continue        # 对应表模式不许换集：他只让修「同一集里往回放」
                    seg_start = float(segment.get("start") or 0.0)
                    seg_high = (windows.get(seg_path) or (0.0, 0.0))[1]
                    if seg_high <= 0.0 or seg_start + duration > seg_high - 1e-3:
                        continue
                    seg_floor = last_end.get(seg_path)
                    if seg_floor is not None and seg_start < seg_floor - 1e-3:
                        continue          # 这个素材也会倒下带
                    if seg_path == path:
                        if seg_start < (floor or 0.0) - 1e-3:
                            continue
                        if not same_material_only and run_len + 1 > max_run:
                            continue
                    elif counts.get(seg_path, 0) >= quota:
                        continue
                    relevance = _relevance(grams, chars, segment, idf_bigram, idf_char)
                    if relevance < threshold:
                        continue
                    # 只在「同一场戏」附近换，越远越不该换
                    proximity = max(0.0, 1.0 - abs(float(segment["abs_start"]) - anchor_abs) / span)
                    if proximity <= 0.0:
                        continue
                    score = 0.72 * relevance + 0.28 * proximity
                    if score > chosen_score:
                        chosen_score = score
                        chosen = segment
                return chosen

            best = _pick(gate, 60.0)
            if best is None and (floor is not None and start < floor - 1e-3):
                # 素材放不下了：这时候「不动」= 画面倒回去重放，比换一集更难看。
                # 逐档放宽门槛，只为了守住「不重叠、不倒带」。
                for relax_gate, relax_span in ((gate * 0.6, 120.0), (gate * 0.35, 300.0)):
                    best = _pick(relax_gate, relax_span)
                    if best is not None:
                        report["relaxed"] += 1
                        break
                if best is None and bool(config.get("continuityOrderOnlyFallback", True)):
                    # 最后一档：不再看「内容像不像」，只要「位置在上一镜之后」。
                    # 收尾最容易被挤爆——19 句解说只剩最后一集 58 秒可用，
                    # 按相似度挑就会在同一场戏里来回倒；这时连续播放比精确相关更重要。
                    best = _pick(0.0, 400.0)
                    if best is not None:
                        report["relaxed"] += 1
            if best is not None:
                new_path = str(best["path"])
                start = float(best["start"])
                if new_path != path:
                    report["switched"] += 1
                else:
                    report["pushed"] += 1
                row["material"] = new_path
                row["name"] = str(best.get("name") or Path(new_path).name)
                path = new_path
                run_path, run_len = new_path, 1 if new_path != run_path else run_len
                row["continuityFixed"] = True
            else:
                report["kept"] += 1
                push = last_end.get(path)
                if push is not None and start < push - 1e-3 and push + duration <= high - 1e-3:
                    start = push
                    report["pushed"] += 1
        row["start"] = round(max(0.0, start), 3)
        last_end[path] = max(last_end.get(path, 0.0), float(row["start"]) + duration)
        counts[path] = counts.get(path, 0) + 1
    return report


def _repair_story_order(edl: list[dict], segment_list: list[dict],
                        offsets: dict[str, float]) -> int:
    """按片源播放顺序连续取画面（严格单调、不重复、不倒退）。

    ffmpeg 切片不受镜头边界限制，只要「起点 + 时长 ≤ 素材长度」即可，
    所以这里直接维护一个播放游标，逐段往后取——画面因此天然跟着剧情走。
    只改 material/start，不动 duration，配音与字幕不受影响。
    """
    import pathlib  # noqa: PLC0415

    if not segment_list or not edl:
        return 0

    # 每条素材的总长度（用 segment 的最大结束时间推算，取整到秒足够）
    length_by_path: dict[str, float] = {}
    for item in segment_list:
        path = str(item.get("path"))
        end = float(item.get("end") or 0.0)
        length_by_path[path] = max(length_by_path.get(path, 0.0), end)
    order = sorted(length_by_path, key=lambda path: offsets.get(path, 0.0))
    if not order:
        return 0

    index = 0
    cursor = 0.0
    hop = 0.35
    repaired = 0

    for row in edl:
        if str(row.get("kind")) == "hook":
            # 爆款开头允许来自任何位置；播放游标从该段结束后继续
            base = offsets.get(str(row.get("material")), 0.0)
            hook_start = float(row.get("start") or 0.0)
            hook_len = float(row.get("duration") or 0.0)
            if str(row.get("path") or "") in order:
                index = order.index(str(row.get("material")))
            cursor = hook_start + hook_len + hop
            continue

        need = float(row.get("duration") or 0.0)
        if need <= 0.05:
            continue

        # 找一个能放下 need 秒的位置
        while index < len(order) and cursor + need > length_by_path[order[index]] - 0.05:
            index += 1
            cursor = 0.0
        if index >= len(order):
            break

        path = order[index]
        picked_start = round(cursor, 3)
        old_material = str(row.get("material"))
        old_start = round(float(row.get("start") or 0.0), 3)
        if old_material != path or abs(old_start - picked_start) > 0.05:
            row["material"] = path
            row["name"] = pathlib.Path(path).name
            row["start"] = picked_start
            row["storyOrderFixed"] = True
            repaired += 1
        cursor = picked_start + need + hop

    return repaired


def _v3_match_stage(
    project: dict,
    cues: list[dict],
    transcript: list[dict],
    out: Path,
    segment_list: list[dict],
    offsets: dict[str, float],
    total_source: float,
) -> tuple[list[dict], list[dict], dict]:
    """语义镜头匹配：cue→最佳源 segment，1–3 句合并成镜头，按完整句插原片。"""
    emit(phase="match", progress=72, message="文案与素材匹配（语义镜头对齐）")

    config = project.get("config", {})
    materials = list(project.get("materials") or [])
    if not materials:
        raise RuntimeError("没有素材")
    if not cues:
        raise RuntimeError("没有文案句子，无法匹配")
    # 与 build_source_index 使用同一批素材，否则 material_index 会指到另一集。
    materials = [material for material in materials if not is_self_made_material(material)]
    # 与 build_source_index 保持同一剧情顺序（文件名自然排序）
    materials.sort(key=lambda material: natural_sort_key(material.get("name") or material.get("path") or ""))
    trim = bool(config.get("trimIntroOutro"))
    head_sec, tail_sec = trim_params(config)
    insert = str(config.get("narrationMode") or "full").lower() == "insert"
    try:
        original_tail = max(0.0, min(1.5, float(config.get("originalTailSeconds") or 1.0)))
    except (TypeError, ValueError):
        original_tail = 1.0
    material_windows = [material_window(material, trim, head_sec, tail_sec) for material in materials]
    material_durations = [max(0.2, float(material.get("duration") or 0)) for material in materials]
    total_source = total_source or sum(material_durations)
    # 字幕/时间轴的时长先对齐到整帧：画面只能按帧切，配音按秒切，
    # 两边不同步就会逐段累积漂移（实测 279 段漂了 4.76 秒 → 越到后面越不同频）
    fps = int(config.get("fps") or 25)
    for cue in cues:
        cue["duration"] = quantize_seconds(float(cue.get("duration") or 0.4), fps)
    full_story_match = bool(is_drama_viral(config) and _DRAMA_OK and is_full_story(total_source))
    total = len(cues)
    expected_step = total_source / max(1, total)
    window_radius = max(20.0, total_source * 0.05)
    # 原声只能紧跟在当前画面之后（6 秒内）。之前放到 40 多秒，
    # 就会「解说讲第 5 集、画面跳到 40 秒后的吵架」，看着像硬插。
    ahead_max = 6.0
    cue_grams = [text_bigrams(cue.get("text")) for cue in cues]
    cue_chars = [_content_chars(cue.get("text")) for cue in cues]
    # 语义匹配以「整句」为单位：同一句拆出的多条单行字幕共享同一个画面/来源段落
    cue_sentence = [int(cue.get("sentence", position)) for position, cue in enumerate(cues)]
    sentence_text: dict[int, str] = {}
    for position, cue in enumerate(cues):
        sid = cue_sentence[position]
        sentence_text[sid] = sentence_text.get(sid, "") + str(cue.get("text") or "")
    sentence_grams = {sid: text_bigrams(text) for sid, text in sentence_text.items()}
    sentence_chars = {sid: _content_chars(text) for sid, text in sentence_text.items()}
    # 每整句占多少秒（一条句子拆成多条字幕时求和）：一句一镜的镜头时长就是它
    sentence_duration: dict[int, float] = {}
    for position, cue in enumerate(cues):
        sid = cue_sentence[position]
        sentence_duration[sid] = sentence_duration.get(sid, 0.0) + effective_cue_duration(cue)
    # 词的稀有度权重：常用字几乎不加分，稀有词主导「这一格画面在讲什么」
    idf_bigram, idf_char = build_idf_tables(segment_list)
    aligned_by_sentence: dict[int, dict] = {}
    alignment_sources: dict[int, str] = {}

    # 对应表先于模型加载：完整有效时直接复用，不再产生任何语义模型请求。
    pinned = load_pinned_shots(out)
    if pinned and not pinned_matches_script(pinned, cues):
        emit(phase="match", progress=71,
             message="当前文案已变化，旧「文案 ↔ 画面」对应表已失效；不会按比例套用旧镜头")
        pinned = []
    if pinned:
        locked = apply_pinned_alignment({}, pinned, segment_list, cues)
        if locked:
            aligned_by_sentence = locked
            alignment_sources = {sid: "pinned" for sid in locked}
            emit(phase="match", progress=71,
                 message=f"按对应表锁定 {len(locked)} 句画面（跳过语义模型调用）")

    # 没有有效对应表时才调用模型。模型/对应表一旦命中，后续顺序规则不得静默改写。
    high_match = bool(config.get("highMatchMode"))
    if not aligned_by_sentence and (is_drama_viral(config) or high_match) and _DRAMA_OK:
        try:
            mapping = llm_align_script(cues, segment_list, out, config)
            segment_by_id = {int(segment["id"]): segment for segment in segment_list}
            aligned_by_sentence = {
                sid: segment_by_id[segment_id]
                for sid, segment_id in mapping.items()
                if segment_id in segment_by_id
            }
            alignment_sources = {sid: "model" for sid in aligned_by_sentence}
        except Exception as error:  # noqa: BLE001
            emit(phase="match", progress=71, message=f"语义对齐失败，回退字面匹配（{error}）")
        # 模型的答案是「哪句台词最像」，不是「这句该排在哪儿」：
        # 会给出跨几分钟的乱序落点，锁定后下游任何重排都不许动它，成片里就是倒带。
        # 这里只丢不造，被丢的句子回退字面匹配（锚点约束在相邻命中点之间）。
        if aligned_by_sentence and bool(config.get("alignMonotoneFix", True)):
            known_pairs = [(sid, float(segment.get("abs_start") or 0.0))
                           for sid, segment in sorted(aligned_by_sentence.items())]
            keep, dropped = _monotone_align_keep(
                known_pairs, float(config.get("alignMonotoneTolerance") or 20.0))
            overfull: list[tuple[int, float]] = []
            if bool(config.get("alignTailCapacityCheck", True)):
                # 同一条容量规则也要管映射本身：锚点退回去了、模型锁定却没退，
                # 事后重排的游标仍然被顶在片尾，最后几句只能往回挤。
                ordered_kept = [(sid, value) for sid, value in known_pairs if sid in keep]
                ordered_kept, overfull = _trim_overfull_tail(
                    ordered_kept, sentence_duration, total_source)
                keep = {sid for sid, _ in ordered_kept}
            if dropped or overfull:
                sample = "、".join(
                    f"句{sid} {value:.0f}s（前一句已到 {frontier:.0f}s）"
                    for sid, value, frontier in dropped[:3] if frontier >= 0)
                aligned_by_sentence = {sid: segment for sid, segment in aligned_by_sentence.items()
                                       if sid in keep}
                alignment_sources = {sid: source for sid, source in alignment_sources.items()
                                     if sid in keep}
                emit(phase="match", progress=71,
                     message=(f"语义对齐次序修正：{len(dropped)} 句落点与剧情顺序冲突"
                              + (f"（{sample}）" if sample else "")
                              + (f"、{len(overfull)} 句位置太靠后、后面素材铺不下剩余口播"
                                 if overfull else "")
                              + "，已交回字面匹配按锚点重新定位"))
        # 只有用户明确开启严格剧情顺序时才过滤倒叙；默认语义优先，允许短剧闪回。
        if aligned_by_sentence and bool(config.get("strictStoryOrder", False)):
            ordered_sentences = [int(cue.get("sentence", position))
                                 for position, cue in enumerate(cues)]
            seen: set[int] = set()
            frontier_abs = -1.0
            kept: dict[int, dict] = {}
            dropped = 0
            for sid in ordered_sentences:
                if sid in seen:
                    continue
                seen.add(sid)
                segment = aligned_by_sentence.get(sid)
                if segment is None:
                    continue
                starts = float(segment.get("abs_start") or 0.0)
                if starts + 5.0 < frontier_abs:
                    dropped += 1
                    continue
                kept[sid] = segment
                frontier_abs = max(frontier_abs, starts)
            aligned_by_sentence = kept
            alignment_sources = {sid: source for sid, source in alignment_sources.items() if sid in kept}
            if dropped:
                emit(phase="match", progress=71,
                     message=f"严格剧情顺序：过滤乱序映射 {dropped} 句")

    # 每句解说在原片里「应该在的位置」：命中句用模型给的位置，缺口用插值补
    sentence_anchors = build_sentence_anchors(cues, aligned_by_sentence, total_source)
    if aligned_by_sentence:
        missing = len(sentence_anchors) - len(aligned_by_sentence)
        if missing > 0:
            emit(phase="match", progress=71,
                 message=f"语义对齐缺口 {missing} 句，已按剧情进度插值定位（不再往后漂）")
    cue_by_index = {int(cue.get("index", position)): cue for position, cue in enumerate(cues)}
    used_ids: set[int] = set()
    density_map = {"auto": None, "low": 8, "middle": 5, "high": 3}
    density = str(config.get("addOriginalDensity") or "auto").lower()
    insert_every = max(3, min(8, int(density_map.get(density) or config.get("insertEvery") or INSERT_EVERY_V3)))
    hook_windows = build_segment_windows(segment_list, HOOK_MIN_V3, HOOK_MAX_V3)
    if is_drama_viral(config) and _DRAMA_OK:
        # 参考片原声段均 3.8s、最长 5.3s：短、狠、说完就走
        original_min_v3, original_max_v3 = DRAMA_ORIGINAL_MIN, DRAMA_ORIGINAL_MAX
    else:
        original_min_v3, original_max_v3 = ORIGINAL_MIN_V3, ORIGINAL_MAX_V3
    # 只用「整句」窗口：起点在句首、收尾在句末。老口径的凑时长窗口一律不用，
    # 因为它在成片里听起来就是「原片说到一半被切断」。
    original_windows = build_sentence_windows(segment_list, original_min_v3, original_max_v3)

    edl: list[dict] = []
    used_spans: list[tuple[float, float]] = []       # 已插入原片/hook 的绝对时间窗
    narration_spans: list[tuple[float, float]] = []  # 旁白镜头已用素材时间窗（软避让）
    last_edl_abs_start: float | None = None
    prev_abs: float | None = None
    prev_segment: dict | None = None

    hook_window = pick_hook_window(hook_windows, total_source)
    # 短剧档：第一句解说也要「说到什么给什么」，不能交给关键词抽卡
    # （之前「把离婚证拍在桌上」配了个蛋糕特写就是这么来的）
    if is_drama_viral(config) and _DRAMA_OK and cues:
        first_sid = cue_sentence[0]
        aligned_first = aligned_by_sentence.get(first_sid)
        if aligned_first is not None:
            hook_window = {
                "material_index": aligned_first["material_index"],
                "start": aligned_first["start"],
                "path": aligned_first["path"],
                "name": aligned_first.get("name"),
            }
        best_hook: tuple[float, dict] | None = None
        if aligned_first is None:
            # 只能在「第一句该在的位置」附近找，不能全片撒网
            # （否则开头那句会被配到第 15 集，后面整条时间线跟着错）
            first_anchor = sentence_anchors.get(first_sid, 0.0)
            near = [item for item in segment_list
                    if abs(float(item["abs_start"]) - first_anchor) <= 60.0]
            for segment in near or segment_list:
                relevance = _relevance(
                    sentence_grams.get(first_sid, cue_grams[0]),
                    sentence_chars.get(first_sid, cue_chars[0]),
                    segment, idf_bigram, idf_char,
                )
                if best_hook is None or relevance > best_hook[0]:
                    best_hook = (relevance, segment)
        if best_hook and best_hook[0] >= 0.12:
            hook_window = {
                "material_index": best_hook[1]["material_index"],
                "start": best_hook[1]["start"],
                "path": best_hook[1]["path"],
                "name": best_hook[1].get("name"),
            }
    import opening_modes as _om  # noqa: PLC0415

    _open_policy = _om.resolve_opening_policy(config)
    allow_original_teaser = bool(_open_policy["allowOriginalTeaser"])
    if _open_policy.get("blockedBy"):
        emit(phase="match", progress=72, message=f"片头模式提示：{_open_policy['reason']}")

    hook_payload: dict | None = None
    start_index = 0
    if allow_original_teaser and not bool(config.get("openingFromFirst", True)):
        if hook_window and cues:
            # 爆款开头覆盖「第一整句」（可能拆成多条单行字幕），而不是只占第一条字幕的 1–2 秒
            first_sentence = int(cues[0].get("sentence", 0))
            hook_indices = [i for i, cue in enumerate(cues) if int(cue.get("sentence", -1)) == first_sentence]
            if not hook_indices:
                hook_indices = [0]
            material_index = hook_window["material_index"]
            low, high = material_windows[material_index]
            duration = sum(max(0.4, float(cues[i].get("duration") or 0)) for i in hook_indices)
            duration = min(duration, max(0.6, high - low), material_durations[material_index])
            duration = max(1.0, round(duration, 3))
            start = hook_window["start"]
            if start < low:
                start = low
            if start + duration > high:
                start = max(low, high - duration)
            start = max(0.0, round(start, 3))
            hook_abs_start = offsets.get(str(hook_window["path"]), 0.0) + start
            hook_payload = {
                "kind": "narration",
                "cue": hook_indices[0],
                "cueIndices": hook_indices,
                "text": "\n".join(str(cues[i].get("text") or "") for i in hook_indices),
                "material": hook_window["path"],
                "name": hook_window["name"],
                "start": start,
                "duration": duration,
                "alignmentScore": 1.0,
                "isHook": True,
                "absStart": hook_abs_start,
            }
            start_index = max(hook_indices) + 1
            emit(phase="match", progress=73,
                 message=f"爆款开头：第 1 句解说压在原片高光上（{hook_window['name']} @ {start:.1f}s，{duration:.1f}s）")
        else:
            emit(phase="match", progress=73, message="hotOpening：素材 1–3 未找到完整的爆款开头画面，已跳过")

    alignments: list[dict | None] = [None] * total
    current: list[int] = []
    shot_count = 0
    narration_seconds = 0.0
    insert_count = 0
    # 短剧爆款档：原声改「爆点驱动」——按成片时间轴节流 + 总时长预算
    drama_insert = bool(insert) and is_drama_viral(config) and _DRAMA_OK
    original_seconds = 0.0        # 已插原声累计时长（成片时间轴口径）
    last_original_at = 0.0        # 上次插原声时的成片时间点
    original_budget = DRAMA_BUDGET
    if full_story_match:
        # 长剧：原声占比压到 6%，把 20 分钟预算留给解说剧情本身
        original_budget = DRAMA_FULL_ORIGINAL_RATIO
    planned_film = 0.0
    if drama_insert:
        narration_planned = sum(max(0.4, float(cue.get("duration") or 0)) for cue in cues)
        planned_film = narration_planned / max(0.5, 1.0 - original_budget)
    max_source_abs = prev_abs or 0.0
    avoid_starts: set[float] = set()   # 已用过的镜头起点（同一秒不重复用两次）
    used_ranges_by_mat: dict[int, list[tuple[float, float]]] = {}  # 每集已播出的画面区间，防止反复重播同一段
    cue_sentence = [int(cue.get("sentence", -1)) for cue in cues]
    # 片头高光原声：仅当 openingMode 实际生效为 highlight_flashback 时跨全部已选集择优，绝不限首集前几秒
    opening_clip = None
    allow_hot_opening = allow_original_teaser and bool(config.get("openingFromFirst", True))
    if allow_hot_opening and materials:
        eps_meta = [
            {
                "episode": idx,
                "name": str(m.get("name") or Path(str(m.get("path") or "")).name),
                "path": str(m.get("path") or ""),
                "duration": float(m.get("duration") or 0.0),
            }
            for idx, m in enumerate(materials, 1)
        ]
        tr_by_mat: dict[str, list[dict]] = {}
        for item in (transcript or []):
            if isinstance(item, dict) and isinstance(item.get("segments"), list):
                tr_by_mat[str(item.get("path") or item.get("name") or "")] = list(item["segments"])
            elif isinstance(item, dict) and item.get("text") is not None:
                k = str(item.get("material") or item.get("path") or "")
                tr_by_mat.setdefault(k, []).append(item)
        norm_tr = [
            {"path": ep["path"], "name": ep["name"], "segments": tr_by_mat.get(ep["path"]) or tr_by_mat.get(ep["name"]) or []}
            for ep in eps_meta
        ]
        sel = _om.select_highlight_opening(
            eps_meta,
            norm_tr,
            config=config,
            ffmpeg_bin=FFMPEG,
        )
        winner = sel.get("winner")
        if isinstance(winner, dict):
            opening_clip = {
                "path": str(winner["material"]),
                "name": str(winner["name"]),
                "episode": int(winner["episode"]),
                "start": float(winner["start"]),
                "duration": float(winner["duration"]),
                "cueIndices": [],
                "text": str(winner.get("sourceText") or ""),
            }
            try:
                (out / "opening_candidates.json").write_text(json.dumps(sel, ensure_ascii=False, indent=2), "utf-8")
            except Exception:  # noqa: BLE001
                pass
            emit(phase="match", progress=73,
                 message=f"高光原片开头：第 {opening_clip['episode']} 集 {opening_clip['start']:.1f}s–{opening_clip['start'] + opening_clip['duration']:.1f}s（跨集择优原声，播完直进倒叙/正文）")
        else:
            emit(phase="match", progress=73, message=f"高光原片开头：{sel.get('reason') or '无合适对白高光，如实跳过片头原声'}")
    if opening_clip is not None:
        edl.append({
            "kind": "original",
            "cue": None,
            "cueIndices": [],
            "text": "",
            "sourceText": opening_clip.get("text") or "",
            "material": opening_clip["path"],
            "name": opening_clip["name"],
            "episode": opening_clip.get("episode", 1),
            "start": float(opening_clip["start"]),
            "duration": quantize_seconds(opening_clip["duration"], fps),
            "isTeaser": True,
        })
        # 钩子占掉的原片窗口要登记，后面挑原片穿插段时不许再取这几秒（不推进第 1 集游标）
        hook_abs = offsets.get(str(opening_clip["path"]), 0.0) + float(opening_clip["start"])
        used_spans.append((hook_abs, hook_abs + float(opening_clip["duration"])))
        emit(phase="match", progress=74,
             message=f"高光原片开头：第 {opening_clip.get('episode', 1)} 集 {opening_clip['start']:.1f}–{opening_clip['start'] + opening_clip['duration']:.1f}s（{opening_clip['name']}）")
    elif hook_payload:
        # 开场钩子：先甩一段冲突原片（原声），再进正文解说
        teaser = None
        if config.get("hotOpening") and is_drama_viral(config) and _DRAMA_OK:
            # 开场钩子要 10 秒左右：用 8.5–12 秒的窗口单独建一套候选，
            # 不能拿 3–5 秒的原声窗口硬拼（那样只有一句台词，钩不住人）
            teaser_windows = (
                build_teaser_windows(segment_list, 9.0, 20.0)
                if full_story_match else original_windows
            )
            teaser = pick_teaser_clip(
                teaser_windows, used_spans,
                min_seconds=9.0 if full_story_match else 4.5,
                max_seconds=20.0 if full_story_match else 7.0,
            )
        if teaser is not None:
            # 原片句尾常被 ASR 截短，直接按段尾切会「说着说着突然中断」——
            # 多留 0.4 秒尾巴让它把话说完（不够就吃到素材末尾）
            tail = 0.4 if full_story_match else 0.0
            material_end = material_windows[int(teaser["material_index"])][1]
            limit = max(1.0, float(material_end) - float(teaser["start"]))
            # 收到「最后一句说完 + 0.8 秒」：说完整，也不留几秒静音
            voiced_end = float(teaser.get("voiced_end") or 0.0)
            if voiced_end > float(teaser["start"]):
                # 窗口本来就是按「说完」结束的，这里再往后放 0.8 秒，避免最后一个字被切
                teaser["duration"] = min(
                    max(3.0, voiced_end - float(teaser["start"]) + 0.8),
                    20.0,
                )
            teaser["duration"] = quantize_seconds(min(float(teaser["duration"]) + 0.0, limit), fps)
            teaser["abs_end"] = teaser["abs_start"] + teaser["duration"]
            edl.append({
                "kind": "hook",
                "cue": None,
                "cueIndices": [],
                "text": str(teaser.get("text") or ""),
                "material": teaser["path"],
                "name": teaser["name"],
                "start": teaser["start"],
                "duration": teaser["duration"],
                "isTeaser": True,
            })
            used_spans.append((teaser["abs_start"], teaser["abs_end"]))
            emit(
                phase="match",
                progress=73,
                message=(
                    f"开场钩子：{teaser['name']} @ {teaser['start']:.1f}s "
                    f"{teaser['duration']:.1f}s 原声（{str(teaser.get('text') or '')[:16]}）"
                ),
            )
        edl.append({key: value for key, value in hook_payload.items() if key != "absStart"})
        used_spans.append((hook_payload["absStart"], hook_payload["absStart"] + hook_payload["duration"]))
        last_edl_abs_start = hook_payload["absStart"]
        prev_abs = hook_payload["absStart"] + hook_payload["duration"]
        shot_count = 1
        narration_seconds = float(hook_payload["duration"])

    def align(index: int) -> dict:
        nonlocal prev_abs, prev_segment
        sid = cue_sentence[index]
        if index > 0 and cue_sentence[index - 1] == sid and alignments[index - 1]:
            # 同一句原片台词被拆成多条解说时，别把同一格画面重播一遍：
            # 沿着这一镜往后推一点，观众看到的是同一场戏的下一格。
            base = alignments[index - 1]
            seg = dict(base["segment"])
            mi = int(seg.get("material_index") or 0)
            path = str(seg.get("path") or "")
            local_end = float(material_durations[mi]) if mi < len(material_durations) else 1e9
            local_start = float(seg["abs_start"]) - float(offsets.get(path, 0.0))
            shift = 1.6 if local_start + 2.4 <= local_end else 0.0
            if shift:
                seg["abs_start"] = float(seg["abs_start"]) + shift
                seg["abs_end"] = float(seg["abs_end"]) + shift
                if int(seg["id"]) not in used_ids:
                    used_ids.add(int(seg["id"]))
            alignments[index] = {**base, "segment": seg}
            return alignments[index]
        # 模型/对应表已经锁定这句：进度比例、去重和字面打分都无权换成另一段剧情。
        preferred = aligned_by_sentence.get(sid)
        if preferred is not None:
            segment = preferred
            used_ids.add(int(segment["id"]))
            alignments[index] = {
                "segment": segment,
                "relevance": 1.0,
                "score": 1.0,
                "expected": 0.0,
                "source": alignment_sources.get(sid, "model"),
            }
            prev_abs = float(segment["abs_start"])
            avoid_starts.add(float(segment["abs_start"]))
            prev_segment = segment
            return alignments[index]
        expected = (index + 0.5) * expected_step
        # 没被语义对齐命中的句子：只在「它应该在的位置」附近找画面，
        # 绝不允许从上个镜头一路往后漂（那是开头 34 句被配到第 21 集的原因）
        anchor = sentence_anchors.get(sid, expected)
        nearby = [item for item in segment_list if abs(float(item["abs_start"]) - anchor) <= 100.0]
        if len(nearby) < 6:
            nearby = segment_list
        # 收尾素材不够铺了：这时候「按相似度挑」会让镜头在同一集里东一块西一块，
        # 把剩下的空间先切碎，连续性守卫再想往前推也没地方可推——
        # 成片最后十几秒就在原地倒着放。这时按顺序铺满比精确相关更重要。
        tail_room = total_source - anchor
        if (prev_abs is not None
                and tail_room < float(config.get("tailOrderLockSeconds") or 60.0)):
            ordered_pool = [item for item in nearby if float(item["abs_start"]) >= prev_abs - 1.0]
            if len(ordered_pool) >= 2:
                nearby = ordered_pool
        target = align_cue_to_source(
            cues[index], nearby, used_ids, None, total_source, anchor, 100.0,
            sentence_grams.get(sid, cue_grams[index]), sentence_chars.get(sid, cue_chars[index]),
            prev_segment, avoid_starts,
            # 一句一镜：告诉匹配器这整句要占多久，优先挑够长的段落
            sentence_duration.get(sid, float(cues[index].get("duration") or 0)),
            idf_bigram, idf_char,
        )
        alignments[index] = {
            "segment": target["segment"],
            "relevance": target["relevance"],
            "score": target["score"],
            "expected": round(anchor, 3),
            "source": "fallback",
        }
        prev_abs = target["segment"]["abs_start"]
        avoid_starts.add(float(target["segment"]["abs_start"]))
        prev_segment = target["segment"]
        return alignments[index]

    def group_duration(indices: list[int]) -> float:
        return sum(effective_cue_duration(cues[index]) for index in indices)

    def can_merge(new_index: int) -> bool:
        if not current:
            return False
        same_sentence = cue_sentence[current[-1]] == cue_sentence[new_index] and cue_sentence[new_index] >= 0
        # 所有短剧/普通模式都一句一镜：不同语义的句子不得塞进同一个镜头。
        if not same_sentence:
            return False
        if len(current) >= (8 if same_sentence else 3):
            return False
        last_alignment = alignments[current[-1]]
        new_alignment = alignments[new_index]
        if last_alignment is None or new_alignment is None:
            return False
        last_segment = last_alignment["segment"]
        new_segment = new_alignment["segment"]
        # 同一句拆出来的多条单行字幕必须留在同一个镜头里，避免字幕跨画面
        if not same_sentence:
            if last_segment["material_index"] != new_segment["material_index"]:
                return False
            if new_segment["abs_start"] - last_segment["abs_end"] > 4.0:
                return False
        # 镜头分组的核心：让「画面」决定切点，而不是让字幕条数决定切点。
        # · 同一句话 → 必须一镜到底（一句一镜，画面跟着整句解说走）
        # · 相邻两句 → 只有对齐到同一段连续画面时才合并成长镜头（≥2.5s，最长 4.5s），
        #   这样长镜头里的画面是连续的，观众不会觉得「画面和解说错位」。
        if is_drama_viral(config) and _DRAMA_OK:
            merged = group_duration(current) + effective_cue_duration(cues[new_index])
            if same_sentence:
                return merged <= 15.0
            if merged > DRAMA_SHOT_MAX:
                return False
            if last_segment["material_index"] != new_segment["material_index"]:
                return False
            # 两段画面必须首尾相接（同一场戏在继续），否则宁可切
            if abs(new_segment["abs_start"] - last_segment["abs_end"]) > DRAMA_SHOT_JOIN_GAP:
                return False
            return True
        limit = 12.0 if same_sentence else 11.0
        return group_duration(current) + effective_cue_duration(cues[new_index]) <= limit

    def locate_shot(first: dict, duration: float) -> tuple[float, float]:
        """按对齐 segment 算镜头起点：segment.start 前留最多 0.3s，越界回推到素材可用区间内。"""
        low, high = material_windows[first["material_index"]]
        start = max(low, first["start"] - 0.3)
        if start + duration > high:
            start = max(low, high - duration)
        start = max(0.0, round(start, 3))
        return start, offsets.get(first["path"], 0.0) + start

    def make_shot(indices: list[int]) -> None:
        nonlocal shot_count, narration_seconds, insert_count, last_edl_abs_start, prev_abs, max_source_abs, prev_segment
        # 短剧爆款档的原声节流游标：闭包里做 += 必须声明 nonlocal，否则 Python 当局部变量
        # 处理，读的时候直接 UnboundLocalError（2026-11-06 实测踩过）
        nonlocal original_seconds, last_original_at
        first = alignments[indices[0]]["segment"]
        # 这句话已被模型锁定到原片某段：不再让「不许大跨度回退」的规则把它改掉。
        # 短剧插叙/闪回本来就多，语义对得上比镜头顺序重要。
        mapped = cue_sentence[indices[0]] in aligned_by_sentence
        duration = round(max(0.6, group_duration(indices)), 3)
        start, abs_start = locate_shot(first, duration)
        for _ in range(2):
            # 已确认/模型锁定的镜头允许闪回；顺序修复只处理未命中兜底镜头。
            if mapped or last_edl_abs_start is None or abs_start >= last_edl_abs_start - 1.0:
                break
            # 只在大跨度回退（>90s）时强制换到更靠后的位置；同段剧情内允许小幅回溯
            target = align_cue_to_source(
                cues[indices[0]], segment_list, used_ids, (last_edl_abs_start or 0.0) + 3.0,
                total_source, (indices[0] + 0.5) * expected_step, window_radius,
                sentence_grams.get(cue_sentence[indices[0]], cue_grams[indices[0]]),
                sentence_chars.get(cue_sentence[indices[0]], cue_chars[indices[0]]), prev_segment, avoid_starts,
            )
            alignments[indices[0]] = {
                "segment": target["segment"],
                "relevance": target["relevance"],
                "score": target["score"],
                "expected": alignments[indices[0]]["expected"],
            }
            prev_abs = target["segment"]["abs_start"]
            prev_segment = target["segment"]
            first = target["segment"]
            start, abs_start = locate_shot(first, duration)
        # 防止连续/相邻镜头反复重播同一段画面（如集尾空间不够被 locate_shot 回拉导致连播 3–14 遍）：
        # 若 [start, start + duration] 与本集已播区间重叠 >40%（或 >2.5s），先在本集往后顺延；
        # 若本集已无剩余空间，则顺延到下一集尚未用过的区间。
        def _overlap_span(mi_idx: int, s0: float, dur0: float) -> float:
            e0 = s0 + dur0
            return max(
                (min(e0, ue) - max(s0, us) for us, ue in used_ranges_by_mat.get(mi_idx, [])),
                default=0.0,
            )

        cur_mi = int(first["material_index"])
        low, high = material_windows[cur_mi]
        max_ov = max(2.2, duration * 0.42)
        if _overlap_span(cur_mi, start, duration) > max_ov:
            # 1) 尝试在本集已用区间的后面找不重叠的起点
            latest_end = max((ue for us, ue in used_ranges_by_mat.get(cur_mi, []) if us < start + duration), default=start)
            cand_start = round(max(low, latest_end + 0.15), 3)
            if cand_start + duration <= high + 0.05 and _overlap_span(cur_mi, cand_start, duration) <= max_ov:
                start = cand_start
                abs_start = offsets.get(first["path"], 0.0) + start
            else:
                # 2) 本集后面装不下了：往后找还有空闲空间的集数
                switched = False
                for probe_mi in range(cur_mi + 1, len(materials)):
                    p_low, p_high = material_windows[probe_mi]
                    p_latest = max((ue for _us, ue in used_ranges_by_mat.get(probe_mi, [])), default=p_low)
                    p_start = round(max(p_low, p_latest + 0.15), 3)
                    if p_start + min(duration, 2.5) <= p_high:
                        p_mat = materials[probe_mi]
                        first = {
                            **first,
                            "material_index": probe_mi,
                            "path": str(p_mat["path"]),
                            "name": Path(str(p_mat["path"])).name,
                        }
                        cur_mi = probe_mi
                        low, high = p_low, p_high
                        start = min(p_start, max(p_low, p_high - duration))
                        abs_start = offsets.get(first["path"], 0.0) + start
                        switched = True
                        break
                if not switched:
                    guard = 0
                    while round(abs_start, 2) in avoid_starts and guard < 4:
                        guard += 1
                        start = min(max(low, start + max(0.8, duration * 0.6)), max(low, high - duration))
                        abs_start = offsets.get(first["path"], 0.0) + start
                        if start + duration >= high - 1e-3:
                            break
        used_ranges_by_mat.setdefault(cur_mi, []).append((start, start + duration))
        edl.append({
            "kind": "narration",
            "cue": int(cues[indices[0]].get("index", indices[0])),
            "cueIndices": [int(cues[index].get("index", index)) for index in indices],
            "text": "\n".join(str(cues[index].get("text") or "") for index in indices),
            "material": first["path"],
            "name": first["name"],
            "start": start,
            "duration": duration,
            "alignmentScore": round(float(alignments[indices[0]]["score"]), 3),
            "alignmentSource": str(alignments[indices[0]].get("source") or "fallback"),
            # 这一句在剧情里该出现的位置（语义锚点）。事后重排必须用它，
            # 不能只按「第几句/总句数」的比例猜——收尾 20% 的解说按比例算
            # 只会被拉回全片 84% 处，成片结尾就永远停在中段那几集。
            "anchorAbs": round(float(alignments[indices[0]].get("expected") or 0.0), 3),
        })
        avoid_starts.add(round(abs_start, 2))
        shot_count += 1
        narration_seconds += duration
        last_edl_abs_start = abs_start
        max_source_abs = max(max_source_abs, abs_start + duration)
        narration_spans.append((abs_start, abs_start + duration))
        if drama_insert:
            decided = should_insert_original(
                cue_text="\n".join(str(cues[index].get("text") or "") for index in indices),
                cue_punch=any(bool(cues[index].get("punch")) for index in indices),
                shot_index=shot_count,
                remaining_cues=max(0, total - (indices[-1] + 1)),
                elapsed=narration_seconds + original_seconds,
                last_insert_at=last_original_at,
                inserted_seconds=original_seconds,
                planned_seconds=planned_film,
                insert_every=insert_every,
                budget=original_budget,
            )
        else:
            decided = bool(insert and shot_count % insert_every == 0)
        if not decided:
            return
        floor_abs = max(last_edl_abs_start or 0.0, max_source_abs - 1.0)
        # 只在本集 / 上一集里挑原声，保证插入的原片段和正在讲的剧情是同一条线
        same_arc = {int(first["material_index"])}
        if int(first["material_index"]) - 1 >= 0:
            same_arc.add(int(first["material_index"]) - 1)
        picked = pick_original_window(
            original_windows, max_source_abs, floor_abs, ahead_max, used_spans, narration_spans,
            keep_materials=same_arc,
        )
        if picked is None:
            # 一句一镜之后旁白把素材占得很满，18 秒内经常找不到不重叠的原片句。
            # 放宽到「本集 + 上一集」的整段范围，并允许复用旁白用过的画面
            # （同一场戏，接得上；宁可画面重复，也不要跳到别的剧情线）
            picked = pick_original_window(
                original_windows, max_source_abs, max(0.0, max_source_abs - 3.0), ahead_max * 3.0,
                used_spans, [], keep_materials=same_arc,
            )
        if picked is None and not full_story_match:
            picked = pick_original_window(
                original_windows, max_source_abs, floor_abs, ahead_max * 3.0, used_spans, narration_spans,
            )
        if picked is None and not full_story_match:
            picked = pick_original_window(
                original_windows, max_source_abs, max(0.0, floor_abs - 1.0), ahead_max * 4.0, used_spans, [],
            )
        if picked is None:
            emit(phase="match", progress=74,
                 message=f"第 {shot_count} 个旁白镜头后没有可用完整原片句，跳过穿插")
            return
        if drama_insert:
            # 预算硬约束：原声总时长不能超过成片的 11.3%（参考片口径）。
            # 但预算不够时**不再砍时长**——砍掉的正是这句话的后半截，
            # 观众听到的就是「原片说到一半突然切回解说」。宁可这一段不插。
            remain = planned_film * original_budget - original_seconds
            if remain < DRAMA_ORIGINAL_MIN:
                return
            if float(picked["duration"]) > remain:
                return
        picked["duration"] = quantize_seconds(picked["duration"], fps)
        picked["abs_end"] = picked["abs_start"] + picked["duration"]
        edl.append({
            "kind": "original",
            "cue": None,
            "cueIndices": [],
            "text": picked["text"],
            "material": picked["path"],
            "name": picked["name"],
            "start": picked["start"],
            "duration": picked["duration"],
            # 收尾处到下一句之间的空档：后面补尾巴时不许超过它，否则会啃到下一句
            "boundaryGap": picked.get("boundary_gap"),
        })
        insert_count += 1
        if drama_insert:
            original_seconds += float(picked["duration"])
            last_original_at = narration_seconds + original_seconds
        last_edl_abs_start = picked["abs_start"]
        prev_abs = picked["abs_end"]  # 原片覆盖的源时间之后继续匹配
        max_source_abs = max(max_source_abs, picked["abs_end"])
        used_spans.append((picked["abs_start"], picked["abs_end"]))

    index = start_index
    while index < total:
        align(index)
        if can_merge(index):
            current.append(index)
            index += 1
            continue
        if current:
            make_shot(current)
            current = []
            align(index)  # 原片可能推进了对齐游标，重新对齐当前句
        current.append(index)
        index += 1
    if current:
        make_shot(current)

    # 原片插播常被 ASR 的句尾时间切掉最后一个字：统一往后补 0.6s（不越过素材尾）
    if original_tail > 0:
        patched = extend_original_tails(edl, materials, fps, original_tail)
        if patched:
            emit(phase="match", progress=73,
                 message=f"原片补尾：{patched} 段 +{original_tail:.1f}s（把最后一个字说完）")

    cursor = 0.0
    timeline_cues: list[dict] = []
    for entry in edl:
        entry["timelineStart"] = round(cursor, 3)
        cursor = round(cursor + float(entry["duration"]), 3)
        entry["timelineEnd"] = round(cursor, 3)
        # 开场钩子：挂了第一整句的口播，字幕要上屏（放在画面上方，避开原片自带硬字幕）；
        # 老 EDL 的钩子没有 cueIndices，仍然跳过，不会叠出双层字幕。
        is_hook = entry["kind"] == "hook"
        if entry["kind"] not in ("narration", "hook") or not entry.get("cueIndices"):
            continue
        offset = float(entry["timelineStart"])
        for cue_index in entry["cueIndices"]:
            cue = cue_by_index.get(cue_index)
            if cue is None:
                continue
            duration = effective_cue_duration(cue)
            row = {
                "index": cue_index,
                "text": str(cue.get("text") or ""),
                "start": round(offset, 3),
                "duration": round(duration, 3),
                "end": round(offset + duration, 3),
            }
            if is_hook:
                row["hook"] = True
            timeline_cues.append(row)
            cue["timelineStart"] = round(offset, 3)
            cue["timelineEnd"] = round(offset + duration, 3)
            offset += duration

    narration_shots = [entry for entry in edl if entry["kind"] == "narration"]
    originals = [entry for entry in edl if entry["kind"] == "original"]
    inserted_seconds = sum(float(entry["duration"]) for entry in edl if entry["kind"] in ("original", "hook"))
    scores = [item["score"] for item in alignments if item]
    mean_score = sum(scores) / len(scores) if scores else 0.0
    narration_total = sum(float(entry["duration"]) for entry in narration_shots)
    width, height = canvas_for(config, materials)
    summary = {
        "width": width,
        "height": height,
        "fps": int(config.get("fps") or 25),
        "duration": round(cursor, 3),
        "narrationSeconds": round(narration_total, 3),
        "insertedSeconds": round(inserted_seconds, 3),
        "segments": len(edl),
        "narrationMode": str(config.get("narrationMode") or "full"),
        "openingMode": _open_policy["requestedMode"],
        "effectiveOpeningMode": _open_policy["effectiveMode"],
        "hotOpening": bool(edl and edl[0].get("isTeaser")),
        "trimIntroOutro": trim,
        "cuts": len(narration_shots),
        "avgShot": round(narration_total / max(1, len(narration_shots)), 2),
        "insertCount": len(originals),
        "alignmentScore": round(mean_score, 3),
        "modelLockedShots": sum(entry.get("alignmentSource") == "model" for entry in narration_shots),
        "pinnedLockedShots": sum(entry.get("alignmentSource") == "pinned" for entry in narration_shots),
        "fallbackShots": sum(entry.get("alignmentSource") == "fallback" for entry in narration_shots),
        "sourceSeconds": round(total_source, 1),
    }

    # strictStoryOrder 默认关：语义优先——解说讲什么就给什么画面。
    # 打开后会按片源顺序连续取画面（剧情连贯但会盖掉语义匹配，解说一浓缩就错位）。
    # 有「文案 ↔ 画面」对应表时，两个事后重排都必须停用：
    # 它们的作用是「猜一个更合理的顺序」，而对应表已经是确认过的答案，
    # 再重排就等于把锁好的画面又挪走（成片与预览对不上就是这么来的）。
    pinned_mode = any(entry.get("alignmentSource") == "pinned" for entry in narration_shots)
    fixed = 0
    if bool(config.get("strictStoryOrder", False)) and not pinned_mode:
        fixed = _repair_story_order(edl, segment_list, offsets)
    band_fixed = 0
    if bool(config.get("storyBandEnforce", True)) and not pinned_mode:
        band_fixed = _enforce_story_band(edl, segment_list, total_source, offsets)
    elif pinned_mode:
        emit(phase="match", progress=75, message="已按对应表锁定画面：跳过事后重排（顺序与内容都不再改动）")
    if band_fixed:
        emit(phase="match", progress=75,
             message=f"画面重排：{band_fixed} 个镜头按解说顺序重新定位")
    if fixed:
        emit(phase="match", progress=75,
             message=f"剧情顺序修复：{fixed} 段画面被换成「进度之后、且不重复」的片段")
    # 对应表（pinned）模式已精确锁定每句的 (episode, t)：不再用「prev_end <= next_start」
    # 把下一句强行往后推（解说语速慢于原片对话，强推会导致 46s 之后一路漂移进错误场次）。
    continuity = {"pushed": 0, "switched": 0, "kept": 0, "relaxed": 0}
    if not pinned_mode:
        continuity = _enforce_shot_continuity(
            edl, segment_list, offsets, material_windows, material_durations, fps, config,
            same_material_only=False)
    if continuity["pushed"] or continuity["switched"] or continuity["kept"]:
        if pinned_mode:
            emit(phase="match", progress=76,
                 message=(f"镜头连续性（对应表模式）：{continuity['pushed']} 个镜头在各自集内往后推进"
                          "（消除重叠/倒带），不换集、不改时长"
                          + (f"；{continuity['kept']} 处该集空间已放不下，保留原样"
                             if continuity["kept"] else "")))
        else:
            emit(phase="match", progress=76,
                 message=(f"镜头连续性：{continuity['pushed']} 个镜头沿素材往前推进"
                          f"（消除重叠/倒带）/{continuity['switched']} 个换素材"
                          f"（单集连续 ≤{int(config.get('maxSameMaterialRun') or 6)}、"
                          f"占比 ≤{int(round(float(config.get('shotQuotaRatio') or 0.25) * 100))}%）"
                          + (f" / {continuity['kept']} 个无更好候选保持原样"
                             if continuity["kept"] else "")))
    (out / "edl.json").write_text(json.dumps(edl, ensure_ascii=False, indent=1), "utf-8")
    (out / "timeline.json").write_text(
        json.dumps({**summary, "cues": timeline_cues}, ensure_ascii=False, indent=1), "utf-8"
    )
    (out / "cues.json").write_text(
        json.dumps({
            "cues": cues,
            "total": round(sum(float(cue["duration"]) for cue in cues), 3),
            "timeline": summary,
        }, ensure_ascii=False, indent=1),
        "utf-8",
    )
    emit(phase="match", progress=73,
         message=f"语义对齐：{len(segment_list)} 个转写段 / 覆盖 {len({entry['material'] for entry in edl})} 个素材")
    emit(
        phase="match",
        progress=76,
        message=(
            f"匹配完成：{len(edl)} 段（旁白 {len(narration_shots)} 镜头 / {len(cues)} 句 / 原声 {len(originals)}），"
            f"成片 {summary['duration']:.1f}s，平均镜头 {summary['avgShot']:.1f}s，对齐均分 {summary['alignmentScore']:.2f}"
        ),
    )
    return edl, timeline_cues, summary


def _legacy_match_stage(project: dict, cues: list[dict], transcript: list[dict], out: Path, grounded=None) -> tuple[list[dict], list[dict], dict]:
    """按进度均摊素材生成 EDL，并重算时间轴（含 hook / 原声穿插）。"""
    emit(phase="match", progress=72, message="文案与素材匹配")
    config = project.get("config", {})
    materials = project.get("materials") or []
    if not materials:
        raise RuntimeError("没有素材")

    trim = bool(config.get("trimIntroOutro"))
    insert = str(config.get("narrationMode") or "full").lower() == "insert"
    windows = [material_window(material, trim) for material in materials]
    cursors = [window[0] for window in windows]
    total = max(1, len(cues))
    materials_len = len(materials)

    pinned = grounded if grounded is not None else load_pinned_shots(out)
    anchors = {}
    row_start = {}
    source_rows = {}
    fps = int(config.get("fps") or 25)
    if grounded is not None and not pinned_matches_script(pinned, cues):
        raise ValueError("确认的镜头与当前配音句子不一致")
    if pinned_matches_script(pinned, cues):
        sentences = sorted({int(cue.get("sentence", i)) for i, cue in enumerate(cues)})
        for sentence, row in zip(sentences, pinned):
            matches = [i for i, material in enumerate(materials) if Path(material["path"]) == Path(row["path"])]
            if not matches and grounded is None:
                matches = [i for i, material in enumerate(materials) if Path(material["path"]).name == (row.get("epName") or row.get("name"))]
            if len(matches) != 1:
                raise ValueError(f"无法定位确认过的素材：{row['path']}")
            anchors[sentence] = (matches[0], row["t"], row.get("end"))
            row_start[sentence] = row["t"]
            source_rows[sentence] = row

    sentence_seconds = {}
    if grounded:
        for i, cue in enumerate(cues):
            number = int(cue.get("sentence", i))
            sentence_seconds[number] = sentence_seconds.get(number, 0) + effective_cue_duration(cue)
    edl: list[dict] = []
    import opening_modes as _om
    _open_policy = _om.resolve_opening_policy({"narrationMode": "full", **config})
    if _open_policy["allowOriginalTeaser"]:
        hook = make_hook(materials, windows, cursors)
        if grounded:
            row = grounded[0]
            hook.update(material=row["path"], name=row["epName"], start=row["t"],
                        duration=min(HOOK_DURATION, row["end"]-row["t"]), sceneId=row["sceneId"])
        edl.append(hook)
        emit(phase="match", progress=73, message="插入原片开头")

    # 原声穿插间隔自适应：长片每 6 句一次（144 句 → 24 段），
    # 短视频缩到 3 句一次，避免 4~8 句的项目完全没有原片穿插。
    insert_interval = INSERT_EVERY if total >= 12 else max(3, min(INSERT_EVERY, total // 2 or 1))

    for index, cue in enumerate(cues):
        sentence = int(cue.get("sentence", index))
        duration = effective_cue_duration(cue)
        if sentence in anchors:
            slot, anchor, source_end = anchors[sentence]
            limit = float(materials[slot]["duration"])
            if source_end is not None and grounded:
                # Share a scene between a sentence's subtitle cues without seeking past its last frame.
                limit = min(limit, source_end)
                start = anchor
                span = limit - row_start[sentence]
                advance = duration * span / sentence_seconds[sentence]
                next_anchor = min(limit, anchor + advance)
            else:
                start = round(max(0.0, min(anchor, limit - duration)), 3)
                next_anchor = start + duration
            anchors[sentence] = (slot, next_anchor, source_end)
            cursors[slot] = start + duration
        else:
            slot = min(materials_len - 1, int(index * materials_len / total))
            start, duration = place_narration(windows, cursors, slot, duration)
        edl.append({
            "kind": "narration",
            "cue": cue["index"],
            "text": cue["text"],
            "material": materials[slot]["path"],
            "name": materials[slot].get("name"),
            "start": start,
            "duration": duration,
        })
        if grounded is not None:
            edl[-1]["sourceEnd"] = anchors[sentence][1]
            edl[-1]["sceneId"] = source_rows[sentence].get("sceneId")
            edl[-1]["evidence"] = source_rows[sentence].get("cueText")
        if insert and (index + 1) % insert_interval == 0:
            next_slot = min(materials_len - 1, int((index + 1) * materials_len / total))
            if grounded:
                row = source_rows[sentence]
                next_slot = slot
                piece = row["t"], min(3.0, row["end"]-row["t"])
            else:
                piece = place_original(windows, cursors, next_slot)
            if piece:
                edl.append({
                    "kind": "original",
                    "cue": None,
                    "text": "",
                    "material": materials[next_slot]["path"],
                    "name": materials[next_slot].get("name"),
                    "start": piece[0],
                    "duration": piece[1],
                })
            else:
                emit(phase="match", progress=74, message=f"第 {index + 1} 句后原声段素材剩余不足 {ORIGINAL_MIN}s，已跳过")

    cursor = 0.0
    for item in edl:
        item["timelineStart"] = round(cursor, 3)
        cursor += float(item["duration"])
        item["timelineEnd"] = round(cursor, 3)

    timeline_cues = [
        {
            "index": item["cue"],
            "text": item["text"],
            "start": item["timelineStart"],
            "duration": item["duration"],
            "end": item["timelineEnd"],
        }
        for item in edl
        if item["kind"] == "narration"
    ]
    for cue in cues:
        match = next((item for item in timeline_cues if item["index"] == cue["index"]), None)
        if match:
            cue["timelineStart"] = match["start"]
            cue["timelineEnd"] = match["end"]

    width, height = canvas_for(config, project.get("materials"))
    inserted = sum(float(item["duration"]) for item in edl if item["kind"] in ("original", "hook"))
    summary = {
        "width": width,
        "height": height,
        "fps": int(config.get("fps") or 25),
        "duration": round(cursor, 3),
        "narrationSeconds": round(sum(float(item["duration"]) for item in edl if item["kind"] == "narration"), 3),
        "insertedSeconds": round(inserted, 3),
        "segments": len(edl),
        "narrationMode": str(config.get("narrationMode") or "full"),
        "openingMode": _open_policy["requestedMode"],
        "effectiveOpeningMode": _open_policy["effectiveMode"],
        "hotOpening": bool(_open_policy["allowOriginalTeaser"]),
        "trimIntroOutro": trim,
    }

    (out / "edl.json").write_text(json.dumps(edl, ensure_ascii=False, indent=1), "utf-8")
    (out / "timeline.json").write_text(
        json.dumps({**summary, "cues": timeline_cues}, ensure_ascii=False, indent=1), "utf-8"
    )
    (out / "cues.json").write_text(
        json.dumps({
            "cues": cues,
            "total": round(sum(float(cue["duration"]) for cue in cues), 3),
            "timeline": summary,
        }, ensure_ascii=False, indent=1),
        "utf-8",
    )
    emit(
        phase="match",
        progress=76,
        message=f"匹配完成：{len(edl)} 段（旁白 {len(timeline_cues)} / 原声插 {len(edl) - len(timeline_cues)}），成片 {summary['duration']:.1f}s",
    )
    return edl, timeline_cues, summary


def match_stage(project: dict, cues: list[dict], transcript: list[dict], out: Path) -> tuple[list[dict], list[dict], dict]:
    """场景优先直接按 sceneId 绑定；其他模式保持原有语义/均摊匹配。"""
    if (project.get("config") or {}).get("sceneFirstMode"):
        import scene_first  # noqa: PLC0415
        return scene_first.match_stage(sys.modules[__name__], project, cues, transcript, out)
    segments, offsets, total_source = build_source_index(project, transcript)
    if segments:
        return _v3_match_stage(project, cues, transcript, out, segments, offsets, total_source)
    return _legacy_match_stage(project, cues, transcript, out)


# ═══════════════════════════════════════════════════════════════════════════
# 音轨 / BGM
# ═══════════════════════════════════════════════════════════════════════════

def _silence_wav(dst: Path, duration: float) -> None:
    run([FFMPEG, "-y", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo",
         "-t", f"{max(0.05, duration):.3f}", "-c:a", "pcm_s16le", str(dst)], timeout=120)


def _normalize_wav(src: Path, dst: Path) -> None:
    run([FFMPEG, "-y", "-i", str(src), "-vn", "-ar", "44100", "-ac", "2",
         "-c:a", "pcm_s16le", str(dst)], timeout=300)


def _extract_wav(src: str, start: float, duration: float, dst: Path) -> None:
    """按采样精确切出一段音频。

    不能用 `-ss/-t`：m4a(AAC) 是帧对齐的，每段会少掉不到一帧（实测每段短 0.043s），
    65 段累计短 3.2 秒，切点正好落在字尾上——听起来就是「最后一个字没说完就跳下一句」。
    `atrim` 在解码后的 PCM 上按时间裁，才对得上时间轴。
    """
    begin = max(0.0, float(start))
    end = begin + max(0.05, float(duration))
    run([FFMPEG, "-y", "-i", src,
         # apad + -t：素材比目标短时（光标量化后每段多出几毫秒）补静音补齐，
         # 否则 366 段各短几毫秒，累计音频比画面短 1.7 秒
         "-af", f"atrim=start={begin:.4f}:end={end:.4f},asetpts=PTS-STARTPTS,apad",
         "-t", f"{max(0.05, float(duration)):.4f}",
         "-vn", "-ar", "44100", "-ac", "2", "-c:a", "pcm_s16le", str(dst)], timeout=600)


def build_voice_track(edl: list[dict], cues: list[dict], materials_info: dict, work: Path) -> Path:
    """拼旁白音轨：按 EDL 顺序从「段落音轨」里切出每条字幕的音频片元，再拼接。"""
    voice = work / "voice.m4a"
    cue_map = {int(cue["index"]): cue for cue in cues}
    cue_durations = {int(cue["index"]): effective_cue_duration(cue) for cue in cues}

    pieces: list[Path] = []
    for index, item in enumerate(edl):
        pieces.append(work / f"audio_{index:05d}.wav")

    def _pad_trim_to(src: Path, dst: Path, duration: float) -> None:
        # 精确补齐/裁到 EDL 段长，保持 44.1kHz 立体声 PCM，避免段间累计漂移
        run([FFMPEG, "-y", "-i", str(src), "-vn",
             "-af", f"aresample=44100,aformat=sample_fmts=s16:channel_layouts=stereo,apad,atrim=start=0:end={max(0.05, duration):.4f},asetpts=PTS-STARTPTS",
             "-t", f"{max(0.05, duration):.4f}", "-ar", "44100", "-ac", "2", "-c:a", "pcm_s16le", str(dst)], timeout=600)

    def build_one(index: int) -> None:
        item = edl[index]
        dst = pieces[index]
        duration = max(0.05, float(item["duration"]))
        if item["kind"] == "narration" or (item["kind"] == "hook" and entry_cue_indices(item)):
            # hook 段带 cue 时也要口播（爆款开头压第一整句），否则开场就是「只有画面没人说话」
            indices = entry_cue_indices(item)
            if item.get("reviewWindow"):
                # Each confirmed window was synthesized once. Subtitle boundaries must not cut up its audio.
                files = {cue_map[i].get("file") for i in indices}
                if len(files) != 1 or not all(files):
                    raise RuntimeError(f"{item.get('sceneId')} 缺少完整配音，已停止出片")
                source = work / next(iter(files))
                if not source.is_file():
                    raise RuntimeError(f"找不到已确认旁白的配音文件 {source.name}")
                _pad_trim_to(source, dst, duration)
                return
            parts: list[Path] = []
            for position, cue_index in enumerate(indices):
                cue = cue_map.get(cue_index) or {}
                source = work / str(cue.get("file") or "")
                offset = float(cue.get("offsetInFile") or 0.0)
                target_len = max(0.05, float(cue_durations.get(cue_index, max(0.6, duration / max(1, len(indices))))))
                part = work / f"audio_{index:05d}_{position:02d}.wav"
                if source.is_file():
                    try:
                        _extract_wav(str(source), offset, target_len, part)
                    except Exception:  # noqa: BLE001
                        _silence_wav(part, target_len)
                else:
                    # 配音缺失时宁可补静音并告警，也绝不把原片原声塞进旁白轨（否则响度测量与混音全乱）
                    emit(phase="render", progress=85,
                         message=f"提示：第 {cue_index} 句配音文件缺失，该段旁白用静音占位（原声不受影响）")
                    _silence_wav(part, target_len)
                parts.append(part)
            if not parts:
                _silence_wav(dst, duration)
                return
            if len(parts) == 1:
                _pad_trim_to(parts[0], dst, duration)
                if parts[0] != dst:
                    parts[0].unlink(missing_ok=True)
                return
            listfile = work / f"audio-{index:05d}.txt"
            listfile.write_text("\n".join(f"file '{part.as_posix()}'" for part in parts), "utf-8")
            joined = work / f"audio_{index:05d}_join.wav"
            run([FFMPEG, "-y", "-f", "concat", "-safe", "0", "-i", str(listfile),
                 "-c:a", "pcm_s16le", str(joined)], timeout=600)
            _pad_trim_to(joined, dst, duration)
            joined.unlink(missing_ok=True)
            return
        # 原声段在旁白轨里放静音：原声统一由 prepare_original_track 按 EDL 重建、单独控音量和闪避
        _silence_wav(dst, duration)

    emit(phase="render", progress=85, message=f"拼接纯旁白音轨（{len(edl)} 段，原声段由独立原声轨混入）")
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(build_one, range(len(edl))))

    listfile = work / "audio-list.txt"
    listfile.write_text("\n".join(f"file '{piece.as_posix()}'" for piece in pieces), "utf-8")
    total_dur = sum(max(0.0, float(item.get("duration") or 0)) for item in edl)
    cmd = [FFMPEG, "-y", "-f", "concat", "-safe", "0", "-i", str(listfile)]
    if total_dur > 0.05:
        cmd += ["-t", f"{total_dur:.4f}"]
    cmd += ["-c:a", "aac", "-b:a", "192k", str(voice)]
    run(cmd, timeout=1800)
    return voice


BGM_PRESETS = {
    "tension": {
        "inputs": [
            "sine=frequency=55:sample_rate=44100:duration={dur}",
            "sine=frequency=82.5:sample_rate=44100:duration={dur}",
            "anoisesrc=color=brown:sample_rate=44100:amplitude=0.4:duration={dur}",
        ],
        "filter": (
            "[0:a]volume=0.45[a0];[1:a]volume=0.20[a1];"
            "[2:a]lowpass=f=700,volume=0.10[a2];"
            "[a0][a1][a2]amix=inputs=3:duration=first,tremolo=f=0.12:d=0.5,alimiter=limit=0.9[out]"
        ),
    },
    "warm": {
        "inputs": [
            "sine=frequency=110:sample_rate=44100:duration={dur}",
            "sine=frequency=165:sample_rate=44100:duration={dur}",
            "sine=frequency=220:sample_rate=44100:duration={dur}",
        ],
        "filter": (
            "[0:a]volume=0.32[a0];[1:a]volume=0.18[a1];[2:a]volume=0.10[a2];"
            # tremolo 的 f 下限是 0.1，低于会被 ffmpeg 拒绝
            "[a0][a1][a2]amix=inputs=3:duration=first,lowpass=f=1600,tremolo=f=0.12:d=0.3,"
            "alimiter=limit=0.9[out]"
        ),
    },
    "pulse": {
        "inputs": [
            "sine=frequency=60:sample_rate=44100:duration={dur}",
            "sine=frequency=120:sample_rate=44100:duration={dur}",
            "anoisesrc=color=pink:sample_rate=44100:amplitude=0.25:duration={dur}",
        ],
        "filter": (
            "[0:a]volume=0.40[a0];[1:a]volume=0.20[a1];"
            "[2:a]lowpass=f=2000,volume=0.08[a2];"
            "[a0][a1][a2]amix=inputs=3:duration=first,tremolo=f=1.8:d=0.6,lowpass=f=900,"
            "alimiter=limit=0.9[out]"
        ),
    },
}


def synth_bgm(config: dict, work: Path, duration: float) -> Path | None:
    """bgmMode=builtin 时用 ffmpeg lavfi 合成氛围铺底到 work/bgm.m4a。"""
    mode = str(config.get("bgmMode") or ("file" if str(config.get("bgm") or "").strip() else "none")).lower()
    if mode == "none":
        # 宽进：用户选了文件/预设但没切"音乐来源"时，仍然把 BGM 混进去，而不是静默不加
        if str(config.get("bgm") or "").strip():
            mode = "file"
            emit(phase="render", progress=86, message="BGM：检测到已选音乐文件（来源为「无」），按本地文件混入")
        elif str(config.get("bgmPreset") or "").strip() not in ("", "none"):
            mode = "builtin"
            emit(phase="render", progress=86, message="BGM：检测到已选内置音色（来源为「无」），按内置铺底混入")
        else:
            return None
    if mode == "file":
        path = str(config.get("bgm") or "").strip()
        if path and Path(path).exists():
            return Path(path)
        emit(phase="render", progress=87, message=f"BGM 文件不可用，跳过混音（{path or '未设置'}）")
        return None
    preset = str(config.get("bgmPreset") or "tension").lower()
    spec = BGM_PRESETS.get(preset, BGM_PRESETS["tension"])
    out = work / "bgm.m4a"
    dur = max(1.0, float(duration))
    cmd = [FFMPEG, "-y"]
    for source in spec["inputs"]:
        cmd += ["-f", "lavfi", "-i", source.format(dur=f"{dur:.3f}")]
    cmd += ["-filter_complex", spec["filter"], "-map", "[out]", "-c:a", "aac", "-b:a", "160k",
            "-t", f"{dur:.3f}", str(out)]
    try:
        run(cmd, timeout=600)
        emit(phase="render", progress=87, message=f"合成内置氛围 BGM（preset={preset}，{dur:.1f}s）")
        return out
    except Exception as error:  # noqa: BLE001
        emit(phase="render", progress=87, message=f"内置 BGM 合成失败，改用简化铺底（{str(error)[-240:]}）")
    # 兜底：单正弦 + 低通，保证任何 ffmpeg 构建都有垫底
    simple = [
        FFMPEG, "-y", "-f", "lavfi", "-i", f"sine=frequency=110:sample_rate=44100:duration={dur:.3f}",
        "-af", "volume=0.16,lowpass=f=1200,alimiter=limit=0.9",
        "-c:a", "aac", "-b:a", "160k", "-t", f"{dur:.3f}", str(out),
    ]
    try:
        run(simple, timeout=600)
        emit(phase="render", progress=87, message=f"内置 BGM 简化铺底完成（preset={preset}，{dur:.1f}s）")
        return out
    except Exception as error:  # noqa: BLE001
        emit(phase="render", progress=87, message=f"内置 BGM 不可用，跳过混音（{str(error)[-240:]}）")
        return None


# ═══════════════════════════════════════════════════════════════════════════
# 渲染 / 导出
# ═══════════════════════════════════════════════════════════════════════════

def _mask_filtergraph(base: str, rect: dict, width: int) -> str:
    """给单段切片生成打码 filtergraph：只模糊 rect 区域（字幕行），但必须糊干净。

    boxblur 可以分别指定亮度/色度半径：亮度半径按字幕带高度放大（覆盖整行字高），
    旧版统一 radius=12 只能把原字幕揉成一排仍可辨认的白点；
    色度半径单独受 yuv420p chroma 尺寸约束，避免 "Invalid chroma_param radius"。
    """
    mask_w, mask_h = max(2, int(rect["w"])), max(2, int(rect["h"]))
    mask_x, mask_y = int(rect["x"]), int(rect["y"])
    if str(rect.get("mode") or "blur") == "blur":
        chroma_w = max(2, mask_w // 2)
        chroma_h = max(2, mask_h // 2)
        luma_radius = max(6, min(64, int(round(mask_h * 0.36))))
        luma_radius = min(luma_radius, max(1, (mask_w - 2) // 2), max(1, (mask_h - 2) // 2))
        chroma_radius = max(1, min(10, (chroma_w - 2) // 2, (chroma_h - 2) // 2))
        mask_chain = (
            f"crop={mask_w}:{mask_h}:{mask_x}:{mask_y},"
            f"boxblur=lr={luma_radius}:lp=3:cr={chroma_radius}:cp=2"
        )
    else:
        block = max(12, min(72, int(round(mask_h * 0.42))))
        tiny_w = max(2, int(round(mask_w / block)))
        tiny_h = max(2, int(round(mask_h / block)))
        mask_chain = (
            f"crop={mask_w}:{mask_h}:{mask_x}:{mask_y},"
            f"scale={tiny_w}:{tiny_h}:flags=neighbor,"
            f"scale={mask_w}:{mask_h}:flags=neighbor"
        )
    return (
        f"[0:v]{base},split=2[base][mk];"
        f"[mk]{mask_chain}[mk2];"
        f"[base][mk2]overlay={mask_x}:{mask_y},format=yuv420p[out]"
    )

def extend_original_tails(edl: list[dict], materials: list[dict], fps: int, tail: float = 1.0) -> int:
    """给原声插播段补尾巴：ASR 的句尾常把最后一个字切掉。

    补的长度受「收尾处到下一句之间的空档」约束（boundaryGap）：窗口本来就是
    在句末收的，补到空档结束刚好，补过头就会把下一句的头一个字带进来。
    """
    duration_by_path = {str(m.get("path")): float(m.get("duration") or 0) for m in materials}
    changed = 0
    for entry in edl:
        if entry.get("kind") not in ("original", "hook"):
            continue
        start = float(entry.get("start") or 0)
        current = float(entry.get("duration") or 0)
        limit = duration_by_path.get(str(entry.get("material")), 0.0) - start
        if limit <= current:
            continue
        allow = float(tail)
        gap = entry.get("boundaryGap")
        if isinstance(gap, (int, float)) and gap >= 0:
            allow = min(allow, float(gap) + 0.25)
        extra = min(allow, limit - current)
        if extra < 0.15:
            continue
        entry["duration"] = quantize_seconds(current + extra, fps)
        changed += 1
    return changed


def quantize_seconds(seconds: float, fps: int) -> float:
    """把时长对齐到整帧。

    画面切片只能按整帧切；如果 EDL 时长不是帧的整数倍，每段都会被向上取整，
    279 段累积下来画面比配音长 4.76 秒（实测），越到后面错得越多。
    统一在 EDL 就对齐到 1/fps，画面和配音才能逐段完全等长。
    """
    frames = max(1, int(round(float(seconds) * max(1, fps))))
    return round(frames / float(max(1, fps)), 6)


def slice_clips(
    edl: list[dict],
    work: Path,
    width: int,
    height: int,
    fps: int,
    mask: dict | list | None = None,
) -> list[Path]:
    """按 EDL 切片；段数 > 200 时用 3 路并发。

    mask 可以是单个 rect（全片同一区域），也可以是 per-EDL 的 rect 列表
    （自动检测到的原字幕紧包围盒；None 表示该段不打码）。
    """
    total = len(edl)
    workers = 1 if total <= 200 else 3
    base = (
        f"scale={width}:{height}:force_original_aspect_ratio=increase,"
        f"crop={width}:{height},fps={fps},setsar=1,format=yuv420p"
    )

    def mask_for(index: int) -> dict | None:
        if mask is None:
            return None
        if isinstance(mask, dict):
            return mask
        if index < len(mask):
            return mask[index]
        return None

    def one(index: int) -> Path:
        item = edl[index]
        clip = work / f"clip_{index:05d}.mp4"
        # 按帧数切（不是按秒）：-t 会按帧向上取整，279 段累积能漂 4.8 秒
        frames = max(1, int(round(float(item["duration"]) * fps)))
        cmd = [
            FFMPEG, "-y", "-ss", f"{float(item['start']):.3f}",
            "-i", item["material"],
        ]
        rect = mask_for(index)
        if rect:
            cmd += ["-filter_complex", _mask_filtergraph(base, rect, width), "-map", "[out]"]
        else:
            cmd += ["-vf", base]
        _kind = str(item.get("kind") or "").lower()
        _span = frames / fps
        _fade = min(0.12, max(0.05, _span / 6))
        _af = f"atrim=duration={_span:.4f},asetpts=PTS-STARTPTS,aresample=44100"
        if _kind == "original":
            # 原声段淡入淡出：穿插处不再硬切爆音（解说段不加，免得削掉字头）
            _af += (f",afade=t=in:st=0:d={_fade:.3f}"
                    f",afade=t=out:st={max(0.0, _span - _fade):.3f}:d={_fade:.3f}")
        cmd += [
            "-frames:v", str(frames),
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
            # 保留原声：后面混音要做原声层，不能在这里丢掉
            "-af", _af,
            "-c:a", "aac", "-ar", "44100", "-ac", "2", "-b:a", "160k",
            str(clip),
        ]
        run(cmd, timeout=900)
        return clip

    clips: list[Path] = [work / f"clip_{index:05d}.mp4" for index in range(total)]
    # 上一版段数更多时留下的 clip_ 会混进 concat，先清干净
    for stale in work.glob("clip_*.mp4"):
        try:
            stale.unlink()
        except OSError:
            pass
    if workers == 1:
        for index in range(total):
            one(index)
            if index % 5 == 0:
                emit(phase="render", progress=78 + int(8 * (index + 1) / max(1, total)),
                     message=f"切片 {index + 1}/{total}")
        return clips

    emit(phase="render", progress=78, message=f"切片共 {total} 段，启用 {workers} 路并发")
    done = 0
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(one, index): index for index in range(total)}
        for future in as_completed(futures):
            future.result()
            done += 1
            if done % 10 == 0 or done == total:
                emit(phase="render", progress=78 + int(8 * done / max(1, total)), message=f"切片 {done}/{total}")
    return clips


def ass_filter(path: Path) -> str:
    value = path.as_posix().replace(":", "\\:").replace("'", "\\'")
    return f"ass=filename='{value}'"


def measure_loudness_detail(path: str | Path) -> tuple[float | None, float | None]:
    """一次 ebur128 同时拿到综合响度（LUFS）和真峰值（dBFS）。"""
    try:
        proc = subprocess.run(
            [FFMPEG, "-hide_banner", "-nostats", "-i", str(path),
             "-af", "ebur128=peak=true:framelog=verbose", "-f", "null", "-"],
            capture_output=True, creationflags=_NO_WINDOW,
        )
        text = (proc.stderr or b"").decode("utf-8", "replace") + (proc.stdout or b"").decode("utf-8", "replace")
    except Exception:  # noqa: BLE001
        return None, None
    integrated = [float(match.group(1)) for match in re.finditer(r"I:\s*(-?\d+(?:\.\d+)?)\s*LUFS", text)]
    peaks = [float(match.group(1)) for match in re.finditer(r"Peak:\s*(-?\d+(?:\.\d+)?)\s*dBFS", text)]
    return (integrated[-1] if integrated else None), (peaks[-1] if peaks else None)


def normalize_final_loudness(path: Path, target_lufs: float = -14.0,
                             target_tp: float = -1.0) -> tuple[float | None, float | None]:
    """把成片响度压到平台口径（默认 -14 LUFS / -1 dBTP），只重编码音频轨。

    之前走「解说对齐原片人声」，成片实测 -12.5 LUFS、真峰值 +0.1 dBTP —— 已经削顶，
    上线后平台还会再压一次。这里只做一次线性增益 + 限幅（-c:v copy，画面零损失）。
    """
    before_i, before_tp = measure_loudness_detail(path)
    if before_i is None:
        return None, None
    gain = float(target_lufs) - float(before_i)
    if before_tp is not None:
        # 留 0.3dB 余量，别让限幅器硬压
        ceiling = float(target_tp) - 0.3
        if before_tp + gain > ceiling:
            gain = ceiling - before_tp
    if abs(gain) < 0.2:
        return before_i, before_tp
    temp = path.with_name(path.stem + ".loudnorm" + path.suffix)
    filter_audio = (f"volume={gain:.2f}dB,"
                    f"alimiter=level_in=1:level_out=1:limit={10 ** (float(target_tp) / 20):.4f}:"
                    "attack=5:release=80:level=0")
    try:
        run([FFMPEG, "-y", "-hide_banner", "-loglevel", "error", "-i", str(path),
             "-map", "0:v:0", "-map", "0:a:0", "-c:v", "copy",
             "-af", filter_audio, "-c:a", "aac", "-b:a", "192k",
             "-movflags", "+faststart", str(temp)], timeout=1800)
        temp.replace(path)
    except Exception:  # noqa: BLE001
        try:
            temp.unlink(missing_ok=True)
        except Exception:  # noqa: BLE001
            pass
        return before_i, before_tp
    after_i, after_tp = measure_loudness_detail(path)
    return after_i, after_tp


def measure_loudness(path: str | Path) -> float | None:
    """ebur128 综合响度（LUFS）。量不出来返回 None，不影响出片。"""
    try:
        proc = subprocess.run(
            [FFMPEG, "-hide_banner", "-nostats", "-i", str(path),
             "-af", "ebur128=framelog=verbose", "-f", "null", "-"],
            capture_output=True, creationflags=_NO_WINDOW,
        )
        text = (proc.stderr or b"").decode("utf-8", "replace") + (proc.stdout or b"").decode("utf-8", "replace")
    except Exception:  # noqa: BLE001
        return None
    values = [float(match.group(1)) for match in re.finditer(r"I:\s*(-?\d+(?:\.\d+)?)\s*LUFS", text)]
    return values[-1] if values else None


def estimate_source_loudness(project: dict, limit: int = 4) -> float | None:
    """原片人声响度：取前几段素材的时长加权平均（量不出就跳过）。"""
    rows: list[tuple[float, float]] = []
    for material in project.get("materials") or []:
        if len(rows) >= limit:
            break
        path = str(material.get("path") or "")
        if not path:
            continue
        value = measure_loudness(path)
        if value is not None and value < -5:
            rows.append((value, float(material.get("duration") or 1.0)))
    if not rows:
        return None
    total = sum(weight for _, weight in rows)
    return sum(value * weight for value, weight in rows) / total


def compute_narration_gain(
    target_db: float | None,
    voice_db: float | None,
    base_volume: float = 1.0,
    offset_db: float = 1.5,
) -> tuple[float, float]:
    """把解说拉到和原片人声一样响：返回 (增益 dB, 最终音量系数)。

    实测：TTS 出来普遍比原片人声低 1–8 LUFS，观众第一反应就是「解说说得太小声」。
    目标值 = 原片 LUFS + offset（默认 +1.5 dB：解说要压在原声之上才听得清），
    增益限制在 -6…+12 dB，避免把噪声一起抬上来或炸掉峰值。
    """
    if target_db is None or voice_db is None:
        return 0.0, base_volume
    gain = max(-6.0, min(12.0, float(target_db) + float(offset_db) - float(voice_db)))
    return gain, base_volume * (10 ** (gain / 20.0))


def prepare_original_track(edl: list[dict], work: Path, duration: float,
                           volume: float = 0.35) -> Path | None:
    """按 EDL 重建原声轨：只放非 narration 段，并按 timelineStart 精确对齐。

    不使用 video.mp4 自带的音轨（它相对画面会累积漂移），因此原声永远和画面对应；
    narration 段不放任何原片声音，解说时不会有人声干扰。
    """
    import pathlib  # noqa: PLC0415
    import wave  # noqa: PLC0415

    import numpy as np  # noqa: PLC0415

    rate = 44100
    total = max(1, int(round(float(duration) * rate))) + rate
    canvas = np.zeros((total, 2), dtype=np.float32)
    scaled = max(0.0, min(1.0, float(volume)))
    placed = 0
    for row in edl:
        if str(row.get("kind") or "").lower() == "narration":
            continue
        source = pathlib.Path(str(row.get("material") or ""))
        if not source.is_file():
            continue
        begin = float(row.get("timelineStart") or 0)
        span = float(row.get("duration") or 0)
        if span <= 0.05:
            continue
        tmp = work / f"orig_{placed:03d}.wav"
        try:
            # 与旁白共用 PCM atrim，避免 AAC 输入侧 -ss/-t 每段损失一帧。
            _extract_wav(str(source), max(0.0, float(row.get("start") or 0)), span, tmp)
            with wave.open(str(tmp), "rb") as handle:
                frames = handle.readframes(handle.getnframes())
            audio = np.frombuffer(frames, dtype=np.int16).astype(np.float32).reshape(-1, 2) / 32768.0
            offset = max(0, int(round(begin * rate)))
            end = min(total, offset + audio.shape[0])
            if end > offset:
                # 原声段音量统一按 originalSoundSetting.volume（scaled）控制，避免原声段比解说响十几分贝
                canvas[offset:end] = audio[: end - offset] * scaled
                placed += 1
        except Exception:  # noqa: BLE001
            continue
        finally:
            tmp.unlink(missing_ok=True)
    if placed == 0:
        return None
    out = work / "original-track.wav"
    with wave.open(str(out), "wb") as handle:
        handle.setnchannels(2)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(np.clip(np.round(canvas * 32767.0), -32768.0, 32767.0).astype("<i2").tobytes())
    return out


def prepare_gated_original(video: Path, work: Path, windows: list[tuple[float, float]],
                           volume: float = 0.22) -> Path | None:
    """把原声音轨按解说区间静音后落成 wav，供混音直接使用（不用 ffmpeg 表达式）。"""
    import wave  # noqa: PLC0415

    import numpy as np  # noqa: PLC0415

    raw = work / "original-raw.wav"
    gated = work / "original-gated.wav"
    try:
        run([FFMPEG, "-y", "-hide_banner", "-loglevel", "error", "-i", str(video),
             "-vn", "-ar", "44100", "-ac", "2", "-c:a", "pcm_s16le", str(raw)], timeout=1800)
        with wave.open(str(raw), "rb") as handle:
            channels = handle.getnchannels()
            rate = handle.getframerate()
            frames = handle.readframes(handle.getnframes())
        data = np.frombuffer(frames, dtype=np.int16).astype(np.float32).reshape(-1, channels)
        for begin, end in windows:
            lo = max(0, int(begin * rate))
            hi = min(data.shape[0], int(end * rate))
            if hi > lo:
                data[lo:hi] = 0.0
        data *= max(0.0, min(1.0, float(volume)))
        with wave.open(str(gated), "wb") as handle:
            handle.setnchannels(channels)
            handle.setsampwidth(2)
            handle.setframerate(rate)
            handle.writeframes(np.clip(np.round(data * 32767.0), -32768.0, 32767.0).astype("<i2").tobytes())
        raw.unlink(missing_ok=True)
        return gated
    except Exception:  # noqa: BLE001
        return None


def build_audio_filter(config: dict, duration: float, has_bgm: bool, hook_seconds: float = 0.0,
                       has_original: bool = False,
                       narration_windows: list[tuple[float, float]] | None = None,
                       original_label: str = "[0:a]",
                       original_prepared: bool = False) -> str:
    """混音滤镜（对外入口）：出口统一加一级限幅，避免成片真峰值冲过 0 dBFS。

    2026-11-26 成片实测真峰值 +0.1 dBTP / 综合 -12.5 LUFS —— 已经在削顶。
    原因是「解说对齐原片人声」把人声一路顶到 0dB，三轨一叠就过载。
    """
    chain = _build_audio_filter_body(
        config, duration, has_bgm, hook_seconds, has_original,
        narration_windows, original_label, original_prepared)
    safe = "alimiter=level_in=1:level_out=1:limit=0.891:attack=5:release=80:level=0"
    if "[outa]" not in chain:
        return chain
    return chain.replace("[outa]", "[outmix]") + f";[outmix]{safe}[outa]"


def _build_audio_filter_body(config: dict, duration: float, has_bgm: bool, hook_seconds: float = 0.0,
                             has_original: bool = False,
                             narration_windows: list[tuple[float, float]] | None = None,
                             original_label: str = "[0:a]",
                             original_prepared: bool = False) -> str:
    """旁白音量 + BGM 音量/淡入淡出 + sidechain ducking（或直接 amix）。

    hook_seconds > 0 且 bgmSkipHook 打开时，BGM 整体后移，让爆款开头的原声干净进场
    （用户实测：开头还在放原片冲突声，底下垫着 BGM，钩子被冲淡）。
    narrationVolumeFactor 是「对齐原片人声」算出来的总系数（已含用户音量），优先用它。
    """
    factor = config.get("_narrationVolumeFactor")
    if factor is not None:
        try:
            volume = float(factor)
        except (TypeError, ValueError):
            volume = 1.0
    else:
        try:
            volume = float(config.get("narrationVolume") if config.get("narrationVolume") is not None else 1.3)
        except (TypeError, ValueError):
            volume = 1.0
    volume = max(0.05, min(6.0, volume))
    head = f"[1:a]aresample=44100,aformat=sample_fmts=fltp:channel_layouts=stereo,volume={volume:.3f}"
    if config.get("_narrationVolumeFactor") is not None:
        head += ",alimiter=level_in=1:level_out=1:limit=0.891:attack=5:release=100:level=0"
    if has_bgm:
        head += f",apad,atrim=duration={duration:.6f}"
    # 原声层：默认 0.32，旁白开口时被 sidechain 压低，旁白一停自动回来
    try:
        original_volume = float(config.get("_originalVolume")
                                if config.get("_originalVolume") is not None else 0.22)
    except (TypeError, ValueError):
        original_volume = 0.22
    original_volume = max(0.0, min(0.8, original_volume))
    original_chain = ""
    if has_original and original_prepared:
        # 传进来的是「已静音 + 已调音量」的独立音轨，直接进 amix
        original_chain = (
            f"{original_label}aresample=44100,"
            "aformat=sample_fmts=fltp:channel_layouts=stereo[origraw];"
        )
    elif has_original:
        original_chain = (
            f"{original_label}aresample=44100,"
            f"aformat=sample_fmts=fltp:channel_layouts=stereo,"
            f"volume={original_volume:.3f}[origraw];"
        )

    if not has_bgm:
        if has_original:
            return (
                f"{head}[voice];{original_chain}"
                "[voice]asplit=2[voiceA][voiceB];"
                "[origraw][voiceB]sidechaincompress=threshold=0.05:ratio=6:attack=12:release=300[origd];"
                "[voiceA][origd]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[outa]"
            )
        return f"{head}[outa]"
    try:
        bgm_volume = float(config.get("bgmVolume") if config.get("bgmVolume") is not None else 1.0)
    except (TypeError, ValueError):
        bgm_volume = 1.0
    try:
        bgm_gain_db = float(config.get("bgmGainDb") if config.get("bgmGainDb") is not None else 0.0)
    except (TypeError, ValueError):
        bgm_gain_db = 0.0
    try:
        target_lufs = float(config.get("bgmTargetLufs") if config.get("bgmTargetLufs") is not None else -22.0)
    except (TypeError, ValueError):
        target_lufs = -22.0
    # 响度归一：把曲子压/抬到 target_lufs，再乘用户音量系数（默认 0.40 ≈ 再低 8 dB）
    measure_path = config.get("_bgmPath") or ""
    measured = None
    try:
        if measure_path:
            measured = measure_loudness(measure_path)
    except Exception:  # noqa: BLE001
        measured = None
    normalize = 1.0
    if measured is not None:
        normalize = 10 ** ((target_lufs - measured) / 20.0)
        normalize = max(0.05, min(6.0, normalize))
    bgm_volume = bgm_volume * normalize * (10 ** (max(-12.0, min(12.0, bgm_gain_db)) / 20.0))
    # 上限 1.6（= 目标 LUFS 再 +4 dB）：真正的防盖靠 sidechain 闪避，不靠把音乐压死
    bgm_volume = max(0.0, min(1.6, bgm_volume))
    emit(phase="render", progress=88,
         message=(f"BGM：实测 {measured:.1f} LUFS → 目标 {target_lufs:.0f} LUFS，"
                  f"归一 ×{normalize:.2f}，最终音量 {bgm_volume:.2f}，"
                  f"闪避 {'开' if bgm_duck(config) else '关'}") if measured is not None
         else f"BGM：最终音量 {bgm_volume:.2f}（曲子响度未量到，按系数混音）")
    skip_hook = bool(config.get("bgmSkipHook", True))
    offset = max(0.0, float(hook_seconds or 0.0)) if skip_hook else 0.0
    chain = []
    if offset > 0:
        chain.append(f"adelay={int(round(offset * 1000))}:all=1")
    chain.append(f"volume={bgm_volume:.3f}")
    try:
        fade_in = float(config.get("bgmFadeIn") or 0)
        fade_out = float(config.get("bgmFadeOut") or 0)
    except (TypeError, ValueError):
        fade_in, fade_out = 0.0, 0.0
    if fade_in > 0:
        fade_start = f"{offset:.2f}" if offset > 0 else "0"
        chain.append(f"afade=t=in:st={fade_start}:d={fade_in:.2f}")
    if fade_out > 0:
        chain.append(f"afade=t=out:st={max(0.0, duration - fade_out):.2f}:d={fade_out:.2f}")
    body = f"[2:a]aresample=44100,asetpts=N/SR/TB,atrim=duration={duration:.6f},aformat=sample_fmts=fltp:channel_layouts=stereo,{','.join(chain)}[bgmraw]"
    if bgm_duck(config):
        if has_original:
            # 旁白要同时给两处当 sidechain + 自己进 amix → 必须拆三路
            parts = f"{head}[voice];{body};[voice]asplit=3[voiceA][voiceB][voiceC];"
            parts += "[bgmraw][voiceB]sidechaincompress=threshold=0.06:ratio=4:attack=15:release=400:knee=4[bgmd];"
            parts += (
                f"{original_chain}[origraw][voiceC]"
                "sidechaincompress=threshold=0.05:ratio=6:attack=12:release=300[origd];"
            )
            parts += "[voiceA][bgmd][origd]amix=inputs=3:duration=first:dropout_transition=0:normalize=0[outa]"
            return parts
        parts = f"{head}[voice];{body};[voice]asplit=2[voiceA][voiceB];"
        parts += "[bgmraw][voiceB]sidechaincompress=threshold=0.06:ratio=4:attack=15:release=400:knee=4[bgmd];"
        parts += "[voiceA][bgmd]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[outa]"
        return parts
    parts = f"{head}[voice];{body};"
    if has_original:
        parts += "[voice]asplit=2[voiceA][voiceB];"
        parts += (
            f"{original_chain}[origraw][voiceB]"
            "sidechaincompress=threshold=0.05:ratio=6:attack=12:release=300[origd];"
        )
        return parts + "[voiceA][bgmraw][origd]amix=inputs=3:duration=first:dropout_transition=0:normalize=0[outa]"
    return parts + "[voice][bgmraw]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[outa]"

def compute_narration_windows(edl: list[dict], timeline_cues: list[dict]) -> list[tuple[float, float]]:
    """解说区间（秒），供原声门控 / 自检使用。"""
    windows: list[tuple[float, float]] = []
    for cue in (timeline_cues or []):
        if cue.get("hook"):
            continue
        try:
            begin = float(cue.get("timelineStart") if cue.get("timelineStart") is not None else (cue.get("start") or 0))
            length = float(cue.get("duration") or 0)
            if length <= 0.05 and cue.get("end") is not None:
                length = max(0.0, float(cue["end"]) - begin)
            if length > 0.05:
                windows.append((begin, begin + length))
        except (TypeError, ValueError):
            continue
    for row in (edl or []):
        if str(row.get("kind") or "").lower() != "narration":
            continue
        try:
            begin = float(row.get("timelineStart") or 0)
            span = float(row.get("duration") or 0)
            if span > 0.05:
                windows.append((begin, begin + span))
        except (TypeError, ValueError):
            continue
    return windows


def build_mix_config(project: dict, config: dict, voice: Path | None, edl: list[dict] | None = None,
                     bgm: Path | None = None) -> dict:
    """统一主成片与独立分版导出的混音参数（旁白总系数 + 原声电平 + BGM 路径）。

    _narrationVolumeFactor 为「对齐后系数 × 用户旁白音量」的总系数，确保「旁白音量」滑块始终生效。
    """
    mix_config = dict(config)
    if bgm is not None and not mix_config.get("_bgmPath"):
        mix_config["_bgmPath"] = str(bgm)
    try:
        user_vol = float(config.get("narrationVolume") if config.get("narrationVolume") is not None else 1.0)
    except (TypeError, ValueError):
        user_vol = 1.0
    user_vol = max(0.05, min(6.0, user_vol))
    match_loudness = bool(config.get("matchSourceLoudness", True))
    if match_loudness and voice is not None:
        try:
            raw_target = estimate_source_loudness(project)
            # 原片整集响度常含高响度背景乐/音效（实测可到 -7 LUFS），不能直接当口播目标把解说顶进限幅器；
            # 口播目标封顶在 -15.5 LUFS（加默认 +1.5 dB 偏移后约 -14 LUFS），再由成片响度收口保持整体平衡。
            target_db = min(float(raw_target), -15.5) if raw_target is not None else None
            voice_db = measure_loudness(voice)
            try:
                offset_db = float(config.get("narrationTargetOffsetDb") if config.get("narrationTargetOffsetDb") is not None else 1.5)
            except (TypeError, ValueError):
                offset_db = 1.5
            gain, factor = compute_narration_gain(target_db, voice_db, user_vol, offset_db)
            mix_config["_narrationVolumeFactor"] = factor
            if target_db is not None and voice_db is not None:
                emit(phase="render", progress=90,
                     message=(f"解说音量对齐：目标 {target_db + offset_db:.1f} LUFS / 纯解说 {voice_db:.1f} LUFS"
                              f" → 增益 {gain:+.1f} dB（音量 ×{factor:.2f}，已含旁白音量 ×{user_vol:.2f}）"))
            else:
                emit(phase="render", progress=90,
                     message=f"解说音量对齐：响度未量到，按旁白音量 ×{user_vol:.2f} 混音")
        except Exception as error:  # noqa: BLE001
            mix_config["_narrationVolumeFactor"] = user_vol
            emit(phase="render", progress=90, message=f"解说音量对齐失败（按旁白音量处理）：{error}")
    elif match_loudness:
        mix_config["_narrationVolumeFactor"] = user_vol
    else:
        mix_config.pop("_narrationVolumeFactor", None)

    original_volume = 0.35
    original_setting = config.get("originalSoundSetting") or {}
    try:
        if original_setting.get("volume") is not None:
            original_volume = float(original_setting["volume"])
    except (TypeError, ValueError):
        original_volume = 0.35
    mix_config["_originalVolume"] = max(0.0, min(1.0, original_volume))
    rows = list(edl or [])
    mix_config["_hasOriginal"] = bool(rows) and any(str(row.get("kind") or "").lower() != "narration" for row in rows)
    mix_config["_edlRows"] = rows
    return mix_config


def mix_final(
    video: Path,
    voice: Path,
    ass: Path,
    final: Path,
    config: dict,
    duration: float,
    burn: bool,
    bgm: Path | None,
    hook_seconds: float = 0.0,
    has_original: bool = False,
    narration_windows: list[tuple[float, float]] | None = None,
    work_dir: Path | None = None,
) -> None:
    """合成成片：烧字幕（可选）+ 旁白/原声/BGM 三层混音。"""
    video_chain = f"[0:v]{ass_filter(ass)}[v]" if burn else "[0:v]null[v]"
    tmp_work = Path(work_dir) if work_dir is not None else Path(str(final)).parent
    tmp_work.mkdir(parents=True, exist_ok=True)
    prepared = bool(has_original)
    gated_path = None
    extra_index = 2 + (1 if bgm is not None else 0)
    if prepared:
        try:
            original_volume = float(config.get("_originalVolume")
                                    if config.get("_originalVolume") is not None else 0.35)
        except (TypeError, ValueError):
            original_volume = 0.35
        edl_rows = config.get("_edlRows") or []
        rebuilt = prepare_original_track(edl_rows, tmp_work, float(duration), original_volume) if edl_rows else None
        if rebuilt is not None:
            gated_path = rebuilt
        else:
            mute_windows = (narration_windows or []) if config.get("mute_original_during_narration", True) else []
            gated_path = prepare_gated_original(video, tmp_work, mute_windows, original_volume)
        prepared = gated_path is not None
    if bgm is not None and not config.get("_bgmPath"):
        # 任何调用方漏传 _bgmPath 时也要按同一目标响度归一 BGM，避免 BGM 盖过解说
        config = {**config, "_bgmPath": str(bgm)}
    audio_chain = build_audio_filter(
        config, duration, bgm is not None, hook_seconds,
        has_original=has_original,
        narration_windows=narration_windows,
        original_label=f"[{extra_index}:a]" if prepared else "[0:a]",
        original_prepared=prepared,
    )
    cmd = [FFMPEG, "-y", "-i", str(video), "-i", str(voice)]
    if bgm is not None:
        cmd += ["-stream_loop", "-1", "-i", str(bgm)]
    if prepared and gated_path is not None:
        cmd += ["-i", str(gated_path)]
    cmd += [
        "-filter_complex", f"{video_chain};{audio_chain}",
        "-map", "[v]", "-map", "[outa]",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
        "-c:a", "aac", "-b:a", "192k", "-t", f"{duration:.3f}", str(final),
    ]
    run(cmd, timeout=3600)




def narration_mix_check(final: Path, voice: Path, cues: list[dict]) -> tuple[bool, str]:
    """把成片与旁白在几个「必然有解说」的时间窗做相关，判断旁白是否真的混进去了。

    用 RMS 比值做快速判据（比互相关便宜，且足够区分"完全没混"和"混进去了"）：
        成片窗 RMS 与旁白窗 RMS 相差 < 8 dB → 认为旁白在；
        成片明显更安静（< -14 dB）→ 判为旁白丢失。
    """
    import wave  # noqa: PLC0415

    import numpy as np  # noqa: PLC0415

    def rms_db(path: Path, start: float, length: float = 3.0) -> float | None:
        tmp = path.with_name(path.stem + ".chk.wav")
        try:
            run([FFMPEG, "-y", "-hide_banner", "-loglevel", "error",
                 "-ss", f"{start:.2f}", "-t", f"{length:.2f}", "-i", str(path),
                 "-vn", "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le", str(tmp)], timeout=180)
            with wave.open(str(tmp), "rb") as handle:
                raw = handle.readframes(handle.getnframes())
            data = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
            if data.size == 0:
                return None
            return float(20 * np.log10(max(float(np.sqrt(np.mean(data ** 2))), 1e-6)))
        except Exception:  # noqa: BLE001
            return None
        finally:
            tmp.unlink(missing_ok=True)

    windows = []
    for cue in cues[:24]:
        start = float(cue.get("timelineStart") or 0)
        if start > 0:
            windows.append(start + 0.4)
        if len(windows) >= 3:
            break
    if not windows:
        return True, "没有可用于自检的时间窗"

    checked = 0
    for start in windows:
        final_db = rms_db(final, start)
        voice_db = rms_db(voice, start)
        if final_db is None or voice_db is None:
            continue
        checked += 1
        if voice_db > -40 and final_db < voice_db - 14:
            return False, f"{start:.0f}s 处成片比旁白低 {voice_db - final_db:.1f} dB，旁白疑似未混入"
    if checked == 0:
        return True, "自检窗口解码失败，跳过"
    return True, f"旁白混入自检通过（{checked} 个窗口）"

def speed_up_final(path: Path, speed: float) -> float:
    """整条成片按 speed 倍加速（画面 + 音轨同步），返回新时长。

    字幕已烧进画面，加速后自动同步变快，不需要重新对时间轴。
    atempo 单级只支持 0.5–2.0，超过就拆成两级串联。
    """
    if speed is None:
        return float(probe(str(path)).get("duration") or 0)
    speed = max(0.5, min(3.0, float(speed)))
    if abs(speed - 1.0) < 0.01:
        return float(probe(str(path)).get("duration") or 0)
    stages: list[str] = []
    remaining = speed
    while remaining > 2.0:
        stages.append("atempo=2.0")
        remaining /= 2.0
    stages.append(f"atempo={remaining:.4f}")
    tmp = path.with_name(path.stem + ".speed" + path.suffix)
    emit(phase="render", progress=97, message=f"成片加速 ×{speed:.2f}（画面与音轨同步）")
    run([FFMPEG, "-y", "-hide_banner", "-loglevel", "error", "-i", str(path),
         "-filter_complex", f"[0:v]setpts=PTS/{speed:.4f}[v];[0:a]{','.join(stages)}[a]",
         "-map", "[v]", "-map", "[a]",
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
         "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(tmp)], timeout=3600)
    if not tmp.is_file() or tmp.stat().st_size < 1024:
        raise RuntimeError("成片加速失败：输出为空")
    tmp.replace(path)
    duration = float(probe(str(path)).get("duration") or 0)
    emit(phase="render", progress=98, message=f"成片加速完成：{duration:.1f}s（×{speed:.2f}）")
    return duration


def write_cover_layout_cache(out: Path, style: dict, detected_count: int, narration_total: int,
                             scene_centers: dict | None = None) -> None:
    """把主成片检测到的原字幕中心/高度写入 output/cover_layout.json，供独立导出分版复用。"""
    if not style or not style.get("coverCenterY"):
        return
    try:
        payload = {
            "coverCenterY": float(style.get("coverCenterY") or 0.0),
            "coverHeight": float(style.get("coverHeight") or 0.0),
            "maskCenterY": float(style.get("maskCenterY") or style.get("coverCenterY") or 0.0),
            "detected": int(detected_count),
            "narrationTotal": int(narration_total),
        }
        if isinstance(scene_centers, dict) and scene_centers:
            payload["sceneCenters"] = {str(k): round(float(v), 5) for k, v in scene_centers.items()
                                       if str(k) and v is not None}
        (out / "cover_layout.json").write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    except Exception:  # noqa: BLE001
        pass


def render_stage(
    project: dict,
    edl: list[dict],
    timeline_cues: list[dict],
    cues: list[dict],
    transcript: list[dict],
    materials_info: dict,
    work: Path,
    out: Path,
    timeline: dict,
) -> list[dict]:
    """切片 -> 拼画面 -> 生成 ASS -> 拼音轨 -> 混 BGM -> 成片 -> 封面。"""
    config = project.get("config", {})
    width, height = canvas_for(config, materials_info)
    fps = int(config.get("fps") or 25)
    duration = float(timeline.get("duration") or sum(float(item["duration"]) for item in edl))
    emit(phase="render", progress=78, message=f"切分并合成画面（画布 {width}x{height} @ {fps}fps，{len(edl)} 段）")

    style = dict(config.get("subtitle") or {})
    mask = resolve_mask_region(style, width, height)
    mask_arg = None
    narration_total = sum(1 for item in edl if item.get("kind") == "narration")
    need = max(2, int(narration_total * 0.3))
    region_mode = str(style.get("maskRegion") or "auto").lower()
    rects: list = []
    if region_mode not in ("", "auto"):
        if mask:
            emit(
                phase="render",
                progress=78,
                message=(
                    f"原片字幕打码：按所选区域（{region_mode}）整片覆盖解说段 "
                    f"y={mask['y']}..{mask['y'] + mask['h']}（{mask['mode']}）"
                ),
            )
    else:
        try:
            rects = detect_subtitle_rects(edl, width, height)
        except Exception as error:  # noqa: BLE001
            rects = []
            emit(phase="render", progress=78, message=f"原字幕自动定位失败，使用默认字幕行区域（{error}）")
    detected = [rect for rect in rects if rect]
    scene_centers: dict[str, float] = {}
    if region_mode in ("", "auto") and detected:
        # 新字幕压在原来那行字上：记下原字幕的中心与字高，字号按原字幕高度定
        centers = sorted(
            float(rect["centerY"]) if rect.get("centerY") is not None
            else (rect["y"] + rect["h"] / 2.0) / height
            for rect in detected
        )
        heights = sorted(
            float(rect["glyphHeight"]) if rect.get("glyphHeight") is not None
            else rect["h"] / height
            for rect in detected
        )
        style["coverCenterY"] = centers[len(centers) // 2]
        style["coverHeight"] = heights[len(heights) // 2]
        style["maskCenterY"] = style["coverCenterY"]
        consensus = max((int(rect.get("segments") or 0) for rect in detected), default=0)
        row_count = len({round(float(v), 4) for v in centers})
        emit(
            phase="render",
            progress=78,
            message=(
                f"原字幕定位：{len(detected)}/{narration_total} 段有原字幕并精准打码"
                + (f"（{row_count} 条字幕行，主行共识 {consensus} 段）" if consensus else "")
                + f"，字高 {style['coverHeight'] * 100:.1f}% —— 只模糊文字范围，无字幕段不打码"
            ),
        )
        for index, item in enumerate(edl):
            rect = rects[index] if index < len(rects) else None
            if not rect or item.get("kind") != "narration":
                continue
            scene_id = str(item.get("sceneId") or "")
            if not scene_id:
                continue
            try:
                scene_centers[scene_id] = float(
                    rect.get("centerY") if rect.get("centerY") is not None
                    else (rect["y"] + rect["h"] / 2.0) / height
                )
            except Exception:  # noqa: BLE001
                continue
    elif mask:
        style["coverCenterY"] = mask["top"] + mask["height"] / 2
        style["coverHeight"] = mask["height"]
        style["maskCenterY"] = style["coverCenterY"]
        if region_mode in ("", "auto"):
            emit(
                phase="render",
                progress=78,
                message=(
                    f"原字幕未检出（{len(detected)}/{narration_total}），按字幕行区域兜底："
                    f"y={mask['y']}..{mask['y'] + mask['h']}（{mask['mode']}）"
                ),
            )
    write_cover_layout_cache(out, style, len(detected), narration_total, scene_centers)
    if mask:
        if region_mode not in ("", "auto"):
            mask_arg = [mask if item.get("kind") == "narration" else None for item in edl]
        elif detected:
            # 逐段使用各自紧贴字幕文字的框；没有原字幕的段保持 None，不雾化画面
            mask_arg = [
                ({**rect, "mode": mask["mode"]}
                 if rect and edl[index].get("kind") == "narration" else None)
                for index, rect in enumerate(rects)
            ]
        else:
            mask_arg = [mask if item.get("kind") == "narration" else None for item in edl]
    clips = slice_clips(edl, work, width, height, fps, mask_arg)
    concat = work / "clips.txt"
    concat.write_text("\n".join(f"file '{clip.as_posix()}'" for clip in clips), "utf-8")
    video = work / "video.mp4"
    run([FFMPEG, "-y", "-f", "concat", "-safe", "0", "-i", str(concat), "-c", "copy", str(video)], timeout=1800)

    sources = bilingual_source_map(edl, transcript) if style.get("bilingual") else None
    ass = out / "subtitles.ass"
    role_tags: list[dict] = []
    characters_file = out / "characters.json"
    if config.get("roleTags", True) and characters_file.exists():
        try:
            characters = json.loads(characters_file.read_text("utf-8"))
            if isinstance(characters, dict):
                characters = characters.get("characters") or []
            if isinstance(characters, list) and characters:
                role_tags = build_role_tags(characters, timeline_cues, width, height)
                if role_tags:
                    emit(phase="render", progress=87,
                         message="角色名牌：" + "、".join(tag["name"] for tag in role_tags))
        except Exception as error:  # noqa: BLE001
            emit(phase="render", progress=87, message=f"角色名牌生成失败（忽略）：{error}")
    _hl_on = bool(style.get("highlight", True))
    _hl_color = str(style.get("highlightColor") or "#FFD75E")
    _names: list[str] = []
    try:
        _cf = out.parent / "characters.json"
        if _cf.is_file():
            _payload = json.loads(_cf.read_text(encoding="utf-8"))
            _rows = _payload.get("characters") if isinstance(_payload, dict) else _payload
            for _item in (_rows or [])[:8]:
                _name = str((_item or {}).get("name") or "").strip()
                if _name:
                    _names.append(_name)
    except Exception:
        _names = []
    for _extra in (style.get("highlightKeywords") or []):
        _extra = str(_extra).strip()
        if _extra:
            _names.append(_extra)
    drama_title = resolve_drama_title(config, out, materials_info, project.get("name") or "")
    if drama_title:
        emit(phase="render", progress=87, message=f"顶部片名：{drama_title}")
    build_ass(timeline_cues, out, width, height, style, sources, role_tags,
              keywords=_names if _hl_on else None, highlight=_hl_color if _hl_on else None,
              drama_title=drama_title, total_duration=duration,
              cue_center_map=scene_centers or None)
    burn = resolve_burn(config)
    if not burn:
        emit(phase="render", progress=88, message="字幕不烧录（subtitle.burn=false 或 subtitleMode=existing）")

    voice = build_voice_track(edl, cues, materials_info, work)
    bgm = synth_bgm(config, work, duration)
    if bgm:
        config["_bgmPath"] = str(bgm)
    # 爆款开头（第 1 段 teaser/hook）用的是原声，BGM 从这里之后才进
    hook_seconds = 0.0
    if edl and (edl[0].get("isTeaser") or edl[0].get("kind") == "hook"):
        hook_seconds = float(edl[0].get("duration") or 0.0)
    if hook_seconds > 0 and bool(config.get("bgmSkipHook", True)):
        emit(phase="render", progress=90,
             message=f"BGM 跳过爆款开头：从 {hook_seconds:.1f}s 开始铺底")

    emit(phase="render", progress=90, message="合成画面、旁白与背景音乐")
    final = out / "final.mp4"
    # 旁白对齐系数（含用户旁白音量）+ 原声电平 + EDL 原声段统一由 build_mix_config 计算
    mix_config = build_mix_config(project, config, voice, edl, bgm)

    # 片尾：默认接 ~/Desktop/短剧解说/片尾.mp4；片尾可以是别的分辨率/帧率，拼接时统一归一化
    outro_path = resolve_outro_path(config)
    outro_ok = bool(config.get("outroEnabled", True)) and outro_path.is_file()
    if bool(config.get("outroEnabled", True)) and not outro_path.is_file():
        emit(phase="render", progress=90, message=f"片尾文件不存在，跳过：{outro_path}")
    render_target = (work / "final_main.mp4") if outro_ok else final
    has_original = bool(mix_config.get("_hasOriginal"))
    if has_original:
        emit(phase="render", progress=92,
             message=f"混音三层：旁白 + 原声（{mix_config.get('_originalVolume', 0.35):.2f}·闪避）+ BGM（音量 ×{config.get('bgmVolume', 1)}）")
    narration_windows = compute_narration_windows(edl, timeline_cues)
    if narration_windows and bool(config.get("mute_original_during_narration", True)):
        emit(phase="render", progress=92,
             message=f"原声门控：解说期间原声轨留空（{len(narration_windows)} 个区间），仅在原片段播放原声")
    mix_final(video, voice, ass, render_target, mix_config, duration, burn, bgm, hook_seconds,
              has_original=has_original, narration_windows=narration_windows, work_dir=work)

    # 旁白校验：成片响度 vs 旁白响度，差太多说明被原声/BGM 盖住或根本没混进去
    try:
        final_db = measure_loudness(str(render_target))
        voice_db = measure_loudness(str(voice))
        if final_db is not None and voice_db is not None:
            delta = final_db - voice_db
            note = "正常" if abs(delta) <= 12 else ("旁白可能被盖住" if delta < -12 else "成片明显更响，注意爆音")
            emit(phase="render", progress=93,
                 message=f"旁白校验：成片 {final_db:.1f} LUFS / 旁白 {voice_db:.1f} LUFS（差 {delta:+.1f} dB，{note}）")
    except Exception:  # noqa: BLE001
        pass
    if outro_ok:
        try:
            try:
                outro_gap = max(0.0, min(2.0, float(config.get("outroGapSeconds", 0.4))))
            except (TypeError, ValueError):
                outro_gap = 0.4
            append_outro(render_target, outro_path, final, width, height, fps, gap=outro_gap)
        except Exception as error:  # noqa: BLE001
            emit(phase="render", progress=96, message=f"片尾拼接失败，保留无片尾成片：{error}")
            shutil.copy2(render_target, final)

    # 响度收口：压到平台口径（-14 LUFS / -1 dBTP），只重编码音频轨（画面 -c:v copy 零损失）
    if bool(config.get("normalizeLoudness", True)):
        try:
            norm_i, norm_tp = normalize_final_loudness(final)
            if norm_i is not None:
                peak_note = f" / 真峰值 {norm_tp:.1f} dBTP" if norm_tp is not None else ""
                emit(phase="render", progress=96,
                     message=f"响度收口：{norm_i:.1f} LUFS{peak_note}（目标 -14 LUFS / -1 dBTP）")
        except Exception as error:  # noqa: BLE001
            emit(phase="render", progress=96, message=f"响度收口失败（保留原始响度）：{error}")

    # 成片整体加速：**一律禁用**（skill v3 不许任何变速；变速会让时间轴、
    # 字幕和时长全部对不上）。config.videoSpeed 不再生效。
    final_speed = 1.0
    if abs(final_speed - 1.0) >= 0.01:
        try:
            duration = speed_up_final(final, final_speed)
        except Exception as error:  # noqa: BLE001
            emit(phase="render", progress=96, message=f"整片加速失败，保留原速成片：{error}")

    # 旁白混入自检：防止再次出现"成片没有解说"
    try:
        ok_mix, detail = narration_mix_check(final, voice, timeline_cues)
        emit(phase="render", progress=96,
             message=("旁白混入自检：" if ok_mix else "⚠ 旁白混入自检失败：") + detail)
    except Exception as error:  # noqa: BLE001
        emit(phase="render", progress=96, message=f"旁白自检跳过：{error}")

    try:
        run([FFMPEG, "-y", "-ss", "0.5", "-i", str(final), "-frames:v", "1", "-q:v", "3", str(out / "cover.jpg")],
            timeout=300)
    except Exception as error:  # noqa: BLE001
        emit(phase="render", progress=97, message=f"封面抽帧失败（已忽略）：{error}")

    # 有剧方海报就用海报当封面（星图任务会把原片文件夹里的「封面.*」写进 coverPoster）
    poster = str(config.get("coverPoster") or "").strip()
    if poster and Path(poster).is_file():
        try:
            shutil.copy2(poster, out / "cover.jpg")
            # 抖音封面是 3:4：预先裁好一张，上传后不用再靠页面裁剪（页面裁剪会把标题字裁掉）
            try:
                run([
                    FFMPEG, "-y", "-i", str(poster),
                    "-filter_complex",
                    "[0:v]scale=1080:1440:force_original_aspect_ratio=increase,crop=1080:1440,boxblur=24:2[bg];"
                    "[0:v]scale=1080:1440:force_original_aspect_ratio=decrease[fg];"
                    "[bg][fg]overlay=(W-w)/2:(H-h)/2",
                    "-frames:v", "1", "-q:v", "2", str(out / "cover_3x4.jpg")
                ], timeout=120)
            except Exception:  # noqa: BLE001
                pass
            emit(phase="render", progress=97, message=f"封面用剧照海报：{Path(poster).name}")
        except Exception as error:  # noqa: BLE001
            emit(phase="render", progress=97, message=f"封面替换失败（保留抽帧）：{error}")

    # DUAN-20: 按制作页版本选择分别导出星图版 / 别名分佣版 / 双版，互不覆盖且保留普通版行为
    edition_mode = str(config.get("editionMode") or "standard").strip().lower()
    if edition_mode in ("starmap", "alias", "both"):
        import editions as _editions  # noqa: PLC0415
        ed_settings = _editions.normalize_edition_settings(config, fallback_drama_title=drama_title)
        ed_targets = ["starmap", "alias"] if edition_mode == "both" else [edition_mode]
        if "alias" in ed_targets:
            alias_check = _editions.validate_alias_edition(ed_settings)
            if not alias_check["ok"]:
                raise RuntimeError("别名分佣版校验未通过：" + "；".join(b["message"] for b in alias_check["blockers"]))
        base_pub = {"title": project.get("name") or "", "description": "", "hashtags": []}
        if (out / "publish.json").is_file():
            try:
                base_pub = json.loads((out / "publish.json").read_text("utf-8"))
            except Exception:  # noqa: BLE001
                pass
        for ed_key in ed_targets:
            ed_dir = out / "editions" / ed_key
            ed_dir.mkdir(parents=True, exist_ok=True)
            if ed_key == "starmap":
                ed_top_title = _editions.wrap_book_title(ed_settings["starmapConfig"]["dramaTitle"] or drama_title)
                ed_badge_text = ""
                ed_badge_warnings: list[str] = []
            else:
                ed_top_title = _editions.wrap_book_title(ed_settings["aliasConfig"]["aliasName"])
                badge_info = _editions.resolve_left_promo_badge(ed_settings["aliasConfig"])
                ed_badge_text = badge_info["text"]
                ed_badge_warnings = badge_info["warnings"]
            emit(phase="render", progress=97, message=f"导出分版成片：{ed_key}（顶部 {ed_top_title or '无'} · 左侧贴字 {ed_badge_text or '无'}）")
            build_ass(
                timeline_cues, ed_dir, width, height, style, sources, role_tags,
                keywords=_names if _hl_on else None, highlight=_hl_color if _hl_on else None,
                drama_title=ed_top_title, total_duration=duration, left_badge_text=ed_badge_text,
            )
            ed_final = ed_dir / "final.mp4"
            ed_outro = starmap_outro() if ed_key == "starmap" else (outro_path if outro_ok else None)
            ed_render_target = (work / f"final_main_{ed_key}.mp4") if ed_outro else ed_final
            mix_final(
                video, voice, ed_dir / "subtitles.ass", ed_render_target, mix_config, duration,
                burn=True if (burn or ed_top_title or ed_badge_text) else False,
                bgm=bgm, hook_seconds=hook_seconds,
                has_original=has_original, narration_windows=narration_windows, work_dir=work,
            )
            if ed_outro:
                try:
                    outro_gap = max(0.0, min(2.0, float(config.get("outroGapSeconds", 0.4))))
                except (TypeError, ValueError):
                    outro_gap = 0.4
                try:
                    append_outro(ed_render_target, ed_outro, ed_final, width, height, fps, gap=outro_gap)
                except Exception:  # noqa: BLE001
                    if ed_key == "starmap":
                        raise
                    shutil.copy2(ed_render_target, ed_final)
            if bool(config.get("normalizeLoudness", True)):
                try:
                    normalize_final_loudness(ed_final)
                except Exception:  # noqa: BLE001
                    pass
            try:
                run([FFMPEG, "-y", "-ss", "0.5", "-i", str(ed_final), "-frames:v", "1", "-q:v", "3", str(ed_dir / "cover.jpg")], timeout=120)
            except Exception:  # noqa: BLE001
                pass
            if ed_key == "starmap" and poster and Path(poster).is_file():
                try:
                    shutil.copy2(poster, ed_dir / "cover.jpg")
                    if (out / "cover_3x4.jpg").is_file():
                        shutil.copy2(out / "cover_3x4.jpg", ed_dir / "cover_3x4.jpg")
                except Exception:  # noqa: BLE001
                    pass
            pub_base = (
                _editions.apply_task_requirements_to_publish(base_pub, config.get("taskRequirements"))
                if ed_key == "starmap" else base_pub
            )
            ed_pub = _editions.build_edition_publish(ed_key, pub_base, ed_settings)
            try:
                ed_info = probe(str(ed_final))
                ed_w, ed_h, ed_dur = int(ed_info.get("width") or width), int(ed_info.get("height") or height), float(ed_info.get("duration") or duration)
            except Exception:  # noqa: BLE001
                ed_w, ed_h, ed_dur = width, height, duration
            _editions.write_edition_meta(
                ed_dir,
                edition_key=ed_key,
                settings=ed_settings,
                top_title=ed_top_title,
                left_badge_text=ed_badge_text,
                badge_warnings=ed_badge_warnings,
                publish_meta=ed_pub,
                width=ed_w,
                height=ed_h,
                duration=ed_dur,
            )

    artifacts = build_artifacts(out)
    try:
        info = probe(str(final))
        final_width, final_height, real_duration = info["width"], info["height"], info["duration"]
    except Exception:
        final_width, final_height, real_duration = width, height, duration
    chars = sum(len(re.sub(r"\s+", "", str(cue.get("text") or ""))) for cue in timeline_cues)
    emit(
        phase="render",
        progress=97,
        message=f"成片：{final_width}x{final_height} · {real_duration:.1f}s · {chars} 字 · {len(edl)} 段",
        artifacts=artifacts,
    )
    return artifacts


def starmap_outro():
    path = Path.home() / "Desktop" / "短剧解说" / "片尾.mp4"
    if not path.is_file():
        raise FileNotFoundError(f"星图版缺少片尾：{path}")
    return path


def resolve_outro_path(config: dict) -> Path:
    """片尾文件定位：配置为空 / 相对路径 / 名字不对，都在 ~/Desktop/短剧解说 里兜底找一遍。"""
    workspace = Path.home() / "Desktop" / "短剧解说"
    raw = str(config.get("outroPath") or "").strip()
    candidates: list[Path] = []
    if raw:
        candidate = Path(raw).expanduser()
        candidates.append(candidate if candidate.is_absolute() else workspace / candidate)
    candidates.append(workspace / "片尾.mp4")
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    # 名字带空格/别的扩展名也认（片尾、片尾1、片尾 .mp4 …）
    for pattern in ("片尾*.mp4", "片尾*.mov", "*片尾*.mp4"):
        found = sorted(workspace.glob(pattern))
        if found:
            return found[0]
    return candidates[0]


def export_stage(project: dict, final: Path, config: dict) -> Path | None:
    """把成片复制到导出目录；没配就落到 ~/Desktop/短剧解说/成片。分版成片按独立文件名导出不相互覆盖。"""
    target = str(config.get("exportDir") or "").strip()
    if not target:
        target = str(Path.home() / "Desktop" / "短剧解说" / "成片")
    try:
        directory = Path(target).expanduser()
        directory.mkdir(parents=True, exist_ok=True)
        out = final.parent
        edition_mode = str(config.get("editionMode") or "standard").strip().lower()
        if edition_mode in ("starmap", "alias", "both"):
            import editions as _editions  # noqa: PLC0415
            ed_settings = _editions.normalize_edition_settings(config)
            last_dest = None
            for ed_key in (["starmap", "alias"] if edition_mode == "both" else [edition_mode]):
                ed_final = out / "editions" / ed_key / "final.mp4"
                if not ed_final.is_file():
                    continue
                if ed_key == "alias":
                    alias_name = ed_settings["aliasConfig"]["aliasName"] or "别名分佣"
                    fname = sanitize_filename(f"{alias_name}-别名分佣版") + ".mp4"
                else:
                    base_name = ed_settings["starmapConfig"]["dramaTitle"] or project.get("name") or project.get("id") or "video"
                    fname = sanitize_filename(f"{base_name}-星图版") + ".mp4"
                dest = directory / fname
                shutil.copy2(ed_final, dest)
                emit(phase="export", progress=99, message=f"已导出分版成片到 {dest}")
                last_dest = dest
            if last_dest is not None:
                return last_dest
        name = sanitize_filename(project.get("name") or project.get("id") or "video") + ".mp4"
        destination = directory / name
        shutil.copy2(final, destination)
        emit(phase="export", progress=99, message=f"已导出到 {destination}")
        return destination
    except Exception as error:  # noqa: BLE001
        emit(phase="export", progress=99, message=f"导出失败（已忽略）：{error}")
        return None


# ═══════════════════════════════════════════════════════════════════════════
# 剪映导入包（11.x 草稿已加密，走「分轨素材 + SRT」这条路）
# ═══════════════════════════════════════════════════════════════════════════

def _srt_stamp(seconds: float) -> str:
    seconds = max(0.0, float(seconds))
    hours = int(seconds // 3600)
    minutes = int((seconds % 3600) // 60)
    secs = seconds % 60
    return f"{hours:02d}:{minutes:02d}:{secs:06.3f}".replace(".", ",")


def build_outro_filter(width: int, height: int, fps: int, outro_seconds: float,
                       outro_has_audio: bool, gap: float = 0.4) -> str:
    """主片 + 片尾 concat 的滤镜：片尾可能是 30fps / HEVC / 别的分辨率，全部归一化再拼。

    gap：主片结尾留白 0.4 秒再接卡。之前关注卡直接骑在最后一句「谁先扛不住」上，
    尾音被切掉、说话还没收住就跳卡片。
    """
    base = (f"scale={width}:{height}:force_original_aspect_ratio=increase,"
            f"crop={width}:{height},fps={fps},setsar=1,format=yuv420p")
    pad = max(0.0, min(2.0, float(gap)))
    v0 = f"[0:v]{base},tpad=stop_mode=clone:stop_duration={pad:.3f}[v0]"
    a0 = (f"[0:a]aresample=44100,aformat=sample_fmts=fltp:channel_layouts=stereo,"
          f"apad=pad_dur={pad:.3f}[a0]")
    if outro_has_audio:
        a1 = "[1:a]aresample=44100,aformat=sample_fmts=fltp:channel_layouts=stereo[a1]"
    else:
        a1 = (f"anullsrc=r=44100:cl=stereo,atrim=0:{max(0.2, float(outro_seconds)):.3f},"
              "aformat=sample_fmts=fltp:channel_layouts=stereo[a1]")
    return (
        f"{v0};[1:v]{base}[v1];{a0};{a1};"
        "[v0][a0][v1][a1]concat=n=2:v=1:a=1[v][a]"
    )


def append_outro(main: Path, outro: Path, final: Path, width: int, height: int, fps: int,
                 gap: float = 0.4) -> Path:
    """把片尾接在成片后面（画面归一化到成片画布，音频统一 44.1k 立体声）。"""
    info = probe(str(outro))
    outro_seconds = float(info.get("duration") or 0.0)
    filter_complex = build_outro_filter(
        width, height, fps, outro_seconds, bool(info.get("has_audio")), gap)
    cmd = [
        FFMPEG, "-y", "-i", str(main), "-i", str(outro),
        "-filter_complex", filter_complex,
        "-map", "[v]", "-map", "[a]",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
        "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart",
        str(final),
    ]
    run(cmd, timeout=3600)
    emit(phase="render", progress=96,
         message=f"已接片尾：{outro.name}（{outro_seconds:.1f}s）→ {final.name}")
    return final


def _link_or_copy(source: Path, target: Path) -> None:
    """优先硬链接（同盘不占空间），已存在且就是同一个文件则直接跳过。"""
    try:
        if target.exists():
            try:
                if os.path.samefile(source, target):
                    return
            except OSError:
                pass
            target.unlink()
        os.link(source, target)
        return
    except Exception:  # noqa: BLE001
        pass
    try:
        if target.exists() and os.path.samefile(source, target):
            return
        shutil.copy2(source, target)
    except Exception:  # noqa: BLE001
        pass


def _write_jianying_package(project_dir: Path, package: Path) -> dict:
    """把成片拆成剪映能直接拖进去的分轨素材包。

    剪映 11.x 的 `draft_content.json` 是加密的（实测开头是 base64 串），直接写草稿不可行；
    但剪映对「按顺序的片段 + 独立配音 + SRT 字幕」支持很好，这套包拖进去就是可编辑工程。
    """
    out = project_dir / "output"
    work = project_dir / "work"
    clips_dir = package / "clips"
    audio_dir = package / "audio"
    clips_dir.mkdir(parents=True, exist_ok=True)
    audio_dir.mkdir(parents=True, exist_ok=True)

    # clips.txt is the ordered list FFmpeg actually concatenated. Older projects
    # may only have their edit list, or just the numbered slices.
    concat = work / "clips.txt"
    edl_file = out / "edl.json"
    if concat.is_file():
        lines = concat.read_text(encoding="utf-8-sig").splitlines()
        clips = [work / Path(line[6:-1]).name for line in lines if line.startswith("file '") and line.endswith("'")]
    elif edl_file.is_file():
        edl = json.loads(edl_file.read_text(encoding="utf-8-sig"))
        rows = edl if isinstance(edl, list) else edl["edl"]
        clips = [work / f"clip_{i:05d}.mp4" for i in range(len(rows))]
    else:
        clips = sorted(work.glob("clip_*.mp4"))
    if not clips:
        raise RuntimeError("没有切片（work/clip_*.mp4），先跑一次成片再导出")
    rows = []
    for index, clip in enumerate(clips, start=1):
        target = clips_dir / f"{index:04d}.mp4"
        shutil.copy2(clip, target)
        rows.append((index, target.name, clip.stat().st_size))

    for name in ("voice.m4a", "voice.wav", "bgm.m4a"):
        source = work / name
        if source.exists():
            shutil.copy2(source, audio_dir / name)

    cues_path = out / "cues.json"
    srt_lines = []
    if cues_path.exists():
        data = json.loads(cues_path.read_text("utf-8"))
        cues = data.get("cues") if isinstance(data, dict) else data
        for order, cue in enumerate(cues or [], start=1):
            start = float(cue.get("timelineStart") or 0.0)
            duration = float(cue.get("timelineEnd") or 0.0) - start
            if duration <= 0:
                duration = float(cue.get("duration") or 0.0)
            text = str(cue.get("text") or "").strip()
            if not text:
                continue
            srt_lines.append(
                f"{order}\n{_srt_stamp(start)} --> {_srt_stamp(start + max(0.4, duration))}\n{text}\n")
    (package / "subtitles.srt").write_text("\n".join(srt_lines), "utf-8-sig")

    with (package / "timeline.csv").open("w", encoding="utf-8-sig", newline="") as handle:
        handle.write("order,file,bytes\n")
        for order, name, size in rows:
            handle.write(f"{order},{name},{size}\n")

    (package / "README.txt").write_text(
        "剪映导入步骤\n"
        "1. 新建草稿 → 「媒体」→ 导入 clips 文件夹里的全部片段（按 0001、0002… 顺序拖到主轨）\n"
        "2. audio/voice.m4a 拖到音频轨（这就是解说），audio/bgm.m4a 另起一轨当背景乐\n"
        "3. 字幕：文本 → 本地字幕 → 导入 subtitles.srt（时间轴已对齐成片）\n"
        "4. 需要原片环境声时，从 clips 里对应片段解绑音频即可\n",
        "utf-8")

    return {"clips": len(rows), "subtitles": len(srt_lines)}


def export_jianying(project_dir: Path) -> dict:
    out = project_dir / "output"
    package = out / "剪映导入包"
    with tempfile.TemporaryDirectory(dir=out, prefix=".jianying-") as staging:
        staged = Path(staging) / "next"
        info = _write_jianying_package(project_dir, staged)
        # Keep the previous package available until every file has been copied.
        previous = out / f".jianying-previous-{Path(staging).name}"
        if package.exists():
            package.rename(previous)
        try:
            staged.rename(package)
        except OSError:
            if previous.exists():
                previous.rename(package)
            raise
        if previous.exists():
            shutil.rmtree(previous)
    emit(phase="export", progress=99, message=f"剪映导入包已生成：{package}")
    return {"package": str(package), **info}


# ═══════════════════════════════════════════════════════════════════════════
# main
# ═══════════════════════════════════════════════════════════════════════════

def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--project", required=True)
    parser.add_argument("--mode", default=None,
                        help="覆盖 DSH_AI_VIDEO_MODE（full|plan|review|render-from-review|rematch|render-existing|render-editions）")
    parser.add_argument("--editions", default="", help="指定导出版本，逗号分隔（starmap,alias）")
    args = parser.parse_args()
    global MODE
    if args.mode:
        MODE = args.mode

    project_dir = Path(args.project)
    project = json.loads((project_dir / "project.json").read_text("utf-8-sig"))
    project["config"] = normalize_config(project, project_dir)
    config = project["config"]
    work = project_dir / "work"
    out = project_dir / "output"
    work.mkdir(parents=True, exist_ok=True)
    out.mkdir(parents=True, exist_ok=True)
    review_file = out / "script_review.json"

    # 选集：只保留用户点名的那几集，脚本与成片都按这批素材走
    selection = str(config.get("episodeSelection") or "").strip()
    if selection:
        if not parse_episode_spec(selection):
            raise RuntimeError(f"选集格式无法识别：{selection}；请使用 1-5,8,12 这样的格式")
        before = list(project.get("materials") or [])
        picked = filter_materials_by_episodes(before, selection)
        if not picked:
            raise RuntimeError(f"选集 {selection} 未匹配到任何素材，已停止；不会改用全部文件")
        project["materials"] = picked
        emit(phase="probe", progress=5,
             message=f"选集 {selection}：从 {len(before)} 集里取 {len(picked)} 集")

    try:
        if MODE == "render-editions":
            import editions as _editions  # noqa: PLC0415
            raw_ed = str(args.editions or os.environ.get("DSH_AI_VIDEO_EDITIONS") or "").strip()
            requested = [x.strip() for x in raw_ed.split(",") if x.strip()] if raw_ed else None
            emit(phase="render", progress=25, message="正在按分版设置导出星图版/别名分佣版成片…")
            result = _editions.render_editions_standalone(sys.modules[__name__], project_dir, project, requested)
            export_stage(project, out / "final.mp4", config)
            rendered_keys = list((result.get("rendered") or {}).keys())
            emit(
                phase="done",
                progress=100,
                message=f"分版成片导出完成：{', '.join(rendered_keys)}",
                artifacts=build_artifacts(out),
            )
            return 0
        if MODE == "export-jianying":
            info = export_jianying(project_dir)
            emit(phase="done", progress=100,
                 message=f"剪映导入包：{info['package']}（{info['clips']} 段 / {info['subtitles']} 条字幕）",
                 artifacts=build_artifacts(out))
            return 0
        if MODE in ("rematch", "render-existing"):
            # 快速迭代：复用现有 ASR、字幕 cue 和 TTS 文件，只重做匹配；需要时再渲染。
            transcript_path = out / "transcript.json"
            cues_path = out / "cues.json"
            if not transcript_path.is_file() or not cues_path.is_file():
                raise RuntimeError("缺少 transcript.json 或 cues.json，无法复用；请先完整生成一次")
            transcript = json.loads(transcript_path.read_text("utf-8"))
            cues_payload = json.loads(cues_path.read_text("utf-8"))
            cues = cues_payload.get("cues") if isinstance(cues_payload, dict) else cues_payload
            if not cues:
                raise RuntimeError("现有 cues.json 没有字幕，无法重新匹配")
            # 若用户在重渲染/重匹配前改了原片穿插模式/密度/比例/片头，按确认稿重绑并复用已合成配音
            if config.get("sceneFirstMode") and (out / "scene_plan.json").is_file() and review_file.is_file():
                import scene_first as _sf  # noqa: PLC0415
                saved_plan = json.loads((out / "scene_plan.json").read_text("utf-8"))
                cur_policy = _sf.resolve_interleave_policy(
                    config,
                    episodes_count=len(project.get("materials") or []),
                    source_seconds=materials_total_duration(project),
                )
                if saved_plan.get("interleaveSignature") != cur_policy["signature"]:
                    emit(phase="match", progress=52,
                         message=f"检测到原片穿插配置变更（{cur_policy['prioritySource']}），按确认稿重绑时间线")
                    review = json.loads(review_file.read_text("utf-8"))
                    confirmed = [str(item).strip() for item in (review.get("lines") or []) if str(item or "").strip()]
                    if confirmed:
                        new_plan, _bl, new_ids = _sf.bind_external_lines(
                            sys.modules[__name__], project, transcript, out, confirmed,
                            review.get("orderedLines"), opening_selection=review.get("openingSelection"),
                        )
                        review.update({"scenePlan": new_plan, "sceneIds": new_ids,
                                       "boundAt": time.strftime("%Y-%m-%d %H:%M:%S")})
                        review_file.write_text(json.dumps(review, ensure_ascii=False, indent=1), "utf-8")
                        rebuilt_script = {
                            "title": review.get("title"),
                            "lines": [{"text": t, "sceneId": sid} for t, sid in zip(confirmed, new_ids)],
                            "characters": [],
                            "source": "scene-first-review",
                            "allowAutoExpand": False,
                            "targetChars": int(review.get("targetChars") or sum(len(t) for t in confirmed)),
                            "targetSource": "review",
                            "chars": sum(len(t) for t in confirmed),
                            "targetDuration": 0.0,
                            "scenePlan": new_plan,
                        }
                        (out / "scene_plan.json").write_text(json.dumps(new_plan, ensure_ascii=False, indent=2), "utf-8")
                        (out / "script.json").write_text(json.dumps(rebuilt_script, ensure_ascii=False, indent=1), "utf-8")
                        cues = tts_stage(project, rebuilt_script, work, out)
            edl, timeline_cues, timeline = match_stage(project, cues, transcript, out)
            if MODE == "rematch":
                emit(phase="done", progress=100,
                     message="只重新匹配完成：已复用转写和配音，未重新生成文案/TTS，也未渲染整片",
                     artifacts=build_artifacts(
                         out, only=("edl.json", "timeline.json", "cues.json", "align_map.json", "align_map_status.json")))
                return 0
            materials_info = probe_stage(project, out)
            render_stage(project, edl, timeline_cues, cues, transcript, materials_info, work, out, timeline)
            export_stage(project, out / "final.mp4", config)
            emit(phase="done", progress=100, message="已复用现有配音重新出片", artifacts=build_artifacts(out))
            return 0
        if MODE == "render-from-review":
            # 人工改完脚本后直接开渲：不重新跑 ASR / 文案，只复用上次的转写与改好的脚本
            if not review_file.exists():
                sibling = _find_sibling_review(project_dir)
                if sibling and sibling.is_file():
                    review_file.parent.mkdir(parents=True, exist_ok=True)
                    review_file.write_bytes(sibling.read_bytes())
                    emit(phase="script", progress=45,
                         message=f"已恢复该项目的已确认文案：{sibling.parent.name}")
                else:
                    raise RuntimeError("没有可用的脚本预览（output/script_review.json），请先生成脚本")
            materials_info = probe_stage(project, out)
            transcript_path = out / "transcript.json"
            transcript = json.loads(transcript_path.read_text("utf-8")) if transcript_path.exists() else []
            if not transcript:
                transcript = load_review_transcript(project, out)
            if not transcript and (out / "pinned_shots.json").is_file():
                raise RuntimeError(
                    "无法恢复审核流程的原片转写；为避免解说与画面错配，已停止开渲。"
                    "请重新运行工作流的 ASR 阶段后再确认开渲")
            review = json.loads(review_file.read_text("utf-8"))
            texts = review.get("lines") or []
            review_chars = []
            chars_file = out / "characters.json"
            if chars_file.exists():
                try:
                    review_chars = json.loads(chars_file.read_text("utf-8"))
                    if isinstance(review_chars, dict):
                        review_chars = review_chars.get("characters") or []
                except Exception:  # noqa: BLE001
                    review_chars = []
            if review.get("orderedLines") and config.get("timelineMode") != "source_locked":
                config["sceneFirstMode"] = True
            scene_plan, scene_ids, rebuild_scene_review = resolve_scene_review_binding(config, review, len(texts))
            if config.get("sceneFirstMode") and scene_plan:
                if not scene_plan.get("reviewVersion") and (review.get("runId") or review.get("boundAt")):
                    rebuild_scene_review = True
                else:
                    import scene_first as _sf  # noqa: PLC0415
                    cur_policy = _sf.resolve_interleave_policy(
                        config,
                        episodes_count=len(project.get("materials") or []),
                        source_seconds=materials_total_duration(project),
                    )
                    if scene_plan.get("interleaveSignature") != cur_policy["signature"]:
                        rebuild_scene_review = True
                        emit(phase="script", progress=51,
                             message=f"原片穿插配置已更新（{cur_policy['prioritySource']}），按确认稿重新绑定原片")
            if rebuild_scene_review:
                legacy_review_path = out / "script_review_legacy.json"
                if not legacy_review_path.exists():
                    legacy_review_path.write_text(json.dumps(review, ensure_ascii=False, indent=1), "utf-8")
                emit(phase="script", progress=52,
                     message="正在按确认稿顺序绑定原片，保留完整旁白")
                import scene_first  # noqa: PLC0415
                # 关键：不再让模型重写，而是把「已确认的文案」按场景容量铺上去，
                # 保证成片配音 == 工作流里确认的那份稿子。
                confirmed = [str(item).strip() for item in texts if str(item or "").strip()]
                if (
                    str(config.get("openingMode") or "") == "summary_hook"
                    and str(review.get("effectiveOpeningMode") or review.get("openingMode") or "") != "summary_hook"
                ):
                    emit(
                        phase="script", progress=52,
                        message="片头提示：当前为已确认稿，保持原文不改写并关闭额外原声高光；如需生成总结式爽文开场请重跑第 6 步写稿",
                    )
                scene_plan, bound_lines, scene_ids = scene_first.bind_external_lines(
                    sys.modules[__name__], project, transcript, out, confirmed,
                    review.get("orderedLines"), opening_selection=review.get("openingSelection"),
                )
                texts = confirmed
                review = {**review,
                    "title": review.get("title") or (confirmed[0][:28] + "…" if confirmed else ""),
                    "lines": texts,
                    "chars": sum(len(text) for text in texts),
                    "targetChars": review.get("targetChars"),
                    "scenePlan": scene_plan, "sceneIds": scene_ids,
                    "boundAt": time.strftime("%Y-%m-%d %H:%M:%S"),
                }
                review_file.write_text(json.dumps(review, ensure_ascii=False, indent=1), "utf-8")
            if config.get("sceneFirstMode"):
                lines = [{"text": str(text), "sceneId": scene_ids[index]} for index, text in enumerate(texts)
                         if str(text).strip()]
            else:
                lines = [{"text": str(text)} for text in texts if str(text).strip()]
            original_script = {}
            if scene_plan and (out / "script.json").is_file():
                try:
                    original_script = json.loads((out / "script.json").read_text("utf-8"))
                except Exception:
                    original_script = {}
            original_texts = [str(line.get("text") or "") for line in (original_script.get("lines") or [])]
            script = {
                "title": review.get("title"),
                "lines": lines,
                "characters": review_chars,
                "source": "scene-first-review" if scene_plan else "review",
                "allowAutoExpand": False,
                "targetChars": int(review.get("targetChars") or sum(len(str(t)) for t in texts)),
                "targetSource": "review",
                "chars": sum(len(str(t)) for t in texts),
                "targetDuration": 0.0,
                "scenePlan": scene_plan,
            }
            if scene_plan:
                if config.get("sceneFirstMode") and not rebuild_scene_review:
                    import scene_first
                    scene_first.refresh_review_opening(scene_plan, config, transcript)
                by_id = {row["id"]: row for row in scene_plan.get("scenes") or []}
                for line in lines:
                    row = by_id.get(line["sceneId"])
                    if row is None or row.get("kind") == "original":
                        raise RuntimeError(f"人工稿场景 {line['sceneId']} 不存在或是原声段，已停止开渲")
                    # 刚绑定过的稿子：旁白已按场景容量铺好，这里不能再逐句覆盖（否则每场只剩最后一句）
                    if not rebuild_scene_review and not row.get("narration"):
                        row["narration"] = line["text"]
                (out / "scene_plan.json").write_text(json.dumps(scene_plan, ensure_ascii=False, indent=2), "utf-8")
            # match_stage 要求 script.json 存在；render-from-review 以前没写，导致「缺少 scene_plan/script/audio_manifest」
            (out / "script.json").write_text(json.dumps(script, ensure_ascii=False, indent=1), "utf-8")
            emit(phase="script", progress=55,
                 message=f"按人工稿开渲：{len(script['lines'])} 句 / {script['chars']} 字")
        else:
            materials_info = probe_stage(project, out)
            cached_transcript = out / "transcript.json"
            reuse = (MODE == "review" and cached_transcript.exists()
                     and not bool(config.get("forceAsr")))
            if reuse:
                try:
                    transcript = reusable_transcript(project, out)
                except Exception:  # noqa: BLE001
                    transcript = []
                if not transcript:
                    reuse = False
            if reuse:
                emit(phase="asr", progress=40,
                     message=f"复用上次转写（{len(transcript)} 个素材，forceAsr 可强制重转）")
            else:
                transcript = asr_stage(project, work, out)
            script = script_stage(project, transcript, out)

        publish = build_publish(project, script, config, use_model=True)
        (out / "publish.json").write_text(
            json.dumps(publish, ensure_ascii=False, indent=1), "utf-8")

        plan_only = MODE == "plan" or (MODE != "render-from-review" and str(config.get("sourceMode") or "").lower() == "script_only")
        if plan_only:
            reason = "plan 模式" if MODE == "plan" else "sourceMode=script_only"
            emit(
                phase="plan",
                progress=100,
                message=f"已生成文案与转写（{reason}，未合成视频）",
                artifacts=build_artifacts(out, only=("script.json", "transcript.json", "materials.json", "scene_plan.json", "style_report.json")),
            )
            return 0

        if MODE == "review":
            # 脚本预览：落盘给界面改，改完由界面触发 render-from-review
            texts = [str(line.get("text") or "").strip() for line in script.get("lines") or []]
            texts = [text for text in texts if text]
            review_file.write_text(json.dumps({
                "title": script.get("title"),
                "lines": texts,
                "chars": sum(len(text) for text in texts),
                "targetChars": script.get("targetChars"),
                "scenePlan": script.get("scenePlan"),
                "sceneIds": [line.get("sceneId") for line in (script.get("lines") or [])],
                "orderedLines": script.get("orderedLines") or [],
                "generatedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
            }, ensure_ascii=False, indent=1), "utf-8")
            emit(
                phase="review",
                progress=100,
                message=f"脚本待确认：{len(texts)} 句 / {sum(len(t) for t in texts)} 字（改完点「确认开渲」）",
                artifacts=build_artifacts(out, only=("script.json", "script_review.json", "transcript.json", "scene_plan.json", "style_report.json")),
            )
            return 0

        cues = tts_stage(project, script, work, out)
        edl, timeline_cues, timeline = match_stage(project, cues, transcript, out)
        artifacts = render_stage(
            project, edl, timeline_cues, cues, transcript, materials_info, work, out, timeline
        )
        export_stage(project, out / "final.mp4", config)
        artifacts = build_artifacts(out)
        emit(phase="done", progress=100, message="完成", artifacts=artifacts)
        return 0
    except Exception as error:  # noqa: BLE001
        emit(phase="failed", progress=100, message=f"{error}")
        traceback.print_exc()
        return 1


if __name__ == "__main__":
    sys.exit(main())
