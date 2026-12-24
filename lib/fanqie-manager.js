// 番茄达人中心 · 别名推广 状态管理、持久浏览器调度、隔离下载与项目导入模块 (DUAN-22)
// 严格隔离于星图原片根目录（Desktop/短剧解说/原片）与 tasks.json，确保与星图零串味。

import { spawn } from 'node:child_process'
import { existsSync } from 'node:fs'
import { mkdir, readFile, rename, stat, writeFile } from 'node:fs/promises'
import { basename, join, relative, resolve, sep } from 'node:path'
import {
  DEFAULT_ALIAS_RULES,
  generateAliasCandidates,
  normalizeAliasRules,
  validateAliasCandidate
} from './fanqie-alias.js'
import {
  normalizeEditionSettings,
  stripEpisodeSuffix,
  validateAliasEdition
} from './edition-helpers.js'

export const FANQIE_ENTRY_URL = 'https://kol.fanqieopen.com/page/content?tab_type=6&top_tab_genre=-1&key=107&genre=205'
export const FANQIE_BASE_URL = 'https://kol.fanqieopen.com'

export const FANQIE_FILTER_PRESETS = {
  drama: {
    subTabs: ['爆款榜', '新剧榜', '高潜榜', '全部内容'],
    bySubTab: {
      爆款榜: {
        genders: ['男频', '女频', '通用'],
        categories: ['反转', '总裁', '逆袭', '都市脑洞', '现代言情', '都市日常', '家庭', '剧情', '报仇', '战神归来'],
        recommendTags: ['高消费', '高热度', '易跑出', '编辑推荐'],
        creationStatuses: [],
        publishTimeRanges: [],
        sorts: [],
        supportsDateRange: true
      },
      新剧榜: {
        genders: ['男频', '女频', '通用'],
        categories: [],
        recommendTags: ['独家新剧', '最新付费转免费'],
        creationStatuses: [],
        publishTimeRanges: [],
        sorts: [],
        supportsDateRange: false
      },
      高潜榜: {
        genders: ['男频', '女频', '通用'],
        categories: [],
        recommendTags: [],
        creationStatuses: [],
        publishTimeRanges: ['近一周上架', '近一个月上架', '上架一个月以上'],
        sorts: ['平台排序', '热度排序', '最新上架'],
        supportsDateRange: false
      },
      全部内容: {
        genders: ['男频', '女频', '通用'],
        categories: ['职场婚恋', '都市脑洞', '乡村', '都市日常'],
        recommendTags: [],
        creationStatuses: ['连载中', '已完结'],
        publishTimeRanges: ['近期上架'],
        sorts: ['收入排序', '最新上架'],
        supportsDateRange: false
      }
    }
  },
  comic: {
    subTabs: ['爆款榜', '全部内容'],
    bySubTab: {
      爆款榜: {
        genders: ['男频', '女频', '通用'],
        categories: ['反转', '总裁', '逆袭', '都市脑洞', '现代言情', '都市日常', '家庭', '剧情', '报仇', '战神归来'],
        recommendTags: ['高消费', '高热度', '易跑出', '编辑推荐'],
        creationStatuses: [],
        publishTimeRanges: [],
        sorts: [],
        supportsDateRange: true
      },
      全部内容: {
        genders: ['男频', '女频', '通用'],
        categories: ['职场婚恋', '都市脑洞', '乡村', '都市日常'],
        recommendTags: [],
        creationStatuses: [],
        publishTimeRanges: ['近一周上架', '近一个月上架', '上架一个月以上'],
        sorts: ['收入排序', '最新上架'],
        supportsDateRange: false
      }
    }
  }
}

const GENDER_NORMALIZE_MAP = {
  '-1': '',
  all: '',
  全部: '',
  '': '',
  '1': '男频',
  male: '男频',
  男频: '男频',
  '0': '女频',
  female: '女频',
  女频: '女频',
  '2': '通用',
  common: '通用',
  通用: '通用'
}

export function normalizeCatalogFilters(contentType = 'drama', subTab = '爆款榜', rawFilters = {}) {
  const ct = contentType === 'comic' ? 'comic' : 'drama'
  const presetGroup = FANQIE_FILTER_PRESETS[ct]
  const cleanSubTab = presetGroup.subTabs.includes(String(subTab || '').trim())
    ? String(subTab).trim()
    : '爆款榜'
  const rf = rawFilters && typeof rawFilters === 'object' ? rawFilters : {}
  const cleanVal = (v) => {
    const s = String(v ?? '').trim()
    return !s || s === '-1' || s === 'all' || s === '全部' ? '' : s
  }
  const rawGender = String(rf.gender ?? '').trim()
  const gender = Object.prototype.hasOwnProperty.call(GENDER_NORMALIZE_MAP, rawGender)
    ? GENDER_NORMALIZE_MAP[rawGender]
    : cleanVal(rawGender)

  return {
    subTab: cleanSubTab,
    filters: {
      gender,
      category: cleanVal(rf.category),
      recommendTag: cleanVal(rf.recommendTag),
      creationStatus: cleanVal(rf.creationStatus),
      publishTimeRange: cleanVal(rf.publishTimeRange),
      onlineDateStart: String(rf.onlineDateStart || '').trim(),
      onlineDateEnd: String(rf.onlineDateEnd || '').trim(),
      sortBy: cleanVal(rf.sortBy)
    }
  }
}

const EVENT_PREFIX = '@@FANQIE_EVENT@@ '
const RESULT_PREFIX = '@@FANQIE_RESULT@@ '

const CHANNEL_TO_PLATFORM = {
  抖音: 'douyin',
  douyin: 'douyin',
  微信视频号: 'channels',
  视频号: 'channels',
  channels: 'channels',
  快手: 'kuaishou',
  kuaishou: 'kuaishou',
  小红书: 'xiaohongshu',
  xiaohongshu: 'xiaohongshu'
}

