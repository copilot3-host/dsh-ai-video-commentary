#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""巨量星图 · 任务大厅（投稿任务）读取 / 达人扫码登录（浏览器自动化）。

路径：https://www.xingtu.cn/sup/creator/market -> 投稿任务
固定筛选：行业=传媒资讯/短剧(1922/192213)、剩余预算=不限制(-1)
可选：开始时间（近 N 天）、排序（默认/截止升降序/开始升降序）、任务名称/ID 搜索、分页。

用法：
  python starmap_market.py --action list        --profile-dir <dir> --days 30 --order-by algorithm --page 1 --limit 20 --json-events
  python starmap_market.py --action my-tasks    --profile-dir <dir> --status-filter in_progress --limit 60 --json-events
  python starmap_market.py --action task-detail --profile-dir <dir> --task-id <id> --json-events
  python starmap_market.py --action login       --profile-dir <dir> --timeout 240 --json-events

结果行：@@STARMAP_RESULT@@ {json}
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
import urllib.parse
from datetime import datetime, timedelta, timezone
from pathlib import Path

from playwright.sync_api import sync_playwright

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
from publish_video import kill_stale_profile, launch_context  # noqa: E402

XINGTU_ORIGIN = "https://www.xingtu.cn"
CREATOR_ORIGIN = "https://creator.douyin.com"
CREATOR_TASKS_URL = "https://creator.douyin.com/creator-micro/revenue/tasks?from=revenue_center"
CREATOR_DETAIL_URL = "https://creator.douyin.com/creator-micro/revenue/redirect/order/submission/detail/{task_id}?from=my_tasks"
CREATOR_MINE_API = "/aweme/v1/creator/mission/mine/card/list/"
CREATOR_CHALLENGE_API = "/web/api/third_party/star/gw/api/challenge/author_get_challenge"
CHROME_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
MARKET_PATH = "/sup/creator/market"
DETAIL_PATH = "/sup/creator/submission/detail/{task_id}?source=market&front_source=pc_task_center"
MARKET_CHALLENGE_API = "/gw/api/challenge/author_get_challenge"
GENERIC_TOPIC_RE = re.compile(
    r"(对应的?剧(?:目|名)|剧目名称|短剧名称|剧名|作品名称|短剧名|作品名|优质素材|进行加热|提高曝光|曝光|话题要求|名称)"
)
SSO_LOGIN_URL = "https://sso.oceanengine.com/xingtu/login?role=2"
MARKET_API = "/gw/api/task/author_get_available_missions"
CST = timezone(timedelta(hours=8))

INDUSTRY_LV1 = 1922
INDUSTRY_LV2 = 192213
BUDGET_UNLIMITED = -1
# 星图投稿任务（VideoType）分类值（来自站点前端枚举：抖音投稿/图文挑战/头条图文投稿/微头条投稿/西瓜投稿/抖音直播投稿/抖音小程序）
SUBMISSION_TASK_CATEGORY_LIST = [6, 131, 16, 17, 22, 55, 135]
PAY_TYPE_LABELS = {
    1: "按有效播放量结算", 2: "按一口价结算", 4: "按转化付费", 5: "按视频等级结算",
    6: "按效果结算", 7: "礼品奖励", 8: "现金奖励", 9: "流量奖励", 10: "应援奖励",
    12: "自定义结算", 14: "按一口价+转化效果结算", 15: "按销售量结算", 16: "按投放分成结算", 17: "按混合分成结算",
    19: "按付费分佣结算", 24: "好物测评", 26: "按展示结算（oCPM）", 30: "按自然播放量结算",
    33: "按混合分成结算", 34: "按激活量和收入分成结算", 35: "按一口价+商品售卖佣金结算",
    36: "投放分成",
}
INDUSTRY_NAMES = {1922: "传媒资讯", 192213: "短剧"}
ORDER_BY_LABELS = {
    "algorithm": "默认排序",
    "-expiration_time_end": "按截止时间降序",
    "expiration_time_end": "按截止时间升序",
    "-task_publish_time": "按开始时间降序",
    "task_publish_time": "按开始时间升序",
}
ALLOWED_ORDER_BY = set(ORDER_BY_LABELS)


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def emit_result(payload: dict) -> None:
    print("@@STARMAP_RESULT@@ " + json.dumps(payload, ensure_ascii=False), flush=True)


def _to_int(value, default=0) -> int:
    try:
        if isinstance(value, bool):
            return default
        return int(float(value))
    except Exception:  # noqa: BLE001
        return default


def _to_float(value):
    try:
        if value is None or value == "":
            return None
        return float(value)
    except Exception:  # noqa: BLE001
        return None


def _to_sec(value) -> int:
    n = _to_int(value, 0)
    if n <= 0:
        return 0
    return int(n / 1000) if n > 10_000_000_000 else n


def _fmt_day(ts: int) -> str:
    if not ts:
        return ""
    try:
        return datetime.fromtimestamp(ts, tz=CST).strftime("%Y-%m-%d")
    except Exception:  # noqa: BLE001
        return ""


def time_window(days: int) -> tuple[int, int]:
    """返回「近 N 天」对应的 publish_time_start / publish_time_end（北京时间整日）。"""
    days = max(1, min(365, _to_int(days, 30) or 30))
    now = datetime.now(CST)
    start = (now - timedelta(days=days - 1)).replace(hour=0, minute=0, second=0, microsecond=0)
    end = now.replace(hour=23, minute=59, second=59, microsecond=0)
    return int(start.timestamp()), int(end.timestamp())


def _pick_ints(*values) -> list[int]:
    for value in values:
        if isinstance(value, (list, tuple)):
            nums = [_to_int(v, 0) for v in value if str(v).lstrip("-").isdigit()]
            nums = [n for n in nums if n > 0]
            if nums:
                return nums
        elif value is not None and str(value).lstrip("-").isdigit():
            n = _to_int(value, 0)
            if n > 0:
                return [n]
    return []


def _first_dict(*values) -> dict:
    for value in values:
        if isinstance(value, dict) and value:
            return value
    return {}


