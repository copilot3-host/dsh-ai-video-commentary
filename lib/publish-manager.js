// Multi-platform publishing manager for AI智能视频解说-桌面版 (DUAN-13 + DUAN-14 + DUAN-15).
// Manages isolated per-account sessions across Douyin, WeChat Channels, Kuaishou, Xiaohongshu,
// strict StarMap vs Alias separation, DUAN-14 disallowed off-platform copy blocking,
// pre-publish confirmation tokens, duplicate-click guards, 7-state receipts
// (draft / awaiting_confirmation / submitted / under_review / published / failed / unknown),
// duplicate check before retry, cancellation, single-item retry, and restart recovery.
//
// Security invariant: NEVER store, echo, or log cookies, tokens, passwords, or raw session secrets.

import { spawn } from 'node:child_process'
import { createHash, randomUUID } from 'node:crypto'
import { existsSync, openSync, readSync, closeSync, statSync } from 'node:fs'
import { mkdir, readFile, rename, rm, stat, writeFile } from 'node:fs/promises'
import { basename, join, resolve } from 'node:path'
import {
  TITLE_SEARCH_CMD_RE,
  buildDefaultAliasComment,
  buildDefaultAliasTitle,
  computeEditionConfigHash,
  detectRealTitleLeak,
  mergeTaskRequirementsForPublish,
  normalizeEditionSettings,
  normalizeTaskRequirements,
  resolveLeftPromoBadge,
  stripEpisodeSuffix,
  validateAliasEdition,
  wrapBookTitle
} from './edition-helpers.js'
import {
  buildJobRecordSummary,
  deriveItemPublishRecord,
  toBeijingDateParts,
  validateShareUrl
} from './publish-records.js'
import {
  ACROSTIC_PRESETS,
  DEFAULT_TITLE_TOPIC,
  TEXT_REPLY_PRESETS,
  TRAFFIC_IMAGE_CATALOG,
  buildDefaultTrafficOptions,
  listTrafficImages,
  normalizeTrafficOptions,
  summarizeTrafficOptions,
  validateTrafficOptions
} from './traffic-options.js'
import {
  DOUYIN_ALIAS_LEAD_TOPIC,
  buildChannelsAliasContent,
  buildDouyinAliasContent
} from './publish-content.js'

export const RECEIPT_STATE_LABELS = {
  draft: '草稿',
  awaiting_confirmation: '待确认',
  submitted: '已提交',
  under_review: '审核中',
  published: '已发布',
  failed: '失败',
  unknown: '未知状态'
}

export const COMMENT_STEP_LABELS = {
  not_applicable: '不适用',
  pending: '待执行',
  running: '评论中',
  blocked_by_rule: '规则禁止',
  manual_only: '仅支持手动',
  waiting_publish_confirm: '未满足发布条件（不评论）',
  commented: '已评论',
  unknown: '状态不明（须查询）',
  failed: '评论失败',
  cancelled: '已取消'
}

export const COLLECTION_STEP_LABELS = {
  not_applicable: '不适用',
  pending: '待归入合集',
  selected: '已归入合集',
  manual_create_needed: '待合集管理创建/绑定',
  skipped: '未启用合集引流'
}

export const PIN_STEP_LABELS = {
  not_applicable: '不适用',
  pending: '待执行',
  running: '置顶核验中',
  blocked_by_rule: '规则禁止',
  manual_only: '仅支持手动',
  waiting_comment: '等待评论完成',
  pinned_verified: '已置顶（回读已核验）',
  commented_not_pinned: '已评论，未置顶',
  existing_pin_preserved: '已评论，未置顶（保留已有置顶）',
  unknown: '状态不明（须查询）',
  failed: '置顶失败',
  cancelled: '已取消'
}

export const PLATFORMS = [
  {
    id: 'douyin',
    name: '抖音',
    shortName: '抖音',
    creatorUrl: 'https://creator.douyin.com/creator-micro/content/upload',
    loginUrl: 'https://creator.douyin.com/creator-micro/home',
    manageUrl: 'https://creator.douyin.com/creator-micro/content/manage',
    integrated: true,
    modes: ['fill', 'draft', 'publish'],
    recommendedMode: 'fill',
    supportsStarmap: true,
    supportsAlias: true,
    aliasRuleStatus: 'sub_account_after_fanqie_check',
    statusLabel: '已接入（隔离浏览器网页点击上传 / 填表 / 草稿 / 发布）',
    integrationNote: '全程走独立浏览器打开官方创作者网页点击发布（不走 API）；支持上传、填表、AI声明、主号星图挂载、小号别名分流与回执核验',
    authConditions: '全程走官方网页点击发布（不走 API）：creator.douyin.com 本人扫码登录隔离会话，主号星图与小号别名严格分离',
    automationScope: '自动：登录/身份校验→上传→填表/AI声明→星图挂载(主号)→网页点击草稿/发布→回执查重→小号发布确认后评论与置顶核验；人工：扫码、安全验证、40+涉老复核、小号24h番茄回填',
    commentPolicy: 'allowed_after_task_check',
    pinPolicy: 'best_effort_verify',
    commentGuideUrl: 'https://creator.douyin.com/creator-micro/interactive/comment',
    supportsAutoComment: true,
    supportsAutoPin: true,
    commentPinNote: '抖音小号仅在番茄任务细则明文允许且作品确已发布取得标识后执行号主评论；因抖音普通号评论置顶功能已收紧/下线，置顶后须回读核验，无权限或失败将如实标为「已评论，未置顶」'
  },
  {
    id: 'channels',
    name: '微信视频号',
    shortName: '视频号',
    creatorUrl: 'https://channels.weixin.qq.com/platform/post/create',
    loginUrl: 'https://channels.weixin.qq.com/platform',
    manageUrl: 'https://channels.weixin.qq.com/platform/post/list',
    integrated: true,
    modes: ['fill', 'draft', 'publish'],
    recommendedMode: 'fill',
    supportsStarmap: false,
    supportsAlias: false,
    aliasRuleStatus: 'disallowed_offplatform',
    statusLabel: '已接入（隔离浏览器网页点击上传 / 填表 / 草稿 / 发表）',
    integrationNote: '与抖音一致，全程走独立浏览器打开视频号助手官方网页点击发布（不走 API）；禁止自动填入红果等站外导流话术',
    authConditions: '全程走官方网页点击发布（不走 API）：channels.weixin.qq.com 个人号/认证号及运营者微信扫码登录隔离会话',
    automationScope: '自动：登录/身份校验→上传→短标题/描述/话题/封面→网页点击保存草稿或发表→回执查重；人工：微信扫码、安全验证、原创协议/资质补办、合规评论手动置顶',
    commentPolicy: 'rule_prohibited_offplatform',
    pinPolicy: 'manual_only',
    commentGuideUrl: 'https://channels.weixin.qq.com/platform/comment',
    supportsAutoComment: false,
    supportsAutoPin: false,
    commentPinNote: '《视频号运营规范》4.8.2/4.3 与《常见违规内容概览》1.5 限制站外口令导流与未经许可自动评论；默认禁止站外导流评论，合规内容需在视频号助手/微信端手动评论并置顶'
  },
  {
    id: 'kuaishou',
    name: '快手',
    shortName: '快手',
    creatorUrl: 'https://cp.kuaishou.com/article/publish/video?tabType=1',
    loginUrl: 'https://cp.kuaishou.com/profile',
    manageUrl: 'https://cp.kuaishou.com/article/manage/video',
    integrated: true,
    modes: ['fill', 'draft', 'publish'],
    recommendedMode: 'fill',
    supportsStarmap: false,
    supportsAlias: false,
    aliasRuleStatus: 'disallowed_offplatform',
    statusLabel: '已接入（隔离浏览器网页点击上传 / 填表 / 草稿 / 发布）',
    integrationNote: '与抖音一致，全程走独立浏览器打开快手创作者官方网页点击发布（不走 API）；禁止自动填入站外导流话术',
    authConditions: '全程走官方网页点击发布（不走 API）：cp.kuaishou.com 普通/企业号本人扫码登录隔离会话',
    automationScope: '自动：登录/身份校验→上传→作品描述/话题/封面/声明→网页点击存草稿或发布→回执查重；人工：扫码、滑块/短信验证、磁力聚星组件挂载、合规评论手动置顶',
    commentPolicy: 'rule_prohibited_offplatform',
    pinPolicy: 'manual_only',
    commentGuideUrl: 'https://cp.kuaishou.com/article/manage/comment',
    supportsAutoComment: false,
    supportsAutoPin: false,
    commentPinNote: '《快手社区管理规范》六.二.6 与《评论规范》明禁评论区站外导流（触发后评论仅自己可见）；默认禁止站外导流评论，合规内容引导至作品管理页本人手动操作'
  },
  {
    id: 'xiaohongshu',
    name: '小红书',
    shortName: '小红书',
    creatorUrl: 'https://creator.xiaohongshu.com/publish/publish',
    loginUrl: 'https://creator.xiaohongshu.com/new/home',
    manageUrl: 'https://creator.xiaohongshu.com/creator/post',
    integrated: true,
    modes: ['fill', 'draft', 'publish'],
    recommendedMode: 'fill',
    supportsStarmap: false,
    supportsAlias: false,
    aliasRuleStatus: 'disallowed_offplatform',
    statusLabel: '已接入（隔离浏览器网页点击上传 / 填表 / 暂存 / 发布）',
    integrationNote: '与抖音一致，全程走独立浏览器打开小红书创作服务平台官方网页点击发布（不走 API）；遇风控弹窗即停绝不绕过',
    authConditions: '全程走官方网页点击发布（不走 API）：creator.xiaohongshu.com 手机端扫码登录隔离会话，支持网页点击暂存或发布',
    automationScope: '自动：登录/身份校验→切视频Tab→上传→标题(≤20字)/正文/话题/封面→网页点击暂存离开或发布→回执查重；人工：扫码、风控验证、蒲公英报备、App端手动置顶',
    commentPolicy: 'rule_prohibited_offplatform',
    pinPolicy: 'manual_app_only',
    commentGuideUrl: 'https://creator.xiaohongshu.com/creator/comment',
    supportsAutoComment: false,
    supportsAutoPin: false,
    commentPinNote: '《小红书社区公约》与《交易导流违规管理细则》严禁第三方 App 搜索导流与矩阵协同，且评论置顶仅手机 App 端支持并有账号门槛；默认禁止站外导流评论，合规内容仅提供手动引导'
  }
]

const PLATFORM_MAP = new Map(PLATFORMS.map((p) => [p.id, p]))
const ALLOWED_ROLES = new Set(['main_starmap', 'alias_promo', 'normal'])
const ALLOWED_PROMOS = new Set(['starmap', 'alias', 'none'])
const ALLOWED_MODES = new Set(['fill', 'draft', 'publish'])
const ALLOWED_AUTH_STATUS = new Set([
  'unauthorized', 'logged_in', 'expired', 'needs_verification', 'identity_mismatch', 'sandbox_logged_in'
])
const RETRYABLE_STATUSES = new Set([
  'failed', 'login_expired', 'identity_mismatch', 'starmap_attach_failed', 'qualification_missing',
  'cancelled', 'interrupted', 'filled_awaiting_submit', 'awaiting_confirmation', 'needs_manual_verification',
  'submitted_unverified', 'unknown', 'comment_failed', 'commented_not_pinned', 'comment_unverified', 'pin_unverified'
])
const ACTIVE_OR_DONE_FOR_DEDUPE = new Set([
  'queued', 'running', 'submitted', 'under_review', 'published',
  'comment_failed', 'commented_not_pinned', 'comment_unverified', 'pin_unverified'
])
const UNVERIFIED_HISTORY_FOR_WARN = new Set([
  'submitted_unverified', 'unknown', 'needs_manual_verification'
])

const SENSITIVE_KEY_RE = /(cookie|token|secret|password|passwd|authorization|session_?id|storage_?state|credential|access_?key|refresh_?key)/i
const SENSITIVE_VALUE_RE = /(?:authorization\s*[:=]\s*bearer\s+[^\s,;]+|(?<![A-Za-z0-9_])(cookie|sessionid|access_token|refresh_token|auth_token|csrf_token|token|authorization|password|passwd|secret)\s*[:=]\s*[^\s,;&]+|bearer\s+[A-Za-z0-9._~+/=-]+)/gi

// DUAN-14 / DUAN-15: Disallowed off-platform diversion phrases (never auto-filled into Channels/Kuaishou/XHS or Douyin StarMap)
const DISALLOWED_OFFPLATFORM_PATTERNS = [
  { label: '红果站外导流词', re: /红果短剧|打开红果|去红果|红果\s*app|红果搜|红果看/i },
  { label: '番茄站外导流词', re: /番茄短剧|打开番茄|去番茄搜/i },
  { label: '站外搜别名/口令引导', re: /搜别名|搜索别名|口令码|复制口令|去.{1,6}搜|评论区置顶看|看置顶评论/i },
  { label: '私域/第三方联系方式引导', re: /加微信|加\s*v\b|vx[:：]?\s*[a-z0-9_-]{3,}|私信领全集|二维码看全集|站外看全集/i }
]

export function detectDisallowedOffplatformCopy(texts) {
  const combined = (Array.isArray(texts) ? texts : [texts]).map((t) => String(t || '')).join('\n')
  const hits = []
  for (const { label, re } of DISALLOWED_OFFPLATFORM_PATTERNS) {
    const m = combined.match(re)
    if (m) hits.push(`${label}（命中「${m[0]}」）`)
  }
  return hits
}

export function sanitizeText(input) {
  return String(input ?? '').replace(SENSITIVE_VALUE_RE, (m) => {
    const idx = m.search(/[:=\s]/)
    return idx > 0 ? `${m.slice(0, idx)}=[REDACTED]` : '[REDACTED]'
  })
}

export function stripSensitiveKeys(value) {
  if (Array.isArray(value)) return value.map(stripSensitiveKeys)
  if (!value || typeof value !== 'object') return typeof value === 'string' ? sanitizeText(value) : value
  const out = {}
  for (const [k, v] of Object.entries(value)) {
    if (SENSITIVE_KEY_RE.test(k)) continue
    out[k] = stripSensitiveKeys(v)
  }
  return out
}

function makeHttpError(status, message, details = null) {
  const err = new Error(message)
  err.status = status
  if (details) err.details = details
  return err
}

function safeId(raw, prefix = 'id') {
  const cleaned = String(raw || '').replace(/[^a-zA-Z0-9_-]/g, '').slice(0, 48)
  return cleaned || `${prefix}-${randomUUID().slice(0, 8)}`
}

function validateLoopbackBaseUrl(rawUrl) {
  const raw = String(rawUrl || '').trim().replace(/\/+$/, '')
  if (!raw) return ''
  try {
    const parsed = new URL(raw)
    if ((parsed.protocol === 'http:' || parsed.protocol === 'https:') && (parsed.hostname === '127.0.0.1' || parsed.hostname === 'localhost')) {
      return raw
    }
  } catch { /* invalid */ }
  throw makeHttpError(400, '出于安全限制，mockBaseUrl 仅允许本地回环模拟服务（127.0.0.1 / localhost）')
}

function normalizeReceiptState(kind, explicitState) {
  if (explicitState && RECEIPT_STATE_LABELS[explicitState]) return explicitState
  switch (kind) {
    case 'draft':
      return 'draft'
    case 'filled_awaiting_submit':
    case 'awaiting_confirmation':
    case 'needs_manual_verification':
    case 'qualification_missing':
      return 'awaiting_confirmation'
    case 'submitted':
      return 'submitted'
    case 'under_review':
      return 'under_review'
    case 'published':
      return 'published'
    case 'submitted_unverified':
    case 'unknown':
      return 'unknown'
    default:
      return 'failed'
  }
}

function makeReceipt(plat, fields = {}) {
  const kind = fields.kind || 'failed'
  const receiptState = normalizeReceiptState(kind, fields.receiptState)
  return {
    receiptState,
    receiptStateLabel: RECEIPT_STATE_LABELS[receiptState] || receiptState,
    kind,
    simulated: !!fields.simulated,
    stageReached: fields.stageReached || '',
    stoppedAtStep: fields.stoppedAtStep || '',
    unfinishedSteps: Array.isArray(fields.unfinishedSteps) ? fields.unfinishedSteps : [],
    officialResumeUrl: fields.officialResumeUrl || plat?.creatorUrl || '',
    resumeHint: fields.resumeHint || '',
    postId: fields.postId || '',
    publishedUrl: fields.publishedUrl || '',
    publishedAt: fields.publishedAt || '',
    publishedDate: fields.publishedDate || '',
    publishedTimeText: fields.publishedTimeText || '',
    dateSource: fields.dateSource || '',
    dateReason: fields.dateReason || '',
    shareUrl: fields.shareUrl || '',
    shareUrlSource: fields.shareUrlSource || '',
    shareUrlReason: fields.shareUrlReason || '',
    rejectedCandidateUrl: fields.rejectedCandidateUrl || '',
    screenshot: fields.screenshot || '',
    aiDeclared: !!fields.aiDeclared,
    coverUploaded: !!fields.coverUploaded,
    starmapAttached: fields.starmapAttached || '',
    collectionStatus: fields.collectionStatus || '',
    collectionName: fields.collectionName || '',
    collectionMessage: fields.collectionMessage || '',
    needsDuplicateCheck: fields.needsDuplicateCheck !== undefined ? !!fields.needsDuplicateCheck : (receiptState === 'unknown'),
    duplicateOf: fields.duplicateOf || null,
    verifiedAt: fields.verifiedAt || new Date().toISOString(),
    summary: fields.summary || ''
  }
}

const _writeChains = new Map()

async function writeJsonAtomic(filePath, data) {
  const key = resolve(filePath)
  const prev = _writeChains.get(key) || Promise.resolve()
  const next = prev.catch(() => null).then(async () => {
    const dir = resolve(filePath, '..')
    await mkdir(dir, { recursive: true })
    const payload = JSON.stringify(stripSensitiveKeys(data), null, 2)
    const tmp = `${filePath}.${process.pid}.${Date.now()}.${Math.random().toString(16).slice(2, 6)}.tmp`
    await writeFile(tmp, payload, 'utf8')
    let lastErr = null
    for (let attempt = 0; attempt < 5; attempt += 1) {
      try {
        await rename(tmp, filePath)
        return
      } catch (err) {
        lastErr = err
        if (err && (err.code === 'EPERM' || err.code === 'EBUSY' || err.code === 'EACCES')) {
          await new Promise((r) => setTimeout(r, 25 * (attempt + 1)))
          continue
        }
        break
      }
    }
    try {
      await writeFile(filePath, payload, 'utf8')
      await rm(tmp, { force: true }).catch(() => null)
    } catch {
      await rm(tmp, { force: true }).catch(() => null)
      throw lastErr
    }
  })
  _writeChains.set(key, next)
  return next
}

async function readJsonSafe(filePath, fallback) {
  try {
    if (!existsSync(filePath)) return fallback
    return JSON.parse(await readFile(filePath, 'utf8'))
  } catch {
    return fallback
  }
}

export function computeVideoFingerprint(filePath) {
  const st = statSync(filePath)
  const hash = createHash('sha256')
  hash.update(`size:${st.size}:mtime:${Math.floor(st.mtimeMs)}`)
  const chunkSize = 65536
  const buf = Buffer.alloc(Math.min(chunkSize, Math.max(1, st.size)))
  const fd = openSync(filePath, 'r')
  try {
    const headBytes = readSync(fd, buf, 0, buf.length, 0)
    hash.update(buf.subarray(0, headBytes))
    if (st.size > chunkSize) {
      const tailBytes = readSync(fd, buf, 0, buf.length, Math.max(0, st.size - buf.length))
      hash.update(buf.subarray(0, tailBytes))
    }
  } finally {
    closeSync(fd)
  }
  return hash.digest('hex').slice(0, 24)
}

export function buildDedupeKey({ projectId, videoFingerprint, platform, accountId, promotionType, taskName, mode }) {
  const raw = [
    String(projectId || ''),
    String(videoFingerprint || ''),
    String(platform || ''),
    String(accountId || ''),
    String(promotionType || 'none'),
    String(taskName || '').trim().toLowerCase(),
    String(mode || 'fill')
  ].join('|')
  return createHash('sha256').update(raw).digest('hex').slice(0, 20)
}

