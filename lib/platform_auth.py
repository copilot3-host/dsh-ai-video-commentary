"""四平台隔离会话授权助手（微信视频号 / 快手 / 小红书 / 抖音通用登录检查与官方扫码窗口）。

职责边界：
- 仅在账号专属隔离 user_data_dir 中打开各平台官方创作者登录页，由本人亲自扫码或完成验证；
- 禁止绕过任何平台验证码、滑块或风控；
- 禁止读取或输出任何 Cookie、Token、LocalStorage 明文凭据到日志或标准输出；
- 本脚本不执行未接入平台的自动上传与提交（视频号/快手/小红书自动发布由 DUAN-15 补齐）。
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from playwright.sync_api import sync_playwright

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

EVENT_PREFIX = "@@PUBLISH_EVENT@@ "

PLATFORM_URLS = {
    "douyin": {
        "home": "https://creator.douyin.com/creator-micro/home",
        "login_markers": ("login", "passport"),
        "login_texts": ("扫码登录", "验证码登录"),
    },
    "channels": {
        "home": "https://channels.weixin.qq.com/platform",
        "login_markers": ("/login",),
        "login_texts": ("扫码登录", "微信扫码", "使用微信扫一扫"),
    },
    "kuaishou": {
        "home": "https://cp.kuaishou.com/profile",
        "login_markers": ("passport.kuaishou.com", "/login"),
        "login_texts": ("扫码登录", "密码登录", "验证码登录"),
    },
    "xiaohongshu": {
        "home": "https://creator.xiaohongshu.com/new/home",
        "login_markers": ("/login",),
        "login_texts": ("短信登录", "扫码登录", "登录创作服务平台"),
    },
}


def emit(event_type: str, **fields: Any) -> None:
    payload = {"type": event_type, "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), **fields}
    print(EVENT_PREFIX + json.dumps(payload, ensure_ascii=False), flush=True)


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


def detect_state(page, platform: str) -> tuple[bool, str]:
    spec = PLATFORM_URLS[platform]
    url = (page.url or "").lower()
    if any(m in url for m in spec["login_markers"]):
        return False, ""
    try:
        body = page.inner_text("body")[:1200]
    except Exception:  # noqa: BLE001
        body = ""
    if any(t in body for t in spec["login_texts"]):
        return False, ""
    # 尝试提取公开展示昵称（绝不读取 cookie/token）
    nick = ""
    try:
        nick = page.evaluate("""() => {
            const sels = ['[class*="nickname"]', '[class*="user-name"]', '[class*="userName"]', '[class*="account-name"]', '.finder-nickname'];
            for (const s of sels) {
                const el = document.querySelector(s);
                const t = el ? (el.textContent || '').trim().replace(/\\s+/g, ' ') : '';
                if (t && t.length <= 40) return t;
            }
            return '';
        }""") or ""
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


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--platform", choices=tuple(PLATFORM_URLS.keys()), required=True)
    ap.add_argument("--action", choices=("auth-check", "login"), required=True)
    ap.add_argument("--profile-dir", required=True)
    ap.add_argument("--expected-identity", default="")
    ap.add_argument("--headless", action="store_true")
    args = ap.parse_args()

    profile_dir = Path(args.profile_dir).resolve()
    profile_dir.mkdir(parents=True, exist_ok=True)
    spec = PLATFORM_URLS[args.platform]
    kill_stale_profile(profile_dir)

    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            user_data_dir=str(profile_dir),
            channel="chrome",
            headless=(args.headless if args.action == "auth-check" else False),
            no_viewport=True,
            locale="zh-CN",
            timezone_id="Asia/Shanghai",
            args=["--disable-blink-features=AutomationControlled", "--start-maximized"],
        )
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto(spec["home"], wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(3000)

        if args.action == "auth-check":
            ok, nick = detect_state(page, args.platform)
            matched = identity_matches(args.expected_identity, nick) if ok else False
            emit(
                "auth",
                loggedIn=ok,
                detectedIdentity=nick,
                expectedIdentity=args.expected_identity,
                identityMatched=matched,
                message=(
                    f"登录有效（{nick or '已登录'}）"
                    if (ok and matched)
                    else (f"身份不匹配：期望「{args.expected_identity}」，实际「{nick or '未识别'}」" if ok else "未登录或登录已过期")
                ),
            )
            ctx.close()
            if not ok:
                return 3
            return 0 if matched else 7

        # login 模式：交由用户本人扫码
        deadline = time.time() + 300
        logged_in = False
        detected = ""
        while time.time() < deadline:
            try:
                if page.is_closed():
                    break
            except Exception:  # noqa: BLE001
                break
            ok, nick = detect_state(page, args.platform)
            if ok:
                logged_in = True
                detected = nick
                page.wait_for_timeout(1500)
                break
            page.wait_for_timeout(2000)

        matched = identity_matches(args.expected_identity, detected) if logged_in else False
        emit(
            "auth",
            loggedIn=logged_in,
            detectedIdentity=detected,
            expectedIdentity=args.expected_identity,
            identityMatched=matched,
            message=(
                f"重新授权成功（{detected or '已登录'}）"
                if (logged_in and matched)
                else (f"已登录但身份不匹配：期望「{args.expected_identity}」，实际「{detected or '未识别'}」" if logged_in else "登录未完成或窗口已关闭")
            ),
        )
        ctx.close()
        if not logged_in:
            return 3
        return 0 if matched else 7


if __name__ == "__main__":
    sys.exit(main())
