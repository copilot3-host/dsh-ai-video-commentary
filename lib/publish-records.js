// Publish records verification, Beijing-time date formatting, share-link validation,
// deduplication, and copy formatting helpers (DUAN-21).
//
// Core invariants:
// 1. NEVER treat draft, fill/awaiting_confirmation, failed, simulated/sandbox, under_review,
//    submitted, or unknown/unverified items as published.
// 2. Comment or pin failure AFTER publish succeeded NEVER erases publish success.
// 3. NEVER accept creator upload/manage/admin/draft URLs, material/media URLs, sandbox placeholders,
//    or guessed/concatenated URLs as audience-openable share links.
// 4. Preserve legal share query parameters (e.g. Xiaohongshu xsec_token / xsec_source).
// 5. Published date MUST come from the platform post's publish metadata, converted strictly to
//    Beijing Time (Asia/Shanghai, UTC+8). NEVER fall back to job creation time.

const BJT_OFFSET_MS = 8 * 60 * 60 * 1000

export const RECORD_STATUS_META = {
  published: { label: '已发布', isPublished: true, canLookup: true },
  under_review: { label: '审核中（非已发布）', isPublished: false, canLookup: true },
  submitted: { label: '已提交待核验', isPublished: false, canLookup: true },
  unknown: { label: '待核验（未知状态）', isPublished: false, canLookup: true },
  draft: { label: '草稿（未发布）', isPublished: false, canLookup: false },
  awaiting_confirmation: { label: '仅填表/待确认（未发布）', isPublished: false, canLookup: false },
  failed: { label: '失败（未发布）', isPublished: false, canLookup: false },
  cancelled: { label: '已取消（未发布）', isPublished: false, canLookup: false },
  interrupted: { label: '中断待恢复（未发布）', isPublished: false, canLookup: true },
  skipped_duplicate: { label: '去重跳过（见原记录）', isPublished: false, canLookup: false },
  simulated: { label: '沙箱模拟（不计入真实发文）', isPublished: false, canLookup: false },
  not_integrated: { label: '平台未接入', isPublished: false, canLookup: false }
}

const POST_PUBLISH_FOLLOWUP_STATUSES = new Set([
  'comment_failed',
  'commented_not_pinned',
  'comment_unverified',
  'pin_unverified'
])

const NON_PUBLISHED_DRAFT_OR_FILL = new Set([
  'draft',
  'filled_awaiting_submit',
  'awaiting_confirmation',
  'needs_manual_verification',
  'qualification_missing'
])

const NON_PUBLISHED_PENDING_VERIFY = new Set([
  'under_review',
  'submitted',
  'submitted_unverified',
  'unknown'
])

const NON_PUBLISHED_FAILED = new Set([
  'failed',
  'login_expired',
  'identity_mismatch',
  'starmap_attach_failed'
])

// Forbidden creator/admin/upload/manage/material/sandbox patterns
const FORBIDDEN_ADMIN_HOSTS = new Set([
  'creator.douyin.com',
  'cp.kuaishou.com',
  'creator.xiaohongshu.com',
  'studio.ixigua.com',
  'mp.weixin.qq.com',
  'kol.fanqieopen.com',
  'xingtu.cn',
  'www.xingtu.cn'
])

