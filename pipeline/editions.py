"""双版成片与别名分佣渲染模块（DUAN-20）。

职责：
1. 区分普通版（standard，保留原项目行为）、星图版（starmap）与别名分佣版（alias），支持单版或同一素材同时导出两版（both），产物分目录保存互不覆盖：
   - standard: output/final.mp4 + output/publish.json（原行为不变）
   - starmap:  output/editions/starmap/{final.mp4, subtitles.ass, publish.json, cover.jpg, meta.json}
   - alias:    output/editions/alias/{final.mp4, subtitles.ass, publish.json, cover.jpg, meta.json}
2. 严格区分内部剧名与对外别名：
   - 星图版沿用任务规定《剧名》（无集数）与官方挂载，不加别名贴字、分佣标题或自动评论；
   - 分佣版绑定任务及获准入库别名，顶部居中显示《别名名称》（无集数），左侧可视安全区大字显示「免费看全集【已完结】」（仅在全集免费与已完结均有依据且平台/任务允许时使用，否则自动去掉未经证实的说法并提示）；
   - 别名缺失、失效、与任务不符或误填真实剧名时直接阻止，绝不回退到真实剧名；
   - 分佣版贴字、发布标题、描述、话题与评论模板严禁包含真实剧名，并保留商业/AI/版权声明。
3. 为每版成片计算确定性 configHash；变更别名或版本设置后自动标记旧成片失效，禁止继续使用旧成片。
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import time
from pathlib import Path
from typing import Any

ALLOWED_EDITION_MODES = ("standard", "starmap", "alias", "both")
ALLOWED_ALIAS_STATUSES = ("approved", "missing", "expired", "mismatch")

_EPISODE_SUFFIXES = (
    re.compile(r"[\s\-_·—–]*(?:[（(\[【]\s*)?第?\s*\d{1,4}\s*(?:[-–—~至到]\s*\d{1,4}\s*)?[集话期回部季](?:\s*[）)\]】])?\s*$"),
    re.compile(r"[\s\-_·—–]*[（(\[【]\s*\d{1,4}\s*[-–—~至到]\s*\d{1,4}\s*[）)\]】]\s*$"),
    re.compile(r"(?:EP|Ep|ep|E)\s*\d{1,4}(?:\s*[-–—~]\s*\d{1,4})?\s*$"),
    re.compile(r"[\s\-_·—–]+\d{1,10}(?:\s*[-–—~至到]\s*\d{1,10})*(?:\s*[\-_·—–]\s*\d{1,10})*\s*$"),
)

# 标题内禁止硬加的搜索指令（搜索引导只允许放在核准的评论中）
TITLE_SEARCH_CMD_RE = re.compile(
    r"(?:打开红果.{0,6}搜|去红果.{0,4}搜|红果.{0,4}搜索|搜索【|搜【|评论区置顶看|看置顶评论|口令码)",
    re.IGNORECASE,
)


def strip_episode_suffix(raw: str) -> str:
    """剥离《》与尾部集数后缀，确保顶部片名/别名均不含集数。"""
    s = str(raw or "").replace("《", "").replace("》", "").strip()
    if not s:
        return ""
    s = re.sub(r"-[0-9a-z]{6,10}$", "", s).strip()
    while True:
        before = s
        for pattern in _EPISODE_SUFFIXES:
            s = pattern.sub("", s).strip()
        s = s.strip(" -_·—–~")
        if s == before:
            break
    return s


def wrap_book_title(raw: str) -> str:
    cleaned = strip_episode_suffix(raw)
    return f"《{cleaned}》" if cleaned else ""


def normalize_edition_settings(config: dict[str, Any] | None, fallback_drama_title: str = "") -> dict[str, Any]:
    """规范化双版与别名分佣配置（兼容历史项目：缺省为 standard 原行为）。"""
    cfg = config if isinstance(config, dict) else {}
    raw_mode = str(cfg.get("editionMode") or "standard").strip().lower()
    edition_mode = raw_mode if raw_mode in ALLOWED_EDITION_MODES else "standard"

    raw_internal = (
        str(cfg.get("internalDramaTitle") or "").strip()
        or str((cfg.get("starmapConfig") or {}).get("dramaTitle") or "").strip()
        or str(cfg.get("dramaTitle") or "").strip()
        or str(fallback_drama_title or "").strip()
        or str(cfg.get("title") or "").strip()
    )
    internal_drama_title = strip_episode_suffix(raw_internal)

    raw_sm = cfg.get("starmapConfig") if isinstance(cfg.get("starmapConfig"), dict) else {}
    sm_drama = strip_episode_suffix(str(raw_sm.get("dramaTitle") or "").strip()) or internal_drama_title
    starmap_cfg = {
        "dramaTitle": sm_drama,
        "taskName": str(raw_sm.get("taskName") or cfg.get("starmapTaskName") or "").strip()[:80],
        "commercialDeclaration": str(
            raw_sm.get("commercialDeclaration") or "本视频含星图官方短剧推广内容，部分内容由 AI 辅助生成"
        ).strip()[:160],
        "copyrightNotice": str(raw_sm.get("copyrightNotice") or "使用巨量星图官方授权短剧素材制作").strip()[:160],
    }

    raw_al = cfg.get("aliasConfig") if isinstance(cfg.get("aliasConfig"), dict) else {}
    alias_name = strip_episode_suffix(str(raw_al.get("aliasName") or "").strip())[:40]
    raw_status = str(raw_al.get("aliasStatus") or ("approved" if alias_name else "missing")).strip().lower()
    alias_status = raw_status if raw_status in ALLOWED_ALIAS_STATUSES else "missing"

    allowed_platforms = raw_al.get("allowedPlatforms")
    if isinstance(allowed_platforms, list):
        allowed_platforms = [str(p).strip().lower() for p in allowed_platforms if str(p).strip()]
    else:
        allowed_platforms = ["douyin"]

    alias_cfg = {
        "taskId": str(raw_al.get("taskId") or "").strip()[:60],
        "taskName": str(raw_al.get("taskName") or "").strip()[:80],
        "aliasName": alias_name,
        "aliasStatus": alias_status,
        "taskAuthorized": bool(raw_al.get("taskAuthorized", False)),
        "allowedPlatforms": allowed_platforms or ["douyin"],
        "allEpisodesFreeVerified": bool(raw_al.get("allEpisodesFreeVerified", False)),
        "freeEvidence": str(raw_al.get("freeEvidence") or "").strip()[:160],
        "completedVerified": bool(raw_al.get("completedVerified", False)),
        "completedEvidence": str(raw_al.get("completedEvidence") or "").strip()[:160],
        "platformAllowsStatusBadge": bool(raw_al.get("platformAllowsStatusBadge", True)),
        "promoTitle": str(raw_al.get("promoTitle") or "").strip()[:55],
        "commentTemplate": str(raw_al.get("commentTemplate") or "").strip()[:220],
        "commercialDeclaration": str(
            raw_al.get("commercialDeclaration") or "商业推广 · 内容由 AI 辅助生成（请按平台要求勾选商业/AI声明）"
        ).strip()[:160],
        "copyrightNotice": str(
            raw_al.get("copyrightNotice") or "使用番茄达人中心授权素材制作，版权归原著作权方所有"
        ).strip()[:160],
    }

    return {
        "editionMode": edition_mode,
        "internalDramaTitle": internal_drama_title,
        "starmapConfig": starmap_cfg,
        "aliasConfig": alias_cfg,
    }


def resolve_left_promo_badge(alias_cfg: dict[str, Any]) -> dict[str, Any]:
    """按免费/完结事实依据与平台许可决定左侧贴字，未核实时自动移除未经证实的说法并给出提示。"""
    free_checked = bool(alias_cfg.get("allEpisodesFreeVerified"))
    free_ev = str(alias_cfg.get("freeEvidence") or "").strip()
    free_ok = free_checked and bool(free_ev)

    completed_checked = bool(alias_cfg.get("completedVerified"))
    completed_ev = str(alias_cfg.get("completedEvidence") or "").strip()
    completed_ok = completed_checked and bool(completed_ev)

    platform_ok = bool(alias_cfg.get("platformAllowsStatusBadge", True))

    warnings: list[str] = []
    if not platform_ok:
        warnings.append("当前平台或任务不允许画面状态贴字，已自动移除左侧「免费看全集【已完结】」贴字。")
        return {
            "text": "",
            "freeVerified": free_ok,
            "completedVerified": completed_ok,
            "platformAllowed": False,
            "warnings": warnings,
        }

    parts: list[str] = []
    if free_ok:
        parts.append("免费看全集")
    else:
        if free_checked and not free_ev:
            warnings.append("已勾选「全集免费」但未填写核实依据，已去掉「免费看全集」避免未经证实的宣传。")
        else:
            warnings.append("「全集免费」未核实，已去掉「免费看全集」表述。")

    if completed_ok:
        parts.append("【已完结】")
    else:
        if completed_checked and not completed_ev:
            warnings.append("已勾选「已完结」但未填写核实依据，已去掉「【已完结】」避免未经证实的宣传。")
        else:
            warnings.append("「已完结」未核实，已去掉「【已完结】」表述。")

    return {
        "text": "".join(parts),
        "freeVerified": free_ok,
        "completedVerified": completed_ok,
        "platformAllowed": True,
        "warnings": warnings,
    }


def detect_real_title_leak(texts: list[str] | str, internal_drama_title: str) -> list[str]:
    """检测文本中是否泄露内部真实剧名（不含已合法获批的短词碰撞防护）。"""
    real_clean = strip_episode_suffix(internal_drama_title)
    if not real_clean or len(real_clean) < 2:
        return []
    items = texts if isinstance(texts, list) else [texts]
    hits: list[str] = []
    for raw in items:
        s = str(raw or "")
        if real_clean in s:
            hits.append(real_clean)
            break
    return hits


def validate_alias_edition(settings: dict[str, Any]) -> dict[str, Any]:
    """校验别名分佣版是否允许生成：缺别名、失效、与任务不符或误用真剧名一律阻断，绝不回退真剧名。"""
    alias_cfg = settings["aliasConfig"]
    internal_title = settings["internalDramaTitle"]
    alias_name = alias_cfg["aliasName"]
    status = alias_cfg["aliasStatus"]

    blockers: list[dict[str, str]] = []
    warnings: list[str] = []

    if not alias_name or status == "missing":
        blockers.append({
            "code": "alias_missing",
            "message": "别名缺失：请填写任务核准入库的专属别名（阻止生成分佣版，绝不自动回退到真实剧名）。",
        })
    elif status == "expired":
        blockers.append({
            "code": "alias_expired",
            "message": f"别名「{alias_name}」已失效或任务已下架，阻止生成分佣版，请重新核验有效别名。",
        })
    elif status == "mismatch":
        blockers.append({
            "code": "alias_task_mismatch",
            "message": f"别名「{alias_name}」与当前绑定任务不符，阻止错用，请核对番茄达人中心申词记录。",
        })
    elif status != "approved":
        blockers.append({
            "code": "alias_unapproved",
            "message": f"别名状态「{status}」未获准使用，阻止生成分佣版。",
        })

    if alias_name and internal_title and alias_name.lower() == internal_title.lower():
        blockers.append({
            "code": "alias_equals_real_title",
            "message": f"对外别名不得直接使用内部真实剧名「{internal_title}」，请填写获准的区分别名。",
        })

    if not alias_cfg.get("taskId") and not alias_cfg.get("taskName"):
        blockers.append({
            "code": "alias_task_unbound",
            "message": "分佣版必须绑定对应的推广任务（请填写任务编号或任务名称）。",
        })

    if not alias_cfg.get("taskAuthorized"):
        warnings.append("尚未勾选「已确认任务授权有效」，发布前将拦截直到确认授权。")

    badge = resolve_left_promo_badge(alias_cfg)
    warnings.extend(badge["warnings"])

    if alias_cfg.get("promoTitle"):
        if TITLE_SEARCH_CMD_RE.search(alias_cfg["promoTitle"]):
            blockers.append({
                "code": "title_contains_search_cmd",
                "message": "分佣标题禁止硬加搜索指令（如「打开红果搜索」），请改为追剧感受文案，将搜索引导放在评论区。",
            })
        if internal_title and detect_real_title_leak(alias_cfg["promoTitle"], internal_title):
            blockers.append({
                "code": "real_title_leak_in_title",
                "message": f"分佣标题包含内部真实剧名「{internal_title}」，请移除真实剧名。",
            })

    if alias_cfg.get("commentTemplate") and internal_title:
        if detect_real_title_leak(alias_cfg["commentTemplate"], internal_title):
            blockers.append({
                "code": "real_title_leak_in_comment",
                "message": f"号主评论模板包含内部真实剧名「{internal_title}」，分佣评论严禁出现真实剧名。",
            })

    return {
        "ok": len(blockers) == 0,
        "blockers": blockers,
        "warnings": warnings,
        "badge": badge,
    }


def compute_edition_config_hash(settings: dict[str, Any], edition_key: str) -> str:
    """计算指定版本的配置哈希，用于检测别名/条件/剧名变更并使旧成片自动失效。"""
    if edition_key == "starmap":
        # 仅对真正写入成片画面的字段（顶部《剧名》）做失效哈希；
        # taskName（星图挂载关键词）/ 商业声明 / 版权说明仅用于发布元数据，修改不应使已生成的成片失效或迫使重渲。
        payload = {
            "edition": "starmap",
            "dramaTitle": settings["starmapConfig"]["dramaTitle"],
        }
    elif edition_key == "alias":
        al = settings["aliasConfig"]
        badge = resolve_left_promo_badge(al)
        payload = {
            "edition": "alias",
            "internalDramaTitle": settings["internalDramaTitle"],
            "taskId": al["taskId"],
            "taskName": al["taskName"],
            "aliasName": al["aliasName"],
            "aliasStatus": al["aliasStatus"],
            "taskAuthorized": al["taskAuthorized"],
            "badgeText": badge["text"],
            "freeVerified": badge["freeVerified"],
            "completedVerified": badge["completedVerified"],
            "platformAllowed": badge["platformAllowed"],
            "promoTitle": al["promoTitle"],
            "commentTemplate": al["commentTemplate"],
            "commercialDeclaration": al["commercialDeclaration"],
            "copyrightNotice": al["copyrightNotice"],
        }
    else:
        payload = {
            "edition": "standard",
            "dramaTitle": settings["internalDramaTitle"],
        }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def build_default_alias_title(alias_cfg: dict[str, Any], badge: dict[str, Any]) -> str:
    """生成可编辑的追剧感受标题模板（不含搜索指令、不含真实剧名；#红果短剧 话题由发布页「标题引流」开关控制）。"""
    if alias_cfg.get("promoTitle"):
        return alias_cfg["promoTitle"]
    free_ok = badge["freeVerified"]
    completed_ok = badge["completedVerified"]
    if free_ok and completed_ok:
        return "一口气追到大结局，这反转太过瘾了！"
    if completed_ok:
        return "一口气追到大结局，这反转太过瘾了！"
    if free_ok:
        return "免费追剧太上头，这反转太过瘾了！"
    return "一口气追到高能反转处，这剧情太过瘾了！"