export function createPublishManager({ dataRoot, pkgDir, resolvePython, getProject, logger = {} }) {
  const rootDir = join(dataRoot, 'publish')
  const accountsFile = join(rootDir, 'accounts.json')
  const jobsFile = join(rootDir, 'jobs.json')
  const confirmationsFile = join(rootDir, 'confirmations.json')
  const profilesRoot = join(rootDir, 'profiles')
  const runsRoot = join(rootDir, 'runs')
  const douyinScript = join(pkgDir, 'douyin-publisher', 'publish_video.py')
  const multiPlatformScript = join(pkgDir, 'lib', 'multi_platform_publisher.py')
  const platformAuthScript = join(pkgDir, 'lib', 'platform_auth.py')
  const tmpDir = join(pkgDir, '.publish-tmp')

  // In-memory state (hydrated lazily via _ensureLoaded)
  let loaded = false
  let loadPromise = null
  let accounts = []
  let jobs = []
  let confirmations = { videos: {}, handles: {} }
  const activeRunners = new Map() // jobId -> { cancelled, cancelItemIds: Set, currentChild, currentItemId }
  const activeQueues = new Set()
  const inFlightConfirmTokens = new Set() // prevents rapid duplicate clicks creating 2 jobs
  const inFlightRetryKeys = new Set() // prevents rapid duplicate retry clicks
  const inFlightRecordLookupKeys = new Set() // prevents concurrent read-only record lookups on same item

  function profileDirFor(platform, accountId) {
    return join(profilesRoot, safeId(platform, 'p'), safeId(accountId, 'acc'))
  }

  async function _saveAccounts() {
    await writeJsonAtomic(accountsFile, { version: 2, updatedAt: new Date().toISOString(), accounts })
  }

  async function _saveJobs() {
    await writeJsonAtomic(jobsFile, { version: 2, updatedAt: new Date().toISOString(), jobs })
  }

  async function _saveConfirmations() {
    const now = Date.now()
    for (const [tok, meta] of Object.entries(confirmations.handles || {})) {
      if (!meta || now - Number(meta.createdAtMs || 0) > 30 * 60 * 1000) {
        delete confirmations.handles[tok]
      }
    }
    await writeJsonAtomic(confirmationsFile, confirmations)
  }

  async function _ensureLoaded() {
    if (loaded) return
    if (loadPromise) return loadPromise
    loadPromise = (async () => {
      await mkdir(profilesRoot, { recursive: true })
      await mkdir(runsRoot, { recursive: true })

      const accDoc = await readJsonSafe(accountsFile, { accounts: [] })
      accounts = Array.isArray(accDoc?.accounts) ? accDoc.accounts : []

      const confDoc = await readJsonSafe(confirmationsFile, { videos: {}, handles: {} })
      confirmations = {
        videos: confDoc?.videos && typeof confDoc.videos === 'object' ? confDoc.videos : {},
        handles: confDoc?.handles && typeof confDoc.handles === 'object' ? confDoc.handles : {}
      }

      const jobDoc = await readJsonSafe(jobsFile, { jobs: [] })
      jobs = Array.isArray(jobDoc?.jobs) ? jobDoc.jobs : []

      // Restart recovery: preserve exact stage; submitting -> unknown & needsDuplicateCheck;
      // commenting / pinning -> preserve published postId & commentId, require query before retry (never double publish/comment)
      let recovered = false
      const nowIso = new Date().toISOString()
      for (const job of jobs) {
        let jobTouched = false
        for (const item of job.items || []) {
          if (item.status === 'running' || item.status === 'queued') {
            const plat = PLATFORM_MAP.get(item.platform)
            const stg = item.stage || item.status
            const wasSubmitting = stg === 'submitting' || stg === 'verifying_receipt'
            const wasCommenting = stg === 'commenting'
            const wasPinning = stg === 'pinning' || stg === 'verifying_pin'
            item.interruptedStage = stg
            item.needsDuplicateCheck = wasSubmitting
            item.needsCommentCheck = wasCommenting || wasPinning
            if (wasPinning && item.steps?.publish?.state === 'published' && item.steps?.comment?.commentId) {
              item.resumeAction = 'pin_only'
            } else if ((wasCommenting || wasPinning) && item.steps?.publish?.state === 'published' && item.steps?.publish?.postId) {
              item.resumeAction = 'comment_and_pin'
            }
            item.status = 'interrupted'
            item.stage = 'stopped'
            item.errorCode = 'process_restarted'
            item.errorMessage = wasSubmitting
              ? '服务重启时该账号正处于提交/回执阶段（状态未知），请先查重确认未重复发布后再恢复'
              : wasCommenting
                ? '服务重启时作品已发布、正处于发表号主评论阶段（状态未知），请先查询评论状态确认未重复评论后再恢复'
                : wasPinning
                  ? '服务重启时作品与评论已就绪、正处于置顶核验阶段，请先查询置顶状态后仅补置顶（不重复发布或评论）'
                  : '服务重启导致队列中断（尚未触发最终提交），可安全一键恢复继续'
            if (wasCommenting && item.steps?.comment) {
              item.steps.comment.state = 'unknown'
              item.steps.comment.reason = item.errorMessage
            }
            if (wasPinning && item.steps?.pin) {
              item.steps.pin.state = 'unknown'
              item.steps.pin.reason = item.errorMessage
            }
            if (!wasCommenting && !wasPinning) {
              item.receipt = makeReceipt(plat, {
                receiptState: wasSubmitting ? 'unknown' : 'failed',
                kind: 'interrupted',
                simulated: !!job.dryRun,
                stageReached: item.interruptedStage,
                stoppedAtStep: `进程重启中断（${item.interruptedStage}）`,
                unfinishedSteps: wasSubmitting
                  ? ['先点击「查重」或到官方作品管理页确认是否已提交', '确认未重复后恢复执行']
                  : ['点击「重启恢复继续」重新执行'],
                officialResumeUrl: plat?.manageUrl || plat?.creatorUrl || '',
                resumeHint: item.errorMessage,
                needsDuplicateCheck: wasSubmitting,
                summary: item.errorMessage
              })
            }
            item.updatedAt = nowIso
            item.logs = [...(item.logs || []).slice(-39), `[${nowIso}] 检测到服务重启，任务从 ${item.interruptedStage} 转入中断待恢复状态`]
            jobTouched = true
            recovered = true
          }
        }
        if (jobTouched) {
          _recomputeJobSummary(job)
          job.updatedAt = nowIso
        } else {
          _refreshJobPublishRecords(job)
        }
      }
      if (recovered) {
        await _saveJobs()
      }
      loaded = true
    })().finally(() => {
      loadPromise = null
    })
    return loadPromise
  }

  function _refreshJobPublishRecords(job) {
    if (!job || !Array.isArray(job.items)) return
    for (const item of job.items) {
      item.publishRecord = deriveItemPublishRecord(job, item)
    }
    job.recordSummary = buildJobRecordSummary(job)
  }

  function _recomputeJobSummary(job) {
    const items = job.items || []
    const counts = {
      total: items.length,
      queued: 0,
      running: 0,
      draft: 0,
      awaitingConfirmation: 0,
      filled: 0,
      submitted: 0,
      underReview: 0,
      published: 0,
      commentedNotPinned: 0,
      commentFailed: 0,
      notIntegrated: 0,
      failed: 0,
      unknown: 0,
      cancelled: 0,
      interrupted: 0,
      skippedDuplicate: 0,
      needsAttention: 0
    }
    for (const item of items) {
      if (item.status === 'queued') counts.queued += 1
      else if (item.status === 'running') counts.running += 1
      else if (item.status === 'draft') counts.draft += 1
      else if (item.status === 'published') counts.published += 1
      else if (item.status === 'under_review') counts.underReview += 1
      else if (item.status === 'submitted') counts.submitted += 1
      else if (item.status === 'commented_not_pinned') {
        counts.commentedNotPinned += 1
        counts.needsAttention += 1
      } else if (item.status === 'comment_failed') {
        counts.commentFailed += 1
        counts.needsAttention += 1
      } else if (item.status === 'comment_unverified' || item.status === 'pin_unverified') {
        counts.unknown += 1
        counts.needsAttention += 1
      } else if (item.status === 'filled_awaiting_submit' || item.status === 'awaiting_confirmation') {
        counts.filled += 1
        counts.awaitingConfirmation += 1
      } else if (item.status === 'needs_manual_verification' || item.status === 'qualification_missing') {
        counts.awaitingConfirmation += 1
        counts.needsAttention += 1
      } else if (item.status === 'submitted_unverified' || item.status === 'unknown') {
        counts.unknown += 1
        counts.needsAttention += 1
      } else if (item.status === 'not_integrated') counts.notIntegrated += 1
      else if (item.status === 'cancelled') counts.cancelled += 1
      else if (item.status === 'interrupted') counts.interrupted += 1
      else if (item.status === 'skipped_duplicate') counts.skippedDuplicate += 1
      else counts.failed += 1
    }
    job.counts = counts
    const succeededCount = counts.published + counts.underReview + counts.submitted + counts.draft + counts.filled + counts.commentedNotPinned
    if (counts.running > 0 || counts.queued > 0) {
      job.status = 'running'
    } else if (counts.interrupted > 0) {
      job.status = 'interrupted'
    } else if (counts.cancelled === counts.total && counts.total > 0) {
      job.status = 'cancelled'
    } else if (counts.failed > 0 || counts.needsAttention > 0 || counts.notIntegrated > 0) {
      job.status = succeededCount > 0 ? 'partial' : 'completed_with_issues'
    } else {
      job.status = 'completed'
    }
    if (job.status !== 'running' && !job.finishedAt) {
      job.finishedAt = new Date().toISOString()
    } else if (job.status === 'running') {
      job.finishedAt = null
    }
    _refreshJobPublishRecords(job)
  }

  function _normalizeAccountRole(platform, rawRole) {
    const defaultRole = platform === 'douyin' ? 'alias_promo' : 'normal'
    const role = ALLOWED_ROLES.has(rawRole) ? rawRole : defaultRole
    if (platform !== 'douyin' && role === 'main_starmap') return 'normal'
    return role
  }

  function _defaultPromoFor(platform, role, starmapEligible) {
    if (platform === 'douyin' && role === 'main_starmap' && starmapEligible) return 'starmap'
    if (platform === 'douyin' && role === 'alias_promo') return 'alias'
    // DUAN-14: Channels / Kuaishou / Xiaohongshu default to compliant in-platform publishing ('none')
    return 'none'
  }

  function _accountPublicView(acc) {
    const plat = PLATFORM_MAP.get(acc.platform)
    const starmapEligible = acc.platform === 'douyin' && acc.role === 'main_starmap' ? !!acc.starmapEligible : false
    return {
      id: acc.id,
      platform: acc.platform,
      platformName: plat?.name || acc.platform,
      platformIntegrated: !!plat?.integrated,
      label: acc.label,
      role: acc.role,
      expectedIdentity: acc.expectedIdentity || '',
      verifiedIdentity: acc.verifiedIdentity || '',
      starmapEligible,
      allowAutoSubmit: acc.allowAutoSubmit !== false,
      defaultPromotionType: acc.defaultPromotionType || _defaultPromoFor(acc.platform, acc.role, starmapEligible),
      defaultTaskName: acc.defaultTaskName || '',
      defaultTaskAuthorized: !!acc.defaultTaskAuthorized,
      notes: acc.notes || '',
      authStatus: acc.authStatus || 'unauthorized',
      lastAuthCheckAt: acc.lastAuthCheckAt || null,
      lastAuthMessage: acc.lastAuthMessage || '',
      profileKey: `${acc.platform}/${acc.id}`,
      sandbox: !!acc.sandbox,
      sandboxBehavior: acc.sandboxBehavior || null,
      createdAt: acc.createdAt,
      updatedAt: acc.updatedAt
    }
  }

  async function listPlatforms() {
    await _ensureLoaded()
    return PLATFORMS.map((p) => ({
      ...p,
      accountCount: accounts.filter((a) => a.platform === p.id).length
    }))
  }

  async function listAccounts() {
    await _ensureLoaded()
    return accounts.map(_accountPublicView)
  }

  async function createAccount(rawInput) {
    await _ensureLoaded()
    const input = stripSensitiveKeys(rawInput || {})
    const platform = String(input.platform || '').trim()
    if (!PLATFORM_MAP.has(platform)) {
      throw makeHttpError(400, `不支持的平台：${platform}`)
    }
    const label = String(input.label || '').trim().slice(0, 40)
    if (!label) {
      throw makeHttpError(400, '请填写账号备注名称')
    }
    const role = _normalizeAccountRole(platform, String(input.role || '').trim())
    const starmapEligible = platform === 'douyin' && role === 'main_starmap' ? !!input.starmapEligible : false
    let defaultPromotionType = ALLOWED_PROMOS.has(input.defaultPromotionType)
      ? input.defaultPromotionType
      : _defaultPromoFor(platform, role, starmapEligible)
    if (platform !== 'douyin' && defaultPromotionType === 'starmap') {
      defaultPromotionType = 'none'
    }

    const id = `${platform}-${Date.now().toString(36)}-${randomUUID().slice(0, 6)}`
    const now = new Date().toISOString()
    const sandbox = !!input.sandbox
    const initialAuth = sandbox && ALLOWED_AUTH_STATUS.has(input.authStatus)
      ? input.authStatus
      : (sandbox ? 'sandbox_logged_in' : 'unauthorized')

    const account = {
      id,
      platform,
      label,
      role,
      expectedIdentity: String(input.expectedIdentity || '').trim().slice(0, 48),
      verifiedIdentity: sandbox ? String(input.verifiedIdentity ?? input.expectedIdentity ?? label).trim().slice(0, 48) : '',
      starmapEligible,
      allowAutoSubmit: input.allowAutoSubmit !== false,
      defaultPromotionType,
      defaultTaskName: String(input.defaultTaskName || '').trim().slice(0, 60),
      defaultTaskAuthorized: !!input.defaultTaskAuthorized,
      notes: String(input.notes || '').trim().slice(0, 160),
      authStatus: initialAuth,
      lastAuthCheckAt: sandbox ? now : null,
      lastAuthMessage: sandbox ? '沙箱模拟账号（不触发真实发片）' : '新增账号，尚未扫码授权',
      sandbox,
      sandboxBehavior: sandbox && input.sandboxBehavior ? stripSensitiveKeys(input.sandboxBehavior) : null,
      createdAt: now,
      updatedAt: now
    }

    await mkdir(profileDirFor(platform, id), { recursive: true })
    accounts.push(account)
    await _saveAccounts()
    return _accountPublicView(account)
  }

  async function updateAccount(accountId, rawPatch) {
    await _ensureLoaded()
    const acc = accounts.find((a) => a.id === accountId)
    if (!acc) throw makeHttpError(404, '账号不存在')
    const patch = stripSensitiveKeys(rawPatch || {})

    if (patch.label !== undefined) {
      const label = String(patch.label).trim().slice(0, 40)
      if (!label) throw makeHttpError(400, '账号备注不能为空')
      acc.label = label
    }
    if (patch.role !== undefined) {
      acc.role = _normalizeAccountRole(acc.platform, String(patch.role).trim())
    }
    if (patch.expectedIdentity !== undefined) {
      acc.expectedIdentity = String(patch.expectedIdentity).trim().slice(0, 48)
    }
    if (patch.starmapEligible !== undefined) {
      acc.starmapEligible = acc.platform === 'douyin' && acc.role === 'main_starmap' ? !!patch.starmapEligible : false
    } else if (acc.platform !== 'douyin' || acc.role !== 'main_starmap') {
      acc.starmapEligible = false
    }
    if (patch.allowAutoSubmit !== undefined) {
      acc.allowAutoSubmit = !!patch.allowAutoSubmit
    }
    if (patch.defaultPromotionType !== undefined && ALLOWED_PROMOS.has(patch.defaultPromotionType)) {
      acc.defaultPromotionType = (acc.platform !== 'douyin' || acc.role !== 'main_starmap') && patch.defaultPromotionType === 'starmap'
        ? 'none'
        : patch.defaultPromotionType
    }
    if (patch.defaultTaskName !== undefined) {
      acc.defaultTaskName = String(patch.defaultTaskName).trim().slice(0, 60)
    }
    if (patch.defaultTaskAuthorized !== undefined) {
      acc.defaultTaskAuthorized = !!patch.defaultTaskAuthorized
    }
    if (patch.notes !== undefined) {
      acc.notes = String(patch.notes).trim().slice(0, 160)
    }
    if (acc.sandbox) {
      if (patch.authStatus && ALLOWED_AUTH_STATUS.has(patch.authStatus)) {
        acc.authStatus = patch.authStatus
      }
      if (patch.verifiedIdentity !== undefined) {
        acc.verifiedIdentity = String(patch.verifiedIdentity).trim().slice(0, 48)
      }
      if (patch.sandboxBehavior !== undefined) {
        acc.sandboxBehavior = patch.sandboxBehavior ? stripSensitiveKeys(patch.sandboxBehavior) : null
      }
    }
    acc.updatedAt = new Date().toISOString()
    await _saveAccounts()
    return _accountPublicView(acc)
  }

  async function deleteAccount(accountId, { removeLocalSession = false } = {}) {
    await _ensureLoaded()
    const idx = accounts.findIndex((a) => a.id === accountId)
    if (idx < 0) throw makeHttpError(404, '账号不存在')
    const [removed] = accounts.splice(idx, 1)
    await _saveAccounts()

    let cleanedSession = false
    if (removeLocalSession) {
      const targetProfile = profileDirFor(removed.platform, removed.id)
      if (resolve(targetProfile).startsWith(resolve(profilesRoot))) {
        await rm(targetProfile, { recursive: true, force: true }).catch(() => null)
        cleanedSession = true
      }
    }
    return {
      ok: true,
      removedId: removed.id,
      deletedLocalOnly: true,
      cleanedLocalSession: cleanedSession,
      message: '已解除本地账号关联（未影响平台真实账号及历史成片）'
    }
  }

  function _publisherScriptFor(platform) {
    if (platform === 'douyin') return douyinScript
    if (existsSync(multiPlatformScript)) return multiPlatformScript
    return platformAuthScript
  }

  async function _runAuthScript(acc, action, { headless = true, mockBaseUrl = '' } = {}) {
    const profileDir = profileDirFor(acc.platform, acc.id)
    await mkdir(profileDir, { recursive: true })
    await mkdir(tmpDir, { recursive: true }).catch(() => null)
    const python = resolvePython()
    const isDouyin = acc.platform === 'douyin'
    const script = _publisherScriptFor(acc.platform)
    if (!existsSync(script)) {
      throw makeHttpError(500, `找不到授权脚本：${basename(script)}`)
    }
    const safeBase = mockBaseUrl ? validateLoopbackBaseUrl(mockBaseUrl) : ''
    const args = isDouyin
      ? [
          script,
          '--action', action,
          '--profile-dir', profileDir,
          '--account-id', acc.id,
          ...(acc.expectedIdentity ? ['--expected-identity', acc.expectedIdentity] : []),
          ...(headless && action === 'auth-check' ? ['--headless'] : []),
          ...(safeBase ? ['--base-url', safeBase] : []),
          '--json-events'
        ]
      : [
          script,
          '--platform', acc.platform,
          '--action', action,
          '--profile-dir', profileDir,
          '--account-id', acc.id,
          ...(acc.expectedIdentity ? ['--expected-identity', acc.expectedIdentity] : []),
          ...(headless && action === 'auth-check' ? ['--headless'] : []),
          ...(safeBase ? ['--base-url', safeBase] : []),
          '--json-events'
        ]

    return new Promise((resolvePromise) => {
      const child = spawn(python, args, {
        cwd: resolve(script, '..'),
        env: { ...process.env, TEMP: tmpDir, TMP: tmpDir, PYTHONIOENCODING: 'utf-8' },
        stdio: ['ignore', 'pipe', 'pipe'],
        windowsHide: action === 'auth-check' && headless
      })
      let lastAuthEvent = null
      let stderrTail = ''
      let buf = ''
      const onChunk = (chunk) => {
        buf += chunk.toString('utf8')
        const lines = buf.split(/\r?\n/)
        buf = lines.pop() || ''
        for (const line of lines) {
          if (line.startsWith('@@PUBLISH_EVENT@@ ')) {
            try {
              const ev = JSON.parse(line.slice('@@PUBLISH_EVENT@@ '.length))
              if (ev.type === 'auth') lastAuthEvent = ev
            } catch { /* ignore */ }
          }
        }
      }
      child.stdout.on('data', onChunk)
      child.stderr.on('data', (c) => { stderrTail = sanitizeText((stderrTail + c.toString('utf8')).slice(-800)) })
      const timer = setTimeout(() => {
        try { child.kill() } catch { /* ignore */ }
      }, action === 'login' ? 320000 : 90000)

      child.on('close', (code) => {
        clearTimeout(timer)
        resolvePromise({ code: code ?? 1, event: lastAuthEvent, stderr: stderrTail })
      })
      child.on('error', (err) => {
        clearTimeout(timer)
        resolvePromise({ code: 1, event: null, stderr: sanitizeText(err.message) })
      })
    })
  }

  async function checkAccountAuth(accountId, options = {}) {
    await _ensureLoaded()
    const acc = accounts.find((a) => a.id === accountId)
    if (!acc) throw makeHttpError(404, '账号不存在')
    const now = new Date().toISOString()

    if ((acc.sandbox || options.sandbox) && !options.mockBaseUrl) {
      const beh = acc.sandboxBehavior || {}
      if (beh.forceAuthStatus && ALLOWED_AUTH_STATUS.has(beh.forceAuthStatus)) {
        acc.authStatus = beh.forceAuthStatus
      }
      if (beh.detectedIdentity !== undefined) {
        acc.verifiedIdentity = String(beh.detectedIdentity || '')
      }
      if (acc.expectedIdentity && acc.verifiedIdentity && !acc.verifiedIdentity.toLowerCase().includes(acc.expectedIdentity.toLowerCase()) && !acc.expectedIdentity.toLowerCase().includes(acc.verifiedIdentity.toLowerCase())) {
        acc.authStatus = 'identity_mismatch'
        acc.lastAuthMessage = `沙箱检测到身份不匹配：期望「${acc.expectedIdentity}」，实际「${acc.verifiedIdentity}」`
      } else if (acc.authStatus === 'expired') {
        acc.lastAuthMessage = '沙箱登录态已过期，请重新授权'
      } else if (acc.authStatus === 'needs_verification') {
        acc.lastAuthMessage = '沙箱触发平台人机验证，需本人完成'
      } else if (acc.authStatus === 'unauthorized') {
        acc.lastAuthMessage = '沙箱账号尚未授权'
      } else {
        acc.authStatus = 'sandbox_logged_in'
        acc.verifiedIdentity = acc.verifiedIdentity || acc.expectedIdentity || acc.label
        acc.lastAuthMessage = `沙箱会话有效（身份：${acc.verifiedIdentity}）`
      }
      acc.lastAuthCheckAt = now
      acc.updatedAt = now
      await _saveAccounts()
      return { ok: acc.authStatus === 'sandbox_logged_in', account: _accountPublicView(acc) }
    }

    const res = await _runAuthScript(acc, 'auth-check', {
      headless: options.headless !== false,
      mockBaseUrl: options.mockBaseUrl || ''
    })
    acc.lastAuthCheckAt = now
    acc.updatedAt = now
    if (res.code === 0 && res.event?.loggedIn) {
      acc.authStatus = 'logged_in'
      if (res.event.detectedIdentity) acc.verifiedIdentity = res.event.detectedIdentity
      acc.lastAuthMessage = sanitizeText(res.event.message || '登录态有效')
    } else if (res.code === 7) {
      acc.authStatus = 'identity_mismatch'
      if (res.event?.detectedIdentity) acc.verifiedIdentity = res.event.detectedIdentity
      acc.lastAuthMessage = sanitizeText(res.event?.message || '账号身份与期望不匹配，禁止切错号发布')
    } else if (res.code === 9) {
      acc.authStatus = 'needs_verification'
      acc.lastAuthMessage = sanitizeText(res.event?.message || '触发平台验证，请本人重新授权')
    } else if (res.code === 3) {
      acc.authStatus = acc.authStatus === 'logged_in' ? 'expired' : 'unauthorized'
      acc.lastAuthMessage = sanitizeText(res.event?.message || '未登录或登录已过期')
    } else {
      acc.lastAuthMessage = sanitizeText(res.event?.message || res.stderr || '登录检测失败')
    }
    await _saveAccounts()
    return { ok: acc.authStatus === 'logged_in', account: _accountPublicView(acc) }
  }

  async function reauthorizeAccount(accountId, options = {}) {
    await _ensureLoaded()
    const acc = accounts.find((a) => a.id === accountId)
    if (!acc) throw makeHttpError(404, '账号不存在')
    const now = new Date().toISOString()

    if ((acc.sandbox || options.sandbox) && !options.mockBaseUrl) {
      const nextIdentity = String(options.verifiedIdentity || acc.expectedIdentity || acc.label).trim()
      acc.verifiedIdentity = nextIdentity
      if (acc.sandboxBehavior) {
        delete acc.sandboxBehavior.forceAuthStatus
        delete acc.sandboxBehavior.failCode
        delete acc.sandboxBehavior.actualIdentity
      }
      acc.authStatus = 'sandbox_logged_in'
      acc.lastAuthCheckAt = now
      acc.lastAuthMessage = `沙箱已重新授权（本人扫码确认模拟 · 身份：${nextIdentity}）`
      acc.updatedAt = now
      await _saveAccounts()
      return { ok: true, account: _accountPublicView(acc) }
    }

    const res = await _runAuthScript(acc, 'login', {
      headless: false,
      mockBaseUrl: options.mockBaseUrl || ''
    })
    acc.lastAuthCheckAt = now
    acc.updatedAt = now
    if (res.code === 0 && res.event?.loggedIn) {
      acc.authStatus = 'logged_in'
      if (res.event.detectedIdentity) acc.verifiedIdentity = res.event.detectedIdentity
      acc.lastAuthMessage = sanitizeText(res.event.message || '重新授权成功')
    } else if (res.code === 7) {
      acc.authStatus = 'identity_mismatch'
      if (res.event?.detectedIdentity) acc.verifiedIdentity = res.event.detectedIdentity
      acc.lastAuthMessage = sanitizeText(res.event?.message || '已登录但账号不匹配，请切换正确账号后重新授权')
    } else {
      acc.authStatus = acc.authStatus === 'logged_in' ? 'expired' : 'unauthorized'
      acc.lastAuthMessage = sanitizeText(res.event?.message || res.stderr || '重新授权未完成')
    }
    await _saveAccounts()
    return { ok: acc.authStatus === 'logged_in', account: _accountPublicView(acc) }
  }

  function _confirmKeyFor(projectId, editionKey) {
    return !editionKey || editionKey === 'standard' ? projectId : `${projectId}::${editionKey}`
  }

  async function _inspectEdition(projDir, project, editionKey, settings) {
    const isStandard = editionKey === 'standard'
    const baseDir = isStandard ? join(projDir, 'output') : join(projDir, 'output', 'editions', editionKey)
    const relPrefix = isStandard ? 'output' : `output/editions/${editionKey}`
    const finalPath = join(baseDir, 'final.mp4')
    const hasVideo = existsSync(finalPath)
    const currentConfigHash = computeEditionConfigHash(settings, editionKey)
    const metaPath = join(baseDir, 'meta.json')
    const meta = !isStandard && existsSync(metaPath) ? await readJsonSafe(metaPath, null) : null
    const stale = !!(
      !isStandard &&
      hasVideo &&
      meta?.configHash &&
      (
        editionKey === 'starmap' && !(Number(meta?.hashVersion) >= 2)
          ? String(meta?.topTitle || '') !== wrapBookTitle(settings.starmapConfig?.dramaTitle || '')
          : meta.configHash !== currentConfigHash
      )
    )

    let videoInfo = null
    if (hasVideo) {
      const st = await stat(finalPath)
      const fingerprint = computeVideoFingerprint(finalPath)
      const conf = confirmations.videos[_confirmKeyFor(project.id, editionKey)]
      const hashMatched = !meta?.configHash || !conf?.configHash || conf.configHash === meta.configHash
      const confirmed = !stale && !!(conf && conf.fingerprint === fingerprint && hashMatched)
      videoInfo = {
        edition: editionKey,
        path: finalPath,
        relativePath: `${relPrefix}/final.mp4`,
        name: isStandard ? 'final.mp4' : `${editionKey}-final.mp4`,
        size: st.size,
        mtime: st.mtime.toISOString(),
        fingerprint,
        configHash: meta?.configHash || currentConfigHash,
        currentConfigHash,
        stale,
        staleReason: stale
          ? (editionKey === 'starmap'
              ? '星图版《剧名》已变更（画面顶部剧名需重渲），请重新导出后再确认'
              : '别名、版本或免费/完结核验配置已变更，旧成片已失效，请重新导出并重新确认')
          : '',
        confirmed,
        confirmedAt: confirmed ? conf.confirmedAt : null
      }
    }

    let coverRelative = ''
    let coverCustom = false
    for (const ext of ['.jpg', '.jpeg', '.png', '.webp']) {
      if (existsSync(join(baseDir, `cover_custom${ext}`))) {
        coverRelative = `${relPrefix}/cover_custom${ext}`
        coverCustom = true
        break
      }
    }
    if (!coverRelative) {
      const cover34 = join(baseDir, 'cover_3x4.jpg')
      const coverRaw = join(baseDir, 'cover.jpg')
      coverRelative = existsSync(cover34)
        ? `${relPrefix}/cover_3x4.jpg`
        : (existsSync(coverRaw) ? `${relPrefix}/cover.jpg` : '')
    }
    const coverPath = coverRelative ? join(projDir, coverRelative) : ''
    let coverFingerprint = ''
    if (coverPath) {
      try {
        const cst = statSync(coverPath)
        coverFingerprint = `${cst.size}-${Math.round(cst.mtimeMs)}`
      } catch {
        coverFingerprint = ''
      }
    }

    const publishJsonPath = join(baseDir, 'publish.json')
    let publishMeta = {
      edition: editionKey,
      title: editionKey === 'alias'
        ? buildDefaultAliasTitle(settings.aliasConfig, resolveLeftPromoBadge(settings.aliasConfig))
        : (project.name || ''),
      description: '',
      hashtags: [],
      commentDraft: editionKey === 'alias'
        ? buildDefaultAliasComment(settings.aliasConfig.aliasName, resolveLeftPromoBadge(settings.aliasConfig), settings.aliasConfig.commentTemplate)
        : '',
      commercialDeclaration: editionKey === 'alias'
        ? settings.aliasConfig.commercialDeclaration
        : (editionKey === 'starmap' ? settings.starmapConfig.commercialDeclaration : ''),
      copyrightNotice: editionKey === 'alias'
        ? settings.aliasConfig.copyrightNotice
        : (editionKey === 'starmap' ? settings.starmapConfig.copyrightNotice : '')
    }
    if (existsSync(publishJsonPath)) {
      const parsed = await readJsonSafe(publishJsonPath, null)
      if (parsed) {
        publishMeta = {
          ...publishMeta,
          ...parsed,
          title: String(parsed.title || publishMeta.title || ''),
          description: String(parsed.description || ''),
          hashtags: Array.isArray(parsed.hashtags) ? parsed.hashtags.map((t) => String(t).replace(/^#/, '').trim()).filter(Boolean) : []
        }
      }
    }

    return {
      edition: editionKey,
      label: editionKey === 'starmap' ? '星图版（官方挂载）' : (editionKey === 'alias' ? '别名分佣版' : '普通版'),
      exists: hasVideo,
      stale,
      staleReason: videoInfo?.staleReason || '',
      currentConfigHash,
      renderedConfigHash: meta?.configHash || '',
      video: videoInfo,
      cover: coverRelative ? { path: coverPath, relativePath: coverRelative, custom: coverCustom, fingerprint: coverFingerprint } : null,
      publishMeta,
      meta: meta || null
    }
  }

  async function _ensureFanqiePoster(projDir, project) {
    const localPoster = String(project?.config?.coverPoster || '').trim()
    if (localPoster && existsSync(localPoster)) {
      const st = await stat(localPoster).catch(() => null)
      if (st && st.isFile() && st.size > 512) {
        return {
          exists: true,
          path: localPoster,
          relativePath: '',
          sourceUrl: '',
          size: st.size,
          source: 'local_poster'
        }
      }
    }
    const sourceUrl = String(project?.config?.fanqieMeta?.cover || '').trim()
    const outDir = join(projDir, 'output')
    const cachedPath = join(outDir, 'fanqie_poster.jpg')
    if (existsSync(cachedPath)) {
      const st = await stat(cachedPath).catch(() => null)
      if (st && st.isFile() && st.size > 512) {
        return {
          exists: true,
          path: cachedPath,
          relativePath: 'output/fanqie_poster.jpg',
          sourceUrl,
          size: st.size,
          source: 'fanqie_page_cover'
        }
      }
    }
    if (!sourceUrl || !/^https?:\/\//i.test(sourceUrl)) {
      return { exists: false, path: '', relativePath: '', sourceUrl: '', error: '' }
    }
    try {
      const resp = await fetch(sourceUrl, {
        headers: {
          'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36',
          Referer: 'https://kol.fanqieopen.com/'
        },
        signal: AbortSignal.timeout(12000)
      })
      if (!resp.ok) {
        return { exists: false, path: '', relativePath: '', sourceUrl, error: `拉取番茄封面失败（HTTP ${resp.status}，可能签名已过期）` }
      }
      const ct = String(resp.headers.get('content-type') || '').toLowerCase()
      const buf = Buffer.from(await resp.arrayBuffer())
      const isImgMagic =
        (buf.length > 4 && buf[0] === 0xff && buf[1] === 0xd8) || // JPEG
        (buf.length > 8 && buf[0] === 0x89 && buf[1] === 0x50 && buf[2] === 0x4e && buf[3] === 0x47) || // PNG
        (buf.length > 12 && buf.subarray(0, 4).toString('ascii') === 'RIFF' && buf.subarray(8, 12).toString('ascii') === 'WEBP') // WEBP
      if ((!ct.startsWith('image/') && !isImgMagic) || buf.length < 512 || buf.length > 15 * 1024 * 1024) {
        return { exists: false, path: '', relativePath: '', sourceUrl, error: '番茄封面返回内容非有效图片格式' }
      }
      await mkdir(outDir, { recursive: true })
      const tmp = `${cachedPath}.${process.pid}.${Date.now()}.tmp`
      await writeFile(tmp, buf)
      await rename(tmp, cachedPath).catch(async () => {
        await writeFile(cachedPath, buf)
        await rm(tmp, { force: true }).catch(() => null)
      })
      return {
        exists: true,
        path: cachedPath,
        relativePath: 'output/fanqie_poster.jpg',
        sourceUrl,
        size: buf.length,
        source: 'fanqie_page_cover'
      }
    } catch (err) {
      return { exists: false, path: '', relativePath: '', sourceUrl, error: `拉取番茄封面失败：${sanitizeText(err?.message || err)}` }
    }
  }

  async function _inspectLocalPublishCover(projDir) {
    const outDir = join(projDir, 'output')
    for (const ext of ['.jpg', '.jpeg', '.png', '.webp']) {
      const candidate = join(outDir, `publish_cover_local${ext}`)
      if (!existsSync(candidate)) continue
      const st = await stat(candidate).catch(() => null)
      if (!st || !st.isFile() || st.size <= 64) continue
      return {
        exists: true,
        path: candidate,
        relativePath: `output/publish_cover_local${ext}`,
        size: st.size,
        mtime: st.mtime.toISOString(),
        fingerprint: `${st.size}-${Math.round(st.mtimeMs)}`,
        source: 'local_file'
      }
    }
    return { exists: false, path: '', relativePath: '', size: 0, mtime: null, fingerprint: '', source: 'local_file' }
  }

  async function getProjectBundle(projectId) {
    await _ensureLoaded()
    const project = await getProject(projectId).catch(() => null)
    if (!project) throw makeHttpError(404, '项目不存在')
    const projDir = join(dataRoot, project.id)
    const editionSettings = normalizeEditionSettings(project.config, project.name || '')
    const aliasValidation = validateAliasEdition(editionSettings)

    const [standardEd, starmapEd, aliasEd, fanqiePoster, localCover] = await Promise.all([
      _inspectEdition(projDir, project, 'standard', editionSettings),
      _inspectEdition(projDir, project, 'starmap', editionSettings),
      _inspectEdition(projDir, project, 'alias', editionSettings),
      _ensureFanqiePoster(projDir, project),
      _inspectLocalPublishCover(projDir)
    ])

    const editions = { standard: standardEd, starmap: starmapEd, alias: aliasEd }
    const primary = standardEd.exists ? standardEd : (starmapEd.exists ? starmapEd : (aliasEd.exists ? aliasEd : standardEd))
    const fanqieMeta = project.config?.fanqieMeta && typeof project.config.fanqieMeta === 'object' ? project.config.fanqieMeta : {}
    const rawCategories = Array.isArray(fanqieMeta.categories)
      ? fanqieMeta.categories
      : (fanqieMeta.category ? String(fanqieMeta.category).split(/[|｜,，、·\s]+/) : [])

    return {
      project: {
        id: project.id,
        name: project.name,
        updatedAt: project.updatedAt,
        editionMode: editionSettings.editionMode
      },
      dramaMeta: {
        internalDramaTitle: editionSettings.internalDramaTitle || '',
        categories: rawCategories.map((c) => String(c || '').trim()).filter(Boolean),
        contentTypeLabel: String(fanqieMeta.contentTypeLabel || '').trim()
      },
      video: primary.video,
      cover: primary.cover,
      fanqiePoster,
      localCover,
      taskRequirements: normalizeTaskRequirements(project.config?.taskRequirements),
      publishMeta: primary.publishMeta,
      editions,
      editionSettings,
      aliasValidation,
      hasMultipleEditions: [standardEd.exists, starmapEd.exists, aliasEd.exists].filter(Boolean).length > 1 || starmapEd.exists || aliasEd.exists
    }
  }

  async function confirmProjectVideo(projectId, { videoFingerprint, edition } = {}) {
    await _ensureLoaded()
    const bundle = await getProjectBundle(projectId)
    const targetKey = ['standard', 'starmap', 'alias'].includes(edition)
      ? edition
      : (bundle.editions.standard.exists ? 'standard' : (bundle.editions.starmap.exists ? 'starmap' : 'alias'))
    const edInfo = bundle.editions[targetKey]
    if (!edInfo?.video) {
      throw makeHttpError(400, `该项目尚未生成「${edInfo?.label || targetKey}」成片，无法确认`)
    }
    if (edInfo.stale) {
      throw makeHttpError(409, edInfo.staleReason || '版本或别名配置已变更，旧成片已失效，请重新导出后再确认')
    }
    if (videoFingerprint && videoFingerprint !== edInfo.video.fingerprint) {
      throw makeHttpError(409, '成片文件已变更，请重新预览后再确认')
    }
    const now = new Date().toISOString()
    confirmations.videos[_confirmKeyFor(bundle.project.id, targetKey)] = {
      edition: targetKey,
      fingerprint: edInfo.video.fingerprint,
      configHash: edInfo.video.configHash || edInfo.currentConfigHash,
      confirmedAt: now
    }
    await _saveConfirmations()
    return {
      ok: true,
      projectId: bundle.project.id,
      edition: targetKey,
      fingerprint: edInfo.video.fingerprint,
      configHash: edInfo.video.configHash || edInfo.currentConfigHash,
      confirmed: true,
      confirmedAt: now
    }
  }

  function _findExistingDuplicate(dedupeKey, { dryRun = false } = {}) {
    for (let i = jobs.length - 1; i >= 0; i -= 1) {
      const job = jobs[i]
      if (!dryRun && job.dryRun) continue
      for (const item of job.items || []) {
        if (item.dedupeKey === dedupeKey && ACTIVE_OR_DONE_FOR_DEDUPE.has(item.status)) {
          return { jobId: job.id, itemId: item.itemId, status: item.status, updatedAt: item.updatedAt, receipt: item.receipt || null }
        }
      }
    }
    return null
  }

  function _findUnverifiedHistory(dedupeKey, { dryRun = false } = {}) {
    for (let i = jobs.length - 1; i >= 0; i -= 1) {
      const job = jobs[i]
      if (!dryRun && job.dryRun) continue
      for (const item of job.items || []) {
        if (item.dedupeKey === dedupeKey && UNVERIFIED_HISTORY_FOR_WARN.has(item.status)) {
          if (item.duplicateChecked && item.duplicateCheckResult === 'not_found') continue
          return { jobId: job.id, itemId: item.itemId, status: item.status, updatedAt: item.updatedAt }
        }
      }
    }
    return null
  }

  function _makeInitialSteps(promotionType, commentPlan, trafficPlan = null) {
    const isAliasWithComment = promotionType === 'alias' && !!commentPlan?.enabled
    const isAliasWithCollection = promotionType === 'alias' && !!trafficPlan?.collection?.enabled
    let commentInitState = 'not_applicable'
    let pinInitState = 'not_applicable'
    let commentReason = ''
    let pinReason = ''
    if (promotionType === 'alias') {
      if (!commentPlan?.enabled) {
        commentInitState = 'not_applicable'
        pinInitState = 'not_applicable'
        commentReason = commentPlan?.reason || '未启用评论区引流'
      } else if (commentPlan.mode === 'blocked_by_rule') {
        commentInitState = 'blocked_by_rule'
        pinInitState = 'blocked_by_rule'
        commentReason = commentPlan.reason || '平台规则禁止站外导流评论'
        pinReason = commentPlan.reason || '平台规则禁止站外导流置顶'
      } else if (commentPlan.mode === 'manual_only') {
        commentInitState = 'manual_only'
        pinInitState = commentPlan.pinEnabled ? 'manual_only' : 'not_applicable'
        commentReason = commentPlan.reason || '平台仅支持本人前往作品页手动评论'
        pinReason = commentPlan.pinEnabled ? (commentPlan.reason || '平台仅支持本人前往作品页手动置顶') : ''
      } else {
        commentInitState = 'pending'
        pinInitState = commentPlan.pinEnabled ? 'pending' : 'not_applicable'
      }
    }
    return {
      publish: {
        state: 'pending',
        stateLabel: '待发布',
        postId: '',
        publishedUrl: '',
        verifiedIdentity: '',
        verifiedAt: null,
        attempts: 0,
        summary: '',
        errorCode: null
      },
      collection: {
        state: isAliasWithCollection ? 'pending' : 'not_applicable',
        stateLabel: COLLECTION_STEP_LABELS[isAliasWithCollection ? 'pending' : 'not_applicable'],
        collectionName: isAliasWithCollection ? String(trafficPlan?.collection?.name || '') : '',
        collectionDesc: isAliasWithCollection ? String(trafficPlan?.collection?.description || '') : '',
        manageUrl: 'https://creator.douyin.com/creator-micro/content/collection',
        reason: isAliasWithCollection ? '发布时尝试归入引流合集，未命中已有合集则引导至合集管理创建' : ''
      },
      comment: {
        state: commentInitState,
        stateLabel: COMMENT_STEP_LABELS[commentInitState] || commentInitState,
        commentId: '',
        commentText: isAliasWithComment ? String(commentPlan?.text || '') : '',
        methods: isAliasWithComment && commentPlan?.methods ? { ...commentPlan.methods } : { text: false, image: false, acrostic: false },
        textReplies: isAliasWithComment && Array.isArray(commentPlan?.textReplies) ? [...commentPlan.textReplies] : [],
        imageId: isAliasWithComment ? String(commentPlan?.imageId || '') : '',
        imageName: isAliasWithComment ? String(commentPlan?.imageName || '') : '',
        imageRelativeUrl: isAliasWithComment ? String(commentPlan?.imageRelativeUrl || '') : '',
        acrosticText: isAliasWithComment ? String(commentPlan?.acrosticText || '') : '',
        repliesResult: null,
        authorIdentity: '',
        targetPostId: '',
        verifiedAt: null,
        attempts: 0,
        reason: commentReason,
        manualGuideUrl: commentPlan?.manualGuideUrl || ''
      },
      pin: {
        state: pinInitState,
        stateLabel: PIN_STEP_LABELS[pinInitState] || pinInitState,
        pinnedCommentId: '',
        targetPostId: '',
        verifiedByReadback: false,
        existingPinnedCommentId: '',
        verifiedAt: null,
        attempts: 0,
        reason: pinReason,
        manualGuideUrl: commentPlan?.manualGuideUrl || ''
      }
    }
  }

  function _evaluateTarget({ bundle, account, rawTarget, globalMeta, mode, dryRun, allowDuplicate }) {
    const plat = PLATFORM_MAP.get(account.platform)
    const promotionType = ALLOWED_PROMOS.has(rawTarget.promotionType)
      ? rawTarget.promotionType
      : (account.defaultPromotionType || _defaultPromoFor(account.platform, account.role, account.starmapEligible))

    const editions = bundle.editions || {}
    const settings = bundle.editionSettings || normalizeEditionSettings({}, bundle.project?.name || '')
    const hasEditionExports = !!(editions.starmap?.exists || editions.alias?.exists || settings.editionMode !== 'standard')

    // Per-account edition matching (explicit override or smart default by promotionType)
    const explicitEdition = ['standard', 'starmap', 'alias'].includes(rawTarget.edition) ? rawTarget.edition : ''
    let editionKey = explicitEdition
    if (!editionKey) {
      if (promotionType === 'starmap') {
        editionKey = editions.starmap?.exists ? 'starmap' : 'standard'
      } else if (promotionType === 'alias') {
        editionKey = (editions.alias?.exists || hasEditionExports || rawTarget.commentPlan?.enabled) ? 'alias' : 'standard'
      } else {
        editionKey = editions.standard?.exists ? 'standard' : (editions.starmap?.exists ? 'starmap' : 'standard')
      }
    }
    const edInfo = editions[editionKey] || editions.standard || {
      edition: editionKey,
      label: editionKey === 'starmap' ? '星图版' : (editionKey === 'alias' ? '别名分佣版' : '普通版'),
      exists: !!bundle.video,
      stale: false,
      video: bundle.video,
      cover: bundle.cover,
      publishMeta: bundle.publishMeta || {}
    }

    const activeVideo = edInfo.video || null
    const requestedCoverSource = String(rawTarget.coverSource || globalMeta.coverSource || 'video_frame')
    const wantLocalCover = requestedCoverSource === 'local_file'
    const useLocalCover = wantLocalCover && Boolean(bundle.localCover?.exists && bundle.localCover?.path)
    const useFanqiePoster = !wantLocalCover && requestedCoverSource === 'fanqie_poster' && Boolean(bundle.fanqiePoster?.exists && bundle.fanqiePoster?.path)
    const coverSource = useLocalCover ? 'local_file' : (useFanqiePoster ? 'fanqie_poster' : 'video_frame')
    const activeCover = useLocalCover
      ? bundle.localCover
      : (useFanqiePoster
          ? bundle.fanqiePoster
          : (edInfo.cover || (editionKey === 'alias' ? null : bundle.cover)))
    const edPub = edInfo.publishMeta || {}

    const defaultAliasTask = promotionType === 'alias'
      ? (edInfo.meta?.aliasName || settings.aliasConfig?.aliasName || account.defaultTaskName || '')
      : (promotionType === 'starmap'
          ? (settings.starmapConfig?.taskName || account.defaultTaskName || '')
          : (account.defaultTaskName || ''))
    const taskName = String(rawTarget.taskName !== undefined && rawTarget.taskName !== '' ? rawTarget.taskName : defaultAliasTask).trim().slice(0, 80)
    const taskId = String(rawTarget.taskId ?? (promotionType === 'alias' ? settings.aliasConfig?.taskId : '') ?? '').trim().slice(0, 60)
    const taskAuthorized = rawTarget.taskAuthorized !== undefined
      ? !!rawTarget.taskAuthorized
      : (promotionType === 'alias' && settings.aliasConfig?.taskAuthorized ? true : !!account.defaultTaskAuthorized)
    const platformAliasPermitted = !!rawTarget.platformAliasPermitted
    const commercialDisclosureConfirmed = rawTarget.commercialDisclosureConfirmed !== false
    const commercialDeclaration = String(
      rawTarget.commercialDeclaration ||
      edPub.commercialDeclaration ||
      (promotionType === 'alias' ? settings.aliasConfig?.commercialDeclaration : settings.starmapConfig?.commercialDeclaration) ||
      '已按平台要求开启商业推广 / AI 辅助创作声明'
    ).trim().slice(0, 180)

    const fallbackTitle = promotionType === 'alias'
      ? (edPub.title || buildDefaultAliasTitle(settings.aliasConfig, resolveLeftPromoBadge(settings.aliasConfig)))
      : (edPub.title || globalMeta.title || bundle.publishMeta?.title || bundle.project.name || '')
    let title = String(
      rawTarget.title !== undefined && rawTarget.title !== ''
        ? rawTarget.title
        : (promotionType === 'alias' ? fallbackTitle : (globalMeta.title || fallbackTitle))
    ).trim().slice(0, 55)
    let description = String(
      rawTarget.description !== undefined && rawTarget.description !== ''
        ? rawTarget.description
        : (promotionType === 'alias' ? (edPub.description || '') : (globalMeta.description ?? edPub.description ?? bundle.publishMeta?.description ?? ''))
    ).trim().slice(0, 900)
    const rawTags = rawTarget.hashtags ?? (promotionType === 'alias' ? (edPub.hashtags || []) : (globalMeta.hashtags ?? edPub.hashtags ?? bundle.publishMeta?.hashtags ?? []))
    let hashtags = (Array.isArray(rawTags) ? rawTags : String(rawTags).split(/[,，\s#]+/))
      .map((t) => String(t).replace(/^#/, '').trim())
      .filter(Boolean)
      .slice(0, 10)

    const rawCommentPlan = rawTarget.commentPlan && typeof rawTarget.commentPlan === 'object' ? rawTarget.commentPlan : {}
    let trafficPlan = null
    if (promotionType === 'alias') {
      const rawTraffic = rawTarget.trafficOptions !== undefined ? rawTarget.trafficOptions : globalMeta.trafficOptions
      trafficPlan = normalizeTrafficOptions(rawTraffic, {
        aliasName: taskName,
        pkgDir,
        fallbackCommentPlan: rawCommentPlan
      })
      const cleanTopicTag = String(trafficPlan.titleTopic?.topic || DEFAULT_TITLE_TOPIC).replace(/^#+/, '').trim()
      if (trafficPlan.titleTopic?.enabled && cleanTopicTag) {
        if (!hashtags.some((t) => t.toLowerCase() === cleanTopicTag.toLowerCase())) {
          hashtags = [cleanTopicTag, ...hashtags].slice(0, 10)
        }
      } else if (rawTraffic !== undefined && !trafficPlan.titleTopic?.enabled) {
        hashtags = hashtags.filter((t) => t !== DEFAULT_TITLE_TOPIC && t !== cleanTopicTag)
      }
    }

    // Platform-specific alias publish content (single source of truth):
    // - Douyin alias: main title = 《别名名称》, subtitle/description = tags ONLY, first tag #红果短剧 + short-drama/type tags.
    // - WeChat Channels alias: dedicated content for Channels' own publish page (short title 《别名》, description with hook + declaration + short-drama/type tags; never auto-fills #红果短剧).
    const blockers = []
    const warnings = []
    const promotionHints = []
    // 星图任务发布要求（话题标签 / @提及用户）自动应用到星图路线
    let mentions = []
    if (promotionType === 'starmap' && bundle.taskRequirements) {
      const reqMerged = mergeTaskRequirementsForPublish({
        promotionType,
        hashtags,
        description,
        requirements: bundle.taskRequirements
      })
      hashtags = reqMerged.hashtags
      description = reqMerged.description
      mentions = reqMerged.mentions
      if (reqMerged.applied.topics.length) {
        warnings.push(`已按星图任务发布要求自动补充话题：${reqMerged.applied.topics.map((t) => `#${t}`).join(' ')}`)
      }
      if (reqMerged.applied.mentions.length) {
        warnings.push(`已按星图任务发布要求自动补充@提及：${reqMerged.applied.mentions.map((m) => `@${m}`).join(' ')}`)
      }
    }
    if (wantLocalCover && !useLocalCover) {
      blockers.push({
        code: 'local_cover_required',
        message: '封面来源选择了「本地文件」，但尚未选择本地封面图片，请重新选择本地图片或改回「第 5 步确认成片封面」'
      })
    }
    let contentScheme = ''
    let platformContent = null
    if (promotionType === 'alias' && (account.platform === 'douyin' || account.platform === 'channels')) {
      const categories = bundle.dramaMeta?.categories || []
      const contentAlias = stripEpisodeSuffix(String(taskName || edInfo.meta?.aliasName || settings.aliasConfig?.aliasName || '').replace(/[《》]/g, '').trim())
      if (account.platform === 'douyin') {
        const content = buildDouyinAliasContent({ aliasName: contentAlias, categories })
        contentScheme = content.scheme
        platformContent = content
        title = content.title
        description = content.description
        hashtags = content.hashtags
        trafficPlan.titleTopic = { enabled: true, topic: DOUYIN_ALIAS_LEAD_TOPIC }
        trafficPlan.summary = summarizeTrafficOptions(trafficPlan)
        warnings.push('抖音分佣发布内容已按规则生成：主标题《别名名称》，副标题只放标签，第一个标签固定 #红果短剧 并搭配短剧/题材标签')
      } else if (account.platform === 'channels') {
        const hook = edPub.title || buildDefaultAliasTitle(settings.aliasConfig, resolveLeftPromoBadge(settings.aliasConfig))
        const content = buildChannelsAliasContent({
          aliasName: contentAlias,
          hook,
          categories,
          declaration: '商业推广 · 内容由AI辅助生成'
        })
        contentScheme = content.scheme
        platformContent = content
        title = content.title
        description = content.description
        hashtags = content.hashtags
        trafficPlan.titleTopic = { enabled: false, topic: '' }
        trafficPlan.summary = summarizeTrafficOptions(trafficPlan)
        warnings.push('微信视频号已使用独立发布内容：短标题《别名》，视频描述含追剧钩子、声明与短剧/类型标签（不自动写入 #红果短剧 等站外导流词）')
      }
    }

    // 1. 成片版本与防串版/防失效校验 (DUAN-20)
    if (!activeVideo) {
      blockers.push({
        code: editionKey === 'alias' ? 'alias_edition_required' : 'edition_video_missing',
        message: editionKey === 'alias'
          ? '尚未导出「别名分佣版」成片，请先在制作页绑定有效别名并导出分佣版成片（禁止错用星图版或回退真实剧名）'
          : `尚未生成「${edInfo.label || editionKey}」成片，无法发布`
      })
    } else {
      if (edInfo.stale) {
        blockers.push({
          code: 'edition_stale',
          message: edInfo.staleReason || `「${edInfo.label}」别名或版本配置已变更，旧成片已失效，请重新导出并重新确认`
        })
      }
      if (!activeVideo.confirmed) {
        blockers.push({
          code: 'edition_video_unconfirmed',
          message: `「${edInfo.label}」成片尚未确认，请先到「5 确认成片」页确认该版成片后再发布`
        })
      }
    }

    if (promotionType === 'starmap' && editionKey === 'alias') {
      blockers.push({
        code: 'edition_mismatch',
        message: '错版拦截：星图主号严禁使用「别名分佣版」成片，请切换为星图版或普通版'
      })
    }
    if (promotionType === 'none' && editionKey === 'alias') {
      blockers.push({
        code: 'edition_mismatch',
        message: '错版拦截：站内普通合规号严禁使用带红果别名贴字的「别名分佣版」成片'
      })
    }
    if (promotionType === 'alias' && explicitEdition && explicitEdition !== 'alias') {
      blockers.push({
        code: 'edition_mismatch',
        message: `错版拦截：别名分佣账号严禁使用「${edInfo.label}」成片（可能包含真实剧名），请改用「别名分佣版」`
      })
    }

    if (!title) {
      blockers.push({ code: 'title_required', message: '缺少发布标题' })
    }

    if (!commercialDisclosureConfirmed) {
      blockers.push({
        code: 'commercial_disclosure_required',
        message: '缺少平台要求的商业声明、版权信息或 AI 声明确认，已暂停该项'
      })
    }

    // Check account-level auto-submit restriction (e.g. Xiaohongshu account restricted to fill/draft)
    if (mode === 'publish' && account.allowAutoSubmit === false) {
      blockers.push({
        code: 'auto_submit_disabled',
        message: `该${plat?.name || account.platform}账号设为仅填表/暂存，请改用 fill/draft 模式或在账号配置中开启授权提交`
      })
    }

    // Disallowed off-platform copy scan (DUAN-14 / DUAN-15: never auto-fill disallowed off-platform phrases)
    // Note: For alias targets with explicit titleTopic (#红果短剧), pure platform hashtag is warned on non-Douyin
    // rather than hard-blocked, while directive off-platform phrases remain strictly blocked everywhere.
    const tagsForCopyScan = (promotionType === 'alias' && trafficPlan?.titleTopic?.enabled)
      ? hashtags.filter((t) => t !== (trafficPlan.titleTopic.topic || DEFAULT_TITLE_TOPIC))
      : hashtags
    const copyHits = detectDisallowedOffplatformCopy([title, description, tagsForCopyScan.join(' ')])
    if (account.platform !== 'douyin' && copyHits.length) {
      blockers.push({
        code: 'disallowed_offplatform_copy',
        message: `${plat?.name}官方规则禁止站外导流，检测到不允许自动填入的话术：${copyHits.join('；')}，请清理后再发`
      })
    } else if (account.platform === 'douyin' && account.role === 'main_starmap' && copyHits.length) {
      blockers.push({
        code: 'disallowed_offplatform_copy',
        message: `抖音星图主号严禁混入红果别名/站外导流话术：${copyHits.join('；')}`
      })
    }

    // Build per-target comment & pin plan
    let commentPlan = {
      enabled: false,
      pinEnabled: false,
      mode: 'not_applicable',
      text: '',
      methods: { text: false, image: false, acrostic: false },
      textReplies: [],
      imageId: '',
      imageName: '',
      imageRelativeUrl: '',
      imagePath: '',
      acrosticText: '',
      reason: '星图版/普通版不触发分佣评论与置顶',
      manualGuideUrl: '',
      taskAllowsComment: false
    }

    // Strict separation: Main StarMap vs Sub-account Alias vs Cross-Platform Compliant Publishing (DUAN-14 + DUAN-20)
    if (promotionType === 'starmap') {
      if (account.platform !== 'douyin') {
        blockers.push({ code: 'starmap_platform_unsupported', message: `${plat?.name || account.platform}不支持抖音星图挂载，请改用站内合规发布` })
      } else if (account.role !== 'main_starmap' || !account.starmapEligible) {
        blockers.push({ code: 'starmap_ineligible', message: '该抖音账号非星图主号或未开通星图资格，禁止挂载星图防错发' })
      }
      if (!taskName) {
        blockers.push({ code: 'starmap_task_required', message: '星图挂载必须填写具体星图任务名称/关键词，缺任务禁止发片' })
      }
      if (rawCommentPlan.enabled) {
        blockers.push({ code: 'starmap_comment_forbidden', message: '星图版严禁启用分佣评论或置顶动作，已拦截防串线' })
      }
      promotionHints.push('抖音主号星图规范：沿用《剧名》与官方挂载，不加别名贴字、不发分佣标题/评论；须开启商业/AI声明，注意 40 岁+涉老合规红线')
      if (!taskAuthorized) {
        warnings.push('请确认已在巨量星图领取该剧有效任务并下载官方授权素材')
      }
    } else if (promotionType === 'alias') {
      const aliasStatus = String(rawTarget.aliasStatus || edInfo.meta?.aliasStatus || settings.aliasConfig?.aliasStatus || (taskName ? 'approved' : 'missing')).toLowerCase()
      const internalDramaTitle = settings.internalDramaTitle || ''

      if (account.platform === 'douyin' && account.role === 'main_starmap') {
        blockers.push({
          code: 'main_account_alias_forbidden',
          message: '抖音主号（星图号）严禁使用别名分佣路线，请改选「星图任务挂载」或「站内普通发布」'
        })
      } else if (account.platform !== 'douyin') {
        if (['channels', 'kuaishou', 'xiaohongshu'].includes(account.platform)) {
          warnings.push(plat.name + '可能因别名推广拒审。请逐号核对素材授权及任务允许渠道，确认后提交官方网页。提交或待审不代表已发布，结果以平台回执为准。')
          if (!explicitEdition && editionKey !== 'alias') blockers.push({code: 'alias_edition_required', message: '请选择已确认的别名版成片'})
          if (!taskAuthorized && rawTarget.taskAuthorized !== false) blockers.push({code: 'alias_authorization_required', message: '请确认任务与素材授权'})
          const invalid = [settings.aliasConfig?.aliasStatus, edInfo.meta?.aliasStatus, aliasStatus].find(v => v && v !== 'approved')
          if (invalid && !['expired','missing','mismatch'].includes(aliasStatus)) blockers.push({code: 'alias_not_approved', message: '请核对项目及成片的别名审核状态，须已入库且有效'})
        } else if (!platformAliasPermitted) {
          blockers.push({
            code: 'cross_platform_alias_disallowed',
            message: `按 DUAN-14/20 规则核验，${plat?.name}官方规则明文限制跨平台红果别名导流，暂不使用别名推广；请改选「站内合规发布」（如创作分成/磁力聚星/蒲公英）`
          })
        } else {
          warnings.push(`${plat?.name}别名发布已勾选特殊渠道许可：系统仍拦截站外导流话术，且评论/置顶默认按平台限制禁止或仅手动引导`)
        }
      }

      // Alias validity check (never fall back to real drama title!)
      if (!taskName || aliasStatus === 'missing') {
        blockers.push({
          code: 'alias_task_required',
          message: '别名缺失：必须填写在番茄达人中心审核入库的专属别名（禁止空填或回退真实剧名）'
        })
      } else if (aliasStatus === 'expired') {
        blockers.push({
          code: 'alias_expired',
          message: `别名「${taskName}」已失效或任务下架，已暂停该项`
        })
      } else if (aliasStatus === 'mismatch') {
        blockers.push({
          code: 'alias_task_mismatch',
          message: `别名「${taskName}」与当前任务不符，已暂停该项`
        })
      }

      // If rendered alias edition exists, verify its rendered alias matches the target alias
      if (editionKey === 'alias' && edInfo.meta?.aliasName && taskName && stripEpisodeSuffix(edInfo.meta.aliasName) !== stripEpisodeSuffix(taskName)) {
        blockers.push({
          code: 'edition_alias_mismatch',
          message: `成片别名「${edInfo.meta.aliasName}」与该账号目标别名「${taskName}」不一致，请重新导出对应别名成片`
        })
      }

      // Title must NOT force search commands
      if (TITLE_SEARCH_CMD_RE.test(title)) {
        blockers.push({
          code: 'title_contains_search_cmd',
          message: '分佣标题不得硬加搜索指令（如「打开红果搜索」），请改用追剧感受模板，将搜索引导放在评论区'
        })
      }

      if (rawTarget.taskAuthorized === false) {
        blockers.push({
          code: 'alias_authorization_required',
          message: '请先在番茄达人中心核验任务有效期、允许渠道及红果实测命中后再发布'
        })
      } else if (!taskAuthorized) {
        warnings.push('须确认番茄达人中心当期《任务细则》允许该渠道且别名已入库；发布成功后 24 小时内回填作品链接')
      }

      // Evaluate overhauled multi-select traffic plan (collection + comment[text/image/acrostic] + titleTopic)
      const trafficCheck = validateTrafficOptions(trafficPlan, { internalDramaTitle })
      blockers.push(...trafficCheck.blockers)
      warnings.push(...trafficCheck.warnings)

      const tComment = trafficPlan.comment
      const requestedComment = rawTarget.trafficOptions !== undefined || globalMeta.trafficOptions !== undefined
        ? !!tComment.enabled
        : (rawCommentPlan.enabled !== undefined ? !!rawCommentPlan.enabled : (account.platform === 'douyin' && !!tComment.enabled))
      const requestedPin = rawTarget.trafficOptions !== undefined || globalMeta.trafficOptions !== undefined
        ? !!tComment.pinEnabled
        : (rawCommentPlan.pinEnabled !== undefined ? !!rawCommentPlan.pinEnabled : requestedComment)
      const commentText = String(tComment.keywordText || buildDefaultAliasComment(taskName, resolveLeftPromoBadge(settings.aliasConfig), settings.aliasConfig?.commentTemplate) || '').trim().slice(0, 120)
      const taskAllowsComment = rawCommentPlan.taskAllowsComment !== undefined ? !!rawCommentPlan.taskAllowsComment : true

      const activeMethodLabels = []
      if (tComment.methods?.text) activeMethodLabels.push(`文字拆字(${(tComment.textReplies || []).length}条)`)
      if (tComment.methods?.image) activeMethodLabels.push(`图片(${tComment.imageName || tComment.imageId})`)
      if (tComment.methods?.acrostic) activeMethodLabels.push('藏头诗')
      const methodSummary = activeMethodLabels.length ? activeMethodLabels.join(' + ') : '仅关键词主评'

      // Real drama title leak check across alias title, description, hashtags, and comment
      if (internalDramaTitle) {
        const leakTexts = [title, description, hashtags.join(' '), requestedComment ? commentText : '']
        if (detectRealTitleLeak(leakTexts, internalDramaTitle).length) {
          blockers.push({
            code: 'real_title_leak',
            message: `分佣版标题、描述或评论检测到内部真实剧名「${internalDramaTitle}」，请移除真实剧名后再发`
          })
        }
      }

      const commentPayloadBase = {
        methods: requestedComment ? { ...tComment.methods } : { text: false, image: false, acrostic: false },
        textStyle: tComment.textStyle,
        textReplies: requestedComment && tComment.methods?.text ? [...(tComment.textReplies || [])] : [],
        imageId: requestedComment && tComment.methods?.image ? tComment.imageId : '',
        imageName: requestedComment && tComment.methods?.image ? tComment.imageName : '',
        imageRelativeUrl: requestedComment && tComment.methods?.image ? tComment.imageRelativeUrl : '',
        imagePath: requestedComment && tComment.methods?.image ? tComment.imagePath : '',
        acrosticPreset: tComment.acrosticPreset,
        acrosticText: requestedComment && tComment.methods?.acrostic ? tComment.acrosticText : '',
        methodSummary
      }

      if (!requestedComment) {
        commentPlan = {
          enabled: false,
          pinEnabled: false,
          mode: 'disabled',
          text: '',
          ...commentPayloadBase,
          reason: '未勾选评论区引流方式',
          manualGuideUrl: plat?.commentGuideUrl || plat?.manageUrl || '',
          taskAllowsComment
        }
      } else if (account.platform !== 'douyin') {
        const isManualAllowed = !!rawCommentPlan.manualAllowedByRule && platformAliasPermitted
        commentPlan = {
          enabled: true,
          pinEnabled: requestedPin,
          manualAllowedByRule: isManualAllowed,
          mode: isManualAllowed ? 'manual_only' : 'blocked_by_rule',
          text: commentText,
          ...commentPayloadBase,
          reason: isManualAllowed
            ? `${plat?.name}内容已获准但平台仅支持本人手动操作，发布后将提供关键词主评 + ${methodSummary} 一键复制与作品页入口`
            : (plat?.commentPinNote || `${plat?.name}官方规则禁止站外导流评论与自动置顶，已暂停自动执行（可手动复制）`),
          manualGuideUrl: plat?.commentGuideUrl || plat?.manageUrl || '',
          taskAllowsComment: isManualAllowed
        }
      } else if (!taskAllowsComment) {
        commentPlan = {
          enabled: true,
          pinEnabled: requestedPin,
          mode: 'blocked_by_rule',
          text: commentText,
          ...commentPayloadBase,
          reason: '当期番茄任务细则未明确允许评论区引导搜别名，按规则暂停自动评论与置顶',
          manualGuideUrl: plat?.commentGuideUrl || plat?.manageUrl || '',
          taskAllowsComment: false
        }
      } else if (rawCommentPlan.manualOnly) {
        commentPlan = {
          enabled: true,
          pinEnabled: requestedPin,
          manualOnly: true,
          mode: 'manual_only',
          text: commentText,
          ...commentPayloadBase,
          reason: `已配置为手动操作：确认作品发布后提供关键词主评 + ${methodSummary} 一键复制`,
          manualGuideUrl: plat?.commentGuideUrl || plat?.manageUrl || '',
          taskAllowsComment: true
        }
      } else {
        if (!commentText) {
          blockers.push({ code: 'comment_text_required', message: '已启用评论区引流，请填写关键词主评论（默认为别名名称）' })
        }
        commentPlan = {
          enabled: true,
          pinEnabled: requestedPin,
          mode: requestedPin ? 'auto_comment_and_pin' : 'auto_comment_only',
          text: commentText,
          ...commentPayloadBase,
          reason: requestedPin
            ? `确认作品发布并取得标识后：发关键词主评「${commentText}」并置顶核验，再按所选回复「${methodSummary}」`
            : `确认作品发布并取得标识后：发关键词主评「${commentText}」，再按所选回复「${methodSummary}」`,
          manualGuideUrl: plat?.commentGuideUrl || plat?.manageUrl || '',
          taskAllowsComment: true
        }
      }

      if (account.platform === 'douyin') {
        promotionHints.push(`抖音小号新版引流方案：${trafficPlan.summary}；跳过星图挂载、关闭站外同步；发布后 24 小时内回填番茄达人中心`)
      } else if (trafficPlan.titleTopic?.enabled) {
        warnings.push(`${plat?.name}已开启标题引流（#${trafficPlan.titleTopic.topic}），请留意跨平台审核规则`)
      }
    } else {
      // promotionType === 'none'
      if (account.platform === 'channels') {
        promotionHints.push('视频号站内合规路径：完整授权解说，可走创作分成/互选广告；避免大字覆盖与截断诱跳')
      } else if (account.platform === 'kuaishou') {
        promotionHints.push('快手站内合规路径：完整授权解说，商业化优先核验磁力聚星官方短剧挂载')
      } else if (account.platform === 'xiaohongshu') {
        promotionHints.push('小红书站内合规路径：原创观剧点评，商业合作走蒲公英报备；建议优先 fill/draft，遇风控即停')
      }
    }

    // Fact-check reminder for "免费看全集 / 已完结"
    if (/免费看全集|全集免费|已完结/.test(`${title} ${description} ${commentPlan.text || ''}`)) {
      const badge = resolveLeftPromoBadge(settings.aliasConfig)
      if (promotionType === 'alias' && (!badge.freeVerified || !badge.completedVerified)) {
        warnings.push('文案或评论含「免费看全集/已完结」，但免费或完结事实核验未全部提供依据，请核实后调整')
      } else {
        warnings.push('文案含「免费看全集/已完结」表述，请确保当期剧目免费与完结状态属实，未核实请删除')
      }
    }

    if (useFanqiePoster && promotionType === 'alias') {
      warnings.push('已选用番茄页面原剧封面：海报图面通常印有真实剧名，请确认当期别名任务规则允许，否则建议切回「第 5 步确认成片封面」')
    }

    if (account.platform === 'xiaohongshu' && mode === 'publish') {
      warnings.push('小红书风控严格：自动点击发布后若弹出验证码/滑块/资质拦截，将立即停止并提示官方页续办，绝不绕过')
    }

    if (account.authStatus === 'identity_mismatch') {
      blockers.push({ code: 'identity_mismatch', message: '上次检测发现登录身份不匹配，请重新授权确认账号后再发' })
    } else if (!dryRun && plat?.integrated && account.authStatus !== 'logged_in') {
      warnings.push(`当前账号登录状态为「${account.authStatus}」，进入发布时将再次实测登录态，过期会自动拦截`)
    }

    const dedupeKey = buildDedupeKey({
      projectId: bundle.project.id,
      videoFingerprint: activeVideo?.fingerprint || `missing-${editionKey}`,
      platform: account.platform,
      accountId: account.id,
      promotionType,
      taskName,
      mode
    })
    const duplicateOf = activeVideo ? _findExistingDuplicate(dedupeKey, { dryRun }) : null
    if (duplicateOf && !allowDuplicate) {
      warnings.push(`检测到去重命中：同成片已在该账号存在「${duplicateOf.status}」记录（批次 ${duplicateOf.jobId.slice(0, 10)}），将自动跳过防重复；如需重发请勾选「忽略历史去重」`)
    } else if (activeVideo && !allowDuplicate) {
      const unverifiedPrev = _findUnverifiedHistory(dedupeKey, { dryRun })
      if (unverifiedPrev) {
        warnings.push(`提示：上次尝试（批次 ${unverifiedPrev.jobId.slice(0, 10)}）处于未确认/未完成状态，本次不会被去重跳过，点击确认后将正常重新发起发布`)
      }
    }

    return {
      accountId: account.id,
      platform: account.platform,
      platformName: plat?.name || account.platform,
      platformIntegrated: !!plat?.integrated,
      platformStatusLabel: plat?.statusLabel || '',
      officialUploadUrl: plat?.creatorUrl || '',
      officialManageUrl: plat?.manageUrl || '',
      officialCommentUrl: plat?.commentGuideUrl || plat?.manageUrl || '',
      accountLabel: account.label,
      accountRole: account.role,
      expectedIdentity: account.expectedIdentity || '',
      verifiedIdentity: account.verifiedIdentity || '',
      authStatus: account.authStatus,
      profileKey: `${account.platform}/${account.id}`,
      promotionType,
      edition: editionKey,
      editionLabel: edInfo.label || editionKey,
      editionTopTitle: edInfo.meta?.topTitle || '',
      editionLeftBadge: edInfo.meta?.leftBadgeText || '',
      editionConfigHash: activeVideo?.configHash || edInfo.currentConfigHash || '',
      editionConfirmed: !!activeVideo?.confirmed,
      editionStale: !!edInfo.stale,
      taskId,
      taskName,
      taskAuthorized,
      platformAliasPermitted,
      commercialDisclosureConfirmed,
      commercialDeclaration,
      title,
      description,
      hashtags,
      mentions,
      taskRequirements: bundle.taskRequirements || null,
      contentScheme,
      platformContent,
      trafficPlan,
      commentPlan,
      coverSource,
      coverPath: activeCover?.path || '',
      coverRelativePath: activeCover?.relativePath || '',
      coverFingerprint: activeCover?.fingerprint || '',
      videoPath: activeVideo?.path || '',
      videoRelativePath: activeVideo?.relativePath || '',
      videoName: activeVideo?.name || `${editionKey}-final.mp4`,
      videoFingerprint: activeVideo?.fingerprint || '',
      mode,
      dedupeKey,
      duplicateOf,
      willSkipDuplicate: !!(duplicateOf && !allowDuplicate),
      blockers,
      warnings,
      promotionHints,
      canExecute: blockers.length === 0
    }
  }

  function _targetsDigest(evaluatedTargets) {
    const canonical = evaluatedTargets.map((t) => ({
      accountId: t.accountId,
      platform: t.platform,
      edition: t.edition,
      videoFingerprint: t.videoFingerprint,
      promotionType: t.promotionType,
      taskName: t.taskName,
      commercialDisclosureConfirmed: t.commercialDisclosureConfirmed,
      title: t.title,
      description: t.description,
      hashtags: t.hashtags,
      mentions: t.mentions || [],
      coverSource: t.coverSource || 'video_frame',
      coverRelativePath: t.coverRelativePath || '',
      coverFingerprint: t.coverFingerprint || '',
      trafficPlan: t.trafficPlan ? {
        collection: { enabled: !!t.trafficPlan.collection?.enabled, name: t.trafficPlan.collection?.name || '', description: t.trafficPlan.collection?.description || '' },
        titleTopic: { enabled: !!t.trafficPlan.titleTopic?.enabled, topic: t.trafficPlan.titleTopic?.topic || '' },
        comment: {
          enabled: !!t.trafficPlan.comment?.enabled,
          pinEnabled: !!t.trafficPlan.comment?.pinEnabled,
          keywordText: t.trafficPlan.comment?.keywordText || '',
          methods: t.trafficPlan.comment?.methods || {},
          textReplies: t.trafficPlan.comment?.textReplies || [],
          imageId: t.trafficPlan.comment?.imageId || '',
          acrosticText: t.trafficPlan.comment?.acrosticText || ''
        }
      } : null,
      commentPlan: {
        enabled: !!t.commentPlan?.enabled,
        pinEnabled: !!t.commentPlan?.pinEnabled,
        mode: t.commentPlan?.mode || 'not_applicable',
        text: t.commentPlan?.text || '',
        methods: t.commentPlan?.methods || {},
        textReplies: t.commentPlan?.textReplies || [],
        imageId: t.commentPlan?.imageId || '',
        acrosticText: t.commentPlan?.acrosticText || ''
      },
      mode: t.mode
    }))
    return createHash('sha256').update(JSON.stringify(canonical)).digest('hex').slice(0, 24)
  }

  async function prepareConfirmation(rawPayload) {
    await _ensureLoaded()
    const payload = stripSensitiveKeys(rawPayload || {})
    const projectId = String(payload.projectId || '').trim()
    if (!projectId) throw makeHttpError(400, '缺少 projectId')

    const bundle = await getProjectBundle(projectId)
    if (!bundle.video && !bundle.editions?.starmap?.exists && !bundle.editions?.alias?.exists) {
      throw makeHttpError(400, '该项目还没有可发布的成片，请先完成成片渲染或导出分版')
    }

    const mode = ALLOWED_MODES.has(payload.mode) ? payload.mode : 'fill'
    const dryRun = !!payload.dryRun
    const allowDuplicate = !!payload.allowDuplicate
    const rawTargets = Array.isArray(payload.targets) ? payload.targets : []
    if (!rawTargets.length) throw makeHttpError(400, '请至少选择一个发布目标账号')

    const seenAccounts = new Set()
    const evaluated = []
    for (const rawTarget of rawTargets) {
      const accountId = String(rawTarget?.accountId || '').trim()
      if (!accountId || seenAccounts.has(accountId)) continue
      seenAccounts.add(accountId)
      const acc = accounts.find((a) => a.id === accountId)
      if (!acc) throw makeHttpError(404, `目标账号不存在：${accountId}`)
      if (!dryRun && !payload.mockBaseUrl && acc.sandbox) {
        throw makeHttpError(400, `账号「${acc.label}」是沙箱模拟账号，不能用于真实发布`)
      }
      evaluated.push(_evaluateTarget({
        bundle,
        account: acc,
        rawTarget,
        globalMeta: payload.globalMeta || {},
        mode,
        dryRun,
        allowDuplicate
      }))
    }
    if (!evaluated.length) throw makeHttpError(400, '没有有效的目标账号')

    const blockedCount = evaluated.filter((t) => !t.canExecute).length
    const allTargetVideosConfirmed = evaluated.every((t) => t.editionConfirmed && !t.editionStale)
    const videoConfirmed = allTargetVideosConfirmed
    const readyToConfirm = videoConfirmed && blockedCount === 0
    const digest = _targetsDigest(evaluated)
    let confirmationToken = null
    if (readyToConfirm) {
      confirmationToken = `conf-${randomUUID().replace(/-/g, '').slice(0, 20)}`
      confirmations.handles[confirmationToken] = {
        projectId: bundle.project.id,
        videoFingerprint: bundle.video?.fingerprint || evaluated[0]?.videoFingerprint || '',
        digest,
        mode,
        dryRun,
        createdAtMs: Date.now()
      }
      await _saveConfirmations()
    }

    return {
      ok: true,
      project: bundle.project,
      video: bundle.video,
      cover: bundle.cover,
      editions: bundle.editions,
      mode,
      dryRun,
      videoConfirmed,
      blockedCount,
      readyToConfirm,
      confirmationToken,
      targets: evaluated,
      summary: {
        total: evaluated.length,
        integratedCount: evaluated.filter((t) => t.platformIntegrated).length,
        notIntegratedCount: evaluated.filter((t) => !t.platformIntegrated).length,
        duplicateSkipCount: evaluated.filter((t) => t.willSkipDuplicate).length,
        starmapCount: evaluated.filter((t) => t.promotionType === 'starmap').length,
        aliasCount: evaluated.filter((t) => t.promotionType === 'alias').length,
        autoCommentCount: evaluated.filter((t) => t.commentPlan?.enabled && String(t.commentPlan.mode).startsWith('auto_')).length,
        blockedCount
      }
    }
  }

  async function createJob(rawPayload) {
    await _ensureLoaded()
    const confirmationToken = String(rawPayload?.confirmationToken || '').trim()
    const payload = stripSensitiveKeys(rawPayload || {})
    const projectId = String(payload.projectId || '').trim()
    const mode = ALLOWED_MODES.has(payload.mode) ? payload.mode : 'fill'
    const dryRun = !!payload.dryRun
    const allowDuplicate = !!payload.allowDuplicate
    const mockBaseUrl = payload.mockBaseUrl ? validateLoopbackBaseUrl(payload.mockBaseUrl) : ''
    const headless = !!payload.headless

    // Rapid double-click protection on confirmationToken
    if (confirmationToken) {
      if (inFlightConfirmTokens.has(confirmationToken)) {
        throw makeHttpError(409, '请勿重复点击：该确认批次正在提交中，已拦截重复创建')
      }
      inFlightConfirmTokens.add(confirmationToken)
    }

    try {
      if (!projectId) throw makeHttpError(400, '缺少 projectId')
      const bundle = await getProjectBundle(projectId)
      if (!bundle.video && !bundle.editions?.starmap?.exists && !bundle.editions?.alias?.exists) {
        throw makeHttpError(400, '该项目还没有可发布的成片')
      }

      const rawTargets = Array.isArray(payload.targets) ? payload.targets : []
      if (!rawTargets.length) throw makeHttpError(400, '请至少选择一个发布目标账号')

      const seenAccounts = new Set()
      const evaluated = []
      for (const rawTarget of rawTargets) {
        const accountId = String(rawTarget?.accountId || '').trim()
        if (!accountId || seenAccounts.has(accountId)) continue
        seenAccounts.add(accountId)
        const acc = accounts.find((a) => a.id === accountId)
        if (!acc) throw makeHttpError(404, `目标账号不存在：${accountId}`)
        if (!dryRun && !mockBaseUrl && acc.sandbox) {
          throw makeHttpError(400, `账号「${acc.label}」是沙箱模拟账号，不能用于真实发布`)
        }
        evaluated.push(_evaluateTarget({
          bundle,
          account: acc,
          rawTarget,
          globalMeta: payload.globalMeta || {},
          mode,
          dryRun,
          allowDuplicate
        }))
      }

      const blocked = evaluated.filter((t) => !t.canExecute)
      if (blocked.length) {
        throw makeHttpError(400, `存在 ${blocked.length} 个目标未通过发布前校验：${blocked[0].accountLabel} - ${blocked[0].blockers[0]?.message}`, { blocked })
      }

      const digest = _targetsDigest(evaluated)
      if (!dryRun) {
        const tok = confirmations.handles[confirmationToken]
        if (!tok || tok.projectId !== bundle.project.id || tok.digest !== digest || tok.mode !== mode || tok.dryRun !== false) {
          throw makeHttpError(400, '未经针对当前成片和目标账号列表的明确确认（confirmationToken 无效、已使用或内容已变更），禁止向真实账号发片')
        }
        delete confirmations.handles[confirmationToken]
        await _saveConfirmations()
      } else if (confirmationToken) {
        const tok = confirmations.handles[confirmationToken]
        if (!tok || tok.projectId !== bundle.project.id || tok.digest !== digest) {
          throw makeHttpError(409, '确认令牌已使用或摘要与当前目标不一致（已拦截重复点击），请重新核对确认页')
        }
        delete confirmations.handles[confirmationToken]
        await _saveConfirmations()
      } else if (!payload.confirmed) {
        throw makeHttpError(400, '缺少明确确认标记（confirmed / confirmationToken）')
      }

      const now = new Date().toISOString()
      const jobId = `pub-${Date.now().toString(36)}-${randomUUID().slice(0, 6)}`
      const items = evaluated.map((t, index) => {
        const plat = PLATFORM_MAP.get(t.platform)
        const itemId = `item-${index + 1}-${randomUUID().slice(0, 5)}`
        const steps = _makeInitialSteps(t.promotionType, t.commentPlan, t.trafficPlan)
        if (t.willSkipDuplicate) {
          steps.publish.state = 'skipped_duplicate'
          steps.publish.stateLabel = '去重跳过'
          steps.publish.summary = `命中历史批次 ${t.duplicateOf.jobId}`
          if (steps.comment.state === 'pending') {
            steps.comment.state = 'not_applicable'
            steps.comment.stateLabel = COMMENT_STEP_LABELS.not_applicable
            steps.comment.reason = '作品已去重跳过，不重复发评论'
          }
          if (steps.pin.state === 'pending') {
            steps.pin.state = 'not_applicable'
            steps.pin.stateLabel = PIN_STEP_LABELS.not_applicable
          }
          return {
            ...t,
            itemId,
            status: 'skipped_duplicate',
            stage: 'done',
            progress: 100,
            attempts: 0,
            steps,
            resumeAction: 'full',
            receipt: makeReceipt(plat, {
              receiptState: t.duplicateOf.status === 'under_review'
                ? 'under_review'
                : (t.duplicateOf.status === 'submitted' ? 'submitted' : 'published'),
              kind: 'skipped_duplicate',
              simulated: dryRun,
              stageReached: 'preflight',
              duplicateOf: t.duplicateOf,
              summary: `去重保护：同成片已存在于批次 ${t.duplicateOf.jobId}（${t.duplicateOf.status}），已跳过防重复发片`
            }),
            errorCode: null,
            errorMessage: '',
            needsDuplicateCheck: false,
            needsCommentCheck: false,
            duplicateChecked: false,
            duplicateCheckResult: null,
            commentChecked: false,
            commentCheckResult: null,
            logs: [`[${now}] 命中去重键 ${t.dedupeKey}，自动跳过防重复`],
            createdAt: now,
            updatedAt: now
          }
        }
        return {
          ...t,
          itemId,
          status: 'queued',
          stage: 'queued',
          progress: 0,
          attempts: 0,
          steps,
          resumeAction: 'full',
          receipt: null,
          errorCode: null,
          errorMessage: '',
          needsDuplicateCheck: false,
          needsCommentCheck: false,
          duplicateChecked: false,
          duplicateCheckResult: null,
          commentChecked: false,
          commentCheckResult: null,
          interruptedStage: null,
          logs: [`[${now}] 已加入发布队列（${dryRun ? '沙箱模拟' : (mockBaseUrl ? '本地模拟浏览器' : '真实执行')} · ${mode} · 版本 ${t.editionLabel}）`],
          createdAt: now,
          updatedAt: now
        }
      })

      const job = {
        id: jobId,
        projectId: bundle.project.id,
        projectName: bundle.project.name,
        videoName: bundle.video?.name || evaluated[0]?.videoName || 'final.mp4',
        videoFingerprint: bundle.video?.fingerprint || evaluated[0]?.videoFingerprint || '',
        mode,
        dryRun,
        mockBaseUrl: mockBaseUrl || undefined,
        headless: headless || undefined,
        confirmedAt: now,
        createdAt: now,
        updatedAt: now,
        finishedAt: null,
        status: 'running',
        counts: {},
        items
      }
      _recomputeJobSummary(job)
      jobs.push(job)
      await _saveJobs()

      if (items.some((i) => i.status === 'queued')) {
        void _drainQueue(jobId, Number(payload.sandboxStepDelayMs) || 0)
      }
      return job
    } finally {
      if (confirmationToken) inFlightConfirmTokens.delete(confirmationToken)
    }
  }

  function _appendItemLog(item, msg) {
    const stamp = new Date().toISOString().slice(11, 19)
    item.logs = [...(item.logs || []).slice(-49), `[${stamp}] ${sanitizeText(msg)}`]
    item.updatedAt = new Date().toISOString()
  }

  async function _executeSandboxItem(job, item, runnerState, stepDelayMs) {
    const plat = PLATFORM_MAP.get(item.platform)
    const acc = accounts.find((a) => a.id === item.accountId)
    const beh = acc?.sandboxBehavior || {}
    const delay = Math.max(0, Number(beh.stepDelayMs ?? stepDelayMs ?? 12))
    const sleep = (ms) => new Promise((r) => setTimeout(r, ms))
    const isCancelled = () => runnerState.cancelled || runnerState.cancelItemIds.has(item.itemId)

    const stages = [
      ['opening_page', 12, `沙箱：打开${plat?.name}账号专属隔离会话（${item.profileKey}）与官方发布页`],
      ['checking_login', 24, `沙箱：校验${plat?.name}登录态（不读取明文凭据）`],
      ['verifying_identity', 36, `沙箱：核验${plat?.name}当前登录账号身份`]
    ]

    for (const [st, pct, msg] of stages) {
      if (isCancelled()) return 'cancelled'
      item.stage = st
      item.progress = pct
      _appendItemLog(item, msg)
      await _saveJobs()
      if (delay) await sleep(delay)
    }

    const failCode = beh.failCode || (
      acc?.authStatus === 'expired' ? 'login_expired'
        : acc?.authStatus === 'unauthorized' ? 'login_expired'
          : acc?.authStatus === 'identity_mismatch' ? 'identity_mismatch'
            : acc?.authStatus === 'needs_verification' ? 'needs_manual_verification'
              : ''
    )

    if (failCode === 'login_expired') {
      if (acc) {
        acc.authStatus = 'expired'
        acc.lastAuthMessage = `沙箱发布执行时检测到${plat?.name}登录态已过期`
        acc.updatedAt = new Date().toISOString()
        await _saveAccounts()
      }
      item.status = 'login_expired'
      item.stage = 'stopped'
      item.errorCode = 'login_expired'
      item.errorMessage = `${plat?.name}登录态已过期，请点击「重新授权」本人扫码后再重试`
      item.receipt = makeReceipt(plat, {
        receiptState: 'failed',
        kind: 'login_expired',
        simulated: true,
        stageReached: 'checking_login',
        stoppedAtStep: '登录态失效',
        unfinishedSteps: [`点击「重新授权」完成${plat?.name}官方扫码登录`, '授权后点击单项重试'],
        officialResumeUrl: plat?.loginUrl || plat?.creatorUrl,
        resumeHint: '未触发上传或提交，重新扫码后可直接安全重试。',
        summary: item.errorMessage
      })
      _appendItemLog(item, item.errorMessage)
      return 'done'
    }

    if (failCode === 'identity_mismatch') {
      const actualId = beh.actualIdentity || '其他误登账号'
      if (acc) {
        acc.authStatus = 'identity_mismatch'
        acc.verifiedIdentity = actualId
        acc.lastAuthMessage = `防切错号拦截：期望「${item.expectedIdentity || item.accountLabel}」，实际「${actualId}」`
        acc.updatedAt = new Date().toISOString()
        await _saveAccounts()
      }
      item.verifiedIdentity = actualId
      item.status = 'identity_mismatch'
      item.stage = 'stopped'
      item.errorCode = 'identity_mismatch'
      item.errorMessage = `防切错号拦截：期望「${item.expectedIdentity || item.accountLabel}」，实际检测到「${actualId}」，已中止上传与发布`
      item.receipt = makeReceipt(plat, {
        receiptState: 'failed',
        kind: 'identity_mismatch',
        simulated: true,
        stageReached: 'verifying_identity',
        stoppedAtStep: '账号身份一致性核验',
        unfinishedSteps: ['重新授权并切换至正确目标账号', '身份匹配后点击单项重试'],
        officialResumeUrl: plat?.loginUrl || plat?.creatorUrl,
        resumeHint: '已阻止切错号上传与发布，绝不跨号复用登录态。',
        summary: item.errorMessage
      })
      _appendItemLog(item, item.errorMessage)
      return 'done'
    }

    if (failCode === 'needs_manual_verification') {
      item.status = 'needs_manual_verification'
      item.stage = 'stopped'
      item.errorCode = 'needs_manual_verification'
      item.errorMessage = `触发${plat?.name}安全验证弹窗，系统禁止绕过，请本人完成验证后再重试`
      item.receipt = makeReceipt(plat, {
        receiptState: 'awaiting_confirmation',
        kind: 'needs_manual_verification',
        simulated: true,
        stageReached: 'checking_login',
        stoppedAtStep: '平台安全验证弹窗',
        unfinishedSteps: [`本人完成${plat?.name}安全验证`, '验证通过后单项重试或从官方页续办'],
        officialResumeUrl: plat?.creatorUrl,
        resumeHint: '平台弹出滑块/短信/扫码安全验证，严禁绕过。',
        summary: item.errorMessage
      })
      _appendItemLog(item, item.errorMessage)
      return 'done'
    }

    if (failCode === 'qualification_missing') {
      item.status = 'qualification_missing'
      item.stage = 'stopped'
      item.errorCode = 'qualification_missing'
      item.errorMessage = `${plat?.name}账号资质或发布权限缺失，已暂停并指引官方页补办`
      item.receipt = makeReceipt(plat, {
        receiptState: 'awaiting_confirmation',
        kind: 'qualification_missing',
        simulated: true,
        stageReached: 'opening_page',
        stoppedAtStep: '账号资质与发布权限核验',
        unfinishedSteps: [`前往 ${plat?.creatorUrl} 完成实名认证或开通发布权限`, '补齐后返回工作台重试'],
        officialResumeUrl: plat?.creatorUrl,
        resumeHint: '当前账号缺少平台要求的发布资质，未触发任何提交。',
        summary: item.errorMessage
      })
      _appendItemLog(item, item.errorMessage)
      return 'done'
    }

    item.verifiedIdentity = acc?.verifiedIdentity || item.expectedIdentity || item.accountLabel

    const uploadStages = [
      ['uploading', 55, `沙箱：向${plat?.name}上传成片 ${item.videoName}`],
      ['filling_form', 75, `沙箱：填写${plat?.name}标题「${item.title.slice(0, 20)}」、描述、话题与声明`],
      ['attaching_task', 84, item.promotionType === 'starmap' ? `沙箱：挂载星图任务「${item.taskName}」` : `沙箱：${item.promotionType === 'alias' ? '抖音别名模式（跳过星图、关闭站外同步）' : '站内合规模式（无站外导流话术）'}`]
    ]
    for (const [st, pct, msg] of uploadStages) {
      if (isCancelled()) return 'cancelled'
      item.stage = st
      item.progress = pct
      _appendItemLog(item, msg)
      await _saveJobs()
      if (delay) await sleep(delay)

      if (st === 'uploading' && failCode === 'upload_failed') {
        item.status = 'failed'
        item.stage = 'stopped'
        item.errorCode = 'upload_failed'
        item.errorMessage = `${plat?.name}沙箱模拟上传中断（网络波动），未触发提交，可对该账号单独重试，不影响其余账号`
        item.receipt = makeReceipt(plat, {
          receiptState: 'failed',
          kind: 'upload_failed',
          simulated: true,
          stageReached: 'uploading',
          stoppedAtStep: '视频上传与转码',
          unfinishedSteps: ['恢复网络后点击单项重试', `或从 ${plat?.creatorUrl} 手动续传`],
          officialResumeUrl: plat?.creatorUrl,
          resumeHint: '上传阶段中断，未进入提交阶段，可安全直接重试。',
          summary: item.errorMessage
        })
        _appendItemLog(item, item.errorMessage)
        return 'done'
      }
      if (st === 'attaching_task' && failCode === 'starmap_attach_failed') {
        item.status = 'starmap_attach_failed'
        item.stage = 'stopped'
        item.errorCode = 'starmap_attach_failed'
        item.errorMessage = `星图任务「${item.taskName}」挂载失败或账号无资格，已中止防错发`
        item.receipt = makeReceipt(plat, {
          receiptState: 'failed',
          kind: 'starmap_attach_failed',
          simulated: true,
          stageReached: 'attaching_task',
          stoppedAtStep: '星图任务挂载',
          unfinishedSteps: ['核实星图任务名称与账号资格后重试'],
          officialResumeUrl: plat?.creatorUrl,
          resumeHint: '未触发发布提交，防错发拦截生效。',
          summary: item.errorMessage
        })
        _appendItemLog(item, item.errorMessage)
        return 'done'
      }
    }

    if (isCancelled()) return 'cancelled'

    if (item.mode === 'fill') {
      item.status = 'filled_awaiting_submit'
      item.stage = 'ready_for_manual_submit'
      item.progress = 95
      item.receipt = makeReceipt(plat, {
        receiptState: 'awaiting_confirmation',
        kind: 'filled_awaiting_submit',
        simulated: true,
        stageReached: 'ready_for_manual_submit',
        stoppedAtStep: '提交前人工确认（fill 模式）',
        unfinishedSteps: [`核对${plat?.name}表单并亲自点击发表/发布`],
        officialResumeUrl: plat?.creatorUrl,
        resumeHint: 'fill 模式仅上传填表，不自动点击提交，绝不伪报已发布。',
        summary: `${plat?.name}沙箱填表完成（待确认），未点击发布`
      })
      _appendItemLog(item, item.receipt.summary)
      return 'done'
    }

    if (item.mode === 'draft' || beh.receiptState === 'draft') {
      item.status = 'draft'
      item.stage = 'done'
      item.progress = 100
      item.receipt = makeReceipt(plat, {
        receiptState: 'draft',
        kind: 'draft',
        simulated: true,
        stageReached: 'done',
        stoppedAtStep: '草稿已保存（未公开发布）',
        unfinishedSteps: [`可在 ${plat?.manageUrl} 查看草稿并手动发布`],
        officialResumeUrl: plat?.manageUrl,
        postId: `sandbox-draft-${item.platform}-${randomUUID().slice(0, 6)}`,
        publishedUrl: `${plat?.manageUrl || ''}#sandbox-draft`,
        summary: `${plat?.name}沙箱草稿保存成功（草稿态，未公开发布）`
      })
      _appendItemLog(item, item.receipt.summary)
      return 'done'
    }

    // publish mode
    item.stage = 'submitting'
    item.progress = 92
    _appendItemLog(item, `沙箱：向${plat?.name}提交官方发布并等待回执…`)
    await _saveJobs()
    if (delay) await sleep(delay)
    if (isCancelled()) return 'cancelled'

    if (failCode === 'submitted_unverified' || failCode === 'unknown' || beh.receiptState === 'unknown') {
      item.status = 'submitted_unverified'
      item.stage = 'verifying_receipt'
      item.progress = 96
      item.needsDuplicateCheck = true
      item.errorCode = 'submitted_unverified'
      item.errorMessage = `${plat?.name}沙箱：已提交但未拿到可靠成功回执（未知状态），重试前必须先查重`
      item.receipt = makeReceipt(plat, {
        receiptState: 'unknown',
        kind: 'submitted_unverified',
        simulated: true,
        stageReached: 'submitting',
        stoppedAtStep: '核验提交回执（状态未知）',
        unfinishedSteps: ['点击「自动查重」或到官方作品管理页核查是否已入库', '确认未重复后才允许重试'],
        officialResumeUrl: plat?.manageUrl,
        resumeHint: '缺少可靠回执，系统已锁定重试直到完成查重。',
        needsDuplicateCheck: true,
        summary: item.errorMessage
      })
      _appendItemLog(item, item.errorMessage)
      return 'done'
    }

    if (failCode === 'verify_after_submit') {
      item.status = 'needs_manual_verification'
      item.stage = 'submitting'
      item.progress = 94
      item.needsDuplicateCheck = true
      item.errorCode = 'needs_manual_verification'
      item.errorMessage = `${plat?.name}点击发布后弹出安全验证，已停止并禁止绕过，请本人验证后先查重`
      item.receipt = makeReceipt(plat, {
        receiptState: 'awaiting_confirmation',
        kind: 'needs_manual_verification',
        simulated: true,
        stageReached: 'submitting',
        stoppedAtStep: '提交后安全验证弹窗',
        unfinishedSteps: ['本人完成安全验证', `前往 ${plat?.manageUrl} 查重确认状态`],
        officialResumeUrl: plat?.manageUrl,
        resumeHint: '提交后触发风控验证，禁止绕过；重试前必须先查重。',
        needsDuplicateCheck: true,
        summary: item.errorMessage
      })
      _appendItemLog(item, item.errorMessage)
      return 'done'
    }

    item.stage = 'verifying_receipt'
    item.progress = 98
    await _saveJobs()
    if (delay) await sleep(Math.min(delay, 10))

    const targetReceiptState = ['submitted', 'under_review', 'published'].includes(beh.receiptState)
      ? beh.receiptState
      : 'published'
    item.status = targetReceiptState
    item.stage = 'done'
    item.progress = 100
    item.needsDuplicateCheck = targetReceiptState === 'submitted'
    const promoTag = item.promotionType === 'starmap'
      ? `星图:${item.taskName}`
      : item.promotionType === 'alias'
        ? `别名:${item.taskName || '未备注'}`
        : '站内合规发布'
    item.receipt = makeReceipt(plat, {
      receiptState: targetReceiptState,
      kind: targetReceiptState,
      simulated: true,
      stageReached: targetReceiptState === 'submitted' ? 'submitting' : 'receipt_confirmed',
      officialResumeUrl: plat?.manageUrl,
      postId: `sandbox-${item.platform}-${randomUUID().slice(0, 8)}`,
      publishedUrl: `${plat?.manageUrl || ''}#sandbox-${targetReceiptState}`,
      needsDuplicateCheck: targetReceiptState === 'submitted',
      collectionStatus: item.promotionType === 'alias' && item.trafficPlan?.collection?.enabled ? 'selected' : 'not_applicable',
      collectionName: item.promotionType === 'alias' && item.trafficPlan?.collection?.enabled ? (item.trafficPlan.collection.name || item.taskName || '') : '',
      summary: `${plat?.name}沙箱回执：${RECEIPT_STATE_LABELS[targetReceiptState]}（${promoTag}）`
    })
    if (item.promotionType === 'alias' && item.trafficPlan?.collection?.enabled) {
      _appendItemLog(item, `沙箱：已将作品归入引流合集「${item.trafficPlan.collection.name || item.taskName || '默认合集'}」`)
    }
    _appendItemLog(item, item.receipt.summary)
    return 'done'
  }

  function _syncPublishStepFromItem(item) {
    if (!item.steps) item.steps = _makeInitialSteps(item.promotionType, item.commentPlan, item.trafficPlan)
    const ps = item.steps.publish
    const col = item.steps.collection
    if (col && item.promotionType === 'alias' && item.trafficPlan?.collection?.enabled) {
      const cState = item.receipt?.collectionStatus || (item.status === 'published' || item.status === 'draft' ? 'manual_create_needed' : 'pending')
      col.state = COLLECTION_STEP_LABELS[cState] ? cState : 'manual_create_needed'
      col.stateLabel = COLLECTION_STEP_LABELS[col.state] || col.state
      col.collectionName = item.receipt?.collectionName || item.trafficPlan.collection.name || item.taskName || ''
      col.reason = item.receipt?.collectionMessage || (col.state === 'selected'
        ? `已归入引流合集「${col.collectionName}」`
        : `未在发布页直接命中合集「${col.collectionName}」，请到合集管理创建并添加作品`)
    }
    const rState = item.receipt?.receiptState || (
      ['published', 'under_review', 'submitted', 'draft'].includes(item.status)
        ? item.status
        : (['filled_awaiting_submit', 'awaiting_confirmation', 'needs_manual_verification', 'qualification_missing'].includes(item.status)
            ? 'awaiting_confirmation'
            : (['submitted_unverified', 'unknown'].includes(item.status) ? 'unknown' : 'failed'))
    )
    ps.state = rState
    ps.stateLabel = RECEIPT_STATE_LABELS[rState] || rState
    if (item.receipt?.postId) ps.postId = item.receipt.postId
    if (item.receipt?.publishedUrl) ps.publishedUrl = item.receipt.publishedUrl
    if (item.verifiedIdentity) ps.verifiedIdentity = item.verifiedIdentity
    ps.verifiedAt = item.receipt?.verifiedAt || new Date().toISOString()
    ps.summary = item.receipt?.summary || item.errorMessage || ''
    ps.errorCode = item.errorCode || null
  }

  async function _executeSandboxCommentAndPin(job, item, runnerState, stepDelayMs, { pinOnly = false } = {}) {
    const plat = PLATFORM_MAP.get(item.platform)
    const acc = accounts.find((a) => a.id === item.accountId)
    const beh = acc?.sandboxBehavior || {}
    const delay = Math.max(0, Number(beh.stepDelayMs ?? stepDelayMs ?? 10))
    const sleep = (ms) => new Promise((r) => setTimeout(r, ms))
    const isCancelled = () => runnerState.cancelled || runnerState.cancelItemIds.has(item.itemId)
    const now = () => new Date().toISOString()

    if (!item.steps) item.steps = _makeInitialSteps(item.promotionType, item.commentPlan)
    const ps = item.steps.publish
    const cs = item.steps.comment
    const pin = item.steps.pin
    const postId = ps.postId || item.receipt?.postId || ''
    const postUrl = ps.publishedUrl || item.receipt?.publishedUrl || plat?.commentGuideUrl || plat?.manageUrl || ''
    const guideUrl = postUrl || plat?.commentGuideUrl || plat?.manageUrl || ''

    if (!pinOnly) {
      if (isCancelled()) return 'cancelled'
      item.stage = 'commenting'
      item.progress = 88
      cs.state = 'running'
      cs.stateLabel = COMMENT_STEP_LABELS.running
      cs.attempts = (cs.attempts || 0) + 1
      cs.targetPostId = postId
      cs.commentText = item.commentPlan?.text || cs.commentText || ''
      _appendItemLog(item, `沙箱：以发布账号「${item.verifiedIdentity || item.accountLabel}」向作品 ${postId} 发表已确认评论…`)
      await _saveJobs()
      if (delay) await sleep(delay)
      if (isCancelled()) return 'cancelled'

      const cFail = beh.commentFailCode || ''
      if (cFail === 'identity_mismatch') {
        cs.state = 'failed'
        cs.stateLabel = COMMENT_STEP_LABELS.failed
        cs.reason = '评论前核验发现当前登录身份与发布账号不一致，已中止评论防串号'
        pin.state = 'waiting_comment'
        pin.stateLabel = PIN_STEP_LABELS.waiting_comment
        item.status = 'comment_failed'
        item.stage = 'stopped'
        item.errorCode = 'comment_identity_mismatch'
        item.errorMessage = cs.reason
        _appendItemLog(item, cs.reason)
        return 'done'
      }
      if (cFail === 'post_mismatch') {
        cs.state = 'failed'
        cs.stateLabel = COMMENT_STEP_LABELS.failed
        cs.reason = `评论前核验作品标识不匹配（期望 ${postId}），已中止评论`
        pin.state = 'waiting_comment'
        pin.stateLabel = PIN_STEP_LABELS.waiting_comment
        item.status = 'comment_failed'
        item.stage = 'stopped'
        item.errorCode = 'comment_post_mismatch'
        item.errorMessage = cs.reason
        _appendItemLog(item, cs.reason)
        return 'done'
      }
      if (cFail === 'comment_unknown') {
        cs.state = 'unknown'
        cs.stateLabel = COMMENT_STEP_LABELS.unknown
        cs.reason = '评论已点击提交但未拿到可靠回执（状态不明），重试前请先查询评论状态防重复评论'
        pin.state = 'waiting_comment'
        pin.stateLabel = PIN_STEP_LABELS.waiting_comment
        item.status = 'comment_unverified'
        item.stage = 'stopped'
        item.needsCommentCheck = true
        item.errorCode = 'comment_unverified'
        item.errorMessage = cs.reason
        _appendItemLog(item, cs.reason)
        return 'done'
      }
      if (cFail === 'comment_failed') {
        cs.state = 'failed'
        cs.stateLabel = COMMENT_STEP_LABELS.failed
        cs.reason = '沙箱模拟发评失败（网络超时），作品已发布不重发，可仅重试评论与置顶'
        pin.state = 'waiting_comment'
        pin.stateLabel = PIN_STEP_LABELS.waiting_comment
        item.status = 'comment_failed'
        item.stage = 'stopped'
        item.errorCode = 'comment_failed'
        item.errorMessage = cs.reason
        _appendItemLog(item, cs.reason)
        return 'done'
      }

      cs.state = 'commented'
      cs.stateLabel = COMMENT_STEP_LABELS.commented
      cs.commentId = cs.commentId || `cmt-${item.platform}-${randomUUID().slice(0, 8)}`
      cs.authorIdentity = item.verifiedIdentity || item.expectedIdentity || item.accountLabel
      cs.targetPostId = postId
      cs.verifiedAt = now()
      const methods = item.commentPlan?.methods || {}
      const repRes = { text: null, image: null, acrostic: null }
      const repSummaryParts = []
      if (methods.text) {
        const lines = Array.isArray(item.commentPlan?.textReplies) ? item.commentPlan.textReplies : []
        repRes.text = { sent: lines.length, total: lines.length, lines }
        repSummaryParts.push(`文字拆字 ${lines.length} 条`)
        _appendItemLog(item, `沙箱：已向关键词主评 ${cs.commentId} 回复文字拆字引流（${lines.join(' / ')}）`)
      }
      if (methods.image) {
        repRes.image = { sent: true, imageId: item.commentPlan?.imageId || '', imageName: item.commentPlan?.imageName || '' }
        repSummaryParts.push(`引流图片（${item.commentPlan?.imageName || item.commentPlan?.imageId}）`)
        _appendItemLog(item, `沙箱：已向关键词主评 ${cs.commentId} 回复引流图「${item.commentPlan?.imageName || item.commentPlan?.imageId}」`)
      }
      if (methods.acrostic) {
        repRes.acrostic = { sent: true }
        repSummaryParts.push('藏头诗回复')
        _appendItemLog(item, `沙箱：已向关键词主评 ${cs.commentId} 回复藏头诗引流`)
      }
      cs.repliesResult = repRes
      cs.reason = repSummaryParts.length
        ? `关键词主评已发（${cs.commentId}）并回复：${repSummaryParts.join(' + ')}`
        : `关键词主评已发布（commentId: ${cs.commentId}）`
      cs.manualGuideUrl = guideUrl
      _appendItemLog(item, `沙箱：${cs.reason}`)
      await _saveJobs()
    }

    if (!item.commentPlan?.pinEnabled) {
      pin.state = 'not_applicable'
      pin.stateLabel = PIN_STEP_LABELS.not_applicable
      pin.reason = '未启用评论置顶'
      item.status = 'published'
      item.stage = 'done'
      item.progress = 100
      return 'done'
    }

    if (isCancelled()) return 'cancelled'
    item.stage = 'pinning'
    item.progress = 94
    pin.state = 'running'
    pin.stateLabel = PIN_STEP_LABELS.running
    pin.attempts = (pin.attempts || 0) + 1
    pin.targetPostId = postId
    pin.manualGuideUrl = guideUrl
    _appendItemLog(item, `沙箱：对作品 ${postId} 的评论 ${cs.commentId} 执行置顶并回读核验（第 ${pin.attempts} 次）…`)
    await _saveJobs()
    if (delay) await sleep(delay)
    if (isCancelled()) return 'cancelled'

    const pFail = beh.pinFailCode || ''
    if (pFail === 'existing_pin_exists') {
      pin.state = 'existing_pin_preserved'
      pin.stateLabel = PIN_STEP_LABELS.existing_pin_preserved
      pin.verifiedByReadback = false
      pin.existingPinnedCommentId = beh.existingPinnedCommentId || 'cmt-existing-pin-001'
      pin.reason = `已评论，未置顶：检测到作品 ${postId} 已有其他置顶评论（${pin.existingPinnedCommentId}），按规则不自动覆盖`
      item.status = 'commented_not_pinned'
      item.stage = 'stopped'
      item.progress = 95
      item.errorCode = 'existing_pin_preserved'
      item.errorMessage = pin.reason
      _appendItemLog(item, pin.reason)
      return 'done'
    }
    if (pFail === 'pin_no_permission' || pFail === 'pin_failed' || pFail === 'pin_readback_false') {
      pin.state = 'commented_not_pinned'
      pin.stateLabel = PIN_STEP_LABELS.commented_not_pinned
      pin.verifiedByReadback = false
      pin.reason = pFail === 'pin_no_permission'
        ? '已评论，未置顶：当前账号无评论置顶权限或平台普通号置顶入口已下线（保留评论 ID，可前往作品页手动核查）'
        : pFail === 'pin_readback_false'
          ? '已评论，未置顶：点击置顶后回读评论列表未见该条置顶标识，按要求不判完成，可仅重试置顶'
          : '已评论，未置顶：沙箱模拟置顶请求失败（作品与评论均已完成，重试将仅补置顶）'
      item.status = 'commented_not_pinned'
      item.stage = 'stopped'
      item.progress = 95
      item.errorCode = pFail
      item.errorMessage = pin.reason
      _appendItemLog(item, pin.reason)
      return 'done'
    }
    if (pFail === 'pin_unknown') {
      pin.state = 'unknown'
      pin.stateLabel = PIN_STEP_LABELS.unknown
      pin.verifiedByReadback = false
      pin.reason = '已评论，置顶回执不明，请先查询置顶状态再决定是否仅重试置顶'
      item.status = 'pin_unverified'
      item.stage = 'stopped'
      item.progress = 95
      item.needsCommentCheck = true
      item.errorCode = 'pin_unverified'
      item.errorMessage = pin.reason
      _appendItemLog(item, pin.reason)
      return 'done'
    }

    item.stage = 'verifying_pin'
    item.progress = 98
    await _saveJobs()
    if (delay) await sleep(Math.min(delay, 10))

    pin.state = 'pinned_verified'
    pin.stateLabel = PIN_STEP_LABELS.pinned_verified
    pin.pinnedCommentId = cs.commentId
    pin.targetPostId = postId
    pin.verifiedByReadback = true
    pin.verifiedAt = now()
    pin.reason = `回读核验通过：作品 ${postId} 下账号「${cs.authorIdentity}」的评论 ${cs.commentId} 确已置顶`
    item.status = 'published'
    item.stage = 'done'
    item.progress = 100
    item.errorCode = null
    item.errorMessage = ''
    item.needsCommentCheck = false
    _appendItemLog(item, `沙箱：${pin.reason}`)
    return 'done'
  }

  async function _executeRealCommentAndPin(job, item, runnerState, { pinOnly = false } = {}) {
    const plat = PLATFORM_MAP.get(item.platform)
    const isDouyin = item.platform === 'douyin'
    const script = _publisherScriptFor(item.platform)
    if (!item.steps) item.steps = _makeInitialSteps(item.promotionType, item.commentPlan)
    const ps = item.steps.publish
    const cs = item.steps.comment
    const pin = item.steps.pin
    const postId = ps.postId || item.receipt?.postId || ''
    const postUrl = ps.publishedUrl || item.receipt?.publishedUrl || ''
    const guideUrl = postUrl || plat?.commentGuideUrl || plat?.manageUrl || ''

    if (!existsSync(script)) {
      const msg = `找不到${plat?.name}发布/评论脚本：${script}`
      if (pinOnly) {
        pin.state = 'commented_not_pinned'
        pin.stateLabel = PIN_STEP_LABELS.commented_not_pinned
        pin.reason = msg
        item.status = 'commented_not_pinned'
      } else {
        cs.state = 'failed'
        cs.stateLabel = COMMENT_STEP_LABELS.failed
        cs.reason = msg
        item.status = 'comment_failed'
      }
      item.stage = 'stopped'
      item.errorCode = 'publisher_script_missing'
      item.errorMessage = msg
      return 'done'
    }

    const profileDir = profileDirFor(item.platform, item.accountId)
    const outDir = join(runsRoot, job.id, item.itemId)
    await mkdir(profileDir, { recursive: true })
    await mkdir(outDir, { recursive: true })
    await mkdir(tmpDir, { recursive: true }).catch(() => null)

    if (!pinOnly) {
      item.stage = 'commenting'
      item.progress = 88
      cs.state = 'running'
      cs.stateLabel = COMMENT_STEP_LABELS.running
      cs.attempts = (cs.attempts || 0) + 1
      cs.targetPostId = postId
      cs.commentText = item.commentPlan?.text || cs.commentText || ''
    } else {
      item.stage = 'pinning'
      item.progress = 94
      pin.state = 'running'
      pin.stateLabel = PIN_STEP_LABELS.running
      pin.attempts = (pin.attempts || 0) + 1
      pin.targetPostId = postId
    }
    await _saveJobs()

    const python = resolvePython()
    const action = pinOnly ? 'pin-only' : 'comment-and-pin'
    const commentPlanFile = join(outDir, 'comment-plan.json')
    await writeFile(commentPlanFile, JSON.stringify({
      keywordText: cs.commentText || item.commentPlan?.text || '',
      pinEnabled: !!item.commentPlan?.pinEnabled,
      methods: item.commentPlan?.methods || { text: false, image: false, acrostic: false },
      textReplies: Array.isArray(item.commentPlan?.textReplies) ? item.commentPlan.textReplies : [],
      imageId: item.commentPlan?.imageId || '',
      imageName: item.commentPlan?.imageName || '',
      imagePath: item.commentPlan?.imagePath || '',
      acrosticText: item.commentPlan?.acrosticText || ''
    }, null, 2), 'utf8')
    const args = [
      script,
      ...(!isDouyin ? ['--platform', item.platform] : []),
      '--action', action,
      '--profile-dir', profileDir,
      '--out-dir', outDir,
      '--account-id', item.accountId,
      '--post-id', postId,
      '--post-url', postUrl,
      '--title', item.title || '',
      '--comment-text', cs.commentText || item.commentPlan?.text || '',
      ...(isDouyin ? ['--comment-plan-file', commentPlanFile] : []),
      ...(cs.commentId ? ['--comment-id', cs.commentId] : []),
      ...(item.commentPlan?.pinEnabled ? ['--pin'] : []),
      ...(item.expectedIdentity ? ['--expected-identity', item.expectedIdentity] : []),
      ...(job.headless ? ['--headless'] : []),
      ...(job.mockBaseUrl ? ['--base-url', job.mockBaseUrl] : []),
      '--json-events'
    ]

    return new Promise((resolvePromise) => {
      const child = spawn(python, args, {
        cwd: resolve(script, '..'),
        env: { ...process.env, TEMP: tmpDir, TMP: tmpDir, PYTHONIOENCODING: 'utf-8' },
        stdio: ['ignore', 'pipe', 'pipe'],
        windowsHide: !!job.headless
      })
      runnerState.currentChild = child
      runnerState.currentItemId = item.itemId

      let commentEv = null
      let lastError = null
      let buf = ''
      const onLine = (line) => {
        if (!line) return
        if (line.startsWith('@@PUBLISH_EVENT@@ ')) {
          try {
            const ev = JSON.parse(line.slice('@@PUBLISH_EVENT@@ '.length))
            if (ev.type === 'stage') {
              item.stage = ev.stage || item.stage
              if (Number.isFinite(ev.progress)) item.progress = ev.progress
              if (ev.stage === 'pinning' && !pinOnly) {
                pin.state = 'running'
                pin.stateLabel = PIN_STEP_LABELS.running
                pin.attempts = (pin.attempts || 0) + 1
              }
              if (ev.message) _appendItemLog(item, ev.message)
              void _saveJobs()
            } else if (ev.type === 'comment_pin') {
              commentEv = ev
              if (ev.summary) _appendItemLog(item, ev.summary)
            } else if (ev.type === 'error') {
              lastError = ev
              if (ev.message) _appendItemLog(item, ev.message)
            }
          } catch { /* ignore */ }
        } else {
          _appendItemLog(item, line)
        }
      }

      child.stdout.on('data', (chunk) => {
        buf += chunk.toString('utf8')
        const lines = buf.split(/\r?\n/)
        buf = lines.pop() || ''
        for (const l of lines) onLine(l)
      })
      child.stderr.on('data', (chunk) => {
        const text = sanitizeText(chunk.toString('utf8')).trim()
        if (text) _appendItemLog(item, `[stderr] ${text.slice(0, 240)}`)
      })

      child.on('close', (code) => {
        if (buf.trim()) onLine(buf.trim())
        runnerState.currentChild = null
        runnerState.currentItemId = null
        if (runnerState.cancelled || runnerState.cancelItemIds.has(item.itemId)) {
          resolvePromise('cancelled')
          return
        }
        const nowIso = new Date().toISOString()
        const ev = commentEv || {}
        if (ev.commentId) cs.commentId = ev.commentId
        if (ev.authorIdentity) cs.authorIdentity = ev.authorIdentity
        if (ev.repliesResult) cs.repliesResult = ev.repliesResult
        cs.manualGuideUrl = ev.manualGuideUrl || guideUrl
        pin.manualGuideUrl = ev.manualGuideUrl || guideUrl

        if (code === 0) {
          if (!pinOnly && ev.commented) {
            cs.state = 'commented'
            cs.stateLabel = COMMENT_STEP_LABELS.commented
            cs.verifiedAt = nowIso
            cs.reason = ev.commentMessage || `号主评论已发布（commentId: ${cs.commentId}）`
          }
          if (!item.commentPlan?.pinEnabled) {
            pin.state = 'not_applicable'
            pin.stateLabel = PIN_STEP_LABELS.not_applicable
            item.status = 'published'
            item.stage = 'done'
            item.progress = 100
          } else if (ev.pinned && ev.verifiedByReadback) {
            pin.state = 'pinned_verified'
            pin.stateLabel = PIN_STEP_LABELS.pinned_verified
            pin.pinnedCommentId = ev.pinnedCommentId || cs.commentId
            pin.targetPostId = postId
            pin.verifiedByReadback = true
            pin.verifiedAt = nowIso
            pin.reason = ev.summary || `回读核验通过：评论 ${cs.commentId} 确已置顶`
            item.status = 'published'
            item.stage = 'done'
            item.progress = 100
            item.errorCode = null
            item.errorMessage = ''
            item.needsCommentCheck = false
          } else {
            pin.state = 'commented_not_pinned'
            pin.stateLabel = PIN_STEP_LABELS.commented_not_pinned
            pin.verifiedByReadback = false
            pin.reason = ev.summary || '已评论，未置顶：回读未确认置顶状态'
            item.status = 'commented_not_pinned'
            item.stage = 'stopped'
            item.progress = 95
            item.errorCode = 'pin_readback_failed'
            item.errorMessage = pin.reason
          }
        } else if (code === 12) {
          // Comment posted, pin failed or unavailable
          if (ev.commented || cs.commentId) {
            cs.state = 'commented'
            cs.stateLabel = COMMENT_STEP_LABELS.commented
            cs.verifiedAt = cs.verifiedAt || nowIso
            cs.reason = ev.commentMessage || `号主评论已发布（commentId: ${cs.commentId}）`
          }
          pin.state = 'commented_not_pinned'
          pin.stateLabel = PIN_STEP_LABELS.commented_not_pinned
          pin.verifiedByReadback = false
          pin.reason = ev.summary || lastError?.message || '已评论，未置顶：当前账号无置顶权限或置顶失败'
          item.status = 'commented_not_pinned'
          item.stage = 'stopped'
          item.progress = 95
          item.errorCode = ev.code || 'commented_not_pinned'
          item.errorMessage = pin.reason
        } else if (code === 13) {
          // Existing pinned comment detected — NEVER overwrite!
          if (ev.commented || cs.commentId) {
            cs.state = 'commented'
            cs.stateLabel = COMMENT_STEP_LABELS.commented
            cs.verifiedAt = cs.verifiedAt || nowIso
          }
          pin.state = 'existing_pin_preserved'
          pin.stateLabel = PIN_STEP_LABELS.existing_pin_preserved
          pin.verifiedByReadback = false
          pin.existingPinnedCommentId = ev.existingPinnedCommentId || ''
          pin.reason = ev.summary || '已评论，未置顶：作品已存在其他置顶评论，按规则不自动覆盖'
          item.status = 'commented_not_pinned'
          item.stage = 'stopped'
          item.progress = 95
          item.errorCode = 'existing_pin_preserved'
          item.errorMessage = pin.reason
        } else if (code === 14) {
          // Rule blocked or manual only
          const isManual = ev.mode === 'manual_only'
          cs.state = isManual ? 'manual_only' : 'blocked_by_rule'
          cs.stateLabel = COMMENT_STEP_LABELS[cs.state]
          cs.reason = ev.summary || lastError?.message || '平台规则限制或仅支持手动操作'
          pin.state = isManual ? 'manual_only' : 'blocked_by_rule'
          pin.stateLabel = PIN_STEP_LABELS[pin.state]
          pin.reason = cs.reason
          item.status = 'published'
          item.stage = 'done'
          item.progress = 100
        } else if (code === 10) {
          // Unknown receipt during comment/pin
          if (pinOnly || cs.commentId) {
            pin.state = 'unknown'
            pin.stateLabel = PIN_STEP_LABELS.unknown
            pin.reason = ev.summary || '置顶回执不明，请先查询评论与置顶状态'
            item.status = 'pin_unverified'
          } else {
            cs.state = 'unknown'
            cs.stateLabel = COMMENT_STEP_LABELS.unknown
            cs.reason = ev.summary || '评论回执不明，请先查询评论状态防止重复评论'
            item.status = 'comment_unverified'
          }
          item.stage = 'stopped'
          item.needsCommentCheck = true
          item.errorCode = 'comment_pin_unverified'
          item.errorMessage = ev.summary || lastError?.message || '评论/置顶状态不明，请先查询'
        } else {
          const msg = lastError?.message || ev.summary || `评论/置顶步骤失败（退出码 ${code}）`
          if (pinOnly || (ev.commented && cs.commentId)) {
            if (ev.commented && cs.commentId) {
              cs.state = 'commented'
              cs.stateLabel = COMMENT_STEP_LABELS.commented
            }
            pin.state = 'commented_not_pinned'
            pin.stateLabel = PIN_STEP_LABELS.commented_not_pinned
            pin.reason = msg
            item.status = 'commented_not_pinned'
          } else {
            cs.state = 'failed'
            cs.stateLabel = COMMENT_STEP_LABELS.failed
            cs.reason = msg
            item.status = 'comment_failed'
          }
          item.stage = 'stopped'
          item.errorCode = lastError?.code || `comment_exit_${code}`
          item.errorMessage = msg
        }
        resolvePromise('done')
      })

      child.on('error', (err) => {
        runnerState.currentChild = null
        runnerState.currentItemId = null
        const msg = `启动评论/置顶脚本失败：${sanitizeText(err.message)}`
        if (pinOnly) {
          pin.state = 'commented_not_pinned'
          pin.stateLabel = PIN_STEP_LABELS.commented_not_pinned
          pin.reason = msg
          item.status = 'commented_not_pinned'
        } else {
          cs.state = 'failed'
          cs.stateLabel = COMMENT_STEP_LABELS.failed
          cs.reason = msg
          item.status = 'comment_failed'
        }
        item.stage = 'stopped'
        item.errorCode = 'comment_spawn_failed'
        item.errorMessage = msg
        resolvePromise('done')
      })
    })
  }

  async function _runPostPublishFollowup(job, item, runnerState, stepDelayMs, { pinOnly = false } = {}) {
    const plat = PLATFORM_MAP.get(item.platform)
    if (!item.steps) item.steps = _makeInitialSteps(item.promotionType, item.commentPlan)
    const ps = item.steps.publish
    const cs = item.steps.comment
    const pin = item.steps.pin

    // StarMap or normal accounts NEVER run alias comment/pin
    if (item.promotionType !== 'alias' || !item.commentPlan?.enabled) {
      cs.state = 'not_applicable'
      cs.stateLabel = COMMENT_STEP_LABELS.not_applicable
      pin.state = 'not_applicable'
      pin.stateLabel = PIN_STEP_LABELS.not_applicable
      return 'done'
    }

    if (item.commentPlan.mode === 'blocked_by_rule') {
      cs.state = 'blocked_by_rule'
      cs.stateLabel = COMMENT_STEP_LABELS.blocked_by_rule
      cs.reason = item.commentPlan.reason || '平台规则禁止站外导流评论'
      pin.state = 'blocked_by_rule'
      pin.stateLabel = PIN_STEP_LABELS.blocked_by_rule
      pin.reason = cs.reason
      _appendItemLog(item, `规则拦截，不执行评论与置顶：${cs.reason}`)
      return 'done'
    }

    // Strict publish confirmation gate: ONLY published + verifiable postId + publish mode!
    const publishConfirmed = item.mode === 'publish' && ps.state === 'published' && !!ps.postId
    if (!publishConfirmed) {
      const why = item.mode !== 'publish'
        ? `当前为 ${item.mode} 模式（非正式发布），不执行号主评论与置顶`
        : !ps.postId
          ? `未取得可核实的作品标识（postId 为空），不执行号主评论与置顶`
          : `作品发布态为「${RECEIPT_STATE_LABELS[ps.state] || ps.state}」（非已发布），不执行号主评论与置顶`
      cs.state = 'waiting_publish_confirm'
      cs.stateLabel = COMMENT_STEP_LABELS.waiting_publish_confirm
      cs.reason = why
      pin.state = 'waiting_comment'
      pin.stateLabel = PIN_STEP_LABELS.waiting_comment
      pin.reason = '等待评论完成'
      _appendItemLog(item, `评论门控生效：${why}`)
      return 'done'
    }

    const guideUrl = ps.publishedUrl || plat?.commentGuideUrl || plat?.manageUrl || ''
    if (item.commentPlan.mode === 'manual_only') {
      cs.state = 'manual_only'
      cs.stateLabel = COMMENT_STEP_LABELS.manual_only
      cs.targetPostId = ps.postId
      cs.manualGuideUrl = guideUrl
      cs.reason = item.commentPlan.reason || `作品 ${ps.postId} 已发布，该平台仅支持本人前往作品页手动发表并置顶评论`
      pin.state = item.commentPlan.pinEnabled ? 'manual_only' : 'not_applicable'
      pin.stateLabel = PIN_STEP_LABELS[pin.state]
      pin.targetPostId = ps.postId
      pin.manualGuideUrl = guideUrl
      pin.reason = item.commentPlan.pinEnabled ? cs.reason : ''
      _appendItemLog(item, `已生成手动评论/置顶引导：${guideUrl}`)
      return 'done'
    }

    return job.dryRun
      ? _executeSandboxCommentAndPin(job, item, runnerState, stepDelayMs, { pinOnly })
      : _executeRealCommentAndPin(job, item, runnerState, { pinOnly })
  }

  async function _executeRealItem(job, item, runnerState) {
    const plat = PLATFORM_MAP.get(item.platform)
    const isDouyin = item.platform === 'douyin'
    const script = _publisherScriptFor(item.platform)
    if (!existsSync(script)) {
      item.status = 'failed'
      item.stage = 'stopped'
      item.errorCode = 'publisher_script_missing'
      item.errorMessage = `找不到${plat?.name}发布脚本：${script}`
      item.receipt = makeReceipt(plat, { receiptState: 'failed', kind: 'failed', summary: item.errorMessage })
      _appendItemLog(item, item.errorMessage)
      return 'done'
    }
    const profileDir = profileDirFor(item.platform, item.accountId)
    const outDir = join(runsRoot, job.id, item.itemId)
    await mkdir(profileDir, { recursive: true })
    await mkdir(outDir, { recursive: true })
    await mkdir(tmpDir, { recursive: true }).catch(() => null)

    const python = resolvePython()
    const baseArgs = [
      script,
      ...(!isDouyin ? ['--platform', item.platform] : []),
      '--action', 'publish',
      '--file', item.videoPath,
      '--title', item.title,
      '--desc', item.description,
      '--topics', (item.hashtags || []).join(','),
      '--mentions', (item.mentions || []).join(','),
      '--cover', item.coverPath || '',
      '--promotion-type', item.promotionType || 'none',
      '--task', item.taskName || '',
      ...(isDouyin && item.promotionType === 'alias' && item.trafficPlan?.collection?.enabled ? [
        '--collection-name', item.trafficPlan.collection.name || item.taskName || '',
        '--collection-desc', item.trafficPlan.collection.description || ''
      ] : []),
      '--mode', item.mode || 'fill',
      '--profile-dir', profileDir,
      '--out-dir', outDir,
      '--account-id', item.accountId,
      ...(item.expectedIdentity ? ['--expected-identity', item.expectedIdentity] : []),
      ...(job.headless ? ['--headless'] : []),
      ...(job.mockBaseUrl ? ['--base-url', job.mockBaseUrl] : []),
      '--json-events'
    ]

    return new Promise((resolvePromise) => {
      const child = spawn(python, baseArgs, {
        cwd: resolve(script, '..'),
        env: { ...process.env, TEMP: tmpDir, TMP: tmpDir, PYTHONIOENCODING: 'utf-8' },
        stdio: ['ignore', 'pipe', 'pipe'],
        windowsHide: !!job.headless
      })
      runnerState.currentChild = child
      runnerState.currentItemId = item.itemId

      let lastReceipt = null
      let lastError = null
      let buf = ''
      const onLine = (line) => {
        if (!line) return
        if (line.startsWith('@@PUBLISH_EVENT@@ ')) {
          try {
            const ev = JSON.parse(line.slice('@@PUBLISH_EVENT@@ '.length))
            if (ev.type === 'stage') {
              item.stage = ev.stage || item.stage
              if (Number.isFinite(ev.progress)) item.progress = ev.progress
              if (ev.detectedIdentity) item.verifiedIdentity = ev.detectedIdentity
              if (ev.message) _appendItemLog(item, ev.message)
              void _saveJobs()
            } else if (ev.type === 'receipt') {
              lastReceipt = ev
              if (ev.detectedIdentity) item.verifiedIdentity = ev.detectedIdentity
              if (ev.summary) _appendItemLog(item, ev.summary)
            } else if (ev.type === 'error') {
              lastError = ev
              if (ev.detectedIdentity) item.verifiedIdentity = ev.detectedIdentity
              if (ev.message) _appendItemLog(item, ev.message)
            }
          } catch { /* ignore */ }
        } else {
          _appendItemLog(item, line)
        }
      }

      child.stdout.on('data', (chunk) => {
        buf += chunk.toString('utf8')
        const lines = buf.split(/\r?\n/)
        buf = lines.pop() || ''
        for (const l of lines) onLine(l)
      })
      child.stderr.on('data', (chunk) => {
        const text = sanitizeText(chunk.toString('utf8')).trim()
        if (text) _appendItemLog(item, `[stderr] ${text.slice(0, 240)}`)
      })

      child.on('close', async (code) => {
        if (buf.trim()) onLine(buf.trim())
        runnerState.currentChild = null
        runnerState.currentItemId = null

        if (runnerState.cancelled || runnerState.cancelItemIds.has(item.itemId)) {
          resolvePromise('cancelled')
          return
        }

        const acc = accounts.find((a) => a.id === item.accountId)
        const now = new Date().toISOString()

        if (code === 0) {
          const rState = normalizeReceiptState(lastReceipt?.kind, lastReceipt?.receiptState)
          if (rState === 'draft') {
            item.status = 'draft'
            item.stage = 'done'
            item.progress = 100
          } else if (rState === 'awaiting_confirmation' || item.mode === 'fill') {
            item.status = 'filled_awaiting_submit'
            item.stage = 'ready_for_manual_submit'
            item.progress = 95
          } else if (rState === 'under_review') {
            item.status = 'under_review'
            item.stage = 'done'
            item.progress = 100
          } else if (rState === 'submitted') {
            item.status = 'submitted'
            item.stage = 'verifying_receipt'
            item.progress = 96
            item.needsDuplicateCheck = true
          } else if (rState === 'published') {
            item.status = 'published'
            item.stage = 'done'
            item.progress = 100
          } else {
            item.status = rState === 'failed' ? 'failed' : 'submitted_unverified'
            item.stage = 'verifying_receipt'
            item.needsDuplicateCheck = true
          }
          item.receipt = makeReceipt(plat, {
            ...(lastReceipt || {}),
            receiptState: rState,
            kind: lastReceipt?.kind || item.status,
            simulated: false,
            verifiedAt: now,
            summary: lastReceipt?.summary || `${plat?.name}操作完成（${RECEIPT_STATE_LABELS[rState]}）`
          })
          if (acc) {
            acc.authStatus = 'logged_in'
            if (item.verifiedIdentity) acc.verifiedIdentity = item.verifiedIdentity
            acc.lastAuthCheckAt = now
            await _saveAccounts()
          }
        } else if (code === 3) {
          item.status = 'login_expired'
          item.stage = 'stopped'
          item.errorCode = 'login_expired'
          item.errorMessage = lastError?.message || `${plat?.name}登录态已失效，请重新授权`
          item.receipt = makeReceipt(plat, { ...(lastReceipt || {}), receiptState: 'failed', kind: 'login_expired', simulated: false, summary: item.errorMessage })
          if (acc) {
            acc.authStatus = 'expired'
            acc.lastAuthMessage = item.errorMessage
            acc.lastAuthCheckAt = now
            await _saveAccounts()
          }
        } else if (code === 7) {
          item.status = 'identity_mismatch'
          item.stage = 'stopped'
          item.errorCode = 'identity_mismatch'
          item.errorMessage = lastError?.message || '账号身份不匹配，已中止防切错号'
          item.receipt = makeReceipt(plat, { ...(lastReceipt || {}), receiptState: 'failed', kind: 'identity_mismatch', simulated: false, summary: item.errorMessage })
          if (acc) {
            acc.authStatus = 'identity_mismatch'
            if (item.verifiedIdentity) acc.verifiedIdentity = item.verifiedIdentity
            acc.lastAuthMessage = item.errorMessage
            acc.lastAuthCheckAt = now
            await _saveAccounts()
          }
        } else if (code === 8) {
          item.status = 'starmap_attach_failed'
          item.stage = 'stopped'
          item.errorCode = 'starmap_attach_failed'
          item.errorMessage = lastError?.message || '星图挂载失败或缺少资格，已中止防错发'
          item.receipt = makeReceipt(plat, { ...(lastReceipt || {}), receiptState: 'failed', kind: 'starmap_attach_failed', simulated: false, summary: item.errorMessage })
        } else if (code === 9) {
          item.status = 'needs_manual_verification'
          item.stage = 'stopped'
          item.errorCode = 'needs_manual_verification'
          item.errorMessage = lastReceipt?.summary || lastError?.message || `触发${plat?.name}安全验证，请本人处理`
          item.needsDuplicateCheck = !!lastReceipt?.needsDuplicateCheck
          item.receipt = makeReceipt(plat, { ...(lastReceipt || {}), receiptState: 'awaiting_confirmation', kind: 'needs_manual_verification', simulated: false, summary: item.errorMessage })
          if (acc) {
            acc.authStatus = 'needs_verification'
            acc.lastAuthMessage = item.errorMessage
            acc.lastAuthCheckAt = now
            await _saveAccounts()
          }
        } else if (code === 10) {
          item.status = 'submitted_unverified'
          item.stage = 'verifying_receipt'
          item.progress = 96
          item.needsDuplicateCheck = true
          item.errorCode = 'submitted_unverified'
          item.errorMessage = lastReceipt?.summary || '已点击提交但未拿到可靠成功回执（未知状态），重试前请先查重'
          item.receipt = makeReceipt(plat, { ...(lastReceipt || {}), receiptState: 'unknown', kind: 'submitted_unverified', simulated: false, needsDuplicateCheck: true, summary: item.errorMessage })
        } else if (code === 11) {
          item.status = 'qualification_missing'
          item.stage = 'stopped'
          item.errorCode = 'qualification_missing'
          item.errorMessage = lastReceipt?.summary || lastError?.message || `${plat?.name}账号资质或发布权限缺失，请到官方页补办`
          item.receipt = makeReceipt(plat, { ...(lastReceipt || {}), receiptState: 'awaiting_confirmation', kind: 'qualification_missing', simulated: false, summary: item.errorMessage })
        } else {
          item.status = 'failed'
          item.stage = 'stopped'
          item.errorCode = lastError?.code || `exit_${code}`
          item.errorMessage = lastError?.message || `${plat?.name}发布进程异常退出（退出码 ${code}）`
          item.receipt = makeReceipt(plat, { ...(lastReceipt || {}), receiptState: 'failed', kind: item.errorCode, simulated: false, summary: item.errorMessage })
        }
        resolvePromise('done')
      })

      child.on('error', (err) => {
        runnerState.currentChild = null
        runnerState.currentItemId = null
        item.status = 'failed'
        item.stage = 'stopped'
        item.errorCode = 'spawn_failed'
        item.errorMessage = `无法启动发布脚本：${sanitizeText(err.message)}`
        item.receipt = makeReceipt(plat, { receiptState: 'failed', kind: 'spawn_failed', summary: item.errorMessage })
        resolvePromise('done')
      })
    })
  }

  async function _drainQueue(jobId, sandboxStepDelayMs = 0) {
    if (activeQueues.has(jobId)) return
    activeQueues.add(jobId)
    const runnerState = activeRunners.get(jobId) || { cancelled: false, cancelItemIds: new Set(), currentChild: null, currentItemId: null }
    activeRunners.set(jobId, runnerState)

    try {
      while (true) {
        const job = jobs.find((j) => j.id === jobId)
        if (!job) break
        const nextItem = (job.items || []).find((i) => i.status === 'queued')
        if (!nextItem) break

        if (runnerState.cancelled || runnerState.cancelItemIds.has(nextItem.itemId)) {
          nextItem.status = 'cancelled'
          nextItem.stage = 'stopped'
          nextItem.errorCode = 'cancelled'
          nextItem.errorMessage = '用户已取消该目标发布'
          _appendItemLog(nextItem, '任务在启动前被取消')
          _recomputeJobSummary(job)
          await _saveJobs()
          continue
        }

        const plat = PLATFORM_MAP.get(nextItem.platform)
        if (!nextItem.steps) nextItem.steps = _makeInitialSteps(nextItem.promotionType, nextItem.commentPlan)
        const resumeAction = nextItem.resumeAction || 'full'
        nextItem.attempts = (nextItem.attempts || 0) + 1
        nextItem.errorCode = null
        nextItem.errorMessage = ''
        nextItem.needsDuplicateCheck = false
        nextItem.needsCommentCheck = false
        nextItem.interruptedStage = null

        if (!plat?.integrated) {
          nextItem.status = 'not_integrated'
          nextItem.stage = 'stopped'
          nextItem.progress = 0
          nextItem.receipt = makeReceipt(plat, {
            receiptState: 'failed',
            kind: 'not_integrated',
            simulated: !!job.dryRun,
            stageReached: 'preflight',
            summary: `${plat?.name || nextItem.platform}自动上传发布尚未接入，未执行提交`
          })
          _syncPublishStepFromItem(nextItem)
          nextItem.errorCode = 'platform_not_integrated'
          nextItem.errorMessage = nextItem.receipt.summary
          _appendItemLog(nextItem, nextItem.receipt.summary)
          _recomputeJobSummary(job)
          await _saveJobs()
          continue
        }

        nextItem.status = 'running'
        let outcome = 'done'

        if (resumeAction === 'pin_only' && nextItem.steps.publish.state === 'published' && nextItem.steps.publish.postId && nextItem.steps.comment.commentId) {
          nextItem.stage = 'pinning'
          nextItem.progress = 92
          _appendItemLog(nextItem, `精准补跑：作品 ${nextItem.steps.publish.postId} 与评论 ${nextItem.steps.comment.commentId} 已完成，本次仅重试置顶与回读核验`)
          _recomputeJobSummary(job)
          await _saveJobs()
          outcome = await _runPostPublishFollowup(job, nextItem, runnerState, sandboxStepDelayMs, { pinOnly: true })
        } else if (resumeAction === 'comment_and_pin' && nextItem.steps.publish.state === 'published' && nextItem.steps.publish.postId) {
          nextItem.stage = 'commenting'
          nextItem.progress = 85
          _appendItemLog(nextItem, `精准补跑：作品 ${nextItem.steps.publish.postId} 已发布，本次仅补号主评论与置顶核验`)
          _recomputeJobSummary(job)
          await _saveJobs()
          outcome = await _runPostPublishFollowup(job, nextItem, runnerState, sandboxStepDelayMs, { pinOnly: false })
        } else {
          nextItem.stage = 'preflight'
          nextItem.progress = 5
          nextItem.steps.publish.attempts = (nextItem.steps.publish.attempts || 0) + 1
          _appendItemLog(nextItem, `开始第 ${nextItem.attempts} 次执行（隔离会话 ${nextItem.profileKey} · 版本 ${nextItem.editionLabel || nextItem.edition || 'standard'}）`)
          _recomputeJobSummary(job)
          await _saveJobs()

          outcome = job.dryRun
            ? await _executeSandboxItem(job, nextItem, runnerState, sandboxStepDelayMs)
            : await _executeRealItem(job, nextItem, runnerState)

          if (outcome !== 'cancelled') {
            _syncPublishStepFromItem(nextItem)
            await _saveJobs()
            outcome = await _runPostPublishFollowup(job, nextItem, runnerState, sandboxStepDelayMs, { pinOnly: false })
          }
        }

        nextItem.resumeAction = 'full'
        if (outcome === 'cancelled') {
          nextItem.status = 'cancelled'
          nextItem.stage = 'stopped'
          nextItem.errorCode = 'cancelled'
          nextItem.errorMessage = '已取消执行'
          _appendItemLog(nextItem, '执行过程中被取消')
        }
        job.updatedAt = new Date().toISOString()
        _recomputeJobSummary(job)
        await _saveJobs()
      }
    } catch (err) {
      logger?.error?.('[publish-manager] queue error', err)
    } finally {
      activeQueues.delete(jobId)
      const st = activeRunners.get(jobId)
      if (st && !st.currentChild) activeRunners.delete(jobId)
    }
  }

  async function listJobs({ projectId } = {}) {
    await _ensureLoaded()
    const filtered = projectId ? jobs.filter((j) => j.projectId === projectId) : jobs
    for (const j of filtered) _refreshJobPublishRecords(j)
    return [...filtered].reverse()
  }

  async function getJob(jobId) {
    await _ensureLoaded()
    const job = jobs.find((j) => j.id === jobId)
    if (!job) throw makeHttpError(404, '发布批次不存在')
    _refreshJobPublishRecords(job)
    return job
  }

  async function cancelJob(jobId) {
    await _ensureLoaded()
    const job = jobs.find((j) => j.id === jobId)
    if (!job) throw makeHttpError(404, '发布批次不存在')
    const st = activeRunners.get(jobId) || { cancelled: true, cancelItemIds: new Set(), currentChild: null, currentItemId: null }
    st.cancelled = true
    activeRunners.set(jobId, st)
    if (st.currentChild) {
      try { st.currentChild.kill() } catch { /* ignore */ }
    }
    for (const item of job.items || []) {
      if (item.status === 'queued' || item.status === 'running') {
        item.status = 'cancelled'
        item.stage = 'stopped'
        item.errorCode = 'cancelled'
        item.errorMessage = '批次已取消'
        _appendItemLog(item, '收到整批取消指令')
      }
    }
    _recomputeJobSummary(job)
    job.updatedAt = new Date().toISOString()
    await _saveJobs()
    return job
  }

  async function cancelItem(jobId, itemId) {
    await _ensureLoaded()
    const job = jobs.find((j) => j.id === jobId)
    if (!job) throw makeHttpError(404, '发布批次不存在')
    const item = (job.items || []).find((i) => i.itemId === itemId)
    if (!item) throw makeHttpError(404, '目标项不存在')
    const st = activeRunners.get(jobId)
    if (st) {
      st.cancelItemIds.add(itemId)
      if (st.currentItemId === itemId && st.currentChild) {
        try { st.currentChild.kill() } catch { /* ignore */ }
      }
    }
    if (item.status === 'queued' || item.status === 'running') {
      item.status = 'cancelled'
      item.stage = 'stopped'
      item.errorCode = 'cancelled'
      item.errorMessage = '已取消该账号发布'
      _appendItemLog(item, '收到单项取消指令')
      _recomputeJobSummary(job)
      job.updatedAt = new Date().toISOString()
      await _saveJobs()
    }
    return job
  }

  async function fetchPublishRecord(jobId, itemId, options = {}) {
    await _ensureLoaded()
    const lockKey = `${jobId}:${itemId}`
    if (inFlightRecordLookupKeys.has(lockKey)) {
      throw makeHttpError(409, '该条发文记录正在补查中，请稍候')
    }
    inFlightRecordLookupKeys.add(lockKey)
    try {
      const job = jobs.find((j) => j.id === jobId)
      if (!job) throw makeHttpError(404, '发布批次不存在')
      const item = (job.items || []).find((i) => i.itemId === itemId)
      if (!item) throw makeHttpError(404, '目标项不存在')
      const plat = PLATFORM_MAP.get(item.platform)
      const acc = accounts.find((a) => a.id === item.accountId)
      const now = new Date().toISOString()

      if (job.dryRun || item.receipt?.simulated) {
        _refreshJobPublishRecords(job)
        return {
          ok: false,
          checked: false,
          found: false,
          message: '沙箱模拟任务不产出真实发文记录，禁止伪造分享链接或发文日期',
          job,
          item,
          publishRecord: item.publishRecord
        }
      }

      const curRec = deriveItemPublishRecord(job, item)
      if (!curRec.canLookup) {
        return {
          ok: false,
          checked: false,
          found: false,
          message: `当前状态「${curRec.recordStatusLabel}」非正式发布记录，不能作为已发布作品补查`,
          job,
          item,
          publishRecord: curRec
        }
      }

      const safeBase = (options.mockBaseUrl || job.mockBaseUrl)
        ? validateLoopbackBaseUrl(options.mockBaseUrl || job.mockBaseUrl)
        : ''
      const allowLoopback = Boolean(safeBase)
      const isDouyin = item.platform === 'douyin'
      const script = _publisherScriptFor(item.platform)
      if (!existsSync(script)) {
        throw makeHttpError(500, `找不到${plat?.name || item.platform}记录读取脚本：${basename(script)}`)
      }

      const profileDir = profileDirFor(item.platform, item.accountId)
      await mkdir(profileDir, { recursive: true })
      await mkdir(tmpDir, { recursive: true }).catch(() => null)
      const python = resolvePython()
      const knownPostId = item.publishRecord?.postId || item.steps?.publish?.postId || item.receipt?.postId || ''
      const knownPostUrl = item.publishRecord?.shareUrl || item.receipt?.publishedUrl || ''
      const args = [
        script,
        ...(!isDouyin ? ['--platform', item.platform] : []),
        '--action', 'fetch-record',
        '--title', item.title || '',
        ...(knownPostId ? ['--post-id', knownPostId] : []),
        ...(knownPostUrl ? ['--post-url', knownPostUrl] : []),
        '--profile-dir', profileDir,
        '--account-id', item.accountId,
        ...(item.expectedIdentity ? ['--expected-identity', item.expectedIdentity] : []),
        ...(options.headless !== false ? ['--headless'] : []),
        ...(safeBase ? ['--base-url', safeBase] : []),
        '--json-events'
      ]

      _appendItemLog(item, `开始只读补查${plat?.name || item.platform}发文日期与分享链接（不触发发布、评论或置顶）…`)
      const res = await new Promise((resolvePromise) => {
        const child = spawn(python, args, {
          cwd: resolve(script, '..'),
          env: { ...process.env, TEMP: tmpDir, TMP: tmpDir, PYTHONIOENCODING: 'utf-8' },
          stdio: ['ignore', 'pipe', 'pipe'],
          windowsHide: options.headless !== false
        })
        let evData = null
        let stderrTail = ''
        let buf = ''
        child.stdout.on('data', (chunk) => {
          buf += chunk.toString('utf8')
          const lines = buf.split(/\r?\n/)
          buf = lines.pop() || ''
          for (const l of lines) {
            if (l.startsWith('@@PUBLISH_EVENT@@ ')) {
              try {
                const ev = JSON.parse(l.slice('@@PUBLISH_EVENT@@ '.length))
                if (ev.type === 'publish_record') evData = ev
              } catch { /* ignore */ }
            }
          }
        })
        child.stderr.on('data', (chunk) => {
          stderrTail = sanitizeText((stderrTail + chunk.toString('utf8')).slice(-600))
        })
        const timer = setTimeout(() => {
          try { child.kill() } catch { /* ignore */ }
        }, 90000)
        child.on('close', (code) => {
          clearTimeout(timer)
          if (buf.trim() && buf.trim().startsWith('@@PUBLISH_EVENT@@ ')) {
            try {
              const ev = JSON.parse(buf.trim().slice('@@PUBLISH_EVENT@@ '.length))
              if (ev.type === 'publish_record') evData = ev
            } catch { /* ignore */ }
          }
          resolvePromise({ code: code ?? 1, event: evData, stderr: stderrTail })
        })
        child.on('error', (err) => {
          clearTimeout(timer)
          resolvePromise({ code: 1, event: { checked: false, found: false, message: sanitizeText(err.message) }, stderr: '' })
        })
      })

      const prevStored = (item.publishRecord && typeof item.publishRecord === 'object') ? { ...item.publishRecord } : {}
      const ev = res.event || {}
      const attempts = Number(prevStored.lookupAttempts || 0) + 1
      const nextStored = {
        ...prevStored,
        lastLookupAt: now,
        lookupAttempts: attempts
      }

      if (res.code === 7 || ev.identityMismatch) {
        const msg = ev.message || `防错号拦截：当前登录身份与期望「${item.expectedIdentity || item.accountLabel}」不一致`
        nextStored.lastLookupStatus = 'identity_mismatch'
        nextStored.lastLookupMessage = msg
        if (!prevStored.shareUrl) nextStored.shareUrlReason = msg
        if (!prevStored.publishedAt) nextStored.dateReason = msg
        if (acc) {
          acc.authStatus = 'identity_mismatch'
          if (ev.detectedIdentity) acc.verifiedIdentity = ev.detectedIdentity
          acc.lastAuthMessage = msg
          acc.lastAuthCheckAt = now
          await _saveAccounts()
        }
        item.publishRecord = nextStored
        _appendItemLog(item, msg)
        _recomputeJobSummary(job)
        job.updatedAt = now
        await _saveJobs()
        return { ok: false, checked: false, found: false, identityMismatch: true, message: msg, job, item, publishRecord: item.publishRecord }
      }

      if (res.code === 3) {
        const msg = ev.message || `${plat?.name}登录态已失效，请重新授权后再补查记录`
        nextStored.lastLookupStatus = 'login_expired'
        nextStored.lastLookupMessage = msg
        if (!prevStored.shareUrl) nextStored.shareUrlReason = msg
        if (!prevStored.publishedAt) nextStored.dateReason = msg
        if (acc) {
          acc.authStatus = 'expired'
          acc.lastAuthMessage = msg
          acc.lastAuthCheckAt = now
          await _saveAccounts()
        }
        item.publishRecord = nextStored
        _appendItemLog(item, msg)
        _recomputeJobSummary(job)
        job.updatedAt = now
        await _saveJobs()
        return { ok: false, checked: false, found: false, loginExpired: true, message: msg, job, item, publishRecord: item.publishRecord }
      }

      if (res.code === 9 || ev.needsVerification) {
        const msg = ev.message || `补查记录时触发${plat?.name}安全验证，请本人处理后再补查`
        nextStored.lastLookupStatus = 'needs_verification'
        nextStored.lastLookupMessage = msg
        if (!prevStored.shareUrl) nextStored.shareUrlReason = msg
        item.publishRecord = nextStored
        _appendItemLog(item, msg)
        _recomputeJobSummary(job)
        job.updatedAt = now
        await _saveJobs()
        return { ok: false, checked: false, found: false, needsVerification: true, message: msg, job, item, publishRecord: item.publishRecord }
      }

      if (res.code === 0 && ev.checked) {
        if (ev.detectedIdentity) {
          item.verifiedIdentity = ev.detectedIdentity
          nextStored.verifiedIdentity = ev.detectedIdentity
        }
        if (acc) {
          acc.authStatus = 'logged_in'
          if (ev.detectedIdentity) acc.verifiedIdentity = ev.detectedIdentity
          acc.lastAuthCheckAt = now
          acc.lastAuthMessage = `登录有效（身份：${ev.detectedIdentity || acc.verifiedIdentity || acc.label}）`
          await _saveAccounts()
        }
        if (ev.ambiguous) {
          const msg = ev.shareUrlReason || ev.message || '作品管理页存在多条同名作品且缺少唯一标识，为防错配已暂停自动选取'
          nextStored.lastLookupStatus = 'ambiguous'
          nextStored.lastLookupMessage = msg
          nextStored.ambiguousMatches = Number(ev.matchedCount || 2)
          if (!prevStored.shareUrl) nextStored.shareUrlReason = msg
          if (!prevStored.publishedAt) nextStored.dateReason = msg
          item.publishRecord = nextStored
          _appendItemLog(item, msg)
          _recomputeJobSummary(job)
          job.updatedAt = now
          await _saveJobs()
          return { ok: true, checked: true, found: false, ambiguous: true, matchedCount: nextStored.ambiguousMatches, message: msg, job, item, publishRecord: item.publishRecord }
        }

        if (ev.found && ev.postStatus === 'published') {
          const resolvedPostId = String(ev.postId || knownPostId || '').trim()
          if (resolvedPostId) nextStored.postId = resolvedPostId

          // Transition under_review / submitted / unknown / interrupted -> published (read-only, NEVER triggers comment/pin!)
          const wasPostPublishFollowup = ['comment_failed', 'commented_not_pinned', 'comment_unverified', 'pin_unverified'].includes(item.status)
          if (!wasPostPublishFollowup && item.status !== 'published') {
            item.status = 'published'
            item.stage = 'done'
            item.progress = 100
            item.needsDuplicateCheck = false
            item.errorCode = null
            item.errorMessage = ''
          }
          if (!item.steps) item.steps = _makeInitialSteps(item.promotionType, item.commentPlan)
          item.steps.publish.state = 'published'
          item.steps.publish.stateLabel = RECEIPT_STATE_LABELS.published
          if (resolvedPostId) item.steps.publish.postId = resolvedPostId
          item.steps.publish.verifiedAt = now

          const validUrlCheck = validateShareUrl(item.platform, ev.shareUrl || '', { allowLoopback })
          if (validUrlCheck.valid) {
            nextStored.shareUrl = validUrlCheck.url
            nextStored.shareUrlSource = ev.shareUrlSource || 'platform_share_control'
            nextStored.shareUrlReason = ''
            nextStored.rejectedCandidateUrl = ''
          } else if (!prevStored.shareUrl) {
            nextStored.shareUrl = ''
            nextStored.shareUrlReason = ev.shareUrlReason || validUrlCheck.reason || '未从官方分享入口读取到真实分享链接'
            nextStored.rejectedCandidateUrl = ev.rejectedCandidateUrl || ''
          }

          const validDate = toBeijingDateParts(ev.publishedAt || ev.publishedDate || '')
          if (validDate.valid) {
            nextStored.publishedAt = validDate.iso
            nextStored.publishedDate = validDate.date
            nextStored.publishedTimeText = validDate.dateTime
            nextStored.dateSource = ev.dateSource || 'platform_post_meta'
            nextStored.dateReason = ''
          } else if (!prevStored.publishedAt) {
            nextStored.publishedAt = ''
            nextStored.publishedDate = ''
            nextStored.dateReason = ev.dateReason || '未从平台作品信息读取到实际发文日期（不使用任务创建时间替代）'
          }

          item.receipt = makeReceipt(plat, {
            ...(item.receipt || {}),
            receiptState: 'published',
            kind: 'published',
            simulated: false,
            stageReached: 'receipt_confirmed',
            officialResumeUrl: plat?.manageUrl || item.receipt?.officialResumeUrl || '',
            postId: resolvedPostId || item.receipt?.postId || '',
            publishedUrl: item.receipt?.publishedUrl || '',
            publishedAt: nextStored.publishedAt || item.receipt?.publishedAt || '',
            publishedDate: nextStored.publishedDate || item.receipt?.publishedDate || '',
            publishedTimeText: nextStored.publishedTimeText || item.receipt?.publishedTimeText || '',
            dateSource: nextStored.dateSource || item.receipt?.dateSource || '',
            dateReason: nextStored.dateReason || '',
            shareUrl: nextStored.shareUrl || item.receipt?.shareUrl || '',
            shareUrlSource: nextStored.shareUrlSource || item.receipt?.shareUrlSource || '',
            shareUrlReason: nextStored.shareUrlReason || '',
            rejectedCandidateUrl: nextStored.rejectedCandidateUrl || '',
            needsDuplicateCheck: false,
            verifiedAt: now,
            summary: item.receipt?.summary || ev.message || '只读补查确认作品已发布'
          })

          nextStored.lastLookupStatus = (nextStored.shareUrl && nextStored.publishedAt) ? 'verified' : 'partial'
          nextStored.lastLookupMessage = ev.message || '只读补查完成'
          nextStored.ambiguousMatches = 0
          item.publishRecord = nextStored
          _appendItemLog(item, ev.message || '只读补查完成')
          _recomputeJobSummary(job)
          job.updatedAt = now
          await _saveJobs()
          return {
            ok: true,
            checked: true,
            found: true,
            postStatus: 'published',
            message: ev.message || '只读补查完成',
            job,
            item,
            publishRecord: item.publishRecord
          }
        }

        if (ev.found) {
          const st = ev.postStatus || 'unknown'
          const msg = ev.message || `作品当前状态为「${st}」，非已发布`
          nextStored.lastLookupStatus = st
          nextStored.lastLookupMessage = msg
          if (ev.postId) nextStored.postId = ev.postId
          nextStored.shareUrlReason = ev.shareUrlReason || msg
          nextStored.dateReason = ev.dateReason || msg
          if (st === 'rejected' && ['submitted','submitted_unverified','unknown','under_review'].includes(item.status)) {
            item.status = 'failed'
            item.errorCode = 'platform_rejected'
            item.errorMessage = msg
            if (item.receipt) item.receipt.receiptState = 'failed'
            if (item.steps?.publish) {
              item.steps.publish.state = 'failed'
              item.steps.publish.stateLabel = '审核未通过'
            }
          } else if (st === 'under_review' && (item.status === 'submitted' || item.status === 'submitted_unverified' || item.status === 'unknown')) {
            item.status = 'under_review'
            if (item.receipt) item.receipt.receiptState = 'under_review'
            if (item.steps?.publish) {
              item.steps.publish.state = 'under_review'
              item.steps.publish.stateLabel = RECEIPT_STATE_LABELS.under_review
            }
          }
          item.publishRecord = nextStored
          _appendItemLog(item, msg)
          _recomputeJobSummary(job)
          job.updatedAt = now
          await _saveJobs()
          return {
            ok: true,
            checked: true,
            found: true,
            postStatus: st,
            message: msg,
            job,
            item,
            publishRecord: item.publishRecord
          }
        }

        // Checked successfully, post not found on manage page
        const notFoundMsg = ev.message || `在${plat?.name}作品管理页暂未查到该作品`
        nextStored.lastLookupStatus = 'not_found'
        nextStored.lastLookupMessage = notFoundMsg
        if (!prevStored.shareUrl) nextStored.shareUrlReason = ev.shareUrlReason || notFoundMsg
        item.publishRecord = nextStored
        _appendItemLog(item, notFoundMsg)
        _recomputeJobSummary(job)
        job.updatedAt = now
        await _saveJobs()
        return {
          ok: true,
          checked: true,
          found: false,
          postStatus: 'not_found',
          message: notFoundMsg,
          job,
          item,
          publishRecord: item.publishRecord
        }
      }

      const failMsg = ev.message || res.stderr || `补查记录未完成（退出码 ${res.code}），请稍后重试`
      nextStored.lastLookupStatus = 'error'
      nextStored.lastLookupMessage = failMsg
      if (!prevStored.shareUrl) nextStored.shareUrlReason = failMsg
      item.publishRecord = nextStored
      _appendItemLog(item, failMsg)
      _recomputeJobSummary(job)
      job.updatedAt = now
      await _saveJobs()
      return { ok: false, checked: false, found: false, message: failMsg, job, item, publishRecord: item.publishRecord }
    } finally {
      inFlightRecordLookupKeys.delete(lockKey)
    }
  }

  async function duplicateCheckItem(jobId, itemId, options = {}) {
    if (options?.action === 'fetch_record' || options?.mode === 'fetch_record') {
      return fetchPublishRecord(jobId, itemId, options)
    }
    await _ensureLoaded()
    const job = jobs.find((j) => j.id === jobId)
    if (!job) throw makeHttpError(404, '发布批次不存在')
    const item = (job.items || []).find((i) => i.itemId === itemId)
    if (!item) throw makeHttpError(404, '目标项不存在')
    const plat = PLATFORM_MAP.get(item.platform)
    const acc = accounts.find((a) => a.id === item.accountId)
    const now = new Date().toISOString()

    // Sandbox mode duplicate check
    if (job.dryRun && !options.mockBaseUrl && !job.mockBaseUrl) {
      const beh = acc?.sandboxBehavior || {}
      const found = options.simulateFound !== undefined ? !!options.simulateFound : !!beh.duplicateFound
      const statusHint = beh.duplicateStatusHint === 'under_review' ? 'under_review' : 'published'
      item.duplicateChecked = true
      item.duplicateCheckedAt = now
      item.duplicateCheckResult = found ? 'found' : 'not_found'
      if (found) {
        item.status = statusHint
        item.stage = 'done'
        item.progress = 100
        item.needsDuplicateCheck = false
        item.errorCode = null
        item.errorMessage = ''
        item.receipt = makeReceipt(plat, {
          receiptState: statusHint,
          kind: statusHint,
          simulated: true,
          stageReached: 'receipt_confirmed',
          officialResumeUrl: plat?.manageUrl,
          postId: `sandbox-found-${item.platform}-${randomUUID().slice(0, 6)}`,
          publishedUrl: `${plat?.manageUrl || ''}#found`,
          needsDuplicateCheck: false,
          summary: `查重发现${plat?.name}作品管理页已存在同名作品（${RECEIPT_STATE_LABELS[statusHint]}），已补齐回执并阻止重复提交`
        })
        _syncPublishStepFromItem(item)
        _appendItemLog(item, item.receipt.summary)
      } else {
        _appendItemLog(item, `沙箱查重完成：${plat?.name}作品管理页未发现同名作品「${item.title.slice(0, 20)}」，现已解锁安全重试`)
      }
      _recomputeJobSummary(job)
      job.updatedAt = now
      await _saveJobs()
      return { ok: true, checked: true, found, statusHint: found ? statusHint : 'not_found', job, item }
    }

    // Real / loopback-mock browser duplicate check
    const safeBase = (options.mockBaseUrl || job.mockBaseUrl) ? validateLoopbackBaseUrl(options.mockBaseUrl || job.mockBaseUrl) : ''
    const isDouyin = item.platform === 'douyin'
    const script = _publisherScriptFor(item.platform)
    const profileDir = profileDirFor(item.platform, item.accountId)
    await mkdir(profileDir, { recursive: true })
    await mkdir(tmpDir, { recursive: true }).catch(() => null)
    const python = resolvePython()
    const args = [
      script,
      ...(!isDouyin ? ['--platform', item.platform] : []),
      '--action', 'duplicate-check',
      '--title', item.title,
      '--profile-dir', profileDir,
      '--account-id', item.accountId,
      ...(item.expectedIdentity ? ['--expected-identity', item.expectedIdentity] : []),
      ...(options.headless !== false ? ['--headless'] : []),
      ...(safeBase ? ['--base-url', safeBase] : []),
      '--json-events'
    ]

    const res = await new Promise((resolvePromise) => {
      const child = spawn(python, args, {
        cwd: resolve(script, '..'),
        env: { ...process.env, TEMP: tmpDir, TMP: tmpDir, PYTHONIOENCODING: 'utf-8' },
        stdio: ['ignore', 'pipe', 'pipe'],
        windowsHide: options.headless !== false
      })
      let evData = null
      let buf = ''
      child.stdout.on('data', (chunk) => {
        buf += chunk.toString('utf8')
        const lines = buf.split(/\r?\n/)
        buf = lines.pop() || ''
        for (const l of lines) {
          if (l.startsWith('@@PUBLISH_EVENT@@ ')) {
            try {
              const ev = JSON.parse(l.slice('@@PUBLISH_EVENT@@ '.length))
              if (ev.type === 'duplicate_check') evData = ev
            } catch { /* ignore */ }
          }
        }
      })
      child.on('close', (code) => resolvePromise({ code: code ?? 1, event: evData }))
      child.on('error', (err) => resolvePromise({ code: 1, event: { checked: false, found: false, message: sanitizeText(err.message) } }))
    })

    if (res.code === 0 && res.event?.checked) {
      item.duplicateChecked = true
      item.duplicateCheckedAt = now
      item.duplicateCheckResult = res.event.found ? 'found' : 'not_found'
      if (res.event.found) {
        const hint = res.event.statusHint === 'under_review' ? 'under_review' : 'submitted'
        item.status = hint
        item.stage = 'done'
        item.progress = 100
        item.needsDuplicateCheck = false
        item.errorCode = null
        item.errorMessage = ''
        item.receipt = makeReceipt(plat, {
          receiptState: hint,
          kind: hint,
          simulated: false,
          stageReached: 'receipt_confirmed',
          officialResumeUrl: plat?.manageUrl,
          postId: res.event.postId || '',
          publishedUrl: res.event.manageUrl || plat?.manageUrl || '',
          needsDuplicateCheck: false,
          summary: res.event.message || '查重确认作品已入库，已阻止重复发片'
        })
        _syncPublishStepFromItem(item)
      }
      _appendItemLog(item, res.event.message || '查重完成')
      _recomputeJobSummary(job)
      job.updatedAt = now
      await _saveJobs()
      return { ok: true, checked: true, found: !!res.event.found, message: res.event.message, job, item }
    }

    const failMsg = res.event?.message || `自动查重未完成（退出码 ${res.code}），请手动打开官方作品管理页查重`
    _appendItemLog(item, failMsg)
    await _saveJobs()
    return { ok: false, checked: false, found: false, message: failMsg, job, item }
  }

  async function queryCommentStatus(jobId, itemId, options = {}) {
    await _ensureLoaded()
    const job = jobs.find((j) => j.id === jobId)
    if (!job) throw makeHttpError(404, '发布批次不存在')
    const item = (job.items || []).find((i) => i.itemId === itemId)
    if (!item) throw makeHttpError(404, '目标项不存在')
    if (!item.steps) item.steps = _makeInitialSteps(item.promotionType, item.commentPlan)
    const ps = item.steps.publish
    const cs = item.steps.comment
    const pin = item.steps.pin
    const postId = ps.postId || item.receipt?.postId || ''
    if (!postId) throw makeHttpError(400, '缺少已保存的作品标识（postId），无法查询评论与置顶状态')

    const acc = accounts.find((a) => a.id === item.accountId)
    const now = new Date().toISOString()

    if (job.dryRun && !options.mockBaseUrl && !job.mockBaseUrl) {
      const beh = acc?.sandboxBehavior || {}
      const found = options.simulateFound !== undefined ? !!options.simulateFound : !!beh.queryCommentFound
      const pinned = options.simulatePinned !== undefined ? !!options.simulatePinned : !!beh.queryCommentPinned
      const foundCommentId = options.commentId || beh.queryCommentId || cs.commentId || (found ? `cmt-queried-${randomUUID().slice(0, 6)}` : '')
      item.commentChecked = true
      item.commentCheckedAt = now
      item.commentCheckResult = found ? (pinned ? 'found_pinned' : 'found_not_pinned') : 'not_found'
      item.needsCommentCheck = false

      if (found) {
        cs.state = 'commented'
        cs.stateLabel = COMMENT_STEP_LABELS.commented
        cs.commentId = foundCommentId
        cs.authorIdentity = item.verifiedIdentity || item.expectedIdentity || item.accountLabel
        cs.targetPostId = postId
        cs.verifiedAt = now
        cs.reason = `查询回读确认作品 ${postId} 已存在该账号评论（commentId: ${foundCommentId}），已阻止重复发评论`
        if (pinned) {
          pin.state = 'pinned_verified'
          pin.stateLabel = PIN_STEP_LABELS.pinned_verified
          pin.pinnedCommentId = foundCommentId
          pin.verifiedByReadback = true
          pin.verifiedAt = now
          pin.reason = `查询回读确认评论 ${foundCommentId} 已置顶`
          item.status = 'published'
          item.stage = 'done'
          item.progress = 100
          item.errorCode = null
          item.errorMessage = ''
        } else {
          pin.state = 'commented_not_pinned'
          pin.stateLabel = PIN_STEP_LABELS.commented_not_pinned
          pin.verifiedByReadback = false
          pin.reason = `已评论，未置顶：查询确认评论 ${foundCommentId} 已存在但未置顶，下次重试将仅补置顶`
          item.status = 'commented_not_pinned'
          item.stage = 'stopped'
          item.resumeAction = 'pin_only'
          item.errorCode = 'commented_not_pinned'
          item.errorMessage = pin.reason
        }
        _appendItemLog(item, pin.reason)
      } else {
        _appendItemLog(item, `沙箱查询评论完成：作品 ${postId} 下未发现该账号已发目标评论，已解锁安全补发评论`)
      }
      _recomputeJobSummary(job)
      job.updatedAt = now
      await _saveJobs()
      return { ok: true, checked: true, found, pinned, commentId: foundCommentId, job, item }
    }

    // Real / loopback-mock browser comment status query
    const safeBase = (options.mockBaseUrl || job.mockBaseUrl) ? validateLoopbackBaseUrl(options.mockBaseUrl || job.mockBaseUrl) : ''
    const isDouyin = item.platform === 'douyin'
    const script = _publisherScriptFor(item.platform)
    const profileDir = profileDirFor(item.platform, item.accountId)
    await mkdir(profileDir, { recursive: true })
    await mkdir(tmpDir, { recursive: true }).catch(() => null)
    const python = resolvePython()
    const args = [
      script,
      ...(!isDouyin ? ['--platform', item.platform] : []),
      '--action', 'query-comment',
      '--post-id', postId,
      '--post-url', ps.publishedUrl || item.receipt?.publishedUrl || '',
      '--comment-text', cs.commentText || item.commentPlan?.text || '',
      ...(cs.commentId ? ['--comment-id', cs.commentId] : []),
      '--profile-dir', profileDir,
      '--account-id', item.accountId,
      ...(item.expectedIdentity ? ['--expected-identity', item.expectedIdentity] : []),
      ...(options.headless !== false ? ['--headless'] : []),
      ...(safeBase ? ['--base-url', safeBase] : []),
      '--json-events'
    ]

    const res = await new Promise((resolvePromise) => {
      const child = spawn(python, args, {
        cwd: resolve(script, '..'),
        env: { ...process.env, TEMP: tmpDir, TMP: tmpDir, PYTHONIOENCODING: 'utf-8' },
        stdio: ['ignore', 'pipe', 'pipe'],
        windowsHide: options.headless !== false
      })
      let evData = null
      let buf = ''
      child.stdout.on('data', (chunk) => {
        buf += chunk.toString('utf8')
        const lines = buf.split(/\r?\n/)
        buf = lines.pop() || ''
        for (const l of lines) {
          if (l.startsWith('@@PUBLISH_EVENT@@ ')) {
            try {
              const ev = JSON.parse(l.slice('@@PUBLISH_EVENT@@ '.length))
              if (ev.type === 'comment_query') evData = ev
            } catch { /* ignore */ }
          }
        }
      })
      child.on('close', (code) => resolvePromise({ code: code ?? 1, event: evData }))
      child.on('error', (err) => resolvePromise({ code: 1, event: { checked: false, found: false, message: sanitizeText(err.message) } }))
    })

    if (res.code === 0 && res.event?.checked) {
      const found = !!res.event.found
      const pinned = !!res.event.pinned
      item.commentChecked = true
      item.commentCheckedAt = now
      item.commentCheckResult = found ? (pinned ? 'found_pinned' : 'found_not_pinned') : 'not_found'
      item.needsCommentCheck = false
      if (found) {
        cs.state = 'commented'
        cs.stateLabel = COMMENT_STEP_LABELS.commented
        cs.commentId = res.event.commentId || cs.commentId
        cs.verifiedAt = now
        if (pinned) {
          pin.state = 'pinned_verified'
          pin.stateLabel = PIN_STEP_LABELS.pinned_verified
          pin.pinnedCommentId = cs.commentId
          pin.verifiedByReadback = true
          pin.verifiedAt = now
          pin.reason = res.event.message || `查询确认评论 ${cs.commentId} 已置顶`
          item.status = 'published'
          item.stage = 'done'
          item.progress = 100
          item.errorCode = null
          item.errorMessage = ''
        } else {
          pin.state = 'commented_not_pinned'
          pin.stateLabel = PIN_STEP_LABELS.commented_not_pinned
          pin.verifiedByReadback = false
          pin.reason = res.event.message || '已评论，未置顶：查询确认评论已存在，重试将仅补置顶'
          item.status = 'commented_not_pinned'
          item.stage = 'stopped'
          item.resumeAction = 'pin_only'
        }
      }
      _appendItemLog(item, res.event.message || '评论与置顶状态查询完成')
      _recomputeJobSummary(job)
      job.updatedAt = now
      await _saveJobs()
      return { ok: true, checked: true, found, pinned, commentId: res.event.commentId || cs.commentId || '', message: res.event.message, job, item }
    }

    const failMsg = res.event?.message || `评论状态查询未完成（退出码 ${res.code}），请手动打开作品页核查`
    _appendItemLog(item, failMsg)
    await _saveJobs()
    return { ok: false, checked: false, found: false, pinned: false, message: failMsg, job, item }
  }

  async function retryItem(jobId, itemId, options = {}) {
    if (options?.action === 'fetch_record' || options?.mode === 'fetch_record') {
      return fetchPublishRecord(jobId, itemId, options)
    }
    const { confirmedNoDuplicate = false, sandboxStepDelayMs = 0 } = options || {}
    await _ensureLoaded()
    const lockKey = `${jobId}:${itemId}`
    if (inFlightRetryKeys.has(lockKey)) {
      throw makeHttpError(409, '请勿重复点击：该账号正在重新入队')
    }
    inFlightRetryKeys.add(lockKey)
    try {
      const job = jobs.find((j) => j.id === jobId)
      if (!job) throw makeHttpError(404, '发布批次不存在')
      const item = (job.items || []).find((i) => i.itemId === itemId)
      if (!item) throw makeHttpError(404, '目标项不存在')
      if (!RETRYABLE_STATUSES.has(item.status)) {
        throw makeHttpError(400, `当前状态「${item.status}」不允许直接重试`)
      }

      const acc = accounts.find((a) => a.id === item.accountId)
      if (!acc) throw makeHttpError(404, '对应账号已被本地删除，无法重试')
      if (item.promotionType === 'starmap' && (acc.platform !== 'douyin' || acc.role !== 'main_starmap' || !acc.starmapEligible)) {
        throw makeHttpError(400, '该账号不具备星图挂载资格，禁止重试错发')
      }

      // Determine precise retry step: NEVER re-publish published post; NEVER re-comment posted comment!
      const pubDone = item.steps?.publish?.state === 'published' && !!item.steps?.publish?.postId
      const cmtDone = item.steps?.comment?.state === 'commented' && !!item.steps?.comment?.commentId

      if (pubDone && (item.status === 'commented_not_pinned' || item.status === 'pin_unverified' || (item.status === 'interrupted' && item.interruptedStage === 'pinning'))) {
        if ((item.status === 'pin_unverified' || item.needsCommentCheck) && !confirmedNoDuplicate && !item.commentChecked) {
          throw makeHttpError(409, '置顶回执不明，请先执行「查询评论与置顶状态」或核查后再仅重试置顶')
        }
        item.resumeAction = 'pin_only'
      } else if (pubDone && (item.status === 'comment_failed' || item.status === 'comment_unverified' || (item.status === 'interrupted' && item.interruptedStage === 'commenting'))) {
        if ((item.status === 'comment_unverified' || item.needsCommentCheck) && !confirmedNoDuplicate && !(item.commentChecked && item.commentCheckResult === 'not_found')) {
          throw makeHttpError(409, '评论回执不明，必须先执行「查询评论状态」确认未重复评论后再重试')
        }
        item.resumeAction = cmtDone ? 'pin_only' : 'comment_and_pin'
      } else {
        const needsCheck = item.status === 'submitted_unverified' || item.status === 'unknown' || item.receipt?.receiptState === 'unknown' || item.needsDuplicateCheck
        const cleanChecked = item.duplicateChecked && item.duplicateCheckResult === 'not_found'
        if (needsCheck && !confirmedNoDuplicate && !cleanChecked) {
          throw makeHttpError(409, '该账号缺少可靠回执（状态未知），必须先执行「自动查重」或到平台作品管理人工查重并勾选确认未重复后再重试')
        }
        item.resumeAction = 'full'
      }

      item.expectedIdentity = acc.expectedIdentity || ''
      item.authStatus = acc.authStatus
      item.status = 'queued'
      item.stage = 'queued'
      item.progress = item.resumeAction === 'pin_only' ? 90 : (item.resumeAction === 'comment_and_pin' ? 84 : 0)
      item.errorCode = null
      item.errorMessage = ''
      item.needsDuplicateCheck = false
      item.needsCommentCheck = false
      item.duplicateChecked = false
      item.duplicateCheckResult = null
      item.commentChecked = false
      item.commentCheckResult = null
      item.interruptedStage = null
      _appendItemLog(
        item,
        item.resumeAction === 'pin_only'
          ? `仅重试置顶：复用已发布作品 ${item.steps.publish.postId} 与已发评论 ${item.steps.comment.commentId}`
          : item.resumeAction === 'comment_and_pin'
            ? `仅补评论与置顶：复用已发布作品 ${item.steps.publish.postId}（不重复发片）`
            : '用户触发单项重试，重新排队执行'
      )

      const st = activeRunners.get(jobId)
      if (st) {
        st.cancelled = false
        st.cancelItemIds.delete(itemId)
      }

      _recomputeJobSummary(job)
      job.updatedAt = new Date().toISOString()
      await _saveJobs()
      void _drainQueue(jobId, sandboxStepDelayMs)
      return job
    } finally {
      inFlightRetryKeys.delete(lockKey)
    }
  }

  async function resumeJob(jobId, { confirmedNoDuplicate = false, sandboxStepDelayMs = 0 } = {}) {
    await _ensureLoaded()
    const job = jobs.find((j) => j.id === jobId)
    if (!job) throw makeHttpError(404, '发布批次不存在')
    const interrupted = (job.items || []).filter((i) => i.status === 'interrupted')
    if (!interrupted.length) {
      throw makeHttpError(400, '该批次没有中断待恢复的目标项')
    }
    let resumedCount = 0
    const skippedNeedsCheck = []
    for (const item of interrupted) {
      const cleanDup = item.duplicateChecked && item.duplicateCheckResult === 'not_found'
      const cleanCmt = item.commentChecked && item.commentCheckResult !== 'found_pinned'
      if ((item.needsDuplicateCheck && !confirmedNoDuplicate && !cleanDup) || (item.needsCommentCheck && !confirmedNoDuplicate && !cleanCmt)) {
        skippedNeedsCheck.push(item.accountLabel)
        continue
      }
      const pubDone = item.steps?.publish?.state === 'published' && !!item.steps?.publish?.postId
      const cmtDone = item.steps?.comment?.state === 'commented' && !!item.steps?.comment?.commentId
      if (pubDone && cmtDone) {
        item.resumeAction = 'pin_only'
      } else if (pubDone) {
        item.resumeAction = 'comment_and_pin'
      } else {
        item.resumeAction = 'full'
      }
      item.status = 'queued'
      item.stage = 'queued'
      item.progress = item.resumeAction === 'pin_only' ? 90 : (item.resumeAction === 'comment_and_pin' ? 84 : 0)
      item.errorCode = null
      item.errorMessage = ''
      item.needsDuplicateCheck = false
      item.needsCommentCheck = false
      _appendItemLog(item, `重启恢复（${item.resumeAction}）：从中断点（${item.interruptedStage || 'queued'}）重新入队`)
      resumedCount += 1
    }
    if (!resumedCount) {
      throw makeHttpError(409, `以下账号中断于提交/评论/置顶阶段（状态未知），请先查重/查询状态后再恢复：${skippedNeedsCheck.join('、')}`)
    }
    const st = activeRunners.get(jobId)
    if (st) st.cancelled = false
    _recomputeJobSummary(job)
    job.updatedAt = new Date().toISOString()
    await _saveJobs()
    void _drainQueue(jobId, sandboxStepDelayMs)
    return { job, resumedCount, skippedNeedsCheck }
  }

  function getTrafficConfigCatalog() {
    return {
      images: listTrafficImages(pkgDir),
      textPresets: Object.values(TEXT_REPLY_PRESETS),
      acrosticPresets: Object.values(ACROSTIC_PRESETS),
      defaultOptions: buildDefaultTrafficOptions(''),
      defaultTitleTopic: DEFAULT_TITLE_TOPIC
    }
  }

  return {
    listPlatforms,
    listAccounts,
    createAccount,
    updateAccount,
    deleteAccount,
    checkAccountAuth,
    reauthorizeAccount,
    getProjectBundle,
    confirmProjectVideo,
    prepareConfirmation,
    createJob,
    listJobs,
    getJob,
    cancelJob,
    cancelItem,
    fetchPublishRecord,
    duplicateCheckItem,
    queryCommentStatus,
    retryItem,
    resumeJob,
    getTrafficConfigCatalog
  }
}
