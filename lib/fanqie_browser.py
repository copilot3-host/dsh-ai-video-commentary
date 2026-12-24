"""番茄达人中心 · 别名推广 独立持久浏览器会话与官方网页控件自动化模块 (DUAN-22).

严格合规边界：
- 使用独立隔离持久 user_data_dir（位于 DATA_ROOT/fanqie/browser-profile），绝不接管用户日常浏览器；
- 绝不读取、导出或打印 Cookie / Token / LocalStorage 明文凭据；
- 绝不绕过登录、验证码、滑块或调用未授权私有接口；首次扫码、会话过期、安全验证一律交由用户本人在官方可见窗口完成，支持暂停与续办；
- 仅按官方网页可见控件操作，发文类型明确选中「解说混剪」并回读确认；
- 提交申请前强制先查申词记录，避免重复申领；
- 仅在任务授权且获批范围内下载选定剧集素材，隔离保存并支持进度回报与失败续办；
- 不执行任何真实发文动作。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
import urllib.parse
from pathlib import Path
from typing import Any

from playwright.sync_api import sync_playwright

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

EVENT_PREFIX = "@@FANQIE_EVENT@@ "
RESULT_PREFIX = "@@FANQIE_RESULT@@ "

DEFAULT_BASE_URL = "https://kol.fanqieopen.com"
DRAMA_ENTRY_PATH = "/page/content?tab_type=6&top_tab_genre=-1"
COMIC_ENTRY_PATH = "/page/content?tab_type=16&top_tab_genre=-1"
DRAMA_RECORDS_PATH = "/page/promotion-list?tab_type=6&top_tab_genre=-1"
COMIC_RECORDS_PATH = "/page/promotion-list?tab_type=16&top_tab_genre=-1"

GENDER_VALUE_TO_LABEL = {
    "-1": "全部",
    "all": "全部",
    "": "全部",
    "全部": "全部",
    "1": "男频",
    "male": "男频",
    "男频": "男频",
    "0": "女频",
    "female": "女频",
    "女频": "女频",
    "2": "通用",
    "common": "通用",
    "通用": "通用",
}

REQUIRED_PUBLISH_TYPE = "解说混剪"


def emit_event(event_type: str, **fields: Any) -> None:
    payload = {"type": event_type, "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), **fields}
    print(EVENT_PREFIX + json.dumps(payload, ensure_ascii=False), flush=True)


def emit_result(payload: dict[str, Any]) -> None:
    print(RESULT_PREFIX + json.dumps(payload, ensure_ascii=False), flush=True)


def kill_stale_profile(profile_dir: Path) -> None:
    """只清理绑定到当前隔离 profile_dir 的残留浏览器进程，绝不影响用户日常浏览器。"""
    if sys.platform != "win32":
        return
    needle = str(profile_dir.resolve()).replace("'", "''")
    script = (
        f"$needle = '{needle}'; "
        "Get-CimInstance Win32_Process -Filter \"Name='chrome.exe' OR Name='msedge.exe'\" | "
        "Where-Object { $_.CommandLine -and $_.CommandLine.IndexOf($needle, [System.StringComparison]::OrdinalIgnoreCase) -ge 0 } | "
        "ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
    )
    try:
        subprocess.run(["powershell", "-NoProfile", "-Command", script], capture_output=True, timeout=20)
    except Exception:  # noqa: BLE001
        pass


def build_url(base_url: str, path: str) -> str:
    base = str(base_url or DEFAULT_BASE_URL).rstrip("/")
    if path.startswith("http://") or path.startswith("https://"):
        return path
    return base + (path if path.startswith("/") else "/" + path)


def content_entry_url(base_url: str, content_type: str) -> str:
    if content_type == "comic":
        return build_url(base_url, COMIC_ENTRY_PATH)
    return build_url(base_url, DRAMA_ENTRY_PATH)


def records_entry_url(base_url: str, content_type: str) -> str:
    if content_type == "comic":
        return build_url(base_url, COMIC_RECORDS_PATH)
    return build_url(base_url, DRAMA_RECORDS_PATH)


def safe_filename(text: str, fallback: str = "episode") -> str:
    cleaned = re.sub(r'[\\/:*?"<>|\r\n]+', "_", str(text or "").strip())
    cleaned = re.sub(r"\s+", "_", cleaned).strip("._ ")
    return (cleaned or fallback)[:48]


def detect_auth_and_gate(page) -> dict[str, Any]:
    """检测当前官方页面是否已登录、需要扫码/登录、或触发了安全验证（绝不读取任何凭据）。"""
    url = (page.url or "").lower()
    try:
        info = page.evaluate(
            """() => {
                const bodyText = (document.body?.innerText || '').trim();
                const headText = bodyText.slice(0, 2000);
                const loginBtns = Array.from(document.querySelectorAll('button, a, span, div'))
                    .filter(el => {
                        const t = (el.innerText || '').trim();
                        return /^(登录\\s*\\/\\s*注册|立即登录|扫码登录|账号登录|去登录)$/.test(t) && el.offsetParent !== null;
                    });
                const verifyHints = /(安全验证|滑块验证|请完成验证|图形验证码|人机验证|短信验证|二次验证)/.test(headText);
                const expiredHints = /(登录已过期|登录状态已失效|请重新登录|会话已过期)/.test(headText);
                const nickSels = [
                    '[data-fq-nickname]',
                    '[class*="user-name"]',
                    '[class*="userName"]',
                    '[class*="nickname"]',
                    '[class*="avatar-name"]',
                    '[class*="account-name"]'
                ];
                let nickname = '';
                for (const sel of nickSels) {
                    const el = document.querySelector(sel);
                    const t = el ? (el.textContent || '').trim().replace(/\\s+/g, ' ') : '';
                    if (t && t.length <= 40 && !/登录|注册/.test(t)) {
                        nickname = t;
                        break;
                    }
                }
                const explicitAuth = document.body?.getAttribute('data-auth-state') || '';
                return {
                    title: document.title || '',
                    hasLoginBtn: loginBtns.length > 0,
                    verifyHints,
                    expiredHints,
                    nickname,
                    explicitAuth,
                    sample: headText.slice(0, 400)
                };
            }"""
        )
    except Exception:  # noqa: BLE001
        info = {"hasLoginBtn": False, "verifyHints": False, "expiredHints": False, "nickname": "", "explicitAuth": "", "title": ""}

    explicit = str(info.get("explicitAuth") or "").lower()
    if explicit == "needs_verification" or info.get("verifyHints"):
        return {
            "loggedIn": False,
            "state": "needs_verification",
            "nickname": "",
            "message": "检测到官方安全验证，请用户在浏览器窗口亲自完成验证后点击继续。",
            "url": page.url,
        }
    if explicit in ("needs_login", "expired") or info.get("expiredHints"):
        return {
            "loggedIn": False,
            "state": "expired" if (explicit == "expired" or info.get("expiredHints")) else "needs_login",
            "nickname": "",
            "message": "番茄达人中心登录已过期，请点击「打开官方登录窗口」重新扫码登录。",
            "url": page.url,
        }
    if any(m in url for m in ("/login", "/passport", "sso.bytedance", "account.fanqie")):
        return {
            "loggedIn": False,
            "state": "needs_login",
            "nickname": "",
            "message": "尚未登录番茄达人中心，请本人扫码登录后继续。",
            "url": page.url,
        }
    if info.get("hasLoginBtn") and not info.get("nickname"):
        return {
            "loggedIn": False,
            "state": "needs_login",
            "nickname": "",
            "message": "当前处于未登录状态（页面显示「登录 / 注册」），请先打开官方登录窗口扫码。",
            "url": page.url,
        }
    return {
        "loggedIn": True,
        "state": "logged_in",
        "nickname": str(info.get("nickname") or "").strip(),
        "message": f"已登录番茄达人中心（{info.get('nickname') or '会话有效'}）",
        "url": page.url,
    }


def launch_context(playwright, profile_dir: Path, headless: bool = True, accept_downloads: bool = True):
    profile_dir.mkdir(parents=True, exist_ok=True)
    kill_stale_profile(profile_dir)
    launch_kwargs: dict[str, Any] = {
        "user_data_dir": str(profile_dir),
        "headless": headless,
        "accept_downloads": accept_downloads,
        "locale": "zh-CN",
        "timezone_id": "Asia/Shanghai",
        "args": ["--disable-blink-features=AutomationControlled"],
    }
    if headless:
        launch_kwargs["viewport"] = {"width": 1440, "height": 900}
    else:
        launch_kwargs["no_viewport"] = True
        launch_kwargs["args"].append("--start-maximized")
    # 优先本机 Chrome channel（兼容现有 platform_auth.py），不可用时退回自带 Chromium
    try:
        return playwright.chromium.launch_persistent_context(channel="chrome", **launch_kwargs)
    except Exception:  # noqa: BLE001
        return playwright.chromium.launch_persistent_context(**launch_kwargs)


def switch_content_tab(page, base_url: str, content_type: str) -> None:
    target_label = "红果漫剧" if content_type == "comic" else "红果短剧"
    target_url = content_entry_url(base_url, content_type)
    current = page.url or ""
    want_tab_type = "tab_type=16" if content_type == "comic" else "tab_type=6"
    if want_tab_type not in current or (content_type == "drama" and "genre=205" in current):
        # 优先点击可见菜单/标签控件
        clicked = False
        for selector in (
            f'[data-fq-tab="{content_type}"]',
            f'.arco-menu-item:has-text("{target_label}")',
            f'a:has-text("{target_label}")',
            f'[role="menuitem"]:has-text("{target_label}")',
            f'[role="tab"]:has-text("{target_label}")',
            f'button:has-text("{target_label}")',
        ):
            try:
                loc = page.locator(selector).first
                if loc.count() > 0 and loc.is_visible(timeout=1500):
                    loc.click(timeout=5000)
                    page.wait_for_timeout(1200)
                    clicked = True
                    break
            except Exception:  # noqa: BLE001
                continue
        if not clicked or (want_tab_type not in (page.url or "") and f'data-fq-active-tab="{content_type}"' not in (page.content() or "")):
            page.goto(target_url, wait_until="domcontentloaded", timeout=45000)
            page.wait_for_timeout(1600)

    # 在红果短剧（tab_type=6）下，确保一级内容类型停在「短剧」而非「漫剧/网文」
    if content_type == "drama":
        try:
            first_short = page.locator('[class*="task-menu-first-item"]:has-text("短剧")').first
            if first_short.count() > 0 and first_short.is_visible(timeout=800):
                cls = first_short.get_attribute("class") or ""
                if "active" not in cls:
                    first_short.click(timeout=3000)
                    page.wait_for_timeout(1300)
        except Exception:  # noqa: BLE001
            pass


def normalize_filter_params(content_type: str, sub_tab: str = "", raw_filters: dict[str, Any] | None = None) -> tuple[str, dict[str, str]]:
    allowed_sub_tabs = ("爆款榜", "全部内容") if content_type == "comic" else ("爆款榜", "新剧榜", "高潜榜", "全部内容")
    clean_sub = str(sub_tab or "").strip() or "爆款榜"
    if clean_sub not in allowed_sub_tabs:
        clean_sub = "爆款榜"

    rf = raw_filters if isinstance(raw_filters, dict) else {}
    raw_gender = str(rf.get("gender") or "").strip()
    gender = GENDER_VALUE_TO_LABEL.get(raw_gender, raw_gender)
    if gender == "全部":
        gender = ""

    def clean_opt(key: str) -> str:
        val = str(rf.get(key) or "").strip()
        return "" if val in ("", "-1", "all", "全部") else val

    normalized = {
        "gender": gender,
        "category": clean_opt("category"),
        "recommendTag": clean_opt("recommendTag"),
        "creationStatus": clean_opt("creationStatus"),
        "publishTimeRange": clean_opt("publishTimeRange"),
        "onlineDateStart": str(rf.get("onlineDateStart") or "").strip(),
        "onlineDateEnd": str(rf.get("onlineDateEnd") or "").strip(),
        "sortBy": clean_opt("sortBy"),
    }
    return clean_sub, normalized


def wait_for_list_settled(page, min_wait_ms: int = 500, timeout_ms: int = 9000) -> None:
    """等待 Arco 表格/卡片列表完成加载（无 loading 遮罩且已渲染出条目或空状态）。"""
    if min_wait_ms > 0:
        page.wait_for_timeout(min_wait_ms)
    deadline = time.time() + (timeout_ms / 1000.0)
    while time.time() < deadline:
        try:
            settled = page.evaluate(
                """() => {
                    const spinning = document.querySelector('.arco-spin-loading, .arco-table-loading');
                    if (spinning) return false;
                    const hasMock = document.querySelector('[data-fq-task-id], .fq-mock-task-card');
                    if (hasMock) return true;
                    const hasRow = document.querySelector('tbody tr.arco-table-tr td');
                    if (hasRow) return true;
                    const hasPromoBtn = Array.from(document.querySelectorAll('button')).some(b => /别名推广|去推广/.test((b.innerText || '').trim()));
                    if (hasPromoBtn) return true;
                    const txt = document.body?.innerText || '';
                    if (/暂无内容|暂无数据|没有找到|无匹配/.test(txt)) return true;
                    return false;
                }"""
            )
            if settled:
                return
        except Exception:  # noqa: BLE001
            pass
        page.wait_for_timeout(350)


def apply_filters_on_page(page, content_type: str, sub_tab: str, filters: dict[str, str]) -> dict[str, Any]:
    """按番茄达人中心官方可见筛选控件切换榜单/栏目、男频/女频/通用、内容分类、推荐原因、连载状态与上架时间。"""
    applied: dict[str, Any] = {"subTab": sub_tab, "steps": []}

    # 1) 切换二级栏目：爆款榜 / 新剧榜 / 高潜榜 / 全部内容
    if sub_tab:
        sub_switched = False
        for sel in (
            f'[data-fq-sub-tab="{sub_tab}"]',
            f'[class*="task-menu-second-item"]:has-text("{sub_tab}")',
            f'[role="tab"]:has-text("{sub_tab}")',
        ):
            try:
                loc = page.locator(sel).first
                if loc.count() > 0 and loc.is_visible(timeout=1000):
                    cls = (loc.get_attribute("class") or "") + " " + (loc.get_attribute("aria-selected") or "")
                    if "active" not in cls and "true" not in cls:
                        loc.click(timeout=3500)
                        wait_for_list_settled(page, min_wait_ms=900, timeout_ms=9000)
                    sub_switched = True
                    applied["steps"].append({"dim": "subTab", "value": sub_tab, "ok": True})
                    break
            except Exception:  # noqa: BLE001
                continue
        if not sub_switched:
            applied["steps"].append({"dim": "subTab", "value": sub_tab, "ok": False})

    # 2) 逐项点击单选/标签筛选控件（兼容真实 Arco Radio/Button 与本地仿真 data-fq-filter-*）
    dim_specs = [
        ("creationStatus", ["连载状态", "完结状态"], ["连载中", "已完结"]),
        ("gender", ["性别", "频道"], ["男频", "女频", "通用"]),
        ("category", ["分类", "内容分类", "题材"], ["反转", "总裁", "逆袭", "都市脑洞", "现代言情", "都市日常", "家庭", "剧情", "报仇", "战神归来", "职场婚恋", "乡村"]),
        ("recommendTag", ["推荐原因", "标签"], ["高消费", "高热度", "易跑出", "编辑推荐", "独家新剧", "最新付费转免费"]),
        ("publishTimeRange", ["上架时间", "上线时间"], ["近期上架", "近一周上架", "近一个月上架", "上架一个月以上"]),
    ]

    for dim_key, group_labels, sibling_hints in dim_specs:
        wanted = str(filters.get(dim_key) or "").strip()
        if not wanted:
            continue
        res = page.evaluate(
            """([dimKey, groupLabels, siblingHints, wantedVal]) => {
                // A) 本地仿真页语义属性优先
                const mockDirect = document.querySelector(
                    `[data-fq-filter-${dimKey}="${wantedVal}"], [data-fq-filter-group="${dimKey}"] [data-fq-filter-value="${wantedVal}"]`
                );
                if (mockDirect) {
                    mockDirect.click();
                    return { ok: true, mode: 'mock_attr', changed: true };
                }
                const mockSelect = document.querySelector(`select[data-fq-filter="${dimKey}"]`);
                if (mockSelect) {
                    const opt = Array.from(mockSelect.options).find(o => o.value === wantedVal || (o.textContent || '').trim() === wantedVal);
                    if (opt) {
                        mockSelect.value = opt.value;
                        mockSelect.dispatchEvent(new Event('change', { bubbles: true }));
                        return { ok: true, mode: 'mock_select', changed: true };
                    }
                }

                // B) 真实番茄达人中心 Arco 筛选行与 RadioGroup
                const main = document.querySelector('main') || document.querySelector('#root') || document.body;
                const candidateScopes = [];

                // B1. 带显式行标题的筛选行（如爆款榜：性别 / 推荐原因 / 分类）
                for (const row of main.querySelectorAll('[class*="hot-rank-filters-row"], [class*="filter-row"], [role="group"]')) {
                    const lbl = (row.querySelector('[class*="filters-label"], [class*="filter-label"]')?.innerText || row.getAttribute('aria-label') || '').trim().replace(/[:：]$/, '');
                    if (lbl && groupLabels.some(gl => lbl === gl || lbl.includes(gl))) {
                        candidateScopes.push(row);
                    }
                }

                // B2. 无行标题的 RadioGroup（如全部内容 / 新剧榜 / 高潜榜）
                for (const rg of main.querySelectorAll('.arco-radio-group, [role="radiogroup"], [role="group"]')) {
                    if (rg.closest('tbody') || rg.closest('thead')) continue;
                    const optTexts = Array.from(rg.querySelectorAll('label.arco-radio, button[class*="filters-option-"]'))
                        .map(el => (el.innerText || '').trim());
                    if (optTexts.includes(wantedVal) || siblingHints.some(h => optTexts.includes(h))) {
                        if (!candidateScopes.includes(rg)) candidateScopes.push(rg);
                    }
                }

                for (const scope of candidateScopes) {
                    // Arco Radio (<label class="arco-radio"><input type="radio"><button><span>...</span></button></label>)
                    for (const lbl of scope.querySelectorAll('label.arco-radio')) {
                        const txt = (lbl.innerText || '').trim();
                        if (txt !== wantedVal) continue;
                        const already = lbl.className.includes('arco-radio-checked') || Boolean(lbl.querySelector('input')?.checked);
                        if (already) return { ok: true, mode: 'arco_radio', changed: false };
                        const inp = lbl.querySelector('input[type="radio"]');
                        if (inp) inp.click();
                        else lbl.click();
                        return { ok: true, mode: 'arco_radio', changed: true };
                    }

                    // Arco 多选文本按钮（如爆款榜「推荐原因」）
                    const btns = Array.from(scope.querySelectorAll('button[class*="filters-option-"]'));
                    if (btns.length) {
                        const targetBtn = btns.find(b => (b.innerText || '').trim() === wantedVal);
                        if (targetBtn) {
                            // 若之前选中了其他非「全部」项，先取消以保证与单选筛选一致
                            for (const b of btns) {
                                const bTxt = (b.innerText || '').trim();
                                const isSel = b.className.includes('option-selected') || b.getAttribute('aria-pressed') === 'true';
                                if (b !== targetBtn && bTxt !== '全部' && isSel) {
                                    b.click();
                                }
                            }
                            const nowSel = targetBtn.className.includes('option-selected') || targetBtn.getAttribute('aria-pressed') === 'true';
                            if (!nowSel) targetBtn.click();
                            return { ok: true, mode: 'arco_option_btn', changed: !nowSel };
                        }
                    }
                }
                return { ok: false, mode: 'not_found', changed: false };
            }""",
            [dim_key, group_labels, sibling_hints, wanted],
        )
        applied["steps"].append({"dim": dim_key, "value": wanted, **(res if isinstance(res, dict) else {"ok": False})})
        if isinstance(res, dict) and res.get("changed"):
            wait_for_list_settled(page, min_wait_ms=800, timeout_ms=9000)

    # 3) 上架日期范围（爆款榜可选）
    d_start = filters.get("onlineDateStart") or ""
    d_end = filters.get("onlineDateEnd") or ""
    if d_start or d_end:
        try:
            s_inp = page.locator('[data-fq-date-start], .arco-picker-range input[placeholder*="开始日期"]').first
            e_inp = page.locator('[data-fq-date-end], .arco-picker-range input[placeholder*="结束日期"]').first
            if s_inp.count() > 0 and s_inp.is_visible(timeout=800):
                if d_start:
                    s_inp.fill(d_start)
                if d_end and e_inp.count() > 0:
                    e_inp.fill(d_end)
                    e_inp.press("Enter")
                else:
                    s_inp.press("Enter")
                page.wait_for_timeout(1200)
                applied["steps"].append({"dim": "onlineDateRange", "value": f"{d_start}~{d_end}", "ok": True})
        except Exception:  # noqa: BLE001
            applied["steps"].append({"dim": "onlineDateRange", "value": f"{d_start}~{d_end}", "ok": False})

    # 4) 排序方式（高潜榜 / 全部内容：收入排序 / 最新上架 / 平台排序 / 热度排序）
    sort_by = filters.get("sortBy") or ""
    if sort_by:
        sort_ok = False
        for sel in (
            f'[data-fq-sort="{sort_by}"]',
            f'.arco-tabs-header-title[role="tab"]:has-text("{sort_by}")',
            f'button:has-text("{sort_by}")',
        ):
            try:
                loc = page.locator(sel).first
                if loc.count() > 0 and loc.is_visible(timeout=800):
                    cls = (loc.get_attribute("class") or "") + " " + (loc.get_attribute("aria-selected") or "")
                    if "active" not in cls and "true" not in cls:
                        loc.click(timeout=2500)
                        page.wait_for_timeout(1200)
                    sort_ok = True
                    break
            except Exception:  # noqa: BLE001
                continue
        applied["steps"].append({"dim": "sortBy", "value": sort_by, "ok": sort_ok})

    return applied


def extract_tasks_from_page(page, content_type: str) -> dict[str, Any]:
    """从已登录的内容库页面提取可推广任务列表（含封面缩略图、上线时间、频段、内容分类）及动态可用筛选项。"""
    try:
        page.evaluate("window.scrollTo(0, 260)")
        page.wait_for_timeout(250)
        page.evaluate("window.scrollTo(0, 0)")
    except Exception:  # noqa: BLE001
        pass

    return page.evaluate(
        """(contentType) => {
            const REASON_CODE_MAP = {
                HIGH_CONSUME: '高消费',
                HIGH_HEAT: '高热度',
                EASY_RUNOUT: '易跑出',
                EDITOR_RECOMMEND: '编辑推荐'
            };
            const GENDER_CODE_MAP = { 1: '男频', '1': '男频', 0: '女频', '0': '女频', 2: '通用', '2': '通用' };

            const normalizeCoverUrl = (raw) => {
                let u = String(raw || '').trim();
                if (!u || u === 'none') return '';
                const bgMatch = u.match(/url\\(["']?([^"')]+)["']?\\)/i);
                if (bgMatch) u = bgMatch[1].trim();
                u = u.replace(/&amp;/g, '&');
                if (!u || u.startsWith('data:image/gif')) return '';
                if (/rank-(?:red|orange|yellow|gray|bg)|common-icon\\/|\\/icons\\/icon-/i.test(u)) return '';
                if (u.startsWith('//')) u = 'https:' + u;
                else if (!/^[a-z][a-z0-9+.-]*:/i.test(u)) {
                    try { u = new URL(u, location.href).href; } catch {
                        if (u.startsWith('/')) u = location.origin + u;
                    }
                }
                if (u.startsWith('http://') && !/^http:\\/\\/(?:127\\.0\\.0\\.1|localhost)(?:[:\\/]|$)/i.test(u)) {
                    u = 'https://' + u.slice('http://'.length);
                }
                return u;
            };

            const isVisibleEl = (el) => {
                if (!el) return false;
                if (typeof el.getClientRects === 'function' && el.getClientRects().length === 0) return false;
                const cs = window.getComputedStyle(el);
                return cs.display !== 'none' && cs.visibility !== 'hidden';
            };

            const extractCoverFromEl = (el) => {
                if (!el) return '';
                const ds = el.dataset || {};
                if (ds.fqCover) return normalizeCoverUrl(ds.fqCover);
                const explicit = el.querySelector('[data-fq-cover]');
                if (explicit) {
                    const c = normalizeCoverUrl(
                        explicit.getAttribute('data-fq-cover')
                        || explicit.getAttribute('src')
                        || explicit.style?.backgroundImage
                        || window.getComputedStyle(explicit).backgroundImage
                    );
                    if (c) return c;
                }
                for (const coverBox of el.querySelectorAll('[class*="columns-cover"], [class*="main-thumb"], [class*="book-cover"], [class*="cover"], [class*="thumb"]')) {
                    const bg = normalizeCoverUrl(coverBox.style?.backgroundImage || window.getComputedStyle(coverBox).backgroundImage);
                    if (bg) return bg;
                }
                for (const img of el.querySelectorAll('img')) {
                    const w = Number(img.getAttribute('width') || img.naturalWidth || 0);
                    if (w > 0 && w <= 20) continue;
                    const src = normalizeCoverUrl(img.currentSrc || img.getAttribute('src') || img.getAttribute('data-src') || '');
                    if (src) return src;
                }
                return '';
            };

            const formatEpochShanghai = (val) => {
                if (val === null || val === undefined || val === '' || val === '0' || val === 0) return '';
                let n = Number(val);
                if (!Number.isFinite(n) || n <= 946684800) return '';
                if (n < 1e11) n *= 1000;
                const sh = new Date(n + 8 * 3600 * 1000);
                if (Number.isNaN(sh.getTime())) return '';
                const pad = (x) => String(x).padStart(2, '0');
                return `${sh.getUTCFullYear()}-${pad(sh.getUTCMonth() + 1)}-${pad(sh.getUTCDate())} ${pad(sh.getUTCHours())}:${pad(sh.getUTCMinutes())}:${pad(sh.getUTCSeconds())}`;
            };

            const normalizeTimeText = (raw) => {
                const s = String(raw || '').trim();
                if (!s || s === '0' || s === '-') return '';
                const m = s.match(/(20\\d{2}[-/.]\\d{1,2}[-/.]\\d{1,2}(?:\\s+\\d{1,2}:\\d{2}(?::\\d{2})?)?)/);
                if (m) return m[1].replace(/[/.]/g, '-');
                return formatEpochShanghai(s);
            };

            const cleanCategoryList = (rawList) => {
                const raw = (Array.isArray(rawList) ? rawList : [])
                    .map(x => String(x || '').trim())
                    .filter(x => x && x.length <= 20
                        && !/^(封面|操作|排名|别名推广|已完结|连载中)$/.test(x)
                        && !/^(?:共)?\\s*\\d+\\s*集$/.test(x));
                const stripped = raw.map(x => x.replace(/-(?:短剧|漫剧)$/, '').trim()).filter(Boolean);
                const uniq = [];
                for (const c of stripped) {
                    if (!uniq.includes(c)) uniq.push(c);
                }
                return uniq;
            };

            const readFiberRecord = (el) => {
                if (!el) return null;
                const fk = Object.keys(el).find(k => k.startsWith('__reactFiber$') || k.startsWith('__reactInternalInstance$'));
                if (!fk) return null;
                let cur = el[fk];
                for (let d = 0; cur && d < 8; d++) {
                    const p = cur.memoizedProps;
                    if (p && typeof p === 'object') {
                        for (const key of ['record', 'book', 'item', 'data']) {
                            const cand = p[key];
                            if (cand && typeof cand === 'object' && (cand.book_id || cand.book_name || cand.task_id)) {
                                return cand;
                            }
                        }
                    }
                    cur = cur.return;
                }
                return null;
            };

            const items = [];
            const seenIds = new Set();

            // 1) 优先识别语义化仿真任务卡片/表格行（显式带 data-fq-task-id 或 .fq-mock-task-card）
            const semanticRows = Array.from(document.querySelectorAll('[data-fq-task-id], .fq-mock-task-card')).filter(isVisibleEl);
            if (semanticRows.length) {
                for (const el of semanticRows) {
                    const ds = el.dataset || {};
                    const titleEl = el.querySelector('[data-fq-title], .fq-task-title, .title, h3, h4');
                    const title = (ds.fqTitle || titleEl?.innerText || '').trim().split('\\n')[0].trim();
                    const taskId = ds.fqTaskId || el.getAttribute('data-row-key') || '';
                    if (!title && !taskId) continue;
                    const channelsRaw = ds.fqChannels || el.querySelector('[data-fq-channels]')?.getAttribute('data-fq-channels') || '';
                    const channels = channelsRaw ? channelsRaw.split(',').map(s => s.trim()).filter(Boolean) : ['抖音', '微信视频号', '快手', '小红书'];
                    const epCount = Number(ds.fqEpisodes || el.querySelector('[data-fq-episodes]')?.textContent?.replace(/[^\\d]/g, '') || 0) || 10;
                    const rawCats = ds.fqCategories
                        ? ds.fqCategories.split(/[,，/·|]/).map(s => s.trim()).filter(Boolean)
                        : [ds.fqCategory || (el.querySelector('[data-fq-category]')?.innerText || '').trim()].filter(Boolean);
                    const categories = cleanCategoryList(rawCats);
                    const gender = (ds.fqGender || el.querySelector('[data-fq-gender]')?.innerText || '').trim();
                    const onlineTime = normalizeTimeText(
                        ds.fqOnlineTime
                        || el.querySelector('[data-fq-online-time]')?.getAttribute('data-fq-online-time')
                        || el.querySelector('[data-fq-online-time]')?.innerText
                        || el.innerText
                    );
                    const recRaw = ds.fqRecommendTags || el.querySelector('[data-fq-recommend]')?.innerText || '';
                    const recommendTags = recRaw ? recRaw.split(/[,，/·|\\s]+/).map(s => s.trim()).filter(Boolean) : [];
                    const serialStatus = (ds.fqSerialStatus || el.querySelector('[data-fq-serial-status]')?.innerText || '').trim();
                    const rank = Number(ds.fqRank || el.querySelector('[data-fq-rank]')?.innerText?.replace(/[^\\d]/g, '') || 0) || 0;
                    const finalId = taskId || ('FQ-' + title);
                    if (seenIds.has(finalId)) continue;
                    seenIds.add(finalId);
                    items.push({
                        taskId: finalId,
                        bookId: ds.fqBookId || finalId,
                        rank,
                        title,
                        contentType: ds.fqContentType || contentType,
                        contentTypeLabel: (ds.fqContentType || contentType) === 'comic' ? '红果漫剧' : '红果短剧',
                        gender,
                        categories,
                        category: categories[0] || '热门',
                        recommendTags,
                        serialStatus,
                        onlineTime,
                        author: ds.fqAuthor || (el.querySelector('[data-fq-author]')?.innerText || '').trim() || '',
                        episodeCount: epCount,
                        taskStatus: ds.fqStatus || (el.querySelector('[data-fq-status]')?.innerText || '').trim() || '可推广',
                        applicationStatus: ds.fqAppStatus || 'none',
                        appliedAlias: ds.fqAppliedAlias || '',
                        commissionNote: ds.fqCommission || (el.querySelector('[data-fq-commission]')?.innerText || '').trim() || '',
                        channels,
                        cover: extractCoverFromEl(el),
                        supportsJieshuoHunjian: ds.fqAllowHunjian !== 'false',
                        permissionDenied: ds.fqPermissionDenied === 'true',
                        permissionReason: ds.fqPermissionReason || '',
                        detailUrl: ds.fqDetailUrl || el.querySelector('a[href]')?.getAttribute('href') || ''
                    });
                }
            }

            // 2) 解析真实番茄达人中心 Arco 榜单表格（tbody tr.arco-table-tr）
            if (!items.length) {
                const headerTexts = Array.from(document.querySelectorAll('thead th, .arco-table-thead .arco-table-th'))
                    .map(th => (th.innerText || '').trim().replace(/\\s+/g, ''));
                const findCol = (re, fallback) => {
                    const idx = headerTexts.findIndex(t => re.test(t));
                    return idx >= 0 ? idx : fallback;
                };
                const colRank = findCol(/排名|序号/, 0);
                const colInfo = findCol(/封面|短剧信息|漫剧信息|书名|剧名|内容信息/, 1);
                const colCat = findCol(/分类|题材/, 2);
                const colGender = findCol(/性别|频道/, 3);
                const colTime = findCol(/上架时间|上线时间|发布时间|更新时间/, 4);

                const tableRows = Array.from(document.querySelectorAll('tbody tr.arco-table-tr, tbody tr[class*="table-row"]'))
                    .filter(tr => isVisibleEl(tr) && !tr.closest('thead') && !tr.querySelector('th'));

                let idx = 0;
                for (const tr of tableRows) {
                    const fullTxt = (tr.innerText || '').trim();
                    if (!fullTxt || /暂无内容|暂无数据/.test(fullTxt)) continue;
                    const tds = Array.from(tr.querySelectorAll('td, .arco-table-td'));
                    const fiberRec = readFiberRecord(tr) || {};

                    const infoTd = tds[colInfo] || tr;
                    const titleNode = infoTd.querySelector('[class*="book-name-text"], [class*="book-title-txt"], [class*="book-title"], a, h3, h4');
                    let title = String(fiberRec.book_name || titleNode?.innerText || '').trim().split('\\n')[0].replace(/^《|》$/g, '').trim();
                    if (!title) {
                        const infoLines = (infoTd.innerText || '').split(/\\n+/).map(s => s.trim()).filter(Boolean);
                        title = (infoLines.find(l => !/^(?:剧ID|书ID|BookID|\\d+\\s*集|\\d+$)/i.test(l)) || '').replace(/^《|》$/g, '');
                    }
                    if (!title || /^(排名|封面&短剧信息|操作)$/.test(title)) continue;

                    const idMatch = fullTxt.match(/(?:剧ID|书ID|BookID|任务ID|ID)[:：\\s]*([0-9A-Za-z_-]{5,})/i);
                    const bookId = String(fiberRec.book_id || (idMatch ? idMatch[1] : '') || tr.getAttribute('data-row-key') || '').trim();
                    idx += 1;
                    const taskId = bookId || `fq-${contentType}-${idx}`;
                    if (seenIds.has(taskId)) continue;
                    seenIds.add(taskId);

                    const rankTxt = (tds[colRank]?.innerText || '').trim();
                    const rank = Number(fiberRec.rank_no || (rankTxt.match(/^\\d{1,4}$/) ? rankTxt : 0)) || idx;

                    const epMatch = fullTxt.match(/共?\\s*(\\d{1,4})\\s*集/);
                    const episodeCount = Number(fiberRec.serial_num || fiberRec.chapter_num || (epMatch ? epMatch[1] : 0)) || 10;

                    let serialStatus = '';
                    if (/已完结/.test(fullTxt)) serialStatus = '已完结';
                    else if (/连载中/.test(fullTxt)) serialStatus = '连载中';
                    else if (fiberRec.creation_status === 0 || fiberRec.creation_status === '0') serialStatus = '已完结';
                    else if (fiberRec.creation_status === 1 || fiberRec.creation_status === '1') serialStatus = '连载中';

                    const domCatLines = (tds[colCat]?.innerText || '').split(/[\\n,，/·|\\s]+/).map(s => s.trim()).filter(Boolean);
                    const fiberCats = Array.isArray(fiberRec.categories)
                        ? fiberRec.categories.map(c => c?.name || c?.category_name || '').filter(Boolean)
                        : [];
                    const categories = cleanCategoryList(domCatLines.length ? domCatLines : fiberCats);

                    const domGender = (tds[colGender]?.innerText || '').trim();
                    const gender = (domGender && /^(男频|女频|通用)$/.test(domGender))
                        ? domGender
                        : (GENDER_CODE_MAP[fiberRec.gender] || '');

                    const domTime = normalizeTimeText(tds[colTime]?.innerText || '');
                    const onlineTime = domTime || formatEpochShanghai(fiberRec.first_online_time) || normalizeTimeText(fullTxt);

                    const domReasons = Array.from(infoTd.querySelectorAll('[class*="columns-reasons"] .arco-tag, [class*="reason"] .arco-tag'))
                        .map(t => (t.innerText || '').trim())
                        .filter(Boolean);
                    const fiberReasons = Array.isArray(fiberRec.reason_codes)
                        ? fiberRec.reason_codes.map(rc => REASON_CODE_MAP[rc] || rc).filter(Boolean)
                        : [];
                    const recommendTags = [...new Set(domReasons.length ? domReasons : fiberReasons)];

                    const cover = extractCoverFromEl(infoTd) || extractCoverFromEl(tr) || normalizeCoverUrl(fiberRec.cover_url || fiberRec.thumb_url || '');
                    const statusMatch = fullTxt.match(/(可推广|推广中|待审核|已获批|已下架|暂停推广|无权限)/);
                    const disableAlias = fiberRec.disable_alias === true;

                    items.push({
                        taskId,
                        bookId,
                        rank,
                        title: title.slice(0, 80),
                        contentType,
                        contentTypeLabel: contentType === 'comic' ? '红果漫剧' : '红果短剧',
                        gender,
                        categories,
                        category: categories.slice(0, 3).join(' · ') || '',
                        recommendTags,
                        serialStatus,
                        onlineTime,
                        author: String(fiberRec.author || '').trim(),
                        episodeCount,
                        taskStatus: disableAlias ? '暂停别名' : (statusMatch ? statusMatch[1] : '可推广'),
                        applicationStatus: 'none',
                        appliedAlias: '',
                        commissionNote: '',
                        channels: ['抖音', '微信视频号', '快手', '小红书'],
                        cover,
                        supportsJieshuoHunjian: true,
                        permissionDenied: disableAlias || /无权限/.test(fullTxt),
                        permissionReason: disableAlias ? '官方标记当前剧集暂不可申请别名' : '',
                        detailUrl: tr.querySelector('a[href]')?.getAttribute('href') || ''
                    });
                }
            }

            // 3) 解析真实番茄达人中心卡片视图（全部内容 / 新剧榜 / 高潜榜：div[class*="book-"]）
            if (!items.length) {
                const cardNodes = Array.from(document.querySelectorAll('[class*="book-hQ7GYr"], [class*="content-card"], [class*="drama-item"]'))
                    .filter(isVisibleEl);
                for (const btn of document.querySelectorAll('button')) {
                    if (!/别名推广|去推广/.test((btn.innerText || '').trim())) continue;
                    let p = btn.parentElement;
                    for (let k = 0; k < 6 && p; k++) {
                        if (p.tagName === 'TR') break;
                        if (isVisibleEl(p) && p.querySelector('[class*="book-title"], [class*="main-thumb"], [class*="cover"]')) {
                            if (!cardNodes.includes(p)) cardNodes.push(p);
                            break;
                        }
                        p = p.parentElement;
                    }
                }

                let idx = 0;
                for (const card of cardNodes) {
                    const txt = (card.innerText || '').trim();
                    if (!txt || txt.length < 2) continue;
                    const fiberRec = readFiberRecord(card) || readFiberRecord(card.firstElementChild) || {};
                    const titleEl = card.querySelector('[class*="book-title-txt"], [class*="book-title"], [class*="book-name"], h3, h4');
                    const title = String(fiberRec.book_name || titleEl?.innerText || '').trim().split('\\n')[0].replace(/^《|》$/g, '').trim();
                    if (!title) continue;

                    const idMatch = txt.match(/(?:剧ID|书ID|BookID|任务ID|ID)[:：\\s]*([0-9A-Za-z_-]{5,})/i);
                    const bookId = String(fiberRec.book_id || (idMatch ? idMatch[1] : '') || '').trim();
                    idx += 1;
                    const taskId = bookId || `fq-${contentType}-card-${idx}`;
                    if (seenIds.has(taskId)) continue;
                    seenIds.add(taskId);

                    const rankEl = card.querySelector('[class*="rank-val"], [data-rank]');
                    const rank = Number(fiberRec.rank_no || rankEl?.innerText?.trim() || 0) || idx;

                    const epMatch = txt.match(/共?\\s*(\\d{1,4})\\s*集/);
                    const episodeCount = Number(fiberRec.chapter_num || fiberRec.serial_num || (epMatch ? epMatch[1] : 0)) || 10;

                    let serialStatus = '';
                    if (/已完结/.test(txt)) serialStatus = '已完结';
                    else if (/连载中/.test(txt)) serialStatus = '连载中';
                    else if (fiberRec.creation_status === 0 || fiberRec.creation_status === '0') serialStatus = '已完结';
                    else if (fiberRec.creation_status === 1 || fiberRec.creation_status === '1') serialStatus = '连载中';

                    const catSpans = Array.from(card.querySelectorAll('[class*="book-category"] span'))
                        .map(s => (s.innerText || '').trim())
                        .filter(s => s && !/^\\d+\\s*集$/.test(s));
                    const fiberCats = Array.isArray(fiberRec.categories)
                        ? fiberRec.categories.map(c => c?.category_name || c?.name || '').filter(Boolean)
                        : [];
                    const categories = cleanCategoryList([...catSpans, ...fiberCats]);

                    const gender = GENDER_CODE_MAP[fiberRec.gender] || '';
                    const onlineTime = formatEpochShanghai(fiberRec.first_online_time) || normalizeTimeText(txt);
                    const cover = extractCoverFromEl(card) || normalizeCoverUrl(fiberRec.thumb_url || fiberRec.cover_url || '');
                    const disableAlias = fiberRec.disable_alias === true;

                    items.push({
                        taskId,
                        bookId,
                        rank,
                        title: title.slice(0, 80),
                        contentType,
                        contentTypeLabel: contentType === 'comic' ? '红果漫剧' : '红果短剧',
                        gender,
                        categories,
                        category: categories.slice(0, 3).join(' · ') || '',
                        recommendTags: [],
                        serialStatus,
                        onlineTime,
                        author: String(fiberRec.author || '').trim(),
                        episodeCount,
                        taskStatus: disableAlias ? '暂停别名' : '可推广',
                        applicationStatus: 'none',
                        appliedAlias: '',
                        commissionNote: '',
                        channels: ['抖音', '微信视频号', '快手', '小红书'],
                        cover,
                        supportsJieshuoHunjian: true,
                        permissionDenied: disableAlias || /无权限/.test(txt),
                        permissionReason: disableAlias ? '官方标记当前剧集暂不可申请别名' : '',
                        detailUrl: card.querySelector('a[href]')?.getAttribute('href') || ''
                    });
                }
            }

            // 动态读取页面当前可见的栏目与筛选项，供前端实时同步达人中心规则
            const subTabs = Array.from(document.querySelectorAll('[data-fq-sub-tab], [class*="task-menu-second-item"]'))
                .map(el => (el.getAttribute('data-fq-sub-tab') || el.innerText || '').trim())
                .filter(Boolean);
            const activeSubTabEl = document.querySelector('[data-fq-sub-tab].active, [data-fq-sub-tab][aria-selected="true"], [class*="task-menu-second-item"].active');
            const activeSubTab = activeSubTabEl
                ? (activeSubTabEl.getAttribute('data-fq-sub-tab') || activeSubTabEl.innerText || '').trim()
                : (subTabs[0] || '爆款榜');

            const collectGroupOpts = (dimKey, labels, hints) => {
                const mockGroup = document.querySelector(`[data-fq-filter-group="${dimKey}"]`);
                if (mockGroup) {
                    return Array.from(mockGroup.querySelectorAll('[data-fq-filter-value]'))
                        .map(el => (el.getAttribute('data-fq-filter-value') || el.innerText || '').trim())
                        .filter(t => t && t !== '全部');
                }
                const main = document.querySelector('main') || document.querySelector('#root') || document.body;
                for (const row of main.querySelectorAll('[class*="hot-rank-filters-row"], [role="group"]')) {
                    const lbl = (row.querySelector('[class*="filters-label"]')?.innerText || row.getAttribute('aria-label') || '').trim().replace(/[:：]$/, '');
                    if (lbl && labels.some(l => lbl === l || lbl.includes(l))) {
                        const opts = Array.from(row.querySelectorAll('label.arco-radio, button[class*="filters-option-"]'))
                            .map(el => (el.innerText || '').trim())
                            .filter(t => t && t !== '全部');
                        if (opts.length) return [...new Set(opts)];
                    }
                }
                for (const rg of main.querySelectorAll('.arco-radio-group, [role="radiogroup"]')) {
                    if (rg.closest('tbody') || rg.closest('thead')) continue;
                    const opts = Array.from(rg.querySelectorAll('label.arco-radio'))
                        .map(el => (el.innerText || '').trim())
                        .filter(Boolean);
                    if (hints.some(h => opts.includes(h))) {
                        return [...new Set(opts.filter(t => t !== '全部'))];
                    }
                }
                return [];
            };

            const sortTabs = Array.from(document.querySelectorAll('[data-fq-sort], [class*="sorter"] .arco-tabs-header-title'))
                .map(el => (el.getAttribute('data-fq-sort') || el.innerText || '').trim())
                .filter(Boolean);

            const availableFilters = {
                subTabs: [...new Set(subTabs)],
                activeSubTab,
                genders: collectGroupOpts('gender', ['性别', '频道'], ['男频', '女频']),
                categories: collectGroupOpts('category', ['分类', '内容分类'], ['反转', '总裁', '职场婚恋', '都市脑洞']),
                recommendTags: collectGroupOpts('recommendTag', ['推荐原因', '标签'], ['高热度', '高消费', '独家新剧']),
                creationStatuses: collectGroupOpts('creationStatus', ['连载状态'], ['连载中', '已完结']),
                publishTimeRanges: collectGroupOpts('publishTimeRange', ['上架时间', '上线时间'], ['近期上架', '近一周上架']),
                sorts: [...new Set(sortTabs)]
            };

            // 分页信息提取
            const pagEl = document.querySelector('[data-fq-pagination], .arco-pagination');
            const totalAttr = pagEl?.getAttribute('data-total-pages') || '';
            const totalCountAttr = pagEl?.getAttribute('data-total-count') || '';
            const pageAttr = pagEl?.getAttribute('data-current-page') || '';
            const pageNums = Array.from(document.querySelectorAll('.arco-pagination-item, [data-fq-page]'))
                .map(el => Number((el.getAttribute('data-fq-page') || el.innerText || '').trim()))
                .filter(n => Number.isFinite(n) && n > 0);
            const activePageEl = document.querySelector('.arco-pagination-item-active, [data-fq-page][aria-current="page"]');
            const currentPage = Number(pageAttr || activePageEl?.innerText || 1) || 1;
            const totalPages = Number(totalAttr || (pageNums.length ? Math.max(...pageNums) : 1)) || 1;
            const totalCount = Number(totalCountAttr || items.length) || items.length;
            const emptyText = /暂无内容|暂无数据|没有找到|无匹配/.test(document.body?.innerText || '');
            return { items, page: currentPage, totalPages, totalCount, emptyText, availableFilters };
        }""",
        content_type,
    )


DEFAULT_LIST_MAX_ITEMS = 60
LIST_MAX_ITEMS_CAP = 300


def _count_rendered_items(page) -> int:
    """统计当前页面已渲染的剧集条目数（表格行 / 卡片「别名推广」按钮 / 本地仿真卡片取最大值）。"""
    try:
        return int(page.evaluate(
            """() => {
                const mock = document.querySelectorAll('[data-fq-task-id], .fq-mock-task-card').length;
                const rows = Array.from(document.querySelectorAll('tbody tr.arco-table-tr, tbody tr[class*="table-row"]'))
                    .filter(tr => !/暂无内容|暂无数据/.test(tr.innerText || '')).length;
                const promo = Array.from(document.querySelectorAll('button'))
                    .filter(b => /^(别名推广|去推广)$/.test((b.innerText || '').trim())).length;
                return Math.max(mock, rows, promo);
            }"""
        ) or 0)
    except Exception:  # noqa: BLE001
        return 0


def _scroll_list_to_end(page) -> dict[str, Any]:
    """按官方页面的「上拉加载更多 / 继续加载」交互，把内容区滚到底部触发下一批（与用户手动下拉一致）。"""
    try:
        return page.evaluate(
            """() => {
                const txtOf = (e) => (e.innerText || '').trim();
                const isVis = (e) => e && e.getClientRects().length > 0 && getComputedStyle(e).visibility !== 'hidden';
                const noMoreRe = /没有更多|已经到底|暂无更多|到底了|已加载全部|全部加载完/;
                const hints = Array.from(document.querySelectorAll('[class*="load-more"], [class*="loadmore"], div, span, p'))
                    .filter(e => isVis(e) && txtOf(e).length > 0 && txtOf(e).length < 14 && /加载更多|继续加载|加载中|没有更多|已经到底|暂无更多|到底了|已加载全部/.test(txtOf(e)));
                const noMore = hints.some(e => noMoreRe.test(txtOf(e)));
                const findScroller = (el) => {
                    let p = el;
                    while (p && p !== document.body && p !== document.documentElement) {
                        const cs = getComputedStyle(p);
                        if (/(auto|scroll)/.test(cs.overflowY) && p.scrollHeight > p.clientHeight + 4) return p;
                        p = p.parentElement;
                    }
                    return null;
                };
                const anchor = hints[hints.length - 1]
                    || document.querySelector('tbody tr.arco-table-tr:last-child, [data-fq-task-id]:last-of-type');
                let sc = anchor ? findScroller(anchor) : null;
                if (!sc) {
                    sc = document.querySelector('[class*="kol-main-content"]');
                    if (sc && sc.scrollHeight <= sc.clientHeight + 4) sc = null;
                }
                if (anchor) { try { anchor.scrollIntoView({ block: 'end' }); } catch (e) {} }
                if (sc) {
                    sc.scrollTop = sc.scrollHeight;
                    sc.dispatchEvent(new Event('scroll', { bubbles: true }));
                }
                window.scrollTo(0, document.documentElement.scrollHeight);
                window.dispatchEvent(new Event('scroll'));
                // 官方「继续加载」若为可点击按钮，按可见控件点击
                let clicked = false;
                if (!noMore) {
                    const btn = Array.from(document.querySelectorAll('button, a, [class*="load-more"], [data-fq-load-more]'))
                        .find(e => isVis(e) && /^(继续加载|加载更多|查看更多)$/.test(txtOf(e)));
                    if (btn) { try { btn.click(); clicked = true; } catch (e) {} }
                }
                return { noMore, clicked, scroller: Boolean(sc), hint: hints.length ? txtOf(hints[hints.length - 1]) : '' };
            }"""
        ) or {}
    except Exception:  # noqa: BLE001
        return {}


def _click_next_page_if_any(page) -> bool:
    """兼容带分页器的列表（本地仿真页 / 官方若改回分页）：点击可见且可用的「下一页」。"""
    try:
        nxt = page.locator('[data-fq-next-page], .arco-pagination-item-next, button:has-text("下一页")').first
        if nxt.count() > 0 and nxt.is_visible(timeout=600):
            cls = nxt.get_attribute("class") or ""
            if "disabled" in cls or nxt.get_attribute("disabled") is not None or nxt.get_attribute("aria-disabled") == "true":
                return False
            nxt.click(timeout=3000)
            return True
    except Exception:  # noqa: BLE001
        return False
    return False


def load_more_tasks(page, content_type: str, max_items: int, net_meta: dict[str, Any] | None = None) -> dict[str, Any]:
    """连续触发官方列表的「上拉加载更多」（或分页「下一页」），一次性汇总多批剧集，直到达到 max_items 或到底。"""
    want = max(1, min(LIST_MAX_ITEMS_CAP, int(max_items or DEFAULT_LIST_MAX_ITEMS)))
    collected: dict[str, dict[str, Any]] = {}
    order: list[str] = []

    def merge(items: list[dict[str, Any]]) -> None:
        for it in items or []:
            tid = str(it.get("taskId") or "")
            if not tid or tid in collected:
                continue
            collected[tid] = it
            order.append(tid)

    first = extract_tasks_from_page(page, content_type)
    merge(first.get("items") or [])
    reached_end = False
    rounds = 0
    stalls = 0
    batches = 1
    max_rounds = want // 5 + 8
    rendered = _count_rendered_items(page)
    while len(collected) < want and rounds < max_rounds:
        rounds += 1
        total_hint = int((net_meta or {}).get("total") or 0)
        if total_hint and max(rendered, len(collected)) >= total_hint:
            reached_end = True
            break
        if (net_meta or {}).get("hasMore") is False:
            reached_end = True
            break
        before = rendered
        info = _scroll_list_to_end(page)
        grew = False
        deadline = time.time() + 4.5
        while time.time() < deadline:
            page.wait_for_timeout(300)
            rendered = _count_rendered_items(page)
            if rendered > before:
                grew = True
                break
        if grew:
            merge(extract_tasks_from_page(page, content_type).get("items") or [])
            stalls = 0
            batches += 1
            emit_event("tasks_loading_more", loaded=rendered, want=want)
            continue
        if info.get("noMore"):
            reached_end = True
            break
        # 无上拉加载时，尝试分页器「下一页」并累计各页结果
        if _click_next_page_if_any(page):
            wait_for_list_settled(page, min_wait_ms=500, timeout_ms=9000)
            page_data = extract_tasks_from_page(page, content_type)
            n_before = len(collected)
            merge(page_data.get("items") or [])
            rendered = len(collected)
            if len(collected) > n_before:
                stalls = 0
                batches += 1
                emit_event("tasks_loading_more", loaded=len(collected), want=want)
                continue
        stalls += 1
        if stalls >= 2:
            # A slow response is not proof that the catalog ended.
            reached_end = False
            break

    final = extract_tasks_from_page(page, content_type)
    merge(final.get("items") or [])
    items = [collected[t] for t in order][:want]
    total_hint = int((net_meta or {}).get("total") or 0)
    if total_hint and len(collected) >= total_hint:
        reached_end = True
    has_more = len(collected) > want or not reached_end
    if (net_meta or {}).get("hasMore") is False and len(collected) <= want:
        has_more = False
    total_count = total_hint or (len(items) if not has_more else 0)
    return {
        **final,
        "items": items,
        "page": 1,
        "totalPages": 1,
        "totalCount": total_count,
        "loadedCount": len(items),
        "maxItems": want,
        "hasMore": bool(has_more),
        "batches": batches,
    }


def _attach_list_meta_listener(page, net_meta: dict[str, Any]) -> None:
    """被动读取官方页面自身列表请求返回的总数/是否还有更多（只读计数字段，不发起任何请求、不读取凭据）。"""

    def on_resp(resp) -> None:
        try:
            url = resp.url or ""
            if "/api/platform/" not in url or not re.search(r"rank_list|book/list", url):
                return
            body = resp.json()
            data = body.get("data") if isinstance(body, dict) else None
            if not isinstance(data, dict):
                return
            # 始终以最近一次列表响应为准，避免切栏目后沿用上一个栏目的总数
            net_meta.clear()
            if isinstance(data.get("total"), int) and data.get("total") > 0:
                net_meta["total"] = int(data["total"])
            if isinstance(data.get("has_more"), bool):
                net_meta["hasMore"] = bool(data["has_more"])
        except Exception:  # noqa: BLE001
            pass

    try:
        page.on("response", on_resp)
    except Exception:  # noqa: BLE001
        pass


def action_auth_check(args) -> dict[str, Any]:
    profile_dir = Path(args.profile_dir).resolve()
    entry = content_entry_url(args.base_url, "drama")
    with sync_playwright() as p:
        ctx = launch_context(p, profile_dir, headless=args.headless)
        try:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            page.goto(entry, wait_until="domcontentloaded", timeout=45000)
            page.wait_for_timeout(1500)
            auth = detect_auth_and_gate(page)
            return {"ok": True, **auth}
        finally:
            ctx.close()


def action_login(args) -> dict[str, Any]:
    profile_dir = Path(args.profile_dir).resolve()
    entry = content_entry_url(args.base_url, args.content_type or "drama")
    timeout_sec = max(30, min(600, int(args.timeout or 240)))
    emit_event("login_opening", url=entry, message="正在打开独立的番茄达人中心官方浏览器窗口，请本人扫码或完成验证…")
    with sync_playwright() as p:
        ctx = launch_context(p, profile_dir, headless=False)
        try:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            page.goto(entry, wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(1500)
            # 若未登录且页面上有可见「登录 / 注册」按钮，仅帮点开扫码弹窗，登录本身完全由本人完成
            auth = detect_auth_and_gate(page)
            if not auth["loggedIn"]:
                try:
                    btn = page.locator('button:has-text("登录"), a:has-text("登录"), [data-fq-login-trigger]').first
                    if btn.count() > 0 and btn.is_visible(timeout=2000):
                        btn.click(timeout=3000)
                except Exception:  # noqa: BLE001
                    pass
                emit_event("waiting_user_login", message="等待用户本人在官方窗口完成扫码登录或安全验证…")
                deadline = time.time() + timeout_sec
                while time.time() < deadline:
                    if page.is_closed():
                        break
                    auth = detect_auth_and_gate(page)
                    if auth["loggedIn"]:
                        page.wait_for_timeout(1200)
                        break
                    page.wait_for_timeout(1500)
            return {"ok": auth["loggedIn"], **auth}
        finally:
            ctx.close()


def action_list_tasks(args) -> dict[str, Any]:
    profile_dir = Path(args.profile_dir).resolve()
    content_type = "comic" if args.content_type == "comic" else "drama"
    keyword = str(args.keyword or "").strip()
    target_page = max(1, int(args.page or 1))
    raw_filters: dict[str, Any] = {}
    if getattr(args, "filters_json", ""):
        try:
            parsed = json.loads(args.filters_json)
            if isinstance(parsed, dict):
                raw_filters = parsed
        except Exception:  # noqa: BLE001
            raw_filters = {}
    sub_tab, norm_filters = normalize_filter_params(content_type, getattr(args, "sub_tab", ""), raw_filters)

    max_items = max(1, min(LIST_MAX_ITEMS_CAP, int(getattr(args, "max_items", 0) or DEFAULT_LIST_MAX_ITEMS)))
    entry = content_entry_url(args.base_url, content_type)
    emit_event("tasks_loading", contentType=content_type, subTab=sub_tab, filters=norm_filters, keyword=keyword, page=target_page, maxItems=max_items)
    net_meta: dict[str, Any] = {}

    with sync_playwright() as p:
        ctx = launch_context(p, profile_dir, headless=args.headless)
        try:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            _attach_list_meta_listener(page, net_meta)
            page.goto(entry, wait_until="domcontentloaded", timeout=45000)
            page.wait_for_timeout(2000)
            auth = detect_auth_and_gate(page)
            if not auth["loggedIn"]:
                return {"ok": False, "code": auth["state"], "error": auth["message"], **auth}

            switch_content_tab(page, args.base_url, content_type)
            wait_for_list_settled(page, min_wait_ms=400, timeout_ms=9000)
            filters_applied = apply_filters_on_page(page, content_type, sub_tab, norm_filters)
            wait_for_list_settled(page, min_wait_ms=300, timeout_ms=9000)

            # 关键词搜索（通过官方页面可见搜索框，排除日期选择器输入框）
            if keyword:
                search_sels = (
                    '[data-fq-search-input]',
                    'input[placeholder*="书名"]',
                    'input[placeholder*="BookID"]',
                    'input[placeholder*="搜索"]',
                    '.arco-input:not([placeholder*="日期"])',
                )
                for sel in search_sels:
                    try:
                        inp = page.locator(sel).first
                        if inp.count() > 0 and inp.is_visible(timeout=1500):
                            net_meta.clear()
                            inp.fill("")
                            inp.fill(keyword)
                            search_btn = page.locator('[data-fq-search-btn], button:has-text("搜索")').first
                            if search_btn.count() > 0 and search_btn.is_visible(timeout=1000):
                                search_btn.click(timeout=3000)
                            else:
                                inp.press("Enter")
                            page.wait_for_timeout(1400)
                            break
                    except Exception:  # noqa: BLE001
                        continue

            # 翻页（通过官方页面可见分页控件）
            if target_page > 1:
                pag_clicked = False
                for sel in (
                    f'[data-fq-page="{target_page}"]',
                    f'.arco-pagination-item:has-text("{target_page}")',
                ):
                    try:
                        loc = page.locator(sel).first
                        if loc.count() > 0 and loc.is_visible(timeout=1500):
                            loc.click(timeout=3000)
                            page.wait_for_timeout(1200)
                            pag_clicked = True
                            break
                    except Exception:  # noqa: BLE001
                        continue
                if not pag_clicked:
                    for _ in range(target_page - 1):
                        nxt = page.locator('[data-fq-next-page], .arco-pagination-item-next, button:has-text("下一页")').first
                        if nxt.count() > 0 and nxt.is_visible(timeout=1000) and nxt.is_enabled():
                            nxt.click(timeout=3000)
                            page.wait_for_timeout(900)
                        else:
                            break

            wait_for_list_settled(page, min_wait_ms=200, timeout_ms=6000)
            data = load_more_tasks(page, content_type, max_items, net_meta)
            if target_page > 1:
                data["page"] = target_page
            return {
                "ok": True,
                "loggedIn": True,
                "nickname": auth.get("nickname", ""),
                "contentType": content_type,
                "subTab": sub_tab,
                "filters": norm_filters,
                "filtersApplied": filters_applied,
                "keyword": keyword,
                "url": page.url,
                **data,
            }
        finally:
            ctx.close()


def query_existing_record_on_page(page, base_url: str, content_type: str, task_id: str, drama_title: str) -> dict[str, Any] | None:
    """打开「申词记录」页面查询该剧是否已有申请记录（防重复申领 + 读取真实审核状态）。"""
    rec_url = records_entry_url(base_url, content_type)
    post_type_map: dict[int, str] = {
        1: "真人出镜",
        2: "图文",
        3: "解压TTS",
        4: "解说混剪",
        5: "meme剪辑",
        6: "AIGC",
        7: "营销号",
        8: "沙雕漫",
        9: "AI数字人",
        10: "滚屏素材",
        99: "其他",
    }
    captured_api_items: list[dict[str, Any]] = []

    def _on_response(resp) -> None:
        try:
            u = resp.url or ""
            if "/api/platform/kol/enum_config" in u:
                payload = resp.json()
                items = ((payload or {}).get("data") or {}).get("kol_alias_post_type") or []
                for it in items:
                    if isinstance(it, dict) and it.get("value") is not None and it.get("text"):
                        try:
                            post_type_map[int(it["value"])] = str(it["text"]).strip()
                        except Exception:  # noqa: BLE001
                            pass
            elif "/api/platform/promotion/plan/list" in u:
                payload = resp.json()
                plist = ((payload or {}).get("data") or {}).get("promotion_list") or []
                if isinstance(plist, list):
                    for it in plist:
                        if isinstance(it, dict):
                            captured_api_items.append(it)
        except Exception:  # noqa: BLE001
            pass

    page.on("response", _on_response)
    try:
        page.goto(rec_url, wait_until="domcontentloaded", timeout=45000)
        # 等待真实 Arco 表格或 mock 记录行渲染完成（最长约 5s，避免异步接口未回就读空）
        try:
            page.wait_for_selector(
                '[data-fq-record-task-id], tr[data-record-id], .fq-record-row, tbody tr.arco-table-tr',
                timeout=5000,
            )
        except Exception:  # noqa: BLE001
            pass
        page.wait_for_timeout(800)
        auth = detect_auth_and_gate(page)
        if not auth["loggedIn"]:
            return {"_authError": auth}

        def _extract_dom_records() -> dict[str, Any] | None:
            return page.evaluate(
                """([taskId, dramaTitle]) => {
                    const clean = (s) => String(s || '').replace(/\\u200b/g, '').trim();
                    const firstLine = (s) => clean(s).split(/\\r?\\n/).map(x => x.trim()).filter(Boolean)[0] || '';
                    const headers = Array.from(document.querySelectorAll('thead th, .arco-table-th'))
                        .map(el => clean(el.innerText))
                        .filter(Boolean);
                    const findCol = (re, excludeRe) => {
                        for (let i = 0; i < headers.length; i += 1) {
                            if (re.test(headers[i]) && (!excludeRe || !excludeRe.test(headers[i]))) return i;
                        }
                        return -1;
                    };
                    const aliasCol = findCol(/关键词|别名/, /状态/);
                    const bookCol = findCol(/书本|书籍信息|作品|剧名|短剧|漫剧/, /状态/);
                    const publishTypeCol = findCol(/发文类型|推广类型|内容类型/);
                    const statusCol = findCol(/别名状态|审核状态|申请状态|^状态$/);
                    const bookStatusCol = findCol(/书籍状态|作品状态|任务状态/);
                    const noteCol = findCol(/审核意见|驳回原因|原因|备注/);
                    const timeCol = findCol(/创建时间|申请时间|更新时间/);
                    const actionCol = findCol(/^操作$/);

                    const classifyStatus = (raw) => {
                        const s = clean(raw);
                        if (!s) return '';
                        const low = s.toLowerCase();
                        if (['approved', 'pending_review', 'rejected', 'expired', 'deleted'].includes(low)) return low;
                        if (/已删除|已撤回|已取消/.test(s)) return 'deleted';
                        if (/已获批|审核通过|已通过|生效中/.test(s)) return 'approved';
                        if (/待审核|审核中/.test(s)) return 'pending_review';
                        if (/已驳回|未通过|驳回|审核不通过|失败/.test(s)) return 'rejected';
                        if (/已失效|已过期|已下架|不可用/.test(s)) return 'expired';
                        return '';
                    };

                    const STATUS_RANK = { approved: 1, pending_review: 2, rejected: 3, expired: 4, unknown: 5, deleted: 99 };
                    const rows = Array.from(document.querySelectorAll('[data-fq-record-task-id], tr[data-record-id], .fq-record-row, tbody tr.arco-table-tr, tbody tr'));
                    const seen = new Set();
                    const candidates = [];

                    for (let idx = 0; idx < rows.length; idx += 1) {
                        const row = rows[idx];
                        if (seen.has(row) || row.closest('thead')) continue;
                        seen.add(row);
                        const ds = row.dataset || {};
                        const tds = Array.from(row.querySelectorAll('td, .arco-table-td')).map(td => clean(td.innerText));
                        const isTableRow = row.tagName === 'TR' || row.classList.contains('arco-table-tr');
                        if (isTableRow && !ds.fqRecordTaskId && !row.getAttribute('data-record-id') && tds.length === 0) continue;

                        const txt = clean(row.innerText);
                        const rTaskId = clean(ds.fqRecordTaskId);
                        const rTitle = clean(ds.fqRecordTitle);
                        const bookCell = (bookCol >= 0 && tds[bookCol]) ? tds[bookCol] : (tds.length >= 2 ? tds[1] : '');
                        const matchId = Boolean(taskId && ((rTaskId && rTaskId === taskId) || (bookCell && bookCell.includes(taskId)) || txt.includes(taskId)));
                        const matchTitle = Boolean(dramaTitle && ((rTitle && rTitle === dramaTitle) || (bookCell && bookCell.includes(dramaTitle)) || txt.includes(dramaTitle)));
                        if (!matchId && !matchTitle) continue;

                        // 从独立状态列识别状态，避免被「操作」列中的「删除」按钮文字误判
                        const nonActionText = tds.length
                            ? tds.filter((_, i) => i !== actionCol && !(actionCol < 0 && i === tds.length - 1 && /查看|删除/.test(tds[i]))).join(' ')
                            : txt;
                        const statusCell = (statusCol >= 0 && tds[statusCol]) ? tds[statusCol] : (tds.length >= 5 ? tds[4] : '');
                        let status = classifyStatus(ds.fqReviewStatus) || classifyStatus(statusCell) || classifyStatus(nonActionText) || 'unknown';

                        const bookStatusCell = (bookStatusCol >= 0 && tds[bookStatusCol]) ? tds[bookStatusCol] : (tds.length >= 6 ? tds[5] : '');
                        const bookUnavailable = Boolean(bookStatusCell && /已下架|不可用|已失效/.test(bookStatusCell));

                        // 读取别名（优先 mock data 属性，其次真实表格「关键词/别名」列）
                        let aliasName = clean(ds.fqAlias || (row.querySelector('[data-fq-alias]')?.innerText || ''));
                        if (!aliasName && tds.length) {
                            const rawAliasCell = (aliasCol >= 0 && tds[aliasCol]) ? tds[aliasCol] : (tds.length >= 5 ? tds[0] : '');
                            const candAlias = firstLine(rawAliasCell);
                            if (candAlias && candAlias !== '-' && !/^(关键词|别名|生效中|待审核|审核中|已驳回|已删除|解说混剪)$/.test(candAlias)) {
                                aliasName = candAlias;
                            }
                        }

                        // 读取发文类型（优先 mock data 属性，其次真实表格「发文类型」列，最后全文枚举匹配）
                        let publishType = clean(ds.fqPublishType || (row.querySelector('[data-fq-publish-type]')?.innerText || ''));
                        if (!publishType && tds.length) {
                            const rawPtCell = (publishTypeCol >= 0 && tds[publishTypeCol]) ? tds[publishTypeCol] : (tds.length >= 5 ? tds[3] : '');
                            const candPt = firstLine(rawPtCell);
                            if (candPt && candPt !== '-') publishType = candPt;
                        }
                        if (!publishType) {
                            const ptHit = nonActionText.match(/解说混剪|真人出镜|图文|解压TTS|meme剪辑|AIGC|营销号|沙雕漫|AI数字人|滚屏素材/);
                            if (ptHit) publishType = ptHit[0];
                        }

                        let reviewNote = clean(ds.fqReviewNote || (row.querySelector('[data-fq-review-note]')?.innerText || ''));
                        if (!reviewNote && noteCol >= 0 && tds[noteCol] && tds[noteCol] !== '-') {
                            reviewNote = tds[noteCol];
                        }
                        if (!reviewNote) {
                            if (bookUnavailable) reviewNote = `书籍状态：${bookStatusCell}`;
                            else if (status === 'approved') reviewNote = statusCell ? `平台状态：${statusCell}` : '别名审核已通过（生效中）';
                            else if (status === 'pending_review') reviewNote = statusCell ? `平台状态：${statusCell}` : '已提交申请，等待平台审核';
                            else if (status === 'rejected') reviewNote = statusCell ? `平台状态：${statusCell}` : '审核未通过';
                        }

                        const channelsRaw = ds.fqChannels || '';
                        const authorized = !bookUnavailable && (ds.fqAuthorized === 'true' || status === 'approved');
                        const updatedAt = clean(ds.fqUpdatedAt) || (timeCol >= 0 && tds[timeCol] ? tds[timeCol] : '');

                        candidates.push({
                            rank: STATUS_RANK[status] || 50,
                            idx,
                            rec: {
                                applicationId: clean(ds.fqApplicationId || row.getAttribute('data-record-id') || ''),
                                taskId: rTaskId || taskId,
                                title: rTitle || firstLine(bookCell) || dramaTitle,
                                aliasName,
                                publishType,
                                status: bookUnavailable && status === 'approved' ? 'expired' : status,
                                reviewNote,
                                authorized,
                                channels: channelsRaw ? channelsRaw.split(',').map(s => s.trim()).filter(Boolean) : [],
                                downloadReady: !bookUnavailable && (ds.fqDownloadReady === 'true' || status === 'approved'),
                                updatedAt
                            }
                        });
                    }

                    const active = candidates.filter(c => c.rec.status !== 'deleted');
                    if (!active.length) return null;
                    active.sort((a, b) => (a.rank - b.rank) || (a.idx - b.idx));
                    return active[0].rec;
                }""",
                [task_id, drama_title],
            )

        def _enrich_or_fallback_from_api(dom_rec: dict[str, Any] | None) -> dict[str, Any] | None:
            if not captured_api_items:
                return dom_rec
            tid = str(task_id or "").strip()
            dtitle = str(drama_title or "").strip()
            matched_api = []
            for it in captured_api_items:
                bid = str(it.get("book_id") or "").strip()
                bname = str(it.get("book_name") or "").strip()
                if (tid and bid == tid) or (dtitle and bname == dtitle):
                    matched_api.append(it)
            if not matched_api:
                return dom_rec

            if dom_rec:
                target_alias = str(dom_rec.get("aliasName") or "").strip()
                best = None
                if target_alias:
                    best = next((x for x in matched_api if str(x.get("alias_name") or "").strip() == target_alias), None)
                if not best:
                    # 优先选 alias_status == 1（生效中）的记录
                    best = next((x for x in matched_api if x.get("alias_status") == 1), None) or matched_api[0]
                if not dom_rec.get("applicationId") and best.get("alias_id"):
                    dom_rec["applicationId"] = str(best.get("alias_id"))
                if not dom_rec.get("aliasName") and best.get("alias_name"):
                    dom_rec["aliasName"] = str(best.get("alias_name")).strip()
                if not dom_rec.get("publishType") and best.get("alias_post_type") is not None:
                    try:
                        dom_rec["publishType"] = post_type_map.get(int(best["alias_post_type"]), "")
                    except Exception:  # noqa: BLE001
                        pass
                if not dom_rec.get("reviewNote") and best.get("audit_reason"):
                    dom_rec["reviewNote"] = str(best.get("audit_reason")).strip()
                if not dom_rec.get("updatedAt") and best.get("create_time"):
                    dom_rec["updatedAt"] = str(best.get("create_time")).strip()
                return dom_rec

            # 若 DOM 尚未渲染行，兜底从被动捕获的官方 promotion_list 中读取（仅采用已知非删除状态）
            active_api = [x for x in matched_api if x.get("alias_status") in (0, 1, 2)]
            if not active_api:
                return None
            best = next((x for x in active_api if x.get("alias_status") == 1), None) or active_api[0]
            st_code = best.get("alias_status")
            status = "approved" if st_code == 1 else ("pending_review" if st_code == 0 else "rejected")
            pt_val = best.get("alias_post_type")
            pt_str = ""
            if pt_val is not None:
                try:
                    pt_str = post_type_map.get(int(pt_val), "")
                except Exception:  # noqa: BLE001
                    pt_str = ""
            book_ok = best.get("book_status") in (None, 1)
            return {
                "applicationId": str(best.get("alias_id") or ""),
                "taskId": str(best.get("book_id") or tid),
                "title": str(best.get("book_name") or dtitle),
                "aliasName": str(best.get("alias_name") or "").strip(),
                "publishType": pt_str,
                "status": status if book_ok else "expired",
                "reviewNote": str(best.get("audit_reason") or ("平台状态：生效中" if status == "approved" else "")),
                "authorized": bool(book_ok and status == "approved"),
                "channels": [],
                "downloadReady": bool(book_ok and status == "approved"),
                "updatedAt": str(best.get("create_time") or ""),
            }

        found = _enrich_or_fallback_from_api(_extract_dom_records())
        if found:
            return found

        # 若第 1 页未命中，尝试在「申词记录」页自带搜索框按剧名/ID做一次只读查询
        search_term = str(drama_title or task_id or "").strip()
        if search_term:
            for sel in (
                'input[placeholder*="书名"]',
                'input[placeholder*="BookID"]',
                'input[placeholder*="关键词"]',
                'input[placeholder*="书籍"]',
                'input[placeholder*="搜索"]',
            ):
                try:
                    inp = page.locator(sel).first
                    if inp.count() > 0 and inp.is_visible(timeout=1200):
                        inp.fill(search_term)
                        inp.press("Enter")
                        page.wait_for_timeout(1500)
                        found = _enrich_or_fallback_from_api(_extract_dom_records())
                        if found:
                            return found
                        break
                except Exception:  # noqa: BLE001
                    continue
        return None
    finally:
        try:
            page.remove_listener("response", _on_response)
        except Exception:  # noqa: BLE001
            pass


def open_task_detail_or_modal(page, base_url: str, content_type: str, task_id: str, drama_title: str, detail_url: str = "") -> bool:
    if detail_url:
        page.goto(build_url(base_url, detail_url), wait_until="domcontentloaded", timeout=45000)
        page.wait_for_timeout(1200)
        return True
    entry = content_entry_url(base_url, content_type)
    page.goto(entry, wait_until="domcontentloaded", timeout=45000)
    page.wait_for_timeout(1200)
    switch_content_tab(page, base_url, content_type)
    # 尝试直接按 task_id 点击对应卡片/行的「别名推广 / 去推广 / 申请别名」按钮
    for sel in (
        f'[data-fq-task-id="{task_id}"] [data-fq-open-apply]',
        f'[data-fq-task-id="{task_id}"] button',
        f'[data-fq-task-id="{task_id}"] a',
    ):
        try:
            loc = page.locator(sel).first
            if loc.count() > 0 and loc.is_visible(timeout=2000):
                loc.click(timeout=5000)
                page.wait_for_timeout(1000)
                return True
        except Exception:  # noqa: BLE001
            continue
    # 榜单没有搜索框。进入全部内容，按完整 BookID 搜索并核对弹窗。
    if task_id.isdigit():
        try:
            tab = page.get_by_text("全部内容", exact=True).first
            tab.wait_for(state="visible", timeout=8000)
            tab.click(timeout=3500)
            inp = page.locator('input[placeholder*="BookID"]:visible, input[placeholder*="剧名"]:visible').first
            inp.fill(task_id, timeout=6000)
            inp.press("Enter")
            page.get_by_text("搜索结果", exact=True).first.wait_for(timeout=8000)
            if drama_title:
                page.get_by_text(drama_title, exact=True).first.wait_for(timeout=5000)
            btn = page.get_by_text("别名推广", exact=True)
            if btn.count() != 1:
                return False
            btn.click(timeout=4000)
            page.locator('input[placeholder*="别名"]:visible').first.wait_for(timeout=5000)
            page.get_by_text(re.compile(r"[(（]" + re.escape(task_id) + r"[)）]")).first.wait_for(timeout=3000)
            return True
        except Exception:
            return False
    return False


def extract_task_rules_from_dom(page) -> dict[str, Any]:
    return page.evaluate(
        """() => {
            const root = document.querySelector('[data-fq-apply-panel]')
                || document.querySelector('.arco-modal')
                || document.querySelector('main')
                || document.body;
            const ds = root?.dataset || {};
            const text = (root?.innerText || '').trim();
            const minLen = Number(ds.fqMinLen || (text.match(/(\\d+)\\s*[-~至到]\\s*(\\d+)\\s*个?(?:汉字|字)/)?.[1]) || 4);
            const maxLen = Number(ds.fqMaxLen || (text.match(/(\\d+)\\s*[-~至到]\\s*(\\d+)\\s*个?(?:汉字|字)/)?.[2]) || 8);
            const forbiddenRaw = ds.fqForbidden || '';
            const forbiddenWords = forbiddenRaw ? forbiddenRaw.split(/[,，、;；]/).map(s => s.trim()).filter(Boolean) : [];
            const ruleText = (root.querySelector('[data-fq-rule-text]')?.innerText || '').trim()
                || `建议使用 ${minLen}-${maxLen} 个常见汉字，简短易搜，不含禁用词与原剧名。`;

            // 读取发文类型选项
            const ptOptions = [];
            const ptSelect = root.querySelector('select[data-fq-publish-type], select[name="publishType"]');
            if (ptSelect) {
                for (const opt of Array.from(ptSelect.options)) {
                    ptOptions.push({ value: opt.value, label: (opt.textContent || '').trim(), disabled: opt.disabled });
                }
            } else {
                const radios = Array.from(root.querySelectorAll('[data-fq-publish-type-option], input[name="publishType"]'));
                for (const r of radios) {
                    const label = (r.getAttribute('data-label') || r.closest('label')?.innerText || r.value || '').trim();
                    ptOptions.push({ value: r.value || label, label, disabled: !!r.disabled });
                }
            }

            // 读取渠道选项
            const channels = Array.from(root.querySelectorAll('[data-fq-channel-option], input[name="channel"]'))
                .map(el => (el.getAttribute('data-channel') || el.value || el.closest('label')?.innerText || '').trim())
                .filter(Boolean);

            // 读取剧集列表
            const episodes = Array.from(root.querySelectorAll('[data-fq-episode-no]')).map(el => ({
                no: Number(el.getAttribute('data-fq-episode-no')),
                title: el.getAttribute('data-fq-episode-title') || `第${el.getAttribute('data-fq-episode-no')}集`,
                durationSec: Number(el.getAttribute('data-fq-episode-duration') || 0),
                downloadUrl: el.getAttribute('data-fq-download-url') || '',
                sizeBytes: Number(el.getAttribute('data-fq-size-bytes') || 0)
            })).filter(ep => Number.isFinite(ep.no) && ep.no > 0);

            const permissionDenied = ds.fqPermissionDenied === 'true' || /权限不足|暂无.{0,8}推广权限|未开通推广资格/.test(text);
            const permissionReason = ds.fqPermissionReason
                || (permissionDenied ? ((root.querySelector('[data-fq-permission-reason]')?.innerText || '').trim() || '当前账号无此任务推广权限') : '');
            const supportsHunjian = ptOptions.length
                ? ptOptions.some(o => !o.disabled && (o.label.includes('解说混剪') || o.value.includes('解说混剪')))
                : ds.fqAllowHunjian !== 'false';

            return {
                minLength: minLen,
                maxLength: maxLen,
                forbiddenWords,
                ruleText,
                publishTypeOptions: ptOptions,
                supportsJieshuoHunjian: supportsHunjian,
                channels: channels.length ? channels : ['抖音', '微信视频号', '快手', '小红书'],
                episodes,
                permissionDenied,
                permissionReason
            };
        }"""
    )


def action_inspect_task(args) -> dict[str, Any]:
    profile_dir = Path(args.profile_dir).resolve()
    content_type = "comic" if args.content_type == "comic" else "drama"
    with sync_playwright() as p:
        ctx = launch_context(p, profile_dir, headless=args.headless)
        try:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            existing = query_existing_record_on_page(page, args.base_url, content_type, args.task_id, args.drama_title)
            if isinstance(existing, dict) and existing.get("_authError"):
                auth = existing["_authError"]
                return {"ok": False, "code": auth["state"], "error": auth["message"], **auth}

            opened = open_task_detail_or_modal(page, args.base_url, content_type, args.task_id, args.drama_title, args.detail_url or "")
            auth = detect_auth_and_gate(page)
            if not auth["loggedIn"]:
                return {"ok": False, "code": auth["state"], "error": auth["message"], **auth}

            rules = extract_task_rules_from_dom(page) if opened else {}
            return {
                "ok": True,
                "loggedIn": True,
                "opened": opened,
                "taskId": args.task_id,
                "dramaTitle": args.drama_title,
                "contentType": content_type,
                "rules": rules,
                "existingApplication": existing,
                "url": page.url,
            }
        finally:
            ctx.close()


def select_and_confirm_publish_type(page, wanted: str = REQUIRED_PUBLISH_TYPE) -> tuple[bool, str, str]:
    """在官方页面可见控件中明确选择「解说混剪」，并回读 DOM 实际值确认。"""
    # 1) 原生 select
    sel = page.locator('select[data-fq-publish-type], select[name="publishType"]').first
    if sel.count() > 0 and sel.is_visible(timeout=2000):
        opt_info = page.evaluate(
            """(wanted) => {
                const s = document.querySelector('select[data-fq-publish-type], select[name="publishType"]');
                if (!s) return { found: false, disabled: false, value: '' };
                const opts = Array.from(s.options);
                const match = opts.find(o => (o.textContent || '').trim().includes(wanted) || o.value.includes(wanted));
                if (!match) return { found: false, disabled: false, value: '', options: opts.map(o => o.textContent.trim()) };
                return { found: true, disabled: !!match.disabled, value: match.value, label: (match.textContent || '').trim() };
            }""",
            wanted,
        )
        if not opt_info.get("found") or opt_info.get("disabled"):
            return False, "", f"页面发文类型不支持「{wanted}」（可用项：{', '.join(opt_info.get('options') or []) or '无'}）"
        sel.select_option(value=opt_info["value"])
        page.wait_for_timeout(300)
        readback = page.evaluate(
            """() => {
                const s = document.querySelector('select[data-fq-publish-type], select[name="publishType"]');
                if (!s) return '';
                const opt = s.options[s.selectedIndex];
                return opt ? (opt.textContent || opt.value || '').trim() : '';
            }"""
        )
        ok = wanted in str(readback)
        return ok, str(readback), "" if ok else f"回读发文类型为「{readback}」，与「{wanted}」不符"

    # 2) Radio / Button / Arco Select 控件
    radio = page.locator(f'input[name="publishType"][value*="{wanted}"], [data-fq-publish-type-option="{wanted}"]').first
    if radio.count() > 0:
        if radio.is_disabled():
            return False, "", f"当前任务禁止选择「{wanted}」发文类型"
        radio.click(timeout=3000)
        page.wait_for_timeout(300)
        readback = page.evaluate(
            """() => {
                const checked = document.querySelector('input[name="publishType"]:checked');
                if (checked) return (checked.getAttribute('data-label') || checked.closest('label')?.innerText || checked.value || '').trim();
                const active = document.querySelector('[data-fq-publish-type-option][aria-checked="true"], [data-fq-publish-type-option].active');
                return active ? (active.innerText || '').trim() : '';
            }"""
        )
        ok = wanted in str(readback)
        return ok, str(readback), "" if ok else f"回读发文类型为「{readback}」，与「{wanted}」不符"

    # 3) Arco Select 下拉兜底
    arco_trigger = page.locator('[data-fq-publish-type-trigger], .arco-select:has-text("发文类型"), .arco-select').first
    form_select = page.locator('.arco-select:has(input[placeholder*="发文"]):visible').first
    if form_select.count():
        arco_trigger = form_select
    if arco_trigger.count() > 0 and arco_trigger.is_visible(timeout=1500):
        arco_trigger.click(timeout=3000)
        page.wait_for_timeout(400)
        opt = page.locator(f'.arco-select-option:has-text("{wanted}"), [role="option"]:has-text("{wanted}")').first
        if opt.count() == 0 or opt.is_disabled():
            return False, "", f"下拉列表中不存在或禁用了「{wanted}」"
        opt.click(timeout=3000)
        page.wait_for_timeout(300)
        readback = (arco_trigger.inner_text() or "").strip()
        ok = wanted in readback
        return ok, readback, "" if ok else f"回读发文类型为「{readback}」，与「{wanted}」不符"

    return False, "", "页面未找到可见的「发文类型」控件，无法确认「解说混剪」"


def _find_alias_input(page):
    """定位可见的「填写别名」输入框：优先当前可见弹窗/申请面板内，避免误填搜索框或隐藏控件。"""
    scopes = []
    for sel in ('[data-fq-apply-panel]:visible', '.arco-modal:visible', '[role="dialog"]:visible'):
        try:
            loc = page.locator(sel)
            for i in range(min(loc.count(), 4)):
                cand = loc.nth(i)
                if cand.is_visible():
                    scopes.append(cand)
        except Exception:  # noqa: BLE001
            continue
    scopes.append(page)
    selectors = (
        '[data-fq-alias-input]',
        'input[name="alias"]',
        'input[placeholder*="填写别名"]',
        'input[placeholder*="别名"]',
        'input[placeholder*="推广词"]',
    )
    for scope in scopes:
        for sel in selectors:
            try:
                loc = scope.locator(sel)
                for i in range(min(loc.count(), 8)):
                    cand = loc.nth(i)
                    if not cand.is_visible():
                        continue
                    meta = str(cand.evaluate(
                        "el => ((el.getAttribute('placeholder') || '') + ' ' + (el.getAttribute('name') || '') + ' ' + (el.id || ''))"
                    ) or '')
                    if '搜索' in meta or 'search' in meta.lower():
                        continue
                    return cand
            except Exception:  # noqa: BLE001
                continue
    return None


def _read_alias_validation_in_modal(page) -> str:
    """只读取当前可见申请弹窗/面板内的别名校验提示，避免误读页面其它位置残留文案。"""
    try:
        return str(page.evaluate(
            """() => {
                const roots = Array.from(document.querySelectorAll('.arco-modal, [role="dialog"], [data-fq-apply-panel]'))
                    .filter((el) => {
                        try {
                            const r = el.getBoundingClientRect();
                            return r.width > 0 && r.height > 0;
                        } catch (e) { return false; }
                    });
                const scopes = roots.length ? roots : [document];
                for (const root of scopes) {
                    const el = root.querySelector('[data-fq-alias-error], .fq-alias-error, .arco-form-message, .arco-input-error');
                    if (!el) continue;
                    const t = (el.innerText || el.getAttribute('title') || '').trim();
                    if (t) return t;
                }
                return '';
            }"""
        ) or '').strip()
    except Exception:  # noqa: BLE001
        return ''


def _fill_alias_and_verify(page, alias_name: str, base_url: str = "") -> tuple[bool, str, list[dict[str, Any]]]:
    """React/Arco 弹窗稳定填入别名并多次回读确认（避免刚打开弹窗时的延迟重渲染把输入清空）。"""
    attempts: list[dict[str, Any]] = []
    last_val = ""
    alias_inp = _find_alias_input(page)
    if alias_inp is None:
        return False, "", [{"attempt": 0, "error": "alias_input_missing"}]
    for attempt in range(1, 4):
        try:
            alias_inp = _find_alias_input(page) or alias_inp
            alias_inp.scroll_into_view_if_needed(timeout=2000)
            alias_inp.click(timeout=3000)
            try:
                alias_inp.press("Control+A")
                alias_inp.press("Backspace")
            except Exception:  # noqa: BLE001
                pass
            alias_inp.fill("")
            page.wait_for_timeout(120 if base_url else 220)
            alias_inp.fill(alias_name)
            alias_inp.evaluate("el => el.dispatchEvent(new Event('input', { bubbles: true }))")
            alias_inp.evaluate("el => el.dispatchEvent(new Event('change', { bubbles: true }))")
            alias_inp.evaluate("el => el.blur()")
            page.wait_for_timeout(550 if base_url else 750)
            alias_inp = _find_alias_input(page) or alias_inp
            v1 = (alias_inp.input_value() or "").strip()
            page.wait_for_timeout(450 if base_url else 650)
            alias_inp = _find_alias_input(page) or alias_inp
            v2 = (alias_inp.input_value() or "").strip()
            attempts.append({"attempt": attempt, "readback1": v1, "readback2": v2})
            last_val = v2 or v1
            if v1 == alias_name and v2 == alias_name:
                return True, v2, attempts
        except Exception as exc:  # noqa: BLE001
            attempts.append({"attempt": attempt, "error": str(exc)[:120]})
            page.wait_for_timeout(350)
            alias_inp = _find_alias_input(page) or alias_inp
    return False, last_val, attempts


def extract_platform_rejection(receipt: dict[str, Any] | None, fallback_msg: str = "") -> dict[str, Any]:
    """解析平台 create 接口拒绝响应：合并 message 与 data.reason，识别“本书暂不支持申请新别名”等明确限制。"""
    rec = receipt if isinstance(receipt, dict) else {}
    data = rec.get("data") if isinstance(rec.get("data"), dict) else {}
    reasons: list[str] = []
    raw_reason = data.get("reason") if isinstance(data, dict) else None
    if isinstance(raw_reason, str):
        if raw_reason.strip():
            reasons.append(raw_reason.strip())
    elif isinstance(raw_reason, list):
        for item in raw_reason:
            text = str(item or "").strip()
            if text and text not in reasons:
                reasons.append(text)
    base_msg = str(rec.get("message") or rec.get("msg") or fallback_msg or "").strip()
    code = rec.get("code")
    if not base_msg and code is not None:
        base_msg = f"平台拒绝申请（{code}）"
    full_msg = base_msg
    for reason in reasons:
        if reason and reason not in full_msg:
            full_msg = f"{full_msg}（{reason}）" if full_msg else reason
    unsupported = any("暂不支持申请新别名" in r for r in reasons) or "暂不支持申请新别名" in full_msg
    same_book_conflict = any("已有相同书名存在" in r for r in reasons) or "已有相同书名存在" in full_msg
    already_taken = any(re.search(r"已被他人申请|已被使用|已被占用|已被申请", r) for r in reasons) or bool(re.search(r"已被他人申请|已被使用|已被占用|已被申请", full_msg))
    name_conflict = same_book_conflict or already_taken
    return {
        "code": code,
        "message": base_msg,
        "reasons": reasons,
        "fullMessage": full_msg,
        "aliasUnsupported": unsupported,
        "aliasNameConflict": name_conflict,
        "conflictKind": "same_book_title" if same_book_conflict else ("already_taken" if already_taken else ""),
    }


def action_apply_alias(args) -> dict[str, Any]:
    profile_dir = Path(args.profile_dir).resolve()
    content_type = "comic" if args.content_type == "comic" else "drama"
    alias_name = str(args.alias_name or "").strip()
    channels = [c.strip() for c in str(args.channels or "").split(",") if c.strip()]
    episodes = [int(x) for x in str(args.episodes or "").split(",") if x.strip().isdigit()]
    do_submit = bool(args.submit)

    if not alias_name:
        return {"ok": False, "code": "alias_missing", "error": "缺少待申请的别名"}

    with sync_playwright() as p:
        ctx = launch_context(p, profile_dir, headless=args.headless)
        try:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()

            # 1) 强制先查询已有申词记录，防止重复点击或重启恢复导致重复申领
            emit_event("apply_checking_existing", taskId=args.task_id)
            existing = query_existing_record_on_page(page, args.base_url, content_type, args.task_id, args.drama_title)
            if isinstance(existing, dict) and existing.get("_authError"):
                auth = existing["_authError"]
                return {"ok": False, "code": auth["state"], "error": auth["message"], **auth}
            if existing and existing.get("status") in ("approved", "pending_review"):
                return {
                    "ok": True,
                    "alreadyApplied": True,
                    "taskId": args.task_id,
                    "applicationId": existing.get("applicationId", ""),
                    "aliasName": existing.get("aliasName") or "",
                    "publishType": existing.get("publishType") or "",
                    "publishTypeConfirmed": REQUIRED_PUBLISH_TYPE in str(existing.get("publishType") or ""),
                    "status": existing["status"],
                    "authorized": bool(existing.get("authorized")),
                    "reviewNote": existing.get("reviewNote") or "已存在申词记录，已跳过重复申领",
                    "channels": existing.get("channels") or channels,
                }

            # 2) 打开目标任务的申请表单
            emit_event("apply_opening_form", taskId=args.task_id, aliasName=alias_name)
            opened = open_task_detail_or_modal(page, args.base_url, content_type, args.task_id, args.drama_title, args.detail_url or "")
            auth = detect_auth_and_gate(page)
            if not auth["loggedIn"]:
                return {"ok": False, "code": auth["state"], "error": auth["message"], **auth}
            if not opened:
                return {"ok": False, "code": "task_not_found", "error": f"未能在内容库页面打开任务「{args.drama_title or args.task_id}」"}

            rules = extract_task_rules_from_dom(page)
            if rules.get("permissionDenied"):
                return {
                    "ok": False,
                    "code": "permission_denied",
                    "status": "permission_denied",
                    "error": rules.get("permissionReason") or "账号权限不足，无法申领该任务别名",
                    "rules": rules,
                }

            # 3) 明确选择「解说混剪」并回读确认
            emit_event("apply_selecting_publish_type", publishType=REQUIRED_PUBLISH_TYPE)
            pt_ok, pt_readback, pt_err = select_and_confirm_publish_type(page, REQUIRED_PUBLISH_TYPE)
            if not pt_ok:
                return {
                    "ok": False,
                    "code": "publish_type_unavailable",
                    "status": "not_allowed",
                    "publishTypeConfirmed": False,
                    "publishTypeReadback": pt_readback,
                    "error": pt_err or "当前任务不支持「解说混剪」发文类型，已阻止提交",
                    "rules": rules,
                }

            # 4) 勾选渠道与剧集（若页面提供对应可见控件）
            if channels:
                for ch in channels:
                    try:
                        cb = page.locator(f'input[name="channel"][value="{ch}"], [data-fq-channel-option="{ch}"]').first
                        if cb.count() > 0 and not cb.is_checked():
                            cb.check(timeout=1500)
                    except Exception:  # noqa: BLE001
                        pass
            if episodes:
                try:
                    ep_inp = page.locator('[data-fq-episode-range-input]').first
                    if ep_inp.count() > 0 and ep_inp.is_visible(timeout=1000):
                        ep_inp.fill(",".join(str(x) for x in episodes))
                except Exception:  # noqa: BLE001
                    pass

            # 5) 填入别名并触发页面查重/校验（多次回读，防止弹窗延迟重渲染把输入重置）
            emit_event("apply_filling_alias", aliasName=alias_name)
            alias_inp = _find_alias_input(page)
            if alias_inp is None:
                return {"ok": False, "code": "alias_input_missing", "error": "页面未找到可见的别名输入框"}
            page.wait_for_timeout(200 if args.base_url else 350)
            fill_ok, filled_readback, fill_attempts = _fill_alias_and_verify(page, alias_name, args.base_url or "")
            # 若有显式「校验/查重」按钮，点一下以读取页面校验结果
            check_btn = page.locator('[data-fq-check-alias-btn], button:has-text("查重"), button:has-text("校验")').first
            if check_btn.count() > 0 and check_btn.is_visible(timeout=800):
                check_btn.click(timeout=3000)
                page.wait_for_timeout(600 if args.base_url else 900)
            else:
                page.wait_for_timeout(250 if args.base_url else 450)

            validation_msg = _read_alias_validation_in_modal(page)
            if validation_msg:
                is_dup = bool(re.search(r"重名|已被占用|已存在|重复", validation_msg))
                return {
                    "ok": False,
                    "code": "duplicate_alias" if is_dup else "alias_invalid",
                    "status": "duplicate_alias" if is_dup else "alias_invalid",
                    "aliasName": filled_readback or alias_name,
                    "publishType": pt_readback,
                    "publishTypeConfirmed": True,
                    "pageMessage": validation_msg,
                    "error": validation_msg,
                    "expectedAlias": alias_name,
                    "pageAliasReadback": filled_readback,
                    "fillAttempts": fill_attempts,
                }

            if not fill_ok or not filled_readback or filled_readback != alias_name:
                return {
                    "ok": False,
                    "code": "alias_mismatch",
                    "error": f"页面别名与填写内容不一致（期望「{alias_name}」，页面回读「{filled_readback or '空'}」），已停止提交",
                    "expectedAlias": alias_name,
                    "pageAliasReadback": filled_readback,
                    "fillAttempts": fill_attempts,
                }
            if not do_submit:
                ready = page.locator('[data-fq-submit-apply]:visible, button:has-text("提交"):visible').first
                if not ready.count() or not ready.is_enabled():
                    return {"ok": False, "error": "提交按钮不可用"}
                return {
                    "ok": True,
                    "submitted": False,
                    "status": "prefilled",
                    "aliasName": filled_readback or alias_name,
                    "publishType": pt_readback,
                    "publishTypeConfirmed": True,
                    "fillAttempts": fill_attempts,
                    "message": "已完成填表与页面校验（未提交）",
                }

            # 6) 用户显式发起提交
            emit_event("apply_submitting", taskId=args.task_id, aliasName=alias_name, publishType=pt_readback)
            submit_btn = page.locator(
                '[data-fq-submit-apply]:visible, button:has-text("提交申请"):visible, button:has-text("确认申请"):visible, button:has-text("提交"):visible'
            ).first
            if submit_btn.count() == 0 or not submit_btn.is_visible(timeout=2000):
                return {"ok": False, "code": "submit_button_missing", "error": "未找到可见的提交申请按钮"}
            if submit_btn.is_disabled():
                return {"ok": False, "code": "submit_disabled", "error": "页面提交按钮处于禁用状态，请检查任务权限或别名校验"}

            receipts = []
            def capture_create(response):
                if response.request.method == "POST" and response.url.split("?")[0].startswith("https://kol.fanqieopen.com/api/platform/promotion/plan/create/"):
                    receipts.append(response)
            page.on("response", capture_create)
            receipt = {}
            try:
                submit_btn.click(timeout=5000)
                for _ in range(60):
                    page.wait_for_timeout(200)
                    if receipts or page.locator("[data-fq-apply-result], .arco-message-error:visible").count():
                        break
                if receipts:
                    try:
                        payload = receipts[0].json()
                        if isinstance(payload, dict) and receipts[0].ok:
                            receipt = payload
                    except Exception:
                        pass
            finally:
                page.remove_listener("response", capture_create)

            # 7) 读取页面真实返回结果
            outcome = page.evaluate(
                """() => {
                    const box = document.querySelector('[data-fq-apply-result]');
                    if (box) {
                        const ds = box.dataset || {};
                        return {
                            status: ds.fqResultStatus || '',
                            code: ds.fqResultCode || '',
                            applicationId: ds.fqApplicationId || '',
                            message: (box.innerText || '').trim(),
                            authorized: ds.fqAuthorized === 'true'
                        };
                    }
                    const errEl = document.querySelector('[data-fq-alias-error], .arco-message-error, .arco-form-message');
                    if (errEl && (errEl.innerText || '').trim()) {
                        return { status: 'error', code: '', applicationId: '', message: errEl.innerText.trim(), authorized: false };
                    }
                    const okEl = document.querySelector('.arco-message-success, [role="alert"]');
                    return { status: '', code: '', applicationId: '', message: okEl ? okEl.innerText.trim() : '', authorized: false };
                }"""
            )
            msg = str(outcome.get("message") or "")
            raw_status = str(outcome.get("status") or "").lower()
            raw_code = str(outcome.get("code") or "").lower()

            if str(receipt.get("code")) == "0":
                return {"ok": True, "submitted": True, "alreadyApplied": False, "taskId": args.task_id,
                        "aliasName": filled_readback, "publishType": pt_readback, "publishTypeConfirmed": True,
                        "fillAttempts": fill_attempts,
                        "channels": channels, "status": "pending_review", "authorized": False,
                        "reviewNote": "平台已受理申请，等待审核结果。可点击刷新真实审核状态。"}
            rejection = extract_platform_rejection(receipt, msg)
            if receipt.get("code") is not None:
                msg = rejection["fullMessage"] or msg or f"平台拒绝申请（{receipt['code']}）"
                raw_status = "error"
            if raw_status in ("duplicate_alias", "duplicate") or raw_code == "duplicate_alias" or re.search(r"重名|已被占用|已存在", msg):
                return {
                    "ok": False,
                    "code": "duplicate_alias",
                    "status": "duplicate_alias",
                    "aliasName": filled_readback or alias_name,
                    "publishType": pt_readback,
                    "publishTypeConfirmed": True,
                    "pageMessage": msg or "别名重名，请更换其他常用字别名",
                    "error": msg or "别名重名，请更换其他常用字别名",
                }
            if raw_status == "permission_denied" or raw_code == "permission_denied" or re.search(r"权限不足|无权限", msg):
                return {
                    "ok": False,
                    "code": "permission_denied",
                    "status": "permission_denied",
                    "aliasName": filled_readback or alias_name,
                    "publishType": pt_readback,
                    "publishTypeConfirmed": True,
                    "error": msg or "账号权限不足，无法申请该任务",
                }
            if raw_status == "not_allowed" or raw_code == "publish_type_unavailable" or re.search(r"不支持.*解说混剪|不允许该类型", msg):
                return {
                    "ok": False,
                    "code": "publish_type_unavailable",
                    "status": "not_allowed",
                    "publishType": pt_readback,
                    "publishTypeConfirmed": False,
                    "error": msg or "当前任务不允许「解说混剪」发文类型",
                }

            if rejection.get("aliasUnsupported"):
                return {
                    "ok": False,
                    "status": "alias_unsupported",
                    "code": "task_alias_unsupported",
                    "aliasName": filled_readback or alias_name,
                    "publishType": pt_readback,
                    "publishTypeConfirmed": True,
                    "platformCode": rejection.get("code"),
                    "platformMessage": rejection.get("message") or "",
                    "platformReasons": rejection.get("reasons") or [],
                    "pageMessage": msg or rejection.get("fullMessage") or "",
                    "error": f"平台拒绝：{rejection.get('fullMessage') or msg or '本书暂不支持申请新别名'}",
                }
            if rejection.get("aliasNameConflict"):
                conflict_alias = filled_readback or alias_name
                reason_text = "；".join(rejection.get("reasons") or [])
                if rejection.get("conflictKind") == "same_book_title":
                    conflict_desc = f"与平台已有书名重名（{reason_text or '已有相同书名存在'}）"
                else:
                    conflict_desc = f"已被他人申请/使用（{reason_text or '该别名已被他人申请'}）"
                msg_text = f"别名「{conflict_alias}」{conflict_desc}，请更换别名后重试"
                return {
                    "ok": False,
                    "status": "duplicate_alias",
                    "code": "duplicate_alias",
                    "aliasName": conflict_alias,
                    "publishType": pt_readback,
                    "publishTypeConfirmed": True,
                    "platformCode": rejection.get("code"),
                    "platformMessage": rejection.get("message") or "",
                    "platformReasons": rejection.get("reasons") or [],
                    "pageMessage": msg_text,
                    "error": msg_text,
                }
            if raw_status == "error":
                return {
                    "ok": False,
                    "status": "apply_failed",
                    "code": "apply_failed",
                    "error": msg or "平台未受理申请",
                    "platformCode": rejection.get("code"),
                    "platformMessage": rejection.get("message") or "",
                    "platformReasons": rejection.get("reasons") or [],
                }
            # 8) 回读「申词记录」确认真实审核状态（绝不假装获批）
            verified_rec = query_existing_record_on_page(page, args.base_url, content_type, args.task_id, args.drama_title)
            if verified_rec and verified_rec.get("_authError"):
                auth = verified_rec["_authError"]
                return {"ok": False, "code": auth["state"], "status": "unconfirmed", "error": auth["message"], "aliasName": alias_name}
            rec = verified_rec or {}
            expected = (filled_readback or alias_name).strip()
            actual = str(rec.get("aliasName") or "").strip()
            final_status = rec.get("status")
            if actual != expected or final_status not in ("approved", "pending_review", "rejected"):
                note = "未查到与本次别名匹配的有效申词记录。请先刷新审核状态并核对达人中心，避免重复提交。"
                return {"ok": False, "code": "submission_unconfirmed", "status": "unconfirmed",
                        "authorized": False, "aliasName": expected, "error": (msg + " " + note).strip()}
            return {**rec, "ok": final_status != "rejected", "submitted": True,
                    "alreadyApplied": False, "taskId": args.task_id, "publishType": rec.get("publishType") or pt_readback,
                    "publishTypeConfirmed": True, "authorized": bool(rec.get("authorized")) and final_status == "approved",
                    "channels": rec.get("channels") or channels,
                    "error": (rec.get("reviewNote") or "平台已驳回") if final_status == "rejected" else ""}
        finally:
            ctx.close()


def action_query_status(args) -> dict[str, Any]:
    profile_dir = Path(args.profile_dir).resolve()
    content_type = "comic" if args.content_type == "comic" else "drama"
    with sync_playwright() as p:
        ctx = launch_context(p, profile_dir, headless=args.headless)
        try:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            rec = query_existing_record_on_page(page, args.base_url, content_type, args.task_id, args.drama_title)
            if isinstance(rec, dict) and rec.get("_authError"):
                auth = rec["_authError"]
                return {"ok": False, "code": auth["state"], "error": auth["message"], **auth}
            if not rec:
                return {
                    "ok": True,
                    "found": False,
                    "status": "not_applied",
                    "authorized": False,
                    "reviewNote": "申词记录中未查到该任务的申请记录",
                }
            return {"ok": True, "found": True, **rec}
        finally:
            ctx.close()


def _open_real_book_detail_and_capture(page, base_url: str, content_type: str, task_id: str, drama_title: str) -> tuple[bool, dict[str, Any]]:
    """打开真实番茄达人中心作品详情页，并只读采集官方章节接口中的 item_id/可下载集数/下载类型。"""
    captured: dict[str, Any] = {"chapters": [], "chapter_total": 0, "download_limit": 0, "download_type": 0}
    task_id_str = str(task_id or "").strip()

    def on_response(resp) -> None:
        try:
            u = resp.url or ""
            if "/api/platform/content/chapter/list" not in u and "/api/platform/content/book/list/by_conf" not in u:
                return
            if task_id_str and "book_id=" in u and task_id_str not in u:
                return
            data = resp.json()
            if not isinstance(data, dict) or data.get("code") != 0:
                return
            payload = data.get("data") or {}
            if not isinstance(payload, dict):
                return
            if "chapter/list" in u:
                chs = payload.get("chapter_list")
                if isinstance(chs, list):
                    captured["chapters"].extend(chs)
                try:
                    captured["chapter_total"] = max(int(captured.get("chapter_total") or 0), int(payload.get("total") or 0))
                except Exception:  # noqa: BLE001
                    pass
                try:
                    limit = int(payload.get("download_chapter_index") or 0)
                    if limit > 0:
                        captured["download_limit"] = max(int(captured.get("download_limit") or 0), limit)
                except Exception:  # noqa: BLE001
                    pass
            else:
                books = payload.get("book_list")
                if isinstance(books, list):
                    for book in books:
                        if not isinstance(book, dict):
                            continue
                        if task_id_str and str(book.get("book_id") or "") != task_id_str:
                            continue
                        try:
                            captured["download_type"] = int(book.get("download_type") or 0)
                        except Exception:  # noqa: BLE001
                            pass
                        break
        except Exception:  # noqa: BLE001
            pass

    page.on("response", on_response)
    try:
        page.goto(content_entry_url(base_url, content_type), wait_until="domcontentloaded", timeout=45000)
        page.wait_for_timeout(1500)
        switch_content_tab(page, base_url, content_type)
        wait_for_list_settled(page, min_wait_ms=400, timeout_ms=9000)
        keyword = str(drama_title or task_id or "").strip()
        if keyword:
            for sel in (
                'input[placeholder*="书名"]',
                'input[placeholder*="BookID"]',
                'input[placeholder*="搜索"]',
                '.arco-input:not([placeholder*="日期"])',
            ):
                try:
                    inp = page.locator(sel).first
                    if inp.count() > 0 and inp.is_visible(timeout=1200):
                        inp.fill(keyword)
                        search_btn = page.locator('button:has-text("搜索")').first
                        if search_btn.count() > 0 and search_btn.is_visible(timeout=800):
                            search_btn.click(timeout=2500)
                        else:
                            inp.press("Enter")
                        page.wait_for_timeout(2000)
                        break
                except Exception:  # noqa: BLE001
                    continue
        clicked = page.evaluate(
            """([taskId, dramaTitle]) => {
                const titleMatch = (t) => {
                    const s = String(t || '').trim();
                    if (!s) return false;
                    if (dramaTitle && (s === dramaTitle || s.includes(dramaTitle))) return true;
                    return false;
                };
                const clickFrom = (container) => {
                    if (!container) return false;
                    const txt = (container.innerText || '').trim();
                    const idHit = taskId && txt.includes(String(taskId));
                    const t = container.querySelector('[class*="book-title-txt"], [class*="book-title"], [class*="book-name-text"], [class*="book-name"]');
                    if (!idHit && !titleMatch(t?.innerText || '') && !titleMatch(txt)) return false;
                    const target = container.querySelector('a[href*="book-detail"]') || t || container.querySelector('a[href]');
                    if (!target) return false;
                    target.click();
                    return true;
                };
                for (const c of Array.from(document.querySelectorAll('[class*="book-hQ7GYr"], .content-card, .drama-item'))) {
                    if (clickFrom(c)) return true;
                }
                for (const r of Array.from(document.querySelectorAll('tbody tr.arco-table-tr'))) {
                    if (clickFrom(r)) return true;
                }
                return false;
            }""",
            [task_id, drama_title],
        )
        if not clicked:
            return False, captured
        deadline = time.time() + 14
        while time.time() < deadline:
            page.wait_for_timeout(300)
            if "book-detail" in (page.url or ""):
                break
        deadline = time.time() + 10
        while time.time() < deadline:
            if captured.get("chapters"):
                break
            page.wait_for_timeout(300)
        page.wait_for_timeout(600)
        return True, captured
    finally:
        try:
            page.remove_listener("response", on_response)
        except Exception:  # noqa: BLE001
            pass


def _install_download_iframe_guard(page) -> None:
    """阻止官方前端的隐藏 iframe 再次触发浏览器下载，由工作台统一通过授权链接保存文件。"""
    try:
        page.evaluate(
            """() => {
                if (window.__fqDownloadGuardInstalled) return;
                window.__fqDownloadGuardInstalled = true;
                const origCreate = document.createElement.bind(document);
                document.createElement = function(tag, options) {
                    const el = origCreate(tag, options);
                    if (String(tag).toLowerCase() === 'iframe') {
                        try {
                            const desc = window.HTMLIFrameElement
                                ? Object.getOwnPropertyDescriptor(HTMLIFrameElement.prototype, 'src')
                                : null;
                            Object.defineProperty(el, 'src', {
                                configurable: true,
                                get() { return desc ? desc.get.call(el) : ''; },
                                set(v) {
                                    window.__fqBlockedDownloadUrls = (window.__fqBlockedDownloadUrls || []).concat([String(v)]);
                                }
                            });
                        } catch (e) {}
                    }
                    return el;
                };
            }"""
        )
    except Exception:  # noqa: BLE001
        pass


def _submit_official_batch_download(page, start: int, end: int) -> dict[str, Any]:
    """通过官方作品详情页「批量导出」弹窗提交一个连续剧集区间的官方批量下载请求。"""
    page.wait_for_timeout(500)
    btn = page.locator('button:has-text("批量导出")').first
    btn.wait_for(state="visible", timeout=10000)
    btn.click(timeout=5000)
    modal = page.locator(".arco-modal").filter(has_text="批量下载").first
    modal.wait_for(state="visible", timeout=8000)
    start_inp = modal.locator('input[placeholder="开始集数"]').first
    end_inp = modal.locator('input[placeholder="结束集数"]').first
    start_inp.fill(str(start))
    start_inp.press("Tab")
    page.wait_for_timeout(200)
    end_inp.fill(str(end))
    end_inp.press("Tab")
    page.wait_for_timeout(200)
    ok_btn = modal.locator('.arco-modal-footer button:has-text("下载")').last
    deadline = time.time() + 5
    while time.time() < deadline:
        try:
            if ok_btn.count() > 0 and ok_btn.is_enabled():
                break
        except Exception:  # noqa: BLE001
            pass
        page.wait_for_timeout(150)
    if ok_btn.count() == 0 or not ok_btn.is_enabled():
        raise RuntimeError("官方批量下载弹窗未接受所选剧集区间")
    with page.expect_response(
        lambda r: "/api/platform/content/batch_download/create" in (r.url or "") and r.request.method == "POST",
        timeout=30000,
    ) as resp_info:
        ok_btn.click(timeout=5000)
    resp = resp_info.value
    try:
        payload = resp.json()
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError("官方批量下载接口返回无法解析") from exc
    if not isinstance(payload, dict) or payload.get("code") != 0:
        code = payload.get("code") if isinstance(payload, dict) else "?"
        msg = str(payload.get("message") or payload.get("msg") or "") if isinstance(payload, dict) else ""
        raise RuntimeError(f"官方批量下载接口返回失败（code={code}{(' ' + msg) if msg else ''}）")
    data = payload.get("data") or {}
    if not isinstance(data, dict):
        data = {}
    page.wait_for_timeout(300)
    return data


def _fetch_official_download_url(ctx, url: str, part_path: Path, base_url: str) -> int:
    last_err: Exception | None = None
    attempts = ({}, {"Referer": base_url.rstrip("/") + "/"})
    for headers in attempts:
        try:
            resp = ctx.request.get(url, timeout=120000, headers=headers) if headers else ctx.request.get(url, timeout=120000)
        except Exception as exc:  # noqa: BLE001
            last_err = exc
            continue
        if resp.status == 200:
            body = resp.body()
            if not body or len(body) < 128:
                raise RuntimeError(f"返回内容过小（{len(body)} B），文件不完整")
            part_path.write_bytes(body)
            return len(body)
        last_err = RuntimeError(f"下载失败（HTTP {resp.status}）")
    raise last_err or RuntimeError("下载失败")


def _download_real_materials(ctx, page, args, wanted_eps: list[int], out_dir: Path, content_type: str) -> dict[str, Any]:
    """真实达人中心素材下载：作品详情页 → 批量导出弹窗 → 官方下载链接落盘。"""
    base_url = str(args.base_url or DEFAULT_BASE_URL)
    safe_title = safe_filename(args.drama_title or args.task_id, "drama")
    targets: dict[int, tuple[Path, Path, str]] = {}
    for ep_no in wanted_eps:
        target_name = f"第{ep_no:02d}集_{safe_title}.mp4"
        targets[ep_no] = (out_dir / target_name, out_dir / (target_name + ".part"), target_name)
    result_map: dict[int, dict[str, Any]] = {}
    completed_count = 0
    failed_count = 0

    def ep_index(ep_no: int) -> int:
        try:
            return wanted_eps.index(ep_no) + 1
        except ValueError:
            return 0

    def mark_done(ep_no: int, target_path: Path, resumed: bool = False, num_bytes: int | None = None) -> None:
        nonlocal completed_count
        completed_count += 1
        _, _, target_name = targets[ep_no]
        size = num_bytes if num_bytes is not None else (target_path.stat().st_size if target_path.exists() else 0)
        emit_event("download_progress", episodeNo=ep_no, index=ep_index(ep_no), total=len(wanted_eps), status="done", percent=100, bytes=size, file=str(target_path), resumed=resumed)
        result_map[ep_no] = {
            "episodeNo": ep_no,
            "status": "done",
            "file": str(target_path),
            "name": target_name,
            "bytes": size,
            "resumed": resumed,
            "error": "",
        }

    def mark_failed(ep_no: int, message: str) -> None:
        nonlocal failed_count
        failed_count += 1
        target_path, _, target_name = targets[ep_no]
        emit_event("download_progress", episodeNo=ep_no, index=ep_index(ep_no), total=len(wanted_eps), status="failed", percent=0, bytes=0, error=message)
        result_map[ep_no] = {
            "episodeNo": ep_no,
            "status": "failed",
            "file": str(target_path),
            "name": target_name,
            "bytes": 0,
            "resumed": False,
            "error": message,
        }

    def final_result() -> dict[str, Any]:
        ordered = [result_map[ep] for ep in wanted_eps if ep in result_map]
        return {
            "ok": failed_count == 0 and completed_count == len(wanted_eps),
            "partial": completed_count > 0 and failed_count > 0,
            "outputDir": str(out_dir),
            "total": len(wanted_eps),
            "completed": completed_count,
            "failed": failed_count,
            "episodes": ordered,
        }

    pending: list[int] = []
    for ep_no in wanted_eps:
        target_path, part_path, _ = targets[ep_no]
        if target_path.is_file() and target_path.stat().st_size > 1024 and not part_path.exists():
            mark_done(ep_no, target_path, resumed=True)
        else:
            pending.append(ep_no)
    if not pending:
        return final_result()

    opened, captured = _open_real_book_detail_and_capture(page, base_url, content_type, str(args.task_id or ""), str(args.drama_title or ""))
    if not opened:
        for ep in pending:
            mark_failed(ep, "未能在番茄达人中心打开作品详情页，无法进入官方批量导出入口")
        return final_result()
    auth = detect_auth_and_gate(page)
    if not auth["loggedIn"]:
        return {"ok": False, "code": auth["state"], "error": auth["message"], **auth}

    chapters: list[tuple[int, dict[str, Any], str]] = []
    seen_items: set[str] = set()
    for pos, ch in enumerate(captured.get("chapters") or [], start=1):
        if not isinstance(ch, dict):
            continue
        item_id = str(ch.get("item_id") or "").strip()
        if not item_id or item_id in seen_items:
            continue
        seen_items.add(item_id)
        chapters.append((pos, ch, item_id))
    ep_to_item: dict[int, str] = {}
    for pos, ch, item_id in chapters:
        try:
            no = int(ch.get("index") or 0)
        except Exception:  # noqa: BLE001
            no = 0
        if no <= 0:
            m = re.search(r"第\s*(\d+)\s*集", str(ch.get("chapter_name") or ""))
            no = int(m.group(1)) if m else pos
        if no > 0 and no not in ep_to_item:
            ep_to_item[no] = item_id
    if not ep_to_item:
        for ep in pending:
            mark_failed(ep, "未能从官方作品详情页读取剧集列表，无法定位官方下载入口")
        return final_result()

    try:
        limit = int(captured.get("download_limit") or 0)
    except Exception:  # noqa: BLE001
        limit = 0
    if limit <= 0:
        limit = max(ep_to_item.keys())
    try:
        download_type = int(captured.get("download_type") or 0)
    except Exception:  # noqa: BLE001
        download_type = 0
    if download_type == 2:
        for ep in pending:
            mark_failed(ep, "官方该剧当前为异步转码下载，请在达人中心「申词记录 → 批量记录 → 批量下载视频」中查看并下载素材")
        return final_result()

    allowed: list[int] = []
    for ep in pending:
        if ep > limit:
            mark_failed(ep, f"官方当前仅开放前 {limit} 集素材下载，第 {ep} 集超出可下载范围")
        else:
            allowed.append(ep)
    if not allowed:
        return final_result()

    _install_download_iframe_guard(page)
    runs: list[list[int]] = []
    cur_run: list[int] = []
    for ep in sorted(allowed):
        if cur_run and ep == cur_run[-1] + 1:
            cur_run.append(ep)
        else:
            if cur_run:
                runs.append(cur_run)
            cur_run = [ep]
    if cur_run:
        runs.append(cur_run)

    for run in runs:
        for ep in run:
            target_path, _, _ = targets[ep]
            emit_event("download_progress", episodeNo=ep, index=ep_index(ep), total=len(wanted_eps), status="downloading", percent=10, bytes=0, file=str(target_path))
        try:
            data = _submit_official_batch_download(page, run[0], run[-1])
            infos = data.get("download_info")
            url_by_item: dict[str, str] = {}
            if isinstance(infos, list):
                for info in infos:
                    if isinstance(info, dict) and info.get("item_id") and info.get("url"):
                        url_by_item[str(info["item_id"])] = str(info["url"])
            for ep in run:
                item_id = ep_to_item.get(ep)
                url = url_by_item.get(item_id or "")
                if not item_id:
                    mark_failed(ep, f"未在官方剧集列表中找到第 {ep} 集")
                    continue
                if not url:
                    mark_failed(ep, f"官方未返回第 {ep} 集的下载地址（可能为异步转码或当前账号下载额度受限）")
                    continue
                if url.startswith("//"):
                    url = "https:" + url
                elif url.startswith("/"):
                    url = base_url.rstrip("/") + url
                target_path, part_path, _ = targets[ep]
                try:
                    size = _fetch_official_download_url(ctx, url, part_path, base_url)
                    if target_path.exists():
                        target_path.unlink()
                    part_path.replace(target_path)
                    mark_done(ep, target_path, resumed=False, num_bytes=size)
                except Exception as exc:  # noqa: BLE001
                    try:
                        if part_path.exists():
                            part_path.unlink()
                    except Exception:  # noqa: BLE001
                        pass
                    mark_failed(ep, str(exc))
        except Exception as exc:  # noqa: BLE001
            for ep in run:
                if ep not in result_map:
                    mark_failed(ep, str(exc))
    return final_result()


def action_download_materials(args) -> dict[str, Any]:
    profile_dir = Path(args.profile_dir).resolve()
    out_dir = Path(args.output_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    content_type = "comic" if args.content_type == "comic" else "drama"
    wanted_eps = sorted({int(x) for x in str(args.episodes or "").split(",") if x.strip().isdigit()})
    if not wanted_eps:
        return {"ok": False, "code": "no_episodes", "error": "未指定需要下载的剧集编号"}

    with sync_playwright() as p:
        ctx = launch_context(p, profile_dir, headless=args.headless, accept_downloads=True)
        try:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()

            # 1) 先核对申词记录的真实授权/获批状态，绝不绕过授权下载
            rec = query_existing_record_on_page(page, args.base_url, content_type, args.task_id, args.drama_title)
            if isinstance(rec, dict) and rec.get("_authError"):
                auth = rec["_authError"]
                return {"ok": False, "code": auth["state"], "error": auth["message"], **auth}
            if not rec or rec.get("status") != "approved" or not rec.get("authorized"):
                st = rec.get("status") if isinstance(rec, dict) else "not_applied"
                note = (rec.get("reviewNote") if isinstance(rec, dict) else "") or "当前任务别名尚未获批或未获得素材下载授权"
                return {
                    "ok": False,
                    "code": "not_authorized",
                    "status": st,
                    "error": f"禁止下载未获批素材（当前状态：{st}，{note}）",
                }

            # 2) 打开任务详情/素材下载区；真实达人中心走作品详情页的官方批量导出入口
            opened = open_task_detail_or_modal(page, args.base_url, content_type, args.task_id, args.drama_title, args.detail_url or "")
            auth = detect_auth_and_gate(page)
            if not auth["loggedIn"]:
                return {"ok": False, "code": auth["state"], "error": auth["message"], **auth}
            rules = extract_task_rules_from_dom(page) if opened else {}
            page_eps = {int(ep["no"]): ep for ep in (rules.get("episodes") or []) if ep.get("no")}
            has_mock_download_ui = bool(page_eps) or page.locator('[data-fq-download-ep], [data-fq-task-id], .fq-mock-task-card').count() > 0
            if not has_mock_download_ui:
                return _download_real_materials(ctx, page, args, wanted_eps, out_dir, content_type)
            if not opened:
                return {"ok": False, "code": "task_not_found", "error": "无法打开任务素材下载页面"}

            safe_title = safe_filename(args.drama_title or args.task_id, "drama")
            results = []
            completed_count = 0
            failed_count = 0

            for idx, ep_no in enumerate(wanted_eps, start=1):
                ep_meta = page_eps.get(ep_no) or {"no": ep_no, "title": f"第{ep_no}集", "downloadUrl": ""}
                target_name = f"第{ep_no:02d}集_{safe_title}.mp4"
                target_path = out_dir / target_name
                part_path = out_dir / (target_name + ".part")

                # 已完整下载的集直接复用（支持失败续办与重启恢复）
                if target_path.is_file() and target_path.stat().st_size > 1024 and not part_path.exists():
                    completed_count += 1
                    emit_event(
                        "download_progress",
                        episodeNo=ep_no,
                        index=idx,
                        total=len(wanted_eps),
                        status="done",
                        percent=100,
                        bytes=target_path.stat().st_size,
                        file=str(target_path),
                        resumed=True,
                    )
                    results.append({
                        "episodeNo": ep_no,
                        "status": "done",
                        "file": str(target_path),
                        "name": target_name,
                        "bytes": target_path.stat().st_size,
                        "resumed": True,
                        "error": "",
                    })
                    continue

                emit_event(
                    "download_progress",
                    episodeNo=ep_no,
                    index=idx,
                    total=len(wanted_eps),
                    status="downloading",
                    percent=10,
                    bytes=0,
                    file=str(target_path),
                )

                try:
                    # 优先通过页面可见下载按钮触发 Playwright 官方下载
                    btn = page.locator(f'[data-fq-download-ep="{ep_no}"]').first
                    dl_url = str(ep_meta.get("downloadUrl") or "").strip()
                    saved_ok = False
                    if btn.count() > 0 and btn.is_visible(timeout=1500):
                        detail_url_now = page.url
                        try:
                            with page.expect_download(timeout=8000) as dl_info:
                                btn.click(timeout=5000)
                            dl = dl_info.value
                            dl.save_as(str(part_path))
                            saved_ok = True
                        except Exception as btn_err:  # noqa: BLE001
                            if page.url != detail_url_now:
                                try:
                                    page.goto(detail_url_now, wait_until="domcontentloaded", timeout=15000)
                                except Exception:  # noqa: BLE001
                                    pass
                            # 若点击按钮未走浏览器下载而是直链（如 HTTP 500 模拟），回退到授权链接请求获取明确错误码
                            if not dl_url:
                                raise btn_err

                    if not saved_ok:
                        if not dl_url:
                            raise RuntimeError(f"第 {ep_no} 集缺少可用的官方授权下载入口")
                        full_dl_url = build_url(args.base_url, dl_url)
                        resp = ctx.request.get(full_dl_url, timeout=60000)
                        if resp.status != 200:
                            raise RuntimeError(f"下载第 {ep_no} 集失败（HTTP {resp.status}）")
                        body = resp.body()
                        if not body or len(body) < 128:
                            raise RuntimeError(f"第 {ep_no} 集返回内容过小（{len(body)} B），文件不完整")
                        part_path.write_bytes(body)

                    if not part_path.is_file() or part_path.stat().st_size < 128:
                        raise RuntimeError(f"第 {ep_no} 集临时文件缺失或损坏")
                    # 校验预期字节数（如果页面声明了 sizeBytes）
                    expected_bytes = int(ep_meta.get("sizeBytes") or 0)
                    actual_bytes = part_path.stat().st_size
                    if expected_bytes > 0 and actual_bytes < expected_bytes:
                        raise RuntimeError(f"第 {ep_no} 集文件截断（实收 {actual_bytes} / 预期 {expected_bytes} 字节）")

                    if target_path.exists():
                        target_path.unlink()
                    part_path.replace(target_path)
                    completed_count += 1
                    emit_event(
                        "download_progress",
                        episodeNo=ep_no,
                        index=idx,
                        total=len(wanted_eps),
                        status="done",
                        percent=100,
                        bytes=actual_bytes,
                        file=str(target_path),
                    )
                    results.append({
                        "episodeNo": ep_no,
                        "status": "done",
                        "file": str(target_path),
                        "name": target_name,
                        "bytes": actual_bytes,
                        "resumed": False,
                        "error": "",
                    })
                except Exception as exc:  # noqa: BLE001
                    failed_count += 1
                    err_msg = str(exc)
                    emit_event(
                        "download_progress",
                        episodeNo=ep_no,
                        index=idx,
                        total=len(wanted_eps),
                        status="failed",
                        percent=0,
                        bytes=0,
                        error=err_msg,
                    )
                    results.append({
                        "episodeNo": ep_no,
                        "status": "failed",
                        "file": str(target_path),
                        "name": target_name,
                        "bytes": 0,
                        "resumed": False,
                        "error": err_msg,
                    })

            return {
                "ok": failed_count == 0 and completed_count == len(wanted_eps),
                "partial": completed_count > 0 and failed_count > 0,
                "outputDir": str(out_dir),
                "total": len(wanted_eps),
                "completed": completed_count,
                "failed": failed_count,
                "episodes": results,
            }
        finally:
            ctx.close()


def main() -> int:
    ap = argparse.ArgumentParser(description="番茄达人中心别名推广浏览器自动化")
    ap.add_argument(
        "--action",
        choices=("auth-check", "login", "list-tasks", "inspect-task", "apply-alias", "query-status", "download-materials"),
        required=True,
    )
    ap.add_argument("--profile-dir", required=True)
    ap.add_argument("--base-url", default=DEFAULT_BASE_URL)
    ap.add_argument("--content-type", default="drama")
    ap.add_argument("--sub-tab", default="爆款榜")
    ap.add_argument("--filters-json", default="")
    ap.add_argument("--keyword", default="")
    ap.add_argument("--page", type=int, default=1)
    ap.add_argument("--max-items", type=int, default=DEFAULT_LIST_MAX_ITEMS)
    ap.add_argument("--task-id", default="")
    ap.add_argument("--drama-title", default="")
    ap.add_argument("--detail-url", default="")
    ap.add_argument("--alias-name", default="")
    ap.add_argument("--channels", default="")
    ap.add_argument("--episodes", default="")
    ap.add_argument("--output-dir", default="")
    ap.add_argument("--submit", action="store_true")
    ap.add_argument("--headless", action="store_true")
    ap.add_argument("--timeout", type=int, default=240)
    args = ap.parse_args()

    try:
        handlers = {
            "auth-check": action_auth_check,
            "login": action_login,
            "list-tasks": action_list_tasks,
            "inspect-task": action_inspect_task,
            "apply-alias": action_apply_alias,
            "query-status": action_query_status,
            "download-materials": action_download_materials,
        }
        res = handlers[args.action](args)
        emit_result(res)
        return 0 if res.get("ok") else 1
    except Exception as exc:  # noqa: BLE001
        emit_result({"ok": False, "code": "browser_error", "error": str(exc)})
        return 1


if __name__ == "__main__":
    sys.exit(main())