def build_default_alias_comment(alias_cfg: dict[str, Any], badge: dict[str, Any]) -> str:
    """生成新版关键词主评论模板（推翻旧长句硬广，改为简洁别名关键词主评并置顶，具体引流由子回复承担）。"""
    alias_name = alias_cfg["aliasName"]
    custom = str(alias_cfg.get("commentTemplate") or "").strip()
    if custom:
        return custom.replace("【别名名称】", f"【{alias_name}】").replace("{别名名称}", alias_name)
    return f"{alias_name}🌹" if alias_name else ""


def sanitize_copy_without_real_title(text: str, internal_drama_title: str) -> str:
    """从分佣版描述/话题中彻底移除内部真实剧名。"""
    s = str(text or "")
    real_clean = strip_episode_suffix(internal_drama_title)
    if not real_clean or len(real_clean) < 2:
        return s
    s = s.replace(f"《{real_clean}》", "这部短剧")
    s = s.replace(f"#{real_clean}", "")
    s = s.replace(real_clean, "这部剧")
    return re.sub(r"\s{2,}", " ", s).strip()


def build_edition_publish(
    edition_key: str,
    base_publish: dict[str, Any],
    settings: dict[str, Any],
) -> dict[str, Any]:
    """为星图版、别名分佣版或普通版生成相互独立的发布文案，不相互覆盖。"""
    if edition_key == "starmap":
        sm = settings["starmapConfig"]
        book_title = wrap_book_title(sm["dramaTitle"])
        base_title = str(base_publish.get("title") or "").strip()
        if book_title and book_title not in base_title:
            title = f"{book_title}{base_title}"[:55]
        else:
            title = (base_title or book_title)[:55]
        description = str(base_publish.get("description") or "").strip()
        tags = [str(t).strip() for t in (base_publish.get("hashtags") or []) if str(t).strip()]
        if not tags:
            tags = ["#短剧", "#好剧推荐", "#短剧解说"]
        return {
            "edition": "starmap",
            "editionLabel": "星图版（官方挂载）",
            "dramaTitle": book_title,
            "taskName": sm["taskName"],
            "title": title,
            "description": description,
            "hashtags": tags,
            "text": f"{title}\n\n{description} {' '.join(tags)}".strip(),
            "titleChars": len(title),
            "descChars": len(description),
            "commercialDeclaration": sm["commercialDeclaration"],
            "copyrightNotice": sm["copyrightNotice"],
            "commentDraft": "",
            "allowAutoComment": False,
        }

    if edition_key == "alias":
        al = settings["aliasConfig"]
        internal_title = settings["internalDramaTitle"]
        badge = resolve_left_promo_badge(al)
        title = build_default_alias_title(al, badge)[:55]
        title = sanitize_copy_without_real_title(title, internal_title)
        raw_desc = sanitize_copy_without_real_title(str(base_publish.get("description") or ""), internal_title)
        decl = al["commercialDeclaration"]
        desc_parts = [p for p in (raw_desc, decl) if p]
        description = "\n".join(desc_parts)[:900]
        raw_tags = [str(t).strip() for t in (base_publish.get("hashtags") or []) if str(t).strip()]
        clean_tags: list[str] = []
        for t in raw_tags:
            if internal_title and internal_title in t:
                continue
            if t not in clean_tags:
                clean_tags.append(t)
        if not clean_tags:
            clean_tags = ["#短剧解说", "#反转剧情", "#好剧推荐"]
        comment_draft = sanitize_copy_without_real_title(
            build_default_alias_comment(al, badge),
            internal_title,
        )
        return {
            "edition": "alias",
            "editionLabel": "别名分佣版",
            "internalDramaTitle": internal_title,
            "aliasName": al["aliasName"],
            "aliasBookTitle": wrap_book_title(al["aliasName"]),
            "taskId": al["taskId"],
            "taskName": al["taskName"],
            "leftBadgeText": badge["text"],
            "badgeWarnings": badge["warnings"],
            "title": title,
            "description": description,
            "hashtags": clean_tags,
            "text": f"{title}\n\n{description} {' '.join(clean_tags)}".strip(),
            "titleChars": len(title),
            "descChars": len(description),
            "commercialDeclaration": decl,
            "copyrightNotice": al["copyrightNotice"],
            "commentDraft": comment_draft,
            "allowAutoComment": True,
        }

    return dict(base_publish)


