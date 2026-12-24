"""多平台隔离会话视频发布器（微信视频号 / 快手 / 小红书）。

设计原则（DUAN-14 / DUAN-15）：
1. 每账号强制使用独立隔离的 --profile-dir，绝不跨号复用登录态，绝不读取或打印明文 Cookie/Token/密码。
2. 禁止绕过任何平台授权、扫码、滑块、短信或人机验证；遇到验证弹窗或资质缺失立即停止并明确指出停在哪一步及官方续办链接。
3. 严禁把「只打开网页」伪报为自动发布；严格区分 7 类回执状态：
   - draft（草稿）
   - awaiting_confirmation（待确认：fill 停在提交前 / 需本人验证或补办资质）
   - submitted（已提交）
   - under_review（审核中）
   - published（已发布）
   - failed（失败：未触发提交，修复后可直接重试）
   - unknown（未知状态：已点提交但无可靠回执，必须先查重再允许重试）
4. 落实 DUAN-14 规则：微信视频号、快手、小红书严禁自动填入站外导流话术（红果短剧、去红果搜别名、第三方口令、加V等）。

退出码约定（与抖音 publish_video.py 保持一致）：
    0  成功（具体状态由 receipt.receiptState 标明）
    2  参数错误 / 文件缺失 / 命中禁用站外话术拦截
    3  登录态失效 / 未登录
    4  上传失败 / 上传中断 / 未等到编辑表单
    5  未找到发布或草稿按钮
    6  上传页未就绪或必要声明失败
    7  账号身份不匹配（防切错号，立即中止）
    8  推广任务挂载失败
    9  触发平台人机验证 / 滑块 / 短信验证（禁止绕过，交由本人处理）
    10 已点击提交但未拿到可靠成功回执（unknown / submitted_unverified，重试前必须查重）
    11 平台资质/权限缺失或该步骤平台未开放（明确提示官方续办路径）
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from playwright.sync_api import TimeoutError as PWTimeout
from playwright.sync_api import sync_playwright

try:
    _LIB_DIR = str(Path(__file__).resolve().parent)
    if _LIB_DIR not in sys.path:
        sys.path.insert(0, _LIB_DIR)
    from publish_record_reader import attach_work_list_observer, read_publish_record_on_page
except Exception:  # noqa: BLE001
    attach_work_list_observer = None
    read_publish_record_on_page = None

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

EVENT_PREFIX = "@@PUBLISH_EVENT@@ "

_SENSITIVE_RE = re.compile(
    r"(?i)(?<![A-Za-z0-9_])(cookie|sessionid|access_token|refresh_token|auth_token|csrf_token|token|authorization|bearer\s+\S+|password|passwd|secret)\s*[:=]\s*[^\s,;&]+"
)

# DUAN-14 禁用的站外导流高危话术（视频号/快手/小红书绝不自动填入）
DISALLOWED_OFFPLATFORM_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("红果站外导流词", re.compile(r"红果短剧|打开红果|去红果|红果\s*app|红果搜|红果看", re.I)),
    ("番茄站外导流词", re.compile(r"番茄短剧|打开番茄|去番茄搜", re.I)),
    ("站外搜别名/口令引导", re.compile(r"搜别名|搜索别名|口令码|复制口令|去.{1,6}搜|评论区置顶看|看置顶评论", re.I)),
    ("私域/第三方联系方式引导", re.compile(r"加微信|加\s*v\b|vx[:：]?\s*[a-z0-9_-]{3,}|私信领全集|二维码看全集|站外看全集", re.I)),
]

PLATFORM_SPECS: dict[str, dict[str, Any]] = {
    "channels": {
        "name": "微信视频号",
        "home": "https://channels.weixin.qq.com/platform",
        "upload": "https://channels.weixin.qq.com/platform/post/create",
        "manage": "https://channels.weixin.qq.com/platform/post/list",
        "login_url_markers": ("/login",),
        "login_texts": ("微信扫码", "使用微信扫一扫", "扫码登录", "登录已过期"),
        "verify_texts": ("接收短信验证码", "短信验证码", "请输入验证码", "输入验证码", "安全验证", "身份验证", "滑块验证", "拖动滑块", "微信安全验证", "手机号验证", "验证身份", "账号存在异常"),
        "qual_texts": ("暂未开通视频号", "请先在微信客户端开通", "未完成实名认证", "当前账号暂无发表权限", "已被限制发表"),
        "identity_selectors": (
            "[data-testid='account-name']",
            ".finder-nickname",
            "[class*='finder-nickname']",
            "[class*='nickname']",
            "[class*='account-name']",
            "[class*='user-name']",
            "header [class*='name']",
        ),
        "title_max_len": 16,
        "desc_max_len": 1000,
    },
    "kuaishou": {
        "name": "快手",
        "home": "https://cp.kuaishou.com/profile",
        "upload": "https://cp.kuaishou.com/article/publish/video?tabType=1",
        "manage": "https://cp.kuaishou.com/article/manage/video",
        "login_url_markers": ("passport.kuaishou.com", "/login"),
        "login_texts": ("扫码登录", "密码登录", "验证码登录", "立即登录", "登录快手创作者"),
        "verify_texts": ("接收短信验证码", "短信验证码", "请输入验证码", "输入验证码", "安全验证", "身份验证", "滑块验证", "拖动滑块", "图形验证码", "获取短信验证码", "手机号验证", "风控验证"),
        "qual_texts": ("请先完成实名认证", "账号已被封禁", "暂不支持网页发布", "暂无发布权限", "已被限制发布"),
        "identity_selectors": (
            "[data-testid='account-name']",
            "[class*='user-name']",
            "[class*='userName']",
            "[class*='nickname']",
            "[class*='account-name']",
            "header [class*='name']",
        ),
        "title_max_len": 40,
        "desc_max_len": 500,
    },
    "xiaohongshu": {
        "name": "小红书",
        "home": "https://creator.xiaohongshu.com/new/home",
        "upload": "https://creator.xiaohongshu.com/publish/publish",
        "manage": "https://creator.xiaohongshu.com/creator/post",
        "login_url_markers": ("/login",),
        "login_texts": ("短信登录", "扫码登录", "登录创作服务平台", "手机号登录"),
        "verify_texts": ("接收短信验证码", "短信验证码", "请输入验证码", "输入验证码", "安全验证", "身份验证", "滑块验证", "拖动滑块", "极验", "旋转验证", "扫码验证", "账号异常", "请完成验证"),
        "qual_texts": ("暂未开通发布权限", "请先完成实名认证", "笔记发布受限", "账号处于禁言状态", "专业号资质未完成"),
        "identity_selectors": (
            "[data-testid='account-name']",
            ".account-name",
            "[class*='account-name']",
            "[class*='user-name']",
            "[class*='nickname']",
            "header [class*='name']",
        ),
        "title_max_len": 20,
        "desc_max_len": 1000,
    },
}

RECEIPT_STATE_LABELS = {
    "draft": "草稿",
    "awaiting_confirmation": "待确认",
    "submitted": "已提交",
    "under_review": "审核中",
    "published": "已发布",
    "failed": "失败",
    "unknown": "未知状态",
}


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


def validate_base_url(base_url: str) -> str:
    raw = str(base_url or "").strip().rstrip("/")
    if not raw:
        return ""
    parsed = urlparse(raw)
    if parsed.scheme not in ("http", "https") or parsed.hostname not in ("127.0.0.1", "localhost"):
        raise ValueError("出于安全限制，--base-url 仅允许本地回环模拟服务（127.0.0.1 / localhost）")
    return raw


def resolve_urls(platform: str, base_url: str) -> dict[str, str]:
    spec = PLATFORM_SPECS[platform]
    if not base_url:
        return {
            "home": spec["home"],
            "upload": spec["upload"],
            "manage": spec["manage"],
            "official_upload": spec["upload"],
            "official_manage": spec["manage"],
        }
    return {
        "home": f"{base_url}/{platform}/home",
        "upload": f"{base_url}/{platform}/upload",
        "manage": f"{base_url}/{platform}/manage",
        "official_upload": spec["upload"],
        "official_manage": spec["manage"],
    }


def check_disallowed_copy(title: str, desc: str, topics: str) -> list[str]:
    combined = "\n".join([str(title or ""), str(desc or ""), str(topics or "")])
    hits: list[str] = []
    for label, pattern in DISALLOWED_OFFPLATFORM_PATTERNS:
        m = pattern.search(combined)
        if m:
            hits.append(f"{label}（命中「{m.group(0)}」）")
    return hits


def kill_stale_profile(profile_dir: Path) -> None:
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
        subprocess.run(["powershell", "-NoProfile", "-Command", script], capture_output=True, timeout=20)
    except Exception:  # noqa: BLE001
        pass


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


def _safe_body_text(target, limit: int = 2000) -> str:
    try:
        return (target.inner_text("body") or "")[:limit]
    except Exception:  # noqa: BLE001
        return ""


def find_work_scope(page):
    """部分官方页（如微信视频号助手 wujie/micro-app）会把上传表单嵌在 iframe 中。"""
    try:
        if page.locator("input[type='file']").count() > 0:
            return page
    except Exception:  # noqa: BLE001
        pass
    for frame in page.frames:
        if frame == page.main_frame:
            continue
        try:
            if frame.locator("input[type='file']").count() > 0:
                return frame
        except Exception:  # noqa: BLE001
            continue
    return page


def wait_for_work_scope(page, timeout_ms: int = 35000, poll_ms: int = 250):
    """轮询等待主页面或 iframe 中出现已挂载的视频上传控件（含隐藏的 input[type=file]）。

    微信视频号发布页的 input[type=file] 是隐藏控件（宽高为 0），不能按可见性等待，
    且表单可能异步渲染在 micro-app iframe 中，因此需要跨帧轮询“已挂载”状态。
    """
    deadline = time.time() + max(1.0, timeout_ms / 1000.0)
    while True:
        try:
            if page.locator("input[type='file']").count() > 0:
                return page
        except Exception:  # noqa: BLE001
            pass
        for frame in page.frames:
            if frame == page.main_frame:
                continue
            try:
                if frame.locator("input[type='file']").count() > 0:
                    return frame
            except Exception:  # noqa: BLE001
                continue
        if time.time() >= deadline:
            return None
        try:
            page.wait_for_timeout(poll_ms)
        except Exception:  # noqa: BLE001
            return None


def detect_verification_gate(page, platform: str) -> str:
    spec = PLATFORM_SPECS[platform]
    body = _safe_body_text(page, 1800)
    for kw in spec["verify_texts"]:
        if kw in body:
            return kw
    try:
        loc = page.locator(
            "iframe[src*='verify'], iframe[src*='captcha'], .captcha-verify-container, input[placeholder*='验证码'], [data-gate='verification']"
        )
        for i in range(min(loc.count(), 10)):
            if loc.nth(i).is_visible():
                return "页面出现安全验证码弹窗"
    except Exception:  # noqa: BLE001
        pass
    return ""


def _wait_verification_clear(page, platform: str, verify_reason: str, *, max_wait_sec: int, json_events: bool, base_url: str = "") -> tuple[bool, str]:
    if max_wait_sec <= 0:
        return False, "no_wait"
    plat_name = PLATFORM_SPECS[platform]["name"]
    msg = f"检测到{plat_name}验证弹窗（{verify_reason}），已保持浏览器窗口打开，请直接输入验证码或扫码完成验证（最长等待 {max_wait_sec} 秒）…"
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
        if not detect_verification_gate(page, platform):
            page.wait_for_timeout(450 if base_url else 2000)
            if not detect_verification_gate(page, platform):
                return True, "cleared"
        page.wait_for_timeout(poll_ms)
    return False, "timeout"


def detect_qualification_block(page, platform: str) -> str:
    spec = PLATFORM_SPECS[platform]
    body = _safe_body_text(page, 1800)
    for kw in spec["qual_texts"]:
        if kw in body:
            return kw
    try:
        el = page.locator("[data-gate='qualification']").first
        if el.count():
            return (el.inner_text() or "平台资质/权限缺失").strip()[:80]
    except Exception:  # noqa: BLE001
        pass
    return ""


def detect_login_state(page, platform: str) -> tuple[bool, str]:
    spec = PLATFORM_SPECS[platform]
    url = (page.url or "").lower()
    if any(m in url for m in spec["login_url_markers"]):
        return False, ""
    body = _safe_body_text(page, 1400)
    if any(t in body for t in spec["login_texts"]):
        return False, ""

    selectors = list(spec["identity_selectors"])
    nick = ""
    try:
        nick = page.evaluate(
            """(sels) => {
                for (const s of sels) {
                    const nodes = Array.from(document.querySelectorAll(s));
                    for (const el of nodes) {
                        const t = (el.textContent || '').trim().replace(/\\s+/g, ' ');
                        if (t && t.length >= 1 && t.length <= 40 && !/^(登录|首页|发布|创作中心|视频号助手|快手创作者|小红书创作服务平台)$/.test(t)) {
                            return t;
                        }
                    }
                }
                return '';
            }""",
            selectors,
        ) or ""
    except Exception:  # noqa: BLE001
        nick = ""
    return True, str(nick).strip()


def identity_matches(expected: str, detected: str) -> bool:
    exp = str(expected or "").strip().lower()
    if not exp:
        return True
    det = str(detected or "").strip().lower()
    if not det:
        return False
    return exp == det or exp in det or det in exp


def wait_for_login_identity(
    page,
    platform: str,
    expected_identity: str = "",
    *,
    timeout_ms: int = 15000,
    poll_ms: int = 300,
) -> tuple[bool, str, str]:
    """等待官方首页完成初始渲染后再判定登录态与账号身份，避免把加载中的空白页误判为已登录/未识别。

    返回 (logged_in, detected_identity, reason)，reason 取值：
    verification / logged_out / timeout / identity_unknown / logged_in。
    """
    expected = str(expected_identity or "").strip()
    is_loopback = any(h in (page.url or "").lower() for h in ("127.0.0.1", "localhost"))
    budget = 2.0 if is_loopback else max(3.0, timeout_ms / 1000.0)
    deadline = time.time() + budget
    while True:
        verify_reason = detect_verification_gate(page, platform)
        if verify_reason:
            return False, "", "verification"
        try:
            ok, nick = detect_login_state(page, platform)
        except Exception:  # noqa: BLE001
            ok, nick = False, ""
        nick = str(nick or "").strip()
        if not ok:
            return False, "", "logged_out"
        if nick:
            return True, nick, "logged_in"
        body = _safe_body_text(page, 600).strip()
        if not expected and len(body) >= 10:
            return True, "", "logged_in"
        if time.time() >= deadline:
            if not body:
                return False, "", "timeout"
            return True, "", ("identity_unknown" if expected else "logged_in")
        try:
            page.wait_for_timeout(poll_ms)
        except Exception:  # noqa: BLE001
            return False, "", "timeout"


def emit_receipt(
    enabled: bool,
    *,
    receipt_state: str,
    kind: str,
    stage_reached: str,
    summary: str,
    official_resume_url: str,
    stopped_at_step: str = "",
    unfinished_steps: list[str] | None = None,
    resume_hint: str = "",
    published_url: str = "",
    post_id: str = "",
    screenshot: str = "",
    ai_declared: bool = False,
    cover_uploaded: bool = False,
    needs_duplicate_check: bool = False,
    detected_identity: str = "",
    published_at: str = "",
    published_date: str = "",
    published_time_text: str = "",
    date_source: str = "",
    date_reason: str = "",
    share_url: str = "",
    share_url_source: str = "",
    share_url_reason: str = "",
    rejected_candidate_url: str = "",
) -> None:
    emit_event(
        enabled,
        "receipt",
        receiptState=receipt_state,
        receiptStateLabel=RECEIPT_STATE_LABELS.get(receipt_state, receipt_state),
        kind=kind,
        stageReached=stage_reached,
        stoppedAtStep=stopped_at_step,
        unfinishedSteps=unfinished_steps or [],
        officialResumeUrl=official_resume_url,
        resumeHint=resume_hint,
        publishedUrl=published_url,
        postId=post_id,
        screenshot=screenshot,
        aiDeclared=ai_declared,
        coverUploaded=cover_uploaded,
        needsDuplicateCheck=needs_duplicate_check,
        detectedIdentity=detected_identity,
        publishedAt=published_at,
        publishedDate=published_date,
        publishedTimeText=published_time_text,
        dateSource=date_source,
        dateReason=date_reason,
        shareUrl=share_url,
        shareUrlSource=share_url_source,
        shareUrlReason=share_url_reason,
        rejectedCandidateUrl=rejected_candidate_url,
        summary=summary,
    )


def _click_first_visible(scope, selectors: list[str], timeout_ms: int = 3500) -> bool:
    for sel in selectors:
        try:
            loc = scope.locator(sel).first
            if loc.count() and loc.is_visible():
                loc.click(timeout=timeout_ms)
                return True
        except Exception:  # noqa: BLE001
            continue
    return False


def _fill_first(scope, selectors: list[str], value: str) -> bool:
    text = str(value or "").strip()
    if not text:
        return False
    for sel in selectors:
        try:
            loc = scope.locator(sel).first
            if not loc.count():
                continue
            tag = (loc.evaluate("el => el.tagName.toLowerCase()") or "").strip()
            is_ce = bool(loc.evaluate("el => el.isContentEditable"))
            if is_ce or tag not in ("input", "textarea"):
                loc.click(timeout=3000)
                loc.evaluate("el => { el.textContent = ''; }")
                kb = scope.page.keyboard if hasattr(scope, "page") else loc.page.keyboard
                parts = text.split("\n")
                for idx, part in enumerate(parts):
                    if idx > 0:
                        kb.press("Shift+Enter")
                    if part:
                        kb.insert_text(part)
            else:
                loc.fill(text, timeout=4000)
            return True
        except Exception:  # noqa: BLE001
            continue
    return False


def _try_upload_cover(scope, cover_path: str, trigger_texts: list[str], out_dir: Path | None = None) -> bool:
    if not cover_path or not Path(cover_path).is_file():
        return False
    upload_path = cover_path
    try:
        from PIL import Image  # type: ignore

        with Image.open(cover_path) as im:
            rgb = im.convert("RGB")
            clean = Image.new("RGB", rgb.size)
            clean.paste(rgb)
            dest = (out_dir or Path(cover_path).parent) / "cover_upload_norm.png"
            clean.save(dest, format="PNG", optimize=True)
            upload_path = str(dest)
    except Exception:  # noqa: BLE001
        upload_path = cover_path
    try:
        for txt in trigger_texts:
            node = scope.get_by_text(txt, exact=False).first
            if node.count() and node.is_visible():
                try:
                    node.click(timeout=3000)
                    scope.wait_for_timeout(800)
                    break
                except Exception:  # noqa: BLE001
                    pass
        # 优先寻找 accept=image 的 input，避免误触视频 file input
        img_inputs = scope.locator("input[type='file'][accept*='image'], input[data-role='cover-input']")
        if img_inputs.count():
            img_inputs.last.set_input_files(upload_path)
            scope.wait_for_timeout(1000)
            _click_first_visible(scope, ["button:has-text('确定')", "button:has-text('完成')", "button:has-text('保存封面')"])
            return True
    except Exception as exc:  # noqa: BLE001
        log(f"封面上传跳过: {str(exc)[:100]}")
    return False


def _try_ai_declaration(scope) -> bool:
    """尽量勾选官方页的 AI 生成内容声明；勾选不到时不伪造。"""
    try:
        for sel in (
            "input[type='checkbox'][data-role='ai-declaration']",
            "label:has-text('AI生成')",
            "label:has-text('内容由AI生成')",
            "label:has-text('人工智能生成')",
        ):
            loc = scope.locator(sel).first
            if loc.count() and loc.is_visible():
                try:
                    if sel.startswith("input"):
                        if not loc.is_checked():
                            loc.check(timeout=3000)
                    else:
                        loc.click(timeout=3000)
                    scope.wait_for_timeout(300)
                    return True
                except Exception:  # noqa: BLE001
                    continue
        # 下拉式自主声明
        for trigger in ("text=自主声明", "text=创作声明", "text=请选择声明"):
            trig = scope.locator(trigger).first
            if trig.count() and trig.is_visible():
                trig.click(timeout=3000)
                scope.wait_for_timeout(500)
                for opt_txt in ("内容由AI生成", "AI生成", "人工智能生成"):
                    opt = scope.get_by_text(opt_txt, exact=False).first
                    if opt.count() and opt.is_visible():
                        opt.click(timeout=3000)
                        scope.wait_for_timeout(300)
                        return True
    except Exception:  # noqa: BLE001
        pass
    return False


def _wait_channels_form_ready(page, timeout_ms: int = 45000):
    """等待微信视频号发布页（含 micro-app iframe）渲染出可识别的表单/上传区。"""
    deadline = time.time() + max(5.0, timeout_ms / 1000.0)
    while True:
        holders = [page] + [f for f in page.frames if f != page.main_frame]
        for holder in holders:
            try:
                body = _safe_body_text(holder, 4000)
                if any(k in body for k in ("视频描述", "发表动态", "支持上传", "短视频", "添加描述")):
                    return holder
                if holder.locator("input[type='file']").count() > 0:
                    return holder
            except Exception:  # noqa: BLE001
                continue
        if time.time() >= deadline:
            return None
        try:
            page.wait_for_timeout(300)
        except Exception:  # noqa: BLE001
            return None


def _find_file_input_across(page, scope=None):
    """在主页及所有 iframe 中查找视频文件输入控件（优先 video accept，排除纯图片封面输入）。"""
    holders = []
    if scope is not None:
        holders.append(scope)
    holders.append(page)
    holders.extend(f for f in page.frames if f != page.main_frame)
    seen = set()
    for holder in holders:
        try:
            key = id(holder)
        except Exception:  # noqa: BLE001
            key = None
        if key in seen:
            continue
        if key is not None:
            seen.add(key)
        try:
            loc = holder.locator("input[type='file']")
            count = min(loc.count(), 10)
            fallback = None
            for i in range(count):
                cand = loc.nth(i)
                try:
                    accept = str(cand.get_attribute("accept") or "").lower()
                except Exception:  # noqa: BLE001
                    accept = ""
                if "video" in accept or not accept:
                    return cand
                if "image" not in accept and fallback is None:
                    fallback = cand
            if fallback is not None:
                return fallback
        except Exception:  # noqa: BLE001
            continue
    return None


def _start_channels_upload(page, scope, video: Path) -> tuple[bool, str]:
    """微信视频号专用上传启动：兼容直接文件控件、点击上传区触发 file_chooser、micro-app iframe。"""
    inp = _find_file_input_across(page, scope)
    if inp is not None:
        try:
            inp.set_input_files(str(video))
            return True, "file-input"
        except Exception as exc:  # noqa: BLE001
            log(f"[channels] 直接投递视频控件失败，改为点击上传区: {str(exc)[:100]}")

    holders = [scope, page] + [f for f in page.frames if f != page.main_frame]
    tried = 0
    for holder in holders:
        for trigger in ("支持上传", "上传视频", "点击上传", "添加视频", "发表动态"):
            try:
                trig = holder.get_by_text(trigger, exact=False).first
                if not trig.count() or not trig.is_visible():
                    continue
                tried += 1
                try:
                    with page.expect_file_chooser(timeout=5000) as fc_info:
                        trig.click(timeout=4000)
                    fc_info.value.set_files(str(video))
                    return True, f"file-chooser:{trigger}"
                except Exception:  # noqa: BLE001
                    page.wait_for_timeout(800)
                    inp = _find_file_input_across(page, scope)
                    if inp is not None:
                        try:
                            inp.set_input_files(str(video))
                            return True, f"click-then-input:{trigger}"
                        except Exception:  # noqa: BLE001
                            pass
            except Exception:  # noqa: BLE001
                continue
    return False, f"no-upload-control(tried={tried})"


def _extract_upload_pct(body: str) -> int | None:
    """从页面文本中提取视频上传进度百分比，排除「封面检测中99%」等干扰百分比。"""
    progress = re.search(r"(\d{1,3})\s*%\s*取消上传", body or "")
    if progress and int(progress[1]) <= 100:
        return int(progress[1])
    for m in re.finditer(r"(\d{1,3})\s*%", str(body or "")):
        start = max(0, m.start() - 16)
        ctx = str(body)[start:m.end() + 12]
        if "封面" in ctx or "检测" in ctx:
            continue
        try:
            val = int(m.group(1))
        except Exception:  # noqa: BLE001
            continue
        if 0 <= val <= 100:
            return val
    return None


def _wait_upload_ready(page, scope, platform: str, editor_selectors: list[str], out_dir: Path, timeout_sec: int = 720) -> tuple[bool, str]:
    """轮询等待视频上传与转码完成，显式识别上传中断/失败、停滞与安全验证。"""
    deadline = time.time() + max(5, int(timeout_sec or 0))
    last_progress_log = 0.0
    warned_start = False
    uploaded_seen = False
    last_pct = None
    last_pct_change = time.time()
    loop_start = time.time()
    while time.time() < deadline:
        page.wait_for_timeout(1200)
        verify_reason = detect_verification_gate(page, platform)
        if verify_reason:
            return False, f"VERIFY:{verify_reason}"
        body = _safe_body_text(page, 3000) + "\n" + (_safe_body_text(scope, 3000) if scope != page else "")
        for err_kw in ("上传失败", "上传中断", "网络中断", "转码失败", "视频格式不支持", "文件解析失败", "上传出错", "文件上传失败"):
            if err_kw in body:
                return False, f"UPLOAD_ERR:{err_kw}"
        editor_found = False
        for sel in editor_selectors:
            try:
                if scope.locator(sel).count() > 0:
                    editor_found = True
                    break
            except Exception:  # noqa: BLE001
                continue
        pct_val = None
        if platform == "channels":
            # 视频号的上传层可能在另一个子框架内，按钮文字有空白。
            for frame in getattr(page, "frames", ()):
                if frame in (scope, getattr(page, "main_frame", None)):
                    continue
                try:
                    extra = frame.locator("body").inner_text(timeout=500)
                    if re.search(r"取消\s*上传|上传中|封面预览|转码中", extra):
                        body += "\n" + extra[:5000]
                except Exception:
                    continue
            body = re.sub(r"取消\s*上传", "取消上传", body).replace("％", "%")
            pct_val = _extract_upload_pct(body)
            cancel_visible = "取消上传" in body
            upload_active = cancel_visible or any(k in body for k in ("上传中", "正在上传")) or (pct_val is not None and pct_val < 100)
            explicit_done = any(k in body for k in ("上传成功", "上传完成", "重新上传", "替换视频", "更换视频", "转码完成", "可发布", "视频已上传"))
            has_preview = any(k in body for k in ("封面预览", "更换封面", "编辑封面"))
            upload_done_marker = explicit_done or (has_preview and not upload_active and uploaded_seen)
            if upload_active or "转码中" in body:
                upload_done_marker = False
            if upload_active:
                uploaded_seen = True
            if pct_val is not None and pct_val != last_pct:
                last_pct = pct_val
                last_pct_change = time.time()
            if upload_active and cancel_visible and time.time() - last_pct_change >= 300 and (last_pct is None or last_pct < 100):
                page.screenshot(path=str(out_dir / f"{platform}-upload-stalled.png"), full_page=True)
                return False, f"UPLOAD_ERR:上传进度长时间停滞（{last_pct if last_pct is not None else '未显示进度'}）"
            if not uploaded_seen and not upload_active and not explicit_done and editor_found and time.time() - loop_start >= 75 and last_pct is None and not warned_start:
                page.screenshot(path=str(out_dir / f"{platform}-upload-not-started.png"), full_page=True)
                warned_start = True
                log("[channels] 暂未读到上传进度，继续等待明确完成信号")
        else:
            upload_active = False
            upload_done_marker = any(k in body for k in ("上传成功", "重新上传", "替换视频", "转码完成", "100%", "可发布"))
        if platform == "channels" and (upload_active or "转码中" in body):
            if time.time() - last_progress_log >= 15:
                last_progress_log = time.time()
                log(f"[channels] 等待上传或转码完成，进度 {pct_val if pct_val is not None else chr(45)}%")
            continue
        if editor_found and (upload_done_marker or "[data-upload-ready='1']" in body):
            return True, "ok"
        try:
            if scope.locator("[data-upload-ready='1']").count() > 0 and editor_found:
                return True, "ok"
        except Exception:  # noqa: BLE001
            pass
        now = time.time()
        if now - last_progress_log >= 15:
            last_progress_log = now
            if platform == "channels":
                if pct_val is not None and upload_active:
                    log(f"[{platform}] 视频上传中… {pct_val}%（等待上传/转码完成）")
                elif upload_active:
                    log(f"[{platform}] 视频上传中…（页面暂未显示百分比，继续等待上传/转码）")
            else:
                pct_match = re.search(r"(\d{1,3})\s*%", body)
                if pct_match and upload_active:
                    log(f"[{platform}] 视频上传中… {pct_match.group(1)}%（等待上传/转码完成）")
    page.screenshot(path=str(out_dir / f"{platform}-upload-timeout.png"), full_page=True)
    return False, "UPLOAD_ERR:等待上传或转码就绪超时"


def _extract_post_id(page, url: str) -> str:
    try:
        el = page.locator("[data-post-id]").first
        if el.count():
            pid = (el.get_attribute("data-post-id") or "").strip()
            if pid:
                return pid
    except Exception:  # noqa: BLE001
        pass
    m = re.search(r"(?:postId|photoId|noteId|videoId|id)=([A-Za-z0-9_-]{6,48})", url or "")
    if m:
        return m.group(1)
    return ""


def _classify_post_submit(page, platform: str, manage_marker: str) -> tuple[str, str, str]:
    """提交后回执严格分级：绝不把无证据的页面当成已发布。返回 (receipt_state, kind, summary)。"""
    after_url = page.url or ""
    after_text = " ".join(_safe_body_text(page, 2000).split())
    try:
        marker_el = page.locator("[data-receipt-state]").first
        if marker_el.count():
            rs = (marker_el.get_attribute("data-receipt-state") or "").strip()
            if rs in ("failed", "rejected"):
                return "failed", "platform_rejected", (marker_el.inner_text() or "").strip()[:120] or "平台审核未通过"
            if rs in ("published", "under_review", "submitted", "unknown", "draft"):
                desc = (marker_el.inner_text() or "").strip()[:120]
                return rs, ("submitted_unverified" if rs == "unknown" else rs), desc or f"平台返回状态：{RECEIPT_STATE_LABELS[rs]}"
    except Exception:  # noqa: BLE001
        pass

    # 管理页可能混有历史作品，不据此认定本次作品已公开。
    if any(k in after_text for k in ("审核中", "已提交审核", "等待审核", "发表中", "待审核", "待审")):
        return "under_review", "under_review", "官方页提示待审，请在作品管理页核实本次作品"
    if manage_marker and manage_marker in after_url:
        return "submitted", "submitted", "已跳转作品管理页，尚未核实本次作品是否发布，请补查记录"
    for reason in ("审核未通过", "审核不通过", "审核失败", "已驳回", "拒审", "发布失败"):
        if reason in after_text:
            return "failed", "platform_rejected", f"官方页提示{reason}，请查看平台具体原因"
    if any(k in after_text for k in ("提交成功", "已提交", "请求已受理")):
        return "submitted", "submitted", "官方页已受理提交，尚未显示最终审核或公开结果"
    if "发布成功" in after_text or "发表成功" in after_text:
        return "published", "published", "官方页明确返回发布成功回执"
    return "unknown", "submitted_unverified", "已点击提交但未拿到可靠成功跳转或回执，重试前必须先到作品管理查重"


def run_auth_check(args, profile_dir: Path, urls: dict[str, str]) -> int:
    plat_name = PLATFORM_SPECS[args.platform]["name"]
    emit_event(args.json_events, "stage", stage="opening_page", progress=20, message=f"正在打开{plat_name}官方创作者中心校验登录态…")
    kill_stale_profile(profile_dir)
    with sync_playwright() as p:
        ctx = launch_context(p, profile_dir, headless=args.headless)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto(urls["home"], wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(1800)

        verify_reason = detect_verification_gate(page, args.platform)
        if verify_reason:
            emit_event(
                args.json_events,
                "auth",
                loggedIn=False,
                needsVerification=True,
                reason=verify_reason,
                officialResumeUrl=urls["official_upload"],
                message=f"触发{plat_name}安全验证（{verify_reason}），禁止绕过，请本人重新授权处理",
            )
            ctx.close()
            return 9

        ok, nick, login_reason = wait_for_login_identity(page, args.platform, args.expected_identity, timeout_ms=12000)
        if login_reason == "verification":
            emit_event(
                args.json_events,
                "auth",
                loggedIn=False,
                needsVerification=True,
                reason="waiting_login_render_verification",
                officialResumeUrl=urls["official_upload"],
                message=f"检测登录时触发{plat_name}安全验证，禁止绕过，请本人重新授权处理",
            )
            ctx.close()
            return 9
        if not ok:
            msg = (
                f"{plat_name}登录态检测超时（页面尚未完成加载），请稍后重试检测登录"
                if login_reason == "timeout"
                else f"{plat_name}隔离会话未登录或登录已过期"
            )
            emit_event(
                args.json_events,
                "auth",
                loggedIn=False,
                detectedIdentity="",
                message=msg,
            )
            ctx.close()
            return 3

        matched = identity_matches(args.expected_identity, nick)
        emit_event(
            args.json_events,
            "auth",
            loggedIn=True,
            detectedIdentity=nick,
            expectedIdentity=args.expected_identity,
            identityMatched=matched,
            message=(
                f"{plat_name}登录有效（身份：{nick or '已登录'}）"
                if matched
                else f"未能确认当前{plat_name}登录身份：期望「{args.expected_identity}」，实际「{nick or '未识别'}」"
            ),
        )
        ctx.close()
        return 0 if matched else 7


def run_login(args, profile_dir: Path, urls: dict[str, str]) -> int:
    plat_name = PLATFORM_SPECS[args.platform]["name"]
    emit_event(args.json_events, "stage", stage="opening_page", progress=15, message=f"正在打开{plat_name}官方登录页，请本人扫码/验证…")
    kill_stale_profile(profile_dir)
    with sync_playwright() as p:
        ctx = launch_context(p, profile_dir, headless=False)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto(urls["home"], wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(1500)
        deadline = time.time() + 300
        logged_in = False
        detected = ""
        while time.time() < deadline:
            try:
                if page.is_closed():
                    break
            except Exception:  # noqa: BLE001
                break
            ok, nick, _reason = wait_for_login_identity(page, args.platform, args.expected_identity, timeout_ms=3000, poll_ms=250)
            if ok and (nick or not args.expected_identity):
                logged_in = True
                detected = nick
                page.wait_for_timeout(1000)
                _, nick2 = detect_login_state(page, args.platform)
                if nick2:
                    detected = nick2
                break
            page.wait_for_timeout(1200)

        matched = identity_matches(args.expected_identity, detected) if logged_in else False
        emit_event(
            args.json_events,
            "auth",
            loggedIn=logged_in,
            detectedIdentity=detected,
            expectedIdentity=args.expected_identity,
            identityMatched=matched,
            message=(
                f"{plat_name}重新授权成功（身份：{detected or '已登录'}）"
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


def run_duplicate_check(args, profile_dir: Path, urls: dict[str, str]) -> int:
    plat_name = PLATFORM_SPECS[args.platform]["name"]
    needle = str(args.title or "").strip()
    kill_stale_profile(profile_dir)
    with sync_playwright() as p:
        ctx = launch_context(p, profile_dir, headless=args.headless)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto(urls["manage"], wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(1500)

        verify_reason = detect_verification_gate(page, args.platform)
        if verify_reason:
            emit_event(
                args.json_events,
                "duplicate_check",
                checked=False,
                found=False,
                needsVerification=True,
                manageUrl=urls["official_manage"],
                message=f"查重时触发{plat_name}安全验证（{verify_reason}），请本人打开官方作品管理页查重",
            )
            ctx.close()
            return 9

        ok, nick, login_reason = wait_for_login_identity(page, args.platform, args.expected_identity, timeout_ms=12000)
        if login_reason == "verification":
            emit_event(
                args.json_events,
                "duplicate_check",
                checked=False,
                found=False,
                needsVerification=True,
                manageUrl=urls["official_manage"],
                message=f"查重时触发{plat_name}安全验证，请本人打开官方作品管理页查重",
            )
            ctx.close()
            return 9
        if not ok:
            msg = (
                f"{plat_name}登录态检测超时（页面尚未完成加载），请稍后重试查重"
                if login_reason == "timeout"
                else f"{plat_name}登录态已失效，无法自动查重，请重新授权或人工核对作品管理页"
            )
            emit_event(
                args.json_events,
                "duplicate_check",
                checked=False,
                found=False,
                manageUrl=urls["official_manage"],
                message=msg,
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

        body = _safe_body_text(page, 6000)
        found = bool(needle and needle[:16] in body)
        post_id = _extract_post_id(page, page.url or "") if found else ""
        status_hint = "under_review" if (found and "审核中" in body) else ("submitted" if found else "not_found")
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
                f"在{plat_name}作品管理页查到同名作品「{needle[:24]}」（{RECEIPT_STATE_LABELS.get(status_hint, status_hint)}），已阻止重复提交"
                if found
                else f"已在{plat_name}作品管理页查重，未发现同名作品「{needle[:24]}」，可安全重试"
            ),
        )
        ctx.close()
        return 0


def run_publish(args, profile_dir: Path, out_dir: Path, urls: dict[str, str]) -> int:
    platform = args.platform
    spec = PLATFORM_SPECS[platform]
    plat_name = spec["name"]

    if not args.file:
        emit_event(args.json_events, "error", code="file_missing", message="缺少 --file 视频路径参数")
        return 2
    video = Path(args.file)
    if not video.is_file():
        emit_event(args.json_events, "error", code="file_missing", message=f"成片文件不存在：{video.name}")
        return 2

    # DUAN-14 / DUAN-15 硬门控：不允许的站外导流话术绝不自动填入
    copy_hits = check_disallowed_copy(args.title, args.desc, args.topics)
    if copy_hits:
        msg = f"{plat_name}禁止自动填入站外导流话术：{'；'.join(copy_hits)}"
        emit_event(args.json_events, "error", code="disallowed_offplatform_copy", message=msg)
        emit_receipt(
            args.json_events,
            receipt_state="failed",
            kind="disallowed_offplatform_copy",
            stage_reached="preflight",
            stopped_at_step="preflight_copy_check",
            unfinished_steps=["清理标题/描述/话题中的站外导流表述后重新发起发布"],
            official_resume_url=urls["official_upload"],
            resume_hint="请按平台规范改为站内合规文案后重试，系统拒绝自动填入违规站外导流话术。",
            summary=msg,
        )
        return 2

    size_mb = video.stat().st_size / 1e6
    log(f"[{platform}] 视频={video.name} ({size_mb:.1f}MB) 模式={args.mode} 推广={args.promotion_type} 账号={args.account_id}")
    emit_event(args.json_events, "stage", stage="opening_page", progress=10, message=f"正在启动{plat_name}账号专属隔离会话…")
    kill_stale_profile(profile_dir)

    with sync_playwright() as p:
        ctx = launch_context(p, profile_dir, headless=args.headless)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()

        emit_event(args.json_events, "stage", stage="checking_login", progress=20, message=f"正在校验{plat_name}官方登录态…")
        page.goto(urls["home"], wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(1800)

        verify_reason = detect_verification_gate(page, platform)
        if verify_reason:
            shot = out_dir / f"{platform}-verify-gate.png"
            page.screenshot(path=str(shot), full_page=True)
            msg = f"登录检查阶段触发{plat_name}安全验证（{verify_reason}），系统禁止绕过，请本人完成验证"
            emit_event(args.json_events, "error", code="needs_manual_verification", message=msg)
            emit_receipt(
                args.json_events,
                receipt_state="awaiting_confirmation",
                kind="needs_manual_verification",
                stage_reached="checking_login",
                stopped_at_step="安全验证拦截",
                unfinished_steps=["本人点击「重新授权」完成官方验证", "验证通过后对该账号单项重试"],
                official_resume_url=urls["official_upload"],
                resume_hint=f"请在隔离会话窗口完成{plat_name}官方安全验证后重试，严禁绕过验证。",
                screenshot=str(shot),
                summary=msg,
            )
            ctx.close()
            return 9

        logged_in, detected_identity, login_reason = wait_for_login_identity(page, platform, args.expected_identity, timeout_ms=15000)
        if login_reason == "verification":
            shot = out_dir / f"{platform}-verify-gate.png"
            page.screenshot(path=str(shot), full_page=True)
            msg = f"登录检查阶段触发{plat_name}安全验证，系统禁止绕过，请本人完成验证"
            emit_event(args.json_events, "error", code="needs_manual_verification", message=msg)
            emit_receipt(
                args.json_events,
                receipt_state="awaiting_confirmation",
                kind="needs_manual_verification",
                stage_reached="checking_login",
                stopped_at_step="安全验证拦截",
                unfinished_steps=["本人点击「重新授权」完成官方验证", "验证通过后对该账号单项重试"],
                official_resume_url=urls["official_upload"],
                resume_hint=f"请在隔离会话窗口完成{plat_name}官方安全验证后重试，严禁绕过验证。",
                screenshot=str(shot),
                summary=msg,
            )
            ctx.close()
            return 9
        if not logged_in:
            msg = (
                f"{plat_name}登录态检测超时（官方页尚未完成加载），请稍后重试或点击「重新授权」"
                if login_reason == "timeout"
                else f"{plat_name}隔离会话未登录或已过期，请点击「重新授权」本人扫码登录"
            )
            emit_event(args.json_events, "error", code="login_expired", message=msg)
            emit_receipt(
                args.json_events,
                receipt_state="failed",
                kind="login_expired",
                stage_reached="checking_login",
                stopped_at_step="登录态失效",
                unfinished_steps=[f"为该{plat_name}账号重新扫码授权", "授权成功后点击单项重试"],
                official_resume_url=urls["official_upload"],
                resume_hint=f"点击该账号「重新授权」打开独立官方窗口完成{plat_name}扫码登录，再点击「重试」。",
                summary=msg,
            )
            ctx.close()
            return 3

        emit_event(
            args.json_events,
            "stage",
            stage="verifying_identity",
            progress=30,
            detectedIdentity=detected_identity,
            message=f"已登录{plat_name}（检测身份：{detected_identity or '登录身份待确认'}）",
        )
        if args.expected_identity and not identity_matches(args.expected_identity, detected_identity):
            if login_reason == "identity_unknown":
                msg = f"暂未识别到{plat_name}当前登录昵称（期望「{args.expected_identity}」），请点击「检测登录」重试或「重新授权」确认账号"
            else:
                msg = f"防切错号拦截：期望{plat_name}账号「{args.expected_identity}」，实际登录为「{detected_identity or '未识别'}」"
            emit_event(
                args.json_events,
                "error",
                code="identity_mismatch",
                detectedIdentity=detected_identity,
                expectedIdentity=args.expected_identity,
                message=msg,
            )
            emit_receipt(
                args.json_events,
                receipt_state="failed",
                kind="identity_mismatch",
                stage_reached="verifying_identity",
                stopped_at_step="账号身份核验",
                unfinished_steps=[f"点击「重新授权」并切换回正确的「{args.expected_identity}」账号", "确认身份匹配后重试"],
                official_resume_url=urls["official_upload"],
                resume_hint="当前隔离会话登录了其他账号，已立即中止上传与提交，防止发错号。",
                detected_identity=detected_identity,
                summary=msg,
            )
            ctx.close()
            return 7

        emit_event(args.json_events, "stage", stage="opening_page", progress=38, message=f"正在进入{plat_name}官方视频发布页…")
        page.goto(urls["upload"], wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(1800)

        verify_upload = detect_verification_gate(page, platform)
        if verify_upload:
            shot = out_dir / f"{platform}-upload-verify.png"
            page.screenshot(path=str(shot), full_page=True)
            msg = f"进入{plat_name}发布页时触发安全验证（{verify_upload}），已停止自动化"
            emit_event(args.json_events, "error", code="needs_manual_verification", message=msg)
            emit_receipt(
                args.json_events,
                receipt_state="awaiting_confirmation",
                kind="needs_manual_verification",
                stage_reached="opening_page",
                stopped_at_step="进入官方发布页安全验证",
                unfinished_steps=["本人完成官方验证", "确认发布页可访问后重试"],
                official_resume_url=urls["official_upload"],
                resume_hint=f"请到{plat_name}官方发布页完成验证后重试。",
                screenshot=str(shot),
                detected_identity=detected_identity,
                summary=msg,
            )
            ctx.close()
            return 9

        qual_block = detect_qualification_block(page, platform)
        if qual_block:
            shot = out_dir / f"{platform}-qualification.png"
            page.screenshot(path=str(shot), full_page=True)
            msg = f"{plat_name}账号资质或发布权限缺失（{qual_block}），无法继续自动上传"
            emit_event(args.json_events, "error", code="qualification_missing", message=msg)
            emit_receipt(
                args.json_events,
                receipt_state="awaiting_confirmation",
                kind="qualification_missing",
                stage_reached="opening_page",
                stopped_at_step="账号资质与权限核验",
                unfinished_steps=[f"在{plat_name}官方后台补齐实名认证/发布权限", "完成后返回工作台重试"],
                official_resume_url=urls["official_upload"],
                resume_hint=f"请先在{plat_name}官方页面处理「{qual_block}」，补齐资质后再重试。",
                screenshot=str(shot),
                detected_identity=detected_identity,
                summary=msg,
            )
            ctx.close()
            return 11

        # 小红书：确保切换到「上传视频」Tab
        if platform == "xiaohongshu":
            _click_first_visible(
                page,
                [
                    "[data-tab='video']",
                    "div:has-text('上传视频')",
                    "span:has-text('上传视频')",
                    "button:has-text('上传视频')",
                ],
                timeout_ms=2500,
            )
            page.wait_for_timeout(600)

        if platform == "channels":
            scope = _wait_channels_form_ready(page, timeout_ms=45000)
        else:
            scope = wait_for_work_scope(page, timeout_ms=35000)
        if scope is None:
            shot = out_dir / f"{platform}-upload-page-timeout.png"
            page.screenshot(path=str(shot), full_page=True)
            msg = f"{plat_name}官方发布页未渲染视频上传控件（请检查网络或页面改版）"
            emit_event(args.json_events, "error", code="upload_page_timeout", message=msg)
            emit_receipt(
                args.json_events,
                receipt_state="failed",
                kind="upload_page_timeout",
                stage_reached="opening_page",
                stopped_at_step="等待上传控件就绪",
                unfinished_steps=[f"可手动打开 {urls['official_upload']} 续办上传与发布"],
                official_resume_url=urls["official_upload"],
                resume_hint="未检测到官方视频上传入口，已停止自动化，未触发任何提交。",
                screenshot=str(shot),
                detected_identity=detected_identity,
                summary=msg,
            )
            ctx.close()
            return 6

        emit_event(args.json_events, "stage", stage="uploading", progress=48, message=f"正在向{plat_name}上传成片 {video.name} ({size_mb:.1f}MB)…")
        if platform == "channels":
            started, upload_how = _start_channels_upload(page, scope, video)
            if not started:
                shot = out_dir / f"{platform}-upload-control-missing.png"
                page.screenshot(path=str(shot), full_page=True)
                msg = f"{plat_name}发布页未命中视频上传控件（{upload_how}），尚未触发提交，可手动上传或稍后重试"
                emit_event(args.json_events, "error", code="upload_page_timeout", message=msg)
                emit_receipt(
                    args.json_events,
                    receipt_state="failed",
                    kind="upload_page_timeout",
                    stage_reached="uploading",
                    stopped_at_step="定位视频上传控件",
                    unfinished_steps=[f"可手动打开 {urls['official_upload']} 上传视频，或稍后单项重试"],
                    official_resume_url=urls["official_upload"],
                    resume_hint="未命中微信视频号上传控件，已停止自动化，未触发任何提交。",
                    screenshot=str(shot),
                    detected_identity=detected_identity,
                    summary=msg,
                )
                ctx.close()
                return 6
            log(f"[channels] 上传已启动（{upload_how}）")
        else:
            video_input = scope.locator("input[type='file'][accept*='video'], input[type='file'][data-role='video-input']").first
            if not video_input.count():
                video_input = scope.locator("input[type='file']").first
            video_input.set_input_files(str(video))

        editor_selectors_map = {
            "channels": [
                "input.post-title__input",
                "input[placeholder*='短标题']",
                ".input-editor[contenteditable='true']",
                "[contenteditable='true'][data-placeholder*='描述']",
                "[contenteditable='true'][data-placeholder*='添加描述']",
                "div[contenteditable='true']",
                "textarea[placeholder*='描述']",
                "textarea[placeholder*='添加描述']",
            ],
            "kuaishou": [
                "div[contenteditable='true']",
                "textarea[placeholder*='作品描述']",
                "textarea[placeholder*='描述']",
                "input[placeholder*='标题']",
            ],
            "xiaohongshu": [
                "input[placeholder*='填写标题']",
                "input[placeholder*='标题']",
                "div.ql-editor[contenteditable='true']",
                "div[contenteditable='true']",
            ],
        }
        ready, detail = _wait_upload_ready(page, scope, platform, editor_selectors_map[platform], out_dir, timeout_sec=30 if args.base_url else (900 if platform == "channels" else 720))
        if not ready:
            shot = out_dir / f"{platform}-upload-interrupted.png"
            page.screenshot(path=str(shot), full_page=True)
            if detail.startswith("VERIFY:"):
                reason = detail.split(":", 1)[1]
                msg = f"{plat_name}上传过程中触发安全验证（{reason}），已中止"
                emit_event(args.json_events, "error", code="needs_manual_verification", message=msg)
                emit_receipt(
                    args.json_events,
                    receipt_state="awaiting_confirmation",
                    kind="needs_manual_verification",
                    stage_reached="uploading",
                    stopped_at_step="上传阶段触发安全验证",
                    unfinished_steps=["完成官方验证", "重新上传并提交"],
                    official_resume_url=urls["official_upload"],
                    resume_hint=f"请到{plat_name}官方发布页完成验证后重试。",
                    screenshot=str(shot),
                    detected_identity=detected_identity,
                    summary=msg,
                )
                ctx.close()
                return 9

            err_reason = detail.split(":", 1)[1] if ":" in detail else detail
            msg = f"{plat_name}成片上传中断或失败（{err_reason}），尚未触发提交，可直接单项重试"
            emit_event(args.json_events, "error", code="upload_failed", message=msg)
            emit_receipt(
                args.json_events,
                receipt_state="failed",
                kind="upload_failed",
                stage_reached="uploading",
                stopped_at_step="视频上传与转码",
                unfinished_steps=["检查网络后点击单项重试，或从官方发布页续传"],
                official_resume_url=urls["official_upload"],
                resume_hint="上传阶段已明确失败，未触发发布提交，可安全重试。",
                screenshot=str(shot),
                detected_identity=detected_identity,
                summary=msg,
            )
            ctx.close()
            return 4

        emit_event(args.json_events, "stage", stage="filling_form", progress=72, message=f"正在填写{plat_name}标题、正文、话题与声明…")
        topic_list = [t.strip().lstrip("#") for t in str(args.topics or "").split(",") if t.strip()]
        topic_suffix = (" " + " ".join(f"#{t}" for t in topic_list[:6])) if topic_list else ""
        title_clean = str(args.title or "").strip()
        desc_clean = str(args.desc or "").strip()

        title_filled = False
        desc_filled = False
        if platform == "channels":
            # 视频号专用发布内容：短标题（6~16 字，取《别名》或短标题）+ 视频描述（钩子/声明/短剧类型标签，已含标签时不重复追加）
            short_title = re.sub(r"[^\u4e00-\u9fa5A-Za-z0-9《》“”‘’：:，,。！？!?\- ]", "", title_clean)[:16]
            title_filled = _fill_first(
                scope,
                ["input.post-title__input", "input[placeholder*='短标题']", "input[placeholder*='标题']"],
                short_title,
            )
            missing_topics = [t for t in topic_list if f"#{t}" not in (desc_clean or "")]
            desc_suffix = (" " + " ".join(f"#{t}" for t in missing_topics[:6])) if missing_topics else ""
            full_desc = ((desc_clean or title_clean) + desc_suffix).strip()[:1000]
            desc_filled = _fill_first(
                scope,
                [
                    "[contenteditable='true'][data-placeholder*='描述']",
                    "[contenteditable='true'][data-placeholder*='添加描述']",
                    ".input-editor[contenteditable='true']",
                    "div[contenteditable='true']",
                    "textarea[placeholder*='添加描述']",
                    "textarea[placeholder*='描述']",
                ],
                full_desc,
            )
            cover_ok = _try_upload_cover(scope, args.cover, ["更换封面", "编辑封面", "选择封面", "编辑"])
        elif platform == "kuaishou":
            # 快手视频页主字段为作品描述（含标题与 #话题）
            combined_desc = (f"{title_clean} {desc_clean}".strip() if desc_clean and desc_clean != title_clean else title_clean) + topic_suffix
            desc_filled = _fill_first(
                scope,
                ["div[contenteditable='true']", "textarea[placeholder*='作品描述']", "textarea[placeholder*='描述']"],
                combined_desc.strip()[:500],
            )
            title_filled = _fill_first(scope, ["input[placeholder*='标题']"], title_clean[:40]) or desc_filled
            cover_ok = _try_upload_cover(scope, args.cover, ["封面设置", "选择封面", "上传封面"])
        else:  # xiaohongshu
            title_filled = _fill_first(
                scope,
                ["input[placeholder*='填写标题']", "input.d-text", "input[placeholder*='标题']"],
                title_clean[:20],
            )
            full_desc = ((desc_clean or title_clean) + topic_suffix).strip()[:1000]
            desc_filled = _fill_first(
                scope,
                ["div.ql-editor[contenteditable='true']", "#post-textarea", "div[contenteditable='true']", "textarea[placeholder*='正文']"],
                full_desc,
            )
            cover_ok = _try_upload_cover(scope, args.cover, ["修改封面", "设置封面", "上传封面"])

        ai_ok = _try_ai_declaration(scope)
        log(f"[{platform}] 填表完成: title={title_filled} desc={desc_filled} cover={cover_ok} ai={ai_ok}")

        shot_fill = out_dir / f"{platform}-{args.mode}.png"
        page.screenshot(path=str(shot_fill), full_page=True)
        (out_dir / f"{platform}-{args.mode}.txt").write_text(
            sanitize_log_text(" ".join(_safe_body_text(page, 1400).split())),
            encoding="utf-8",
        )

        # ── 模式 1：fill（上传+填表，停在发布前人工复核；与抖音一致保留窗口供本人核对点击）──
        if args.mode == "fill":
            try:
                page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                page.wait_for_timeout(400)
                btn_label = "发表" if platform == "channels" else "发布"
                pub_preview_btn = scope.get_by_role("button", name=btn_label).last
                if pub_preview_btn.count():
                    pub_preview_btn.scroll_into_view_if_needed(timeout=3000)
            except Exception:  # noqa: BLE001
                pass

            unfinished = ["核对标题、正文、话题与封面是否符合平台规范"]
            if not ai_ok:
                unfinished.append("检查并按需勾选官方页 AI/原创声明")
            unfinished.append(f"在已打开的{plat_name}官方发布页亲自点击「{'发表' if platform == 'channels' else '发布'}」或「存草稿」")
            emit_event(args.json_events, "stage", stage="ready_for_manual_submit", progress=95, message=f"{plat_name}已完成上传与填表，窗口已保留供本人核对并点击发布")
            emit_receipt(
                args.json_events,
                receipt_state="awaiting_confirmation",
                kind="filled_awaiting_submit",
                stage_reached="ready_for_manual_submit",
                stopped_at_step="提交前人工确认（fill 模式，窗口已保留）",
                unfinished_steps=unfinished,
                official_resume_url=urls["official_upload"],
                resume_hint=f"已在{plat_name}隔离浏览器窗口完成上传与填表（未自动点提交）；请直接在窗口复核后点击发布，或改用 publish 模式自动点击发布。",
                published_url=page.url or "",
                screenshot=str(shot_fill),
                ai_declared=ai_ok,
                cover_uploaded=cover_ok,
                detected_identity=detected_identity,
                summary=f"{plat_name}已完成上传与填表（fill 模式，窗口已保留待本人点击发布）",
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

        # ── 模式 2：draft（保存草稿 / 暂存离开）──
        if args.mode == "draft":
            emit_event(args.json_events, "stage", stage="submitting", progress=88, message=f"正在为{plat_name}点击保存草稿…")
            draft_selectors = {
                "channels": ["button:has-text('保存草稿')", "button:has-text('存草稿')"],
                "kuaishou": ["button:has-text('存草稿')", "button:has-text('保存草稿')"],
                "xiaohongshu": ["button:has-text('暂存离开')", "button:has-text('保存草稿')", "button:has-text('存草稿')"],
            }[platform]
            if not _click_first_visible(scope, draft_selectors, timeout_ms=5000):
                msg = f"{plat_name}官方页未找到草稿保存按钮，请从官方发布页手动暂存"
                emit_event(args.json_events, "error", code="publish_button_missing", message=msg)
                emit_receipt(
                    args.json_events,
                    receipt_state="awaiting_confirmation",
                    kind="filled_awaiting_submit",
                    stage_reached="filling_form",
                    stopped_at_step="定位草稿保存按钮",
                    unfinished_steps=[f"在 {urls['official_upload']} 手动点击保存草稿或发布"],
                    official_resume_url=urls["official_upload"],
                    resume_hint="当前页面未识别到草稿按钮，已停止且未发布。",
                    screenshot=str(shot_fill),
                    ai_declared=ai_ok,
                    cover_uploaded=cover_ok,
                    detected_identity=detected_identity,
                    summary=msg,
                )
                ctx.close()
                return 5

            page.wait_for_timeout(1800)
            after_shot = out_dir / f"{platform}-after-draft.png"
            page.screenshot(path=str(after_shot), full_page=True)
            after_text = _safe_body_text(page, 1800)
            after_url = page.url or ""
            post_id = _extract_post_id(page, after_url)
            draft_ok = any(k in after_text for k in ("草稿保存成功", "已保存草稿", "已存入草稿", "暂存成功", "保存成功")) or ("draft" in after_url.lower())
            if draft_ok:
                emit_receipt(
                    args.json_events,
                    receipt_state="draft",
                    kind="draft",
                    stage_reached="done",
                    stopped_at_step="草稿已保存（未公开发布）",
                    unfinished_steps=[f"如需公开发布，请前往 {urls['official_manage']} 检查草稿并发布"],
                    official_resume_url=urls["official_manage"],
                    resume_hint=f"作品已存入{plat_name}官方草稿箱，尚未公开发布。",
                    published_url=after_url,
                    post_id=post_id,
                    screenshot=str(after_shot),
                    ai_declared=ai_ok,
                    cover_uploaded=cover_ok,
                    detected_identity=detected_identity,
                    summary=f"{plat_name}草稿保存成功（未公开发布）",
                )
                ctx.close()
                return 0

            emit_receipt(
                args.json_events,
                receipt_state="unknown",
                kind="submitted_unverified",
                stage_reached="verifying_receipt",
                stopped_at_step="核验草稿保存回执",
                unfinished_steps=[f"请打开 {urls['official_manage']} 确认草稿是否已保存"],
                official_resume_url=urls["official_manage"],
                resume_hint="已点击保存草稿但未检测到明确成功提示，请先到草稿箱查重。",
                published_url=after_url,
                screenshot=str(after_shot),
                ai_declared=ai_ok,
                cover_uploaded=cover_ok,
                needs_duplicate_check=True,
                detected_identity=detected_identity,
                summary=f"{plat_name}已点击保存草稿，但未拿到可靠回执，请先查重",
            )
            ctx.close()
            return 10

        # ── 模式 3：publish（正式提交并核验回执）──
        publish_selectors = {
            "channels": [
                "button[data-role='publish-btn']",
                "div.app-form__footer button:has-text('发表')",
                "button.weui-btn_primary:has-text('发表')",
                "button:has-text('发表')",
            ],
            "kuaishou": [
                "button[data-role='publish-btn']",
                "button.publish-btn",
                "button:has-text('发布')",
            ],
            "xiaohongshu": [
                "button[data-role='publish-btn']",
                "button.submit:has-text('发布')",
                "button:has-text('发布')",
            ],
        }[platform]

        pub_btn = None
        for sel in publish_selectors:
            try:
                cand = scope.locator(sel).last
                if cand.count() and cand.is_visible():
                    pub_btn = cand
                    break
            except Exception:  # noqa: BLE001
                continue

        if pub_btn is None:
            msg = f"{plat_name}官方发布页未找到提交按钮，请从官方页手动续办"
            emit_event(args.json_events, "error", code="publish_button_missing", message=msg)
            emit_receipt(
                args.json_events,
                receipt_state="awaiting_confirmation",
                kind="publish_button_missing",
                stage_reached="filling_form",
                stopped_at_step="定位官方提交按钮",
                unfinished_steps=[f"在 {urls['official_upload']} 核对表单并手动点击发布"],
                official_resume_url=urls["official_upload"],
                resume_hint="未找到官方提交按钮，已停止且未触发提交。",
                screenshot=str(shot_fill),
                ai_declared=ai_ok,
                cover_uploaded=cover_ok,
                detected_identity=detected_identity,
                summary=msg,
            )
            ctx.close()
            return 5

        if pub_btn.is_disabled() and not args.base_url and (title_filled or desc_filled):
            emit_event(args.json_events, "stage", stage="filling_form", progress=84, message=f"正在等待{plat_name}完成视频转码并启用发布按钮…")
            btn_deadline = time.time() + 180
            while time.time() < btn_deadline:
                page.wait_for_timeout(1500)
                try:
                    if not pub_btn.is_disabled():
                        break
                except Exception:  # noqa: BLE001
                    break

        if pub_btn.is_disabled():
            msg = f"{plat_name}发布按钮当前处于禁用状态（可能缺少必填项、转码未完或需人工确认）"
            emit_event(args.json_events, "error", code="qualification_missing", message=msg)
            emit_receipt(
                args.json_events,
                receipt_state="awaiting_confirmation",
                kind="qualification_missing",
                stage_reached="filling_form",
                stopped_at_step="发布按钮可用性校验",
                unfinished_steps=[f"打开 {urls['official_upload']} 补齐必填项或资质提示后再提交"],
                official_resume_url=urls["official_upload"],
                resume_hint="发布按钮不可点击，已停止自动化，未触发提交。",
                screenshot=str(shot_fill),
                ai_declared=ai_ok,
                cover_uploaded=cover_ok,
                detected_identity=detected_identity,
                summary=msg,
            )
            ctx.close()
            return 11

        emit_event(args.json_events, "stage", stage="submitting", progress=90, message=f"预检已通过，正在点击{plat_name}官方提交按钮…")
        pub_btn.click(timeout=15000)
        page.wait_for_timeout(700 if args.base_url else 1800)
        if platform == "channels":
            # 视频号点击「发表」后可能弹出普通二次确认框（不含验证码），仅点击确认按钮
            for csel in ("[role='dialog'] button:has-text('发表')", "[role='dialog'] button:has-text('确认')", "button:has-text('确认发表')", ".weui-dialog__btn_primary"):
                try:
                    cbtn = page.locator(csel).last
                    if cbtn.count() and cbtn.is_visible() and not cbtn.is_disabled():
                        cbtn.click(timeout=4000)
                        page.wait_for_timeout(600)
                        break
                except Exception:  # noqa: BLE001
                    continue
        page.wait_for_timeout(1500 if args.base_url else 8000)

        # 二次确认弹窗（如快手/视频号部分发布确认框，仅处理普通确认，不碰验证码）
        verify_wait_sec = args.verify_wait_sec if args.verify_wait_sec >= 0 else (0 if args.headless else 300)
        verify_after = detect_verification_gate(page, platform)
        if verify_after and verify_wait_sec > 0:
            cleared, _ = _wait_verification_clear(
                page, platform, verify_after, max_wait_sec=verify_wait_sec, json_events=args.json_events, base_url=args.base_url
            )
            if cleared:
                page.wait_for_timeout(800 if args.base_url else 3500)
                verify_after = detect_verification_gate(page, platform)
        after_shot = out_dir / f"{platform}-after-publish.png"
        page.screenshot(path=str(after_shot), full_page=True)
        after_url = page.url or ""

        if verify_after:
            msg = f"点击{plat_name}提交后触发安全验证（{verify_after}），禁止绕过，请本人完成验证并到作品管理查重"
            emit_receipt(
                args.json_events,
                receipt_state="awaiting_confirmation",
                kind="needs_manual_verification",
                stage_reached="submitting",
                stopped_at_step="提交后平台安全验证",
                unfinished_steps=[
                    f"本人完成{plat_name}安全验证",
                    f"到官方作品管理页 {urls['official_manage']} 核实是否已发布，再决定是否重试",
                ],
                official_resume_url=urls["official_manage"],
                resume_hint="提交后出现安全验证，系统已停止；请本人处理并查重，防止重复发片。",
                published_url=after_url,
                screenshot=str(after_shot),
                ai_declared=ai_ok,
                cover_uploaded=cover_ok,
                needs_duplicate_check=True,
                detected_identity=detected_identity,
                summary=msg,
            )
            ctx.close()
            return 9

        emit_event(args.json_events, "stage", stage="verifying_receipt", progress=96, message=f"正在核验{plat_name}官方提交回执…")
        manage_markers = {
            "channels": "/post/list",
            "kuaishou": "/article/manage",
            "xiaohongshu": "/creator/post",
        }
        r_state, r_kind, r_summary = _classify_post_submit(page, platform, manage_markers[platform])
        post_id = _extract_post_id(page, after_url)

        if r_state == "failed":
            emit_event(args.json_events, "error", code=r_kind, message=r_summary)
            emit_receipt(args.json_events, receipt_state=r_state, kind=r_kind,
                         stage_reached="submitting", stopped_at_step=r_summary,
                         unfinished_steps=["查看官方反馈后修改作品"], official_resume_url=urls["official_manage"],
                         resume_hint=r_summary, screenshot=str(after_shot), detected_identity=detected_identity,
                         summary=r_summary)
            ctx.close()
            return 4
        if r_state in ("published", "under_review", "submitted"):
            rec_info: dict[str, Any] = {}
            if r_state == "published" and read_publish_record_on_page is not None:
                try:
                    emit_event(
                        args.json_events,
                        "stage",
                        stage="verifying_receipt",
                        progress=98,
                        message=f"正在从{plat_name}官方作品页只读获取实际发文日期与真实分享链接…",
                    )
                    rec_info = read_publish_record_on_page(
                        page,
                        platform,
                        manage_url=urls["manage"],
                        official_manage_url=urls["official_manage"],
                        expected_identity=args.expected_identity or detected_identity,
                        detected_identity=detected_identity,
                        post_id=post_id,
                        title=title_clean,
                        post_url=after_url,
                        allow_loopback=bool(args.base_url),
                    )
                    if rec_info.get("postId") and not post_id:
                        post_id = str(rec_info["postId"])
                except Exception as exc:  # noqa: BLE001
                    rec_info = {
                        "shareUrlReason": f"发布后读取分享链接异常（不影响发文成功）：{str(exc)[:100]}",
                        "dateReason": f"发布后读取发文日期异常：{str(exc)[:100]}",
                    }
            emit_receipt(
                args.json_events,
                receipt_state=r_state,
                kind=r_kind,
                stage_reached="receipt_confirmed" if r_state != "submitted" else "submitting",
                stopped_at_step="" if r_state == "published" else f"等待平台审核/公开（{RECEIPT_STATE_LABELS[r_state]}）",
                unfinished_steps=[] if r_state == "published" else [f"可在 {urls['official_manage']} 查看审核进度"],
                official_resume_url=urls["official_manage"],
                resume_hint="" if r_state == "published" else f"已收到{plat_name}「{RECEIPT_STATE_LABELS[r_state]}」回执，请勿重复提交。",
                published_url=after_url,
                post_id=post_id,
                screenshot=str(after_shot),
                ai_declared=ai_ok,
                cover_uploaded=cover_ok,
                needs_duplicate_check=(r_state == "submitted"),
                detected_identity=detected_identity,
                published_at=str(rec_info.get("publishedAt") or ""),
                published_date=str(rec_info.get("publishedDate") or ""),
                published_time_text=str(rec_info.get("publishedTimeText") or ""),
                date_source=str(rec_info.get("dateSource") or ""),
                date_reason=str(rec_info.get("dateReason") or ""),
                share_url=str(rec_info.get("shareUrl") or ""),
                share_url_source=str(rec_info.get("shareUrlSource") or ""),
                share_url_reason=str(rec_info.get("shareUrlReason") or ""),
                rejected_candidate_url=str(rec_info.get("rejectedCandidateUrl") or ""),
                summary=f"{plat_name}：{r_summary}",
            )
            ctx.close()
            return 0

        # 未知状态（无可靠回执）：必须先查重才允许重试
        emit_receipt(
            args.json_events,
            receipt_state="unknown",
            kind="submitted_unverified",
            stage_reached="submitting",
            stopped_at_step="核验提交回执失败（状态未知）",
            unfinished_steps=[
                f"先点击「查重」或前往 {urls['official_manage']} 核实作品是否已入库",
                "确认未重复后再勾选查重确认并重试",
            ],
            official_resume_url=urls["official_manage"],
            resume_hint=f"已触发提交但未拿到{plat_name}明确成功/审核回执，为防重复发布，必须先查重再决定是否重试。",
            published_url=after_url,
            post_id=post_id,
            screenshot=str(after_shot),
            ai_declared=ai_ok,
            cover_uploaded=cover_ok,
            needs_duplicate_check=True,
            detected_identity=detected_identity,
            summary=f"{plat_name}：{r_summary}",
        )
        ctx.close()
        return 10


def run_fetch_record(args, profile_dir: Path, urls: dict[str, str], base_url: str) -> int:
    """只读补查目标作品的真实发文日期（北京时间）与观众分享链接：严禁触发发布、评论或置顶。"""
    plat_name = PLATFORM_SPECS[args.platform]["name"]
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
        observed_items = attach_work_list_observer(page, args.platform, allow_loopback=bool(base_url)) if attach_work_list_observer else None
        start_url = urls["home"] if (args.expected_identity and not base_url) else urls["manage"]
        page.goto(start_url, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(900 if base_url else 2500)

        verify_reason = detect_verification_gate(page, args.platform)
        if verify_reason:
            emit_event(
                args.json_events,
                "publish_record",
                checked=False,
                found=False,
                needsVerification=True,
                manageUrl=urls["official_manage"],
                message=f"补查记录时触发{plat_name}安全验证（{verify_reason}），禁止绕过，请本人处理后再试",
            )
            ctx.close()
            return 9

        ok, nick, login_reason = wait_for_login_identity(
            page, args.platform, args.expected_identity,
            timeout_ms=9000 if base_url else 12000,
        )
        if ok and args.expected_identity and not identity_matches(args.expected_identity, nick) and urls["home"].rstrip("/") not in (page.url or ""):
            page.goto(urls["home"], wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(900 if base_url else 1200)
            ok, nick, login_reason = wait_for_login_identity(
                page, args.platform, args.expected_identity,
                timeout_ms=9000 if base_url else 12000,
            )
        if login_reason == "verification":
            emit_event(
                args.json_events,
                "publish_record",
                checked=False,
                found=False,
                needsVerification=True,
                manageUrl=urls["official_manage"],
                message=f"补查记录时触发{plat_name}安全验证，禁止绕过，请本人处理后再试",
            )
            ctx.close()
            return 9
        if not ok:
            msg = (
                f"{plat_name}登录态检测超时（官方页尚未完成加载），请稍后重试补查发文记录"
                if login_reason == "timeout"
                else f"{plat_name}隔离会话未登录或已过期，请重新授权后再补查发文记录"
            )
            emit_event(
                args.json_events,
                "publish_record",
                checked=False,
                found=False,
                manageUrl=urls["official_manage"],
                message=msg,
            )
            ctx.close()
            return 3

        if args.expected_identity and not identity_matches(args.expected_identity, nick):
            if login_reason == "identity_unknown":
                msg = f"暂未识别到{plat_name}当前登录昵称（期望「{args.expected_identity}」），请稍后重试补查或重新授权确认账号"
            else:
                msg = f"防错号拦截：当前登录身份「{nick or '未识别'}」与期望「{args.expected_identity}」不符，已中止读取分享链接"
            emit_event(
                args.json_events,
                "publish_record",
                checked=False,
                found=False,
                identityMismatch=True,
                detectedIdentity=nick,
                manageUrl=urls["official_manage"],
                message=msg,
            )
            ctx.close()
            return 7

        rec = read_publish_record_on_page(
            page,
            args.platform,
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


def run_comment_policy_gate(args, urls: dict[str, str]) -> int:
    """视频号/快手/小红书纵深防御：禁止自动站外导流评论与自动置顶，明确返回规则原因或手动引导。"""
    spec = PLATFORM_SPECS[args.platform]
    plat_name = spec["name"]
    comment_text = str(args.comment_text or "").strip()
    hits = check_disallowed_copy(comment_text, "", "")
    if hits:
        msg = f"{plat_name}官方规则禁止评论区站外导流（命中：{'；'.join(hits)}），已中止评论与置顶"
        emit_event(
            args.json_events,
            "comment_pin",
            mode="blocked_by_rule",
            commented=False,
            pinned=False,
            verifiedByReadback=False,
            manualGuideUrl=urls["official_manage"],
            summary=msg,
        )
        return 14
    msg = (
        f"{plat_name}按 DUAN-14/20 核验不支持第三方自动评论与自动置顶"
        + ("（小红书置顶仅手机 App 端支持）" if args.platform == "xiaohongshu" else "")
        + f"，请前往对应作品页由本人手动操作：{args.post_url or urls['official_manage']}"
    )
    emit_event(
        args.json_events,
        "comment_pin",
        mode="manual_only",
        commented=False,
        pinned=False,
        verifiedByReadback=False,
        manualGuideUrl=args.post_url or urls["official_manage"],
        summary=msg,
    )
    return 14


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--platform", choices=tuple(PLATFORM_SPECS.keys()), required=True)
    ap.add_argument("--action", choices=("publish", "auth-check", "login", "duplicate-check", "fetch-record", "comment-and-pin", "pin-only", "query-comment"), default="publish")
    ap.add_argument("--file", default="")
    ap.add_argument("--title", default="")
    ap.add_argument("--desc", default="")
    ap.add_argument("--topics", default="")
    ap.add_argument("--cover", default="")
    ap.add_argument("--promotion-type", choices=("none", "alias", "starmap"), default="none")
    ap.add_argument("--task", default="")
    ap.add_argument("--mode", choices=("fill", "draft", "publish"), default="fill")
    ap.add_argument("--profile-dir", required=True, help="账号专属隔离浏览器目录（绝不跨号复用）")
    ap.add_argument("--out-dir", default="", help="截图与运行产物目录")
    ap.add_argument("--account-id", default="")
    ap.add_argument("--expected-identity", default="")
    ap.add_argument("--post-id", default="")
    ap.add_argument("--post-url", default="")
    ap.add_argument("--comment-text", default="")
    ap.add_argument("--comment-id", default="")
    ap.add_argument("--pin", action="store_true")
    ap.add_argument("--headless", action="store_true")
    ap.add_argument("--json-events", action="store_true")
    ap.add_argument("--verify-wait-sec", type=int, default=-1)
    ap.add_argument("--base-url", default="", help="仅限本地 127.0.0.1/localhost 沙箱模拟测试覆盖官方页地址")
    args = ap.parse_args()

    try:
        base_url = validate_base_url(args.base_url)
    except ValueError as exc:
        emit_event(args.json_events, "error", code="invalid_base_url", message=str(exc))
        return 2

    profile_dir = Path(args.profile_dir).resolve()
    out_dir = Path(args.out_dir).resolve() if args.out_dir else (profile_dir / "out")
    out_dir.mkdir(parents=True, exist_ok=True)
    urls = resolve_urls(args.platform, base_url)

    if args.action == "auth-check":
        return run_auth_check(args, profile_dir, urls)
    if args.action == "login":
        return run_login(args, profile_dir, urls)
    if args.action == "duplicate-check":
        return run_duplicate_check(args, profile_dir, urls)
    if args.action == "fetch-record":
        return run_fetch_record(args, profile_dir, urls, base_url)
    if args.action in ("comment-and-pin", "pin-only"):
        return run_comment_policy_gate(args, urls)
    if args.action == "query-comment":
        emit_event(args.json_events, "comment_query", checked=True, found=False, pinned=False, message="该平台不支持自动评论/置顶，请到作品页手动核查")
        return 0
    return run_publish(args, profile_dir, out_dir, urls)


if __name__ == "__main__":
    sys.exit(main())