def normalize_demand(item: dict, base: str = XINGTU_ORIGIN) -> dict | None:
    """把星图任务大厅一条任务（新旧两种结构）整理成前端卡片可直接展示的字段。"""
    if not isinstance(item, dict):
        return None
    challenge = item.get("challenge") if isinstance(item.get("challenge"), dict) else {}
    demand = item.get("demand") if isinstance(item.get("demand"), dict) else {}
    tag_info = _first_dict(item.get("tag_info"), item.get("tagInfo"))
    product_info = _first_dict(item.get("product_info"), item.get("productInfo"))
    playlet = product_info.get("playlet_product_info") if isinstance(product_info.get("playlet_product_info"), dict) else {}
    submission = _first_dict(item.get("submission"))
    if not demand and challenge:
        for key in ("id", "task_category", "name", "demand_name", "product_name", "expiration_time",
                    "expiration_time_end", "component_type", "component_types", "budget", "cost_progress",
                    "pay_type", "commission_info", "platform_source", "first_industry_ids",
                    "first_industry_id", "second_industry_ids", "second_industry_id", "task_publish_time"):
            if challenge.get(key) not in (None, "", [], {}):
                demand[key] = challenge.get(key)

    task_id = str(challenge.get("id") or demand.get("id") or demand.get("task_id") or "").strip()
    if not task_id:
        return None
    title = str(
        demand.get("demand_name") or demand.get("name") or challenge.get("name")
        or demand.get("mission_name_for_demander") or ""
    ).strip()
    brand = str(challenge.get("brand_name") or tag_info.get("brand_name") or challenge.get("brand_name") or "").strip()
    if not brand and playlet:
        brand = "原生短剧"
    cover = str(
        challenge.get("demand_icon") or challenge.get("demand_logo") or tech_icon(tag_info)
        or item.get("demand_icon") or ""
    ).strip()
    brand_logo = str(challenge.get("brand_logo") or tag_info.get("brand_logo_icon") or "").strip()

    start_ts = _to_sec(challenge.get("expiration_time") or demand.get("expiration_time") or 0)
    end_ts = _to_sec(challenge.get("expiration_time_end") or demand.get("expiration_time_end") or 0)
    publish_ts = _to_sec(
        challenge.get("task_publish_time") or challenge.get("publish_time")
        or demand.get("task_publish_time") or demand.get("demand_create_time")
        or item.get("task_publish_time") or 0
    )

    first_ids = _pick_ints(
        challenge.get("first_industry_ids"), demand.get("first_industry_ids"),
        challenge.get("first_industry_id"), demand.get("first_industry_id"),
    )
    second_ids = _pick_ints(
        challenge.get("second_industry_ids"), demand.get("second_industry_ids"),
        challenge.get("second_industry_id"), demand.get("second_industry_id"),
    )
    industry_names = [INDUSTRY_NAMES[i] for i in first_ids + second_ids if i in INDUSTRY_NAMES]

    pay_type = _to_int(
        challenge.get("pay_type") or demand.get("pay_type") or tag_info.get("pay_type")
        or demand.get("universal_settlement_type") or 0, 0
    )
    commission_info = _first_dict(
        challenge.get("commission_info"), demand.get("commission_info"),
        submission.get("commission_info"), item.get("commission_info"),
    )
    pay_rate = _to_float(commission_info.get("pay_commission_rate"))
    ad_rate = _to_float(commission_info.get("ad_commission_rate"))
    commission_rate = _to_float(
        challenge.get("commission_rate_v2") or demand.get("commission_rate_v2")
        or challenge.get("commission_rate") or demand.get("commission_rate")
    )
    if commission_rate is not None and commission_rate > 100:
        commission_rate = commission_rate / 100.0

    cost_progress_raw = _to_float(_first_non_none(
        challenge.get("cost_progress"), demand.get("cost_progress"), submission.get("cost_progress")
    ))
    cost_progress = None
    if cost_progress_raw is not None:
        cost_progress = cost_progress_raw / 100.0 if cost_progress_raw > 100 else cost_progress_raw

    budget_raw = _to_float(_first_non_none(challenge.get("budget"), demand.get("budget"), submission.get("budget")))
    budget_yuan = round(budget_raw / 1000.0, 2) if budget_raw and budget_raw > 0 else None

    search_tags = challenge.get("search_tags") if isinstance(challenge.get("search_tags"), list) else []
    cooperated = any(_to_int(t, 0) == 4 for t in search_tags) or "合作过" in search_tags

    component_types = _pick_ints(
        demand.get("component_types"), [demand.get("component_type")] if demand.get("component_type") is not None else [],
        challenge.get("component_types"), [challenge.get("component_type")] if challenge.get("component_type") is not None else [],
    )
    platform_source = _to_int(demand.get("platform_source") or challenge.get("platform_source") or 1, 1)
    platform_name = {1: "抖音", 3: "头条", 4: "西瓜"}.get(platform_source, "抖音")

    description = str(
        demand.get("description") or demand.get("demand_desc") or challenge.get("description")
        or challenge.get("task_desc") or demand.get("product_intro") or product_info.get("product_intro") or ""
    ).strip()

    return {
        "taskId": task_id,
        "title": title or f"星图任务 {task_id}",
        "brand": brand,
        "brandLogo": brand_logo,
        "cover": cover,
        "industryIds": first_ids + second_ids,
        "industryName": " / ".join(dict.fromkeys(industry_names)) or "传媒资讯 / 短剧",
        "platform": "douyin" if platform_source == 1 else "other",
        "platformName": platform_name,
        "taskCategory": _to_int(demand.get("task_category") or challenge.get("task_category") or 0, 0),
        "startTime": start_ts,
        "endTime": end_ts,
        "startAt": _fmt_day(start_ts),
        "endAt": _fmt_day(end_ts),
        "publishTime": publish_ts,
        "publishAt": _fmt_day(publish_ts),
        "payType": pay_type,
        "settlementName": PAY_TYPE_LABELS.get(pay_type, f"结算方式 {pay_type}" if pay_type else ""),
        "payCommissionRate": pay_rate,
        "adCommissionRate": ad_rate,
        "commissionRate": commission_rate,
        "costProgress": cost_progress,
        "budget": budget_yuan,
        "cooperated": bool(cooperated),
        "componentTypes": component_types,
        "productName": str(demand.get("product_name") or challenge.get("product_name") or "").strip(),
        "description": description[:400],
        "requirements": extract_requirements(demand, challenge),
        "detailUrl": base.rstrip("/") + DETAIL_PATH.format(task_id=task_id),
        "source": "xingtu_market",
    }


def _clean_topic_name(raw) -> str:
    text = str(raw or "").strip().lstrip("#＃").strip()
    text = re.sub(r"^[「『【\[（(]+|[」』】\]）)]+$", "", text).strip()
    text = text.rstrip("，,。；;、！!？?")
    if not text or len(text) < 2 or len(text) > 24:
        return ""
    if GENERIC_TOPIC_RE.search(text):
        return ""
    return text


def _clean_mention_name(raw) -> str:
    text = str(raw or "").strip().lstrip("@＠").strip()
    text = re.sub(r"^(?:提及用户|关联用户)\s*[:：]?\s*", "", text).strip()
    text = text.rstrip("，,。；;、！!？?：:")
    if not text or len(text) < 2 or len(text) > 30:
        return ""
    if re.search(r"[\s#＃@＠<>\"'|/\\]", text):
        return ""
    return text


