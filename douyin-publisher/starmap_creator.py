#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""抖音创作者中心 · 变现广场短剧任务：列出可投稿短剧 / 接单（浏览器自动化）。

依赖用户已登录的抖音主号隔离浏览器配置（与发布功能共用 publish/profiles/douyin/<accountId>）。
必须使用有头（可见）浏览器：实测无头模式查询授权协议接口会返回 444 风控错误。

用法：
  python starmap_creator.py --action list   --profile-dir <dir> --max-pages 3 --json-events
  python starmap_creator.py --action accept --profile-dir <dir> --task-id 7592... --title "..." --json-events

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
from publish_video import (  # noqa: E402
    detect_login_state,
    is_login_gate_page,
    kill_stale_profile,
    launch_context,
)

CREATOR_ORIGIN = "https://creator.douyin.com"
REVENUE_CENTER_PATH = "/creator-micro/revenue/center"
MY_TASKS_PATH = "/creator-micro/revenue/tasks"
DETAIL_PATH = (
    "/creator-micro/revenue/redirect/order/submission/detail/{task_id}"
    "?from=cash_square&utm_source=creator_center&utm_medium=pc_creator_center&front_source=pc_creator_center"
)
CST = timezone(timedelta(hours=8))


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def emit_result(payload: dict) -> None:
    print("@@STARMAP_RESULT@@ " + json.dumps(payload, ensure_ascii=False), flush=True)


def _fmt_ts(ts) -> tuple[str, str]:
    try:
        dt = datetime.fromtimestamp(int(ts), tz=CST)
    except Exception:  # noqa: BLE001
        return "", ""
    return dt.strftime("%Y-%m-%d"), dt.strftime("%Y-%m-%d %H:%M:%S")


def is_short_drama_card(card: dict) -> bool:
    """可投稿短剧判定：抖音视频（content_type=1）且一级行业=网络视听/传媒内容（1922）；排除游戏（1913）与直播。"""
    try:
        if int(card.get("content_type") or 0) != 1:
            return False
        return int(card.get("first_industry_id") or 0) == 1922
    except Exception:  # noqa: BLE001
        return False


def card_to_task(card: dict, base: str = CREATOR_ORIGIN) -> dict:
    task_id = str(card.get("id_str") or card.get("id") or "").strip()
    deadline, deadline_at = _fmt_ts(card.get("end_time"))
    start_at, _ = _fmt_ts(card.get("start_time"))
    return {
        "taskId": task_id,
        "title": str(card.get("name") or "").strip(),
        "brand": str(card.get("brand_name") or "").strip(),
        "brandLogo": str(card.get("brand_logo") or "").strip(),
        "cover": str(card.get("icon") or "").strip(),
        "deadline": deadline,
        "deadlineAt": deadline_at,
        "startAt": start_at,
        "startTime": int(card.get("start_time") or 0),
        "endTime": int(card.get("end_time") or 0),
        "contentType": int(card.get("content_type") or 0),
        "industryId": int(card.get("first_industry_id") or 0),
        "detailUrl": base.rstrip("/") + DETAIL_PATH.format(task_id=task_id) if task_id else "",
        "source": "creator_center",
    }


def _is_mission_list_url(url: str) -> bool:
    if "mission/card/list" not in url:
        return False
    try:
        qs = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
    except Exception:  # noqa: BLE001
        return True
    if qs.get("limit", [""])[0] == "1":
        return False  # 预取/计数请求
    if qs.get("tab_scene", ["1"])[0] not in ("1", ""):
        return False  # 2/3 为其他场景
    if qs.get("mission_type", ["1"])[0] not in ("1", ""):
        return False
    return True


