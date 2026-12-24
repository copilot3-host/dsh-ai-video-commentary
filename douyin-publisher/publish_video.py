"""抖音视频发布器：支持单账号兼容与多账号隔离会话、身份核验、星图/别名分流与结构化回执。

用法（兼容原有单账号流程）：
    python publish_video.py --file final.mp4 --mode fill      # 上传并填表，停在发布前（不伪报已发布）
    python publish_video.py --file final.mp4 --mode publish   # 完整校验后点击发布并核验回执

多账号/授权用法：
    python publish_video.py --action auth-check --profile-dir <dir> --json-events
    python publish_video.py --action login --profile-dir <dir> --json-events
    python publish_video.py --action publish --profile-dir <dir> --account-id <id> \
        --expected-identity <nick> --promotion-type starmap|alias|none --task <kw> \
        --file final.mp4 --mode fill|publish --json-events

退出码约定：
    0  成功（fill 模式表示已填表待人工提交；publish 模式表示已提交且检测到回执）
    2  参数或视频文件缺失
    3  登录态失效 / 未登录
    4  上传超时或未等到编辑表单
    5  未找到发布按钮
    6  上传区未就绪或 AI 声明未勾选（按要求中止发布）
    7  账号身份不匹配（防切错号，立即中止）
    8  星图挂载资格缺失或挂载失败（禁止错发，立即中止）
    9  触发平台人机验证/短信验证（禁止绕过，交由本人处理）
    10 已点击提交但未拿到可靠成功回执（submitted_unverified，重试前须查重）
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
from collections import Counter
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from playwright.sync_api import TimeoutError as PWTimeout
from playwright.sync_api import sync_playwright

try:
    _APP_PLUGIN_LIB = str((Path(__file__).resolve().parent.parent / "lib").resolve())
    if _APP_PLUGIN_LIB not in sys.path:
        sys.path.insert(0, _APP_PLUGIN_LIB)
    from publish_record_reader import attach_work_list_observer, read_publish_record_on_page
except Exception:  # noqa: BLE001
    attach_work_list_observer = None
    read_publish_record_on_page = None

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

ROOT = Path(__file__).resolve().parent
DEFAULT_OUT = ROOT / "out"
DEFAULT_PROFILE = ROOT / "data" / "browser-profile"
HOME = "https://creator.douyin.com/creator-micro/home"
UPLOAD = "https://creator.douyin.com/creator-micro/content/upload"
MANAGE = "https://creator.douyin.com/creator-micro/content/manage"
COMMENT_MANAGE = "https://creator.douyin.com/creator-micro/interactive/comment"

RECEIPT_STATE_LABELS = {
    "draft": "草稿",
    "awaiting_confirmation": "待确认",
    "submitted": "已提交",
    "under_review": "审核中",
    "published": "已发布",
    "failed": "失败",
    "unknown": "未知状态",
}


def validate_base_url(base_url: str) -> str:
    raw = str(base_url or "").strip().rstrip("/")
    if not raw:
        return ""
    parsed = urlparse(raw)
    if parsed.scheme not in ("http", "https") or parsed.hostname not in ("127.0.0.1", "localhost"):
        raise ValueError("出于安全限制，--base-url 仅允许本地回环模拟服务（127.0.0.1 / localhost）")
    return raw


def resolve_urls(base_url: str) -> dict[str, str]:
    if not base_url:
        return {
            "home": HOME,
            "upload": UPLOAD,
            "manage": MANAGE,
            "comment_manage": COMMENT_MANAGE,
            "official_upload": UPLOAD,
            "official_manage": MANAGE,
            "official_comment_manage": COMMENT_MANAGE,
        }
    return {
        "home": f"{base_url}/douyin/home",
        "upload": f"{base_url}/douyin/upload",
        "manage": f"{base_url}/douyin/manage",
        "comment_manage": f"{base_url}/douyin/post",
        "official_upload": UPLOAD,
        "official_manage": MANAGE,
        "official_comment_manage": COMMENT_MANAGE,
    }


def extract_post_id(page, url: str) -> str:
    try:
        el = page.locator("[data-post-id]").first
        if el.count():
            pid = (el.get_attribute("data-post-id") or "").strip()
            if pid:
                return pid
    except Exception:  # noqa: BLE001
        pass
    m = re.search(r"(?:itemId|videoId|postId|id)=([A-Za-z0-9_-]{6,48})", url or "")
    return m.group(1) if m else ""

TITLE_HINT = "添加作品标题"
DESC_HINT = "添加作品描述"
EVENT_PREFIX = "@@PUBLISH_EVENT@@ "

_SENSITIVE_RE = re.compile(
    r"(?i)(?<![A-Za-z0-9_])(cookie|sessionid|access_token|refresh_token|auth_token|csrf_token|token|authorization|bearer\s+\S+|password|passwd|secret)\s*[:=]\s*[^\s,;&]+"
)


def sanitize_log_text(text: str) -> str:
    return _SENSITIVE_RE.sub(r"\1=[REDACTED]", str(text or ""))


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {sanitize_log_text(msg)}", flush=True)


def emit_event(enabled: bool, event_type: str, **fields: Any) -> None:
    if not enabled:
        return
    payload: dict[str, Any] = {
        "type": event_type,
        "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    for k, v in fields.items():
        if re.search(r"cookie|token|secret|password|auth_header|storage_state", k, re.I):
            continue
        payload[k] = sanitize_log_text(v) if isinstance(v, str) else v
    print(EVENT_PREFIX + json.dumps(payload, ensure_ascii=False), flush=True)


def kill_onboarding(page) -> None:
    try:
        page.keyboard.press("Escape")
    except Exception:  # noqa: BLE001
        pass
    for sel in (".shepherd-modal-overlay-container", ".shepherd-element", ".shepherd-target"):
        try:
            page.evaluate("(s) => document.querySelectorAll(s).forEach(e => e.remove())", sel)
        except Exception:  # noqa: BLE001
            pass


def kill_stale_profile(profile_dir: Path) -> None:
    """只清理占用同一隔离 profile_dir 的残留 Chrome 进程，绝不误杀其他账号浏览器。"""
    if sys.platform != "win32":
        return
    needle = str(profile_dir.resolve()).replace("'", "''")
    script = (
        f"$needle = '{needle}'; "
        "Get-CimInstance Win32_Process -Filter \"Name='chrome.exe'\" | "
        "Where-Object { $_.CommandLine -and $_.CommandLine.IndexOf($needle, [System.StringComparison]::OrdinalIgnoreCase) -ge 0 } | "
        "ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
    )
    try:
        subprocess.run(["powershell", "-NoProfile", "-Command", script], capture_output=True, timeout=25)
    except Exception:  # noqa: BLE001
        pass


def detect_verification_gate(page) -> str:
    """检测平台安全验证/手机短信验证码/滑块弹窗。检测到后绝不绕过，交由本人处理。"""
    try:
        body = page.inner_text("body")[:2500]
    except Exception:  # noqa: BLE001
        body = ""
    for kw in (
        "接收短信验证码",
        "短信验证码",
        "请输入验证码",
        "输入验证码",
        "使用原设备扫码",
        "获取短信验证码",
        "获取验证码",
        "手机验证",
        "手机号验证",
        "验证手机号",
        "为确保是本人操作",
        "安全验证",
        "身份验证",
        "滑块验证",
        "拖动滑块",
        "图形验证码",
        "扫码验证",
    ):
        if kw in body:
            return kw
    try:
        loc = page.locator(
            "iframe[src*='verify'], iframe[src*='captcha'], .captcha-verify-container, "
            "input[placeholder*='验证码'], [data-gate='verification']"
        )
        for i in range(min(loc.count(), 10)):
            if loc.nth(i).is_visible():
                return "页面出现验证码/安全验证弹窗"
    except Exception:  # noqa: BLE001
        pass
    return ""


def wait_for_verification_clear(
    page,
    verify_reason: str,
    *,
    max_wait_sec: int,
    json_events: bool,
    base_url: str = "",
) -> tuple[bool, str]:
    """有头模式下检测到手机短信/扫码/滑块验证时保持浏览器窗口打开，等待本人完成验证。"""
    if max_wait_sec <= 0:
        return False, "no_wait"
    msg = (
        f"检测到抖音平台验证（{verify_reason}），已保持浏览器窗口打开，请直接输入短信验证码或扫码完成验证"
        f"（最长等待 {max_wait_sec} 秒，绝不提前关闭窗口）…"
    )
    log(msg)
    emit_event(json_events, "stage", stage="verifying_receipt", progress=92, message=msg)
    deadline = time.time() + max_wait_sec
    poll_ms = 350 if base_url else 1500
    while time.time() < deadline:
        try:
            if page.is_closed():
                return False, "window_closed"
        except Exception:  # noqa: BLE001
            return False, "window_closed"

        cur_url = page.url or ""
        if "/content/manage" in cur_url or "/content/list" in cur_url:
            log("检测到验证通过并已跳转至作品管理页")
            return True, "navigated"

        still = detect_verification_gate(page)
        if not still:
            page.wait_for_timeout(450 if base_url else 2000)
            if not detect_verification_gate(page):
                log("检测到验证弹窗已关闭，继续核验发布回执")
                return True, "cleared"
        page.wait_for_timeout(poll_ms)
    return False, "timeout"


def prepare_upload_cover(cover_path: str, out_dir: Path) -> tuple[str, str]:
    """将封面图规范化为无残留元数据的标准 RGB PNG；若尺寸不满足抖音竖封面最低要求（须大于 600×800），自动等比放大到 1080×1440 以上。返回 (路径, mimeType)。"""
    src = Path(cover_path)
    if not src.is_file():
        return "", ""
    try:
        from PIL import Image  # type: ignore

        with Image.open(src) as im:
            rgb = im.convert("RGB")
            orig_w, orig_h = rgb.size
            min_w, min_h = 1080, 1440
            if orig_w <= 600 or orig_h <= 800 or orig_w < min_w or orig_h < min_h:
                scale = max(min_w / max(orig_w, 1), min_h / max(orig_h, 1))
                new_w = max(min_w, int(round(orig_w * scale)))
                new_h = max(min_h, int(round(orig_h * scale)))
                rgb = rgb.resize((new_w, new_h), Image.LANCZOS)
                log(f"封面尺寸 {orig_w}×{orig_h} 不满足平台要求（须大于 600×800），已等比放大至 {new_w}×{new_h}")
            clean = Image.new("RGB", rgb.size)
            clean.paste(rgb)
            dest = out_dir / "cover_upload_norm.png"
            clean.save(dest, format="PNG", optimize=True)
            return str(dest), "image/png"
    except Exception as exc:  # noqa: BLE001
        log(f"封面规范化跳过（沿用原图）: {str(exc)[:80]}")
        ext = src.suffix.lower()
        mime = "image/png" if ext == ".png" else "image/jpeg"
        return str(src), mime


def _close_cover_modal(page, base_url: str = "") -> bool:
    """确保抖音封面弹窗（设置竖封面/横封面）彻底关闭，绝不残留遮挡「发布」按钮。"""
    wait_ms = 250 if base_url else 700
    for _ in range(5):
        modal_visible = False
        try:
            for marker in ("设置竖封面", "设置横封面", "竖封面预览"):
                loc = page.get_by_text(marker, exact=False).first
                if loc.count() and loc.is_visible():
                    modal_visible = True
                    break
        except Exception:  # noqa: BLE001
            modal_visible = False
        if not modal_visible:
            return True

        closed_attempt = False
        # 优先点击弹窗内的关闭图标（×）或「取消」「暂不设置」「完成」
        for sel in (
            "[role='dialog'] [aria-label='close']",
            "[role='dialog'] [aria-label='关闭']",
            ".semi-modal-close",
            ".semi-modal-header button",
            "[role='dialog'] button[class*='close']",
            "button[aria-label='close']",
            "button[aria-label='关闭']",
            "[class*='modal'] [class*='close']",
        ):
            try:
                btn = page.locator(sel).last
                if btn.count() and btn.is_visible():
                    btn.click(timeout=2500, force=True)
                    page.wait_for_timeout(wait_ms)
                    closed_attempt = True
                    break
            except Exception:  # noqa: BLE001
                continue

        if not closed_attempt:
            for label in ("暂不设置", "取消", "完成", "确定", "关闭"):
                try:
                    b = page.get_by_text(label, exact=True).last
                    if b.count() and b.is_visible():
                        b.click(timeout=2500, force=True)
                        page.wait_for_timeout(wait_ms)
                        closed_attempt = True
                        break
                except Exception:  # noqa: BLE001
                    continue

        if not closed_attempt:
            try:
                page.keyboard.press("Escape")
                page.wait_for_timeout(wait_ms)
            except Exception:  # noqa: BLE001
                pass
    return False


def _close_blocking_modals(page, base_url: str = "") -> None:
    """发布点击前关闭所有可能拦截点击的引导层/封面弹窗（不碰短信/安全验证弹窗）。"""
    if detect_verification_gate(page):
        return
    _close_cover_modal(page, base_url=base_url)
    wait_ms = 250 if base_url else 650
    for _ in range(4):
        if detect_verification_gate(page):
            return
        has_modal = False
        try:
            for sel in (".semi-modal-wrap", "[role='dialog']"):
                loc = page.locator(sel)
                for idx in range(min(loc.count(), 5)):
                    if loc.nth(idx).is_visible():
                        has_modal = True
                        break
                if has_modal:
                    break
        except Exception:  # noqa: BLE001
            has_modal = False
        if not has_modal:
            break
        log("关闭阻挡弹窗")
        clicked = False
        for sel in (".semi-modal-close", "[role='dialog'] [aria-label='close']", "[role='dialog'] [aria-label='关闭']"):
            try:
                b = page.locator(sel).last
                if b.count() and b.is_visible():
                    b.click(timeout=2500, force=True)
                    page.wait_for_timeout(wait_ms)
                    clicked = True
                    break
            except Exception:  # noqa: BLE001
                continue
        if clicked:
            continue
        for name in ("取消", "关闭", "完成", "确定", "我知道了"):
            try:
                b = page.get_by_role("button", name=name, exact=True)
                if b.count() and b.first.is_visible():
                    b.first.click(timeout=2500, force=True)
                    page.wait_for_timeout(wait_ms)
                    clicked = True
                    break
            except Exception:  # noqa: BLE001
                continue
        if not clicked:
            try:
                page.keyboard.press("Escape")
                page.wait_for_timeout(wait_ms)
            except Exception:  # noqa: BLE001
                break


def _find_image_file_input(page):
    """严格仅匹配图片上传用 <input type=file>，绝不误选视频上传框导致“格式不符合”。"""
    candidates = page.locator("input[type='file']")
    total = candidates.count()
    chosen = None
    for i in range(total - 1, -1, -1):
        inp = candidates.nth(i)
        try:
            accept = (inp.get_attribute("accept") or "").strip().lower()
            role = (inp.get_attribute("data-role") or "").strip().lower()
        except Exception:  # noqa: BLE001
            continue
        if "video" in accept or ".mp4" in accept or ".mov" in accept or "video" in role:
            continue
        if (
            "image" in accept
            or ".jpg" in accept
            or ".jpeg" in accept
            or ".png" in accept
            or "cover" in role
        ):
            chosen = inp
            break
    return chosen


LOGIN_GATE_MARKERS = (
    "扫码登录", "验证码登录", "密码登录", "手机号登录", "短信登录",
    "扫码成功", "请在手机", "在手机上确认", "确认登录", "请确认登录",
    "打开抖音", "抖音APP", "抖音 App", "二维码已失效", "刷新二维码",
    "登录/注册", "登录后", "立即登录", "请先登录", "请登录后", "手机扫码",
    "授权登录", "切换账号登录", "登录发现更多精彩",
)
LOGGED_IN_MARKERS = (
    "作品管理", "内容管理", "互动管理", "评论管理", "数据中心",
    "创作服务", "创作中心", "创作者中心", "发布作品", "发布视频",
    "上传视频", "草稿箱", "退出登录", "我的主页", "账号管理", "合集管理",
)


def is_login_gate_page(page) -> bool:
    """只判断当前页面是否明确处于登录页/扫码登录弹窗（不要求已登录证据，适合刚跳转尚未渲染完的页面）。"""
    url = (page.url or "").lower()
    if any(k in url for k in ("login", "passport", "sso.")):
        return True
    body_text = ""
    try:
        body_text = page.inner_text("body")[:6000]
    except Exception:  # noqa: BLE001
        body_text = ""
    if any(k in body_text for k in LOGIN_GATE_MARKERS):
        return True
    try:
        if page.locator("text=扫码登录").count() or page.locator("text=验证码登录").count():
            return True
    except Exception:  # noqa: BLE001
        pass
    return False


def detect_login_state(page) -> tuple[bool, str]:
    """返回 (是否已登录, 检测到的公开创作者昵称)。不读取也不输出任何 Cookie/Token。

    注意：抖音扫码登录分两步——手机扫码后网页先显示「扫码成功，请在手机上确认登录」，
    此时并未真正登录。必须把这类登录门文案判为“未登录”，且真实站点需看到已登录菜单/昵称等正向证据，
    避免刚扫码未点确认就被误判为已登录而提前关闭浏览器。
    """
    url = (page.url or "").lower()
    is_local_mock = ("127.0.0.1" in url) or ("localhost" in url) or url.startswith("about:")
    if any(k in url for k in ("login", "passport", "sso.")):
        return False, ""

    body_text = ""
    try:
        body_text = page.inner_text("body")[:6000]
    except Exception:  # noqa: BLE001
        body_text = ""
    if any(k in body_text for k in LOGIN_GATE_MARKERS):
        return False, ""
    try:
        if page.locator("text=扫码登录").count() or page.locator("text=验证码登录").count():
            return False, ""
    except Exception:  # noqa: BLE001
        pass

    nickname = ""
    try:
        nickname = page.evaluate("""() => {
            const selectors = [
                '[class*="name-"][class*="header"]',
                '[class*="nickname"]',
                '[class*="user-name"]',
                '[class*="userName"]',
                '[class*="account-name"]',
                '.semi-navigation-header [class*="name"]',
                '[data-e2e*="user-name"]',
                'header [class*="name"]'
            ];
            for (const sel of selectors) {
                const nodes = Array.from(document.querySelectorAll(sel));
                for (const el of nodes) {
                    const txt = (el.textContent || '').trim().replace(/\\s+/g, ' ');
                    if (txt && txt.length >= 1 && txt.length <= 40 && !/^(抖音|创作|首页|发布|登录|创作者服务平台)$/.test(txt)) {
                        return txt;
                    }
                }
            }
            const body = (document.body.innerText || '');
            const m = body.match(/抖音号[：:]\\s*([A-Za-z0-9_.-]{3,32})/);
            if (m) return '抖音号:' + m[1];
            return '';
        }""") or ""
    except Exception:  # noqa: BLE001
        nickname = ""
    nickname = str(nickname).strip()
    if is_local_mock:
        return True, nickname
    if not nickname and not any(k in body_text for k in LOGGED_IN_MARKERS):
        return False, ""
    return True, nickname


def wait_for_user_login(
    page,
    *,
    max_wait_sec: int,
    json_events: bool,
    base_url: str = "",
) -> tuple[bool, str, str]:
    """保持浏览器窗口打开，等待本人扫码并在手机上点击确认登录。

    返回 (是否成功, 昵称, 结果原因[logged_in/window_closed/timeout/no_wait])。
    关键：手机未点确认前一直判为未登录，绝不提前关闭窗口；确认登录后返回 True 供后续流程继续。
    """
    if max_wait_sec <= 0:
        return False, "", "no_wait"
    msg = (
        "检测到抖音登录态未登录或已失效，已保持浏览器窗口打开，请用抖音 App 扫码并在手机上点击确认登录"
        f"（最长等待 {max_wait_sec} 秒，确认登录前不会关闭窗口）…"
    )
    log(msg)
    emit_event(json_events, "stage", stage="checking_login", progress=21, message=msg)
    deadline = time.time() + max_wait_sec
    while time.time() < deadline:
        try:
            if page.is_closed():
                return False, "", "window_closed"
        except Exception:  # noqa: BLE001
            return False, "", "window_closed"
        ok, nick = detect_login_state(page)
        if ok:
            # 连续两次确认仍为已登录才判定成功，避免扫码待确认/页面过渡态造成误判
            try:
                page.wait_for_timeout(400 if base_url else 1800)
            except Exception:  # noqa: BLE001
                return False, "", "window_closed"
            ok2, nick2 = detect_login_state(page)
            if ok2:
                who = nick2 or nick or "未识别昵称"
                log(f"检测到本人已完成扫码并确认登录（身份：{who}）")
                return True, (nick2 or nick), "logged_in"
        try:
            page.wait_for_timeout(300 if base_url else 1500)
        except Exception:  # noqa: BLE001
            return False, "", "window_closed"
    return False, "", "timeout"


def goto_upload_ready(
    page,
    urls: dict[str, str],
    *,
    json_events: bool,
    base_url: str = "",
    login_wait_sec: int = 0,
    out_dir: Path | None = None,
) -> tuple[bool, int, str, str]:
    """进入抖音上传页并等待上传区就绪；若被重定向/弹出登录页则保留窗口等待本人扫码确认后再继续。

    返回 (是否就绪, 失败退出码, 失败提示, 等待登录识别到的昵称)。
    注意：刚 goto 上传页时页面尚未渲染，不能用 detect_login_state 的“已登录证据”判定为登录失效，
    只在页面明确出现登录门（登录 URL / 扫码登录 / 扫码成功待确认等）时才等待扫码登录。
    """
    upload_url = urls["upload"]
    waited_nick = ""
    for _attempt in range(3):
        page.goto(upload_url, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(300 if base_url else 1800)
        if not base_url and is_login_gate_page(page):
            if login_wait_sec > 0:
                ok_w, nick_w, reason_w = wait_for_user_login(
                    page, max_wait_sec=login_wait_sec, json_events=json_events, base_url=base_url
                )
                if ok_w:
                    waited_nick = nick_w or waited_nick
                    continue
                msg = (
                    "抖音登录未完成：等待扫码并点击手机确认登录超时，请重新发起并在浏览器中完成确认"
                    if reason_w == "timeout"
                    else "抖音登录未完成：浏览器窗口已被关闭，未检测到确认登录"
                )
                return False, 3, msg, waited_nick
            return False, 3, "抖音登录态已失效，请重新扫码授权", waited_nick
        try:
            page.wait_for_selector("input[type=file]", timeout=60000)
            page.wait_for_function("() => document.body.innerText.includes('上传视频')", timeout=60000)
            return True, 0, "", waited_nick
        except PWTimeout:
            if not base_url and is_login_gate_page(page) and login_wait_sec > 0:
                ok_w, nick_w, reason_w = wait_for_user_login(
                    page, max_wait_sec=login_wait_sec, json_events=json_events, base_url=base_url
                )
                if ok_w:
                    waited_nick = nick_w or waited_nick
                    continue
                msg = (
                    "抖音登录未完成：等待扫码并点击手机确认登录超时，请重新发起并在浏览器中完成确认"
                    if reason_w == "timeout"
                    else "抖音登录未完成：浏览器窗口已被关闭，未检测到确认登录"
                )
                return False, 3, msg, waited_nick
            if out_dir is not None:
                try:
                    page.screenshot(path=str(out_dir / "video-page-timeout.png"), full_page=True)
                except Exception:  # noqa: BLE001
                    pass
            return False, 6, "抖音上传页未在限定时间内就绪", waited_nick
    if out_dir is not None:
        try:
            page.screenshot(path=str(out_dir / "video-page-timeout.png"), full_page=True)
        except Exception:  # noqa: BLE001
            pass
    return False, 6, "抖音上传页未在限定时间内就绪", waited_nick


def identity_matches(expected: str, detected: str) -> bool:
    exp = str(expected or "").strip().lower()
    if not exp:
        return True
    det = str(detected or "").strip().lower()
    if not det:
        return False
    return exp == det or exp in det or det in exp


def _normalize_starmap_text(text: str) -> str:
    return re.sub(r"[\s\u3000·,，.。:：;；!！?？\-—_/\\|()（）\[\]【】\"'“”‘’]+", "", str(text or "")).lower()


def _starmap_row_locator(page, root=None):
    scope = root if root is not None else page
    return scope.get_by_text(re.compile(r"任务\s*[:：]"))


def _starmap_candidate_texts(page, root=None) -> list[str]:
    texts: list[str] = []
    try:
        loc = _starmap_row_locator(page, root)
        total = min(loc.count(), 80)
        for idx in range(total):
            try:
                txt = (loc.nth(idx).inner_text() or "").strip()
            except Exception:  # noqa: BLE001
                txt = ""
            if txt:
                texts.append(txt)
    except Exception:  # noqa: BLE001
        pass
    return texts


def _starmap_fuzzy_score(kw_norm: str, cand_norm: str) -> float:
    if not kw_norm or not cand_norm:
        return 0.0
    if kw_norm in cand_norm:
        return 1.0
    season_re = re.compile(r"第[一二三四五六七八九十百零\d]+[季部]")
    kw_seasons = set(season_re.findall(kw_norm))
    cand_seasons = set(season_re.findall(cand_norm))
    if kw_seasons and kw_seasons != cand_seasons:
        return 0.0
    common = sum((Counter(kw_norm) & Counter(cand_norm)).values())
    overlap = common / max(1, len(kw_norm))
    matcher = SequenceMatcher(None, kw_norm, cand_norm, autojunk=False)
    lcs = max((block.size for block in matcher.get_matching_blocks()), default=0)
    contiguous = lcs / max(1, len(kw_norm))
    return max(overlap, contiguous)


def _starmap_pick_candidate(keyword: str, texts: list[str]) -> tuple[int, str, str]:
    """按关键词挑选任务行：优先去标点后的包含匹配；未命中时对错别字/语序相近的标题做保守模糊匹配。"""
    kw_norm = _normalize_starmap_text(keyword)
    if not kw_norm or not texts:
        return -1, "", ""
    normalized = [_normalize_starmap_text(txt) for txt in texts]
    for idx, cand in enumerate(normalized):
        if kw_norm and kw_norm in cand:
            return idx, texts[idx], "exact"
    if len(kw_norm) < 4:
        return -1, "", ""
    scored = sorted(
        ((_starmap_fuzzy_score(kw_norm, cand), idx) for idx, cand in enumerate(normalized) if cand),
        key=lambda item: (-item[0], item[1]),
    )
    if not scored or scored[0][0] < 0.75:
        return -1, "", ""
    best_score, best_idx = scored[0]
    if len(scored) > 1 and best_score - scored[1][0] < 0.08:
        return -1, "", ""
    return best_idx, texts[best_idx], "fuzzy"


def _starmap_empty_state_visible(page) -> bool:
    try:
        body = page.inner_text("body")[:4000]
    except Exception:  # noqa: BLE001
        return False
    if re.search(r"任务\s*[:：]", body):
        return False
    return any(k in body for k in ("暂无数据", "暂无任务", "暂无可用", "没有找到", "无匹配", "暂无星图"))


def _starmap_modal_visible(page) -> bool:
    """判断「选择星图任务」弹窗是否真实可见（不能用子串匹配，「请选择星图任务」表单占位文案会误命中）。"""
    try:
        return bool(page.evaluate("""() => {
            const nodes = Array.from(document.querySelectorAll('*'));
            for (const n of nodes) {
                if (n.children.length !== 0) continue;
                if ((n.textContent || '').trim() !== '选择星图任务') continue;
                const r = n.getBoundingClientRect();
                if (r.width <= 0 || r.height <= 0) continue;
                const st = window.getComputedStyle(n);
                if (st.display === 'none' || st.visibility === 'hidden' || Number(st.opacity) === 0) continue;
                return true;
            }
            return false;
        }"""))
    except Exception:  # noqa: BLE001
        return False


def _starmap_target_radio_info(target_locator) -> dict:
    """在目标任务行内定位单选框（semi-radio label），返回点击坐标与当前是否已选中。"""
    try:
        return target_locator.evaluate("""(el) => {
            const visible = (n) => {
                if (!n || !n.getBoundingClientRect) return false;
                const r = n.getBoundingClientRect();
                if (r.width <= 0 || r.height <= 0) return false;
                const st = window.getComputedStyle(n);
                return st.display !== 'none' && st.visibility !== 'hidden';
            };
            let cur = el;
            for (let i = 0; i < 10 && cur; i += 1) {
                const r = cur.getBoundingClientRect ? cur.getBoundingClientRect() : null;
                if (r && r.height >= 20 && r.height <= 220) {
                    const radio = cur.querySelector ? cur.querySelector('input[type="radio"], [role="radio"]') : null;
                    if (radio) {
                        const label = (radio.closest && radio.closest('label')) || radio.parentElement || radio;
                        const box = visible(label) ? label.getBoundingClientRect() : radio.getBoundingClientRect();
                        const cls = (label.className || '').toString();
                        const checked = !!radio.checked || cls.includes('semi-radio-checked') || cls.includes('checked');
                        return {mode: 'radio', x: box.x + box.width / 2, y: box.y + box.height / 2, checked: checked};
                    }
                    const rowCls = (cur.className || '').toString();
                    if (cur.onclick || rowCls.includes('sm-row')) {
                        const box = cur.getBoundingClientRect();
                        const checked = /(^|\\s)(checked|selected)(\\s|$)/.test(rowCls) || cur.getAttribute('aria-checked') === 'true';
                        return {mode: 'row', x: box.x + Math.min(24, box.width / 2), y: box.y + box.height / 2, checked: checked};
                    }
                }
                cur = cur.parentElement;
            }
            return {mode: 'none', checked: false};
        }""") or {"mode": "none", "checked": False}
    except Exception:  # noqa: BLE001
        return {"mode": "none", "checked": False}


def _starmap_row_selected(target_locator) -> bool:
    """只在目标任务行范围内确认单选框/行选中状态，绝不使用全页面 `.checked` 计数（页面上其他控件会误命中）。"""
    try:
        return bool(target_locator.evaluate("""(el) => {
            const isCheckedNode = (n) => {
                if (!n) return false;
                if (n.tagName === 'INPUT' && n.type === 'radio') return !!n.checked;
                const cls = (n.className || '').toString();
                if (cls.includes('semi-radio-checked') || /(^|\\s)(checked|selected)(\\s|$)/.test(cls)) return true;
                if (n.getAttribute && (n.getAttribute('aria-checked') === 'true' || n.getAttribute('aria-selected') === 'true')) return true;
                return false;
            };
            let cur = el;
            for (let i = 0; i < 10 && cur; i += 1) {
                const r = cur.getBoundingClientRect ? cur.getBoundingClientRect() : null;
                if (r && r.height >= 18 && r.height <= 220) {
                    if (isCheckedNode(cur)) return true;
                    if (cur.querySelector) {
                        if (cur.querySelector('input[type="radio"]:checked')) return true;
                        if (cur.querySelector('.semi-radio-checked')) return true;
                    }
                }
                cur = cur.parentElement;
            }
            return false;
        }"""))
    except Exception:  # noqa: BLE001
        return False


def attach_starmap_task(page, task_keyword: str, out_dir: Path, json_events: bool, base_url: str = "") -> tuple[bool, str]:
    """严格挂载星图任务：缺资格、弹窗未出现或未匹配目标任务时必须返回 False，禁止错发。
    关键词只需为任务名称的一部分（归一化后包含匹配）；弹窗列表加载中会等待加载完成，并尝试搜索框筛选。
    确认挂载前必须满足：目标行单选框确实选中、弹窗关闭且表单字段已回显任务信息（不再显示「请选择星图任务」）。"""
    kw = str(task_keyword or "").strip()
    if not kw:
        return False, "星图模式缺少任务名称/关键词，禁止跳过挂载"

    try:
        clicked = page.evaluate("""() => {
            const nodes = Array.from(document.querySelectorAll('*'));
            const el = nodes.find((node) => node.children.length === 0 && (node.textContent || '').trim().startsWith('请选择星图任务'));
            if (!el) return 'no-text';
            let current = el;
            for (let i = 0; i < 6 && current; i += 1) {
                try { current.click(); } catch (error) { /* ignore */ }
                const modalTitle = Array.from(document.querySelectorAll('*')).find(
                    (n) => n.children.length === 0 && (n.textContent || '').trim() === '选择星图任务'
                );
                if (modalTitle) return 'clicked@' + i;
                current = current.parentElement;
            }
            return 'no-modal';
        }""")
        log(f"星图任务入口点击: {clicked}")
        if clicked == "no-text":
            page.screenshot(path=str(out_dir / "starmap-no-entry.png"), full_page=True)
            return False, "当前账号发布页未出现「请选择星图任务」入口（可能缺少星图资格），已中止防错发"

        modal_deadline = time.time() + (2.5 if base_url else 10.0)
        modal_opened = False
        while time.time() < modal_deadline:
            if _starmap_modal_visible(page):
                modal_opened = True
                break
            page.wait_for_timeout(200 if base_url else 400)
        if not modal_opened:
            page.screenshot(path=str(out_dir / "starmap-no-modal.png"), full_page=True)
            return False, "点击后未弹出「选择星图任务」列表，已中止防错发"

        # 真实页面弹窗打开后任务列表仍在「加载中…」，必须等列表加载完成再判定，避免误判 0 条
        list_timeout = 6.0 if base_url else 22.0
        list_deadline = time.time() + list_timeout
        candidate_texts = _starmap_candidate_texts(page)
        while time.time() < list_deadline:
            candidate_texts = _starmap_candidate_texts(page)
            if candidate_texts:
                break
            if _starmap_empty_state_visible(page):
                break
            page.wait_for_timeout(250 if base_url else 500)

        kw_norm = _normalize_starmap_text(kw)
        match_idx, matched_text, match_mode = _starmap_pick_candidate(kw, candidate_texts)

        # 列表未命中时，使用弹窗搜索框（输入任务Id/任务名称）按关键词筛选后再匹配
        if match_idx < 0:
            search_input = page.locator(
                "input[placeholder*='任务Id'], input[placeholder*='任务ID'], input[placeholder*='任务id'], input[placeholder*='任务名称'], input[placeholder*='输入任务']"
            ).first
            if search_input.count():
                try:
                    search_input.click(timeout=3000)
                    search_input.fill("")
                    search_input.fill(kw)
                    page.wait_for_timeout(350)
                    try:
                        search_input.press("Enter")
                    except Exception:  # noqa: BLE001
                        pass
                    search_deadline = time.time() + (4.0 if base_url else 8.0)
                    while time.time() < search_deadline:
                        page.wait_for_timeout(250 if base_url else 500)
                        candidate_texts = _starmap_candidate_texts(page)
                        match_idx, matched_text, match_mode = _starmap_pick_candidate(kw, candidate_texts)
                        if match_idx >= 0:
                            break
                except Exception as exc:  # noqa: BLE001
                    log(f"星图任务搜索框筛选跳过: {str(exc)[:80]}")

        target_locator = None
        if match_idx >= 0:
            try:
                target_locator = _starmap_row_locator(page).nth(match_idx)
            except Exception:  # noqa: BLE001
                target_locator = None
        if target_locator is None:
            # 兜底仅在弹窗容器内按包含/模糊匹配，避免命中页面背景标题/文件名导致误选
            try:
                modal = page.locator(
                    "[role='dialog'], .semi-modal, .semi-modal-content, [class*='modal-content'], [class*='ModalContent']"
                ).filter(has_text="选择星图任务").first
                if modal.count():
                    modal_texts = _starmap_candidate_texts(page, modal)
                    modal_idx, modal_text, _modal_mode = _starmap_pick_candidate(kw, modal_texts)
                    if modal_idx >= 0:
                        target_locator = _starmap_row_locator(page, modal).nth(modal_idx)
                        matched_text = modal_text
                        candidate_texts = modal_texts
                    else:
                        kw_node = modal.get_by_text(kw, exact=False).first
                        if kw_node.count():
                            txt = (kw_node.inner_text() or kw).strip()
                            if kw_norm and kw_norm in _normalize_starmap_text(txt):
                                target_locator = kw_node
                                matched_text = txt
            except Exception:  # noqa: BLE001
                pass
        total = len(candidate_texts)
        if target_locator is None:
            page.screenshot(path=str(out_dir / "starmap-task-not-found.png"), full_page=True)
            return False, f"星图任务列表中未找到匹配「{kw}」的任务（共 {total} 条，已等待列表加载并尝试搜索），禁止盲选或错发"
        if match_mode == "fuzzy":
            log(f"星图任务近似匹配（{match_mode}）: 「{kw}」→「{matched_text[:60]}」")

        # 选中目标行：真实页面单选框位于行容器左侧 label.semi-radio（不能用文字框坐标偏移盲点）
        selected = False
        info = _starmap_target_radio_info(target_locator)
        if info.get("checked"):
            selected = True
        if not selected and info.get("mode") in ("radio", "row") and info.get("x") is not None:
            try:
                page.mouse.click(float(info["x"]), float(info["y"]))
                page.wait_for_timeout(250 if base_url else 450)
            except Exception:  # noqa: BLE001
                pass
            selected = _starmap_row_selected(target_locator)
        if not selected:
            # 兜底：直接点击任务行文字/标签（兼容旧页面与 mock 行点击选中）
            try:
                target_locator.click(timeout=4000, force=True)
                page.wait_for_timeout(250 if base_url else 450)
            except Exception:  # noqa: BLE001
                pass
            selected = _starmap_row_selected(target_locator)
        if not selected:
            # 再兜底：用 JS 点击行内 label/单选框
            try:
                target_locator.evaluate("""(el) => {
                    let cur = el;
                    for (let i = 0; i < 10 && cur; i += 1) {
                        const lab = cur.querySelector && cur.querySelector('label.semi-radio, .semi-radio');
                        if (lab) { try { lab.click(); } catch (e) {} return; }
                        cur = cur.parentElement;
                    }
                }""")
                page.wait_for_timeout(250 if base_url else 450)
                selected = _starmap_row_selected(target_locator)
            except Exception:  # noqa: BLE001
                pass

        if not selected:
            page.screenshot(path=str(out_dir / "starmap-select-fail.png"), full_page=True)
            return False, f"未能选中星图任务「{kw}」的单选框，已中止防错发"

        # 点击弹窗底部「确定」按钮（限定在弹窗容器/按钮角色内，避免误点页面其他「确定」）
        modal_loc = page.locator(
            "[role='dialog'], .semi-modal, .semi-modal-content, [class*='modal-content'], [class*='ModalContent']"
        ).filter(has_text="选择星图任务").first
        confirm_btn = None
        if modal_loc.count():
            try:
                cand = modal_loc.get_by_role("button", name="确定").first
                if cand.count() and cand.is_visible():
                    confirm_btn = cand
            except Exception:  # noqa: BLE001
                confirm_btn = None
        if confirm_btn is None:
            try:
                cand = page.get_by_role("button", name="确定").last
                if cand.count() and cand.is_visible():
                    confirm_btn = cand
            except Exception:  # noqa: BLE001
                confirm_btn = None
        if confirm_btn is None:
            cand = page.get_by_text("确定", exact=True)
            if cand.count():
                confirm_btn = cand.last
        if confirm_btn is not None:
            try:
                confirm_btn.click(timeout=4000, force=True)
            except Exception:  # noqa: BLE001
                pass
            page.wait_for_timeout(400 if base_url else 900)

        # 严格回读验证：弹窗必须真实关闭 + 表单回显任务名称 + 真实站点不再显示「请选择星图任务」占位
        matched_core = _normalize_starmap_text(re.sub(r"^\s*任务\s*[:：]\s*", "", matched_text or ""))
        verify_deadline = time.time() + (2.0 if base_url else 6.0)
        verify_ok = False
        last_state = {"modal_open": True, "placeholder_gone": False, "has_echo": False}
        while time.time() < verify_deadline:
            page.wait_for_timeout(200 if base_url else 500)
            modal_open = _starmap_modal_visible(page)
            body_after = page.inner_text("body")
            body_after_norm = _normalize_starmap_text(body_after)
            has_echo = (bool(matched_core) and matched_core[:12] in body_after_norm) or (bool(kw_norm) and kw_norm in body_after_norm)
            placeholder_gone = "请选择星图任务" not in body_after
            last_state = {"modal_open": modal_open, "placeholder_gone": placeholder_gone, "has_echo": has_echo}
            if not modal_open and has_echo and (placeholder_gone or bool(base_url)):
                verify_ok = True
                break
        if not verify_ok:
            page.screenshot(path=str(out_dir / "starmap-verify-fail.png"), full_page=True)
            return False, (
                f"星图任务「{kw}」确认后未真正挂载到表单（弹窗仍打开={last_state['modal_open']}，"
                f"占位文案仍存在={not last_state['placeholder_gone']}，任务回显={last_state['has_echo']}），已中止防错发"
            )

        emit_event(json_events, "stage", stage="attaching_task", progress=84, message=f"星图任务已挂载：{matched_text[:60]}")
        log(f"星图任务已匹配并挂载: {matched_text[:60]}")
        return True, matched_text[:80]
    except Exception as exc:  # noqa: BLE001
        return False, f"星图任务挂载异常：{str(exc)[:120]}"


def wait_manual_starmap_publish(
    page,
    out_dir: Path,
    json_events: bool,
    *,
    base_url: str = "",
    timeout_sec: int | None = None,
) -> tuple[str, str]:
    """星图自动匹配失败后保留发布页面，等待本人手动选择任务并点击「发布」；检测到成功回执即返回状态。"""
    if timeout_sec is None:
        timeout_sec = 1800
    poll_ms = 250 if base_url else 1500
    deadline = time.time() + max(1, int(timeout_sec))
    last_gate = ""
    baseline_body = ""
    try:
        baseline_body = page.inner_text("body")
    except Exception:  # noqa: BLE001
        baseline_body = ""
    while time.time() < deadline:
        try:
            if page.is_closed():
                return "closed", "等待期间浏览器窗口已被关闭，未检测到发布成功回执"
        except Exception:  # noqa: BLE001
            return "closed", "等待期间浏览器窗口已被关闭，未检测到发布成功回执"
        try:
            receipt_el = page.locator("[data-receipt-state]").first
            if receipt_el.count():
                rs = (receipt_el.get_attribute("data-receipt-state") or "").strip()
                txt = (receipt_el.inner_text() or "").strip()
                if rs in ("published", "under_review", "submitted", "draft"):
                    return rs, txt[:120] or rs
            cur_url = page.url or ""
            if "/content/manage" in cur_url or "/content/list" in cur_url:
                return "published", "已跳转至作品管理页"
            body = page.inner_text("body")
            if any(k in body and k not in baseline_body for k in ("草稿保存成功", "已保存草稿", "暂存成功", "已存入草稿")):
                return "draft", "检测到草稿保存成功"
            if any(k in body and k not in baseline_body for k in ("发布成功", "作品发布成功", "发布完成", "已成功发布")):
                return "published", "检测到发布成功提示"
            if any(k in body and k not in baseline_body for k in ("作品审核中", "已提交审核", "审核中")):
                return "under_review", "检测到作品审核中提示"
            if any(k in body and k not in baseline_body for k in ("提交成功",)):
                return "submitted", "检测到提交成功提示"
            gate = detect_verification_gate(page)
            if gate and gate != last_gate:
                last_gate = gate
                msg = f"检测到平台验证（{gate}），请在浏览器中完成验证后继续手动选择星图任务并点击「发布」…"
                log(msg)
                emit_event(json_events, "stage", stage="manual_starmap", progress=86, message=msg)
        except Exception:  # noqa: BLE001
            pass
        try:
            page.wait_for_timeout(poll_ms)
        except Exception:  # noqa: BLE001
            return "closed", "等待期间浏览器窗口已被关闭，未检测到发布成功回执"
    try:
        page.screenshot(path=str(out_dir / "starmap-manual-timeout.png"), full_page=True)
    except Exception:  # noqa: BLE001
        pass
    return "timeout", "等待手动选择星图任务并点击发布超时，未检测到发布成功回执"


def launch_context(p, profile_dir: Path, headless: bool):
    profile_dir.mkdir(parents=True, exist_ok=True)
    kwargs = dict(
        user_data_dir=str(profile_dir),
        headless=headless,
        no_viewport=True,
        locale="zh-CN",
        timezone_id="Asia/Shanghai",
        args=[
            "--disable-blink-features=AutomationControlled",
            "--start-maximized",
            "--force-device-scale-factor=1",
        ],
    )
    try:
        return p.chromium.launch_persistent_context(channel="chrome", **kwargs)
    except Exception:  # noqa: BLE001
        return p.chromium.launch_persistent_context(**kwargs)


def run_auth_check(args, profile_dir: Path, out_dir: Path, urls: dict[str, str]) -> int:
    emit_event(args.json_events, "stage", stage="opening_page", progress=20, message="正在打开抖音创作者中心校验登录态…")
    kill_stale_profile(profile_dir)
    with sync_playwright() as p:
        ctx = launch_context(p, profile_dir, headless=args.headless)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto(urls["home"], wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(2000)
        kill_onboarding(page)

        verify_reason = detect_verification_gate(page)
        if verify_reason:
            emit_event(
                args.json_events,
                "auth",
                loggedIn=False,
                needsVerification=True,
                reason=verify_reason,
                message=f"触发平台验证（{verify_reason}），请本人重新授权完成验证",
            )
            ctx.close()
            return 9

        logged_in, detected = detect_login_state(page)
        if not logged_in:
            emit_event(
                args.json_events,
                "auth",
                loggedIn=False,
                detectedIdentity="",
                message="当前隔离会话未登录或登录已过期",
            )
            ctx.close()
            return 3

        matched = identity_matches(args.expected_identity, detected)
        emit_event(
            args.json_events,
            "auth",
            loggedIn=True,
            detectedIdentity=detected,
            expectedIdentity=args.expected_identity,
            identityMatched=matched,
            message=(
                f"登录有效（当前身份：{detected or '未识别昵称'}）"
                if matched
                else f"账号身份不匹配：期望「{args.expected_identity}」，实际「{detected or '未识别'}」"
            ),
        )
        ctx.close()
        return 0 if matched else 7


def run_interactive_login(args, profile_dir: Path, urls: dict[str, str]) -> int:
    emit_event(args.json_events, "stage", stage="opening_page", progress=15, message="正在打开官方抖音创作者登录页，请本人扫码/验证…")
    kill_stale_profile(profile_dir)
    with sync_playwright() as p:
        ctx = launch_context(p, profile_dir, headless=False)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto(urls["home"], wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(2000)
        log("已打开官方登录页：请本人完成扫码或短信验证（最长等待 5 分钟）")
        deadline = time.time() + 300
        logged_in = False
        detected = ""
        while time.time() < deadline:
            try:
                if page.is_closed():
                    break
            except Exception:  # noqa: BLE001
                break
            ok, nick = detect_login_state(page)
            if ok:
                # 再确认一次：扫码后手机未点「确认登录」时页面仍属登录过渡态，不能提前关窗
                page.wait_for_timeout(2000)
                try:
                    if page.is_closed():
                        break
                except Exception:  # noqa: BLE001
                    break
                ok2, nick2 = detect_login_state(page)
                if not ok2:
                    page.wait_for_timeout(1500)
                    continue
                logged_in = True
                detected = nick2 or nick
                break
            page.wait_for_timeout(2000)

        matched = identity_matches(args.expected_identity, detected) if logged_in else False
        emit_event(
            args.json_events,
            "auth",
            loggedIn=logged_in,
            detectedIdentity=detected,
            expectedIdentity=args.expected_identity,
            identityMatched=matched,
            message=(
                f"重新授权成功（当前身份：{detected or '已登录'}）"
                if (logged_in and matched)
                else (
                    f"已登录但账号不匹配：期望「{args.expected_identity}」，实际「{detected or '未识别'}」"
                    if logged_in
                    else "登录未完成或窗口已关闭"
                )
            ),
        )
        ctx.close()
        if not logged_in:
            return 3
        return 0 if matched else 7


def run_duplicate_check(args, profile_dir: Path, urls: dict[str, str], base_url: str = "") -> int:
    needle = str(args.title or "").strip()
    kill_stale_profile(profile_dir)
    with sync_playwright() as p:
        ctx = launch_context(p, profile_dir, headless=args.headless)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        start_url = urls["home"] if (args.expected_identity and not base_url) else urls["manage"]
        page.goto(start_url, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(1200 if base_url else 2200)
        kill_onboarding(page)

        ok, nick, verify_reason = _verify_identity_via_home_fallback(page, urls, args.expected_identity, base_url)
        if verify_reason:
            emit_event(
                args.json_events,
                "duplicate_check",
                checked=False,
                found=False,
                needsVerification=True,
                manageUrl=urls["official_manage"],
                message=f"查重时触发抖音安全验证（{verify_reason}），请本人打开作品管理页核查",
            )
            ctx.close()
            return 9

        if not ok:
            emit_event(
                args.json_events,
                "duplicate_check",
                checked=False,
                found=False,
                manageUrl=urls["official_manage"],
                message="抖音登录态已失效，无法自动查重，请重新授权或人工核对作品管理页",
            )
            ctx.close()
            return 3

        if args.expected_identity and not identity_matches(args.expected_identity, nick):
            emit_event(
                args.json_events,
                "duplicate_check",
                checked=False,
                found=False,
                detectedIdentity=nick,
                manageUrl=urls["official_manage"],
                message=f"查重拦截：当前登录身份「{nick or '未识别'}」与期望「{args.expected_identity}」不符",
            )
            ctx.close()
            return 7

        if urls["manage"].rstrip("/") not in (page.url or ""):
            page.goto(urls["manage"], wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(1200 if base_url else 2200)

        body = page.inner_text("body")[:6000]
        found = bool(needle and needle[:16] in body)
        post_id = extract_post_id(page, page.url or "") if found else ""
        status_hint = "under_review" if (found and "审核中" in body) else ("published" if found else "not_found")
        emit_event(
            args.json_events,
            "duplicate_check",
            checked=True,
            found=found,
            matchedTitle=needle if found else "",
            postId=post_id,
            statusHint=status_hint,
            detectedIdentity=nick,
            manageUrl=urls["official_manage"],
            message=(
                f"在抖音作品管理页查到同名作品「{needle[:24]}」（{RECEIPT_STATE_LABELS.get(status_hint, status_hint)}），已阻止重复提交"
                if found
                else f"已在抖音作品管理页查重，未发现同名作品「{needle[:24]}」，可安全重试"
            ),
        )
        ctx.close()
        return 0


def _verify_identity_via_home_fallback(page, urls: dict[str, str], expected_identity: str, base_url: str) -> tuple[bool, str, str]:
    """核验登录与账号身份：若当前页（如 /content/manage 仅显示头像）未渲染昵称/抖音号，则先访问 /home 获取准确身份，避免误报「未识别」。
    返回 (logged_in, detected_identity, verify_reason)。
    """
    verify_reason = detect_verification_gate(page)
    if verify_reason:
        return False, "", verify_reason
    ok, nick = detect_login_state(page)
    if not ok:
        return False, "", ""
    if expected_identity and not identity_matches(expected_identity, nick):
        # 抖音 /content/manage 顶部常仅显示头像，切到 /home 核验完整「抖音号/昵称」
        if urls.get("home") and urls["home"].rstrip("/") not in (page.url or ""):
            page.goto(urls["home"], wait_until="domcontentloaded", timeout=60000)
            wait_rounds = 2 if base_url else 8
            for _ in range(wait_rounds):
                page.wait_for_timeout(450 if base_url else 600)
                kill_onboarding(page)
                vr = detect_verification_gate(page)
                if vr:
                    return False, "", vr
                ok2, nick2 = detect_login_state(page)
                if not ok2:
                    return False, "", ""
                if nick2:
                    nick = nick2
                    if identity_matches(expected_identity, nick):
                        break
    return True, nick, ""


def run_fetch_record(args, profile_dir: Path, urls: dict[str, str], base_url: str) -> int:
    """只读补查抖音目标作品的实际发文日期（北京时间）与真实分享链接：严禁触发发布、评论或置顶。"""
    if read_publish_record_on_page is None:
        emit_event(
            args.json_events,
            "publish_record",
            checked=False,
            found=False,
            message="缺少只读记录读取模块 publish_record_reader.py",
        )
        return 1
    kill_stale_profile(profile_dir)
    with sync_playwright() as p:
        ctx = launch_context(p, profile_dir, headless=args.headless)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        observed_items = attach_work_list_observer(page, "douyin", allow_loopback=bool(base_url)) if attach_work_list_observer else None
        # 先在 /home（或有 expected_identity 时先核验首页完整抖音号）避免 /content/manage 仅显示头像导致「未识别」
        start_url = urls["home"] if (args.expected_identity and not base_url) else urls["manage"]
        page.goto(start_url, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(900 if base_url else 2500)
        kill_onboarding(page)

        ok, nick, verify_reason = _verify_identity_via_home_fallback(page, urls, args.expected_identity, base_url)
        if verify_reason:
            emit_event(
                args.json_events,
                "publish_record",
                checked=False,
                found=False,
                needsVerification=True,
                manageUrl=urls["official_manage"],
                message=f"补查记录时触发抖音安全验证（{verify_reason}），禁止绕过，请本人处理后再试",
            )
            ctx.close()
            return 9

        if not ok:
            emit_event(
                args.json_events,
                "publish_record",
                checked=False,
                found=False,
                manageUrl=urls["official_manage"],
                message="抖音隔离会话未登录或已过期，请重新授权后再补查发文记录",
            )
            ctx.close()
            return 3

        if args.expected_identity and not identity_matches(args.expected_identity, nick):
            emit_event(
                args.json_events,
                "publish_record",
                checked=False,
                found=False,
                identityMismatch=True,
                detectedIdentity=nick,
                manageUrl=urls["official_manage"],
                message=f"防错号拦截：当前登录身份「{nick or '未识别'}」与期望「{args.expected_identity}」不符，已中止读取分享链接",
            )
            ctx.close()
            return 7

        rec = read_publish_record_on_page(
            page,
            "douyin",
            manage_url=urls["manage"],
            official_manage_url=urls["official_manage"],
            expected_identity=args.expected_identity,
            detected_identity=nick,
            post_id=args.post_id,
            title=args.title,
            post_url=args.post_url,
            allow_loopback=bool(base_url),
            observed_items=observed_items,
        )
        emit_event(args.json_events, "publish_record", **rec)
        ctx.close()
        if rec.get("identityMismatch"):
            return 7
        return 0


def _resolve_post_target_url(urls: dict[str, str], base_url: str, post_id: str, post_url: str) -> str:
    if base_url:
        if post_url and post_url.startswith(base_url) and "/post/" in post_url:
            return post_url
        return f"{base_url}/douyin/post/{post_id}"
    # Real Douyin creator backend: comment input & pin only exist inside 评论管理（interactive/comment）.
    # The publishedUrl is usually creator.douyin.com/creator-micro/content/manage (作品管理 list page),
    # which has NO comment input box — that was the root cause of "页面未找到评论输入框".
    return urls.get("comment_manage") or COMMENT_MANAGE


def _dismiss_comment_popups(page) -> None:
    for txt in ("知道了", "我知道了"):
        try:
            btn = page.get_by_role("button", name=txt, exact=True).first
            if btn.count() and btn.is_visible():
                btn.click(timeout=1500)
                page.wait_for_timeout(200)
        except Exception:  # noqa: BLE001
            pass


def _find_comment_input(page):
    """定位评论输入框（兼容本地模拟页 data-role 与抖音评论管理真实 DOM）。"""
    selectors = (
        "[data-role='comment-input']",
        "textarea[placeholder*='评论']",
        "input[placeholder*='评论']",
        "[contenteditable='true'][data-placeholder*='评论']",
        "[contenteditable='true'][aria-label*='评论']",
        ".comment-input textarea",
        ".comment-input [contenteditable='true']",
        "[class*='comment'] textarea",
        "[class*='comment'] [contenteditable='true']",
        "textarea[placeholder*='回复']",
    )
    for sel in selectors:
        try:
            loc = page.locator(sel)
            for i in range(min(loc.count(), 8)):
                cand = loc.nth(i)
                if cand.is_visible():
                    return cand
        except Exception:  # noqa: BLE001
            continue
    # Generic visible textarea that is not a search box
    try:
        loc = page.locator("textarea")
        for i in range(min(loc.count(), 6)):
            cand = loc.nth(i)
            if not cand.is_visible():
                continue
            meta = cand.evaluate("el => ((el.getAttribute('placeholder') || '') + ' ' + (el.getAttribute('aria-label') || '') + ' ' + (el.className || ''))")
            if "搜索" in str(meta) or "search" in str(meta).lower():
                continue
            return cand
    except Exception:  # noqa: BLE001
        pass
    return None


def _click_post_entry_on_comment_page(page, post_id: str, title: str) -> dict[str, Any]:
    """在抖音评论管理页按作品 ID/标题定位目标作品并打开其评论面板。"""
    try:
        return page.evaluate(
            """(arg) => {
                const needles = [arg.postId || '', arg.title || '', String(arg.title || '').replace(/[《》]/g, '').trim()].filter((x) => x && x.length >= 2);
                if (!needles.length) return { clicked: false, reason: 'no_needle' };
                const all = Array.from(document.querySelectorAll('div, li, article, section, tr, td, span, a, p, strong, b, em, h1, h2, h3, h4, label'));
                const visible = (el) => {
                    try {
                        const r = el.getBoundingClientRect();
                        return r.width > 0 && r.height > 0;
                    } catch (e) { return false; }
                };
                for (const needle of needles) {
                    const deep = all.filter((el) => {
                        if (!visible(el)) return false;
                        if (el.closest('textarea, input, script, style')) return false;
                        const txt = (el.innerText || '').trim();
                        if (!txt.includes(needle)) return false;
                        return !Array.from(el.children).some((c) => ((c.innerText || '').includes(needle)));
                    });
                    for (const cand of deep.slice(0, 6)) {
                        let row = cand;
                        for (let i = 0; i < 8 && row && row !== document.body; i++) {
                            const btns = Array.from(row.querySelectorAll('button, a, [role="button"], span, div'));
                            const hit = btns.find((b) => {
                                if (!visible(b)) return false;
                                const t = (b.innerText || '').trim();
                                return /^(评论|评论管理|查看评论|管理评论|详情|查看)$/.test(t);
                            });
                            if (hit && hit !== row) {
                                hit.click();
                                return { clicked: true, needle, via: 'button', label: (hit.innerText || '').trim() };
                            }
                            row = row.parentElement;
                        }
                        try {
                            cand.click();
                            return { clicked: true, needle, via: 'row' };
                        } catch (e) { /* try next */ }
                    }
                }
                return { clicked: false, reason: 'post_not_found' };
            }""",
            {"postId": post_id or "", "title": title or ""},
        )
    except Exception as exc:  # noqa: BLE001
        return {"clicked": False, "reason": str(exc)[:80]}


def _open_target_comments_panel(page, post_id: str, title: str, out_dir: Path, base_url: str) -> dict[str, Any]:
    """进入目标作品的评论面板；兼容直接可评论页、需点击作品行进入、需页内搜索三类真实页面。"""
    _dismiss_comment_popups(page)
    page.wait_for_timeout(500 if base_url else 1800)
    box = _find_comment_input(page)
    if box is not None:
        return {"ok": True, "box": box, "via": "direct"}

    click_res = _click_post_entry_on_comment_page(page, post_id, title)
    if click_res.get("clicked"):
        page.wait_for_timeout(700 if base_url else 2200)
        _dismiss_comment_popups(page)
        box = _find_comment_input(page)
        if box is not None:
            return {"ok": True, "box": box, "via": click_res.get("via") or "row"}

    # 尝试使用评论管理页的搜索框按作品标题/ID 搜索后再打开作品评论
    needle = str(title or "").replace("《", "").replace("》", "").strip() or str(post_id or "")
    for sel in ("input[placeholder*='搜索']", "input[type='search']", "input[placeholder*='作品']"):
        try:
            search = page.locator(sel).first
            if search.count() and search.is_visible():
                search.click(timeout=2000)
                search.fill(needle)
                search.press("Enter")
                page.wait_for_timeout(900 if base_url else 2200)
                _dismiss_comment_popups(page)
                box = _find_comment_input(page)
                if box is not None:
                    return {"ok": True, "box": box, "via": "search"}
                click_res2 = _click_post_entry_on_comment_page(page, post_id, title)
                if click_res2.get("clicked"):
                    page.wait_for_timeout(700 if base_url else 2200)
                    box = _find_comment_input(page)
                    if box is not None:
                        return {"ok": True, "box": box, "via": "search+row"}
                break
        except Exception:  # noqa: BLE001
            continue

    try:
        shot = out_dir / f"comment-panel-missing-{post_id or 'unknown'}.png"
        page.screenshot(path=str(shot), full_page=True)
    except Exception:  # noqa: BLE001
        pass
    return {"ok": False, "box": None, "via": "none", "click": click_res}


def _inspect_comments_dom(page, expected_identity: str, target_text: str, target_comment_id: str = "") -> dict[str, Any]:
    """回读当前作品评论列表：核验作品 ID、号主身份、目标评论 ID、是否置顶以及是否已有其他置顶评论。

    兼容本地模拟页的 data-* 标记，并对抖音评论管理真实混淆 DOM 做通用行定位与打标。
    """
    try:
        data = page.evaluate(
            """(arg) => {
                const targetText = String(arg.targetText || '').trim();
                document.querySelectorAll('[data-aiv-comment-row],[data-aiv-pin-btn],[data-aiv-more-btn],[data-aiv-other-pin]').forEach((el) => {
                    el.removeAttribute('data-aiv-comment-row');
                    el.removeAttribute('data-aiv-pin-btn');
                    el.removeAttribute('data-aiv-more-btn');
                    el.removeAttribute('data-aiv-other-pin');
                });
                const visible = (el) => {
                    try {
                        const r = el.getBoundingClientRect();
                        return r.width > 0 && r.height > 0;
                    } catch (e) { return false; }
                };
                const postEl = document.querySelector('[data-post-id]');
                const postId = postEl ? (postEl.getAttribute('data-post-id') || '').trim() : '';
                const nodes = Array.from(document.querySelectorAll('[data-comment-id], .comment-item'));
                const comments = nodes.map((el) => {
                    const cid = (el.getAttribute('data-comment-id') || '').trim();
                    const author = (el.getAttribute('data-author') || (el.querySelector('.comment-author')?.textContent || '')).trim();
                    const text = (el.getAttribute('data-text') || (el.querySelector('.comment-text')?.textContent || el.textContent || '')).trim();
                    const pinnedAttr = (el.getAttribute('data-pinned') || '').toLowerCase();
                    const hasPinBadge = !!el.querySelector('[data-pinned-badge], .pinned-badge') || /已置顶|置顶评论/.test(el.textContent || '');
                    const pinned = pinnedAttr === 'true' || pinnedAttr === '1' || hasPinBadge;
                    const pinBtn = el.querySelector('[data-action="pin"], button.pin-btn');
                    const pinDisabled = pinBtn ? (pinBtn.disabled || pinBtn.getAttribute('aria-disabled') === 'true') : true;
                    if (pinBtn && !pinDisabled && visible(pinBtn)) pinBtn.setAttribute('data-aiv-pin-btn', '1');
                    return { commentId: cid, author, text, pinned, hasPinButton: !!pinBtn, pinDisabled };
                });

                if (!comments.length && targetText) {
                    const all = Array.from(document.querySelectorAll('div, li, article, section, tr, td, span, a, p, strong, b, em, h1, h2, h3, h4, label'));
                    const deep = all.filter((el) => {
                        if (!visible(el)) return false;
                        if (el.closest('textarea, input, script, style')) return false;
                        const txt = (el.innerText || '').trim();
                        if (!txt.includes(targetText)) return false;
                        return !Array.from(el.children).some((c) => (((c.innerText || '') || '').includes(targetText)));
                    });
                    let targetRow = null;
                    for (const cand of deep.slice(0, 8)) {
                        let root = cand;
                        for (let i = 0; i < 8 && root && root !== document.body; i++) {
                            const acts = Array.from(root.querySelectorAll('button, [role="button"], a, span, div')).filter((b) => {
                                if (!visible(b)) return false;
                                const t = (b.innerText || '').trim();
                                return t && t.length <= 10 && /(回复|删除|置顶|更多|展开|收起)/.test(t);
                            });
                            if (acts.length && (root.innerText || '').trim().length <= 800) break;
                            root = root.parentElement;
                        }
                        if (root && root !== document.body) {
                            targetRow = root;
                            break;
                        }
                    }
                    if (targetRow) {
                        targetRow.setAttribute('data-aiv-comment-row', '1');
                        const rowText = (targetRow.innerText || '').trim();
                        const pinned = /已置顶|置顶评论/.test(rowText) || !!targetRow.querySelector('[data-pinned-badge], .pinned-badge');
                        let author = '';
                        const authorEl = targetRow.querySelector('[class*="author"], [class*="user-name"], [class*="userName"], [class*="nickname"]');
                        if (authorEl) author = (authorEl.innerText || '').trim().slice(0, 40);
                        const clickable = Array.from(targetRow.querySelectorAll('button, [role="button"], a, span, div')).filter((b) => visible(b));
                        const pinBtn = clickable.find((b) => {
                            const t = (b.innerText || '').trim();
                            return t === '置顶' || t === '置顶评论';
                        });
                        if (pinBtn) pinBtn.setAttribute('data-aiv-pin-btn', '1');
                        else {
                            const moreBtn = clickable.find((b) => {
                                const t = (b.innerText || '').trim();
                                return /^(更多|展开|…|\\.\\.\\.)$/.test(t);
                            });
                            if (moreBtn) moreBtn.setAttribute('data-aiv-more-btn', '1');
                        }
                        comments.push({
                            commentId: (targetRow.getAttribute('data-comment-id') || targetRow.getAttribute('data-id') || '').trim(),
                            author,
                            text: targetText,
                            pinned,
                            hasPinButton: !!pinBtn,
                            pinDisabled: false,
                            generic: true
                        });
                    }
                    // Detect other pinned comment rows (never overwrite existing pin).
                    const pinBadges = all.filter((el) => {
                        if (!visible(el)) return false;
                        const t = (el.innerText || '').trim();
                        if (!/已置顶|置顶评论/.test(t) || t.length > 40) return false;
                        return !Array.from(el.children).some((c) => /已置顶|置顶评论/.test((c.innerText || '')));
                    });
                    let otherPinned = null;
                    for (const badge of pinBadges.slice(0, 6)) {
                        let root = badge;
                        for (let i = 0; i < 8 && root.parentElement && root !== document.body; i++) {
                            root = root.parentElement;
                            const txt = (root.innerText || '').trim();
                            if (txt.length > targetText.length + 4 && txt.length <= 800 && root.querySelector('button, [role="button"]')) break;
                        }
                        if (targetRow && (root === targetRow || root.contains(targetRow) || targetRow.contains(root))) continue;
                        if (root && root !== document.body) {
                            root.setAttribute('data-aiv-other-pin', '1');
                            otherPinned = {
                                commentId: (root.getAttribute('data-comment-id') || root.getAttribute('data-id') || '').trim(),
                                author: '',
                                text: (root.innerText || '').trim().slice(0, 80),
                                pinned: true
                            };
                            break;
                        }
                    }
                    if (otherPinned) {
                        comments.push({ commentId: otherPinned.commentId, author: '', text: otherPinned.text, pinned: true, hasPinButton: false, pinDisabled: true, generic: true, isOtherPinned: true });
                    }
                }

                const pinUnsupported = !!document.querySelector('[data-pin-unsupported="true"]') || /评论置顶功能已下线|无置顶权限/.test(document.body.innerText || '');
                return { postId, comments, pinUnsupported };
            }""",
            {"targetText": target_text or ""},
        )
    except Exception:  # noqa: BLE001
        return {"postId": "", "comments": [], "pinUnsupported": False, "matched": None, "existingOtherPinned": None}

    comments = data.get("comments") or []
    matched = None
    for c in comments:
        if c.get("isOtherPinned"):
            continue
        cid = str(c.get("commentId") or "")
        author = str(c.get("author") or "")
        text = str(c.get("text") or "")
        author_ok = (not expected_identity) or (not author.strip()) or identity_matches(expected_identity, author)
        if target_comment_id and cid == target_comment_id:
            if author_ok:
                matched = c
                break
        elif target_text and target_text.strip() in text:
            if author_ok:
                matched = c
                break

    existing_other_pinned = None
    for c in comments:
        if c.get("isOtherPinned"):
            existing_other_pinned = c
            break
        if c.get("pinned"):
            if matched and c.get("commentId") and c.get("commentId") == matched.get("commentId"):
                continue
            if target_comment_id and c.get("commentId") == target_comment_id:
                continue
            existing_other_pinned = c
            break

    return {
        "postId": str(data.get("postId") or ""),
        "comments": comments,
        "pinUnsupported": bool(data.get("pinUnsupported")),
        "matched": matched,
        "existingOtherPinned": existing_other_pinned,
    }


def run_query_comment(args, profile_dir: Path, urls: dict[str, str], base_url: str, out_dir: Path | None = None) -> int:
    """只读查询目标作品下是否已有当前发布账号的目标评论及置顶态（回执不明先查询，防止重复评论）。"""
    post_id = str(args.post_id or "").strip()
    if not post_id:
        emit_event(args.json_events, "comment_query", checked=False, found=False, pinned=False, message="缺少 --post-id")
        return 2
    kill_stale_profile(profile_dir)
    with sync_playwright() as p:
        ctx = launch_context(p, profile_dir, headless=args.headless)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto(urls["home"], wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(1200 if base_url else 2500)
        logged_in, detected = detect_login_state(page)
        if not logged_in:
            emit_event(args.json_events, "comment_query", checked=False, found=False, pinned=False, message="登录态失效，无法查询评论")
            ctx.close()
            return 3
        if args.expected_identity and not identity_matches(args.expected_identity, detected):
            emit_event(args.json_events, "comment_query", checked=False, found=False, pinned=False, message=f"账号身份不匹配：期望 {args.expected_identity}，实际 {detected}")
            ctx.close()
            return 7
        target_url = _resolve_post_target_url(urls, base_url, post_id, args.post_url)
        page.goto(target_url, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(1000 if base_url else 2500)
        _open_target_comments_panel(page, post_id, getattr(args, "title", ""), out_dir or profile_dir, base_url)
        inspected = _inspect_comments_dom(page, args.expected_identity or detected, args.comment_text, args.comment_id)
        if inspected["postId"] and inspected["postId"] != post_id:
            emit_event(args.json_events, "comment_query", checked=False, found=False, pinned=False, message=f"作品标识不匹配：期望 {post_id}，实际 {inspected['postId']}")
            ctx.close()
            return 1
        matched = inspected["matched"]
        if matched:
            pinned = bool(matched.get("pinned"))
            cid = str(matched.get("commentId") or args.comment_id or "")
            msg = (
                f"回读查询确认作品 {post_id} 下已存在该账号评论 {cid} 且已置顶"
                if pinned
                else f"回读查询确认作品 {post_id} 下已存在该账号评论 {cid}（未置顶），重试仅补置顶"
            )
            emit_event(args.json_events, "comment_query", checked=True, found=True, pinned=pinned, commentId=cid, message=msg)
        else:
            emit_event(args.json_events, "comment_query", checked=True, found=False, pinned=False, commentId="", message=f"作品 {post_id} 下未发现该账号的目标评论，可安全补发")
        ctx.close()
        return 0


def _try_select_collection(page, collection_name: str, base_url: str = "") -> tuple[str, str]:
    """在抖音发布页尝试将作品归入指定的引流合集（支持本地模拟页与官方创作页「添加到合集」）。"""
    target = str(collection_name or "").strip()
    if not target:
        return "not_applicable", ""
    try:
        # 1. 本地模拟页或原生 <select>
        sel = page.locator("[data-role='collection-select'], select[name='collection']").first
        if sel.count() and sel.is_visible():
            options = sel.evaluate("el => Array.from(el.options || []).map(o => ({v: o.value, t: (o.textContent || '').trim()}))")
            matched = next((o for o in options if o["t"] == target or o["v"] == target or target in o["t"]), None)
            if matched:
                sel.select_option(matched["v"])
                page.wait_for_timeout(200)
                return "selected", f"已自动归入引流合集「{matched['t'] or target}」"
            return "manual_create_needed", f"当前账号合集列表中未找到「{target}」，请发布后到合集管理创建并添加作品"

        # 2. 模拟页直接输入框
        inp = page.locator("[data-role='collection-input']").first
        if inp.count() and inp.is_visible():
            inp.fill(target)
            page.wait_for_timeout(200)
            return "selected", f"已填写引流合集「{target}」"

        # 3. 抖音创作者服务平台「添加到合集 / 请选择合集」下拉
        for trig_txt in ("请选择合集", "添加到合集", "选择合集"):
            trig = page.get_by_text(trig_txt, exact=False).first
            if trig.count() and trig.is_visible():
                trig.click(timeout=4000)
                page.wait_for_timeout(600 if not base_url else 200)
                opt = page.get_by_text(target, exact=False).last
                if opt.count() and opt.is_visible():
                    opt.click(timeout=4000)
                    page.wait_for_timeout(400)
                    return "selected", f"已自动归入引流合集「{target}」"
                page.keyboard.press("Escape")
                return "manual_create_needed", f"未在已有合集中命中「{target}」，请前往合集管理创建合集并添加作品"
    except Exception as exc:  # noqa: BLE001
        log(f"合集选择跳过: {str(exc)[:80]}")
    return "manual_create_needed", f"发布页未识别到可直接选中的合集「{target}」，请前往抖音合集管理创建并添加作品"


def _inspect_replies_dom(page, comment_id: str) -> list[dict[str, Any]]:
    """读取指定关键词主评论下的已有回复列表，用于楼中楼回复去重与回读核验。"""
    try:
        return page.evaluate(
            """(cid) => {
                const row = cid ? document.querySelector(`[data-comment-id="${cid}"]`) : document.querySelector('.comment-item');
                if (!row) return [];
                const nodes = Array.from(row.querySelectorAll('[data-reply-id], .reply-item'));
                return nodes.map((el) => ({
                    replyId: (el.getAttribute('data-reply-id') || '').trim(),
                    text: (el.getAttribute('data-text') || el.textContent || '').trim(),
                    imageId: (el.getAttribute('data-image-id') || '').trim(),
                    hasImage: !!el.querySelector('img') || el.getAttribute('data-has-image') === 'true'
                }));
            }""",
            comment_id or "",
        )
    except Exception:  # noqa: BLE001
        return []


def _send_single_reply(
    page,
    comment_id: str,
    *,
    text: str = "",
    image_path: str = "",
    out_dir: Path | None = None,
    base_url: str = "",
) -> bool:
    """在指定主评论下发送一条楼中楼文字或图片回复。"""
    row_sel = f"[data-comment-id='{comment_id}']" if comment_id else ".comment-item"
    row = page.locator(row_sel).first
    if not row.count():
        row = page.locator("[data-aiv-comment-row='1']").first
    scope = row if row.count() else page

    # 点击该主评论行的「回复」按钮以展开回复输入框
    for rsel in ("[data-action='reply']", "button.reply-btn", "button:has-text('回复')"):
        try:
            rb = scope.locator(rsel).first
            if rb.count() and rb.is_visible():
                rb.click(timeout=4000)
                page.wait_for_timeout(250 if base_url else 700)
                break
        except Exception:  # noqa: BLE001
            continue

    # 若发送引流图片，先定位回复区图片文件上传控件
    if image_path and Path(image_path).is_file():
        norm_img, norm_mime = prepare_upload_cover(image_path, out_dir or DEFAULT_OUT)
        payload = {
            "name": Path(norm_img).name,
            "mimeType": norm_mime or "image/png",
            "buffer": Path(norm_img).read_bytes(),
        }
        uploaded = False
        for isel in (
            "[data-role='reply-image-input']",
            "input[type='file'][accept*='image']",
            "input[type='file']",
        ):
            for holder in (scope, page):
                try:
                    cand = holder.locator(isel).first
                    if cand.count():
                        cand.set_input_files(payload)
                        uploaded = True
                        page.wait_for_timeout(300 if base_url else 1000)
                        break
                except Exception:  # noqa: BLE001
                    continue
            if uploaded:
                break
        if not uploaded:
            return False

    if text:
        rbox = None
        for bsel in (
            "[data-role='reply-input']",
            "textarea[placeholder*='回复']",
            "input[placeholder*='回复']",
            "[contenteditable='true']",
        ):
            for holder in (scope, page):
                try:
                    cand = holder.locator(bsel).first
                    if cand.count() and cand.is_visible():
                        rbox = cand
                        break
                except Exception:  # noqa: BLE001
                    continue
            if rbox is not None:
                break
        if rbox is None:
            return False
        rbox.click(timeout=4000)
        rbox.fill(text)

    send_btn = None
    for ssel in (
        "[data-role='reply-submit']",
        "button:has-text('发送回复')",
        "button:has-text('发送')",
        "button:has-text('回复')",
    ):
        for holder in (scope, page):
            try:
                cand = holder.locator(ssel).last
                if cand.count() and cand.is_visible() and not cand.is_disabled():
                    send_btn = cand
                    break
            except Exception:  # noqa: BLE001
                continue
        if send_btn is not None:
            break
    if send_btn is None:
        return False
    send_btn.click(timeout=6000)
    page.wait_for_timeout(450 if base_url else 1400)
    return True


def _execute_comment_replies(
    page,
    comment_id: str,
    plan: dict[str, Any],
    out_dir: Path,
    base_url: str,
    json_events: bool,
) -> dict[str, Any]:
    """在已确认发表的关键词主评论下，按所选子法发送文字拆字 / 图片 / 藏头诗楼中楼回复（带去重）。"""
    methods = plan.get("methods") if isinstance(plan.get("methods"), dict) else {}
    res: dict[str, Any] = {"text": None, "image": None, "acrostic": None}
    existing = _inspect_replies_dom(page, comment_id)

    if methods.get("text"):
        lines = [str(x).strip() for x in (plan.get("textReplies") or []) if str(x).strip()]
        sent = 0
        for line in lines:
            if any(line in (e.get("text") or "") for e in existing):
                sent += 1
                continue
            ok = _send_single_reply(page, comment_id, text=line, out_dir=out_dir, base_url=base_url)
            if ok:
                sent += 1
                existing = _inspect_replies_dom(page, comment_id)
        res["text"] = {"sent": sent, "total": len(lines), "lines": lines}
        emit_event(json_events, "stage", stage="commenting", progress=90, message=f"文字引流法回复完成：{sent}/{len(lines)} 条")

    if methods.get("image"):
        img_path = str(plan.get("imagePath") or "").strip()
        img_id = str(plan.get("imageId") or "").strip()
        img_name = str(plan.get("imageName") or img_id).strip()
        already_img = any(e.get("hasImage") for e in existing)
        if already_img:
            sent_img = True
        elif img_path and Path(img_path).is_file():
            sent_img = _send_single_reply(page, comment_id, image_path=img_path, out_dir=out_dir, base_url=base_url)
            existing = _inspect_replies_dom(page, comment_id)
        else:
            sent_img = False
        res["image"] = {"sent": bool(sent_img), "imageId": img_id, "imageName": img_name}
        emit_event(json_events, "stage", stage="commenting", progress=91, message=f"图片引流法回复：{'成功' if sent_img else '需手动补充'}（{img_name}）")

    if methods.get("acrostic"):
        poem = str(plan.get("acrosticText") or "").strip()
        first_line = poem.splitlines()[0].strip() if poem else ""
        already_poem = bool(first_line and any(first_line in (e.get("text") or "") for e in existing))
        if already_poem:
            sent_poem = True
        elif poem:
            sent_poem = _send_single_reply(page, comment_id, text=poem, out_dir=out_dir, base_url=base_url)
        else:
            sent_poem = False
        res["acrostic"] = {"sent": bool(sent_poem)}
        emit_event(json_events, "stage", stage="commenting", progress=92, message=f"藏头诗引流法回复：{'成功' if sent_poem else '需手动补充'}")

    return res


def run_comment_and_pin(args, profile_dir: Path, out_dir: Path, urls: dict[str, str], base_url: str, pin_only: bool = False) -> int:
    """在确认作品已发布并取得可核实 postId 后，用同一发布账号隔离会话发关键词主评、按所选引流法楼中楼回复、置顶并回读核验。"""
    post_id = str(args.post_id or "").strip()
    comment_plan: dict[str, Any] = {}
    if getattr(args, "comment_plan_file", "") and Path(args.comment_plan_file).is_file():
        try:
            comment_plan = json.loads(Path(args.comment_plan_file).read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            comment_plan = {}
    comment_text = str(comment_plan.get("keywordText") or args.comment_text or "").strip()
    comment_id = str(args.comment_id or "").strip()
    if not post_id:
        emit_event(args.json_events, "error", code="post_id_missing", message="缺少可核实的作品标识（postId），禁止执行评论或置顶")
        return 2
    if not pin_only and not comment_text:
        emit_event(args.json_events, "error", code="comment_text_missing", message="缺少已确认的评论正文，禁止评论")
        return 2
    if pin_only and not comment_id:
        emit_event(args.json_events, "error", code="comment_id_missing", message="仅重试置顶时缺少已保存的 commentId")
        return 2

    kill_stale_profile(profile_dir)
    with sync_playwright() as p:
        ctx = launch_context(p, profile_dir, headless=args.headless)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()

        page.goto(urls["home"], wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(1200 if base_url else 2500)
        verify_reason = detect_verification_gate(page)
        if verify_reason:
            emit_event(args.json_events, "error", code="needs_manual_verification", message=f"评论前触发平台安全验证（{verify_reason}），禁止绕过")
            ctx.close()
            return 9
        logged_in, detected = detect_login_state(page)
        if not logged_in:
            emit_event(args.json_events, "error", code="login_expired", message="登录态已失效，中止号主评论与置顶")
            ctx.close()
            return 3
        if args.expected_identity and not identity_matches(args.expected_identity, detected):
            emit_event(args.json_events, "error", code="identity_mismatch", detectedIdentity=detected, message=f"身份不匹配：期望「{args.expected_identity}」，实际「{detected}」，中止评论")
            ctx.close()
            return 7

        target_url = _resolve_post_target_url(urls, base_url, post_id, args.post_url)
        page.goto(target_url, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(1000 if base_url else 2500)
        panel = _open_target_comments_panel(page, post_id, getattr(args, "title", ""), out_dir, base_url)
        if isinstance(panel, dict) and panel.get("via"):
            log(f"评论面板定位：via={panel.get('via')} url={page.url}")

        inspected = _inspect_comments_dom(page, args.expected_identity or detected, comment_text, comment_id)
        if inspected["postId"] and inspected["postId"] != post_id:
            emit_event(args.json_events, "error", code="post_mismatch", message=f"作品标识不匹配：期望 {post_id}，当前页面为 {inspected['postId']}，已中止评论")
            ctx.close()
            return 1

        commented = False
        if not pin_only:
            emit_event(args.json_events, "stage", stage="commenting", progress=88, message=f"正在校验并发表号主评论（作品 {post_id}）…")
            if inspected["matched"]:
                comment_id = str(inspected["matched"].get("commentId") or comment_id)
                commented = True
                log(f"去重保护：作品 {post_id} 已存在该账号目标评论 {comment_id}，跳过重复发表")
            else:
                box = panel.get("box") if isinstance(panel, dict) else None
                if box is None:
                    box = _find_comment_input(page)
                if box is None:
                    log(f"评论管理页未定位到目标作品评论框: url={page.url} post_id={post_id} title={getattr(args, 'title', '')}")
                    emit_event(
                        args.json_events,
                        "error",
                        code="comment_input_missing",
                        message="已打开抖音评论管理页但未定位到该作品的评论输入框（作品可能尚未同步、需在评论管理页选择作品或页面改版），可前往作品评论管理手动评论",
                    )
                    ctx.close()
                    return 5
                box.click(timeout=5000)
                try:
                    box.fill(comment_text)
                except Exception:  # noqa: BLE001
                    try:
                        box.evaluate("el => { el.textContent = ''; }")
                    except Exception:  # noqa: BLE001
                        pass
                    box.click(timeout=3000)
                    page.keyboard.insert_text(comment_text)
                send_btn = None
                for sel in ("[data-role='comment-submit']", "button:has-text('发送')", "button:has-text('评论')", "button:has-text('发布评论')", "button:has-text('确定')"):
                    try:
                        loc = page.locator(sel)
                        for i in range(min(loc.count(), 6)):
                            cand = loc.nth(i)
                            if cand.is_visible() and not cand.is_disabled():
                                send_btn = cand
                                break
                    except Exception:  # noqa: BLE001
                        continue
                    if send_btn is not None:
                        break
                if send_btn is None:
                    # 部分评论编辑器使用 Ctrl+Enter 发送
                    page.keyboard.press("Control+Enter")
                else:
                    send_btn.click(timeout=8000)
                for _ in range(3 if base_url else 6):
                    page.wait_for_timeout(600 if base_url else 1200)
                    inspected = _inspect_comments_dom(page, args.expected_identity or detected, comment_text, comment_id)
                    if inspected["matched"]:
                        break
                if not inspected["matched"]:
                    try:
                        page.screenshot(path=str(out_dir / f"comment-readback-failed-{post_id}.png"), full_page=True)
                    except Exception:  # noqa: BLE001
                        pass
                    emit_event(
                        args.json_events,
                        "comment_pin",
                        commented=False,
                        pinned=False,
                        verifiedByReadback=False,
                        authorIdentity=detected,
                        manualGuideUrl=target_url,
                        summary="已点击发送评论但回读未检测到该条评论（状态不明），请先查询评论状态再决定是否重试",
                    )
                    ctx.close()
                    return 10
                comment_id = str(inspected["matched"].get("commentId") or "")
                commented = True
                log(f"号主评论成功：commentId={comment_id}")
        else:
            commented = bool(inspected["matched"] or comment_id)

        replies_result = None
        if not pin_only and commented and comment_id and isinstance(comment_plan.get("methods"), dict):
            m = comment_plan["methods"]
            if m.get("text") or m.get("image") or m.get("acrostic"):
                replies_result = _execute_comment_replies(page, comment_id, comment_plan, out_dir, base_url, args.json_events)
                inspected = _inspect_comments_dom(page, args.expected_identity or detected, comment_text, comment_id)

        reply_parts: list[str] = []
        if isinstance(replies_result, dict):
            if replies_result.get("text"):
                tinfo = replies_result["text"]
                reply_parts.append(f"文字拆字 {tinfo.get('sent', 0)}/{tinfo.get('total', 0)} 条")
            if replies_result.get("image"):
                iinfo = replies_result["image"]
                reply_parts.append(f"引流图({iinfo.get('imageName') or iinfo.get('imageId')}){'✓' if iinfo.get('sent') else '未发送'}")
            if replies_result.get("acrostic"):
                reply_parts.append(f"藏头诗{'✓' if replies_result['acrostic'].get('sent') else '未发送'}")
        reply_suffix = f"；楼中楼回复：{' + '.join(reply_parts)}" if reply_parts else ""

        if not args.pin and not pin_only:
            emit_event(
                args.json_events,
                "comment_pin",
                commented=True,
                commentId=comment_id,
                pinned=False,
                verifiedByReadback=False,
                repliesResult=replies_result,
                authorIdentity=detected,
                manualGuideUrl=target_url,
                commentMessage=f"关键词主评已发布（commentId: {comment_id}）{reply_suffix}",
                summary=f"关键词主评已发布（commentId: {comment_id}，未启用置顶）{reply_suffix}",
            )
            ctx.close()
            return 0

        # 置顶前强制检查：绝不自动覆盖已有的其他置顶评论！
        emit_event(args.json_events, "stage", stage="pinning", progress=94, message=f"正在为评论 {comment_id} 执行置顶与回读核验…")
        if inspected["existingOtherPinned"]:
            other_cid = str(inspected["existingOtherPinned"].get("commentId") or "unknown")
            emit_event(
                args.json_events,
                "comment_pin",
                code="existing_pin_preserved",
                commented=commented,
                commentId=comment_id,
                pinned=False,
                verifiedByReadback=False,
                repliesResult=replies_result,
                existingPinnedCommentId=other_cid,
                authorIdentity=detected,
                manualGuideUrl=target_url,
                commentMessage=f"关键词主评已发布（commentId: {comment_id}）{reply_suffix}",
                summary=f"已评论，未置顶：检测到作品 {post_id} 已有其他置顶评论（{other_cid}），按规则不自动覆盖{reply_suffix}",
            )
            ctx.close()
            return 13

        if inspected["matched"] and inspected["matched"].get("pinned"):
            emit_event(
                args.json_events,
                "comment_pin",
                commented=True,
                commentId=comment_id,
                pinned=True,
                pinnedCommentId=comment_id,
                verifiedByReadback=True,
                repliesResult=replies_result,
                authorIdentity=detected,
                manualGuideUrl=target_url,
                commentMessage=f"关键词主评已发布（commentId: {comment_id}）{reply_suffix}",
                summary=f"回读核验通过：作品 {post_id} 下账号「{detected}」的评论 {comment_id} 确已置顶{reply_suffix}",
            )
            ctx.close()
            return 0

        if inspected["pinUnsupported"]:
            emit_event(
                args.json_events,
                "comment_pin",
                code="pin_no_permission",
                commented=commented,
                commentId=comment_id,
                pinned=False,
                verifiedByReadback=False,
                repliesResult=replies_result,
                authorIdentity=detected,
                manualGuideUrl=target_url,
                commentMessage=f"关键词主评已发布（commentId: {comment_id}）{reply_suffix}",
                summary=f"已评论，未置顶：抖音普通号评论置顶功能已下线或当前账号无置顶权限，已保留评论 ID{reply_suffix}",
            )
            ctx.close()
            return 12

        # 定位目标评论行的置顶按钮（兼容本地模拟页与真实评论管理页；必要时先展开「更多」菜单）
        pin_btn = None
        try:
            direct = page.locator("[data-aiv-pin-btn='1']").first
            if direct.count() and direct.is_visible() and not direct.is_disabled():
                pin_btn = direct
        except Exception:  # noqa: BLE001
            pin_btn = None
        if pin_btn is None:
            more_btn = page.locator("[data-aiv-more-btn='1']").first
            if more_btn.count() and more_btn.is_visible():
                try:
                    more_btn.click(timeout=3000)
                    page.wait_for_timeout(500)
                    for msel in ("[role='menuitem']:has-text('置顶')", "li:has-text('置顶')", "button:has-text('置顶')", "text=置顶"):
                        cand = page.locator(msel).last
                        if cand.count() and cand.is_visible() and not cand.is_disabled():
                            pin_btn = cand
                            break
                except Exception:  # noqa: BLE001
                    pass
        if pin_btn is None:
            for rsel in ([f"[data-comment-id='{comment_id}']"] if comment_id else []) + [".comment-item", "[data-aiv-comment-row='1']"]:
                row = page.locator(rsel).first
                if not row.count():
                    continue
                for bsel in ("[data-action='pin']", "button.pin-btn", "[data-aiv-pin-btn='1']", "button:has-text('置顶')"):
                    cand = row.locator(bsel).first
                    if cand.count() and cand.is_visible() and not cand.is_disabled():
                        pin_btn = cand
                        break
                if pin_btn is not None:
                    break

        if pin_btn is None:
            try:
                page.screenshot(path=str(out_dir / f"comment-pin-btn-missing-{post_id}.png"), full_page=True)
            except Exception:  # noqa: BLE001
                pass
            emit_event(
                args.json_events,
                "comment_pin",
                code="pin_button_missing",
                commented=commented,
                commentId=comment_id,
                pinned=False,
                verifiedByReadback=False,
                repliesResult=replies_result,
                authorIdentity=detected,
                manualGuideUrl=target_url,
                commentMessage=f"关键词主评已发布（commentId: {comment_id}）{reply_suffix}",
                summary=f"已评论，未置顶：页面未找到可用置顶按钮（账号可能无置顶权限或平台已收紧置顶），请前往作品页手动核查{reply_suffix}",
            )
            ctx.close()
            return 12

        pin_btn.click(timeout=8000)
        page.wait_for_timeout(400 if base_url else 1000)
        # 部分页面点击置顶后会弹出二次确认框，仅处理普通确认，不碰验证码
        for confirm_sel in ("[role='dialog'] button:has-text('确定')", "[role='dialog'] button:has-text('确认')", "button:has-text('确认置顶')"):
            try:
                cbtn = page.locator(confirm_sel).first
                if cbtn.count() and cbtn.is_visible():
                    cbtn.click(timeout=3000)
                    break
            except Exception:  # noqa: BLE001
                continue
        page.wait_for_timeout(1000 if base_url else 2200)

        # 回读核验：必须确已查到该作品下 + 该账号 + 该条 commentId 为置顶态才算完成！
        emit_event(args.json_events, "stage", stage="verifying_pin", progress=98, message=f"正在回读核验评论 {comment_id} 的置顶状态…")
        after = _inspect_comments_dom(page, args.expected_identity or detected, comment_text, comment_id)
        shot = out_dir / f"comment-pin-{post_id}.png"
        try:
            page.screenshot(path=str(shot), full_page=True)
        except Exception:  # noqa: BLE001
            pass

        matched_after = after["matched"]
        if matched_after and matched_after.get("pinned"):
            emit_event(
                args.json_events,
                "comment_pin",
                commented=True,
                commentId=comment_id,
                pinned=True,
                pinnedCommentId=comment_id,
                verifiedByReadback=True,
                repliesResult=replies_result,
                authorIdentity=detected,
                manualGuideUrl=target_url,
                screenshot=str(shot),
                commentMessage=f"关键词主评已发布（commentId: {comment_id}）{reply_suffix}",
                summary=f"回读核验通过：作品 {post_id} 下账号「{detected}」的评论 {comment_id} 确已置顶{reply_suffix}",
            )
            ctx.close()
            return 0

        emit_event(
            args.json_events,
            "comment_pin",
            code="pin_readback_failed",
            commented=commented,
            commentId=comment_id,
            pinned=False,
            verifiedByReadback=False,
            repliesResult=replies_result,
            authorIdentity=detected,
            manualGuideUrl=target_url,
            screenshot=str(shot),
            commentMessage=f"关键词主评已发布（commentId: {comment_id}）{reply_suffix}",
            summary=f"已评论，未置顶：点击置顶后回读评论列表未见置顶标识，按要求不判完成，可仅重试置顶{reply_suffix}",
        )
        ctx.close()
        return 12


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--action", choices=("publish", "auth-check", "login", "duplicate-check", "fetch-record", "comment-and-pin", "pin-only", "query-comment"), default="publish")
    ap.add_argument("--file", default="")
    ap.add_argument("--title", default="")
    ap.add_argument("--desc", default="")
    ap.add_argument("--topics", default="")
    ap.add_argument("--mentions", default="", help="任务要求@提及的用户（逗号分隔，不含@）；填写描述时尝试触发@联想并选中")
    ap.add_argument("--mode", choices=("fill", "draft", "publish"), default="fill")
    ap.add_argument("--headless", action="store_true", help="无头运行（默认有头，方便核对或点发布）")
    ap.add_argument("--cover", default="", help="封面图路径（可选）")
    ap.add_argument("--task", default="", help="星图任务关键词（仅 promotion-type=starmap 时生效）")
    ap.add_argument("--promotion-type", choices=("none", "starmap", "alias"), default="")
    ap.add_argument("--profile-dir", default="", help="账号隔离浏览器配置目录（留空则沿用默认单账号目录）")
    ap.add_argument("--out-dir", default="", help="截图与日志输出目录")
    ap.add_argument("--account-id", default="", help="本地账号标识（仅用于状态追踪）")
    ap.add_argument("--expected-identity", default="", help="期望登录账号昵称/标识，不匹配则中止防切错号")
    ap.add_argument("--post-id", default="", help="已发布作品标识（仅用于评论/置顶与查询）")
    ap.add_argument("--post-url", default="", help="已发布作品链接（可选）")
    ap.add_argument("--comment-text", default="", help="已确认的号主评论正文")
    ap.add_argument("--comment-plan-file", default="", help="结构化评论区引流方案 JSON 文件（支持关键词主评 + 文字拆字/图片/藏头诗回复）")
    ap.add_argument("--collection-name", default="", help="引流合集名称（仅别名模式勾选合集引流时使用）")
    ap.add_argument("--collection-desc", default="", help="引流合集简介（可选）")
    ap.add_argument("--comment-id", default="", help="已保存的评论 ID（仅重试置顶时复用）")
    ap.add_argument("--pin", action="store_true", help="评论后尝试置顶并回读核验")
    ap.add_argument("--json-events", action="store_true", help="输出结构化进度与回执事件")
    ap.add_argument("--verify-wait-sec", type=int, default=-1, help="有头模式下遇到短信/安全验证弹窗时保持窗口等待的最大秒数（默认有头 300 秒、无头 0 秒）")
    ap.add_argument("--login-wait-sec", type=int, default=-1, help="有头模式下发布前遇到未登录/登录失效时保持窗口等待本人扫码并确认登录的最大秒数（默认有头 300 秒、无头 0 秒）")
    ap.add_argument("--base-url", default="", help="仅限本地 127.0.0.1/localhost 沙箱模拟测试覆盖官方页地址")
    args = ap.parse_args()

    try:
        base_url = validate_base_url(args.base_url)
    except ValueError as exc:
        emit_event(args.json_events, "error", code="invalid_base_url", message=str(exc))
        return 2
    urls = resolve_urls(base_url)

    profile_dir = Path(args.profile_dir).resolve() if args.profile_dir else DEFAULT_PROFILE
    out_dir = Path(args.out_dir).resolve() if args.out_dir else DEFAULT_OUT
    out_dir.mkdir(parents=True, exist_ok=True)

    if args.action == "auth-check":
        return run_auth_check(args, profile_dir, out_dir, urls)
    if args.action == "login":
        return run_interactive_login(args, profile_dir, urls)
    if args.action == "duplicate-check":
        return run_duplicate_check(args, profile_dir, urls, base_url)
    if args.action == "fetch-record":
        return run_fetch_record(args, profile_dir, urls, base_url)
    if args.action == "query-comment":
        return run_query_comment(args, profile_dir, urls, base_url, out_dir)
    if args.action == "comment-and-pin":
        return run_comment_and_pin(args, profile_dir, out_dir, urls, base_url, pin_only=False)
    if args.action == "pin-only":
        return run_comment_and_pin(args, profile_dir, out_dir, urls, base_url, pin_only=True)

    if not args.file:
        log("缺少 --file 参数")
        return 2
    video = Path(args.file)
    if not video.exists():
        log(f"文件不存在: {video}")
        emit_event(args.json_events, "error", code="file_missing", message=f"成片文件不存在：{video.name}")
        return 2

    # 兼容旧单账号调用：未传 promotion-type 时，有 --task 且非多账号模式沿用旧行为；显式传入则严格遵守
    promo_type = args.promotion_type or ("starmap" if args.task and not args.account_id else "none")
    strict_starmap = bool(args.promotion_type == "starmap")

    size_mb = video.stat().st_size / 1e6
    log(f"视频: {video.name} ({size_mb:.1f}MB) 模式={args.mode} 推广={promo_type} 账号={args.account_id or 'legacy-default'}")
    emit_event(args.json_events, "stage", stage="opening_page", progress=10, message="正在启动账号专属隔离浏览器…")
    kill_stale_profile(profile_dir)

    with sync_playwright() as p:
        ctx = launch_context(p, profile_dir, headless=args.headless)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()

        emit_event(args.json_events, "stage", stage="checking_login", progress=20, message="正在校验抖音创作者登录态…")
        page.goto(urls["home"], wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(1800 if base_url else 3500)
        kill_onboarding(page)

        verify_wait_sec = args.verify_wait_sec if args.verify_wait_sec >= 0 else (0 if args.headless else 300)
        login_wait_sec = args.login_wait_sec if args.login_wait_sec >= 0 else (0 if args.headless else 300)

        logged_in, detected_identity = detect_login_state(page)
        if not logged_in and not base_url and login_wait_sec > 0:
            # 发布前未登录/登录过期：保留浏览器等待本人扫码并点手机确认，再继续本批次发布，绝不立即关窗
            waited_ok, waited_nick, wait_reason = wait_for_user_login(
                page, max_wait_sec=login_wait_sec, json_events=args.json_events, base_url=base_url
            )
            if waited_ok:
                logged_in, detected_identity = True, waited_nick
            else:
                log(f"等待扫码登录未完成: {wait_reason}")
                emit_event(
                    args.json_events,
                    "error",
                    code="login_expired",
                    message=(
                        "抖音登录未完成：等待扫码并点击手机确认登录超时，请重新发起并在浏览器中完成确认"
                        if wait_reason == "timeout"
                        else "抖音登录未完成：浏览器窗口已被关闭，未检测到确认登录"
                    ),
                )
                if not page.is_closed():
                    ctx.close()
                return 3

        if not logged_in:
            log("登录态失效")
            emit_event(args.json_events, "error", code="login_expired", message="抖音登录态已失效，请重新扫码授权")
            if not page.is_closed():
                ctx.close()
            return 3

        verify_reason = detect_verification_gate(page)
        if verify_reason and verify_wait_sec > 0:
            cleared, _ = wait_for_verification_clear(
                page, verify_reason, max_wait_sec=verify_wait_sec, json_events=args.json_events, base_url=base_url
            )
            if cleared:
                verify_reason = detect_verification_gate(page)
        if verify_reason:
            log(f"触发平台验证: {verify_reason}")
            emit_event(args.json_events, "error", code="needs_manual_verification", message=f"触发平台验证（{verify_reason}），请本人处理")
            if not page.is_closed():
                ctx.close()
            return 9

        emit_event(
            args.json_events,
            "stage",
            stage="verifying_identity",
            progress=30,
            detectedIdentity=detected_identity,
            message=f"已登录（检测身份：{detected_identity or '未识别昵称'}）",
        )
        if args.expected_identity and not identity_matches(args.expected_identity, detected_identity):
            log(f"账号身份不匹配：期望 {args.expected_identity}，实际 {detected_identity}")
            emit_event(
                args.json_events,
                "error",
                code="identity_mismatch",
                detectedIdentity=detected_identity,
                expectedIdentity=args.expected_identity,
                message=f"防切错号拦截：期望账号「{args.expected_identity}」，当前浏览器登录为「{detected_identity or '未识别'}」",
            )
            ctx.close()
            return 7

        emit_event(args.json_events, "stage", stage="opening_page", progress=38, message="正在进入官方抖音视频上传页…")
        upload_ok, upload_code, upload_msg, upload_nick = goto_upload_ready(
            page, urls, json_events=args.json_events, base_url=base_url,
            login_wait_sec=login_wait_sec, out_dir=out_dir,
        )
        if not upload_ok:
            if upload_nick:
                detected_identity = upload_nick
            if upload_code == 3:
                log(f'等待扫码登录未完成: {upload_msg}')
                emit_event(args.json_events, 'error', code='login_expired', message=upload_msg)
            else:
                log('上传区没渲染出来')
                emit_event(args.json_events, 'error', code='upload_page_timeout', message=upload_msg)
            if not page.is_closed():
                ctx.close()
            return upload_code
        if upload_nick:
            detected_identity = upload_nick
        page.wait_for_timeout(800 if base_url else 3000)
        kill_onboarding(page)
        log("上传区已就绪")

        emit_event(args.json_events, "stage", stage="uploading", progress=48, message=f"正在上传成片 {video.name} ({size_mb:.1f}MB)…")
        log("开始上传视频…")
        page.set_input_files("input[type=file]", str(video))

        ready = False
        poll_ms = 600 if base_url else 3000
        for _ in range(80):
            page.wait_for_timeout(poll_ms)
            if (
                page.locator(f'input[placeholder="{TITLE_HINT}"]').count()
                or page.locator(".zone-container[contenteditable=true]").count()
            ):
                ready = True
                break
            body = page.inner_text("body")
            if "上传失败" in body or "上传中断" in body or "重新上传" in body:
                break
        if not ready:
            page.screenshot(path=str(out_dir / "video-upload-fail.png"), full_page=True)
            (out_dir / "video-upload-fail.txt").write_text(
                sanitize_log_text(" ".join(page.inner_text("body")[:800].split())), encoding="utf-8"
            )
            log("上传后没等到编辑表单")
            emit_event(args.json_events, "error", code="upload_failed", message="成片上传中断或未等到编辑表单")
            ctx.close()
            return 4
        log("编辑表单已就绪")
        emit_event(args.json_events, "stage", stage="uploading", progress=64, message="视频已上传，等待转码就绪…")

        for _ in range(60):
            page.wait_for_timeout(poll_ms)
            body = page.inner_text("body")
            if "上传成功" in body or "重新上传" in body:
                break
        page.wait_for_timeout(400 if base_url else 2000)

        emit_event(args.json_events, "stage", stage="filling_form", progress=72, message="正在填写标题、描述、话题与 AI 声明…")
        title_input = page.locator(f'input[placeholder="{TITLE_HINT}"]')
        if not title_input.count():
            for sel in ('input[placeholder*="标题"]', 'input[maxlength="30"]'):
                cand = page.locator(sel).first
                if cand.count():
                    title_input = cand
                    break
        if title_input.count() and args.title:
            clean_title = args.title[:30]
            title_input.click()
            title_input.fill(clean_title)
            actual_title = ""
            try:
                actual_title = (title_input.input_value() or "").strip()
            except Exception:  # noqa: BLE001
                actual_title = ""
            log(f"标题: {clean_title}" + (f"（已写入：{actual_title}）" if actual_title else ""))
        else:
            log("未找到标题框或标题为空")

        description_text = str(args.desc or "").strip()
        mention_list = []
        for raw_mention in str(args.mentions or "").split(","):
            mention = raw_mention.strip().lstrip("@＠").strip()
            if mention and mention not in mention_list:
                mention_list.append(mention)
        # 描述里若已含 @提及 / #话题，先仅移除完整 token，后面统一按“@联想选中 / 话题标签”方式追加
        for mention in mention_list:
            description_text = re.sub(rf"@{re.escape(mention)}(?=\s|$|[，,。；;！!？?])", " ", description_text)
        topic_list = [t.strip().lstrip("#") for t in str(args.topics or "").split(",") if t.strip()]
        for topic in topic_list:
            description_text = re.sub(rf"#{re.escape(topic)}(?=\s|$|[，,。；;！!？?])", " ", description_text)
        description_text = re.sub(r"\s+", " ", description_text).strip()
        topics_to_append = [t for t in topic_list if t]
        editor = page.locator(".zone-container[contenteditable=true]").first
        if editor.count():
            editor.click()
            page.wait_for_timeout(300)
            if description_text:
                page.keyboard.insert_text(description_text)
                page.wait_for_timeout(500)
            if topics_to_append:
                page.keyboard.press("Control+End")
                for topic in topics_to_append:
                    page.keyboard.insert_text(f" #{topic}")
                    page.wait_for_timeout(900)
                    page.keyboard.press("Enter")
                    page.wait_for_timeout(400)
            if mention_list:
                page.keyboard.press("Control+End")
                for mention in mention_list:
                    page.keyboard.insert_text(f" @{mention}")
                    page.wait_for_timeout(1000)
                    picked = False
                    try:
                        cands = page.locator("[role=option]:visible, [class*='suggestion'] li:visible, [class*='mention'] li:visible, [class*='dropdown'] li:visible")
                        for idx in range(min(cands.count(), 12)):
                            node = cands.nth(idx)
                            try:
                                txt = (node.inner_text(timeout=400) or "").strip()
                            except Exception:  # noqa: BLE001
                                continue
                            if mention in txt:
                                node.click(timeout=1500)
                                picked = True
                                break
                    except Exception:  # noqa: BLE001
                        picked = False
                    if not picked:
                        page.keyboard.press("Space")
                    page.wait_for_timeout(400)
            log(f"描述/话题/@提及已填（描述 {len(description_text)} 字，话题 {len(topics_to_append)} 个，@提及 {len(mention_list)} 个）")
        else:
            log("未找到作品描述编辑框")

        # AI 声明（必勾）
        ai_ok = False

        def _pick_ai() -> bool:
            for sel in ("text=请选择声明", "text=请选择声明类型", "text=请选择自主声明", "text=自主声明 >> xpath=following::*[1]"):
                try:
                    cand = page.locator(sel).first
                    if not cand.count():
                        continue
                    cand.scroll_into_view_if_needed(timeout=3000)
                    cand.click(timeout=6000)
                    page.wait_for_timeout(1000)
                    for label in ("内容由AI生成", "内容由 AI 生成", "AI生成", "AI 生成"):
                        opt = page.get_by_text(label, exact=False).first
                        if not opt.count():
                            continue
                        try:
                            opt.click(timeout=5000, force=True)
                        except Exception:
                            opt.evaluate("el => el.click()")
                        page.wait_for_timeout(600)
                        try:
                            ok = page.get_by_role("button", name="确定").first
                            if ok.count():
                                ok.click(timeout=4000)
                                page.wait_for_timeout(600)
                        except Exception:
                            pass
                        body_text = page.inner_text("body")
                        if "内容由AI生成" in body_text or "内容由 AI 生成" in body_text:
                            return True
                    page.keyboard.press("ArrowDown")
                    page.keyboard.press("Enter")
                    page.wait_for_timeout(800)
                    body_text = page.inner_text("body")
                    if "内容由AI生成" in body_text or "内容由 AI 生成" in body_text:
                        return True
                except Exception as exc:  # noqa: BLE001
                    log(f"声明交互重试: {str(exc)[:60]}")
                page.keyboard.press("Escape")
                page.wait_for_timeout(400)
            return False

        for attempt in range(3):
            ai_ok = _pick_ai()
            log(f"AI 声明第 {attempt + 1} 次: {'已勾选' if ai_ok else '未选中'}")
            if ai_ok:
                break
            page.wait_for_timeout(700)
        log(f"AI 声明: {'已勾选' if ai_ok else '未勾选'}")

        # 封面上传（优先通过「上传封面」文件选择器 + 干净 PNG 投递，绝不误投视频框；无论成功或失败均确保关闭封面弹窗）
        cover_ok = False
        if getattr(args, "cover", "") and Path(args.cover).is_file():
            opened_cover_modal = False
            try:
                norm_cover, norm_mime = prepare_upload_cover(args.cover, out_dir)
                file_payload = (
                    {
                        "name": Path(norm_cover).name,
                        "mimeType": norm_mime or "image/png",
                        "buffer": Path(norm_cover).read_bytes(),
                    }
                    if norm_cover and Path(norm_cover).is_file()
                    else None
                )
                # 先关掉可能遮挡封面的引导提示
                for tip_btn in ("我知道了",):
                    try:
                        tb = page.get_by_role("button", name=tip_btn, exact=True).first
                        if tb.count() and tb.is_visible():
                            tb.click(timeout=2000)
                            page.wait_for_timeout(300)
                    except Exception:  # noqa: BLE001
                        pass

                for trigger_txt in ("选择封面", "设置竖封面", "竖封面3:4", "更换封面", "编辑封面"):
                    try:
                        trig = page.get_by_text(trigger_txt, exact=False).first
                        if trig.count() and trig.is_visible():
                            trig.click(timeout=5000)
                            page.wait_for_timeout(1000 if not base_url else 350)
                            opened_cover_modal = True
                            break
                    except Exception:  # noqa: BLE001
                        continue

                uploaded_via_chooser = False
                if opened_cover_modal and file_payload:
                    # 先尝试直接点击「上传封面」/「点击上传文件」并捕获其原生 file_chooser（最精准，不会错选AI参考图或视频框）
                    for tab_txt in ("上传封面", "点击上传文件", "本地上传"):
                        try:
                            tab = page.get_by_text(tab_txt, exact=False).first
                            if not (tab.count() and tab.is_visible()):
                                continue
                            try:
                                with page.expect_file_chooser(timeout=2500) as fc_info:
                                    tab.click(timeout=3500)
                                fc_info.value.set_files(file_payload)
                                uploaded_via_chooser = True
                                page.wait_for_timeout(1800 if not base_url else 400)
                                break
                            except PWTimeout:
                                # 点击「上传封面」可能只是切到上传面板（再点「点击上传文件」或查找面板内图片 input）
                                page.wait_for_timeout(500 if not base_url else 250)
                                continue
                        except Exception:  # noqa: BLE001
                            continue

                used_input = uploaded_via_chooser
                if not used_input and file_payload:
                    img_input = _find_image_file_input(page)
                    if img_input is not None:
                        img_input.set_input_files(file_payload)
                        used_input = True
                        page.wait_for_timeout(1800 if not base_url else 400)

                if used_input:
                    err_body = ""
                    try:
                        err_body = page.inner_text("body")[:3000]
                    except Exception:  # noqa: BLE001
                        err_body = ""
                    format_err = next(
                        (
                            k
                            for k in (
                                "不支持的图片格式",
                                "格式不符",
                                "格式不支持",
                                "不支持该格式",
                                "图片过大",
                                "封面上传失败",
                                "尺寸必须大于",
                                "尺寸不符",
                                "尺寸不符合",
                                "尺寸不正确",
                                "尺寸过小",
                                "分辨率过低",
                                "分辨率不足",
                            )
                            if k in err_body
                        ),
                        "",
                    )
                    if format_err:
                        log(f"封面上传被平台拒绝（{format_err}），正在彻底关闭封面弹窗改用默认帧继续发布")
                        _close_cover_modal(page, base_url=base_url)
                        cover_ok = False
                    else:
                        for _ in range(4):
                            advanced = False
                            for name in ("完成", "确定", "保存"):
                                node = page.get_by_text(name, exact=True)
                                if node.count():
                                    try:
                                        node.last.click(timeout=4000, force=True)
                                    except Exception:  # noqa: BLE001
                                        continue
                                    page.wait_for_timeout(1000 if not base_url else 300)
                                    advanced = True
                                    break
                            skip = page.get_by_text("暂不设置", exact=True)
                            if skip.count():
                                try:
                                    skip.first.click(timeout=3000)
                                    page.wait_for_timeout(500)
                                except Exception:  # noqa: BLE001
                                    pass
                                break
                            if not advanced:
                                break
                        _close_cover_modal(page, base_url=base_url)
                        cover_ok = True
                        log("封面上传完成（已通过图片专用控件与标准 PNG 投递）")
                else:
                    log("封面上传跳过：未在封面弹窗内找到图片专用上传控件（已防误投视频框）")
                    if opened_cover_modal:
                        _close_cover_modal(page, base_url=base_url)
            except Exception as exc:  # noqa: BLE001
                log(f"封面上传失败: {str(exc)[:100]}")
                if opened_cover_modal:
                    _close_cover_modal(page, base_url=base_url)

        # 星图挂载与别名任务严格分离
        starmap_attached = ""
        manual_starmap_needed = False
        manual_starmap_reason = ""
        if promo_type == "starmap":
            emit_event(args.json_events, "stage", stage="attaching_task", progress=80, message=f"正在挂载星图任务：{args.task}…")
            ok_sm, detail_sm = attach_starmap_task(page, args.task, out_dir, args.json_events, base_url=base_url)
            if not ok_sm:
                log(f"星图任务挂载失败: {detail_sm}")
                if args.mode in ("publish", "fill") and not args.headless:
                    # 自动匹配失败时不关闭页面：保留现场由本人手动选择星图任务（publish 模式成功后自动退出并回执；fill 模式保留窗口供人工核对发布）
                    manual_starmap_needed = args.mode == "publish"
                    manual_starmap_reason = detail_sm
                    starmap_attached = "manual_pending"
                    if args.mode == "publish":
                        manual_msg = (
                            f"星图任务未自动匹配（{detail_sm}）。已保留发布页面不退出，请在浏览器中手动选择正确的星图任务并点击「发布」；"
                            "检测到发布成功后会自动退出并回执（最长等待 30 分钟，直接关闭窗口可取消）"
                        )
                    else:
                        manual_msg = (
                            f"星图任务未自动匹配（{detail_sm}）。已保留发布页面不退出，请在浏览器中手动选择正确的星图任务，"
                            "确认其余内容无误后再人工点击「发布」（窗口将保留，最长 30 分钟，直接关闭窗口即可退出）"
                        )
                    log(manual_msg)
                    emit_event(args.json_events, "stage", stage="manual_starmap", progress=82, message=manual_msg)
                    try:
                        page.screenshot(path=str(out_dir / "starmap-manual-pending.png"), full_page=True)
                    except Exception:  # noqa: BLE001
                        pass
                elif strict_starmap or args.mode == "publish":
                    emit_event(args.json_events, "error", code="starmap_attach_failed", message=detail_sm)
                    ctx.close()
                    return 8
                else:
                    log("兼容旧 fill 模式提示：星图未挂载，请人工检查后再决定是否发布")
            else:
                starmap_attached = detail_sm
        elif promo_type == "alias":
            log(f"别名推广账号（任务：{args.task or '未填'}）：跳过星图挂载，不做站外同步")
            emit_event(args.json_events, "stage", stage="attaching_task", progress=82, message="别名推广模式：已跳过星图挂载，保持站内合规填表")

        # 合集引流：别名模式勾选合集引流时，尝试在发布页选择对应合集
        collection_status = "not_applicable"
        collection_name_used = ""
        collection_msg = ""
        if promo_type == "alias" and getattr(args, "collection_name", ""):
            collection_name_used = str(args.collection_name).strip()
            collection_status, collection_msg = _try_select_collection(page, collection_name_used, base_url=base_url)
            log(f"合集引流（{collection_name_used}）：{collection_status} - {collection_msg}")
            emit_event(args.json_events, "stage", stage="filling_form", progress=84, message=collection_msg or f"合集引流：{collection_status}")

        # 关闭站外同步（不做站外推广）
        try:
            only_here = page.get_by_text("不同时发布", exact=True).first
            if only_here.count():
                only_here.click(timeout=5000)
                page.wait_for_timeout(800)
                log("已选「不同时发布」")
        except Exception:  # noqa: BLE001
            pass

        for name in ("番茄小说", "红果短剧"):
            try:
                row = page.locator(f"text={name}").first
                if row.count():
                    container = row.locator("xpath=ancestor::*[self::div or self::label][1]")
                    sw = container.locator(".semi-switch, [role=switch]").first
                    if sw.count() and "checked" in (sw.get_attribute("class") or ""):
                        sw.click(timeout=3000)
            except Exception:  # noqa: BLE001
                pass

        shot = out_dir / f"video-{args.mode}.png"
        page.screenshot(path=str(shot), full_page=True)
        body = sanitize_log_text(" ".join(page.inner_text("body")[:1200].split()))
        (out_dir / f"video-{args.mode}.txt").write_text(body, encoding="utf-8")
        log(f"截图: {shot}")

        if args.mode == "draft":
            emit_event(args.json_events, "stage", stage="submitting", progress=88, message="正在保存抖音草稿…")
            draft_btn = None
            for label in ("暂存离开", "存草稿", "保存草稿"):
                cand = page.get_by_role("button", name=label, exact=False).first
                if cand.count():
                    draft_btn = cand
                    break
            if draft_btn is None:
                emit_event(args.json_events, "error", code="publish_button_missing", message="抖音页面未找到暂存草稿按钮")
                ctx.close()
                return 5
            draft_btn.click(timeout=10000)
            page.wait_for_timeout(1500 if base_url else 3000)
            after_shot = out_dir / "video-after-draft.png"
            page.screenshot(path=str(after_shot), full_page=True)
            after_text = sanitize_log_text(" ".join(page.inner_text("body")[:800].split()))
            after_url = page.url or ""
            draft_ok = any(k in after_text for k in ("草稿保存成功", "已保存草稿", "暂存成功", "已存入草稿")) or ("draft" in after_url.lower())
            if draft_ok:
                emit_event(
                    args.json_events,
                    "receipt",
                    receiptState="draft",
                    receiptStateLabel=RECEIPT_STATE_LABELS["draft"],
                    kind="draft",
                    stageReached="done",
                    stoppedAtStep="草稿已保存（未公开发布）",
                    unfinishedSteps=[f"如需发布，请到 {urls['official_manage']} 检查草稿并发布"],
                    officialResumeUrl=urls["official_manage"],
                    resumeHint="作品已暂存至抖音草稿箱，尚未公开发布。",
                    publishedUrl=after_url,
                    postId=extract_post_id(page, after_url),
                    screenshot=str(after_shot),
                    aiDeclared=ai_ok,
                    coverUploaded=cover_ok,
                    starmapAttached=starmap_attached,
                    collectionStatus=collection_status,
                    collectionName=collection_name_used,
                    collectionMessage=collection_msg,
                    summary="抖音草稿保存成功（未公开发布）",
                )
                ctx.close()
                return 0
            emit_event(
                args.json_events,
                "receipt",
                receiptState="unknown",
                receiptStateLabel=RECEIPT_STATE_LABELS["unknown"],
                kind="submitted_unverified",
                stageReached="verifying_receipt",
                officialResumeUrl=urls["official_manage"],
                needsDuplicateCheck=True,
                publishedUrl=after_url,
                screenshot=str(after_shot),
                summary="已点击暂存草稿但未拿到明确成功回执，请先查重",
            )
            ctx.close()
            return 10

        if args.mode == "publish":
            if not ai_ok:
                shot_fail = out_dir / "video-decl-failed.png"
                page.screenshot(path=str(shot_fail), full_page=True)
                log("!! AI 声明没勾上：按要求中止发布")
                emit_event(args.json_events, "error", code="ai_declaration_failed", message="AI 声明未勾选，按规则中止发布")
                ctx.close()
                return 6

            manual_wait_state = ""
            manual_wait_detail = ""
            observed_after_pub = None
            if manual_starmap_needed:
                observed_after_pub = attach_work_list_observer(page, "douyin", allow_loopback=bool(base_url)) if attach_work_list_observer else None
                emit_event(args.json_events, "stage", stage="manual_starmap", progress=86, message="正在等待手动选择星图任务并点击「发布」（最长等待 30 分钟）…")
                log("等待手动选择星图任务并点击发布（最长 30 分钟）…")
                manual_wait_state, manual_wait_detail = wait_manual_starmap_publish(
                    page,
                    out_dir,
                    args.json_events,
                    base_url=base_url,
                )
                if manual_wait_state not in ("published", "under_review", "submitted", "draft"):
                    shot_manual = out_dir / "starmap-manual-wait-end.png"
                    try:
                        if not page.is_closed():
                            page.screenshot(path=str(shot_manual), full_page=True)
                    except Exception:  # noqa: BLE001
                        pass
                    summary_manual = (
                        f"星图任务未自动匹配（{manual_starmap_reason}），已保留页面等待手动选择任务并发布，但{manual_wait_detail or '未检测到成功回执'}"
                    )
                    emit_event(
                        args.json_events,
                        "receipt",
                        receiptState="unknown",
                        receiptStateLabel=RECEIPT_STATE_LABELS["unknown"],
                        kind="submitted_unverified",
                        stageReached="submitting",
                        stoppedAtStep="等待手动选择星图任务并发布（未检测到成功回执）",
                        unfinishedSteps=[f"先点击「查重」或前往 {urls['official_manage']} 核实是否已发布"],
                        officialResumeUrl=urls["official_manage"],
                        resumeHint="未判定为发布失败；若您已在浏览器中点击发布，请先查重确认是否已发出，避免重复发片。",
                        needsDuplicateCheck=True,
                        aiDeclared=ai_ok,
                        coverUploaded=cover_ok,
                        starmapAttached=starmap_attached,
                        summary=summary_manual,
                    )
                    ctx.close()
                    return 10
                starmap_attached = "manual"
                if manual_wait_state == "draft":
                    draft_shot = out_dir / "video-after-draft.png"
                    page.screenshot(path=str(draft_shot), full_page=True)
                    draft_url = page.url or ""
                    emit_event(
                        args.json_events,
                        "receipt",
                        receiptState="draft",
                        receiptStateLabel=RECEIPT_STATE_LABELS["draft"],
                        kind="draft",
                        stageReached="done",
                        stoppedAtStep="手动暂存为抖音草稿（未公开发布）",
                        unfinishedSteps=[f"如需发布，请到 {urls['official_manage']} 检查草稿并发布"],
                        officialResumeUrl=urls["official_manage"],
                        resumeHint="作品已暂存至抖音草稿箱，尚未公开发布。",
                        publishedUrl=draft_url,
                        postId=extract_post_id(page, draft_url),
                        screenshot=str(draft_shot),
                        aiDeclared=ai_ok,
                        coverUploaded=cover_ok,
                        starmapAttached=starmap_attached,
                        collectionStatus=collection_status,
                        collectionName=collection_name_used,
                        collectionMessage=collection_msg,
                        summary="手动操作已将作品暂存至抖音草稿（未公开发布）",
                    )
                    ctx.close()
                    return 0
                page.wait_for_timeout(400 if base_url else 1500)
                emit_event(
                    args.json_events,
                    "stage",
                    stage="verifying_receipt",
                    progress=96,
                    message=f"检测到手动发布成功（{manual_wait_detail or manual_wait_state}），正在核验发布回执…",
                )
                verify_after = ""
            else:
                btn = page.get_by_role("button", name="发布", exact=True).first
                if not btn.count():
                    log("找不到发布按钮")
                    emit_event(args.json_events, "error", code="publish_button_missing", message="页面未找到「发布」按钮")
                    ctx.close()
                    return 5

                _close_blocking_modals(page, base_url=base_url)
                observed_after_pub = attach_work_list_observer(page, "douyin", allow_loopback=bool(base_url)) if attach_work_list_observer else None

                emit_event(args.json_events, "stage", stage="submitting", progress=90, message="已通过预检，正在点击官方「发布」按钮…")
                log("点发布")
                try:
                    btn.scroll_into_view_if_needed(timeout=4000)
                    btn.click(timeout=12000)
                except PWTimeout:
                    log("首次点击发布被遮罩拦截，再次清理弹窗后重试点击发布…")
                    _close_blocking_modals(page, base_url=base_url)
                    btn.scroll_into_view_if_needed(timeout=4000)
                    btn.click(timeout=15000)
                page.wait_for_timeout(1200 if base_url else 6000)

                verify_after = detect_verification_gate(page)
                if verify_after and verify_wait_sec > 0:
                    cleared, wait_outcome = wait_for_verification_clear(
                        page,
                        verify_after,
                        max_wait_sec=verify_wait_sec,
                        json_events=args.json_events,
                        base_url=base_url,
                    )
                    if cleared:
                        page.wait_for_timeout(800 if base_url else 4000)
                        verify_after = detect_verification_gate(page)
                    elif wait_outcome == "window_closed":
                        emit_event(
                            args.json_events,
                            "receipt",
                            receiptState="awaiting_confirmation",
                            receiptStateLabel=RECEIPT_STATE_LABELS["awaiting_confirmation"],
                            kind="needs_manual_verification",
                            stageReached="submitting",
                            stoppedAtStep="等待验证期间窗口被手动关闭",
                            unfinishedSteps=[f"如您已完成短信验证，请点「查重/补查记录」或前往 {urls['official_manage']} 核实是否已发布"],
                            officialResumeUrl=urls["official_manage"],
                            resumeHint="未判定为发布失败；如验证已完成，请先查重/补查记录确认状态，避免重复发片。",
                            needsDuplicateCheck=True,
                            aiDeclared=ai_ok,
                            coverUploaded=cover_ok,
                            starmapAttached=starmap_attached,
                            summary=f"平台弹出验证（{verify_after}）期间窗口已关闭（未判定失败），请先查重/补查记录确认是否已发布",
                        )
                        ctx.close()
                        return 9
                elif not verify_after and not base_url:
                    # 若暂未跳转且未弹出验证，再等 6 秒看是否延迟弹出短信验证或完成跳转
                    page.wait_for_timeout(6000)
                    verify_after = detect_verification_gate(page)
                    if verify_after and verify_wait_sec > 0:
                        cleared, _ = wait_for_verification_clear(
                            page,
                            verify_after,
                            max_wait_sec=verify_wait_sec,
                            json_events=args.json_events,
                            base_url=base_url,
                        )
                        if cleared:
                            page.wait_for_timeout(4000)
                            verify_after = detect_verification_gate(page)

            after_shot = out_dir / "video-after-publish.png"
            page.screenshot(path=str(after_shot), full_page=True)
            after_url = page.url or ""
            after_text = sanitize_log_text(" ".join(page.inner_text("body")[:800].split()))
            log(f"发布后 URL: {after_url}")

            if verify_after:
                emit_event(
                    args.json_events,
                    "receipt",
                    receiptState="awaiting_confirmation",
                    receiptStateLabel=RECEIPT_STATE_LABELS["awaiting_confirmation"],
                    kind="needs_manual_verification",
                    stageReached="submitting",
                    stoppedAtStep="提交后平台手机/安全验证（等待超时）",
                    unfinishedSteps=["本人完成抖音短信/安全验证", f"到 {urls['official_manage']} 查重或点击「补查记录」确认状态"],
                    officialResumeUrl=urls["official_manage"],
                    resumeHint="未判定为发布失败；若您已完成验证，请先点击「补查记录/查重」核实是否已发出。",
                    needsDuplicateCheck=True,
                    publishedUrl=after_url,
                    screenshot=str(after_shot),
                    aiDeclared=ai_ok,
                    coverUploaded=cover_ok,
                    starmapAttached=starmap_attached,
                    summary=f"点击发布后触发平台验证（{verify_after}），未绕过且等待结束前未完成验证（非失败，请先核查状态）",
                )
                ctx.close()
                return 9

            emit_event(args.json_events, "stage", stage="verifying_receipt", progress=96, message="正在核验发布回执…")
            post_id = extract_post_id(page, after_url)
            r_state = "unknown"
            r_kind = "submitted_unverified"
            r_summary = "已点击发布，但未检测到明确成功跳转或回执，重试前请先在作品管理查重"
            if manual_wait_state in ("published", "under_review", "submitted"):
                r_state = manual_wait_state
                r_kind = manual_wait_state
                r_summary = f"星图任务手动选择并点击发布后检测到成功回执（{manual_wait_detail or manual_wait_state}）"
            try:
                m_el = page.locator("[data-receipt-state]").first
                if m_el.count():
                    rs = (m_el.get_attribute("data-receipt-state") or "").strip()
                    if rs in ("published", "under_review", "submitted", "unknown"):
                        r_state = rs
                        r_kind = "submitted_unverified" if rs == "unknown" else rs
                        r_summary = (m_el.inner_text() or "").strip()[:120] or r_summary
            except Exception:  # noqa: BLE001
                pass

            if r_state == "unknown":
                if any(k in after_text for k in ("发布成功", "作品发布成功", "已发布")):
                    r_state, r_kind, r_summary = "published", "published", "已完成上传、填表、提交并核验到官方发布成功回执"
                elif any(k in after_text for k in ("审核中", "已提交审核", "作品审核中")):
                    r_state, r_kind, r_summary = "under_review", "under_review", "已完成提交，官方页回执显示作品审核中"
                elif "/content/manage" in after_url or "/content/list" in after_url:
                    r_state, r_kind, r_summary = "published", "published", "已跳转至抖音作品管理页，提交回执已确认"
                elif any(k in after_text for k in ("已提交", "提交成功")):
                    r_state, r_kind, r_summary = "submitted", "submitted", "官方页已受理提交，等待审核/发布回执"

            if r_state in ("published", "under_review", "submitted"):
                rec_info: dict[str, Any] = {}
                if r_state == "published" and read_publish_record_on_page is not None:
                    try:
                        emit_event(
                            args.json_events,
                            "stage",
                            stage="verifying_receipt",
                            progress=98,
                            message="正在从抖音官方作品页只读获取实际发文日期与真实分享链接…",
                        )
                        rec_info = read_publish_record_on_page(
                            page,
                            "douyin",
                            manage_url=urls["manage"],
                            official_manage_url=urls["official_manage"],
                            expected_identity=args.expected_identity or detected_identity,
                            detected_identity=detected_identity,
                            post_id=post_id,
                            title=args.title,
                            post_url=after_url,
                            allow_loopback=bool(base_url),
                            observed_items=observed_after_pub,
                        )
                        if rec_info.get("postId") and not post_id:
                            post_id = str(rec_info["postId"])
                    except Exception as exc:  # noqa: BLE001
                        rec_info = {
                            "shareUrlReason": f"发布后读取分享链接异常（不影响发文成功）：{str(exc)[:100]}",
                            "dateReason": f"发布后读取发文日期异常：{str(exc)[:100]}",
                        }
                emit_event(
                    args.json_events,
                    "receipt",
                    receiptState=r_state,
                    receiptStateLabel=RECEIPT_STATE_LABELS[r_state],
                    kind=r_kind,
                    stageReached="receipt_confirmed" if r_state != "submitted" else "submitting",
                    officialResumeUrl=urls["official_manage"],
                    publishedUrl=after_url,
                    postId=post_id,
                    screenshot=str(after_shot),
                    aiDeclared=ai_ok,
                    coverUploaded=cover_ok,
                    starmapAttached=starmap_attached,
                    collectionStatus=collection_status,
                    collectionName=collection_name_used,
                    collectionMessage=collection_msg,
                    needsDuplicateCheck=(r_state == "submitted"),
                    detectedIdentity=detected_identity,
                    publishedAt=str(rec_info.get("publishedAt") or ""),
                    publishedDate=str(rec_info.get("publishedDate") or ""),
                    publishedTimeText=str(rec_info.get("publishedTimeText") or ""),
                    dateSource=str(rec_info.get("dateSource") or ""),
                    dateReason=str(rec_info.get("dateReason") or ""),
                    shareUrl=str(rec_info.get("shareUrl") or ""),
                    shareUrlSource=str(rec_info.get("shareUrlSource") or ""),
                    shareUrlReason=str(rec_info.get("shareUrlReason") or ""),
                    rejectedCandidateUrl=str(rec_info.get("rejectedCandidateUrl") or ""),
                    summary=r_summary,
                )
                ctx.close()
                return 0

            emit_event(
                args.json_events,
                "receipt",
                receiptState="unknown",
                receiptStateLabel=RECEIPT_STATE_LABELS["unknown"],
                kind="submitted_unverified",
                stageReached="submitting",
                stoppedAtStep="核验提交回执失败（状态未知）",
                unfinishedSteps=[f"先点击「查重」或前往 {urls['official_manage']} 核实是否已发布"],
                officialResumeUrl=urls["official_manage"],
                resumeHint="已点发布但未检测到可靠回执，必须先查重确认未重复才允许重试。",
                needsDuplicateCheck=True,
                publishedUrl=after_url,
                postId=post_id,
                screenshot=str(after_shot),
                aiDeclared=ai_ok,
                coverUploaded=cover_ok,
                starmapAttached=starmap_attached,
                summary=r_summary,
            )
            ctx.close()
            return 10

        # fill 模式：明确区分“已填表待人工提交”，绝不伪报已发布
        try:
            page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
            page.wait_for_timeout(600)
            publish_button = page.get_by_role("button", name="发布").first
            if publish_button.count():
                publish_button.scroll_into_view_if_needed(timeout=4000)
            else:
                text_button = page.get_by_text("发布", exact=True).first
                if text_button.count():
                    text_button.scroll_into_view_if_needed(timeout=4000)
            page.wait_for_timeout(400)
            log("已滚到页面底部，「发布」按钮在视口内")
        except Exception as exc:  # noqa: BLE001
            log(f"滚动到底部失败: {str(exc)[:80]}")

        emit_event(
            args.json_events,
            "receipt",
            receiptState="awaiting_confirmation",
            receiptStateLabel=RECEIPT_STATE_LABELS["awaiting_confirmation"],
            kind="filled_awaiting_submit",
            stageReached="ready_for_manual_submit",
            stoppedAtStep="提交前人工确认（fill 模式）",
            unfinishedSteps=["核对标题、封面、AI声明及星图挂载", "在抖音官方发布页亲自点击「发布」"],
            officialResumeUrl=urls["official_upload"],
            resumeHint="已完成上传与填表，未点击发布；请复核后点击官方「发布」按钮。",
            publishedUrl=page.url or UPLOAD,
            screenshot=str(shot),
            aiDeclared=ai_ok,
            coverUploaded=cover_ok,
            starmapAttached=starmap_attached,
            collectionStatus=collection_status,
            collectionName=collection_name_used,
            collectionMessage=collection_msg,
            summary="已完成上传与填表（fill 模式），未点击发布，待本人复核后手动点击发布",
        )
        if not args.headless:
            log("fill 模式：未点发布，窗口一直保留；点完发布或关掉窗口后退出（最长 30 分钟）")
            deadline = time.time() + 1800
            while time.time() < deadline:
                try:
                    if page.is_closed():
                        break
                except Exception:  # noqa: BLE001
                    break
                page.wait_for_timeout(2000)

        ctx.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