const FORBIDDEN_PATH_RE = /(?:^|\/)(?:creator-micro|creator|upload|post\/create|post\/list|article\/publish|article\/manage|publish\/publish|content\/manage|content\/upload|content\/list|interactive\/comment|manage|draft|drafts|studio|admin|login|passport|api\/ai-video)(?:\/|$|\?)/i
const FORBIDDEN_MEDIA_EXT_RE = /\.(?:mp4|mov|mkv|avi|webm|flv|m3u8|ts|mp3|wav|aac|jpg|jpeg|png|webp|gif|bmp|srt|ass)(?:$|\?)/i
const SANDBOX_MARKER_RE = /(?:^|#|\/|\b)sandbox(?:-|_|#|$)/i

const PLATFORM_SHARE_RULES = {
  douyin: {
    name: '抖音',
    match(u) {
      const host = u.hostname.toLowerCase()
      const path = u.pathname || '/'
      if (host === 'v.douyin.com') return /^\/[A-Za-z0-9_-]{4,}\/?$/.test(path)
      if (host === 'www.douyin.com' || host === 'douyin.com') {
        return /^\/(?:video|note|share\/video)\/[A-Za-z0-9_-]{6,}\/?$/.test(path) ||
          (['/', '/user/self', '/user/self/'].includes(path) &&
            u.searchParams.getAll('modal_id').length === 1 &&
            /^[0-9]{6,24}$/.test(u.searchParams.get('modal_id')))
      }
      if (host === 'www.iesdouyin.com' || host === 'iesdouyin.com' || host === 'm.douyin.com') {
        return /^\/share\/(?:video|note)\/[A-Za-z0-9_-]{6,}\/?/.test(path)
      }
      return false
    }
  },
  channels: {
    name: '微信视频号',
    match(u) {
      const host = u.hostname.toLowerCase()
      const path = u.pathname || '/'
      if (host === 'channels.weixin.qq.com') {
        if (path.startsWith('/platform')) return false
        return /^\/(?:web|mobile)\/pages\/feed\/?$/.test(path) || /^\/share\/[A-Za-z0-9_-]{4,}/.test(path)
      }
      if (host === 'weixin.qq.com' || host === 'w.weixin.qq.com') {
        return /^\/sph\/[A-Za-z0-9_-]{4,}\/?$/.test(path)
      }
      if (host === 'finder.video.qq.com') {
        return /^\/(?:share|feed|web)\//.test(path) && !FORBIDDEN_MEDIA_EXT_RE.test(path)
      }
      return false
    }
  },
  kuaishou: {
    name: '快手',
    match(u) {
      const host = u.hostname.toLowerCase()
      const path = u.pathname || '/'
      if (host === 'v.kuaishou.com') return /^\/[A-Za-z0-9_-]{4,}\/?$/.test(path)
      if (host === 'www.kuaishou.com' || host === 'kuaishou.com') {
        return /^\/(?:short-video|f)\/[A-Za-z0-9_-]{4,}\/?$/.test(path)
      }
      if (host === 'c.kuaishou.com' || host === 'm.chenzhongtech.com' || host === 'v.m.chenzhongtech.com') {
        return /^\/fw\/photo\/[A-Za-z0-9_-]{4,}\/?$/.test(path)
      }
      return false
    }
  },
  xiaohongshu: {
    name: '小红书',
    match(u) {
      const host = u.hostname.toLowerCase()
      const path = u.pathname || '/'
      if (host === 'xhslink.com' || host.endsWith('.xhslink.com')) {
        return /^\/[A-Za-z0-9/_-]{4,}$/.test(path)
      }
      if (host === 'www.xiaohongshu.com' || host === 'xiaohongshu.com') {
        return /^\/(?:explore|discovery\/item)\/[A-Za-z0-9_-]{6,}\/?$/.test(path) ||
          /^\/user\/profile\/[A-Za-z0-9_-]{4,}\/[A-Za-z0-9_-]{6,}\/?$/.test(path)
      }
      return false
    }
  }
}

function pad2(n) {
  return String(n).padStart(2, '0')
}

export function extractUrlFromShareText(raw) {
  const text = String(raw || '').trim()
  if (!text) return ''
  // Find first http(s) URL while stopping before whitespace or full-width CJK punctuation
  const m = text.match(/https?:\/\/[^\s"'<>，。！？、；：）】》]+/i)
  if (!m) return ''
  // Trim trailing ASCII punctuation that isn't part of query/path
  return m[0].replace(/[),.;]+$/, '')
}

export function isLoopbackHostname(hostname) {
  const h = String(hostname || '').toLowerCase()
  return h === '127.0.0.1' || h === 'localhost'
}

export function validateShareUrl(platform, rawInput, { allowLoopback = false } = {}) {
  const extracted = extractUrlFromShareText(rawInput)
  if (!extracted) {
    return { valid: false, url: '', code: 'missing', reason: '尚未获取到作品分享链接' }
  }
  if (SANDBOX_MARKER_RE.test(extracted) || /#found\b/i.test(extracted)) {
    return { valid: false, url: '', code: 'sandbox_placeholder', reason: '沙箱占位地址不能作为真实分享链接' }
  }

  let parsed = null
  try {
    parsed = new URL(extracted)
  } catch {
    return { valid: false, url: '', code: 'invalid_url', reason: '链接格式非法，非可打开的网页地址' }
  }

  if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') {
    return { valid: false, url: '', code: 'invalid_protocol', reason: '仅允许 http/https 公开分享链接，禁止本地或非网页协议' }
  }

  const host = parsed.hostname.toLowerCase()
  const path = parsed.pathname || '/'

  if (FORBIDDEN_MEDIA_EXT_RE.test(path)) {
    return { valid: false, url: '', code: 'media_asset_url', reason: '素材/媒体直链不能作为观众可打开的作品分享链接' }
  }

  if (FORBIDDEN_ADMIN_HOSTS.has(host)) {
    return { valid: false, url: '', code: 'admin_backend_url', reason: `地址属于平台创作者后台（${host}），非观众可打开的作品分享链接` }
  }

  if (FORBIDDEN_PATH_RE.test(path)) {
    return { valid: false, url: '', code: 'admin_or_upload_path', reason: '地址属于上传页、管理页或草稿页，非观众可打开的作品分享链接' }
  }

  // Loopback mock audience share route (strictly for isolated local simulation tests)
  if (isLoopbackHostname(host)) {
    if (!allowLoopback) {
      return { valid: false, url: '', code: 'loopback_disallowed', reason: '本地回环地址仅允许在仿真测试模式下作为模拟分享页' }
    }
    const platKey = String(platform || '').toLowerCase()
    const okMockShare =
      path.startsWith(`/share/${platKey}/`) ||
      path.startsWith(`/${platKey}/share/`) ||
      path.startsWith(`/${platKey}/video/`) ||
      path.startsWith(`/${platKey}/explore/`) ||
      path.startsWith(`/${platKey}/short-video/`) ||
      path.startsWith(`/${platKey}/feed/`)
    if (!okMockShare) {
      return { valid: false, url: '', code: 'mock_non_share_path', reason: '本地模拟地址非观众分享路由（疑似后台/上传页），已拒绝' }
    }
    return { valid: true, url: parsed.toString(), code: 'ok', reason: '' }
  }

  const rule = PLATFORM_SHARE_RULES[String(platform || '').toLowerCase()]
  if (!rule) {
    return { valid: false, url: '', code: 'unsupported_platform', reason: `未知平台 ${platform}，无法校验分享链接` }
  }

  if (!rule.match(parsed)) {
    return {
      valid: false,
      url: '',
      code: 'unrecognized_share_url',
      reason: `链接域名或路径不符合${rule.name}观众分享页规范（${host}${path.slice(0, 40)}），已拒绝误填`
    }
  }

  return { valid: true, url: parsed.toString(), code: 'ok', reason: '' }
}

/**
 * Parse a platform-provided publish timestamp and format it strictly in Beijing Time (UTC+8).
 * NEVER uses Date.now() or job.createdAt as fallback.
 */
export function toBeijingDateParts(input) {
  if (input === null || input === undefined || input === '') {
    return { valid: false, iso: '', date: '', dateTime: '', hasTime: false, raw: '' }
  }

  let utcMs = NaN
  let hasTime = true
  const raw = String(input).trim()

  if (typeof input === 'number' && Number.isFinite(input)) {
    utcMs = input > 1e12 ? input : input * 1000
  } else if (/^\d{10}$/.test(raw)) {
    utcMs = Number(raw) * 1000
  } else if (/^\d{13}$/.test(raw)) {
    utcMs = Number(raw)
  } else if (/^\d{4}[-/.年]\d{1,2}[-/.月]\d{1,2}日?$/.test(raw)) {
    // Date-only string from Chinese platform UI -> already Beijing date
    const m = raw.match(/^(\d{4})[-/.年](\d{1,2})[-/.月](\d{1,2})日?$/)
    if (m) {
      const y = Number(m[1])
      const mo = Number(m[2])
      const d = Number(m[3])
      if (mo >= 1 && mo <= 12 && d >= 1 && d <= 31) {
        hasTime = false
        const date = `${y}-${pad2(mo)}-${pad2(d)}`
        return {
          valid: true,
          iso: `${date}T00:00:00+08:00`,
          date,
          dateTime: date,
          hasTime: false,
          raw
        }
      }
    }
  } else if (/^\d{4}[-/.年]\d{1,2}[-/.月]\d{1,2}日?[ T]\d{1,2}:\d{2}(?::\d{2})?$/.test(raw)) {
    // Naive datetime without timezone from Chinese platform UI -> treat as Beijing Time (+08:00)
    const m = raw.match(/^(\d{4})[-/.年](\d{1,2})[-/.月](\d{1,2})日?[ T](\d{1,2}):(\d{2})(?::(\d{2}))?$/)
    if (m) {
      const y = Number(m[1])
      const mo = Number(m[2])
      const d = Number(m[3])
      const hh = Number(m[4])
      const mm = Number(m[5])
      const ss = Number(m[6] || 0)
      if (mo >= 1 && mo <= 12 && d >= 1 && d <= 31 && hh <= 23 && mm <= 59 && ss <= 59) {
        utcMs = Date.UTC(y, mo - 1, d, hh, mm, ss) - BJT_OFFSET_MS
      }
    }
  } else if (/(?:Z|[+-]\d{2}:?\d{2})$/i.test(raw)) {
    // Explicit ISO timestamp with Z or timezone offset
    const parsed = Date.parse(raw)
    if (Number.isFinite(parsed)) utcMs = parsed
  }

  if (!Number.isFinite(utcMs)) {
    return { valid: false, iso: '', date: '', dateTime: '', hasTime: false, raw }
  }

  const bjt = new Date(utcMs + BJT_OFFSET_MS)
  const y = bjt.getUTCFullYear()
  const mo = pad2(bjt.getUTCMonth() + 1)
  const d = pad2(bjt.getUTCDate())
  const hh = pad2(bjt.getUTCHours())
  const mm = pad2(bjt.getUTCMinutes())
  const ss = pad2(bjt.getUTCSeconds())

  if (y < 2015 || y > 2100) {
    return { valid: false, iso: '', date: '', dateTime: '', hasTime: false, raw }
  }

  const date = `${y}-${mo}-${d}`
  const dateTime = hasTime ? `${date} ${hh}:${mm}` : date
  const iso = `${date}T${hh}:${mm}:${ss}+08:00`
  return { valid: true, iso, date, dateTime, hasTime, raw }
}

function resolveFollowupNote(item) {
  const cState = item?.steps?.comment?.state || ''
  const pState = item?.steps?.pin?.state || ''
  if (item.status === 'comment_failed' || cState === 'failed') {
    return '评论失败（不影响发文成功）'
  }
  if (item.status === 'comment_unverified' || cState === 'unknown') {
    return '评论状态待查询（不影响发文成功）'
  }
  if (item.status === 'commented_not_pinned' || pState === 'commented_not_pinned' || pState === 'existing_pin_preserved') {
    return '已评论未置顶（不影响发文成功）'
  }
  if (item.status === 'pin_unverified' || pState === 'unknown') {
    return '置顶状态待查询（不影响发文成功）'
  }
  if (pState === 'pinned_verified') {
    return '已评论并置顶核验'
  }
  return ''
}

/**
 * Derive a truthful, strictly validated publishRecord object for a single job item.
 * Handles legacy persisted items cleanly on restart.
 */
export function deriveItemPublishRecord(job, item) {
  const isSimulated = Boolean(job?.dryRun || item?.receipt?.simulated)
  const allowLoopback = Boolean(job?.mockBaseUrl)
  const stored = (item?.publishRecord && typeof item.publishRecord === 'object') ? item.publishRecord : {}
  const receipt = item?.receipt || {}
  const pubStep = item?.steps?.publish || {}

  // Determine truthful record status (NEVER let non-published or simulated states impersonate published)
  let recordStatus = 'failed'
  if (isSimulated) {
    recordStatus = 'simulated'
  } else if (item.status === 'skipped_duplicate') {
    recordStatus = 'skipped_duplicate'
  } else if (item.status === 'not_integrated') {
    recordStatus = 'not_integrated'
  } else if (item.status === 'cancelled') {
    recordStatus = 'cancelled'
  } else if (item.status === 'interrupted') {
    recordStatus = 'interrupted'
  } else if (item.status === 'needs_manual_verification' && (item.needsDuplicateCheck || receipt.needsDuplicateCheck)) {
    recordStatus = 'unknown'
  } else if (NON_PUBLISHED_DRAFT_OR_FILL.has(item.status) || receipt.receiptState === 'draft' || receipt.receiptState === 'awaiting_confirmation') {
    recordStatus = (item.status === 'draft' || receipt.receiptState === 'draft') ? 'draft' : 'awaiting_confirmation'
  } else if (
    item.status === 'published' ||
    (POST_PUBLISH_FOLLOWUP_STATUSES.has(item.status) && (pubStep.state === 'published' || receipt.receiptState === 'published')) ||
    (pubStep.state === 'published' && receipt.receiptState === 'published' && item.mode === 'publish')
  ) {
    recordStatus = 'published'
  } else if (item.status === 'under_review' || receipt.receiptState === 'under_review') {
    recordStatus = 'under_review'
  } else if (item.status === 'submitted' || receipt.receiptState === 'submitted') {
    recordStatus = 'submitted'
  } else if (NON_PUBLISHED_PENDING_VERIFY.has(item.status) || receipt.receiptState === 'unknown') {
    recordStatus = 'unknown'
  } else if (NON_PUBLISHED_FAILED.has(item.status)) {
    recordStatus = 'failed'
  } else if (item.status === 'queued' || item.status === 'running') {
    recordStatus = 'submitted'
  }

  const meta = RECORD_STATUS_META[recordStatus] || RECORD_STATUS_META.failed
  const isPublished = meta.isPublished && !isSimulated
  const postId = String(stored.postId || pubStep.postId || receipt.postId || '').trim()

  // Strictly validate share URL (NEVER accept admin/manage/upload/material/sandbox/guessed URLs)
  let shareUrl = ''
  let shareUrlStatus = isPublished ? 'pending' : 'not_applicable'
  let shareUrlReason = ''
  let shareUrlSource = String(stored.shareUrlSource || receipt.shareUrlSource || '')
  let rejectedCandidateUrl = String(stored.rejectedCandidateUrl || receipt.rejectedCandidateUrl || '')

  if (isSimulated) {
    shareUrlStatus = 'not_applicable'
    shareUrlReason = '沙箱模拟数据不产出真实发文分享链接'
  } else if (!isPublished) {
    shareUrlStatus = 'not_applicable'
    if (recordStatus === 'under_review') {
      shareUrlReason = '作品审核中，尚未公开发布；审核通过后可点「补查记录」获取分享链接'
    } else if (recordStatus === 'submitted' || recordStatus === 'unknown' || recordStatus === 'interrupted') {
      shareUrlReason = '发布状态待核验，请点击「补查记录」确认是否已发布并读取分享链接'
    } else if (recordStatus === 'draft') {
      shareUrlReason = '作品仅保存草稿，未公开发布'
    } else if (recordStatus === 'awaiting_confirmation') {
      shareUrlReason = '作品仅填表待本人确认，未公开发布'
    } else if (recordStatus === 'skipped_duplicate') {
      shareUrlReason = '命中历史去重已跳过，请查看对应原发布记录'
    } else {
      shareUrlReason = '作品未成功发布，无分享链接'
    }
  } else {
    // Only consider explicit shareUrl first, then receipt.publishedUrl (strictly validated!)
    const candidates = [
      { url: stored.shareUrl, source: stored.shareUrlSource || 'platform_share_control' },
      { url: receipt.shareUrl, source: receipt.shareUrlSource || 'receipt_share_url' },
      { url: receipt.publishedUrl, source: 'receipt_published_url' },
      { url: pubStep.publishedUrl, source: 'step_published_url' }
    ].filter((c) => Boolean(String(c.url || '').trim()))

    let firstRejection = null
    for (const cand of candidates) {
      const check = validateShareUrl(item.platform, cand.url, { allowLoopback })
      if (check.valid) {
        let resultUrl = check.url
        if (item.platform === 'douyin') {
          const u = new URL(check.url)
          const video = u.pathname.match(/^\/(?:share\/)?video\/([0-9]{6,24})\/?$/)
          const modal = u.searchParams.getAll('modal_id')
          const id = video?.[1] || (['/', '/user/self', '/user/self/'].includes(u.pathname) && modal[0])
          if (id && !isLoopbackHostname(u.hostname)) {
            if (modal.length > 1 || (modal.length && modal[0] !== id) || (postId && postId !== id)) {
              firstRejection = { reason: '抖音链接与作品编号不一致' }
              continue
            }
            resultUrl = 'https://www.douyin.com/user/self?modal_id=' + id
          }
        }
        shareUrl = resultUrl
        shareUrlStatus = 'verified'
        shareUrlSource = cand.source
        shareUrlReason = ''
        break
      } else if (!firstRejection) {
        firstRejection = { ...check, raw: String(cand.url || '').trim() }
      }
    }

    const storedIsFromPublished = stored.recordStatus === 'published' && Boolean(stored.lastLookupAt)
    if (!shareUrl) {
      shareUrlStatus = 'pending'
      if (storedIsFromPublished && stored.shareUrlReason) {
        shareUrlReason = String(stored.shareUrlReason)
      } else if (receipt.shareUrlReason) {
        shareUrlReason = String(receipt.shareUrlReason)
      } else if (firstRejection) {
        rejectedCandidateUrl = firstRejection.raw
        if (firstRejection.code === 'admin_backend_url' || firstRejection.code === 'admin_or_upload_path' || firstRejection.code === 'mock_non_share_path') {
          shareUrlReason = `${firstRejection.reason}；请点击「补查记录」从官方作品分享入口读取真实分享链接`
        } else {
          shareUrlReason = `${firstRejection.reason}；请点击「补查记录」获取真实分享链接`
        }
      } else {
        shareUrlReason = '平台发布回执未包含观众分享链接，请点击「补查记录」从作品管理/详情页读取'
      }
    }
  }

  // Strictly validate published date (platform post publish time ONLY; NEVER job.createdAt / item.createdAt!)
  let publishedAt = ''
  let publishedDate = ''
  let publishedTimeText = ''
  let dateStatus = isPublished ? 'pending' : 'not_applicable'
  let dateReason = ''
  let dateSource = String(stored.dateSource || '')

  if (isSimulated) {
    dateStatus = 'not_applicable'
    dateReason = '沙箱模拟数据不产出真实发文日期'
  } else if (!isPublished) {
    dateStatus = 'not_applicable'
    dateReason = recordStatus === 'under_review'
      ? '作品审核中，审核通过后可补查实际发文日期'
      : '作品未发布，无发文日期'
  } else {
    const rawPlatformTime = stored.publishedAt || receipt.publishedAt || ''
    const parsed = toBeijingDateParts(rawPlatformTime)
    if (parsed.valid) {
      publishedAt = parsed.iso
      publishedDate = parsed.date
      publishedTimeText = parsed.dateTime
      dateStatus = 'verified'
      dateSource = dateSource || 'platform_post_meta'
      dateReason = ''
    } else if (receipt.verifiedAt && toBeijingDateParts(receipt.verifiedAt).valid) {
      // 用户明确要求：本应用刚自行发布并收到已发布确认回执时，若平台列表尚未同步时间，直接取发布确认当日（北京时间），仍绝不用于草稿/填表/失败/审核中/模拟项
      const confirmedParts = toBeijingDateParts(receipt.verifiedAt)
      publishedAt = confirmedParts.iso
      publishedDate = confirmedParts.date
      publishedTimeText = confirmedParts.dateTime
      dateStatus = 'verified'
      dateSource = 'publish_confirmed_at'
      dateReason = ''
    } else {
      const storedDateFromPublished = stored.recordStatus === 'published' && Boolean(stored.lastLookupAt)
      dateStatus = 'pending'
      dateSource = 'missing'
      dateReason = String((storedDateFromPublished && stored.dateReason) || receipt.dateReason || '尚未从平台作品信息读取到实际发文日期（不使用任务创建时间替代），请点击「补查记录」')
    }
  }

  const followupNote = isPublished ? resolveFollowupNote(item) : ''

  return {
    recordKey: isPublished && postId
      ? `${item.platform}:${item.accountId}:${postId}`
      : `${job.id}:${item.itemId}`,
    jobId: job.id,
    itemId: item.itemId,
    projectId: job.projectId,
    projectName: job.projectName || '',
    platform: item.platform,
    platformName: item.platformName || item.platform,
    accountId: item.accountId,
    accountLabel: item.accountLabel || '',
    expectedIdentity: item.expectedIdentity || '',
    verifiedIdentity: item.verifiedIdentity || stored.verifiedIdentity || '',
    edition: item.edition || 'standard',
    editionLabel: item.editionLabel || '',
    promotionType: item.promotionType || 'none',
    taskName: item.taskName || '',
    title: item.title || '',
    mode: item.mode || job.mode || 'fill',
    isSimulated,
    isPublished,
    recordStatus,
    recordStatusLabel: meta.label,
    canLookup: Boolean(meta.canLookup && !isSimulated && (item.mode === 'publish' || recordStatus === 'published' || recordStatus === 'under_review' || recordStatus === 'submitted' || recordStatus === 'unknown' || recordStatus === 'interrupted')),
    postId,
    publishedAt,
    publishedDate,
    publishedTimeText,
    dateStatus,
    dateSource,
    dateReason,
    shareUrl,
    shareUrlStatus,
    shareUrlSource,
    shareUrlReason,
    rejectedCandidateUrl,
    manageUrl: receipt.officialResumeUrl || item.officialManageUrl || '',
    followupNote,
    lastLookupAt: stored.lastLookupAt || null,
    lastLookupStatus: stored.lastLookupStatus || '',
    lastLookupMessage: stored.lastLookupMessage || '',
    lookupAttempts: Number(stored.lookupAttempts || 0),
    ambiguousMatches: Number(stored.ambiguousMatches || 0),
    batchCreatedAt: job.createdAt || '',
    batchFinishedAt: job.finishedAt || ''
  }
}

export function buildJobRecordSummary(job) {
  const items = Array.isArray(job?.items) ? job.items : []
  const records = items.map((item) => deriveItemPublishRecord(job, item))
  const isSimulated = Boolean(job?.dryRun)
  const realPublished = records.filter((r) => r.isPublished && !r.isSimulated)
  const pendingVerify = records.filter((r) => !r.isSimulated && (r.recordStatus === 'under_review' || r.recordStatus === 'submitted' || r.recordStatus === 'unknown'))
  const verifiedLinks = realPublished.filter((r) => r.shareUrlStatus === 'verified').length
  const missingLinks = realPublished.filter((r) => r.shareUrlStatus !== 'verified').length
  const verifiedDates = realPublished.filter((r) => r.dateStatus === 'verified').length
  const missingDates = realPublished.filter((r) => r.dateStatus !== 'verified').length
  const finished = job?.status !== 'running' && !items.some((i) => i.status === 'running' || i.status === 'queued')

  return {
    isSimulated,
    finished,
    totalCount: records.length,
    realPublishedCount: realPublished.length,
    pendingVerifyCount: pendingVerify.length,
    verifiedLinks,
    missingLinks,
    verifiedDates,
    missingDates,
    eligibleForAutoOpenRecords: Boolean(finished && !isSimulated && realPublished.length > 0)
  }
}

/**
 * Deduplicate records across retries / skipped_duplicate / multiple batches referencing
 * the same (platform, accountId, postId). Keeps the most complete verified record.
 */
export function dedupePublishRecords(records) {
  const list = Array.isArray(records) ? records : []
  const byPublishedWork = new Map()
  const result = []

  const score = (r) => {
    let s = 0
    if (r.isPublished) s += 100
    if (r.shareUrlStatus === 'verified') s += 40
    if (r.dateStatus === 'verified') s += 20
    if (r.postId) s += 10
    if (r.lastLookupAt) s += 5
    return s
  }

  for (const r of list) {
    if (r.recordStatus === 'skipped_duplicate') {
      continue
    }
    if (r.isPublished && r.postId) {
      const key = `${r.platform}:${r.accountId}:${r.postId}`
      const existingIdx = byPublishedWork.get(key)
      if (existingIdx !== undefined) {
        const prev = result[existingIdx]
        if (score(r) > score(prev)) {
          result[existingIdx] = r
        }
        continue
      }
      byPublishedWork.set(key, result.length)
    }
    result.push(r)
  }
  return result
}

function cleanCell(v) {
  return String(v ?? '').replace(/[\r\n\t]+/g, ' ').trim()
}

export function formatRowCopyText(record) {
  const dateText = record.dateStatus === 'verified' ? record.publishedDate : '待获取'
  const urlText = record.shareUrlStatus === 'verified' ? record.shareUrl : '待获取'
  return [
    cleanCell(record.projectName || record.projectId),
    cleanCell(record.platformName || record.platform),
    cleanCell(record.accountLabel),
    cleanCell(record.title),
    cleanCell(dateText),
    cleanCell(urlText)
  ].join('\t')
}

export function formatBatchTsv(records, { includeHeader = true } = {}) {
  const rows = []
  if (includeHeader) {
    rows.push(['项目', '批次', '平台', '账号', '作品标题', '发文日期(北京时间)', '作品分享链接', '状态'].join('\t'))
  }
  for (const r of records || []) {
    const dateText = r.dateStatus === 'verified' ? r.publishedDate : (r.isPublished ? '待获取' : '—')
    const urlText = r.shareUrlStatus === 'verified' ? r.shareUrl : (r.isPublished ? '待获取' : '—')
    const statusText = r.followupNote ? `${r.recordStatusLabel}（${r.followupNote}）` : r.recordStatusLabel
    rows.push([
      cleanCell(r.projectName || r.projectId),
      cleanCell(r.jobId),
      cleanCell(r.platformName || r.platform),
      cleanCell(r.accountLabel),
      cleanCell(r.title),
      cleanCell(dateText),
      cleanCell(urlText),
      cleanCell(statusText)
    ].join('\t'))
  }
  return rows.join('\n')
}
