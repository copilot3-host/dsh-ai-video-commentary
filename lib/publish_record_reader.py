"""只读作品发文记录读取与核验工具（DUAN-21）。

职责：
1. 在已登录且身份核验通过的账号隔离会话内，只读访问官方作品管理页或作品详情页，
   读取目标作品的实际发文时间（按北京时间格式化）与观众可打开的真实分享链接。
2. 严禁打开上传页、严禁触发发布/草稿/评论/置顶/编辑/删除等任何写入动作。
3. 严禁把管理后台页、上传页、素材链接、推测拼接地址、沙箱占位地址或任务创建时间当真实结果。
4. 保留合法分享参数（如小红书 xsec_token / xsec_source）。
5. 严格按 postId 优先匹配，缺 postId 且存在多条同名作品时主动阻断防错配。
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import parse_qs, urlparse

BJT = timezone(timedelta(hours=8))

FORBIDDEN_ADMIN_HOSTS = {
    "creator.douyin.com",
    "cp.kuaishou.com",
    "creator.xiaohongshu.com",
    "studio.ixigua.com",
    "mp.weixin.qq.com",
    "kol.fanqieopen.com",
    "xingtu.cn",
    "www.xingtu.cn",
}

FORBIDDEN_PATH_RE = re.compile(
    r"(?:^|/)(?:creator-micro|creator|upload|post/create|post/list|article/publish|article/manage|"
    r"publish/publish|content/manage|content/upload|content/list|interactive/comment|"
    r"manage|draft|drafts|studio|admin|login|passport|api/ai-video)(?:/|$|\?)",
    re.I,
)
FORBIDDEN_MEDIA_EXT_RE = re.compile(
    r"\.(?:mp4|mov|mkv|avi|webm|flv|m3u8|ts|mp3|wav|aac|jpg|jpeg|png|webp|gif|bmp|srt|ass)(?:$|\?)",
    re.I,
)
SANDBOX_MARKER_RE = re.compile(r"(?:^|#|/|\b)sandbox(?:-|_|#|$)", re.I)

PLATFORM_NAMES = {
    "douyin": "抖音",
    "channels": "微信视频号",
    "kuaishou": "快手",
    "xiaohongshu": "小红书",
}


def extract_url_from_share_text(raw: str) -> str:
    text = str(raw or "").strip()
    if not text:
        return ""
    m = re.search(r"https?://[^\s\"'<>，。！？、；：）】》]+", text, re.I)
    if not m:
        return ""
    return re.sub(r"[),.;]+$", "", m.group(0))


def validate_share_url(platform: str, raw_input: str, *, allow_loopback: bool = False) -> dict[str, Any]:
    extracted = extract_url_from_share_text(raw_input)
    if not extracted:
        return {"valid": False, "url": "", "code": "missing", "reason": "尚未获取到作品分享链接"}
    if SANDBOX_MARKER_RE.search(extracted) or re.search(r"#found\b", extracted, re.I):
        return {"valid": False, "url": "", "code": "sandbox_placeholder", "reason": "沙箱占位地址不能作为真实分享链接"}

    try:
        parsed = urlparse(extracted)
    except Exception:  # noqa: BLE001
        return {"valid": False, "url": "", "code": "invalid_url", "reason": "链接格式非法"}

    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return {"valid": False, "url": "", "code": "invalid_protocol", "reason": "仅允许 http/https 观众分享链接"}

    host = parsed.hostname.lower()
    path = parsed.path or "/"

    if FORBIDDEN_MEDIA_EXT_RE.search(path):
        return {"valid": False, "url": "", "code": "media_asset_url", "reason": "素材或媒体直链不能作为观众分享链接"}
    if host in FORBIDDEN_ADMIN_HOSTS:
        return {
            "valid": False,
            "url": "",
            "code": "admin_backend_url",
            "reason": f"地址属于平台创作者后台（{host}），非观众可打开的作品分享链接",
        }
    if FORBIDDEN_PATH_RE.search(path):
        return {
            "valid": False,
            "url": "",
            "code": "admin_or_upload_path",
            "reason": "地址属于上传页、管理页或草稿页，非观众可打开的作品分享链接",
        }

    plat = str(platform or "").lower()
    if host in ("127.0.0.1", "localhost"):
        if not allow_loopback:
            return {"valid": False, "url": "", "code": "loopback_disallowed", "reason": "本地回环地址仅允许仿真测试"}
        ok_prefixes = (
            f"/share/{plat}/",
            f"/{plat}/share/",
            f"/{plat}/video/",
            f"/{plat}/explore/",
            f"/{plat}/short-video/",
            f"/{plat}/feed/",
        )
        if not any(path.startswith(pref) for pref in ok_prefixes):
            return {
                "valid": False,
                "url": "",
                "code": "mock_non_share_path",
                "reason": "本地模拟地址非观众分享页路径（疑似后台管理页），已拒绝",
            }
        return {"valid": True, "url": extracted, "code": "ok", "reason": ""}

    matched = False
    if plat == "douyin":
        if host == "v.douyin.com":
            matched = bool(re.match(r"^/[A-Za-z0-9_-]{4,}/?$", path))
        elif host in ("www.douyin.com", "douyin.com"):
            matched = bool(re.match(r"^/(?:video|note|share/video)/[A-Za-z0-9_-]{6,}/?$", path)) or (
                path in ("/", "/user/self", "/user/self/")
                and len(ids := parse_qs(parsed.query, keep_blank_values=True).get("modal_id", [])) == 1
                and bool(re.fullmatch(r"[0-9]{6,24}", ids[0]))
            )
        elif host in ("www.iesdouyin.com", "iesdouyin.com", "m.douyin.com"):
            matched = bool(re.match(r"^/share/(?:video|note)/[A-Za-z0-9_-]{6,}/?", path))
    elif plat == "channels":
        if host == "channels.weixin.qq.com":
            matched = (not path.startswith("/platform")) and bool(
                re.match(r"^/(?:web|mobile)/pages/feed/?$", path) or re.match(r"^/share/[A-Za-z0-9_-]{4,}", path)
            )
        elif host in ("weixin.qq.com", "w.weixin.qq.com"):
            matched = bool(re.match(r"^/sph/[A-Za-z0-9_-]{4,}/?$", path))
        elif host == "finder.video.qq.com":
            matched = bool(re.match(r"^/(?:share|feed|web)/", path))
    elif plat == "kuaishou":
        if host == "v.kuaishou.com":
            matched = bool(re.match(r"^/[A-Za-z0-9_-]{4,}/?$", path))
        elif host in ("www.kuaishou.com", "kuaishou.com"):
            matched = bool(re.match(r"^/(?:short-video|f)/[A-Za-z0-9_-]{4,}/?$", path))
        elif host in ("c.kuaishou.com", "m.chenzhongtech.com", "v.m.chenzhongtech.com"):
            matched = bool(re.match(r"^/fw/photo/[A-Za-z0-9_-]{4,}/?$", path))
    elif plat == "xiaohongshu":
        if host == "xhslink.com" or host.endswith(".xhslink.com"):
            matched = bool(re.match(r"^/[A-Za-z0-9/_-]{4,}$", path))
        elif host in ("www.xiaohongshu.com", "xiaohongshu.com"):
            matched = bool(
                re.match(r"^/(?:explore|discovery/item)/[A-Za-z0-9_-]{6,}/?$", path)
                or re.match(r"^/user/profile/[A-Za-z0-9_-]{4,}/[A-Za-z0-9_-]{6,}/?$", path)
            )

    if not matched:
        plat_name = PLATFORM_NAMES.get(plat, plat)
        return {
            "valid": False,
            "url": "",
            "code": "unrecognized_share_url",
            "reason": f"链接不符合{plat_name}观众分享页规范（{host}{path[:40]}），已拒绝误填",
        }
    return {"valid": True, "url": extracted, "code": "ok", "reason": ""}


def to_beijing_date_parts(raw_input: Any) -> dict[str, Any]:
    """把平台作品发布时间严格转为北京时间（UTC+8）。绝不用当前时间替代缺失值。"""
    if raw_input is None:
        return {"valid": False, "iso": "", "date": "", "dateTime": "", "raw": ""}
    raw = str(raw_input).strip()
    if not raw:
        return {"valid": False, "iso": "", "date": "", "dateTime": "", "raw": ""}

    dt: datetime | None = None
    has_time = True

    if re.fullmatch(r"\d{10}", raw):
        dt = datetime.fromtimestamp(int(raw), tz=BJT)
    elif re.fullmatch(r"\d{13}", raw):
        dt = datetime.fromtimestamp(int(raw) / 1000.0, tz=BJT)
    else:
        m_date = re.fullmatch(r"(\d{4})[-/.年](\d{1,2})[-/.月](\d{1,2})日?", raw)
        m_naive = re.fullmatch(
            r"(\d{4})[-/.年](\d{1,2})[-/.月](\d{1,2})日?[ T](\d{1,2}):(\d{2})(?::(\d{2}))?", raw
        )
        m_rel = re.fullmatch(r"(今天|昨天)\s*(\d{1,2}):(\d{2})", raw)
        if m_date:
            try:
                y, mo, d = int(m_date.group(1)), int(m_date.group(2)), int(m_date.group(3))
                dt = datetime(y, mo, d, 0, 0, 0, tzinfo=BJT)
                has_time = False
            except ValueError:
                dt = None
        elif m_naive:
            try:
                y, mo, d = int(m_naive.group(1)), int(m_naive.group(2)), int(m_naive.group(3))
                hh, mm, ss = int(m_naive.group(4)), int(m_naive.group(5)), int(m_naive.group(6) or 0)
                dt = datetime(y, mo, d, hh, mm, ss, tzinfo=BJT)
            except ValueError:
                dt = None
        elif m_rel:
            try:
                base = datetime.now(BJT)
                if m_rel.group(1) == "昨天":
                    base = base - timedelta(days=1)
                dt = base.replace(hour=int(m_rel.group(2)), minute=int(m_rel.group(3)), second=0, microsecond=0)
            except ValueError:
                dt = None
        elif re.search(r"(?:Z|[+-]\d{2}:?\d{2})$", raw, re.I):
            iso_norm = re.sub(r"Z$", "+00:00", raw, flags=re.I)
            iso_norm = re.sub(r"([+-]\d{2})(\d{2})$", r"\1:\2", iso_norm)
            try:
                dt = datetime.fromisoformat(iso_norm).astimezone(BJT)
            except ValueError:
                dt = None

    if dt is None or dt.year < 2015 or dt.year > 2100:
        return {"valid": False, "iso": "", "date": "", "dateTime": "", "raw": raw}

    date_str = dt.strftime("%Y-%m-%d")
    dt_str = dt.strftime("%Y-%m-%d %H:%M") if has_time else date_str
    iso_str = dt.strftime("%Y-%m-%dT%H:%M:%S+08:00")
    return {"valid": True, "iso": iso_str, "date": date_str, "dateTime": dt_str, "raw": raw}


def attach_work_list_observer(page, platform: str, *, allow_loopback: bool = False) -> list[dict[str, Any]]:
    """只读监听官方作品管理页自身加载的 JSON 响应，提取平台返回的真实作品标识、发布时间与官方分享链接（绝不拼接链接）。"""
    observed: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    def _normalize_item_status(obj: dict[str, Any]) -> str:
        raw_st = str(obj.get("postStatus") or obj.get("post_status") or obj.get("status_text") or obj.get("status_desc") or "").strip().lower()
        if raw_st in ("published", "under_review", "draft", "rejected"):
            return raw_st
        if any(k in raw_st for k in ("审核中", "审校", "处理中", "转码中", "review", "auditing")):
            return "under_review"
        if any(k in raw_st for k in ("草稿", "draft")):
            return "draft"
        if any(k in raw_st for k in ("未通过", "驳回", "下架", "rejected", "deleted")):
            return "rejected"
        if any(k in raw_st for k in ("已发布", "已公开", "正常", "published")):
            return "published"
        # Douyin work_list numeric status hints: is_reviewed / status.is_delete / private_status
        st_obj = obj.get("status")
        if isinstance(st_obj, dict):
            if st_obj.get("is_delete"):
                return "rejected"
            if st_obj.get("in_reviewing") is True or st_obj.get("is_reviewed") is False:
                return "under_review"
            if st_obj.get("is_reviewed") is True or st_obj.get("allow_share") is True:
                return "published"
        item_st = obj.get("item_status")
        if isinstance(item_st, int):
            if item_st in (1, 2):
                return "under_review"
            if item_st == 0:
                return "published"
        return "published"

    def _extract_work_obj(obj: dict[str, Any]) -> dict[str, Any] | None:
        if not isinstance(obj, dict):
            return None
        pid = str(
            obj.get("aweme_id")
            or obj.get("item_id_plain")
            or obj.get("item_id")
            or obj.get("note_id")
            or obj.get("photo_id")
            or obj.get("export_id")
            or obj.get("object_id")
            or obj.get("post_id")
            or obj.get("postId")
            or ""
        ).strip()
        title = str(
            obj.get("item_title")
            or obj.get("display_title")
            or obj.get("title")
            or obj.get("desc")
            or obj.get("caption")
            or ""
        ).strip()
        share_info = obj.get("share_info") if isinstance(obj.get("share_info"), dict) else {}
        share_raw = str(
            obj.get("share_url")
            or obj.get("shareUrl")
            or obj.get("share_link")
            or obj.get("short_url")
            or share_info.get("share_url")
            or share_info.get("share_weibo_desc")
            or ""
        ).strip()
        if not pid and not share_raw:
            return None
        if not title and not pid:
            return None
        pub_time = (
            obj.get("create_time")
            or obj.get("publish_time")
            or obj.get("published_at")
            or obj.get("publishedAt")
            or obj.get("time")
            or ""
        )
        v_url = validate_share_url(platform, share_raw, allow_loopback=allow_loopback) if share_raw else {"valid": False, "url": ""}
        return {
            "postId": pid,
            "title": title,
            "postStatus": _normalize_item_status(obj),
            "publishedAtRaw": str(pub_time).strip() if pub_time not in (None, "") else "",
            "shareUrl": v_url["url"] if v_url["valid"] else "",
            "shareUrlRaw": share_raw,
            "source": "manage_network_json",
        }

    def _walk(node: Any, depth: int = 0) -> None:
        if depth > 6:
            return
        if isinstance(node, list):
            for el in node[:80]:
                if isinstance(el, dict):
                    rec = _extract_work_obj(el)
                    if rec:
                        dedupe = rec["postId"] or f"{rec['title'][:24]}:{rec['shareUrl']}"
                        if dedupe and dedupe not in seen_ids:
                            seen_ids.add(dedupe)
                            observed.append(rec)
                    _walk(el, depth + 1)
        elif isinstance(node, dict):
            for k, v in node.items():
                if re.search(r"cookie|token|secret|password|auth", str(k), re.I):
                    continue
                if isinstance(v, (dict, list)):
                    _walk(v, depth + 1)

    def _on_response(resp) -> None:
        try:
            if resp.status != 200:
                return
            ct = (resp.headers.get("content-type") or "").lower()
            if "json" not in ct:
                return
            u = (resp.url or "").lower()
            if not any(
                kw in u
                for kw in (
                    "work",
                    "item",
                    "aweme",
                    "note",
                    "post",
                    "feed",
                    "photo",
                    "content",
                    "manage",
                    "list",
                    "media",
                )
            ):
                return
            data = resp.json()
            _walk(data, 0)
        except Exception:  # noqa: BLE001
            return

    try:
        page.on("response", _on_response)
    except Exception:  # noqa: BLE001
        pass
    return observed


def identity_matches(expected: str, detected: str) -> bool:
    exp = str(expected or "").strip().lower()
    if not exp:
        return True
    det = str(detected or "").strip().lower()
    if not det:
        return False
    return exp == det or exp in det or det in exp


def install_clipboard_capture(page) -> None:
    """在当前页面挂载只读剪贴板捕获钩子，避免无头浏览器读取系统剪贴板失败或污染用户剪贴板。"""
    try:
        page.evaluate(
            """() => {
                window.__AIV_COPIED_TEXT__ = '';
                try {
                    const origWrite = navigator.clipboard && navigator.clipboard.writeText
                        ? navigator.clipboard.writeText.bind(navigator.clipboard)
                        : null;
                    if (!navigator.clipboard) {
                        Object.defineProperty(navigator, 'clipboard', {
                            value: {
                                writeText: (t) => { window.__AIV_COPIED_TEXT__ = String(t || ''); return Promise.resolve(); }
                            },
                            configurable: true
                        });
                    } else if (!navigator.clipboard.__aivHooked) {
                        navigator.clipboard.writeText = (t) => {
                            window.__AIV_COPIED_TEXT__ = String(t || '');
                            if (origWrite) {
                                try { return origWrite(t).catch(() => undefined); } catch { /* ignore */ }
                            }
                            return Promise.resolve();
                        };
                        navigator.clipboard.__aivHooked = true;
                    }
                } catch { /* ignore */ }
                try {
                    if (!document.__aivCopyHooked) {
                        const origExec = document.execCommand ? document.execCommand.bind(document) : null;
                        document.execCommand = function(cmd, showUI, val) {
                            if (String(cmd || '').toLowerCase() === 'copy') {
                                const active = document.activeElement;
                                const sel = window.getSelection ? String(window.getSelection()) : '';
                                const captured = sel || (active && (active.value || active.textContent)) || '';
                                if (captured) window.__AIV_COPIED_TEXT__ = String(captured);
                            }
                            return origExec ? origExec(cmd, showUI, val) : true;
                        };
                        document.__aivCopyHooked = true;
                    }
                } catch { /* ignore */ }
            }"""
        )
    except Exception:  # noqa: BLE001
        pass


def _collect_manage_cards(page, target_title: str = "") -> list[dict[str, Any]]:
    """从官方作品管理页收集作品卡片列表（只读 DOM 解析，兼容结构化属性与混淆 CSS 类名）。"""
    try:
        cards = page.evaluate(
            """(targetTitle) => {
                const selectors = [
                    '[data-post-card]',
                    '[data-post-id]',
                    '[data-note-id]',
                    '[data-video-id]',
                    '.video-card',
                    '.post-item',
                    '.note-item',
                    'tr[data-post-id]'
                ];
                const seen = new Set();
                const nodes = [];
                for (const sel of selectors) {
                    for (const el of document.querySelectorAll(sel)) {
                        if (seen.has(el)) continue;
                        if (el.closest && el.parentElement && el.parentElement.closest('[data-post-card], .video-card, .post-item, .note-item')) {
                            continue;
                        }
                        seen.add(el);
                        nodes.push(el);
                    }
                }

                // 兼容抖音/视频号/快手/小红书等混淆类名列表：按目标标题向上寻找所属作品行卡片
                const needle = String(targetTitle || '').replace(/\\s+/g, '').slice(0, 12);
                if (nodes.length === 0 && needle.length >= 4) {
                    const all = Array.from(document.querySelectorAll('div, li, tr, article, section'));
                    for (const el of all) {
                        const txt = (el.innerText || '').replace(/\\s+/g, '');
                        if (!txt || !txt.includes(needle)) continue;
                        if (txt.length > 900) continue;
                        // 寻找包含操作按钮、时间或链接的适中行容器
                        const hasCue =
                            /\\d{4}[-/.年]\\d{1,2}[-/.月]\\d{1,2}|\\d{1,2}:\\d{2}|已发布|审核中|播放|点赞|分享|复制链接|编辑|删除|更多/.test(el.innerText || '') ||
                            !!el.querySelector('a[href], button');
                        if (!hasCue) continue;
                        // 避免同时收录父子嵌套容器
                        if (nodes.some((prev) => prev.contains(el) || el.contains(prev))) continue;
                        nodes.push(el);
                        if (nodes.length >= 20) break;
                    }
                }

                const normalizeStatus = (rawAttr, text) => {
                    const a = String(rawAttr || '').trim().toLowerCase();
                    if (['published', 'under_review', 'draft', 'rejected', 'submitted', 'unknown'].includes(a)) return a;
                    const t = String(text || '');
                    if (/审核未通过|未通过|已驳回|已下架/.test(t)) return 'rejected';
                    if (/审核中|审校中|等待审核|待审核|处理中|转码中|发布中/.test(t)) return 'under_review';
                    if (/草稿|暂存/.test(t)) return 'draft';
                    if (/已发布|已公开|公开可见|发布成功|发表成功/.test(t)) return 'published';
                    if (/播放|点赞|评论|分享|复制链接/.test(t)) return 'published';
                    return 'unknown';
                };

                return nodes.map((el, idx) => {
                    const text = (el.innerText || el.textContent || '').replace(/\\s+/g, ' ').trim();
                    const postId = (
                        el.getAttribute('data-post-id') ||
                        el.getAttribute('data-note-id') ||
                        el.getAttribute('data-video-id') ||
                        el.getAttribute('data-item-id') ||
                        el.querySelector('[data-post-id]')?.getAttribute('data-post-id') ||
                        ''
                    ).trim();
                    const titleEl = el.querySelector('[data-post-title], .post-title, .video-title, .note-title, h3, h4');
                    const title = (
                        el.getAttribute('data-post-title') ||
                        el.getAttribute('data-title') ||
                        (titleEl ? titleEl.textContent : '') ||
                        ''
                    ).replace(/\\s+/g, ' ').trim();
                    const author = (
                        el.getAttribute('data-author') ||
                        el.getAttribute('data-account') ||
                        (el.querySelector('[data-author], .post-author, .author-name')?.textContent || '')
                    ).replace(/\\s+/g, ' ').trim();
                    const statusAttr = el.getAttribute('data-post-status') || el.getAttribute('data-receipt-state') ||
                        (el.querySelector('[data-post-status], [data-receipt-state]')?.getAttribute('data-post-status') || '');
                    const statusBadgeText = (el.querySelector('[data-role="post-status"], .post-status, .status-badge')?.textContent || text).trim();
                    const postStatus = normalizeStatus(statusAttr, statusBadgeText);
                    const timeEl = el.querySelector('time[datetime], [data-published-at], [data-role="publish-time"], .publish-time, .post-time');
                    let publishedAtRaw = (
                        el.getAttribute('data-published-at') ||
                        timeEl?.getAttribute('data-published-at') ||
                        timeEl?.getAttribute('datetime') ||
                        (timeEl ? timeEl.textContent : '') ||
                        ''
                    ).trim();
                    if (!publishedAtRaw) {
                        const m = text.match(/(\\d{4}[-/.年]\\d{1,2}[-/.月]\\d{1,2}日?(?:\\s+\\d{1,2}:\\d{2}(?::\\d{2})?)?)/);
                        if (m) publishedAtRaw = m[1];
                    }
                    const shareLinkEl = el.querySelector('a[data-role="share-link"], a[data-share-url], [data-share-url]');
                    const shareUrlAttr = (
                        el.getAttribute('data-share-url') ||
                        shareLinkEl?.getAttribute('data-share-url') ||
                        shareLinkEl?.getAttribute('href') ||
                        ''
                    ).trim();
                    let anchorShareHref = '';
                    for (const a of el.querySelectorAll('a[href]')) {
                        const href = (a.href || a.getAttribute('href') || '').trim();
                        if (/v\\.douyin\\.com|douyin\\.com\\/video\\/|iesdouyin\\.com\\/share|channels\\.weixin\\.qq\\.com\\/web\\/pages\\/feed|weixin\\.qq\\.com\\/sph\\/|v\\.kuaishou\\.com|kuaishou\\.com\\/short-video\\/|xiaohongshu\\.com\\/(?:explore|discovery\\/item)\\/|xhslink\\.com|\\/share\\//.test(href)) {
                            anchorShareHref = href;
                            break;
                        }
                    }
                    const detailEl = el.querySelector('a[data-role="post-detail"], a[data-detail-url]');
                    const detailUrl = (
                        el.getAttribute('data-detail-url') ||
                        detailEl?.getAttribute('data-detail-url') ||
                        detailEl?.href ||
                        ''
                    ).trim();
                    const hasShareBtn = !!el.querySelector('[data-action="share"], [data-action="copy-link"], button.share-btn, button.copy-link-btn');
                    el.setAttribute('data-aiv-card-idx', String(idx));
                    return {
                        idx,
                        postId,
                        title,
                        author,
                        postStatus,
                        publishedAtRaw,
                        shareUrlAttr: shareUrlAttr || anchorShareHref,
                        detailUrl,
                        hasShareBtn,
                        textSnippet: text.slice(0, 240)
                    };
                });
            }""",
            target_title or "",
        )
        return cards if isinstance(cards, list) else []
    except Exception:  # noqa: BLE001
        return []


def _norm_title(s: str) -> str:
    return re.sub(r"\s+", "", str(s or "").strip()).lower()


def _title_matches(target: str, candidate: str, text_snippet: str = "") -> bool:
    t = _norm_title(target)
    if not t:
        return False
    c = _norm_title(candidate)
    if c and (t == c or (len(t) >= 6 and (t in c or c in t))):
        return True
    s = _norm_title(text_snippet)
    if s and len(t) >= 6 and t[:16] in s:
        return True
    return False


def _read_share_url_from_card_interaction(page, card_idx: int) -> tuple[str, str]:
    """只读点击目标作品卡片的「复制链接」/「分享」控件，读取分享链接（不触碰发布/评论/置顶/删除）。"""
    install_clipboard_capture(page)
    try:
        page.evaluate("() => { window.__AIV_COPIED_TEXT__ = ''; }")
    except Exception:  # noqa: BLE001
        pass

    card = page.locator(f"[data-aiv-card-idx='{card_idx}']").first
    if not card.count():
        return "", ""

    # Step 1: Click copy-link or share button inside this specific card (or open 更多 menu first)
    clicked_kind = ""
    for sel, kind in (
        ("[data-action='copy-link']", "copy_button"),
        ("button:has-text('复制链接')", "copy_button"),
        ("text=复制链接", "copy_button"),
        ("[data-action='share']", "share_modal"),
        ("button:has-text('分享')", "share_modal"),
        ("a:has-text('分享')", "share_modal"),
        ("span:has-text('分享')", "share_modal"),
    ):
        try:
            btn = card.locator(sel).first
            if btn.count() and btn.is_visible():
                btn.click(timeout=4000)
                clicked_kind = kind
                page.wait_for_timeout(450)
                break
        except Exception:  # noqa: BLE001
            continue

    if not clicked_kind:
        # 尝试打开卡片内的「更多 / ...」菜单再点「复制链接 / 分享」
        for more_sel in ("button:has-text('更多')", "span:has-text('更多')", "[aria-label='更多']", "[class*='more']"):
            try:
                mb = card.locator(more_sel).first
                if mb.count() and mb.is_visible():
                    mb.click(timeout=3000)
                    page.wait_for_timeout(400)
                    for pop_sel, kind in (("text=复制链接", "copy_button"), ("text=分享", "share_modal")):
                        pb = page.locator(pop_sel).last
                        if pb.count() and pb.is_visible():
                            pb.click(timeout=3000)
                            clicked_kind = kind
                            page.wait_for_timeout(450)
                            break
                    if clicked_kind:
                        break
            except Exception:  # noqa: BLE001
                continue

    if not clicked_kind:
        return "", ""

    # Step 2: Check captured clipboard immediately
    try:
        copied = str(page.evaluate("() => window.__AIV_COPIED_TEXT__ || ''") or "").strip()
        if copied:
            return copied, f"card_{clicked_kind}_clipboard"
    except Exception:  # noqa: BLE001
        pass

    # Step 3: If a share modal/popover opened, read share input or click modal's 复制链接
    for modal_sel in (
        "[data-role='share-modal']",
        ".share-modal",
        ".share-popover",
        "[role='dialog']",
    ):
        try:
            modal = page.locator(modal_sel).last
            if not (modal.count() and modal.is_visible()):
                continue
            # First try reading explicit share URL input/attribute inside modal
            val = modal.evaluate(
                """(el) => {
                    const inp = el.querySelector('input[data-role="share-url-input"], input.share-url, input[readonly], textarea[readonly], input[value^="http"]');
                    if (inp && (inp.value || inp.getAttribute('value'))) return (inp.value || inp.getAttribute('value')).trim();
                    const attrEl = el.querySelector('[data-share-url]');
                    if (attrEl) return (attrEl.getAttribute('data-share-url') || '').trim();
                    const a = el.querySelector('a[data-role="share-link"], a[href^="http"]');
                    if (a) return (a.href || a.getAttribute('href') || '').trim();
                    return '';
                }"""
            )
            if val:
                return str(val).strip(), "share_modal_field"
            # Otherwise click copy button inside share modal
            for copy_sel in ("[data-action='copy-link']", "button:has-text('复制链接')", "button:has-text('复制分享链接')", "button:has-text('复制')"):
                cbtn = modal.locator(copy_sel).first
                if cbtn.count() and cbtn.is_visible():
                    cbtn.click(timeout=3500)
                    page.wait_for_timeout(350)
                    copied2 = str(page.evaluate("() => window.__AIV_COPIED_TEXT__ || ''") or "").strip()
                    if copied2:
                        return copied2, "share_modal_clipboard"
        except Exception:  # noqa: BLE001
            continue

    return "", ""


def _read_from_detail_page(
    page,
    platform: str,
    detail_url: str,
    *,
    expected_identity: str = "",
    post_id: str = "",
    allow_loopback: bool = False,
) -> dict[str, Any]:
    """在已登录会话中只读打开作品详情页，核验身份和 postId 后读取发文时间和分享链接。"""
    out = {"ok": False, "publishedAtRaw": "", "shareUrlRaw": "", "shareUrlSource": "", "error": ""}
    if not detail_url:
        return out
    try:
        page.goto(detail_url, wait_until="domcontentloaded", timeout=45000)
        page.wait_for_timeout(800 if allow_loopback else 2000)
        install_clipboard_capture(page)
        info = page.evaluate(
            """() => {
                const postEl = document.querySelector('[data-post-id]');
                const pagePostId = postEl ? (postEl.getAttribute('data-post-id') || '').trim() : '';
                const authorEl = document.querySelector('[data-post-author], [data-author], .post-author, .author-name');
                const author = authorEl ? (authorEl.getAttribute('data-post-author') || authorEl.getAttribute('data-author') || authorEl.textContent || '').trim() : '';
                const timeEl = document.querySelector('time[datetime], [data-published-at], [data-role="publish-time"], .publish-time');
                const publishedAtRaw = (
                    timeEl?.getAttribute('data-published-at') ||
                    timeEl?.getAttribute('datetime') ||
                    (timeEl ? timeEl.textContent : '') ||
                    ''
                ).trim();
                const shareEl = document.querySelector('[data-share-url], input[data-role="share-url-input"], a[data-role="share-link"]');
                const shareAttr = (
                    shareEl?.getAttribute('data-share-url') ||
                    shareEl?.value ||
                    shareEl?.href ||
                    ''
                ).trim();
                const canonical = (document.querySelector('link[rel="canonical"]')?.getAttribute('href') || '').trim();
                return { pagePostId, author, publishedAtRaw, shareAttr, canonical, url: location.href };
            }"""
        )
        page_pid = str(info.get("pagePostId") or "")
        if post_id and page_pid and page_pid != post_id:
            out["error"] = f"详情页作品标识不匹配（期望 {post_id}，实际 {page_pid}）"
            return out
        page_author = str(info.get("author") or "")
        if expected_identity and page_author and not identity_matches(expected_identity, page_author):
            out["error"] = f"详情页作者不匹配（期望 {expected_identity}，实际 {page_author}）"
            return out

        out["publishedAtRaw"] = str(info.get("publishedAtRaw") or "")

        # Try share/copy button on detail page first
        share_raw = ""
        share_src = ""
        for sel in ("[data-action='copy-link']", "button:has-text('复制链接')", "[data-action='share']", "button:has-text('分享')"):
            try:
                btn = page.locator(sel).first
                if btn.count() and btn.is_visible():
                    page.evaluate("() => { window.__AIV_COPIED_TEXT__ = ''; }")
                    btn.click(timeout=3500)
                    page.wait_for_timeout(400)
                    copied = str(page.evaluate("() => window.__AIV_COPIED_TEXT__ || ''") or "").strip()
                    if copied:
                        share_raw, share_src = copied, "detail_share_clipboard"
                        break
                    inp = page.locator("input[data-role='share-url-input'], input.share-url").first
                    if inp.count():
                        val = (inp.input_value() or "").strip()
                        if val:
                            share_raw, share_src = val, "detail_share_input"
                            break
            except Exception:  # noqa: BLE001
                continue

        if not share_raw:
            for cand, src in (
                (info.get("shareAttr"), "detail_share_attr"),
                (info.get("canonical"), "detail_canonical"),
                (info.get("url"), "detail_url"),
            ):
                if cand:
                    v = validate_share_url(platform, str(cand), allow_loopback=allow_loopback)
                    if v["valid"]:
                        share_raw, share_src = v["url"], src
                        break

        out["shareUrlRaw"] = share_raw
        out["shareUrlSource"] = share_src
        out["ok"] = True
    except Exception as exc:  # noqa: BLE001
        out["error"] = str(exc)[:160]
    return out


def read_publish_record_on_page(
    page,
    platform: str,
    *,
    manage_url: str,
    official_manage_url: str,
    expected_identity: str = "",
    detected_identity: str = "",
    post_id: str = "",
    title: str = "",
    post_url: str = "",
    allow_loopback: bool = False,
    observed_items: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """在已登录且身份核验通过的页面上只读查找目标作品，返回结构化发文记录。"""
    plat_name = PLATFORM_NAMES.get(platform, platform)
    net_items = observed_items if observed_items is not None else attach_work_list_observer(
        page, platform, allow_loopback=allow_loopback
    )
    cur_url = page.url or ""
    if manage_url and manage_url.rstrip("/") not in cur_url:
        page.goto(manage_url, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(900 if allow_loopback else 3000)
    elif not allow_loopback and manage_url:
        # 刚发布完成跳到作品管理页时列表可能还在同步（显示「没有更多作品」），等待并轻刷一次以触发作品列表加载
        try:
            body_now = (page.inner_text("body") or "")[:1200]
            if "没有更多作品" in body_now or not net_items:
                page.wait_for_timeout(4000)
                page.goto(manage_url, wait_until="domcontentloaded", timeout=60000)
                page.wait_for_timeout(3000)
        except Exception:  # noqa: BLE001
            pass

    # 关闭管理页偶发引导气泡（如「知道了」）
    try:
        tip = page.get_by_role("button", name="知道了", exact=True).first
        if tip.count() and tip.is_visible():
            tip.click(timeout=2000)
            page.wait_for_timeout(300)
    except Exception:  # noqa: BLE001
        pass

    install_clipboard_capture(page)
    target_pid = str(post_id or "").strip()
    target_title = str(title or "").strip()
    exp_id = str(expected_identity or "").strip()
    cards = _collect_manage_cards(page, target_title=target_title)

    # 尝试从官方管理页自身加载的 JSON 列表中匹配唯一作品（纯只读被动观测，绝不拼接链接）
    net_match: dict[str, Any] | None = None
    if net_items:
        if target_pid:
            nm = [x for x in net_items if x.get("postId") == target_pid]
            if nm:
                net_match = nm[0]
        elif target_title:
            nm = [x for x in net_items if _title_matches(target_title, x.get("title", ""), "")]
            if len(nm) > 1:
                return {
                    "checked": True,
                    "found": False,
                    "ambiguous": True,
                    "matchedCount": len(nm),
                    "postStatus": "unknown",
                    "detectedIdentity": detected_identity,
                    "manageUrl": official_manage_url,
                    "shareUrl": "",
                    "shareUrlValid": False,
                    "shareUrlReason": f"{plat_name}作品列表存在 {len(nm)} 条同名作品且缺少唯一作品标识，为防错配已暂停自动选取",
                    "message": f"{plat_name}作品列表存在 {len(nm)} 条同名作品且缺少唯一作品标识，请核对作品标识后补查",
                }
            if len(nm) == 1:
                net_match = nm[0]

    matched_card: dict[str, Any] | None = None

    # Priority 1: strict postId match
    if target_pid:
        pid_matches = [c for c in cards if c.get("postId") == target_pid]
        if pid_matches:
            card = pid_matches[0]
            if exp_id and card.get("author") and not identity_matches(exp_id, card["author"]):
                return {
                    "checked": False,
                    "found": False,
                    "identityMismatch": True,
                    "detectedIdentity": card["author"],
                    "manageUrl": official_manage_url,
                    "message": f"作品归属校验失败：作品 {target_pid} 归属「{card['author']}」，与期望账号「{exp_id}」不一致",
                }
            matched_card = card
        else:
            # Known postId was NOT found — NEVER match a different postId even if title matches!
            same_title_other_pid = [
                c for c in cards
                if _title_matches(target_title, c.get("title", ""), c.get("textSnippet", ""))
                and c.get("postId") and c.get("postId") != target_pid
            ]
            if same_title_other_pid:
                return {
                    "checked": True,
                    "found": False,
                    "postStatus": "not_found",
                    "postId": target_pid,
                    "detectedIdentity": detected_identity,
                    "manageUrl": official_manage_url,
                    "message": f"在{plat_name}作品管理页未找到作品标识 {target_pid}（发现同名但不同作品标识的记录，已拦截防错配）",
                }

    # Priority 2: title match ONLY when postId is empty
    if matched_card is None and not target_pid and target_title:
        title_matches = []
        for c in cards:
            if exp_id and c.get("author") and not identity_matches(exp_id, c["author"]):
                continue
            if _title_matches(target_title, c.get("title", ""), c.get("textSnippet", "")):
                title_matches.append(c)
        if len(title_matches) > 1:
            return {
                "checked": True,
                "found": False,
                "ambiguous": True,
                "matchedCount": len(title_matches),
                "postStatus": "unknown",
                "detectedIdentity": detected_identity,
                "manageUrl": official_manage_url,
                "shareUrl": "",
                "shareUrlValid": False,
                "shareUrlReason": f"{plat_name}作品管理页存在 {len(title_matches)} 条同名作品「{target_title[:20]}」且缺少唯一作品标识，为防错配已暂停自动选取",
                "message": f"{plat_name}作品管理页存在 {len(title_matches)} 条同名作品「{target_title[:20]}」且缺少唯一作品标识，请核对作品标识后补查",
            }
        if len(title_matches) == 1:
            matched_card = title_matches[0]

    if matched_card is None and net_match is not None:
        # DOM 使用混淆类名未抓到卡片，但官方作品管理页自身加载的 JSON 响应已返回唯一匹配作品
        found_pid = net_match.get("postId") or target_pid
        post_status = net_match.get("postStatus") or "unknown"
        if post_status != "published":
            status_zh = {
                "under_review": "审核中",
                "draft": "草稿",
                "rejected": "审核未通过",
                "submitted": "已提交待审核",
            }.get(post_status, "未确认已发布")
            return {
                "checked": True,
                "found": True,
                "postStatus": post_status,
                "postId": found_pid,
                "detectedIdentity": detected_identity,
                "publishedAt": "",
                "publishedDate": "",
                "publishedTimeText": "",
                "dateSource": "missing",
                "dateReason": f"作品当前为「{status_zh}」，非已发布状态",
                "shareUrl": "",
                "shareUrlValid": False,
                "shareUrlReason": f"作品当前为「{status_zh}」，审核通过并公开发布后再点「补查记录」获取分享链接",
                "manageUrl": official_manage_url,
                "message": f"在{plat_name}作品管理页查到该作品，当前状态为「{status_zh}」（未冒充已发布）",
            }
        date_parts = to_beijing_date_parts(net_match.get("publishedAtRaw") or "")
        share_url = net_match.get("shareUrl") or ""
        share_valid = bool(share_url)
        return {
            "checked": True,
            "found": True,
            "postStatus": "published",
            "postId": found_pid,
            "detectedIdentity": detected_identity,
            "publishedAt": date_parts["iso"] if date_parts["valid"] else "",
            "publishedDate": date_parts["date"] if date_parts["valid"] else "",
            "publishedTimeText": date_parts["dateTime"] if date_parts["valid"] else "",
            "dateSource": "platform_post_meta" if date_parts["valid"] else "missing",
            "dateReason": "" if date_parts["valid"] else f"{plat_name}作品信息暂未包含实际发文时间",
            "shareUrl": share_url,
            "shareUrlValid": share_valid,
            "shareUrlSource": "manage_network_json" if share_valid else "",
            "shareUrlReason": "" if share_valid else f"{plat_name}作品列表未返回观众分享链接，请稍后点击「补查记录」",
            "rejectedCandidateUrl": "" if share_valid else str(net_match.get("shareUrlRaw") or ""),
            "manageUrl": official_manage_url,
            "message": f"已从{plat_name}官方作品列表核验作品 {found_pid or target_title[:16]}（已发布）"
            + ("；已取得真实分享链接" if share_valid else "；分享链接待获取"),
        }

    if matched_card is None:
        # Fallback: if we have an explicit non-manage post_url for the post, try detail page directly
        if post_url and not FORBIDDEN_PATH_RE.search(urlparse(post_url).path or ""):
            detail_res = _read_from_detail_page(
                page,
                platform,
                post_url,
                expected_identity=exp_id,
                post_id=target_pid,
                allow_loopback=allow_loopback,
            )
            if detail_res["ok"] and (detail_res["shareUrlRaw"] or detail_res["publishedAtRaw"]):
                v_url = validate_share_url(platform, detail_res["shareUrlRaw"], allow_loopback=allow_loopback)
                d_parts = to_beijing_date_parts(detail_res["publishedAtRaw"])
                return {
                    "checked": True,
                    "found": True,
                    "postStatus": "published",
                    "postId": target_pid,
                    "detectedIdentity": detected_identity,
                    "publishedAt": d_parts["iso"] if d_parts["valid"] else "",
                    "publishedDate": d_parts["date"] if d_parts["valid"] else "",
                    "publishedTimeText": d_parts["dateTime"] if d_parts["valid"] else "",
                    "dateSource": "platform_post_meta" if d_parts["valid"] else "missing",
                    "dateReason": "" if d_parts["valid"] else f"{plat_name}作品详情页未读到实际发文时间",
                    "shareUrl": v_url["url"] if v_url["valid"] else "",
                    "shareUrlValid": bool(v_url["valid"]),
                    "shareUrlSource": detail_res["shareUrlSource"] if v_url["valid"] else "",
                    "shareUrlReason": "" if v_url["valid"] else v_url["reason"],
                    "rejectedCandidateUrl": "" if v_url["valid"] else detail_res["shareUrlRaw"],
                    "manageUrl": official_manage_url,
                    "message": f"已在{plat_name}作品详情页读取发文记录",
                }
        return {
            "checked": True,
            "found": False,
            "postStatus": "not_found",
            "postId": target_pid,
            "detectedIdentity": detected_identity,
            "manageUrl": official_manage_url,
            "shareUrl": "",
            "shareUrlValid": False,
            "shareUrlReason": f"在{plat_name}作品管理页未查到对应作品，可能尚未同步或已被删除",
            "message": f"在{plat_name}作品管理页未查到对应作品（{target_pid or target_title[:20]}）",
        }

    found_pid = matched_card.get("postId") or target_pid
    post_status = matched_card.get("postStatus") or "unknown"

    if post_status != "published":
        status_zh = {
            "under_review": "审核中",
            "draft": "草稿",
            "rejected": "审核未通过",
            "submitted": "已提交待审核",
        }.get(post_status, "未确认已发布")
        return {
            "checked": True,
            "found": True,
            "postStatus": post_status,
            "postId": found_pid,
            "detectedIdentity": detected_identity,
            "publishedAt": "",
            "publishedDate": "",
            "publishedTimeText": "",
            "dateSource": "missing",
            "dateReason": f"作品当前为「{status_zh}」，非已发布状态",
            "shareUrl": "",
            "shareUrlValid": False,
            "shareUrlReason": f"作品当前为「{status_zh}」，审核通过并公开发布后再点「补查记录」获取分享链接",
            "manageUrl": official_manage_url,
            "message": f"在{plat_name}作品管理页查到该作品，当前状态为「{status_zh}」（未冒充已发布）",
        }

    # Matched a truly published post! Read its publish time and audience share link.
    published_at_raw = matched_card.get("publishedAtRaw") or (net_match.get("publishedAtRaw") if net_match else "") or ""
    share_raw = ""
    share_source = ""
    rejected_candidate = ""
    if not found_pid and net_match and net_match.get("postId"):
        found_pid = str(net_match["postId"])

    # 0. Check if passive manage JSON already returned a validated official share URL
    if net_match and net_match.get("shareUrl"):
        v_net = validate_share_url(platform, net_match["shareUrl"], allow_loopback=allow_loopback)
        if v_net["valid"]:
            share_raw, share_source = v_net["url"], "manage_network_json"

    # 1. Try clicking share / copy-link control on the matched card first (most authoritative)
    btn_url, btn_src = _read_share_url_from_card_interaction(page, int(matched_card["idx"])) if not share_raw else ("", "")
    if btn_url:
        v_btn = validate_share_url(platform, btn_url, allow_loopback=allow_loopback)
        if v_btn["valid"]:
            share_raw, share_source = v_btn["url"], btn_src
        else:
            rejected_candidate = btn_url

    # 2. If not obtained via button, check explicit share URL attribute on the matched card
    if not share_raw and matched_card.get("shareUrlAttr"):
        v_attr = validate_share_url(platform, matched_card["shareUrlAttr"], allow_loopback=allow_loopback)
        if v_attr["valid"]:
            share_raw, share_source = v_attr["url"], "card_share_attr"
        elif not rejected_candidate:
            rejected_candidate = matched_card["shareUrlAttr"]

    # 3. If share link OR publish date still missing and card has a detail URL, read detail page
    detail_url = matched_card.get("detailUrl") or ""
    if (not share_raw or not published_at_raw) and detail_url:
        detail_res = _read_from_detail_page(
            page,
            platform,
            detail_url,
            expected_identity=exp_id,
            post_id=found_pid,
            allow_loopback=allow_loopback,
        )
        if detail_res["ok"]:
            if not published_at_raw and detail_res["publishedAtRaw"]:
                published_at_raw = detail_res["publishedAtRaw"]
            if not share_raw and detail_res["shareUrlRaw"]:
                v_det = validate_share_url(platform, detail_res["shareUrlRaw"], allow_loopback=allow_loopback)
                if v_det["valid"]:
                    share_raw, share_source = v_det["url"], detail_res["shareUrlSource"]
                elif not rejected_candidate:
                    rejected_candidate = detail_res["shareUrlRaw"]

    date_parts = to_beijing_date_parts(published_at_raw)
    url_check = validate_share_url(platform, share_raw, allow_loopback=allow_loopback) if share_raw else {
        "valid": False,
        "url": "",
        "code": "missing",
        "reason": "",
    }

    if not url_check["valid"]:
        if rejected_candidate:
            rej_check = validate_share_url(platform, rejected_candidate, allow_loopback=allow_loopback)
            share_reason = rej_check["reason"] or f"{plat_name}返回的地址非观众可打开的分享链接，已拒绝"
        else:
            share_reason = f"{plat_name}作品管理/详情页暂未读到可用的分享链接，请稍后点击「补查记录」"
    else:
        share_reason = ""

    date_reason = "" if date_parts["valid"] else f"{plat_name}作品信息暂未包含可解析的实际发文时间（不使用任务创建时间替代）"

    summary_parts = [f"已核验{plat_name}作品 {found_pid or target_title[:16]}（已发布）"]
    summary_parts.append(f"发文日期 {date_parts['date']}" if date_parts["valid"] else "发文日期待获取")
    summary_parts.append("已取得真实分享链接" if url_check["valid"] else "分享链接待获取")

    return {
        "checked": True,
        "found": True,
        "postStatus": "published",
        "postId": found_pid,
        "detectedIdentity": detected_identity,
        "publishedAt": date_parts["iso"] if date_parts["valid"] else "",
        "publishedDate": date_parts["date"] if date_parts["valid"] else "",
        "publishedTimeText": date_parts["dateTime"] if date_parts["valid"] else "",
        "dateSource": "platform_post_meta" if date_parts["valid"] else "missing",
        "dateReason": date_reason,
        "shareUrl": url_check["url"] if url_check["valid"] else "",
        "shareUrlValid": bool(url_check["valid"]),
        "shareUrlSource": share_source if url_check["valid"] else "",
        "shareUrlReason": share_reason,
        "rejectedCandidateUrl": rejected_candidate if not url_check["valid"] else "",
        "manageUrl": official_manage_url,
        "message": "；".join(summary_parts),
    }