def extract_requirements(demand: dict | None, challenge: dict | None = None) -> dict:
    """从星图任务详情（demand.other.content_advice_v2 / challenge.mentioned_users）识别发布要求。

    返回：{topics: [话题(不含#)], mentions: [提及用户(不含@)], items: [{label, content, required}], summary}
    """
    demand = demand if isinstance(demand, dict) else {}
    challenge = challenge if isinstance(challenge, dict) else {}
    topics: list[str] = []
    mentions: list[str] = []
    items: list[dict] = []

    def add_topic(raw) -> None:
        name = _clean_topic_name(raw)
        if name and name not in topics:
            topics.append(name)

    def add_mention(raw) -> None:
        name = _clean_mention_name(raw)
        if name and name not in mentions:
            mentions.append(name)

    mentioned_users = challenge.get("mentioned_users") if isinstance(challenge.get("mentioned_users"), list) else []
    uid_to_name: dict[str, str] = {}
    for user in mentioned_users:
        if isinstance(user, dict):
            uid = str(user.get("uid") or user.get("user_id") or user.get("id") or "").strip()
            nickname = str(user.get("nickname") or user.get("name") or "").strip()
            if uid and nickname:
                uid_to_name[uid] = nickname

    other = demand.get("other")
    if other in (None, ""):
        other = challenge.get("other")
    other_obj = None
    if isinstance(other, str) and other.strip():
        try:
            other_obj = json.loads(other)
        except Exception:  # noqa: BLE001
            other_obj = None
    elif isinstance(other, dict):
        other_obj = other
    advice = None
    if isinstance(other_obj, dict):
        advice = other_obj.get("content_advice_v2")
        if not isinstance(advice, list) or not advice:
            advice = other_obj.get("content_advice")
    if not isinstance(advice, list):
        advice = []

    for entry in advice:
        if not isinstance(entry, dict):
            continue
        label = str(entry.get("label") or "").strip()
        required = bool(entry.get("required"))
        raw_content = entry.get("content")
        parsed = raw_content if isinstance(raw_content, (dict, list)) else None
        if isinstance(raw_content, str):
            stripped = raw_content.strip()
            if stripped.startswith("{") or stripped.startswith("["):
                try:
                    parsed = json.loads(stripped)
                except Exception:  # noqa: BLE001
                    parsed = None
        content_text = ""
        readable_parts: list[str] = []
        if isinstance(parsed, dict):
            # 结构化话题：{"topic_id": "...", "topic_name": "..."}
            if parsed.get("topic_name"):
                add_topic(parsed.get("topic_name"))
                readable_parts.append(f"关联话题 #{_clean_topic_name(parsed.get('topic_name')) or str(parsed.get('topic_name')).strip()}")
            # 结构化提及用户：{"author_id": "...", "author_name": "..."}
            mention_name = ""
            if parsed.get("author_name"):
                mention_name = str(parsed.get("author_name")).strip()
            elif parsed.get("author_id"):
                mention_name = uid_to_name.get(str(parsed.get("author_id")).strip(), "")
            if mention_name:
                add_mention(mention_name)
                readable_parts.append(f"提及用户 @{_clean_mention_name(mention_name) or mention_name}")
            # 结构化条目保留可读文本用于展示/继续提取
            if readable_parts:
                content_text = " ".join(readable_parts)
            elif isinstance(raw_content, str):
                content_text = raw_content
            else:
                content_text = json.dumps(raw_content, ensure_ascii=False)
        elif isinstance(raw_content, str):
            content_text = raw_content
        elif isinstance(raw_content, list):
            content_text = " ".join(str(x) for x in raw_content if isinstance(x, str))

        for match in re.finditer(r"[#＃]([^\s#＃@＠]+)", content_text):
            add_topic(match.group(1))
        for match in re.finditer(r"[@＠]([A-Za-z0-9_\u4e00-\u9fff·.-]{2,30})", content_text):
            add_mention(match.group(1))

        clean_content = re.sub(r"\s+", " ", str(content_text or "")).strip()
        if clean_content:
            items.append({
                "label": label or ("发布要求" if not required else "硬性要求"),
                "content": clean_content[:400],
                "required": required,
            })

    # 部分任务在挑战扩展里给出话题要求：star_micro_game_unite_extra_info.task_topic
    union_extra = challenge.get("star_micro_game_unite_extra_info") if isinstance(challenge.get("star_micro_game_unite_extra_info"), dict) else {}
    task_topic = union_extra.get("task_topic") if isinstance(union_extra.get("task_topic"), list) else []
    for raw_topic in task_topic:
        add_topic(raw_topic)
    if task_topic:
        topics_text = "、".join(f"#{_clean_topic_name(t)}" for t in task_topic if _clean_topic_name(t))
        if topics_text:
            items.append({"label": "话题要求", "content": f"关联话题：{topics_text}", "required": False})

    topics = topics[:10]
    mentions = mentions[:10]
    summary_parts: list[str] = []
    if topics:
        summary_parts.append("话题 " + " ".join(f"#{t}" for t in topics))
    if mentions:
        summary_parts.append("提及 " + " ".join(f"@{m}" for m in mentions))
    return {
        "topics": topics,
        "mentions": mentions,
        "items": items[:16],
        "summary": "；".join(summary_parts),
    }


def _clean_drama_name(raw) -> str:
    text = str(raw or "").strip().strip("《》\"'“”‘’ ")
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) < 2 or len(text) > 60:
        return ""
    return text


def _extract_drama_name(demand: dict, challenge: dict, component: dict, title: str) -> str:
    """从星图任务详情中抓取官方剧名（优先结构化短剧产品信息，其次付费内容锚点，最后《》兜底）。"""
    # 1) 官方短剧产品信息：playlet_product_info.content_name
    for container in (challenge, demand):
        upi = container.get("universal_product_info_list")
        if isinstance(upi, list):
            for item in upi[:8]:
                if not isinstance(item, dict):
                    continue
                meta = item.get("universal_product_meta_data") if isinstance(item.get("universal_product_meta_data"), dict) else {}
                playlet = meta.get("playlet_product_info") if isinstance(meta.get("playlet_product_info"), dict) else {}
                name = _clean_drama_name(playlet.get("content_name"))
                if name:
                    return name
    # 2) 作品附加组件 → 付费内容锚点标题
    comps = component.get("common_components") if isinstance(component.get("common_components"), list) else []
    for comp in comps[:8]:
        if not isinstance(comp, dict):
            continue
        anchor = comp.get("paid_content_anchor") if isinstance(comp.get("paid_content_anchor"), dict) else {}
        name = _clean_drama_name(anchor.get("title"))
        if name:
            return name
    # 3) 兼容旧结构中的 playlet_product_info
    for candidate in (challenge.get("playlet_product_info"), demand.get("playlet_product_info")):
        if isinstance(candidate, dict):
            name = _clean_drama_name(candidate.get("content_name"))
            if name:
                return name
    # 4) 兜底：任务标题里的《剧名》
    if title:
        match = re.search(r"《([^》]{2,50})》", title)
        if match:
            name = _clean_drama_name(match.group(1))
            if name:
                return name
    return ""


def parse_task_detail_payload(data: dict, body_text: str = "") -> dict:
    """把 author_get_challenge 响应（星图/创作者中心通用）解析成任务详情 + 发布要求。"""
    data = data if isinstance(data, dict) else {}
    challenge = data.get("challenge") if isinstance(data.get("challenge"), dict) else {}
    demand = data.get("demand") if isinstance(data.get("demand"), dict) else {}
    component = data.get("component") if isinstance(data.get("component"), dict) else {}
    material_url, pwd = extract_material_links(data, body_text)
    title = str(demand.get("demand_name") or demand.get("name") or challenge.get("name") or "").strip()
    brand = str(challenge.get("brand_name") or "").strip()
    if not brand and isinstance(demand.get("brands"), list) and demand.get("brands"):
        brand = str(demand.get("brands")[0] or "").strip()
    cover = str(challenge.get("demand_icon") or challenge.get("demand_logo") or "").strip()
    end_ts = _to_sec(challenge.get("expiration_time_end") or demand.get("expiration_time_end") or 0)
    drama_name = _extract_drama_name(demand, challenge, component, title)

    ep_m = re.search(r"当前可使用素材[：:]\s*([^\n，,。]+)", body_text or "")
    allowed_episodes = ep_m.group(1).strip() if ep_m else ""

    author = data.get("author") if isinstance(data.get("author"), dict) else {}
    requirements = extract_requirements(demand, challenge)
    return {
        "taskId": str(challenge.get("id") or demand.get("id") or "").strip(),
        "title": title,
        "drama": drama_name,
        "brand": brand,
        "cover": cover,
        "endAt": _fmt_day(end_ts),
        "materialUrl": material_url,
        "pwd": pwd,
        "allowedEpisodes": allowed_episodes,
        "requirements": requirements,
        "joined": _to_int(author.get("join_status"), 0) == 2,
        "detailUrl": DETAIL_PATH.format(task_id=str(challenge.get("id") or demand.get("id") or "").strip()),
    }


def tech_icon(tag_info: dict) -> str:
    return str(tag_info.get("brand_logo_icon") or "")


def _first_non_none(*values):
    for v in values:
        if v is not None and v != "":
            return v
    return None