function safeSlug(raw, fallback = 'task') {
  const cleaned = String(raw || '')
    .normalize('NFC')
    .replace(/[\\/:*?"<>|\r\n]+/g, '-')
    .replace(/[^\p{L}\p{N}_-]+/gu, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, 48)
  return cleaned || fallback
}

export function parseEpisodeSelection(input, maxEpisode = 200) {
  if (Array.isArray(input)) {
    const nums = input
      .map((x) => Number(x))
      .filter((n) => Number.isInteger(n) && n >= 1 && n <= maxEpisode)
    return [...new Set(nums)].sort((a, b) => a - b)
  }
  const text = String(input || '').trim()
  if (!text) return []
  const out = new Set()
  for (const part of text.split(/[,，、;；\s]+/)) {
    const m = part.match(/^(\d{1,4})(?:[-~至到](\d{1,4}))?$/)
    if (!m) continue
    const a = Number(m[1])
    const b = Number(m[2] || a)
    const start = Math.max(1, Math.min(a, b))
    const end = Math.min(maxEpisode, Math.max(a, b))
    for (let i = start; i <= end; i += 1) out.add(i)
  }
  return [...out].sort((a, b) => a - b)
}

export function formatEpisodeRange(episodes) {
  const nums = parseEpisodeSelection(episodes, 9999)
  if (!nums.length) return ''
  const ranges = []
  let start = nums[0]
  let prev = nums[0]
  for (let i = 1; i < nums.length; i += 1) {
    if (nums[i] === prev + 1) {
      prev = nums[i]
    } else {
      ranges.push(start === prev ? `${start}` : `${start}-${prev}`)
      start = nums[i]
      prev = nums[i]
    }
  }
  ranges.push(start === prev ? `${start}` : `${start}-${prev}`)
  return ranges.join(',')
}

export function mapChannelsToPlatforms(channels) {
  const mapped = []
  for (const ch of Array.isArray(channels) ? channels : []) {
    const key = String(ch || '').trim()
    const p = CHANNEL_TO_PLATFORM[key] || CHANNEL_TO_PLATFORM[key.toLowerCase()]
    if (p && !mapped.includes(p)) mapped.push(p)
  }
  return mapped.length ? mapped : ['douyin']
}

function inferProjectGenre(contentType, category = '', title = '') {
  const text = `${category} ${title}`
  if (/古装|宫廷|王爷|皇后|公主|世子|江湖|仙侠|古代/.test(text)) return 'ancient'
  if (/年代|七零|八零|九零|乡村|知青|大院/.test(text)) return 'period'
  return 'drama'
}

export function createFanqieManager({
  dataRoot,
  pkgDir,
  resolvePython,
  runProbe,
  loadProject,
  saveProject,
  projectDir,
  prefix = '/api/ai-video',
  baseUrl = process.env.DSH_FANQIE_BASE_URL || FANQIE_BASE_URL,
  headless = process.env.DSH_FANQIE_HEADLESS !== '0',
  logger = {}
}) {
  const fanqieRoot = join(dataRoot, 'fanqie')
  const stateFile = join(fanqieRoot, 'state.json')
  const profileDir = join(fanqieRoot, 'browser-profile')
  const downloadsRoot = join(fanqieRoot, 'downloads')
  const browserScript = join(pkgDir, 'lib', 'fanqie_browser.py')

  let state = null
  let initPromise = null
  let persistChain = Promise.resolve()
  const activeOps = new Map() // taskId or '__global__' -> op info

  function defaultState() {
    return {
      version: 1,
      entryUrl: FANQIE_ENTRY_URL,
      baseUrl,
      auth: {
        loggedIn: false,
        state: 'unknown',
        nickname: '',
        message: '尚未检查登录状态，请先检查或打开官方登录窗口。',
        checkedAt: null
      },
      catalog: {
        contentType: 'drama',
        subTab: '爆款榜',
        filters: {
          gender: '',
          category: '',
          recommendTag: '',
          creationStatus: '',
          publishTimeRange: '',
          onlineDateStart: '',
          onlineDateEnd: '',
          sortBy: ''
        },
        availableFilters: null,
        keyword: '',
        page: 1,
        totalPages: 1,
        totalCount: 0,
        items: [],
        updatedAt: null
      },
      activeTaskId: '',
      takenAliases: [],
      tasks: {}
    }
  }

  async function saveStateNow() {
    await mkdir(fanqieRoot, { recursive: true })
    const tmp = `${stateFile}.tmp-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`
    await writeFile(tmp, JSON.stringify(state, null, 2), 'utf8')
    await rename(tmp, stateFile)
  }

  function persistState() {
    const next = persistChain.then(() => saveStateNow())
    persistChain = next.catch((err) => {
      logger.warn?.('fanqie state save failed', err)
    })
    return next
  }

  async function ensureInit() {
    if (state) return state
    if (!initPromise) {
      initPromise = (async () => {
        await mkdir(fanqieRoot, { recursive: true })
        await mkdir(downloadsRoot, { recursive: true })
        try {
          const raw = JSON.parse(await readFile(stateFile, 'utf8'))
          state = {
            ...defaultState(),
            ...raw,
            auth: { ...defaultState().auth, ...(raw.auth || {}) },
            catalog: { ...defaultState().catalog, ...(raw.catalog || {}) },
            tasks: raw.tasks && typeof raw.tasks === 'object' ? raw.tasks : {},
            takenAliases: Array.isArray(raw.takenAliases) ? raw.takenAliases : []
          }
        } catch {
          state = defaultState()
        }

        // 重启恢复：将上次运行中断的下载或提交状态安全标为可续办，保留已完成集与任务元数据
        let recovered = false

        // 清理早期旧解析器误收录的表头行或把排名当作剧名的历史缓存（仅修复未提交项）
        if (Array.isArray(state.catalog?.items) && state.catalog.items.length) {
          const beforeLen = state.catalog.items.length
          state.catalog.items = state.catalog.items
            .filter((it) => !(it && it.title === '排名' && String(it.category || '').includes('封面')))
            .map((it) => {
              if (it && /^\d{1,3}$/.test(String(it.title || '').trim()) && it.category && !/^(热门|封面)/.test(it.category)) {
                recovered = true
                return { ...it, rank: Number(it.title) || it.rank || 0, title: it.category, category: '' }
              }
              return it
            })
          if (state.catalog.items.length !== beforeLen) {
            state.catalog.totalCount = state.catalog.items.length
            recovered = true
          }
        }
        for (const task of Object.values(state.tasks)) {
          if (!task || typeof task !== 'object') continue
          if (!submitted(task) && /^\d{1,3}$/.test(String(task.title || '').trim()) && task.category && !/^(热门|封面)/.test(task.category)) {
            task.rank = Number(task.title) || task.rank || 0
            task.title = task.category
            task.category = ''
            recovered = true
          }
          if (task.download?.status === 'downloading') {
            task.download.status = 'interrupted'
            task.download.message = '应用重启中断，已保留已完成剧集，点击「失败续办」即可继续下载。'
            for (const ep of Object.values(task.download.episodes || {})) {
              if (ep && ep.status === 'downloading') {
                ep.status = 'interrupted'
                ep.error = '应用重启中断，待续办'
              }
            }
            recovered = true
          }
          if (task.applyState === 'submitting') {
            task.applyState = 'interrupted'
            task.reviewNote = '上次申请在提交过程中中断，恢复前将先自动查询申词记录，避免重复申领。'
            recovered = true
          }
          if (task.downloadDir) {
            const exists = existsSync(task.downloadDir)
            if (!exists && task.download?.status === 'done') {
              task.download.status = 'missing_files'
              task.download.message = '本地下载目录不存在，可重新下载授权素材。'
              recovered = true
            }
          }
        }
        if (recovered) await persistState()
        return state
      })()
    }
    return initPromise
  }

  function runBrowser(action, params = {}, { timeoutMs = 120000, onEvent = null, forceVisible = false } = {}) {
    return new Promise((resolvePromise) => {
      const py = resolvePython()
      const args = [
        browserScript,
        '--action', action,
        '--profile-dir', profileDir,
        '--base-url', String(params.baseUrl || baseUrl || FANQIE_BASE_URL)
      ]
      if (params.contentType) args.push('--content-type', String(params.contentType))
      if (params.subTab) args.push('--sub-tab', String(params.subTab))
      if (params.filters && typeof params.filters === 'object') args.push('--filters-json', JSON.stringify(params.filters))
      if (params.keyword) args.push('--keyword', String(params.keyword))
      if (params.page) args.push('--page', String(params.page))
    if (params.maxItems) args.push('--max-items', String(params.maxItems))
      if (params.taskId) args.push('--task-id', String(params.taskId))
      if (params.dramaTitle) args.push('--drama-title', String(params.dramaTitle))
      if (params.detailUrl) args.push('--detail-url', String(params.detailUrl))
      if (params.aliasName) args.push('--alias-name', String(params.aliasName))
      if (Array.isArray(params.channels) && params.channels.length) args.push('--channels', params.channels.join(','))
      if (Array.isArray(params.episodes) && params.episodes.length) args.push('--episodes', params.episodes.join(','))
      if (params.outputDir) args.push('--output-dir', String(params.outputDir))
      if (params.submit) args.push('--submit')
      if (params.timeout) args.push('--timeout', String(params.timeout))
      if (headless && !forceVisible) args.push('--headless')

      const child = spawn(py, args, {
        stdio: ['ignore', 'pipe', 'pipe'],
        env: { ...process.env, PYTHONUNBUFFERED: '1', PYTHONIOENCODING: 'utf-8' },
        windowsHide: headless && !forceVisible
      })

      let buf = ''
      let stderr = ''
      let finalResult = null
      let settled = false

      const finish = (payload) => {
        if (settled) return
        settled = true
        clearTimeout(timer)
        resolvePromise(payload)
      }

      const timer = setTimeout(() => {
        try { child.kill() } catch { /* noop */ }
        finish({ ok: false, code: 'timeout', error: `番茄浏览器操作超时（${Math.round(timeoutMs / 1000)}s），可稍后重试或续办` })
      }, timeoutMs)

      const handleLine = (line) => {
        const text = line.trim()
        if (!text) return
        if (text.startsWith(EVENT_PREFIX)) {
          try {
            const ev = JSON.parse(text.slice(EVENT_PREFIX.length))
            onEvent?.(ev)
          } catch { /* ignore malformed event */ }
        } else if (text.startsWith(RESULT_PREFIX)) {
          try {
            finalResult = JSON.parse(text.slice(RESULT_PREFIX.length))
          } catch { /* ignore */ }
        }
      }

      child.stdout.on('data', (chunk) => {
        buf += chunk.toString('utf8')
        let idx
        while ((idx = buf.indexOf('\n')) >= 0) {
          handleLine(buf.slice(0, idx))
          buf = buf.slice(idx + 1)
        }
      })
      child.stderr.on('data', (chunk) => {
        stderr += chunk.toString('utf8')
        if (stderr.length > 6000) stderr = stderr.slice(-6000)
      })
      child.on('error', (err) => {
        finish({ ok: false, code: 'spawn_error', error: String(err?.message || err) })
      })
      child.on('close', (code) => {
        if (buf.trim()) handleLine(buf)
        if (finalResult) {
          finish(finalResult)
        } else {
          finish({
            ok: false,
            code: 'worker_failed',
            error: (stderr.trim() || `番茄浏览器脚本异常退出（code=${code}）`).slice(-600)
          })
        }
      })
    })
  }

  // A draft is editable until submission. A submitted name or channel can
  // only change through a fresh receipt from the promotion platform,
  // EXCEPT when a submitted/approved task somehow lost its local aliasName
  // (empty string deadlock) and needs recovery.
  function submitted(task) {
    return ['pending_review', 'approved'].includes(task?.applicationStatus) || task?.applyState === 'submitting'
  }

  function needsAliasRecovery(task) {
    return submitted(task) && !String(task?.aliasName || '').trim()
  }

  function applyRemoteApplicationRecord(task, rec, { fallbackAlias = '' } = {}) {
    if (!task || !rec) return
    if (rec.applicationId) task.applicationId = rec.applicationId
    if (rec.status) task.applicationStatus = rec.status
    const nextAlias = String(rec.aliasName || '').trim()
    if (nextAlias) {
      task.aliasName = nextAlias
    } else if (!String(task.aliasName || '').trim() && fallbackAlias) {
      task.aliasName = String(fallbackAlias).trim()
    }
    if (Array.isArray(rec.channels) && rec.channels.length) {
      task.selectedChannels = [...rec.channels]
    }
    const nextPublishType = String(rec.publishType || '').trim()
    if (nextPublishType) {
      task.publishType = nextPublishType
      task.publishTypeConfirmed = nextPublishType.includes('解说混剪')
    } else if (rec.publishTypeConfirmed === true) {
      task.publishTypeConfirmed = true
    }
    task.authorized = Boolean(rec.authorized) && task.applicationStatus === 'approved'
    const nextNote = String(rec.reviewNote || '').trim()
    if (nextNote) {
      task.reviewNote = nextNote
    } else if (task.applicationStatus === 'approved' && (!task.reviewNote || /等待平台审核|待审核/.test(task.reviewNote))) {
      task.reviewNote = '别名审核已通过（生效中）'
    }
    if (task.applicationStatus === 'approved' && !task.approvedAt) {
      task.approvedAt = new Date().toISOString()
    }
  }

  function draftIssue(task, aliasName, selectedChannels, regenerate = false, { allowAliasRecovery = false } = {}) {
    const channels = Array.isArray(selectedChannels) ? selectedChannels : []
    const current = task.selectedChannels || []
    const changedChannels = channels.length && (channels.length !== current.length || channels.some(ch => !current.includes(ch)))
    const changedAlias = aliasName !== undefined && String(aliasName || '').trim() !== String(task.aliasName || '').trim()
    const canRecoverEmptyAlias = allowAliasRecovery && needsAliasRecovery(task) && !changedChannels && !regenerate
    let message = ''
    if (submitted(task) && (changedChannels || regenerate || (changedAlias && !canRecoverEmptyAlias))) {
      message = '别名和渠道已提交，不能用本地候选替换。请刷新审核状态，以番茄平台记录为准。'
    } else if (channels.some(ch => !task.channels?.includes(ch))) {
      message = '所选渠道不在本任务的可选范围内，请重新获取任务。'
    }
    if (!message) return null
    const code = submitted(task) ? 'submitted_alias_locked' : 'channel_unavailable'
    return { ok: false, code, error: message, task, validation: { ok: false, errors: [{code, message}] } }
  }

  function confirmed(task) {
    return task.applicationStatus === 'approved' && task.authorized && Boolean(task.aliasName?.trim())
      && task.publishTypeConfirmed && String(task.publishType || '').trim() === '解说混剪'
      && !task.permissionDenied && task.supportsJieshuoHunjian !== false
  }

  function aliasHistoryList(task) {
    return Array.isArray(task?.aliasHistory)
      ? task.aliasHistory.map((x) => String(x || '').trim()).filter(Boolean)
      : []
  }

  function rememberAliasHistory(task, aliases) {
    const merged = []
    const seen = new Set()
    for (const raw of [...aliasHistoryList(task), ...(Array.isArray(aliases) ? aliases : [])]) {
      const alias = String(raw || '').trim()
      if (!alias) continue
      const key = alias.toLowerCase()
      if (seen.has(key)) continue
      seen.add(key)
      merged.push(alias)
    }
    task.aliasHistory = merged.slice(-500)
  }

  function upsertTaskRecord(seed) {
    const id = String(seed.taskId || '').trim()
    if (!id) throw new Error('缺少任务 ID')
    const prev = state.tasks[id] || {}
    const contentType = seed.contentType === 'comic' || prev.contentType === 'comic' ? 'comic' : 'drama'
    const episodeCount = Number(seed.episodeCount || prev.episodeCount || 10) || 10
    const defaultEps = prev.selectedEpisodes?.length
      ? prev.selectedEpisodes
      : Array.from({ length: Math.min(5, episodeCount) }, (_, i) => i + 1)
    const dirSlug = `${contentType}_${safeSlug(id)}_${safeSlug(seed.title || prev.title || 'drama')}`.slice(0, 72)
    const downloadDir = prev.downloadDir || join(downloadsRoot, dirSlug)

    const categories = Array.isArray(seed.categories) && seed.categories.length
      ? seed.categories
      : (Array.isArray(prev.categories) ? prev.categories : (seed.category ? [seed.category] : []))
    const record = {
      taskId: id,
      bookId: seed.bookId || prev.bookId || id,
      rank: Number(seed.rank || prev.rank || 0) || 0,
      title: seed.title || prev.title || id,
      contentType,
      contentTypeLabel: contentType === 'comic' ? '红果漫剧' : '红果短剧',
      gender: seed.gender || prev.gender || '',
      categories,
      category: seed.category || prev.category || (categories.slice(0, 3).join(' · ')) || '',
      recommendTags: Array.isArray(seed.recommendTags) && seed.recommendTags.length
        ? seed.recommendTags
        : (Array.isArray(prev.recommendTags) ? prev.recommendTags : []),
      serialStatus: seed.serialStatus || prev.serialStatus || '',
      onlineTime: seed.onlineTime || prev.onlineTime || '',
      author: seed.author || prev.author || '',
      episodeCount,
      taskStatus: seed.taskStatus || prev.taskStatus || '可推广',
      commissionNote: seed.commissionNote ?? prev.commissionNote ?? '',
      cover: seed.cover || prev.cover || '',
      detailUrl: seed.detailUrl || prev.detailUrl || '',
      channels: Array.isArray(seed.channels) && seed.channels.length
        ? seed.channels
        : (prev.channels?.length ? prev.channels : ['抖音', '微信视频号', '快手', '小红书']),
      selectedChannels: submitted(prev) ? (prev.selectedChannels || []) : Array.isArray(seed.selectedChannels) && seed.selectedChannels.length
        ? seed.selectedChannels
        : (prev.selectedChannels?.length ? prev.selectedChannels : (seed.channels?.length ? seed.channels : ['抖音'])),
      selectedEpisodes: seed.selectedEpisodes ? parseEpisodeSelection(seed.selectedEpisodes, episodeCount) : defaultEps,
      rules: seed.rules ? normalizeAliasRules(seed.rules) : (prev.rules || normalizeAliasRules(DEFAULT_ALIAS_RULES)),
      episodesCatalog: Array.isArray(seed.episodesCatalog) ? seed.episodesCatalog : (prev.episodesCatalog || []),
      supportsJieshuoHunjian: seed.supportsJieshuoHunjian !== undefined
        ? Boolean(seed.supportsJieshuoHunjian)
        : (prev.supportsJieshuoHunjian !== undefined ? prev.supportsJieshuoHunjian : true),
      permissionDenied: seed.permissionDenied !== undefined
        ? Boolean(seed.permissionDenied)
        : Boolean(prev.permissionDenied),
      permissionReason: seed.permissionReason ?? prev.permissionReason ?? '',
      candidateAliases: prev.candidateAliases || [],
      aliasName: seed.aliasName ?? prev.aliasName ?? '',
      applicationId: seed.applicationId ?? prev.applicationId ?? '',
      applicationStatus: seed.applicationStatus ?? prev.applicationStatus ?? 'none',
      applyState: prev.applyState || 'idle',
      publishType: seed.publishType ?? prev.publishType ?? '解说混剪',
      publishTypeConfirmed: seed.publishTypeConfirmed !== undefined
        ? Boolean(seed.publishTypeConfirmed)
        : Boolean(prev.publishTypeConfirmed),
      authorized: seed.authorized !== undefined ? Boolean(seed.authorized) : Boolean(prev.authorized),
      reviewNote: seed.reviewNote ?? prev.reviewNote ?? '',
      aliasHistory: Array.isArray(prev.aliasHistory) ? prev.aliasHistory : [],
      platformApplyFailure: prev.platformApplyFailure ?? null,
      lastApplyDiagnostics: prev.lastApplyDiagnostics ?? null,
      approvedAt: seed.approvedAt ?? prev.approvedAt ?? null,
      downloadDir,
      download: prev.download || {
        status: 'idle',
        total: 0,
        completed: 0,
        failed: 0,
        percent: 0,
        message: '',
        episodes: {},
        updatedAt: null
      },
      projectId: prev.projectId || '',
      importedAt: prev.importedAt || null,
      updatedAt: new Date().toISOString()
    }
    state.tasks[id] = record
    return record
  }

  function updateAuthFromWorker(res) {
    if (!res) return
    if (res.code === 'needs_login' || res.code === 'expired' || res.code === 'needs_verification') {
      state.auth = {
        loggedIn: false,
        state: res.code,
        nickname: '',
        message: res.error || res.message || '请完成番茄达人中心登录或安全验证',
        checkedAt: new Date().toISOString()
      }
    } else if (res.loggedIn === true) {
      state.auth = {
        loggedIn: true,
        state: 'logged_in',
        nickname: res.nickname || state.auth.nickname || '',
        message: res.message || `已登录番茄达人中心${res.nickname ? `（${res.nickname}）` : ''}`,
        checkedAt: new Date().toISOString()
      }
    }
  }

  async function getState() {
    await ensureInit()
    const taskList = Object.values(state.tasks)
      .sort((a, b) => String(b.updatedAt || '').localeCompare(String(a.updatedAt || '')))
    return {
      ok: true,
      entryUrl: FANQIE_ENTRY_URL,
      downloadsRoot,
      profileDirIsolated: true,
      filterPresets: FANQIE_FILTER_PRESETS,
      auth: state.auth,
      catalog: state.catalog,
      activeTaskId: state.activeTaskId,
      takenAliases: state.takenAliases,
      tasks: taskList,
      activeTask: state.activeTaskId ? (state.tasks[state.activeTaskId] || null) : (taskList[0] || null),
      busyOps: [...activeOps.keys()]
    }
  }

  async function checkAuth() {
    await ensureInit()
    const res = await runBrowser('auth-check', {}, { timeoutMs: 60000 })
    if (res.loggedIn) {
      state.auth = {
        loggedIn: true,
        state: 'logged_in',
        nickname: res.nickname || '',
        message: res.message || '已登录番茄达人中心',
        checkedAt: new Date().toISOString()
      }
    } else {
      state.auth = {
        loggedIn: false,
        state: res.state || res.code || 'needs_login',
        nickname: '',
        message: res.message || res.error || '尚未登录番茄达人中心，请本人扫码登录',
        checkedAt: new Date().toISOString()
      }
    }
    await persistState()
    return { ok: true, auth: state.auth, raw: res }
  }

  async function startLogin({ contentType = 'drama', timeout = 240 } = {}) {
    await ensureInit()
    if (activeOps.has('__login__')) {
      const err = new Error('官方登录窗口已在打开中，请在浏览器完成扫码或验证')
      err.status = 409
      throw err
    }
    activeOps.set('__login__', { startedAt: new Date().toISOString() })
    try {
      const res = await runBrowser(
        'login',
        { contentType, timeout },
        { timeoutMs: (Number(timeout) + 30) * 1000, forceVisible: true }
      )
      state.auth = {
        loggedIn: Boolean(res.loggedIn),
        state: res.loggedIn ? 'logged_in' : (res.state || res.code || 'needs_login'),
        nickname: res.nickname || '',
        message: res.message || res.error || (res.loggedIn ? '登录成功' : '登录未完成，可重新打开官方登录窗口'),
        checkedAt: new Date().toISOString()
      }
      await persistState()
      return { ok: Boolean(res.loggedIn), auth: state.auth }
    } finally {
      activeOps.delete('__login__')
    }
  }

  async function refreshTasks(input = {}) {
    await ensureInit()
    const ct = input.contentType === 'comic' ? 'comic' : 'drama'
    const pg = Math.max(1, Number(input.page) || 1)
    const kw = String(input.keyword || '').trim()
    const mergedRawFilters = {
      ...(input.filters && typeof input.filters === 'object' ? input.filters : {}),
      ...(input.gender !== undefined ? { gender: input.gender } : {}),
      ...(input.category !== undefined ? { category: input.category } : {}),
      ...(input.recommendTag !== undefined ? { recommendTag: input.recommendTag } : {}),
      ...(input.creationStatus !== undefined ? { creationStatus: input.creationStatus } : {}),
      ...(input.publishTimeRange !== undefined ? { publishTimeRange: input.publishTimeRange } : {}),
      ...(input.onlineDateStart !== undefined ? { onlineDateStart: input.onlineDateStart } : {}),
      ...(input.onlineDateEnd !== undefined ? { onlineDateEnd: input.onlineDateEnd } : {}),
      ...(input.sortBy !== undefined ? { sortBy: input.sortBy } : {})
    }
    const { subTab, filters } = normalizeCatalogFilters(ct, input.subTab || state.catalog?.subTab || '爆款榜', mergedRawFilters)
    const requestedMax = Number(input.maxItems)
    const maxItems = Math.max(10, Math.min(300, Number.isFinite(requestedMax) && requestedMax > 0
      ? Math.floor(requestedMax)
      : (Number(state.catalog?.maxItems) || 60)))

    const res = await runBrowser(
      'list-tasks',
      { contentType: ct, subTab, filters, keyword: kw, page: pg, maxItems },
      { timeoutMs: Math.min(300000, 90000 + maxItems * 900) }
    )
    updateAuthFromWorker(res)
    if (!res.ok) {
      await persistState()
      return { ok: false, code: res.code || 'refresh_failed', error: res.error || '刷新任务列表失败', auth: state.auth }
    }

    // 保留已知项目的上线时间/封面/频段（如从爆款榜切到全部内容卡片视图时复用已核实字段）
    const knownById = new Map()
    for (const oldIt of state.catalog?.items || []) {
      if (oldIt?.taskId) knownById.set(oldIt.taskId, oldIt)
    }
    for (const savedTask of Object.values(state.tasks || {})) {
      if (savedTask?.taskId) {
        knownById.set(savedTask.taskId, { ...(knownById.get(savedTask.taskId) || {}), ...savedTask })
      }
    }

    const rawItems = Array.isArray(res.items) ? res.items : []
    const items = rawItems.map((it) => {
      const prevKnown = knownById.get(it.taskId) || {}
      const merged = {
        ...it,
        cover: it.cover || prevKnown.cover || '',
        onlineTime: it.onlineTime || prevKnown.onlineTime || '',
        gender: it.gender || prevKnown.gender || filters.gender || '',
        categories: Array.isArray(it.categories) && it.categories.length ? it.categories : (prevKnown.categories || []),
        category: it.category || prevKnown.category || '',
        serialStatus: it.serialStatus || prevKnown.serialStatus || '',
        recommendTags: Array.isArray(it.recommendTags) && it.recommendTags.length ? it.recommendTags : (prevKnown.recommendTags || [])
      }
      // 同步补全已持久化任务的封面与上线时间等展示信息（不改动申领与下载状态）
      const existingTask = state.tasks[it.taskId]
      if (existingTask) {
        if (merged.cover) existingTask.cover = merged.cover
        if (merged.onlineTime) existingTask.onlineTime = merged.onlineTime
        if (merged.gender) existingTask.gender = merged.gender
        if (merged.categories?.length) existingTask.categories = merged.categories
        if (merged.category) existingTask.category = merged.category
        if (merged.serialStatus) existingTask.serialStatus = merged.serialStatus
        if (merged.recommendTags?.length) existingTask.recommendTags = merged.recommendTags
      }
      return merged
    })

    const preset = FANQIE_FILTER_PRESETS[ct]?.bySubTab?.[subTab] || FANQIE_FILTER_PRESETS.drama.bySubTab['爆款榜']
    const liveAvail = res.availableFilters && typeof res.availableFilters === 'object' ? res.availableFilters : {}
    const availableFilters = {
      subTabs: liveAvail.subTabs?.length ? liveAvail.subTabs : FANQIE_FILTER_PRESETS[ct].subTabs,
      activeSubTab: liveAvail.activeSubTab || subTab,
      genders: liveAvail.genders?.length ? liveAvail.genders : preset.genders,
      categories: liveAvail.categories?.length ? liveAvail.categories : preset.categories,
      recommendTags: liveAvail.recommendTags?.length ? liveAvail.recommendTags : preset.recommendTags,
      creationStatuses: liveAvail.creationStatuses?.length ? liveAvail.creationStatuses : preset.creationStatuses,
      publishTimeRanges: liveAvail.publishTimeRanges?.length ? liveAvail.publishTimeRanges : preset.publishTimeRanges,
      sorts: liveAvail.sorts?.length ? liveAvail.sorts : preset.sorts,
      supportsDateRange: Boolean(preset.supportsDateRange)
    }

    state.catalog = {
      contentType: ct,
      subTab,
      filters,
      filtersApplied: res.filtersApplied || { subTab, filters },
      availableFilters,
      keyword: kw,
      page: Number(res.page || pg) || 1,
      totalPages: Number(res.totalPages || 1) || 1,
      totalCount: Number(res.totalCount) || (res.hasMore ? 0 : items.length),
      loadedCount: items.length,
      maxItems,
      hasMore: Boolean(res.hasMore),
      items,
      url: res.url || FANQIE_ENTRY_URL,
      updatedAt: new Date().toISOString()
    }
    await persistState()
    return { ok: true, auth: state.auth, catalog: state.catalog, filterPresets: FANQIE_FILTER_PRESETS }
  }

  async function inspectTask({
    taskId,
    bookId,
    rank,
    contentType,
    dramaTitle,
    detailUrl,
    cover,
    onlineTime,
    gender,
    categories,
    category,
    serialStatus,
    recommendTags,
    episodeCount,
    selectedEpisodes,
    selectedChannels
  } = {}) {
    await ensureInit()
    const fromCatalog = (state.catalog.items || []).find((x) => x.taskId === taskId)
    const seed = {
      ...(fromCatalog || {}),
      taskId: taskId || fromCatalog?.taskId,
      bookId: bookId || fromCatalog?.bookId,
      rank: rank ?? fromCatalog?.rank,
      contentType: contentType || fromCatalog?.contentType || state.catalog.contentType || 'drama',
      title: dramaTitle || fromCatalog?.title || state.tasks[taskId]?.title || '',
      detailUrl: detailUrl || fromCatalog?.detailUrl || state.tasks[taskId]?.detailUrl || '',
      cover: cover || fromCatalog?.cover || state.tasks[taskId]?.cover || '',
      onlineTime: onlineTime || fromCatalog?.onlineTime || state.tasks[taskId]?.onlineTime || '',
      gender: gender || fromCatalog?.gender || state.tasks[taskId]?.gender || '',
      categories: categories || fromCatalog?.categories || state.tasks[taskId]?.categories || [],
      category: category || fromCatalog?.category || state.tasks[taskId]?.category || '',
      serialStatus: serialStatus || fromCatalog?.serialStatus || state.tasks[taskId]?.serialStatus || '',
      recommendTags: recommendTags || fromCatalog?.recommendTags || state.tasks[taskId]?.recommendTags || [],
      episodeCount: episodeCount || fromCatalog?.episodeCount || state.tasks[taskId]?.episodeCount
    }
    if (!seed.taskId) {
      const err = new Error('请先选择一部剧集任务')
      err.status = 400
      throw err
    }

    const task = upsertTaskRecord({
      ...seed,
      selectedEpisodes: selectedEpisodes?.length ? selectedEpisodes : undefined,
      selectedChannels: selectedChannels?.length ? selectedChannels : undefined
    })
    state.activeTaskId = task.taskId

    const res = await runBrowser('inspect-task', {
      contentType: task.contentType,
      taskId: task.taskId,
      dramaTitle: task.title,
      detailUrl: task.detailUrl
    }, { timeoutMs: 90000 })

    updateAuthFromWorker(res)
    if (!res.ok) {
      await persistState()
      return { ok: false, code: res.code || 'inspect_failed', error: res.error || '读取任务规则失败', auth: state.auth, task }
    }

    const pageRules = res.rules || {}
    task.rules = normalizeAliasRules({
      minLength: pageRules.minLength,
      maxLength: pageRules.maxLength,
      forbiddenWords: pageRules.forbiddenWords,
      ruleText: pageRules.ruleText
    })
    if (Array.isArray(pageRules.channels) && pageRules.channels.length) {
      task.channels = pageRules.channels
      if (!task.selectedChannels?.length) task.selectedChannels = [pageRules.channels[0]]
    }
    if (Array.isArray(pageRules.episodes) && pageRules.episodes.length) {
      task.episodesCatalog = pageRules.episodes
      task.episodeCount = Math.max(task.episodeCount, pageRules.episodes.length)
    }
    task.supportsJieshuoHunjian = pageRules.supportsJieshuoHunjian !== false
    task.permissionDenied = Boolean(pageRules.permissionDenied)
    task.permissionReason = String(pageRules.permissionReason || '')

    if (res.existingApplication) {
      applyRemoteApplicationRecord(task, res.existingApplication)
    }

    // 生成常用字别名候选：已有候选时保留当前批次，避免每次打开任务又回到固定几批；新生成时排除历史候选并随机换批。
    const existingCandidates = Array.isArray(task.candidateAliases)
      ? task.candidateAliases.filter((c) => c && c.alias)
      : []
    const keepExistingCandidates = !submitted(task) && existingCandidates.length > 0 &&
      task.applicationStatus !== 'approved' && task.applicationStatus !== 'pending_review'
    if (keepExistingCandidates) {
      if (!task.aliasName && existingCandidates[0]?.alias) task.aliasName = existingCandidates[0].alias
    } else {
      const history = aliasHistoryList(task)
      const gen = generateAliasCandidates({
        dramaTitle: task.title,
        contentType: task.contentType,
        category: task.category,
        rules: task.rules,
        excluded: [...state.takenAliases, ...history, task.aliasName].filter(Boolean),
        seed: `${task.taskId}:init:${Date.now()}:${Math.random()}`,
        count: 6
      })
      task.candidateAliases = gen.candidates
      rememberAliasHistory(task, [
        ...existingCandidates.map((c) => c.alias),
        ...gen.candidates.map((c) => c.alias)
      ])
      if (!submitted(task) && !task.aliasName && gen.candidates.length) {
        task.aliasName = gen.candidates[0].alias
      }
    }
    task.updatedAt = new Date().toISOString()
    await persistState()

    const validation = validateAliasCandidate(task.aliasName, task.rules, {
      realTitle: task.title,
      takenAliases: state.takenAliases
    })
    return { ok: true, auth: state.auth, task, validation, existingApplication: res.existingApplication || null }
  }

  async function suggestAliases({ taskId, aliasName, regenerate = false, selectedEpisodes, selectedChannels, seed, recoverAlias = false } = {}) {
    await ensureInit()
    const task = state.tasks[taskId || state.activeTaskId]
    if (!task) {
      const err = new Error('未找到对应的番茄任务，请先从内容库选择剧集')
      err.status = 404
      throw err
    }
    const allowAliasRecovery = Boolean((recoverAlias || needsAliasRecovery(task)) && aliasName !== undefined && !regenerate)
    const issue = draftIssue(task, aliasName, selectedChannels, regenerate, { allowAliasRecovery })
    if (issue) return issue
    if (selectedEpisodes !== undefined) {
      const parsed = parseEpisodeSelection(selectedEpisodes, task.episodeCount || 200)
      if (parsed.length) task.selectedEpisodes = parsed
    }
    const prevAliasBeforeEdit = String(task.aliasName || '').trim()
    if (Array.isArray(selectedChannels) && selectedChannels.length) {
      task.selectedChannels = [...new Set(selectedChannels)]
    }

    if (regenerate) {
      const history = aliasHistoryList(task)
      const prevCandidates = (task.candidateAliases || []).map((c) => c.alias).filter(Boolean)
      const excluded = [
        ...state.takenAliases,
        ...prevCandidates,
        task.aliasName,
        ...history
      ].filter(Boolean)
      const gen = generateAliasCandidates({
        dramaTitle: task.title,
        contentType: task.contentType,
        category: task.category,
        rules: task.rules,
        excluded,
        seed: seed || `${task.taskId}:${Date.now()}:${Math.random()}`,
        count: 6
      })
      task.candidateAliases = gen.candidates
      rememberAliasHistory(task, [...prevCandidates, ...gen.candidates.map((c) => c.alias)])
      if (gen.candidates.length) {
        task.aliasName = gen.candidates[0].alias
      }
    } else if (aliasName !== undefined) {
      const trimmedAlias = String(aliasName || '').trim()
      if (allowAliasRecovery && submitted(task)) {
        if (!trimmedAlias) {
          return {
            ok: false,
            code: 'alias_empty',
            error: '请填写番茄平台已获批的别名，或点击「刷新真实审核状态」自动回读。',
            task
          }
        }
        task.aliasName = trimmedAlias
        if (task.applicationStatus === 'approved' && task.authorized && String(task.publishType || '').trim() === '解说混剪' && task.supportsJieshuoHunjian !== false) {
          task.publishTypeConfirmed = true
        }
      } else {
        task.aliasName = trimmedAlias
      }
    }

    // 用户换了别名/重新生成候选且尚未真正提交成功时，清掉上一次失败/不一致的旧备注，避免把历史错误当成当前别名结果。
    const aliasChangedNow = regenerate || (aliasName !== undefined && String(task.aliasName || '').trim() !== prevAliasBeforeEdit)
    if (aliasChangedNow && !submitted(task) && task.applicationStatus !== 'approved' && task.applicationStatus !== 'pending_review' && task.applicationStatus !== 'alias_unsupported') {
      task.reviewNote = ''
      if (task.applicationStatus === 'duplicate_alias' || task.applicationStatus === 'alias_invalid') {
        task.applicationStatus = 'none'
      }
    }

    const validation = validateAliasCandidate(task.aliasName, task.rules, {
      realTitle: task.title,
      takenAliases: state.takenAliases
    })
    task.updatedAt = new Date().toISOString()
    await persistState()
    return { ok: true, recovered: Boolean(allowAliasRecovery && submitted(task)), task, validation }
  }

  async function applyAlias({
    taskId,
    aliasName,
    selectedEpisodes,
    selectedChannels,
    submit = true,
    autoSwapOnDuplicate = false,
    maxSwapAttempts = 3
  } = {}) {
    await ensureInit()
    const id = taskId || state.activeTaskId
    const task = state.tasks[id]
    if (!task) {
      const err = new Error('任务不存在，请先从内容库选择剧集')
      err.status = 404
      throw err
    }
    if (activeOps.has(`apply:${id}`)) {
      const err = new Error('该任务正在查询或提交别名申请，请勿重复点击')
      err.status = 409
      throw err
    }

    const issue = draftIssue(task, aliasName, selectedChannels)
    if (issue) return issue
    if (submitted(task)) {
      const latest = await queryApplicationStatus({ taskId: id })
      if (!latest.ok || !latest.found) return { ...latest, ok: false, error: latest.error || '未查到原申请记录，请刷新审核状态后再试。' }
      return { ...latest, alreadyApplied: true, task }
    }
    if (selectedEpisodes !== undefined) {
      const parsed = parseEpisodeSelection(selectedEpisodes, task.episodeCount || 200)
      if (parsed.length) task.selectedEpisodes = parsed
    }
    if (Array.isArray(selectedChannels) && selectedChannels.length) {
      task.selectedChannels = selectedChannels
    }

    let currentAlias = String(aliasName !== undefined ? aliasName : task.aliasName || '').trim()
    const check = validateAliasCandidate(currentAlias, task.rules, {
      realTitle: task.title,
      takenAliases: state.takenAliases
    })
    if (!check.ok) {
      return {
        ok: false,
        code: check.errors[0]?.code || 'alias_invalid',
        error: check.errors.map((e) => e.message).join('；'),
        validation: check,
        task
      }
    }
    currentAlias = check.normalized
    task.aliasName = currentAlias

    if (task.permissionDenied) {
      return {
        ok: false,
        code: 'permission_denied',
        status: 'permission_denied',
        error: task.permissionReason || '当前账号没有该任务推广权限',
        task
      }
    }
    if (task.supportsJieshuoHunjian === false) {
      return {
        ok: false,
        code: 'publish_type_unavailable',
        status: 'not_allowed',
        error: '该任务明确不支持「解说混剪」发文类型，已阻止申请',
        task
      }
    }

    activeOps.set(`apply:${id}`, { startedAt: new Date().toISOString() })
    task.applyState = 'submitting'
    task.reviewNote = ''
    await persistState()

    try {
      const tries = autoSwapOnDuplicate ? Math.max(1, Math.min(4, Number(maxSwapAttempts) || 3)) : 1
      let lastRes = null
      const swappedHistory = []

      for (let attempt = 0; attempt < tries; attempt += 1) {
        const res = await runBrowser('apply-alias', {
          contentType: task.contentType,
          taskId: task.taskId,
          dramaTitle: task.title,
          detailUrl: task.detailUrl,
          aliasName: currentAlias,
          channels: task.selectedChannels,
          episodes: task.selectedEpisodes,
          submit: Boolean(submit)
        }, { timeoutMs: 120000 })

        updateAuthFromWorker(res)
        lastRes = res

        if (res.code === 'duplicate_alias') {
          if (!state.takenAliases.includes(currentAlias)) state.takenAliases.push(currentAlias)
          swappedHistory.push({ alias: currentAlias, reason: res.pageMessage || res.error || '重名' })
          const history = aliasHistoryList(task)
          const gen = generateAliasCandidates({
            dramaTitle: task.title,
            contentType: task.contentType,
            category: task.category,
            rules: task.rules,
            excluded: [...state.takenAliases, currentAlias, ...history].filter(Boolean),
            seed: `${task.taskId}:dup:${attempt}:${Date.now()}:${Math.random()}`,
            count: 6
          })
          task.candidateAliases = gen.candidates
          rememberAliasHistory(task, [currentAlias, ...gen.candidates.map((c) => c.alias)])
          task.applicationStatus = 'duplicate_alias'
          task.reviewNote = res.pageMessage || res.error || `别名「${currentAlias}」重名，请换名重试`
          if (res.platformCode !== undefined || res.platformReasons) {
            task.platformApplyFailure = {
              code: res.platformCode ?? res.code ?? '',
              message: res.platformMessage || '',
              reasons: Array.isArray(res.platformReasons) ? res.platformReasons : [],
              status: 'duplicate_alias',
              at: new Date().toISOString()
            }
          }
          if (autoSwapOnDuplicate && attempt + 1 < tries && gen.candidates.length) {
            currentAlias = gen.candidates[0].alias
            task.aliasName = currentAlias
            continue
          }
          task.applyState = 'idle'
          if (gen.candidates.length) task.suggestedNextAlias = gen.candidates[0].alias
          await persistState()
          return {
            ok: false,
            code: 'duplicate_alias',
            status: 'duplicate_alias',
            error: task.reviewNote,
            swappedHistory,
            suggestedNextAlias: gen.candidates[0]?.alias || '',
            task,
            auth: state.auth
          }
        }

        if (res.ok && !['approved', 'pending_review'].includes(res.status)) {
          Object.assign(res, { ok: false, status: 'unconfirmed', code: 'submission_unconfirmed', error: '未取得有效审核状态，请刷新核对' })
        }
        if (!res.ok) {
          if (res.status === 'unconfirmed') {
            task.authorized = false
            task.applicationId = ''
            task.aliasName = res.aliasName || currentAlias
          }
          task.applyState = 'idle'
          if (res.status) task.applicationStatus = res.status
          if (res.code === 'permission_denied') {
            task.permissionDenied = true
            task.permissionReason = res.error || ''
          }
          if (res.code === 'publish_type_unavailable') {
            task.supportsJieshuoHunjian = false
            task.publishTypeConfirmed = false
          }
          task.reviewNote = res.error || '别名申请未成功'
          if (res.platformCode !== undefined || res.platformReasons || res.code === 'task_alias_unsupported') {
            task.platformApplyFailure = {
              code: res.platformCode ?? res.code ?? '',
              message: res.platformMessage || '',
              reasons: Array.isArray(res.platformReasons) ? res.platformReasons : [],
              status: res.status || '',
              at: new Date().toISOString()
            }
          }
          if (res.pageAliasReadback !== undefined || Array.isArray(res.fillAttempts)) {
            task.lastApplyDiagnostics = {
              code: res.code || 'apply_failed',
              expectedAlias: res.expectedAlias || currentAlias,
              pageAliasReadback: res.pageAliasReadback || '',
              fillAttempts: Array.isArray(res.fillAttempts) ? res.fillAttempts.slice(0, 5) : [],
              at: new Date().toISOString()
            }
          }
          await persistState()
          return {
            ok: false,
            code: res.code || 'apply_failed',
            status: res.status || task.applicationStatus,
            error: task.reviewNote,
            expectedAlias: res.expectedAlias,
            pageAliasReadback: res.pageAliasReadback,
            fillAttempts: res.fillAttempts,
            swappedHistory,
            task,
            auth: state.auth
          }
        }

        // 成功（含已存在记录防重返回、待审核或已获批）
        task.applyState = 'idle'
        applyRemoteApplicationRecord(task, {
          ...res,
          status: res.status,
          publishType: res.publishType || (res.alreadyApplied ? '' : '解说混剪'),
          reviewNote: res.reviewNote || (res.status === 'approved' ? '别名审核已通过（生效中）' : '已提交申请，等待平台审核')
        }, { fallbackAlias: res.alreadyApplied ? '' : currentAlias })
        task.updatedAt = new Date().toISOString()
        await persistState()
        return {
          ok: true,
          alreadyApplied: Boolean(res.alreadyApplied),
          swappedHistory,
          task,
          auth: state.auth
        }
      }

      task.applyState = 'idle'
      await persistState()
      return { ok: false, code: lastRes?.code || 'apply_failed', error: lastRes?.error || '申请失败', swappedHistory, task }
    } finally {
      activeOps.delete(`apply:${id}`)
    }
  }

  async function queryApplicationStatus({ taskId } = {}) {
    await ensureInit()
    const id = taskId || state.activeTaskId
    const task = state.tasks[id]
    if (!task) {
      const err = new Error('任务不存在')
      err.status = 404
      throw err
    }

    const res = await runBrowser('query-status', {
      contentType: task.contentType,
      taskId: task.taskId,
      dramaTitle: task.title
    }, { timeoutMs: 90000 })
    updateAuthFromWorker(res)
    if (!res.ok) {
      await persistState()
      return { ok: false, code: res.code || 'query_failed', error: res.error || '查询审核状态失败', auth: state.auth, task }
    }

    const checking = ['pending_review', 'unconfirmed'].includes(task.applicationStatus)
    if (checking && !res.found && task.reviewNote?.startsWith('平台已受理申请')) {
      task.reviewNote = '平台已受理申请，申词记录暂未同步，请稍后刷新。'
    } else if (checking && (!res.found || !res.status || res.status === 'unknown' ||
        (task.aliasName && task.aliasName.trim() !== String(res.aliasName || '').trim()))) {
      task.applicationStatus = 'unconfirmed'
      task.authorized = false
      task.applicationId = ''
      task.reviewNote = '未查到当前别名的有效申词记录，请核对达人中心账号和申词记录，确认未送审后再提交。'
    } else if (res.found) {
      applyRemoteApplicationRecord(task, res)
    } else if (task.applicationStatus === 'none' || !task.applicationStatus) {
      task.reviewNote = res.reviewNote || '申词记录中暂无该任务申请'
    }
    task.updatedAt = new Date().toISOString()
    await persistState()
    return { ok: true, found: Boolean(res.found), task, auth: state.auth }
  }

  async function verifyEpisodeFile(filePath) {
    const info = await stat(filePath).catch(() => null)
    if (!info?.isFile() || info.size < 128) {
      return { ok: false, error: '文件缺失或体积过小' }
    }
    if (runProbe) {
      try {
        const probe = await runProbe(filePath)
        if (probe && probe.width > 0 && probe.height > 0 && probe.duration > 0) {
          return { ok: true, size: info.size, probe }
        }
        return { ok: false, error: '视频流校验失败（时长或分辨率无效）' }
      } catch (err) {
        return { ok: false, error: `媒体完整性校验失败：${String(err?.message || err).slice(0, 120)}` }
      }
    }
    return { ok: true, size: info.size, probe: { duration: 0, width: 0, height: 0, codec: '', hasAudio: true } }
  }

  async function downloadMaterials({ taskId, episodes, retryFailedOnly = false } = {}) {
    await ensureInit()
    const id = taskId || state.activeTaskId
    const task = state.tasks[id]
    if (!task) {
      const err = new Error('任务不存在')
      err.status = 404
      throw err
    }
    if (activeOps.has(`download:${id}`)) {
      const err = new Error('该任务素材正在下载中，请等待当前下载完成')
      err.status = 409
      throw err
    }
    if (!confirmed(task) && task.applicationStatus === 'approved' && (!String(task.aliasName || '').trim() || !task.publishTypeConfirmed)) {
      await queryApplicationStatus({ taskId: id }).catch(() => null)
    }
    if (!confirmed(task)) {
      return {
        ok: false,
        code: 'not_authorized',
        error: `尚未核实别名、解说混剪类型或素材授权（状态：${task.applicationStatus || '未申请'}），禁止下载素材。请先完成申请并刷新审核状态。`,
        task
      }
    }

    let wanted = episodes !== undefined
      ? parseEpisodeSelection(episodes, task.episodeCount || 200)
      : parseEpisodeSelection(task.selectedEpisodes, task.episodeCount || 200)
    if (!wanted.length) {
      const err = new Error('请先选择需要下载的剧集范围')
      err.status = 400
      throw err
    }
    task.selectedEpisodes = wanted

    if (retryFailedOnly) {
      const pending = wanted.filter((epNo) => {
        const prev = task.download?.episodes?.[String(epNo)]
        return !prev || prev.status !== 'done' || !prev.verified || !existsSync(prev.file || '')
      })
      if (pending.length) wanted = pending
    }

    await mkdir(task.downloadDir, { recursive: true })
    activeOps.set(`download:${id}`, { startedAt: new Date().toISOString() })

    const epMap = { ...(task.download?.episodes || {}) }
    for (const epNo of task.selectedEpisodes) {
      const key = String(epNo)
      if (!epMap[key]) {
        epMap[key] = { episodeNo: epNo, status: 'queued', percent: 0, bytes: 0, file: '', name: '', verified: false, error: '' }
      } else if (wanted.includes(epNo) && epMap[key].status !== 'done') {
        epMap[key] = { ...epMap[key], status: 'queued', error: '' }
      }
    }
    task.download = {
      status: 'downloading',
      total: task.selectedEpisodes.length,
      completed: Object.values(epMap).filter((e) => e.status === 'done' && e.verified).length,
      failed: 0,
      percent: 0,
      message: `正在隔离下载选定剧集（共 ${wanted.length} 集）…`,
      episodes: epMap,
      updatedAt: new Date().toISOString()
    }
    await persistState()

    try {
      const res = await runBrowser('download-materials', {
        contentType: task.contentType,
        taskId: task.taskId,
        dramaTitle: task.title,
        detailUrl: task.detailUrl,
        episodes: wanted,
        outputDir: task.downloadDir
      }, {
        timeoutMs: 300000,
        onEvent: (ev) => {
          if (ev.type === 'download_progress' && ev.episodeNo) {
            const k = String(ev.episodeNo)
            task.download.episodes[k] = {
              ...(task.download.episodes[k] || {}),
              episodeNo: ev.episodeNo,
              status: ev.status,
              percent: Number(ev.percent || 0),
              bytes: Number(ev.bytes || 0),
              file: ev.file || task.download.episodes[k]?.file || '',
              error: ev.error || ''
            }
            const allEps = task.selectedEpisodes.map((n) => task.download.episodes[String(n)]).filter(Boolean)
            const doneNow = allEps.filter((e) => e.status === 'done').length
            task.download.completed = doneNow
            task.download.percent = Math.round((doneNow / Math.max(1, task.selectedEpisodes.length)) * 100)
            task.download.updatedAt = new Date().toISOString()
          }
        }
      })

      updateAuthFromWorker(res)
      if (!res.episodes && !res.ok) {
        task.download.status = res.code === 'not_authorized' ? 'blocked' : 'failed'
        task.download.message = res.error || '素材下载失败'
        task.download.updatedAt = new Date().toISOString()
        await persistState()
        return { ok: false, code: res.code || 'download_failed', error: task.download.message, task, auth: state.auth }
      }

      // 逐集校验完整性（ffprobe + 字节数），保留严格集序
      for (const item of res.episodes || []) {
        const k = String(item.episodeNo)
        if (item.status === 'done' && item.file) {
          const check = await verifyEpisodeFile(item.file)
          if (check.ok) {
            task.download.episodes[k] = {
              episodeNo: item.episodeNo,
              status: 'done',
              percent: 100,
              bytes: check.size,
              file: item.file,
              name: item.name || basename(item.file),
              verified: true,
              probe: check.probe,
              resumed: Boolean(item.resumed),
              error: ''
            }
          } else {
            task.download.episodes[k] = {
              episodeNo: item.episodeNo,
              status: 'failed',
              percent: 0,
              bytes: 0,
              file: item.file,
              name: item.name || basename(item.file),
              verified: false,
              error: check.error
            }
          }
        } else {
          task.download.episodes[k] = {
            episodeNo: item.episodeNo,
            status: 'failed',
            percent: 0,
            bytes: 0,
            file: item.file || '',
            name: item.name || '',
            verified: false,
            error: item.error || '下载失败，可点击失败续办重试'
          }
        }
      }

      const ordered = task.selectedEpisodes
        .map((n) => task.download.episodes[String(n)])
        .filter(Boolean)
      const verifiedCount = ordered.filter((e) => e.status === 'done' && e.verified).length
      const failedCount = ordered.filter((e) => e.status !== 'done' || !e.verified).length

      task.download.total = task.selectedEpisodes.length
      task.download.completed = verifiedCount
      task.download.failed = failedCount
      task.download.percent = Math.round((verifiedCount / Math.max(1, task.selectedEpisodes.length)) * 100)
      task.download.status = failedCount === 0 && verifiedCount === task.selectedEpisodes.length
        ? 'done'
        : (verifiedCount > 0 ? 'partial' : 'failed')
      task.download.message = failedCount === 0
        ? `已完成 ${verifiedCount}/${task.selectedEpisodes.length} 集下载并全部通过完整性校验（隔离保存）`
        : `已完成 ${verifiedCount}/${task.selectedEpisodes.length} 集，${failedCount} 集失败或校验未通过，可点击「失败续办」仅重试失败集`
      task.download.updatedAt = new Date().toISOString()
      task.updatedAt = new Date().toISOString()

      // 落盘任务级隔离下载清单 manifest.json
      await writeFile(
        join(task.downloadDir, 'manifest.json'),
        JSON.stringify({
          taskId: task.taskId,
          title: task.title,
          contentType: task.contentType,
          aliasName: task.aliasName,
          publishType: task.publishType,
          authorized: task.authorized,
          selectedEpisodes: task.selectedEpisodes,
          episodes: ordered,
          updatedAt: task.download.updatedAt
        }, null, 2),
        'utf8'
      )

      await persistState()
      return {
        ok: failedCount === 0,
        partial: verifiedCount > 0 && failedCount > 0,
        task,
        auth: state.auth
      }
    } finally {
      activeOps.delete(`download:${id}`)
    }
  }

  async function importToProject({ taskId } = {}) {
    await ensureInit()
    const id = taskId || state.activeTaskId
    const task = state.tasks[id]
    if (!task) {
      const err = new Error('任务不存在')
      err.status = 404
      throw err
    }

    if (!confirmed(task)) {
      return { ok: false, code: 'not_authorized', error: '请先刷新审核状态，确认已获批的别名、解说混剪类型及授权后再导入。', task }
    }

    // 收集按严格集序排列且通过完整性校验的下载文件
    const verifiedEps = parseEpisodeSelection(task.selectedEpisodes, task.episodeCount || 200)
      .map((epNo) => task.download?.episodes?.[String(epNo)])
      .filter((ep) => ep && ep.status === 'done' && ep.verified && ep.file && existsSync(ep.file))
      .sort((a, b) => a.episodeNo - b.episodeNo)

    if (!verifiedEps.length) {
      return {
        ok: false,
        code: 'no_verified_materials',
        error: '暂无已下载并通过完整性校验的素材，请先下载选定剧集后再导入工作台项目。',
        task
      }
    }

    const materials = []
    for (const ep of verifiedEps) {
      const check = await verifyEpisodeFile(ep.file)
      if (!check.ok) continue
      materials.push({
        path: ep.file,
        name: ep.name || basename(ep.file),
        size: check.size,
        duration: Number(check.probe?.duration || 0),
        width: Number(check.probe?.width || 0),
        height: Number(check.probe?.height || 0),
        codec: check.probe?.codec || '',
        hasAudio: check.probe?.hasAudio !== false,
        episodeNo: ep.episodeNo,
        thumb: `${prefix}/thumb?path=${encodeURIComponent(ep.file)}&t=0.5`
      })
    }
    if (!materials.length) {
      return {
        ok: false,
        code: 'materials_missing_on_disk',
        error: '已下载素材文件已丢失或损坏，请重新下载后再导入。',
        task
      }
    }

    const cleanRealTitle = stripEpisodeSuffix(task.title)
    const isApproved = task.applicationStatus === 'approved' && Boolean(task.authorized) && Boolean(task.aliasName)
    const cleanAlias = isApproved ? stripEpisodeSuffix(task.aliasName) : ''
    const allowedPlatforms = mapChannelsToPlatforms(task.selectedChannels?.length ? task.selectedChannels : task.channels)
    const epRangeStr = formatEpisodeRange(materials.map((m) => m.episodeNo))
    const now = new Date().toISOString()

    // 若已关联项目且存在：增量更新，严格保留已有 artifacts / 旧成片 / 已有解说设置，绝不覆盖旧成片！
    let project = null
    if (task.projectId) {
      project = await loadProject(task.projectId).catch(() => null)
    }

    const prevConfig = project?.config && typeof project.config === 'object' ? project.config : {}
    const prevAlias = prevConfig.aliasConfig && typeof prevConfig.aliasConfig === 'object' ? prevConfig.aliasConfig : {}
    const subCfg = prevConfig.subtitle && typeof prevConfig.subtitle === 'object' ? prevConfig.subtitle : {}

    const fanqieMeta = {
      source: 'fanqie_kol',
      entryUrl: FANQIE_ENTRY_URL,
      contentType: task.contentType,
      contentTypeLabel: task.contentTypeLabel,
      taskId: task.taskId,
      bookId: task.bookId,
      dramaTitle: cleanRealTitle,
      cover: task.cover || '',
      onlineTime: task.onlineTime || '',
      gender: task.gender || '',
      categories: Array.isArray(task.categories) ? task.categories : [],
      category: task.category || '',
      aliasName: cleanAlias,
      aliasStatus: isApproved ? 'approved' : (task.applicationStatus || 'missing'),
      applicationId: task.applicationId || '',
      publishType: task.publishType || '解说混剪',
      publishTypeConfirmed: Boolean(task.publishTypeConfirmed),
      authorized: isApproved,
      approvedAt: task.approvedAt || null,
      channels: task.selectedChannels?.length ? task.selectedChannels : task.channels,
      allowedPlatforms,
      selectedEpisodes: materials.map((m) => m.episodeNo),
      episodeRange: epRangeStr,
      downloadDir: task.downloadDir,
      importedAt: now
    }

    const nextAliasConfig = {
      ...prevAlias,
      taskId: task.taskId,
      taskName: `${task.contentTypeLabel} · ${cleanRealTitle}`,
      aliasName: cleanAlias,
      aliasStatus: isApproved ? 'approved' : 'missing',
      taskAuthorized: isApproved,
      allowedPlatforms,
      // 严禁写入未核实的免费/已完结声明：保留已有核实证据（若人工已核实并填依据），否则强制 false + 空依据
      allEpisodesFreeVerified: Boolean(prevAlias.allEpisodesFreeVerified && String(prevAlias.freeEvidence || '').trim()),
      freeEvidence: Boolean(prevAlias.allEpisodesFreeVerified && String(prevAlias.freeEvidence || '').trim())
        ? String(prevAlias.freeEvidence).trim()
        : '',
      completedVerified: Boolean(prevAlias.completedVerified && String(prevAlias.completedEvidence || '').trim()),
      completedEvidence: Boolean(prevAlias.completedVerified && String(prevAlias.completedEvidence || '').trim())
        ? String(prevAlias.completedEvidence).trim()
        : '',
      platformAllowsStatusBadge: prevAlias.platformAllowsStatusBadge !== undefined ? Boolean(prevAlias.platformAllowsStatusBadge) : true,
      commercialDeclaration: prevAlias.commercialDeclaration || '商业推广 · 内容由 AI 辅助生成（请按平台要求勾选商业/AI声明）',
      copyrightNotice: prevAlias.copyrightNotice || '使用番茄达人中心授权素材制作，版权归原著作权方所有'
    }

    const nextConfig = {
      writingStyle: 'drama_viral',
      copyStyle: '简洁直接',
      narrationMode: 'insert',
      addOriginalDensity: 'auto',
      videoDuration: 'auto',
      aspect: '9:16',
      resolution: '1080P',
      fps: 25,
      sourceMode: 'auto',
      matchSourceLoudness: true,
      ...prevConfig,
      subtitle: {
        ...subCfg,
        ratio: subCfg.ratio === undefined || subCfg.ratio === null || Number(subCfg.ratio) === 0.052 ? 0.044 : subCfg.ratio
      },
      // 明确走别名分佣版，绝不误用星图挂载
      editionMode: 'alias',
      internalDramaTitle: cleanRealTitle,
      genre: prevConfig.genre || inferProjectGenre(task.contentType, task.category, cleanRealTitle),
      sourceDir: task.downloadDir,
      episodeSelection: epRangeStr,
      aliasConfig: nextAliasConfig,
      fanqieMeta
    }

    if (project) {
      project.materials = materials
      project.config = nextConfig
      project.updatedAt = now
      // 显式保留 project.artifacts 与磁盘旧成片，绝不清空或覆盖
    } else {
      const baseTitle = cleanAlias
        ? `${cleanRealTitle}-${cleanAlias}`
        : `${cleanRealTitle}-${epRangeStr || '番茄'}`
      const projectId = `fq-${safeSlug(task.taskId, 'task')}-${Date.now().toString(36)}`
      project = {
        id: projectId,
        name: baseTitle.slice(0, 60),
        createdAt: now,
        updatedAt: now,
        lastPhase: 'created',
        config: nextConfig,
        materials,
        artifacts: []
      }
    }

    await saveProject(project.id, project)
    task.projectId = project.id
    task.importedAt = now
    task.updatedAt = now
    await persistState()

    const editionSettings = normalizeEditionSettings(project.config, project.name)
    const editionValidation = validateAliasEdition(editionSettings)

    return {
      ok: true,
      projectId: project.id,
      project,
      importedCount: materials.length,
      episodeOrder: materials.map((m) => m.episodeNo),
      editionValidation,
      task
    }
  }

  // 独立、固定目录受限的打开素材目录接口：仅允许打开 DATA_ROOT/fanqie/downloads 下的任务子目录
  async function openDownloadDir({ taskId } = {}) {
    await ensureInit()
    const id = String(taskId || state.activeTaskId || '').trim()
    const task = id ? state.tasks[id] : null
    const rootAbs = resolve(downloadsRoot)
    const target = resolve(task?.downloadDir || rootAbs)
    const normRoot = process.platform === 'win32' ? rootAbs.toLowerCase() : rootAbs
    const normTarget = process.platform === 'win32' ? target.toLowerCase() : target
    const inside = normTarget === normRoot || normTarget.startsWith(normRoot + sep)
    if (!inside) {
      const err = new Error('目录越界：仅允许打开番茄隔离下载目录')
      err.status = 403
      throw err
    }
    await mkdir(target, { recursive: true })
    if (process.platform === 'win32') {
      spawn('explorer.exe', [target], { windowsHide: true, detached: true }).unref()
    }
    return { ok: true, dir: target }
  }

  return {
    FANQIE_ENTRY_URL,
    fanqieRoot,
    downloadsRoot,
    profileDir,
    ensureInit,
    getState,
    checkAuth,
    startLogin,
    refreshTasks,
    inspectTask,
    suggestAliases,
    applyAlias,
    queryApplicationStatus,
    downloadMaterials,
    importToProject,
    openDownloadDir
  }
}