def list_short_drama_tasks(
    page,
    *,
    base_url: str = "",
    max_pages: int = 3,
    timeout_sec: int = 35,
) -> dict:
    """打开创作者中心「收入变现」→ 读取「我可投稿」接口响应，筛选可接短剧任务。"""
    base = base_url.rstrip("/") if base_url else CREATOR_ORIGIN
    cards: dict[str, dict] = {}
    order: list[str] = []
    meta = {"totalReported": None, "pages": 0}

    def on_response(resp) -> None:
        try:
            if not _is_mission_list_url(resp.url):
                return
            if resp.status != 200:
                return
            body = resp.text()
            if not body:
                return
            data = json.loads(body)
            if data.get("status_code") not in (0, None):
                return
            list_cards = data.get("mission_cards") or []
            if not list_cards:
                return
            meta["pages"] += 1
            if data.get("total_num"):
                meta["totalReported"] = int(data.get("total_num") or 0)
            for card in list_cards:
                tid = str(card.get("id_str") or "")
                if tid and tid not in cards:
                    cards[tid] = card
                    order.append(tid)
        except Exception:  # noqa: BLE001
            return

    page.on("response", on_response)
    page.goto(base + REVENUE_CENTER_PATH, wait_until="domcontentloaded", timeout=60000)
    page.wait_for_timeout(300 if base_url else 5000)
    if not base_url and is_login_gate_page(page):
        return {
            "ok": False,
            "code": "login_expired",
            "error": "抖音创作者中心登录态已失效，请先在「多账号发布」页给抖音主号重新授权",
        }

    def wait_more(prev: int, seconds: float) -> bool:
        deadline = time.time() + seconds
        while time.time() < deadline:
            page.wait_for_timeout(250 if base_url else 600)
            if len(cards) > prev:
                return True
        return len(cards) > prev

    wait_more(0, timeout_sec if not base_url else max(4, timeout_sec // 5))
    for _ in range(max(0, max_pages - 1)):
        prev = len(cards)
        try:
            page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
        except Exception:  # noqa: BLE001
            break
        got = wait_more(prev, 8 if not base_url else 2)
        if not got:
            try:
                page.mouse.wheel(0, 2600)
            except Exception:  # noqa: BLE001
                pass
            got = wait_more(prev, 5 if not base_url else 2)
            if not got:
                break

    all_cards = [cards[tid] for tid in order]
    short_tasks = [card_to_task(c, base) for c in all_cards if is_short_drama_card(c)]
    short_tasks.sort(key=lambda item: (item.get("endTime") or 9_000_000_000, item.get("title") or ""))
    if not all_cards:
        return {
            "ok": False,
            "error": "没有读取到创作者中心可投稿任务列表（可能登录态失效、平台限流或页面改版）；请稍后重试",
            "pages": meta["pages"],
        }
    return {
        "ok": True,
        "tasks": short_tasks,
        "fetched": len(all_cards),
        "shortDrama": len(short_tasks),
        "pages": meta["pages"],
        "totalReported": meta["totalReported"],
    }


_DETAIL_URL_RE = re.compile(r"https?://[^\s\"'<>，。；、]+")


def _extract_detail_info(page) -> dict:
    raw = page.evaluate(
        """() => {
            const body = document.body.innerText || '';
            const links = Array.from(document.querySelectorAll('a')).map(a => a.href || '').filter(Boolean);
            return { body, links };
        }"""
    )
    body = str(raw.get("body") or "")
    links = [str(x) for x in (raw.get("links") or []) if x]
    urls = links + _DETAIL_URL_RE.findall(body)
    material_url = ""
    for url in urls:
        if re.search(r"pan\.baidu\.com|aliyundrive|alipan\.com|pan\.quark\.cn", url, re.I):
            material_url = url.rstrip(".,;，。；、)）")
            break
    title = ""
    m_title = re.search(r"抖音短视频\s+(.+?)\s+投稿", body)
    if m_title:
        title = m_title.group(1).strip()
    deadline = ""
    deadline_at = ""
    m_ddl = re.search(r"投稿截止(?:时间)?\s*[:：]?\s*(20\d{2}-\d{2}-\d{2})(?:\s+(\d{2}:\d{2}:\d{2}))?", body)
    if m_ddl:
        deadline = m_ddl.group(1)
        deadline_at = (m_ddl.group(1) + " " + m_ddl.group(2)).strip() if m_ddl.group(2) else m_ddl.group(1)
    task_id = ""
    m_id = re.search(r"任务ID\s*[:：]?\s*(\d{6,})", body)
    if m_id:
        task_id = m_id.group(1)
    brand = ""
    # 产品介绍里的「品牌」字段
    m_brand = re.search(r"品牌\s+([^\n\r]{2,30})", body)
    if m_brand:
        brand = m_brand.group(1).strip()
    return {
        "body": body,
        "title": title,
        "deadline": deadline,
        "deadlineAt": deadline_at,
        "taskId": task_id,
        "brand": brand,
        "materialUrl": material_url,
    }


def _modal_state(page) -> dict:
    """查找当前可见的「接收任务」确认弹窗，并返回确认按钮/勾选框坐标。"""
    try:
        return page.evaluate(
            """() => {
                const visible = (el) => {
                    if (!el || !el.getBoundingClientRect) return false;
                    const r = el.getBoundingClientRect();
                    if (r.width <= 0 || r.height <= 0) return false;
                    const st = window.getComputedStyle(el);
                    return st.display !== 'none' && st.visibility !== 'hidden' && Number(st.opacity || 1) > 0;
                };
                const nodes = Array.from(document.querySelectorAll('div, section, dialog, [role="dialog"], .semi-modal, .el-dialog'));
                const cands = nodes.filter((el) => {
                    if (!visible(el)) return false;
                    const t = el.innerText || '';
                    if (!t || t.length > 7000) return false;
                    if (!(t.includes('接收任务') || t.includes('是否确定参与投稿') || t.includes('任务内容授权确认函'))) return false;
                    const r = el.getBoundingClientRect();
                    return r.width >= 220 && r.width <= 1100 && r.height >= 60 && r.height <= 950;
                });
                if (!cands.length) return { found: false };
                cands.sort((a, b) => (a.innerText || '').length - (b.innerText || '').length);
                const modal = cands[0];
                const text = (modal.innerText || '').slice(0, 1600);
                const buttons = Array.from(modal.querySelectorAll('button')).filter(visible);
                let agreeBtn = null;
                for (const b of buttons) {
                    const t = (b.innerText || '').trim();
                    if (/^(确定|同意|确认|确认接单|确认投稿)$/.test(t)) { agreeBtn = b; break; }
                }
                const cb = modal.querySelector('input[type="checkbox"]');
                let cbInfo = null;
                if (cb) {
                    const lab = cb.closest('label') || cb.parentElement || cb;
                    const r = lab.getBoundingClientRect();
                    cbInfo = { checked: !!cb.checked, disabled: !!cb.disabled, x: r.x + r.width / 2, y: r.y + r.height / 2, visible: visible(lab) };
                }
                let agreeInfo = null;
                if (agreeBtn) {
                    const r = agreeBtn.getBoundingClientRect();
                    agreeInfo = { x: r.x + r.width / 2, y: r.y + r.height / 2, text: (agreeBtn.innerText || '').trim(), disabled: !!agreeBtn.disabled || agreeBtn.getAttribute('aria-disabled') === 'true' };
                }
                return { found: true, text, checkbox: cbInfo, agree: agreeInfo };
            }"""
        ) or {"found": False}
    except Exception:  # noqa: BLE001
        return {"found": False}


def _visible_toasts(page) -> list[str]:
    try:
        return [str(x).strip()[:240] for x in page.evaluate(
            """() => Array.from(document.querySelectorAll('[class*="toast" i], [class*="message" i], [class*="notice" i], [role="alert"]'))
                .filter((el) => {
                    const r = el.getBoundingClientRect();
                    if (r.width <= 0 || r.height <= 0) return false;
                    const st = window.getComputedStyle(el);
                    return st.display !== 'none' && st.visibility !== 'hidden';
                })
                .map((el) => el.innerText || '')
                .filter((t) => t && t.trim().length <= 260)"""
        ) if x]
    except Exception:  # noqa: BLE001
        return []


def _my_tasks_snapshot(page, base: str, *, base_url: str = "") -> dict:
    try:
        page.goto(base + MY_TASKS_PATH, wait_until="domcontentloaded", timeout=60000)
    except Exception:  # noqa: BLE001
        return {"body": "", "ongoing": None, "total": None}
    deadline = time.time() + (4 if base_url else 9)
    body = ""
    while time.time() < deadline:
        page.wait_for_timeout(350 if base_url else 1000)
        try:
            body = page.inner_text("body")
        except Exception:  # noqa: BLE001
            body = ""
        if ("进行中" in body or "商单任务" in body or "我的任务" in body) and len(body) > 120:
            break
    m_ongoing = re.search(r"进行中\s*[\(（]\s*(\d+)\s*[\)）]", body)
    m_total = re.search(r"全部\s*[\(（]\s*(\d+)\s*[\)）]", body)
    return {
        "body": body,
        "ongoing": int(m_ongoing.group(1)) if m_ongoing else None,
        "total": int(m_total.group(1)) if m_total else None,
    }


def _compact_text(text: str) -> str:
    return re.sub(r"\s+", "", str(text or ""))


def _task_title_found(body: str, title: str) -> bool:
    compact_body = _compact_text(body)
    compact_title = _compact_text(title)
    if compact_title and compact_title in compact_body:
        return True
    for core in re.findall(r"《([^》]{2,40})》", str(title or "")):
        if core and _compact_text(core) in compact_body:
            return True
    return False


def accept_creator_task(
    page,
    task_id: str,
    *,
    expected_title: str = "",
    base_url: str = "",
    timeout_sec: int = 45,
) -> dict:
    """打开任务详情 → 点「我要投稿」→ 在「接收任务」确认框点确定 → 校验已进入我的任务。"""
    base = base_url.rstrip("/") if base_url else CREATOR_ORIGIN
    detail_url = base + DETAIL_PATH.format(task_id=task_id)

    # 先记录接单前「我的任务」基线，用于确认是否新增
    before_snap = _my_tasks_snapshot(page, base, base_url=base_url)
    before_ongoing = before_snap.get("ongoing")

    page.goto(detail_url, wait_until="domcontentloaded", timeout=60000)
    page.wait_for_timeout(300 if base_url else 4500)
    if not base_url and is_login_gate_page(page):
        return {"ok": False, "code": "login_expired", "error": "抖音创作者中心登录态已失效，请先在「多账号发布」页重新授权主号"}

    deadline = time.time() + (timeout_sec if not base_url else 8)
    body = ""
    while time.time() < deadline:
        try:
            body = page.inner_text("body")
        except Exception:  # noqa: BLE001
            body = ""
        if "我要投稿" in body or "投稿截止" in body or "任务已结束" in body or "已投稿" in body:
            break
        page.wait_for_timeout(350 if base_url else 900)
    info = _extract_detail_info(page)
    body = info.get("body") or body
    if "我要投稿" not in body and not page.locator("button:visible", has_text=re.compile(r"^\s*我要投稿\s*$")).count():
        if "任务不存在" in body or "任务已结束" in body or "已下架" in body:
            return {"ok": False, "error": "该任务已结束/下架或不存在，无法接单", "detailUrl": detail_url}
        if not info.get("title") and not info.get("deadline") and len(body) < 260:
            return {"ok": False, "error": "任务详情页加载超时（抖音接口可能限流），请稍后重试", "detailUrl": detail_url}
        return {
            "ok": False,
            "error": "任务详情页未出现「我要投稿」按钮（可能已接单、任务已结束或页面未加载完成）",
            "detailUrl": detail_url,
        }

    title = info.get("title") or expected_title or ""
    if not title:
        m = re.search(r"《([^》]{2,40})》", body)
        title = m.group(1) if m else ""
    material_url = info.get("materialUrl") or ""
    task_deadline = info.get("deadline") or ""
    deadline_at = info.get("deadlineAt") or task_deadline

    # 点击「我要投稿」，等待接收任务/授权确认弹窗
    enter = page.locator("button:visible", has_text=re.compile(r"^\s*我要投稿\s*$"))
    if enter.count():
        enter.first.click(timeout=6000)
    else:
        page.get_by_role("button", name="我要投稿", exact=True).first.click(timeout=6000, force=True)

    modal_deadline = time.time() + (8 if base_url else 15)
    modal = {"found": False}
    while time.time() < modal_deadline:
        page.wait_for_timeout(350 if base_url else 700)
        modal = _modal_state(page)
        if modal.get("found"):
            break
    if not modal.get("found"):
        return {
            "ok": False,
            "error": "点击「我要投稿」后未出现「接收任务」确认框（可能登录态失效或页面改版），未接单",
            "taskId": task_id,
            "title": title,
            "detailUrl": detail_url,
            "materialUrl": material_url,
        }

    # 若出现授权协议勾选框（部分新协议需要勾选），先勾选并确认已选中
    cb = modal.get("checkbox")
    if cb and cb.get("visible") and not cb.get("checked"):
        page.mouse.click(float(cb["x"]), float(cb["y"]))
        page.wait_for_timeout(450)
        modal2 = _modal_state(page)
        if modal2.get("found") and modal2.get("checkbox") and not modal2.get("checkbox", {}).get("checked"):
            try:
                page.get_by_text("我已阅读并同意", exact=False).first.click(timeout=3000)
                page.wait_for_timeout(450)
            except Exception:  # noqa: BLE001
                pass
            modal2 = _modal_state(page)
        if modal2.get("found") and modal2.get("checkbox") and not modal2.get("checkbox", {}).get("checked"):
            return {
                "ok": False,
                "error": "授权协议勾选框未能选中，未接单（请在浏览器中手动勾选后再确认）",
                "taskId": task_id,
                "title": title,
                "detailUrl": detail_url,
            }

    modal = _modal_state(page)
    agree = modal.get("agree") if modal.get("found") else None
    if not agree:
        return {"ok": False, "error": "「接收任务」弹窗未找到「确定/同意」按钮，未接单", "taskId": task_id, "title": title}
    if agree.get("disabled"):
        page.wait_for_timeout(600)
        modal = _modal_state(page)
        agree = modal.get("agree") if modal.get("found") else None
        if not agree or agree.get("disabled"):
            return {"ok": False, "error": "「确定」按钮不可点击（可能需先勾选授权协议或页面异常），未接单", "taskId": task_id, "title": title}

    toasts_before = set(_visible_toasts(page))
    log(f"确认接单：{title or task_id}（点击「{agree.get('text') or '确定'}」）")
    page.mouse.click(float(agree["x"]), float(agree["y"]))

    closed = False
    close_deadline = time.time() + (8 if base_url else 14)
    while time.time() < close_deadline:
        page.wait_for_timeout(300 if base_url else 800)
        st = _modal_state(page)
        if not st.get("found"):
            closed = True
            break
    if not closed:
        return {
            "ok": False,
            "error": "点击确认接单后确认框仍未关闭（可能需要额外验证/补充协议），请在浏览器中核对后再试",
            "taskId": task_id,
            "title": title,
            "deadline": task_deadline,
            "deadlineAt": deadline_at,
            "materialUrl": material_url,
            "detailUrl": detail_url,
        }

    page.wait_for_timeout(700 if base_url else 1500)
    new_toasts = [t for t in _visible_toasts(page) if t not in toasts_before]
    err_keywords = ("失败", "错误", "异常", "无法", "不支持", "已结束", "已领完", "名额已满", "不满足", "不符合", "未成功", "Request failed")
    error_toast = next((t for t in new_toasts if any(k in t for k in err_keywords)), "")
    if error_toast:
        return {
            "ok": False,
            "error": f"平台提示接单失败：{error_toast}",
            "taskId": task_id,
            "title": title,
            "deadline": task_deadline,
            "deadlineAt": deadline_at,
            "materialUrl": material_url,
            "detailUrl": detail_url,
        }

    # 回读「我的任务」验证：出现该剧名/任务ID，或进行中数量增加
    after_snap = _my_tasks_snapshot(page, base, base_url=base_url)
    after_body = after_snap.get("body") or ""
    found_title = _task_title_found(after_body, title) or (task_id and task_id in after_body)
    after_ongoing = after_snap.get("ongoing")
    count_up = before_ongoing is not None and after_ongoing is not None and after_ongoing > before_ongoing
    verified = bool(found_title or count_up)
    log(
        f"接单后核对：{'已在我的任务确认' if verified else '未在列表立即确认'}"
        f"（进行中 {before_ongoing}→{after_ongoing}，标题命中={bool(found_title)}）"
    )
    return {
        "ok": True,
        "accepted": True,
        "verified": verified,
        "taskId": task_id or info.get("taskId") or "",
        "title": title,
        "brand": info.get("brand") or "",
        "deadline": task_deadline,
        "deadlineAt": deadline_at,
        "materialUrl": material_url,
        "detailUrl": detail_url,
        "beforeOngoing": before_ongoing,
        "afterOngoing": after_ongoing,
        "warning": "" if verified else "已点击确认接单，但未在「我的任务」列表立即核对到该任务，请刷新创作者中心确认后再使用",
    }


def validate_base_url(raw: str) -> str:
    value = str(raw or "").strip().rstrip("/")
    if not value:
        return ""
    parsed = urllib.parse.urlparse(value)
    if parsed.scheme not in ("http", "https") or parsed.hostname not in ("127.0.0.1", "localhost"):
        raise ValueError("base-url 仅允许本地回环地址（测试用）")
    return value


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--action", choices=("list", "accept"), required=True)
    ap.add_argument("--profile-dir", required=True)
    ap.add_argument("--task-id", default="")
    ap.add_argument("--title", default="")
    ap.add_argument("--max-pages", type=int, default=3)
    ap.add_argument("--timeout-sec", type=int, default=45)
    ap.add_argument("--base-url", default="")
    ap.add_argument("--out-dir", default="")
    ap.add_argument("--headless", action="store_true", help="仅测试使用；真实平台必须有头（可见）浏览器")
    ap.add_argument("--json-events", action="store_true")
    args = ap.parse_args()

    try:
        base_url = validate_base_url(args.base_url)
    except ValueError as exc:
        emit_result({"ok": False, "error": str(exc)})
        return 2
    profile_dir = Path(args.profile_dir).expanduser().resolve()
    profile_dir.mkdir(parents=True, exist_ok=True)
    if args.out_dir:
        Path(args.out_dir).mkdir(parents=True, exist_ok=True)

    if args.action == "accept" and not re.fullmatch(r"\d{6,30}", str(args.task_id or "").strip()):
        emit_result({"ok": False, "error": "taskId 格式不正确"})
        return 2

    kill_stale_profile(profile_dir)
    result: dict = {"ok": False, "error": "未知错误"}
    with sync_playwright() as p:
        ctx = launch_context(p, profile_dir, headless=bool(args.headless or base_url))
        try:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            if args.action == "list":
                result = list_short_drama_tasks(
                    page,
                    base_url=base_url,
                    max_pages=max(1, min(6, int(args.max_pages or 3))),
                    timeout_sec=max(10, int(args.timeout_sec or 35)),
                )
            else:
                result = accept_creator_task(
                    page,
                    str(args.task_id).strip(),
                    expected_title=str(args.title or "").strip(),
                    base_url=base_url,
                    timeout_sec=max(10, int(args.timeout_sec or 45)),
                )
        except Exception as exc:  # noqa: BLE001
            result = {"ok": False, "error": f"{type(exc).__name__}: {str(exc)[:200]}"}
        finally:
            try:
                ctx.close()
            except Exception:  # noqa: BLE001
                pass
    emit_result(result)
    return 0 if result.get("ok") else 2


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception as exc:  # noqa: BLE001
        import traceback

        traceback.print_exc()
        emit_result({"ok": False, "error": f"{type(exc).__name__}: {str(exc)[:200]}"})
        raise SystemExit(2)