def build_query_variants(*, page: int, limit: int, days: int, order_by: str, keyword: str) -> list[str]:
    order = order_by if order_by in ALLOWED_ORDER_BY else "algorithm"
    start_ts, end_ts = time_window(days)
    base = {
        "page": str(max(1, page)),
        "limit": str(max(1, min(50, limit))),
        "order_by": order,
        "industry_lv1": str(INDUSTRY_LV1),
        "industry_lv2": str(INDUSTRY_LV2),
        "greater_than_cost_progress": str(BUDGET_UNLIMITED),
        "publish_time_start": str(start_ts),
        "publish_time_end": str(end_ts),
        "search_origin": "7",
    }
    if keyword and keyword.strip():
        base["search_key"] = keyword.strip()
    base_qs = urllib.parse.urlencode(base)
    cat_csv = ",".join(str(x) for x in SUBMISSION_TASK_CATEGORY_LIST)
    cat_repeat = "&".join(f"task_category_list={x}" for x in SUBMISSION_TASK_CATEGORY_LIST)
    cat_bracket = "&".join(f"task_category_list%5B%5D={x}" for x in SUBMISSION_TASK_CATEGORY_LIST)
    cat_index = "&".join(f"task_category_list%5B{i}%5D={x}" for i, x in enumerate(SUBMISSION_TASK_CATEGORY_LIST))
    return [
        f"{base_qs}&{cat_repeat}",
        f"{base_qs}&{cat_bracket}",
        f"{base_qs}&{cat_index}",
        f"{base_qs}&task_category_list={urllib.parse.quote(cat_csv)}",
        base_qs,
    ]


def _parse_pagination(data: dict, item_count: int, page: int, limit: int) -> dict:
    pag = data.get("pagination") if isinstance(data.get("pagination"), dict) else {}
    total = _to_int(pag.get("total") or pag.get("total_count") or pag.get("total_num") or data.get("total") or 0, 0)
    page_no = _to_int(pag.get("page") or pag.get("page_no") or page, page) or page
    limit_no = _to_int(pag.get("limit") or pag.get("page_size") or limit, limit) or limit
    has_more = pag.get("has_more") if isinstance(pag.get("has_more"), bool) else None
    if has_more is None:
        has_more = (page_no * limit_no < total) if total > 0 else (item_count >= limit_no)
    return {"page": page_no, "limit": limit_no, "total": total, "hasMore": bool(has_more)}


def _fetch_json_in_page(page, url: str) -> dict:
    try:
        raw = page.evaluate(
            """async (u) => {
                try {
                    const ctrl = new AbortController();
                    const timer = setTimeout(() => ctrl.abort(), 25000);
                    const resp = await fetch(u, { credentials: 'include', signal: ctrl.signal, headers: { 'accept': 'application/json' } });
                    const text = await resp.text();
                    clearTimeout(timer);
                    return { status: resp.status, text: text.slice(0, 1200000) };
                } catch (e) {
                    return { status: 0, text: '', error: String(e && e.message || e) };
                }
            }""",
            url,
        )
    except Exception as exc:  # noqa: BLE001
        return {"status": 0, "text": "", "error": str(exc)[:200]}
    text = str(raw.get("text") or "")
    try:
        data = json.loads(text) if text else {}
    except Exception:  # noqa: BLE001
        data = {}
    return {"status": _to_int(raw.get("status"), 0), "data": data, "error": str(raw.get("error") or "")}


def _apply_client_fallback_filters(tasks: list[dict], *, days: int, order_by: str, keyword: str) -> list[dict]:
    """直接接口不可用时的兜底：对站点默认列表做本地筛选/排序（行业 / 近 N 天 / 关键词 / 排序）。"""
    start_ts, end_ts = time_window(days)
    kw = (keyword or "").strip().lower()
    out = []
    for t in tasks:
        ids = t.get("industryIds") or []
        if ids and not any(i in (INDUSTRY_LV1, INDUSTRY_LV2) for i in ids):
            continue
        t_ref = t.get("publishTime") or t.get("startTime") or 0
        if t_ref and (t_ref < start_ts or t_ref > end_ts):
            continue
        if kw and kw not in f"{t.get('title','')} {t.get('brand','')} {t.get('taskId','')}".lower():
            continue
        out.append(t)
    if order_by == "-expiration_time_end":
        out.sort(key=lambda x: x.get("endTime") or 0, reverse=True)
    elif order_by == "expiration_time_end":
        out.sort(key=lambda x: x.get("endTime") or 9_000_000_000)
    elif order_by == "-task_publish_time":
        out.sort(key=lambda x: x.get("publishTime") or x.get("startTime") or 0, reverse=True)
    elif order_by == "task_publish_time":
        out.sort(key=lambda x: x.get("publishTime") or x.get("startTime") or 9_000_000_000)
    return out


def launch_market_context(p, profile_dir: Path, *, headless: bool):
    """后台任务使用无头浏览器（带常规 Chrome UA 避免 HeadlessChrome 误判）；仅扫码登录弹可见窗口。"""
    if not headless:
        return launch_context(p, profile_dir, headless=False)
    profile_dir.mkdir(parents=True, exist_ok=True)
    kwargs = dict(
        user_data_dir=str(profile_dir),
        headless=True,
        no_viewport=True,
        locale="zh-CN",
        timezone_id="Asia/Shanghai",
        args=[
            "--disable-blink-features=AutomationControlled",
            "--force-device-scale-factor=1",
            f"--user-agent={CHROME_UA}",
        ],
    )
    try:
        return p.chromium.launch_persistent_context(channel="chrome", **kwargs)
    except Exception:  # noqa: BLE001
        return p.chromium.launch_persistent_context(**kwargs)


def _check_xingtu_logged_in(page) -> bool:
    """检查巨量星图登录态（通过 /u/api/user/info/，避免 headless 重定向到首页时误判未登录）。"""
    try:
        res = page.evaluate(
            """async () => {
                try {
                    const r = await fetch('/u/api/user/info/', { credentials: 'include', headers: { accept: 'application/json' } });
                    const j = await r.json();
                    return { code: j.code, hasStarId: Boolean(j.data && j.data.star_id) };
                } catch (e) { return { code: -1, hasStarId: false }; }
            }"""
        )
        return _to_int(res.get("code"), -1) == 0 and bool(res.get("hasStarId"))
    except Exception:  # noqa: BLE001
        return False


def _is_creator_login_page(page) -> bool:
    try:
        url = (page.url or "").lower()
        if any(k in url for k in ("login", "passport", "sso")):
            return True
        txt = page.locator("body").inner_text(timeout=3000) or ""
        return any(k in txt for k in ("扫码登录", "验证码登录", "密码登录")) and "商单任务" not in txt and "我的变现" not in txt
    except Exception:  # noqa: BLE001
        return False