def build_left_badge_ass_style_and_event(
    badge_text: str,
    width: int,
    height: int,
    font: str,
    total_duration: float,
) -> tuple[str, str]:
    """生成左侧贴边醒目大字的 ASS Style 与 Dialogue 事件。

    安全区约束（9:16 竖屏 1080x1920 及 16:9 横屏兼容）：
    - 顶部 0%..12% 留给系统状态栏 + 顶部居中《别名名称》
    - 底部 64%..100% 留给解说字幕、原片字幕打码区及平台标题/音频栏
    - 右侧 80%..100% 留给平台点赞/评论/收藏/转发控件列
    - 左侧贴边安全区：x ≈ 4.6% 处竖排大字，垂直居中在 y ≈ 37%（覆盖约 19%..55%），
      既醒目贴边又完全避开字幕、顶部标题与四平台 UI 控件。
    """
    clean = str(badge_text or "").strip()
    if not clean or total_duration <= 0:
        return "", ""

    portrait = height >= width
    chars = list(clean)
    char_count = max(1, len(chars))

    if portrait:
        safe_x = max(28, int(round(width * 0.046)))
        center_y = int(round(height * 0.37))
        max_band_h = height * 0.36
        base_fs = max(34, int(round(width * 0.056)))
        fs = max(28, min(base_fs, int(max_band_h / (char_count * 1.06))))
    else:
        safe_x = max(28, int(round(width * 0.032)))
        center_y = int(round(height * 0.42))
        max_band_h = height * 0.44
        base_fs = max(30, int(round(height * 0.052)))
        fs = max(24, min(base_fs, int(max_band_h / (char_count * 1.08))))

    outline = max(4, int(round(fs * 0.11)))
    # 主色高亮白、粗黑红描边+半透阴影，视觉醒目；【已完结】段加金黄高亮
    style_line = (
        f"Style: LeftPromoBadge,{font},{fs},&H00FFFFFF,&H000000FF,&H001212CC,&H88000000,"
        f"-1,0,0,0,100,100,0,0,1,{outline},3,4,{safe_x},{safe_x},24,1\n"
    )

    styled_chars: list[str] = []
    in_bracket = False
    for ch in chars:
        if ch == "【":
            in_bracket = True
            styled_chars.append(r"{\c&H005ED7FF&\3c&H00000000&}︻")
        elif ch == "】":
            styled_chars.append(r"{\c&H005ED7FF&\3c&H00000000&}︼{\r}")
            in_bracket = False
        elif in_bracket:
            styled_chars.append(r"{\c&H005ED7FF&\3c&H00000000&}" + ch)
        else:
            styled_chars.append(ch)
    vertical_text = r"\N".join(styled_chars)

    hours = int(total_duration // 3600)
    minutes = int((total_duration % 3600) // 60)
    secs = total_duration % 60
    end_stamp = f"{hours}:{minutes:02d}:{secs:05.2f}"

    event_line = (
        f"Dialogue: 3,0:00:00.00,{end_stamp},LeftPromoBadge,,0,0,0,,"
        f"{{\\an4\\pos({safe_x},{center_y})}}{vertical_text}"
    )
    return style_line, event_line


def apply_task_requirements_to_publish(publish: dict[str, Any], requirements: Any) -> dict[str, Any]:
    """把星图任务发布要求（话题标签 / @提及用户）合并进发布文案（只用于星图路线）。"""
    out = dict(publish or {})
    req = requirements if isinstance(requirements, dict) else {}
    topics: list[str] = []
    for raw in (req.get("topics") or []):
        topic = str(raw or "").strip().lstrip("#＃").strip()
        if topic and topic not in topics:
            topics.append(topic)
    mentions: list[str] = []
    for raw in (req.get("mentions") or []):
        mention = str(raw or "").strip().lstrip("@＠").strip()
        if mention and mention not in mentions:
            mentions.append(mention)
    if not topics and not mentions:
        return out

    raw_tags = [str(t).strip() for t in (out.get("hashtags") or []) if str(t).strip()]
    merged_tags: list[str] = []
    seen: set[str] = set()
    # 任务要求话题始终排在最前（即使默认话题里已经出现同名词，也要提到前面）
    for tag in [f"#{topic}" for topic in topics] + raw_tags:
        clean = str(tag or "").strip().lstrip("#＃").strip()
        key = clean.lower()
        if not clean or key in seen:
            continue
        seen.add(key)
        merged_tags.append(f"#{clean}")
    if merged_tags:
        out["hashtags"] = merged_tags

    description = str(out.get("description") or "").strip()
    missing_mentions = [m for m in mentions if f"@{m}" not in description]
    if missing_mentions:
        suffix = " ".join(f"@{m}" for m in missing_mentions)
        base = description[:max(0, 900 - len(suffix) - 1)].strip()
        description = f"{base} {suffix}".strip()
        out["description"] = description
        out["descChars"] = len(description)
    if mentions:
        out["mentions"] = mentions

    title = str(out.get("title") or "")
    if "text" in out or title or description or merged_tags:
        out["text"] = f"{title}\n\n{description} {' '.join(merged_tags)}".strip()
    out["titleChars"] = len(title)
    return out


def write_edition_meta(
    edition_dir: Path,
    *,
    edition_key: str,
    settings: dict[str, Any],
    top_title: str,
    left_badge_text: str,
    badge_warnings: list[str],
    publish_meta: dict[str, Any],
    width: int,
    height: int,
    duration: float,
) -> dict[str, Any]:
    """写入分版 meta.json 并更新项目级 output/editions/manifest.json。"""
    edition_dir.mkdir(parents=True, exist_ok=True)
    config_hash = compute_edition_config_hash(settings, edition_key)
    final_path = edition_dir / "final.mp4"
    size_bytes = final_path.stat().st_size if final_path.is_file() else 0
    meta = {
        "edition": edition_key,
        "editionLabel": "星图版" if edition_key == "starmap" else ("别名分佣版" if edition_key == "alias" else "普通版"),
        "configHash": config_hash,
        "hashVersion": 2,
        "topTitle": top_title,
        "leftBadgeText": left_badge_text,
        "badgeWarnings": list(badge_warnings or []),
        "internalDramaTitle": settings["internalDramaTitle"],
        "aliasName": settings["aliasConfig"]["aliasName"] if edition_key == "alias" else "",
        "aliasStatus": settings["aliasConfig"]["aliasStatus"] if edition_key == "alias" else "",
        "taskId": settings["aliasConfig"]["taskId"] if edition_key == "alias" else "",
        "taskName": (
            settings["aliasConfig"]["taskName"] if edition_key == "alias" else settings["starmapConfig"]["taskName"]
        ),
        "width": int(width),
        "height": int(height),
        "duration": round(float(duration), 3),
        "sizeBytes": int(size_bytes),
        "videoRelativePath": f"output/editions/{edition_key}/final.mp4",
        "assRelativePath": f"output/editions/{edition_key}/subtitles.ass",
        "publishRelativePath": f"output/editions/{edition_key}/publish.json",
        "coverRelativePath": (
            f"output/editions/{edition_key}/cover_3x4.jpg"
            if (edition_dir / "cover_3x4.jpg").is_file()
            else (f"output/editions/{edition_key}/cover.jpg" if (edition_dir / "cover.jpg").is_file() else "")
        ),
        "renderedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "publishTitle": publish_meta.get("title", ""),
        "commentDraft": publish_meta.get("commentDraft", ""),
    }
    (edition_dir / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    (edition_dir / "publish.json").write_text(json.dumps(publish_meta, ensure_ascii=False, indent=2), encoding="utf-8")

    # 更新 manifest.json（绝不删除另一个已导出版本，互不覆盖）
    manifest_path = edition_dir.parent / "manifest.json"
    manifest: dict[str, Any] = {"version": 1, "editions": {}}
    if manifest_path.is_file():
        try:
            loaded = json.loads(manifest_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict) and isinstance(loaded.get("editions"), dict):
                manifest = loaded
        except Exception:  # noqa: BLE001
            pass
    manifest["updatedAt"] = meta["renderedAt"]
    manifest["editions"][edition_key] = meta
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return meta


def _apply_cover_layout_for_standalone(
    runner_mod: Any, style: dict[str, Any], out: Path, width: int, height: int
) -> None:
    """独立导出分版时复用主成片的原字幕定位；没有缓存则按 EDL 检测，避免位置掉回默认 mask 中心。"""
    if style.get("coverCenterY"):
        return
    cache_path = out / "cover_layout.json"
    if cache_path.is_file():
        try:
            cached = json.loads(cache_path.read_text(encoding="utf-8"))
            center = float(cached.get("coverCenterY") or 0.0)
            cover_h = float(cached.get("coverHeight") or 0.0)
            if center > 0:
                style["coverCenterY"] = center
                if cover_h > 0:
                    style["coverHeight"] = cover_h
                style["maskCenterY"] = float(cached.get("maskCenterY") or center)
                scene_centers = cached.get("sceneCenters")
                if isinstance(scene_centers, dict) and scene_centers:
                    style["cueCenters"] = {str(k): float(v) for k, v in scene_centers.items() if v is not None}
                return
        except Exception:  # noqa: BLE001
            pass
    edl_path = out / "edl.json"
    if not edl_path.is_file():
        return
    try:
        raw = json.loads(edl_path.read_text(encoding="utf-8-sig"))
    except Exception:  # noqa: BLE001
        return
    edl = raw.get("edl") if isinstance(raw, dict) else raw
    if not isinstance(edl, list) or not edl:
        return
    try:
        rects = runner_mod.detect_subtitle_rects(edl, width, height)
    except Exception:  # noqa: BLE001
        return
    detected = [rect for rect in rects if rect]
    narration_total = sum(1 for item in edl if isinstance(item, dict) and item.get("kind") == "narration")
    need = max(2, int(narration_total * 0.3))
    if not detected or len(detected) < need:
        return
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

    center = centers[len(centers) // 2]
    cover_h = heights[len(heights) // 2]
    style["coverCenterY"] = center
    style["coverHeight"] = cover_h
    style["maskCenterY"] = center
    scene_centers: dict[str, float] = {}
    for index, item in enumerate(edl):
        if not isinstance(item, dict) or item.get("kind") != "narration" or index >= len(rects):
            continue
        rect = rects[index]
        scene_id = str(item.get("sceneId") or "")
        if not rect or not scene_id:
            continue
        try:
            scene_centers[scene_id] = float(
                rect["centerY"] if rect.get("centerY") is not None
                else (rect["y"] + rect["h"] / 2.0) / height
            )
        except Exception:  # noqa: BLE001
            continue
    if scene_centers:
        style["cueCenters"] = scene_centers
    try:
        payload = {
            "coverCenterY": center,
            "coverHeight": cover_h,
            "maskCenterY": center,
            "detected": len(detected),
            "narrationTotal": narration_total,
            "source": "standalone-detect",
        }
        if scene_centers:
            payload["sceneCenters"] = {str(k): round(float(v), 5) for k, v in scene_centers.items()}
        cache_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    except Exception:  # noqa: BLE001
        pass


def render_editions_standalone(
    runner_mod: Any,
    project_dir: Path,
    project: dict[str, Any],
    requested_editions: list[str] | None = None,
) -> dict[str, Any]:
    """基于项目已有剪辑素材/成片快速导出星图版、别名分佣版或双版，互不覆盖。"""
    out = project_dir / "output"
    work = project_dir / "work"
    out.mkdir(parents=True, exist_ok=True)
    work.mkdir(parents=True, exist_ok=True)

    config = project.get("config") or {}
    fallback_drama = runner_mod.resolve_drama_title(config, out, project.get("materials"))
    settings = normalize_edition_settings(config, fallback_drama_title=fallback_drama)

    if requested_editions:
        targets = [e for e in requested_editions if e in ("starmap", "alias")]
    else:
        mode = settings["editionMode"]
        if mode == "both":
            targets = ["starmap", "alias"]
        elif mode in ("starmap", "alias"):
            targets = [mode]
        else:
            targets = ["starmap"]

    if not targets:
        raise RuntimeError("未指定要导出的版本（starmap / alias）")

    # 预先验证别名分佣版（避免一半渲染后报错，且绝不回退真实剧名）
    alias_check = validate_alias_edition(settings) if "alias" in targets else None
    if alias_check and not alias_check["ok"]:
        raise RuntimeError("；".join(b["message"] for b in alias_check["blockers"]))

    # 确定基础无贴字画面与音轨来源（优先 work/video.mp4 + work/voice.*，其次无贴字底片/素材）
    base_video = work / "video.mp4"
    voice_path = None
    for cand in (work / "voice.m4a", work / "voice.wav", work / "voice.mp3"):
        if cand.is_file():
            voice_path = cand
            break

    clean_source_video: Path | None = None
    has_separate_voice = bool(base_video.is_file() and voice_path is not None)
    if not has_separate_voice:
        for cand in (
            work / "base_video.mp4",
            base_video,
            out / "base_clean.mp4",
        ):
            if cand.is_file():
                clean_source_video = cand
                break
        if clean_source_video is None:
            # 兜底：若项目含首条原片素材，直接用首条素材生成预览/测试分版；否则用 output/final.mp4
            mats = project.get("materials") or []
            for m in mats:
                p = Path(str((m or {}).get("path") or "")) if isinstance(m, dict) else Path(str(m or ""))
                if p.is_file():
                    clean_source_video = p
                    break
        if clean_source_video is None and (out / "final.mp4").is_file():
            clean_source_video = out / "final.mp4"
            if "starmap" in targets and (work / "final_main.mp4").is_file():
                clean_source_video = work / "final_main.mp4"
        if clean_source_video is None:
            raise RuntimeError("未找到可用的画面底片（work/video.mp4 或素材视频），请先添加素材或完成一次成片生成")

    # 读取现有字幕 cues 与 publish.json
    cues: list[dict[str, Any]] = []
    cues_file = out / "cues.json"
    if cues_file.is_file():
        try:
            raw_cues = json.loads(cues_file.read_text(encoding="utf-8"))
            cues = raw_cues.get("cues") if isinstance(raw_cues, dict) else raw_cues
            if not isinstance(cues, list):
                cues = []
        except Exception:  # noqa: BLE001
            cues = []

    base_publish: dict[str, Any] = {
        "title": str(project.get("name") or ""),
        "description": "",
        "hashtags": ["#短剧解说", "#好剧推荐"],
    }
    if (out / "publish.json").is_file():
        try:
            base_publish = json.loads((out / "publish.json").read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            pass

    probe_target = base_video if has_separate_voice else clean_source_video
    info = runner_mod.probe(str(probe_target))
    width = int(info.get("width") or 1080)
    height = int(info.get("height") or 1920)
    duration = float(info.get("duration") or 5.0)
    style = dict(config.get("subtitle") or {})
    _apply_cover_layout_for_standalone(runner_mod, style, out, width, height)
    burn = runner_mod.resolve_burn(config)

    rendered: dict[str, Any] = {}
    for edition_key in targets:
        edition_dir = out / "editions" / edition_key
        edition_dir.mkdir(parents=True, exist_ok=True)
        if edition_key == "starmap":
            top_title = wrap_book_title(settings["starmapConfig"]["dramaTitle"])
            left_badge = ""
            badge_warnings: list[str] = []
        else:
            top_title = wrap_book_title(settings["aliasConfig"]["aliasName"])
            badge_info = resolve_left_promo_badge(settings["aliasConfig"])
            left_badge = badge_info["text"]
            badge_warnings = badge_info["warnings"]

        ass_path = edition_dir / "subtitles.ass"
        runner_mod.build_ass(
            cues,
            edition_dir,
            width=width,
            height=height,
            style=style,
            drama_title=top_title,
            total_duration=duration,
            left_badge_text=left_badge,
            cue_center_map=style.get("cueCenters") or None,
        )

        dest = edition_dir / "final.mp4"
        tail = runner_mod.starmap_outro() if edition_key == "starmap" else None
        final_path = edition_dir / "body.mp4" if tail else dest
        if has_separate_voice and voice_path is not None:
            bgm_cand = work / "bgm.m4a"
            bgm = runner_mod.synth_bgm(config, work, duration) if config.get("bgm") or config.get("bgmMode") else (bgm_cand if bgm_cand.is_file() else None)
            # 与主成片保持同一套混音口径：有 EDL 时先重建纯旁白轨，再按 EDL 混原声轨、片头跳过 BGM 与目标响度
            edl_rows: list[dict[str, Any]] = []
            edl_file = out / "edl.json"
            if edl_file.is_file():
                try:
                    raw_edl = json.loads(edl_file.read_text(encoding="utf-8"))
                    if isinstance(raw_edl, dict):
                        raw_edl = raw_edl.get("edl") or []
                    if isinstance(raw_edl, list):
                        edl_rows = [row for row in raw_edl if isinstance(row, dict)]
                except Exception:  # noqa: BLE001
                    edl_rows = []
            mix_voice = voice_path
            if edl_rows:
                try:
                    mix_voice = runner_mod.build_voice_track(edl_rows, cues, {}, work)
                except Exception:  # noqa: BLE001
                    mix_voice = voice_path
            mix_config = runner_mod.build_mix_config(project, config, mix_voice, edl_rows or None, bgm)
            hook_seconds = 0.0
            if edl_rows and (edl_rows[0].get("isTeaser") or edl_rows[0].get("kind") == "hook"):
                hook_seconds = float(edl_rows[0].get("duration") or 0.0)
            has_original = bool(mix_config.get("_hasOriginal"))
            narration_windows = runner_mod.compute_narration_windows(edl_rows, cues) if edl_rows else []
            runner_mod.mix_final(
                base_video,
                mix_voice,
                ass_path,
                final_path,
                mix_config,
                duration,
                burn=True if (burn or top_title or left_badge) else False,
                bgm=bgm,
                hook_seconds=hook_seconds,
                has_original=has_original,
                narration_windows=narration_windows,
                work_dir=work,
            )
        else:
            # 直接在无贴字底片上烧录该版本的 ASS（不覆盖任何其他版本文件）
            v_filter = runner_mod.ass_filter(ass_path)
            cmd = [
                runner_mod.FFMPEG,
                "-y",
                "-i",
                str(clean_source_video),
                "-vf",
                v_filter,
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-crf",
                "20",
                "-c:a",
                "aac",
                "-b:a",
                "160k",
                "-movflags",
                "+faststart",
                str(final_path),
            ]
            runner_mod.run(cmd, timeout=1800)

        if tail:
            try:
                gap = float(config.get("outroGapSeconds", 0.4))
            except (TypeError, ValueError):
                gap = 0.4
            runner_mod.append_outro(final_path, tail, dest, width, height,
                                    int(config.get("fps") or 25), gap=gap)
            final_path.unlink(missing_ok=True)
            final_path = dest

        # 与主成片一致的响度收口（-14 LUFS / -1 dBTP），避免平台二次压缩后 BGM 压过解说
        if bool(config.get("normalizeLoudness", True)):
            try:
                runner_mod.normalize_final_loudness(final_path)
            except Exception:  # noqa: BLE001
                pass

        # 抽封面帧（与星图海报隔离：别名版使用本版成片抽帧避免带真实剧名海报）
        try:
            runner_mod.run(
                [
                    runner_mod.FFMPEG,
                    "-y",
                    "-ss",
                    f"{min(0.5, max(0.0, duration * 0.2)):.2f}",
                    "-i",
                    str(final_path),
                    "-frames:v",
                    "1",
                    "-q:v",
                    "3",
                    str(edition_dir / "cover.jpg"),
                ],
                timeout=120,
            )
        except Exception:  # noqa: BLE001
            pass

        if edition_key == "starmap":
            for cov_name in ("cover_3x4.jpg", "cover.jpg"):
                if (out / cov_name).is_file() and str(config.get("coverPoster") or "").strip():
                    try:
                        shutil.copy2(out / cov_name, edition_dir / cov_name)
                    except Exception:  # noqa: BLE001
                        pass

        pub_base = (
            apply_task_requirements_to_publish(base_publish, config.get("taskRequirements"))
            if edition_key == "starmap" else base_publish
        )
        pub_meta = build_edition_publish(edition_key, pub_base, settings)
        real_info = runner_mod.probe(str(final_path))
        meta = write_edition_meta(
            edition_dir,
            edition_key=edition_key,
            settings=settings,
            top_title=top_title,
            left_badge_text=left_badge,
            badge_warnings=badge_warnings,
            publish_meta=pub_meta,
            width=int(real_info.get("width") or width),
            height=int(real_info.get("height") or height),
            duration=float(real_info.get("duration") or duration),
        )
        rendered[edition_key] = {"meta": meta, "publish": pub_meta}

    return {"ok": True, "settings": settings, "rendered": rendered}