def list_flow(profile_dir: Path, *, days: int, order_by: str, keyword: str, page_num: int, limit: int) -> dict:
    kill_stale_profile(profile_dir)
    captured: dict = {"items": [], "url": ""}
    with sync_playwright() as p:
        ctx = launch_market_context(p, profile_dir, headless=True)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()

        def on_response(resp) -> None:
            try:
                if MARKET_API not in resp.url or resp.status != 200:
                    return
                data = resp.json()
                if isinstance(data, dict) and data.get("demands") is not None:
                    captured["items"] = data.get("demands") or []
                    captured["url"] = resp.url
            except Exception:  # noqa: BLE001
                return

        page.on("response", on_response)
        page.goto(XINGTU_ORIGIN + MARKET_PATH, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(3000)

        url_low = (page.url or "").lower()
        if "/login" in url_low or "sso" in url_low:
            ctx.close()
            return {"ok": False, "code": "login_expired", "error": "巨量星图登录态失效：请点击「打开星图登录」用抖音 App 扫码登录"}

        logged_in = ("/sup" in url_low) or _check_xingtu_logged_in(page)
        if not logged_in:
            ctx.close()
            return {"ok": False, "code": "login_expired", "error": "巨量星图登录态失效：请点击「打开星图登录」用抖音 App 扫码登录"}

        # 若已停留在 /sup 页面，尝试点击「投稿任务」标签触发一次官方签名请求作为兜底数据
        if "/sup" in (page.url or ""):
            try:
                tab = page.get_by_text("投稿任务", exact=True).first
                if tab.count():
                    tab.click(timeout=4000)
                    page.wait_for_timeout(3500)
            except Exception:  # noqa: BLE001
                pass

        tasks: list[dict] = []
        pagination = {"page": page_num, "limit": limit, "total": 0, "hasMore": False}
        api_ok = False
        empty_pagination = None
        last_error = ""
        need_retry_variants = build_query_variants(page=page_num, limit=limit, days=days, order_by=order_by, keyword=keyword)
        for qs in need_retry_variants:
            url = f"{MARKET_API}?{qs}"
            res = _fetch_json_in_page(page, url)
            data = res.get("data") or {}
            base_resp = data.get("base_resp") if isinstance(data.get("base_resp"), dict) else {}
            code = _to_int(base_resp.get("status_code"), -1 if res.get("status") else -1)
            if code == 11001 or "未登录" in str(base_resp.get("status_message") or ""):
                ctx.close()
                return {"ok": False, "code": "login_expired", "error": "巨量星图登录态失效：请点击「打开星图登录」用抖音 App 扫码登录"}
            if code == 0 and isinstance(data.get("demands"), list):
                items = data.get("demands") or []
                pag = _parse_pagination(data, len(items), page_num, limit)
                parsed = [t for t in (normalize_demand(it, XINGTU_ORIGIN) for it in items) if t]
                api_ok = True
                if parsed:
                    pagination = pag
                    tasks = parsed
                    break
                if empty_pagination is None:
                    empty_pagination = pag
                continue
            else:
                last_error = str(base_resp.get("status_message") or res.get("error") or f"HTTP {res.get('status')}")[:160]
        if api_ok and not tasks and empty_pagination is not None:
            pagination = empty_pagination

        fallback_used = False
        if not api_ok:
            # 兜底：使用页面自身请求返回的任务，并在本地按行业/时间/关键词/排序过滤
            raw_items = captured.get("items") or []
            if raw_items and page_num <= 1:
                parsed = [t for t in (normalize_demand(it, XINGTU_ORIGIN) for it in raw_items) if t]
                tasks = _apply_client_fallback_filters(parsed, days=days, order_by=order_by, keyword=keyword)
                pagination = {"page": 1, "limit": limit, "total": len(tasks), "hasMore": False}
                fallback_used = True
            elif not raw_items:
                ctx.close()
                return {
                    "ok": False,
                    "code": "market_api_failed",
                    "error": f"读取巨量星图任务大厅失败：{last_error or '页面未返回任务列表'}",
                }
        ctx.close()

    return {
        "ok": True,
        "tasks": tasks,
        "total": pagination.get("total") or 0,
        "page": pagination.get("page") or page_num,
        "limit": pagination.get("limit") or limit,
        "hasMore": bool(pagination.get("hasMore")),
        "fallbackFiltered": fallback_used,
        "filters": {
            "industry": "传媒资讯 / 短剧",
            "industryLv1": INDUSTRY_LV1,
            "industryLv2": INDUSTRY_LV2,
            "budget": "不限制剩余预算",
            "days": _to_int(days, 30),
            "orderBy": order_by if order_by in ALLOWED_ORDER_BY else "algorithm",
            "orderLabel": ORDER_BY_LABELS.get(order_by, "默认排序"),
            "keyword": (keyword or "").strip(),
        },
        "fetched": len(tasks),
    }


def normalize_my_task(card: dict) -> dict | None:
    """将创作者中心「商单任务 / 我的任务」卡片规范化为前端可直接渲染的字段。"""
    if not isinstance(card, dict):
        return None
    tid = str(card.get("id_str") or card.get("id") or card.get("mission_id") or "").strip()
    if not tid:
        return None
    st = _to_int(card.get("card_status"), 0)
    status_key = {1: "in_progress", 2: "done", 3: "cancelled"}.get(st, "in_progress")
    status_label = {1: "进行中", 2: "已完成", 3: "已取消"}.get(st, "进行中")
    start_ts = _to_sec(card.get("start_time") or 0)
    end_ts = _to_sec(card.get("end_time") or 0)
    comm = card.get("task_commission") if isinstance(card.get("task_commission"), dict) else {}
    pay_type = _to_int(comm.get("pay_type"), 0)
    first_ind = str(card.get("first_industry_name") or "").strip()
    second_ind = str(card.get("second_industry_name") or "").strip()
    ind = " / ".join(x for x in (first_ind, second_ind) if x)
    title = str(card.get("name") or "").strip() or f"星图任务 {tid}"
    drama_m = re.search(r"《([^》]{2,40})》", title)
    return {
        "taskId": tid,
        "title": title,
        "drama": drama_m.group(1).strip() if drama_m else "",
        "brand": str(card.get("brand_name") or "").strip(),
        "cover": str(card.get("icon") or "").strip(),
        "industryName": ind,
        "status": status_key,
        "statusLabel": status_label,
        "cardStatus": st,
        "startTime": start_ts,
        "endTime": end_ts,
        "startAt": _fmt_day(start_ts),
        "endAt": _fmt_day(end_ts),
        "payType": pay_type,
        "settlementName": PAY_TYPE_LABELS.get(pay_type, f"结算方式 {pay_type}" if pay_type else ""),
        "detailUrl": CREATOR_DETAIL_URL.format(task_id=tid),
        "source": "xingtu_my_task",
    }


def extract_material_links(data: dict, body_text: str = "") -> tuple[str, str]:
    """从 author_get_challenge 响应或详情页正文中提取网盘链接与提取码。"""
    candidates: list[str] = []
    if isinstance(data, dict):
        demand = data.get("demand") if isinstance(data.get("demand"), dict) else {}
        challenge = data.get("challenge") if isinstance(data.get("challenge"), dict) else {}
        for primary in (
            demand.get("attachment_description"),
            challenge.get("attachment_description"),
            demand.get("material_url"),
            challenge.get("material_url"),
        ):
            if isinstance(primary, str) and primary.strip():
                candidates.append(primary)

        def walk(obj) -> None:
            if isinstance(obj, dict):
                for v in obj.values():
                    walk(v)
            elif isinstance(obj, list):
                for v in obj[:30]:
                    walk(v)
            elif isinstance(obj, str) and any(h in obj.lower() for h in ("pan.baidu.com", "pan.quark.cn", "alipan.com", "aliyundrive.com")):
                candidates.append(obj)

        walk(demand)
        walk(challenge)
    if body_text:
        candidates.append(body_text)

    url_re = re.compile(
        r"https?://(?:pan\.baidu\.com|pan\.quark\.cn|(?:www\.)?(?:alipan|aliyundrive)\.com)/[^\s\"'<>，。,；;）)\]]+",
        re.IGNORECASE,
    )
    pwd_re = re.compile(r"(?:提取码|密码|pwd)\s*[:：=]?\s*([A-Za-z0-9]{4,8})", re.IGNORECASE)
    for text in candidates:
        m = url_re.search(str(text))
        if not m:
            continue
        url = m.group(0).rstrip(".,;:!?，。；：！？")
        pm = pwd_re.search(url) or pwd_re.search(str(text))
        pwd = pm.group(1) if pm else ""
        if pwd and "pan.baidu.com" in url.lower() and "pwd=" not in url.lower():
            sep = "&" if "?" in url else "?"
            url = f"{url}{sep}pwd={pwd}"
        return url, pwd
    return "", ""


def my_tasks_flow(profile_dir: Path, *, status_filter: str = "in_progress", limit: int = 80) -> dict:
    """后台静默读取抖音创作者中心「商单任务（我已接受的星图任务）」。"""
    status_filter = status_filter if status_filter in ("in_progress", "done", "cancelled", "all") else "in_progress"
    limit = max(1, min(200, _to_int(limit, 80) or 80))
    status_code_map = {"all": None, "in_progress": 1, "done": 2, "cancelled": 3}
    target_card_status = status_code_map[status_filter]
    tab_label_map = {"all": "全部", "in_progress": "进行中", "done": "已完成", "cancelled": "已取消"}

    kill_stale_profile(profile_dir)
    by_id: dict[str, dict] = {}
    counts: dict[str, int] = {"all": 0, "in_progress": 0, "done": 0, "cancelled": 0}
    has_more_map: dict[str, bool] = {}

    with sync_playwright() as p:
        ctx = launch_market_context(p, profile_dir, headless=True)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()

        def on_response(resp) -> None:
            try:
                if CREATOR_MINE_API not in resp.url or resp.status != 200:
                    return
                qs = urllib.parse.parse_qs(urllib.parse.urlparse(resp.url).query)
                ms = _to_int((qs.get("mission_status") or ["0"])[0], 0)
                data = resp.json()
                if not isinstance(data, dict):
                    return
                tot = _to_int(data.get("total_num"), -1)
                if tot >= 0:
                    if ms == 1:
                        counts["in_progress"] = tot
                    elif ms == 2:
                        counts["done"] = tot
                    elif ms == 3:
                        counts["cancelled"] = tot
                    elif ms == 0:
                        counts["all"] = tot
                if ms in (0, 1, 2, 3):
                    has_more_map[str(ms)] = bool(data.get("has_more"))
                cards = data.get("mission_cards") or []
                for c in cards:
                    norm = normalize_my_task(c)
                    if norm:
                        by_id[norm["taskId"]] = norm
            except Exception:  # noqa: BLE001
                return

        page.on("response", on_response)
        page.goto(CREATOR_TASKS_URL, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(4500)

        if _is_creator_login_page(page):
            ctx.close()
            return {"ok": False, "code": "login_expired", "error": "抖音创作者中心登录态失效：请先在「多账号发布」或点「打开星图登录」扫码授权"}

        # 切换到目标状态标签（全部 / 进行中 / 已完成 / 已取消）
        target_label = tab_label_map[status_filter]
        try:
            loc = page.locator(f"text=/^{target_label}\\s*\\(/").first
            if loc.count() and loc.is_visible():
                loc.click(timeout=4000)
                page.wait_for_timeout(2500)
        except Exception:  # noqa: BLE001
            pass

        # 向下滚动触发懒加载分页，尽量拉全目标状态下的任务
        def matched_count() -> int:
            return sum(1 for t in by_id.values() if target_card_status is None or t["cardStatus"] == target_card_status)

        prev_cnt = -1
        stagnant = 0
        for _ in range(10):
            cur = matched_count()
            if cur >= limit:
                break
            if cur == prev_cnt:
                stagnant += 1
                if stagnant >= 2:
                    break
            else:
                stagnant = 0
                prev_cnt = cur
            try:
                page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
            except Exception:  # noqa: BLE001
                break
            # 如有「加载更多」按钮则点击
            try:
                more = page.get_by_text("加载更多", exact=True).first
                if more.count() and more.is_visible():
                    more.click(timeout=2000)
            except Exception:  # noqa: BLE001
                pass
            page.wait_for_timeout(1600)

        ctx.close()

    if not counts["all"]:
        counts["all"] = counts["in_progress"] + counts["done"] + counts["cancelled"]
    items = [
        t for t in by_id.values()
        if target_card_status is None or t["cardStatus"] == target_card_status
    ]
    items.sort(key=lambda x: (x.get("cardStatus") or 9, -(x.get("startTime") or 0), -(x.get("endTime") or 0)))
    items = items[:limit]
    return {
        "ok": True,
        "tasks": items,
        "total": counts.get(status_filter) or len(items),
        "counts": counts,
        "statusFilter": status_filter,
        "fetched": len(items),
    }


def task_detail_flow(profile_dir: Path, *, task_id: str) -> dict:
    """后台静默读取已接受星图任务的详情与素材网盘链接（author_get_challenge）。"""
    tid = str(task_id or "").strip()
    if not re.match(r"^\d{6,30}$", tid):
        return {"ok": False, "code": "bad_task_id", "error": "任务ID格式不正确"}
    kill_stale_profile(profile_dir)
    with sync_playwright() as p:
        ctx = launch_market_context(p, profile_dir, headless=True)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto(CREATOR_DETAIL_URL.format(task_id=tid), wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(4500)

        if _is_creator_login_page(page):
            ctx.close()
            return {"ok": False, "code": "login_expired", "error": "登录态失效：请先点击「打开星图登录」或在「多账号发布」页重新扫码授权"}

        raw = page.evaluate(
            """async (url) => {
                try {
                    const r = await fetch(url, { credentials: 'include', headers: { accept: 'application/json' } });
                    return { status: r.status, text: await r.text() };
                } catch (e) { return { status: 0, text: '', error: String(e && e.message || e) }; }
            }""",
            f"{CREATOR_CHALLENGE_API}?challenge_id={tid}",
        )
        body_text = ""
        try:
            body_text = page.locator("body").inner_text(timeout=4000) or ""
        except Exception:  # noqa: BLE001
            body_text = ""
        ctx.close()

    data = {}
    try:
        data = json.loads(str(raw.get("text") or "")) if raw.get("text") else {}
    except Exception:  # noqa: BLE001
        data = {}

    if not data and not body_text:
        return {"ok": False, "code": "detail_failed", "error": f"读取任务详情失败：{raw.get('error') or 'HTTP ' + str(raw.get('status'))}"}

    parsed = parse_task_detail_payload(data, body_text)
    parsed["taskId"] = parsed.get("taskId") or tid
    parsed["detailUrl"] = CREATOR_DETAIL_URL.format(task_id=tid)
    parsed.pop("joined", None)
    return {"ok": True, **parsed}


def market_detail_flow(profile_dir: Path, *, task_id: str) -> dict:
    """后台静默读取巨量星图投稿任务详情：发布要求（话题/@提及/其它要求）+ 素材网盘链接。"""
    tid = str(task_id or "").strip()
    if not re.match(r"^\d{6,30}$", tid):
        return {"ok": False, "code": "bad_task_id", "error": "任务ID格式不正确"}
    kill_stale_profile(profile_dir)
    with sync_playwright() as p:
        ctx = launch_market_context(p, profile_dir, headless=True)
        try:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            page.goto(XINGTU_ORIGIN + MARKET_PATH, wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(2500)
            url_low = (page.url or "").lower()
            if "/login" in url_low or "sso" in url_low or not (("/sup" in url_low) or _check_xingtu_logged_in(page)):
                ctx.close()
                return {"ok": False, "code": "login_expired", "error": "巨量星图登录态失效：请点击「打开星图登录」用抖音 App 扫码登录"}
            res = _fetch_json_in_page(page, f"{MARKET_CHALLENGE_API}?challenge_id={tid}")
            ctx.close()
        except Exception as exc:  # noqa: BLE001
            try:
                ctx.close()
            except Exception:  # noqa: BLE001
                pass
            return {"ok": False, "code": "detail_failed", "error": f"读取星图任务详情失败：{type(exc).__name__}: {str(exc)[:160]}"}

    data = res.get("data") or {}
    base_resp = data.get("base_resp") if isinstance(data, dict) and isinstance(data.get("base_resp"), dict) else {}
    code = _to_int(base_resp.get("status_code"), -1)
    if code == 11001 or "未登录" in str(base_resp.get("status_message") or ""):
        return {"ok": False, "code": "login_expired", "error": "巨量星图登录态失效：请点击「打开星图登录」用抖音 App 扫码登录"}
    if not isinstance(data, dict) or (not data.get("demand") and not data.get("challenge")):
        return {
            "ok": False,
            "code": "detail_failed",
            "error": f"读取星图任务详情失败：{base_resp.get('status_message') or res.get('error') or 'HTTP ' + str(res.get('status'))}",
        }
    parsed = parse_task_detail_payload(data)
    parsed["taskId"] = parsed.get("taskId") or tid
    parsed["detailUrl"] = XINGTU_ORIGIN + DETAIL_PATH.format(task_id=tid)
    return {"ok": True, **parsed}


def _click_visible_text(page, texts: list[str]) -> str:
    """点击页面上第一个可见的指定文字按钮（优先 button 语义，其次精确文本）。"""
    for text in texts:
        try:
            loc = page.get_by_role("button", name=text, exact=True)
            for i in range(min(loc.count(), 6)):
                node = loc.nth(i)
                if node.is_visible():
                    node.scroll_into_view_if_needed(timeout=2000)
                    node.click(timeout=4000)
                    return text
        except Exception:  # noqa: BLE001
            pass
    for text in texts:
        try:
            loc = page.get_by_text(text, exact=True)
            for i in range(min(loc.count(), 8)):
                node = loc.nth(i)
                if node.is_visible():
                    node.scroll_into_view_if_needed(timeout=2000)
                    node.click(timeout=4000)
                    return text
        except Exception:  # noqa: BLE001
            pass
    return ""


def _click_dialog_confirm(page) -> bool:
    """点击当前可见弹窗里的确认按钮（兼容 Element UI 的 el-message-box/el-dialog，跳过禁用和取消按钮）。"""
    preferred = (
        "确定", "确认", "同意", "确定参与投稿", "确定接受", "确定预约投稿", "确定投稿",
        "确认预约", "立即预约", "立即参与", "同意并继续", "已阅读并同意",
    )
    skip_words = ("取消", "关闭", "暂不", "放弃", "再看看", "返回")
    containers = (
        "[role=dialog] button",
        "[aria-modal=true] button",
        ".el-message-box__wrapper button",
        ".el-message-box button",
        ".el-dialog button",
        ".semi-modal-content button",
        ".semi-modal button",
        ".byted-modal-content button",
        "[class*='modal'] button",
        "[class*='dialog'] button",
        "[class*='message-box'] button",
    )
    for selector in containers:
        try:
            loc = page.locator(selector)
            count = loc.count()
        except Exception:  # noqa: BLE001
            continue
        for i in range(min(count, 20)):
            node = loc.nth(i)
            try:
                if not node.is_visible() or node.is_disabled():
                    continue
                text = (node.inner_text(timeout=500) or "").strip()
            except Exception:  # noqa: BLE001
                continue
            if not text or any(word in text for word in skip_words):
                continue
            if text in preferred or any(key in text for key in ("确定", "确认", "同意", "预约", "参与", "投稿")):
                try:
                    node.scroll_into_view_if_needed(timeout=1500)
                    node.click(timeout=4000)
                    return True
                except Exception:  # noqa: BLE001
                    continue
    return False


def accept_flow(profile_dir: Path, *, task_id: str) -> dict:
    """一键接受巨量星图投稿任务（后台无头浏览器）：确认前先读取发布要求，接受后回读校验 join_status。"""
    tid = str(task_id or "").strip()
    if not re.match(r"^\d{6,30}$", tid):
        return {"ok": False, "code": "bad_task_id", "error": "任务ID格式不正确"}
    kill_stale_profile(profile_dir)
    detail: dict = {}
    error = ""
    already = False
    joined = False
    with sync_playwright() as p:
        ctx = launch_market_context(p, profile_dir, headless=True)
        try:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            page.goto(XINGTU_ORIGIN + MARKET_PATH, wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(2500)
            url_low = (page.url or "").lower()
            if "/login" in url_low or "sso" in url_low or not (("/sup" in url_low) or _check_xingtu_logged_in(page)):
                ctx.close()
                return {"ok": False, "code": "login_expired", "error": "巨量星图登录态失效：请点击「打开星图登录」用抖音 App 扫码登录"}

            res = _fetch_json_in_page(page, f"{MARKET_CHALLENGE_API}?challenge_id={tid}")
            data = res.get("data") or {}
            base_resp = data.get("base_resp") if isinstance(data, dict) and isinstance(data.get("base_resp"), dict) else {}
            code = _to_int(base_resp.get("status_code"), -1)
            if code == 11001 or "未登录" in str(base_resp.get("status_message") or ""):
                ctx.close()
                return {"ok": False, "code": "login_expired", "error": "巨量星图登录态失效：请点击「打开星图登录」用抖音 App 扫码登录"}
            if not isinstance(data, dict) or (not data.get("demand") and not data.get("challenge")):
                ctx.close()
                return {"ok": False, "code": "detail_failed", "error": f"读取星图任务详情失败：{base_resp.get('status_message') or '页面未返回任务详情'}"}

            detail = parse_task_detail_payload(data)
            detail["taskId"] = tid
            detail["detailUrl"] = XINGTU_ORIGIN + DETAIL_PATH.format(task_id=tid)
            if detail.get("joined"):
                ctx.close()
                out = dict(detail)
                out.pop("joined", None)
                out.update({"ok": True, "accepted": True, "alreadyAccepted": True, "taskId": tid, "message": "该任务此前已接受"})
                return out

            page.goto(XINGTU_ORIGIN + DETAIL_PATH.format(task_id=tid), wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(4500)
            # 处理站内公告/引导弹窗（只点「知道了」，不误点协议同意）
            for _ in range(2):
                if not _click_visible_text(page, ["知道了", "我知道了"]):
                    break
                page.wait_for_timeout(800)

            # 等详情区域渲染出按钮
            deadline_btn = time.time() + 12.0
            clicked = ""
            while time.time() < deadline_btn and not clicked:
                clicked = _click_visible_text(page, ["参与投稿", "我要投稿", "预约投稿", "立即投稿", "接受任务", "参与任务", "立即报名"])
                if clicked:
                    break
                body_now = ""
                try:
                    body_now = page.locator("body").inner_text(timeout=2000) or ""
                except Exception:  # noqa: BLE001
                    body_now = ""
                if "上传视频" in body_now and "任务要求" in body_now:
                    joined = True
                    already = True
                    break
                page.wait_for_timeout(1200)

            if not clicked and not joined:
                body_txt = ""
                try:
                    body_txt = page.locator("body").inner_text(timeout=4000) or ""
                except Exception:  # noqa: BLE001
                    body_txt = ""
                if "上传视频" in body_txt:
                    joined = True
                    already = True
                else:
                    error = "未在星图任务详情页找到「我要投稿/接受任务」按钮，可能任务已下架或当前账号无资格"
            if not error and not joined:
                # 新版详情页点「参与投稿」后弹窗异步渲染（约 1~3 秒），且「确定」可能短暂禁用，需轮询等待
                confirm_clicked = False
                dialog_deadline = time.time() + 15.0
                while time.time() < dialog_deadline and not confirm_clicked:
                    page.wait_for_timeout(700)
                    try:
                        confirm_clicked = _click_dialog_confirm(page)
                    except Exception:  # noqa: BLE001
                        confirm_clicked = False
                if not confirm_clicked:
                    # 个别任务点击按钮后直接生效、不弹确认框
                    res_direct = _fetch_json_in_page(page, f"{MARKET_CHALLENGE_API}?challenge_id={tid}")
                    data_direct = res_direct.get("data") or {}
                    if isinstance(data_direct, dict) and _to_int((data_direct.get("author") or {}).get("join_status"), 0) == 2:
                        joined = True
                        detail = parse_task_detail_payload(data_direct)
                        detail["taskId"] = tid
                        detail["detailUrl"] = XINGTU_ORIGIN + DETAIL_PATH.format(task_id=tid)
                    else:
                        error = "已点击接受，但未出现确认弹窗（无法自动确认投稿/预约），请在星图页面手动确认"
                if not joined and not error:
                    deadline_join = time.time() + 30.0
                    while time.time() < deadline_join:
                        page.wait_for_timeout(1500)
                        res2 = _fetch_json_in_page(page, f"{MARKET_CHALLENGE_API}?challenge_id={tid}")
                        data2 = res2.get("data") or {}
                        author2 = data2.get("author") if isinstance(data2.get("author"), dict) else {}
                        if isinstance(data2, dict) and _to_int(author2.get("join_status"), 0) == 2:
                            joined = True
                            detail = parse_task_detail_payload(data2)
                            detail["taskId"] = tid
                            detail["detailUrl"] = XINGTU_ORIGIN + DETAIL_PATH.format(task_id=tid)
                            break
                        # 可能存在二次协议确认弹窗
                        try:
                            if _click_dialog_confirm(page):
                                continue
                        except Exception:  # noqa: BLE001
                            pass
                    if not joined and not error:
                        # 兜底：确认后页面已切到投稿/预约成功态（上传视频按钮或「报名成功」提示）
                        try:
                            body_after = page.locator("body").inner_text(timeout=3000) or ""
                        except Exception:  # noqa: BLE001
                            body_after = ""
                        if "上传视频" in body_after or "报名成功" in body_after or "已预约" in body_after:
                            joined = True
                            detail = dict(detail or {})
                            detail["taskId"] = tid
                            detail["detailUrl"] = XINGTU_ORIGIN + DETAIL_PATH.format(task_id=tid)
                        else:
                            error = "已点击接受但未确认成功（可能需手动签署协议或任务有门槛），请打开星图任务详情核对"
            ctx.close()
        except Exception as exc:  # noqa: BLE001
            try:
                ctx.close()
            except Exception:  # noqa: BLE001
                pass
            return {"ok": False, "code": "accept_failed", "error": f"接受星图任务失败：{type(exc).__name__}: {str(exc)[:160]}"}

    if error:
        return {"ok": False, "code": "accept_failed", "error": error, "taskId": tid, "requirements": detail.get("requirements") or {}}
    out = dict(detail)
    out.pop("joined", None)
    out["requirements"] = detail.get("requirements") or {"topics": [], "mentions": [], "items": [], "summary": ""}
    out.update({
        "ok": True,
        "accepted": True,
        "alreadyAccepted": bool(already),
        "taskId": tid,
        "message": "该任务此前已接受" if already else "已接受星图任务",
    })
    return out


def login_flow(profile_dir: Path, timeout_sec: int) -> dict:
    timeout_sec = max(30, min(400, timeout_sec))
    kill_stale_profile(profile_dir)
    with sync_playwright() as p:
        ctx = launch_context(p, profile_dir, headless=False)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto(SSO_LOGIN_URL, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(3000)
        if "/sup" in (page.url or ""):
            ctx.close()
            return {"ok": True, "loggedIn": True, "message": "巨量星图已登录"}
        # 勾选协议 -> 选择「我是抖音达人」-> 出现抖音扫码授权页
        try:
            page.locator(".byted-checkbox-icon").first.click(timeout=4000)
            page.wait_for_timeout(400)
        except Exception:  # noqa: BLE001
            pass
        try:
            page.locator("[class*='author-login-item']").first.click(timeout=4000)
            page.wait_for_timeout(3500)
        except Exception as exc:  # noqa: BLE001
            log(f"点击抖音达人登录入口失败: {str(exc)[:100]}")
        log("已打开巨量星图登录窗口，请在浏览器中用抖音 App 扫码并确认授权…")
        deadline = time.time() + timeout_sec
        while time.time() < deadline:
            try:
                url = page.url or ""
                if "xingtu.cn" in url and "/sup" in url:
                    page.wait_for_timeout(1200)
                    ctx.close()
                    return {"ok": True, "loggedIn": True, "message": "巨量星图登录成功"}
                if "xingtu.cn" in url and "redirect_uri" not in url and "login" not in url.lower():
                    # 其它已登录落地页（如 /u/...），再验证一次 /u/api/user/info/
                    try:
                        res = page.evaluate(
                            """async () => {
                                try {
                                    const r = await fetch('/u/api/user/info/', { credentials: 'include' });
                                    const j = await r.json();
                                    return { code: j.code, name: j.data && (j.data.name || j.data.nickname || '') };
                                } catch (e) { return { code: -1 }; }
                            }"""
                        )
                        if _to_int(res.get("code"), -1) == 0:
                            page.goto(XINGTU_ORIGIN + MARKET_PATH, wait_until="domcontentloaded", timeout=45000)
                            page.wait_for_timeout(1500)
                            if "/sup" in (page.url or ""):
                                ctx.close()
                                return {"ok": True, "loggedIn": True, "message": "巨量星图登录成功"}
                    except Exception:  # noqa: BLE001
                        pass
            except Exception:  # noqa: BLE001
                pass
            page.wait_for_timeout(1500)
        try:
            ctx.close()
        except Exception:  # noqa: BLE001
            pass
    return {"ok": False, "code": "login_timeout", "error": f"等待巨量星图扫码登录超时（{timeout_sec} 秒），请重试并在浏览器完成扫码确认"}


def _normalize_argv(argv: list[str]) -> list[str]:
    """允许 --order-by/-expiration_time_end、--keyword/-xxx 这类以连字符开头的取值，避免 argparse 误判为选项。"""
    out: list[str] = []
    i = 0
    while i < len(argv):
        tok = argv[i]
        if tok in ("--order-by", "--keyword") and i + 1 < len(argv):
            out.append(f"{tok}={argv[i + 1]}")
            i += 2
        else:
            out.append(tok)
            i += 1
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--action", choices=["list", "login", "my-tasks", "task-detail", "market-detail", "accept"], required=True)
    ap.add_argument("--profile-dir", required=True)
    ap.add_argument("--days", type=int, default=30)
    ap.add_argument("--order-by", default="algorithm")
    ap.add_argument("--keyword", default="")
    ap.add_argument("--page", type=int, default=1)
    ap.add_argument("--limit", type=int, default=20)
    ap.add_argument("--timeout", type=int, default=240)
    ap.add_argument("--task-id", default="")
    ap.add_argument("--status-filter", default="in_progress")
    ap.add_argument("--json-events", action="store_true")
    args = ap.parse_args(_normalize_argv(sys.argv[1:]))
    profile_dir = Path(args.profile_dir)
    try:
        if args.action == "login":
            result = login_flow(profile_dir, args.timeout)
        elif args.action == "my-tasks":
            result = my_tasks_flow(profile_dir, status_filter=args.status_filter, limit=args.limit)
        elif args.action == "task-detail":
            result = task_detail_flow(profile_dir, task_id=args.task_id)
        elif args.action == "market-detail":
            result = market_detail_flow(profile_dir, task_id=args.task_id)
        elif args.action == "accept":
            result = accept_flow(profile_dir, task_id=args.task_id)
        else:
            result = list_flow(
                profile_dir, days=args.days, order_by=args.order_by,
                keyword=args.keyword, page_num=args.page, limit=args.limit,
            )
    except Exception as exc:  # noqa: BLE001
        result = {"ok": False, "code": "exception", "error": f"{type(exc).__name__}: {str(exc)[:200]}"}
    emit_result(result)
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
