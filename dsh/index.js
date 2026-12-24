import { loadConfig, sanitizeConfigForClient, saveConfigUpdate, validateEndpoint } from '../lib/local-config.js'
// dsh-ai-video-commentary — Host half.
//
// Responsibilities:
//   1. Serve the workbench SPA (dist/) under /api/ai-video/app/.
//   2. Project store under ~/Documents/DSH AI视频解说 (one folder per project).
//   3. Material scan (local video files) and ffprobe metadata + ffmpeg thumbnails.
//   4. Job runner: spawn pipeline/runner.py, stream its JSON progress lines,
//      expose status + artifacts to the SPA. Batch creates serial queues.
//   5. Local media streaming (tts/bgm previews, chosen images) with Range.
//   6. Native Windows folder/file pickers through powershell -Command.
//   7. Proxy the DSH local OpenAI-compatible gateway for model listing.
//
// Deliberately no Config schema: all user-facing settings live inside the SPA,
// which keeps the DSH settings page free of a second surface to keep in sync.

import { spawn } from 'node:child_process'
import { closeSync, createReadStream, createWriteStream, existsSync, openSync, readFileSync } from 'node:fs'
import { mkdir, readFile, readdir, rename, rm, stat, writeFile } from 'node:fs/promises'
import { createHash, randomUUID } from 'node:crypto'
import { basename, delimiter, dirname, extname, isAbsolute, join, normalize, relative, resolve, sep } from 'node:path'
import { fileURLToPath } from 'node:url'
import { homedir } from 'node:os'
import { diffScript, learnFromScriptEdits, mergeSavedScriptReview } from '../lib/script-review.js'
import { psQuote, resolvePickerStart } from '../lib/picker.js'
import { createPublishManager } from '../lib/publish-manager.js'
import { createFanqieManager } from '../lib/fanqie-manager.js'
import { applyTaskRequirementsToPublishCopy, normalizeEditionSettings, normalizeTaskRequirements, validateAliasEdition } from '../lib/edition-helpers.js'
import { normalizeOpeningMode, resolveOpeningPolicy } from '../lib/opening-modes.js'
import {
  BAIDU_EXE, OUTPUT_DIR, SOURCE_DIR, STARMAP_URL, buildTaskProjectMeta, listImages, loadTasks, organizeTaskFiles, parseTaskText,
  pickNewVideos, saveTasks, taskDramaName, taskProjectConfig
} from '../lib/tasks.js'

export const name = 'dsh-ai-video-commentary'
export const inject = ['webServer']

const PKG = dirname(dirname(fileURLToPath(import.meta.url)))
const DIST = join(PKG, 'dist')
const PREFIX = '/api/ai-video'

const DATA_ROOT = process.env.DSH_AI_VIDEO_ROOT
  ? resolve(process.env.DSH_AI_VIDEO_ROOT)
  : join(homedir(), 'Documents', 'DSH AI视频解说')
const MODEL_DIR = process.env.DSH_AI_VIDEO_MODEL_DIR || join(DATA_ROOT, '.models')
const LEARNING_FILE = join(DATA_ROOT, 'learning.json')
const TASKS_FILE = join(DATA_ROOT, 'tasks.json')
const THUMB_DIR = join(DATA_ROOT, '.thumbs')
const PREVIEW_DIR = join(DATA_ROOT, '.preview')
const EXTERNAL_BIN = process.env.DSH_AI_VIDEO_BIN_DIR || join(process.env.LOCALAPPDATA ?? '', 'DSH-AIVideo', 'bin')

function resolveTool(envName, fileName) {
  if (process.env[envName]) return process.env[envName]
  for (const candidate of [join(EXTERNAL_BIN, fileName), join(PKG, 'bin', fileName)]) {
    if (existsSync(candidate)) return candidate
  }
  return fileName
}

const FFMPEG = resolveTool('DSH_AI_VIDEO_FFMPEG', 'ffmpeg.exe')
const FFPROBE = resolveTool('DSH_AI_VIDEO_FFPROBE', 'ffprobe.exe')
const VENV_PY = join(PKG, '.venv', 'Scripts', 'python.exe')
const PIPELINE_DEPS = join(PKG, '.pipeline-deps')

function resolvePython() {
  if (process.env.DSH_AI_VIDEO_PYTHON) return process.env.DSH_AI_VIDEO_PYTHON
  const candidates = [VENV_PY, join(PKG, '.venv', 'bin', 'python'),
    process.env.DSH_DESKTOP_OFFICE_RESOURCES
      ? join(process.env.DSH_DESKTOP_OFFICE_RESOURCES, 'office-runtime', 'primary-runtime', 'dependencies', 'python', 'python.exe')
      : ''
  ].filter(Boolean)
  for (const candidate of candidates) {
    if (existsSync(candidate)) return candidate
  }
  return 'python'
}

const PYTHON = resolvePython()
const publishManager = createPublishManager({
  dataRoot: DATA_ROOT,
  pkgDir: PKG,
  resolvePython: () => PYTHON,
  getProject: (pid) => loadProject(pid),
  logger: { error: (...a) => ctxLogger.error?.(...a), warn: (...a) => ctxLogger.warn?.(...a), info: (...a) => ctxLogger.info?.(...a) }
})
const fanqieManager = createFanqieManager({
  dataRoot: DATA_ROOT,
  pkgDir: PKG,
  resolvePython: () => PYTHON,
  runProbe: (file) => runProbe(file),
  loadProject: (pid) => loadProject(pid),
  saveProject: (pid, proj) => saveProject(pid, proj),
  projectDir: (pid) => projectDir(pid),
  prefix: PREFIX,
  logger: { error: (...a) => ctxLogger.error?.(...a), warn: (...a) => ctxLogger.warn?.(...a), info: (...a) => ctxLogger.info?.(...a) }
})
let localConfig = loadConfig()
function getGatewayUrl() { return localConfig.gateway || '' }
function getModelDefaults() { return localConfig.defaults || { vision: '', plot: '', copy: '' } }
function applySavedConfig(updated) {
  localConfig = updated
  // Keep process.env aligned when updated via UI so hot-reload overrides any startup env defaults.
  process.env.DSH_AI_VIDEO_CONFIG_FILE = updated.configFile
  process.env.DSH_AI_VIDEO_GATEWAY = updated.gateway || ''
  process.env.DSH_AI_VIDEO_GATEWAY_KEY = updated.key || ''
  process.env.DSH_AI_VIDEO_VISION_MODEL = updated.defaults?.vision || ''
  process.env.DSH_AI_VIDEO_PLOT_MODEL = updated.defaults?.plot || ''
  process.env.DSH_AI_VIDEO_TEXT_MODEL = updated.defaults?.copy || ''
  process.env.DSH_AI_VIDEO_ALLOW_CLI = updated.allowLocalCli ? '1' : '0'
  if (updated.asr) process.env.DSH_AI_VIDEO_ASR_URL = updated.asr
}

const PKG_VERSION = (() => {
  try {
    return JSON.parse(readFileSync(join(PKG, 'package.json'), 'utf8')).version || '0.0.0'
  } catch {
    return '0.0.0'
  }
})()

const LIMITS = { maxMaterials: 30, maxMinutes: 180 }
const DEFAULT_MAX_MATERIALS = LIMITS.maxMaterials

const VIDEO_EXT = new Set(['.mp4', '.mov', '.mkv', '.avi', '.wmv', '.flv', '.webm', '.m4v', '.ts', '.mts'])
const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.map': 'application/json; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.jpeg': 'image/jpeg',
  '.webp': 'image/webp',
  '.ico': 'image/x-icon',
  '.woff': 'font/woff',
  '.woff2': 'font/woff2',
  '.ttf': 'font/ttf',
  '.mp4': 'video/mp4',
  '.mp3': 'audio/mpeg',
  '.m4a': 'audio/mp4',
  '.ass': 'text/plain; charset=utf-8',
  '.srt': 'text/plain; charset=utf-8'
}

// /media is deliberately narrow: previews and locally picked images only.
const MEDIA_MIME = {
  '.mp3': 'audio/mpeg',
  '.m4a': 'audio/mp4',
  '.wav': 'audio/wav',
  '.jpg': 'image/jpeg',
  '.jpeg': 'image/jpeg',
  '.png': 'image/png',
  // 视频：逐句核对「文案 ↔ 画面」时要能直接播原片
  '.mp4': 'video/mp4',
  '.m4v': 'video/mp4',
  '.mov': 'video/quicktime',
  '.webm': 'video/webm',
  '.mkv': 'video/x-matroska',
  '.avi': 'video/x-msvideo',
  '.flv': 'video/x-flv',
  '.ts': 'video/mp2t'
}

const MODEL_TIERS = [
  { id: 'flash', label: '性能极速', charsPerPoint: 600 },
  { id: 'plus', label: '全能旗舰', charsPerPoint: 300 },
  { id: 'pro', label: '深度推理', charsPerPoint: 150 },
  { id: 'vip', label: '旗舰推理', charsPerPoint: 100 }
]

const TEMPLATES = [
  {
    id: 'shortdrama',
    name: '短剧爆款',
    desc: '字号大、金色描边、节奏强，配紧张氛围铺底',
    subtitle: {
      burn: true,
      font: 'Microsoft YaHei',
      size: 'large',
      color: '#FFFFFF',
      outline: 4,
      outlineColor: '#F0A92C',
      position: 'bottom',
      maxChars: 14,
      bilingual: false
    },
    bgm: { mode: 'builtin', preset: 'tension', volume: 0.2 }
  },
  {
    id: 'movie',
    name: '影视大片',
    desc: '白字黑边、稳重克制，配温暖铺底',
    subtitle: {
      burn: true,
      font: 'Microsoft YaHei',
      size: 'medium',
      color: '#FFFFFF',
      outline: 3,
      outlineColor: '#000000',
      position: 'bottom',
      maxChars: 16,
      bilingual: false
    },
    bgm: { mode: 'builtin', preset: 'warm', volume: 0.16 }
  },
  {
    id: 'doc',
    name: '纪录片',
    desc: '白字细边、安静干净，不使用背景音乐',
    subtitle: {
      burn: true,
      font: 'Microsoft YaHei',
      size: 'small',
      color: '#FFFFFF',
      outline: 1,
      outlineColor: '#000000',
      position: 'bottom',
      maxChars: 20,
      bilingual: false
    },
    bgm: { mode: 'none', preset: 'warm', volume: 0 }
  },
  {
    id: 'knowledge',
    name: '科普',
    desc: '白字青描边、信息密度高，配轻律动铺底',
    subtitle: {
      burn: true,
      font: 'Microsoft YaHei',
      size: 'medium',
      color: '#FFFFFF',
      outline: 3,
      outlineColor: '#00E5FF',
      position: 'bottom',
      maxChars: 16,
      bilingual: false
    },
    bgm: { mode: 'builtin', preset: 'pulse', volume: 0.12 }
  },
  { id: 'none', name: '请选择模板', desc: '', subtitle: {}, bgm: {} }
]

const BGM_PRESETS = {
  tension: {
    input: 'sine=frequency=55:duration=8',
    filter: 'tremolo=f=4:d=0.6,lowpass=f=400,volume=0.5'
  },
  warm: {
    input: 'sine=frequency=196:duration=8',
    filter: 'lowpass=f=800,volume=0.35'
  },
  pulse: {
    input: 'anoisesrc=color=pink:duration=8',
    filter: 'lowpass=f=1200,tremolo=f=6:d=0.8,volume=0.4'
  }
}

// edge-tts is driven through an inline program so no .ps1/.py file has to be
// shipped; sys.argv[1..6] carry the parameters after `-c`.
const TTS_SCRIPT = [
  'import asyncio, sys',
  'import edge_tts',
  'text, voice, rate, pitch, volume, out = sys.argv[1:7]',
  'async def main():',
  '    communicate = edge_tts.Communicate(text, voice, rate=rate, pitch=pitch, volume=volume)',
  '    with open(out, "wb") as handle:',
  '        async for chunk in communicate.stream():',
  '            if chunk.get("type") == "audio":',
  '                handle.write(chunk["data"])',
  'asyncio.run(main())'
].join('\n')

const DEFAULT_TTS_TEXT = '这是一段试听，用来确认音色与语速。'

// ── small helpers ───────────────────────────────────────────────────────────

const jobs = new Map() // projectId -> { proc, state, closeWaiters }
const batchQueues = new Map() // batchId -> { ids, index, running, finished, error }

function sendJson(res, status, value) {
  const body = JSON.stringify(value)
  res.statusCode = status
  res.setHeader('content-type', 'application/json; charset=utf-8')
  res.setHeader('cache-control', 'no-store')
  res.end(body)
}

function sendText(res, status, text, type = 'text/plain; charset=utf-8') {
  res.statusCode = status
  res.setHeader('content-type', type)
  res.end(text)
}

function readBody(req, limit = 2 * 1024 * 1024) {
  return new Promise((resolvePromise, reject) => {
    let total = 0
    const chunks = []
    req.on('data', (chunk) => {
      total += chunk.length
      if (total > limit) {
        reject(new Error('body too large'))
        req.destroy()
        return
      }
      chunks.push(chunk)
    })
    req.on('end', () => {
      const text = Buffer.concat(chunks).toString('utf8')
      if (!text) return resolvePromise({})
      try {
        resolvePromise(JSON.parse(text))
      } catch {
        reject(new Error('invalid json'))
      }
    })
    req.on('error', reject)
  })
}

function slug(value, fallback = '') {
  const cleaned = Array.from(
    String(value ?? '')
      .normalize('NFC')
      .toLowerCase()
      .replace(/[^\p{L}\p{N}_-]+/gu, '-')
      .replace(/^-+|-+$/g, '')
  )
    .slice(0, 64)
    .join('')
    .replace(/-+$/g, '')
  return cleaned || fallback
}

function newProjectId(name) {
  const suffix = randomUUID()
  const prefix = Array.from(slug(name, 'project')).slice(0, 63 - suffix.length).join('')
  return `${prefix}-${suffix}`
}

const projectDir = (id) => join(DATA_ROOT, slug(id))

function containedPath(root, relative) {
  const absolute = resolve(root, normalize(relative).replace(/^([/\\])+/, ''))
  return absolute === root || absolute.startsWith(root + sep) ? absolute : null
}

function sha1(value) {
  return createHash('sha1').update(value).digest('hex')
}

// Query parsing that keeps backslashes and plus signs intact: fetch/UI clients
// encode paths with encodeURIComponent, where '+' is already %2B, so a literal
// '+' in the raw query must NOT be turned into a space (URLSearchParams would).
function queryValue(url, key) {
  const raw = String(url?.search ?? '')
  const text = raw.startsWith('?') ? raw.slice(1) : raw
  if (!text) return ''
  for (const part of text.split('&')) {
    if (!part) continue
    const index = part.indexOf('=')
    const name = index < 0 ? part : part.slice(0, index)
    if (name !== key) continue
    const value = index < 0 ? '' : part.slice(index + 1)
    try {
      return decodeURIComponent(value)
    } catch {
      return value
    }
  }
  return ''
}

// Absolute + NUL-free only. Traversal is neutralised by resolve(), and callers
// still stat() the result, so a missing file can never be served.
function absoluteExistingPath(raw) {
  const value = String(raw ?? '').trim()
  if (!value || value.includes('\u0000')) return null
  if (!isAbsolute(value)) return null
  return resolve(value)
}

// 同分钟连续试剪也不互相覆盖：精确到毫秒并带随机后缀的输出目录名。
function recutStamp() {
  const d = new Date()
  const p = (n, l = 2) => String(n).padStart(l, '0')
  const ms = p(d.getMilliseconds(), 3)
  const rand = Math.random().toString(36).slice(2, 6)
  return `${d.getFullYear()}${p(d.getMonth() + 1)}${p(d.getDate())}-${p(d.getHours())}${p(d.getMinutes())}${p(d.getSeconds())}-${ms}-${rand}`
}

function normalizePercent(value, fallback) {
  if (value === undefined || value === null || value === '') return fallback
  const text = String(value).trim()
  if (/^[+-]?\d+(\.\d+)?%$/.test(text)) return text.startsWith('-') ? text : `+${text.replace(/^\+/, '')}`
  const number = Number(text)
  if (Number.isFinite(number)) return `${number < 0 ? '' : '+'}${number}%`
  return fallback
}

function normalizeHz(value, fallback) {
  if (value === undefined || value === null || value === '') return fallback
  const text = String(value).trim()
  if (/^[+-]?\d+(\.\d+)?(Hz|hz)$/.test(text)) return text.startsWith('-') ? text : `+${text.replace(/^\+/, '')}`
  const number = Number(text)
  if (Number.isFinite(number)) return `${number < 0 ? '' : '+'}${number}Hz`
  return fallback
}

function modelTier(id) {
  const text = String(id ?? '').toLowerCase()
  if (text.includes('flash')) return 'flash'
  if (text.includes('vip')) return 'vip'
  if (text.includes('max')) return 'vip'
  if (text.includes('pro')) return 'pro'
  return 'plus'
}

// Model IDs are opaque and case-sensitive. Do not translate provider names.
function normalizeModelId(raw) {
  return String(raw ?? '').trim()
}

function pipelineEnv() {
  return {
    ...process.env,
    PYTHONUNBUFFERED: '1',
    PYTHONIOENCODING: 'utf-8',
    PYTHONPATH: [PIPELINE_DEPS, process.env.PYTHONPATH].filter(Boolean).join(delimiter),
    DSH_AI_VIDEO_FFMPEG: FFMPEG,
    DSH_AI_VIDEO_FFPROBE: FFPROBE,
    DSH_AI_VIDEO_CONFIG_FILE: localConfig.configFile,
    DSH_AI_VIDEO_GATEWAY: getGatewayUrl(),
    DSH_AI_VIDEO_GATEWAY_KEY: localConfig.key,
    DSH_AI_VIDEO_VISION_MODEL: getModelDefaults().vision,
    DSH_AI_VIDEO_PLOT_MODEL: getModelDefaults().plot,
    DSH_AI_VIDEO_TEXT_MODEL: getModelDefaults().copy,
    DSH_AI_VIDEO_ALLOW_CLI: localConfig.allowLocalCli ? '1' : '0',
    DSH_AI_VIDEO_ASR_URL: localConfig.asr,
    DSH_AI_VIDEO_ROOT: DATA_ROOT,
    DSH_AI_VIDEO_MODEL_DIR: MODEL_DIR,
    DSH_AI_VIDEO_LEARNING: LEARNING_FILE,
    HF_ENDPOINT: process.env.HF_ENDPOINT || 'https://hf-mirror.com',
    HF_HUB_DISABLE_SYMLINKS_WARNING: '1'
  }
}

function loadProject(id) {
  return readFile(join(projectDir(id), 'project.json'), 'utf8').then(JSON.parse)
}

async function saveProject(id, project) {
  const dir = projectDir(id)
  await mkdir(dir, { recursive: true })
  const temp = join(dir, `project-${randomUUID()}.tmp`)
  try {
    await writeFile(temp, JSON.stringify(project, null, 2), 'utf8')
    await rename(temp, join(dir, 'project.json'))
  } finally {
    await rm(temp, { force: true })
  }
}

const projectWrites = new Map()
function withProjectLock(id, operation) {
  const key = projectDir(id)
  const pending = (projectWrites.get(key) || Promise.resolve()).catch(() => {}).then(operation)
  projectWrites.set(key, pending)
  return pending.finally(() => {
    if (projectWrites.get(key) === pending) projectWrites.delete(key)
  })
}

function updateProject(id, edit) {
  return withProjectLock(id, async () => {
    const latest = await loadProject(id)
    edit(latest)
    latest.updatedAt = new Date().toISOString()
    await saveProject(id, latest)
    return latest
  })
}

// 一个剧一个项目：同名 + 同素材视为同一个项目，避免每次「新建」都生成一堆 mxxxx 目录。
function materialsKey(list) {
  return (Array.isArray(list) ? list : [])
    .map((item) => String(item && item.path ? item.path : item || ''))
    .filter(Boolean)
    .map((path) => process.platform === 'win32' ? resolve(path).toLowerCase() : resolve(path))
    .sort()
    .join('|')
}

async function reuseExistingProject(name, materials) {
  const wanted = materialsKey(materials)
  if (!wanted) return null
  try {
    const rows = await listProjects()
    for (const row of rows) {
      if (String(row.name || '') !== String(name || '')) continue
      const project = await loadProject(row.id)
      if (materialsKey(project.materials) === wanted) return project
    }
  } catch {
    /* 查不到就照旧新建 */
  }
  return null
}


async function listProjects() {
  await mkdir(DATA_ROOT, { recursive: true })
  const entries = await readdir(DATA_ROOT, { withFileTypes: true })
  const rows = []
  for (const entry of entries) {
    if (!entry.isDirectory() || entry.name.startsWith('.')) continue
    try {
      const project = JSON.parse(await readFile(join(DATA_ROOT, entry.name, 'project.json'), 'utf8'))
      const job = jobs.get(project.id)
      const phase = job ? job.state.phase : (project.lastPhase ?? 'created')
      rows.push({
        id: project.id,
        name: project.name,
        createdAt: project.createdAt,
        updatedAt: project.updatedAt,
        materials: (project.materials ?? []).length,
        status: phase,
        phase,
        progress: job?.state.progress ?? 0,
        stage: job?.state.stage ?? null,
        artifacts: project.artifacts ?? []
      })
    } catch {
      /* not a project folder */
    }
  }
  rows.sort((a, b) => String(b.updatedAt).localeCompare(String(a.updatedAt)))
  return rows
}

function pipeFile(req, res, file, info, type) {
  res.setHeader('content-type', type)
  res.setHeader('accept-ranges', 'bytes')
  const range = req.headers.range
  if (range && /^bytes=\d*-\d*$/.test(range)) {
    const [startText, endText] = range.slice(6).split('-')
    let start = startText ? Number(startText) : 0
    let end = endText ? Number(endText) : info.size - 1
    if (!Number.isFinite(start) || start < 0) start = 0
    if (!Number.isFinite(end) || end >= info.size) end = info.size - 1
    if (end < start) {
      res.statusCode = 416
      res.setHeader('content-range', `bytes */${info.size}`)
      res.end()
      return
    }
    res.statusCode = 206
    res.setHeader('content-range', `bytes ${start}-${end}/${info.size}`)
    res.setHeader('content-length', String(end - start + 1))
    createReadStream(file, { start, end }).pipe(res)
    return
  }
  res.statusCode = 200
  res.setHeader('content-length', String(info.size))
  createReadStream(file).pipe(res)
}

// ── ffprobe / ffmpeg / python runners ──────────────────────────────────────

function runProbeWith(file, tool) {
  return new Promise((resolvePromise, reject) => {
    const args = ['-v', 'error', '-print_format', 'json', '-show_format', '-show_streams', file]
    const child = spawn(tool, args, { stdio: ['ignore', 'pipe', 'pipe'], windowsHide: true })
    let out = ''
    let err = ''
    child.stdout.on('data', (chunk) => (out += chunk))
    child.stderr.on('data', (chunk) => (err += chunk))
    child.on('error', reject)
    child.on('close', (code) => {
      if (code !== 0) return reject(new Error(err.trim() || `ffprobe exited ${code}`))
      try {
        const data = JSON.parse(out)
        const video = (data.streams ?? []).find((stream) => stream.codec_type === 'video')
        resolvePromise({
          duration: Number(data.format?.duration ?? video?.duration ?? 0),
          width: Number(video?.width ?? 0),
          height: Number(video?.height ?? 0),
          codec: video?.codec_name ?? '',
          hasAudio: (data.streams ?? []).some((stream) => stream.codec_type === 'audio')
        })
      } catch (error) {
        reject(error)
      }
    })
  })
}

function runProbe(file) {
  return runProbeWith(file, FFPROBE)
}

function runFfmpegCapture(args) {
  return new Promise((resolvePromise, reject) => {
    const child = spawn(FFMPEG, args, { stdio: ['ignore', 'pipe', 'pipe'], windowsHide: true })
    let out = ''
    let err = ''
    child.stdout.on('data', (chunk) => (out += chunk))
    child.stderr.on('data', (chunk) => (err += chunk))
    child.on('error', reject)
    child.on('close', (code) => (code === 0 ? resolvePromise(out) : reject(new Error(err.trim().slice(0, 400) || `ffmpeg exited ${code}`))))
  })
}

// Runs ffmpeg to completion with a hard deadline; resolves on exit 0 only.
function runFfmpeg(args, { timeoutMs = 30000 } = {}) {
  return new Promise((resolvePromise, reject) => {
    const child = spawn(FFMPEG, args, { stdio: ['ignore', 'pipe', 'pipe'], windowsHide: true })
    let err = ''
    let settled = false
    const finish = (error) => {
      if (settled) return
      settled = true
      clearTimeout(timer)
      if (error) reject(error)
      else resolvePromise()
    }
    const timer = setTimeout(() => {
      try {
        child.kill()
      } catch {
        /* already gone */
      }
      finish(new Error('ffmpeg 超时'))
    }, timeoutMs)
    child.stdout.on('data', () => {})
    child.stderr.on('data', (chunk) => {
      err += chunk
      if (err.length > 8000) err = err.slice(-8000)
    })
    child.on('error', (error) => finish(error))
    child.on('close', (code) => {
      if (code === 0) return finish(null)
      finish(new Error(err.trim().slice(-600) || `ffmpeg exited ${code}`))
    })
  })
}


// ── 六段式审核流（转录 → 校对 → 视觉片段 → 时间线 → 剧情 → 文案） ──────────
// 后端在 pipeline/review_flow.py：只用标准库 + ffmpeg + 本地 ASR + 本地网关，
// 不 import runner，避免把整条 pipeline 和 torch 拉进这个进程。
const REVIEW_SCRIPT = join(PKG, 'pipeline', 'review_flow.py')
const MODEL_PROBE_SCRIPT = join(PKG, 'pipeline', 'model_probe.py')
const REVIEW_ROOT_FALLBACK = join(DATA_ROOT, 'review')
const REVIEW_ROOT_MARKER = join(PKG, '.review-root')

// 后端探测出「ffmpeg 能落盘」的目录后会写在 marker 里；这里跟着它走，
// 否则会出现：产物在 .review-runs、宿主却只认 Documents\review → /review-file 403 路径越界。
function reviewRootDir() {
  try {
    const marked = readFileSync(REVIEW_ROOT_MARKER, 'utf8').trim()
    if (marked && existsSync(marked)) return marked   // marker 可能是乱码路径，必须校验
  } catch { /* 还没探测过 */ }
  const fromEnv = String(process.env.DSH_AI_VIDEO_REVIEW_ROOT || '').trim()
  return fromEnv || REVIEW_ROOT_FALLBACK
}

// 历史不分家：run 可能落在任一可写根里，按实际存在的位置解析
function resolveRunRoot(runId) {
  const safe = String(runId || '').replace(/[^0-9A-Za-z_.-]/g, '')
  const candidates = [reviewRootDir(), join(PKG, '.review-runs'), REVIEW_ROOT_FALLBACK]
  for (const base of candidates) {
    if (!safe) break
    if (existsSync(join(base, safe, 'state.json')) || existsSync(join(base, safe))) return base
  }
  return reviewRootDir()
}

function reviewEnv() {
  const env = { ...pipelineEnv() }
  // 只有用户显式指定时才钉死根；否则让后端自己探测并写 marker
  const explicit = String(process.env.DSH_AI_VIDEO_REVIEW_ROOT || '').trim()
  if (explicit) env.DSH_AI_VIDEO_REVIEW_ROOT = explicit
  return env
}


// 审核流与项目绑定：素材、名字、风格都从 project.json 取，前端不需要再填视频/字幕
function reviewMaterials(project) {
  const spec = String(project.config?.episodeSelection || '').trim()
  const all = project.materials || []
  if (!spec) return all
  const wanted = new Set()
  for (const part of spec.split(/[,，、;；\s]+/)) {
    const match = part.match(/^(\d{1,4})(?:[-~至](\d{1,4}))?$/)
    if (!match) continue
    const a = Number(match[1]), b = Number(match[2] || a)
    for (let n = Math.min(a,b); n <= Math.max(a,b); n++) wanted.add(n)
  }
  const selected = all.filter(item => {
    const stem = basename(item.name || item.path || '').replace(/\.[^.]*$/, '')
    const found = stem.match(/第\s*(\d{1,4})\s*集/) || stem.match(/\bEP?\s*(\d{1,4})\b/i) ||
      stem.match(/^(\d{1,4})(?:[_\-\s.]|$)/)
    return found && wanted.has(Number(found[1]))
  })
  if (!selected.length) throw new Error('所选集数未匹配到原片，请检查素材文件名和选集范围')
  return selected
}

const ACTIVE_WRITING_STYLES = {
  drama_viral: 'drama_viral',
  '短剧爆款解说（增强）': 'drama_viral',
  '短剧爆款解说(增强)': 'drama_viral',
  highlight_flashback: 'highlight_flashback',
  '高光倒叙': 'highlight_flashback',
  '先高能后倒叙（打脸逆袭）': 'highlight_flashback',
  '先高能后倒叙(打脸逆袭)': 'highlight_flashback',
  '高光倒叙闭环': 'highlight_flashback',
  anomaly_ladder: 'anomaly_ladder',
  '阶梯推进': 'anomaly_ladder',
  '穿越发家致富': 'anomaly_ladder',
  '奇遇升级': 'anomaly_ladder',
  '开局奇遇·层层升级（穿越养成）': 'anomaly_ladder',
  '开局奇遇·层层升级(穿越养成)': 'anomaly_ladder',
  '异变阶梯推进': 'anomaly_ladder',
  info_gap_roast: 'info_gap_roast',
  '吃瓜吐槽': 'info_gap_roast',
  '上帝视角·吃瓜吐槽（都市误会）': 'info_gap_roast',
  '上帝视角·吃瓜吐槽(都市误会)': 'info_gap_roast',
  '信息差吐槽': 'info_gap_roast'
}
const ACTIVE_COPY_STYLES = [
  '爆款说书（强钩子）',
  '简洁直接', '幽默诙谐', '家常共情', '冷静纪实',
  '紧张利落', '温柔克制', '爽快有力', '古风白话'
]
const LEGACY_COPY_STYLE_FALLBACK = {
  '第三人称剧情': '简洁直接',
  '轻松口语化': '家常共情',
  '感性抒情': '家常共情',
  '严肃叙事': '冷静纪实',
  '冷静理智': '冷静纪实',
  '夸张戏剧': '紧张利落',
  '故事化叙述': '简洁直接',
  '富有画面感': '简洁直接',
  '讽刺批判': '简洁直接',
  '悬疑神秘': '冷静纪实',
  '专业分析': '冷静纪实',
  '插件默认': '简洁直接',
  '默认': '简洁直接',
  speech: '家常共情',
  simple: '简洁直接',
  humor: '幽默诙谐',
  tragedy: '紧张利落',
  serious: '冷静纪实',
  story: '简洁直接',
  emotional: '家常共情',
  rational: '冷静纪实',
  criticism: '简洁直接',
  mystery: '冷静纪实',
  analysis: '冷静纪实',
  visual: '简洁直接'
}

function normalizeWritingStyleId(raw) {
  const value = String(raw || '').trim()
  if (!value) return 'drama_viral'
  const normalized = value.replace(/\(/g, '（').replace(/\)/g, '）')
  return ACTIVE_WRITING_STYLES[value] || ACTIVE_WRITING_STYLES[normalized] || 'drama_viral'
}

function normalizeCopyStyleName(raw) {
  const value = String(raw || '').trim()
  if (!value) return '简洁直接'
  if (ACTIVE_COPY_STYLES.includes(value)) return value
  return LEGACY_COPY_STYLE_FALLBACK[value] || '简洁直接'
}

async function reviewProjectSpec(body) {
  const projectId = String(body.projectId || '').trim()
  if (!projectId) return { ...body }
  const project = await loadProject(projectId)
  const config = project.config || {}
  const resolvedCopyStyle = normalizeCopyStyleName(
    body.copyStyle || body.style || (Array.isArray(body.styles) && body.styles[0]) || config.copyStyle || '简洁直接'
  )
  const resolvedWritingStyle = normalizeWritingStyleId(body.writingStyle || body.technique || config.writingStyle || 'drama_viral')
  const styles = [resolvedCopyStyle]
  const resolvedOpeningMode = normalizeOpeningMode(
    body.openingMode !== undefined
      ? body
      : (body.hotOpening !== undefined ? { hotOpening: body.hotOpening } : config),
    true
  )
  return {
    ...body,
    projectId,
    projectDir: projectDir(projectId),
    materials: reviewMaterials(project).map((item) => item.path).filter(Boolean),
    name: body.name || project.name,
    genre: body.genre || config.genre || 'drama',
    wordCount: Number(body.wordCount || config.narrationWords || config.wordCount || 500),
    styles,
    style: resolvedCopyStyle,
    copyModel: normalizeModelId(body.copyModel),
    visionModel: normalizeModelId(body.visionModel),
    plotModel: normalizeModelId(body.plotModel),
    technique: resolvedWritingStyle,
    writingStyle: resolvedWritingStyle,
    copyStyle: resolvedCopyStyle,
    narrationMode: body.narrationMode || config.narrationMode || 'insert',
    addOriginalDensity: body.addOriginalDensity || config.addOriginalDensity || 'auto',
    originalRatioPct: body.originalRatioPct !== undefined ? body.originalRatioPct : (config.originalRatioPct ?? null),
    openingMode: resolvedOpeningMode,
    hotOpening: resolvedOpeningMode === 'highlight_flashback',
    autoRoleNames: body.autoRoleNames !== undefined ? Boolean(body.autoRoleNames) : Boolean(config.autoRoleNames),
    preferRelationNames: body.preferRelationNames !== undefined ? Boolean(body.preferRelationNames) : (config.preferRelationNames !== undefined ? Boolean(config.preferRelationNames) : true),
    timelineMode: body.timelineMode || config.timelineMode || 'normal',
    videoDuration: body.videoDuration || config.videoDuration || 'auto',
    vlm: body.vlm === undefined ? true : Boolean(body.vlm),
    useFacts: body.useFacts === undefined ? true : Boolean(body.useFacts),
    sceneThreshold: Number(body.sceneThreshold || 0.3)
  }
}

async function runReviewJson(action, spec, { timeoutMs = 180000 } = {}) {
  const specFile = join(DATA_ROOT, `.review-${Date.now()}-${Math.random().toString(36).slice(2, 8)}.json`)
  await writeFile(specFile, JSON.stringify(spec || {}), 'utf8')
  try {
    const result = await runPython([REVIEW_SCRIPT, action, '--json', specFile], { timeoutMs, env: reviewEnv() })
    const lines = String(result.out || '').split(/\r?\n/).filter((line) => line.trim().startsWith('{'))
    let payload = null
    for (let index = lines.length - 1; index >= 0; index -= 1) {
      try { payload = JSON.parse(lines[index]); break } catch { /* 继续往上找 */ }
    }
    if (!payload) {
      return { ok: false, error: result.timeout ? '审核流命令超时' : '审核流没有返回 JSON', stderr: String(result.err || '').slice(-2000) }
    }
    return payload
  } finally {
    rm(specFile, { force: true }).catch(() => {})
  }
}


// 把「文案 ↔ 画面」对应表落到项目里，渲染端（runner）按它剪，不再重新匹配
async function writePinnedShots(runId, projectId, style) {
  if (!projectId) return null
  try {
    const map = await runReviewJson('copy-map', { runId, style: style || '' }, { timeoutMs: 180000 })
    if (!map || map.ok === false || !Array.isArray(map.rows) || !map.rows.length) return null
    const outDir = join(projectDir(projectId), 'output')
    await mkdir(outDir, { recursive: true })
    const file = join(outDir, 'pinned_shots.json')
    const rows = map.rows.map((row) => ({
      no: row.no, path: row.path, t: row.t, text: row.text,
      episode: row.episode, beat: row.beat, frameFrom: row.frameFrom
    }))
    await writeFile(file, JSON.stringify({ runId, style: map.style || style || '', rows }, null, 1), 'utf8')
    return file
  } catch (error) {
    console.error('[ai-video] pinned_shots 写入失败:', String(error?.message || error))
    return null
  }
}


// A review run owns one project. Match full paths, normalizing old lexicographic lists to a common order.
function reviewSources(materials) {
  return JSON.stringify((materials || []).map(item => {
    const path = resolve(String(item?.path || item || ''))
    return process.platform === 'win32' ? path.toLowerCase() : path
  }).sort())
}

function assertReviewOwner(state, project, runId) {
  if (!state || state.runId !== runId || (state.projectId && state.projectId !== project.id)) {
    throw new Error('这份文案属于其他工作流或项目，请从历史记录打开原工作流')
  }
  if (state.materials?.length && reviewSources(state.materials) !== reviewSources(reviewMaterials(project))) {
    throw new Error('项目原片已经变化，请恢复生成这份文案时的原片再开渲')
  }
}

function reviewJobActive(id) {
  const proc = jobs.get(id)?.proc
  return !!proc && proc.exitCode === null && proc.signalCode === null
}

const applyingReviews = new Set()

async function inspectReview(project, expected = {}) {
  const target = join(projectDir(project.id), 'output', 'script_review.json')
  const raw = await readFile(target, 'utf8').catch(() => '')
  let script
  try { script = JSON.parse(raw) } catch { /* missing or incomplete */ }
  if (!Array.isArray(script?.lines) || !script.lines.some(line => typeof line === 'string' && line.trim())) {
    return { ok: false, error: '项目中没有有效的已确认文案，请重新选择这份文案开渲' }
  }
  const reviewHash = createHash('sha256').update(JSON.stringify([project.id, reviewSources(reviewMaterials(project)), raw])).digest('hex')
  if ((expected.reviewRunId && script.runId !== expected.reviewRunId) ||
      (expected.reviewStyle && script.style !== expected.reviewStyle) ||
      (expected.reviewHash && reviewHash !== expected.reviewHash)) {
    return { ok: false, error: '已确认的工作流、文案版本或原片发生了变化，请重新选择文案开渲' }
  }
  return { ok: true, from: 'project', reviewHash }
}

// Explicit workflow requests must never silently substitute the latest script.
async function ensureScriptReview(projectId, expected = {}, currentProject = null) {
  const target = join(projectDir(projectId), 'output', 'script_review.json')
  if (expected.reviewRunId || expected.reviewHash || expected.reviewStyle) {
    return inspectReview(currentProject || await loadProject(projectId), expected)
  }
  if (existsSync(target)) return { ok: true, from: 'project' }
  try {
    const list = await runReviewJson('list', {}, { timeoutMs: 60000 })
    let rows = (list && list.runs ? list.runs : []).filter((row) => row && row.projectId === projectId)
    if (!rows.length) {
      // 历史遗留：run 的 projectId 为空或指向旧项目目录 → 按项目名/素材兜底匹配
      const byNameFallback = (list && list.runs ? list.runs : []).filter((row) => {
        if (!row || !row.runId) return false
        const runName = String(row.name || '')
        const project = String(row.projectName || projectId)
        const core = project.replace(/[（(].*?[)）]/g, '')
        return core && runName && runName.indexOf(core) >= 0
      })
      if (byNameFallback.length) rows = byNameFallback
    }
    for (const row of rows) {
      const state = await runReviewJson('state', { runId: row.runId }, { timeoutMs: 60000 })
      const original = state?.state
      if (!original || (original.projectId && original.projectId !== projectId)) continue
      const owner = await loadProject(projectId)
      if (!original.projectId && !original.materials?.length) continue
      if (original.materials?.length && reviewSources(original.materials) !== reviewSources(reviewMaterials(owner))) continue
      const stages = original.stages || []
      const copy = stages.find((item) => item && item.key === 'copy')
      if (!copy || copy.status !== 'done') continue
      const applied = await runReviewJson('apply',
        { runId: row.runId, style: '', projectDir: projectDir(projectId) }, { timeoutMs: 120000 })
      if (applied && applied.ok !== false) return { ok: true, from: row.runId }
    }
  } catch (error) {
    return { ok: false, error: `自动落地文案失败：${String(error && error.message ? error.message : error)}` }
  }
  return {
    ok: false,
    error: '这个项目还没有可渲染的文案：先在工作流里跑完第 6 步「生成解说文案」并点「确认文案」，'
      + '或者确认右上角选的项目就是刚生成文案的那个项目'
  }
}


function spawnReviewStage(runId, stage, params) {
  const specFile = join(DATA_ROOT, `.review-stage-${Date.now()}-${Math.random().toString(36).slice(2, 8)}.json`)
  const spec = { action: 'stage', runId, stage, ...(params || {}) }
  return writeFile(specFile, JSON.stringify(spec), 'utf8').then(async () => {
    // stderr 落盘：进程为什么死，下次能直接看 traceback
    const logDir = join(reviewRootDir(), String(runId).replace(/[^0-9A-Za-z_.-]/g, ''))
    await mkdir(logDir, { recursive: true }).catch(() => {})
    const logPath = join(logDir, `stage-${stage}.log`)
    let stream = null
    try { stream = createWriteStream(logPath, { flags: 'a' }) } catch { stream = null }
    // 不要 detached：DETACHED_PROCESS 会让 python 没有控制台，它再启的 ffmpeg 会各自弹窗
    const child = spawn(PYTHON, [REVIEW_SCRIPT, 'stage', '--json', specFile], {
      env: reviewEnv(), windowsHide: true, detached: false,
      stdio: ['ignore', 'ignore', stream ? 'pipe' : 'ignore']
    })
    if (stream && child.stderr) {
      child.stderr.pipe(stream)
      child.on('close', () => { try { stream.end() } catch { /* noop */ } })
    }
    child.unref()
    return { ok: true, runId, stage, pid: child.pid, log: logPath }
  })
}


function spawnReviewAction(action, spec, tag) {
  const specFile = join(DATA_ROOT, `.review-${tag || action}-${Date.now()}-${Math.random().toString(36).slice(2, 8)}.json`)
  return writeFile(specFile, JSON.stringify(spec), 'utf8').then(async () => {
    let stream = null
    try {
      const logDir = join(reviewRootDir(), String(spec.runId || 'unknown').replace(/[^0-9A-Za-z_.-]/g, ''))
      await mkdir(logDir, { recursive: true })
      stream = createWriteStream(join(logDir, `stage-${tag || action}.log`), { flags: 'a' })
    } catch { stream = null }
    const child = spawn(PYTHON, [REVIEW_SCRIPT, action, '--json', specFile], {
      env: reviewEnv(), windowsHide: true, detached: false,
      stdio: ['ignore', 'ignore', stream ? 'pipe' : 'ignore']
    })
    if (stream && child.stderr) {
      child.stderr.pipe(stream)
      child.on('close', () => { try { stream.end() } catch { /* noop */ } })
    }
    child.unref()
    return { ok: true, action, pid: child.pid, spec: specFile }
  })
}

async function serveReviewFile(req, res, url) {
  const runId = String(url.searchParams.get('runId') || '')
  const raw = String(url.searchParams.get('path') || '')
  const safeRun = runId.replace(/[^0-9A-Za-z_.-]/g, '')
  const baseRoot = reviewRootDir()
  const root = join(baseRoot, safeRun)
  const file = raw && isAbsolute(raw) ? normalize(raw) : normalize(join(root, raw))
  // 允许的范围：本次 run 目录 或 整个审核根（绝对路径都落在这里）
  const inside = (parent) => {
    const rel = relative(normalize(parent), file)
    return rel === '' || (!rel.startsWith('..') && !isAbsolute(rel))
  }
  if (!inside(root) && !inside(baseRoot)) {
    return sendJson(res, 403, {
      ok: false,
      error: '路径越界',
      hint: `宿主只允许读 ${baseRoot} 以内的产物（当前请求 ${file}）`
    })
  }
  const info = await stat(file).catch(() => null)
  if (!info?.isFile()) return sendJson(res, 404, { ok: false, error: '产物不存在' })
  const ext = extname(file).toLowerCase()
  const type = { '.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg',
                 '.mp4': 'video/mp4', '.json': 'application/json; charset=utf-8' }[ext]
    || 'text/plain; charset=utf-8'
  res.statusCode = 200
  res.setHeader('content-type', type)
  res.setHeader('cache-control', 'no-store')
  createReadStream(file).pipe(res)
}

function runModelProbe(args, timeoutMs, { gatewayIds = null, gatewayError = '' } = {}) {
  const specFile = join(DATA_ROOT, `.model-probe-${Date.now()}-${Math.random().toString(36).slice(2, 8)}.json`)
  const spec = gatewayIds !== null ? { gatewayIds, gatewayError } : null
  const prepare = spec ? writeFile(specFile, JSON.stringify(spec), 'utf8') : Promise.resolve()
  return prepare.then(async () => {
    const fullArgs = spec ? [MODEL_PROBE_SCRIPT, ...args, '--json', specFile] : [MODEL_PROBE_SCRIPT, ...args]
    try {
      const result = await runPython(fullArgs, { timeoutMs: timeoutMs || 30000, env: reviewEnv() })
      const lines = String(result.out || '').split(/\r?\n/).filter((line) => line.trim().startsWith('{'))
      for (let index = lines.length - 1; index >= 0; index -= 1) {
        try { return JSON.parse(lines[index]) } catch { /* 继续往上找 */ }
      }
      return { ok: false, error: result.timeout ? '模型探活超时' : '模型探活没有返回 JSON', stderr: String(result.err || '').slice(-800) }
    } finally {
      if (spec) await rm(specFile, { force: true }).catch(() => {})
    }
  })
}

async function probeModels(body) {
  await mkdir(DATA_ROOT, { recursive: true })
  const spec = {}
  if (body && body.model) {
    spec.model = normalizeModelId(body.model)
    spec.kind = String(body.kind || 'text')
  } else {
    if (body?.visionModel) spec.visionModel = normalizeModelId(body.visionModel)
    if (body?.plotModel) spec.plotModel = normalizeModelId(body.plotModel)
    if (body?.copyModel) spec.copyModel = normalizeModelId(body.copyModel)
  }
  if (body && body.timeout) spec.timeout = Number(body.timeout)
  const specFile = join(DATA_ROOT, `.model-probe-req-${Date.now()}-${Math.random().toString(36).slice(2, 8)}.json`)
  try {
    await writeFile(specFile, JSON.stringify(spec), 'utf8')
    const result = await runPython([MODEL_PROBE_SCRIPT, 'probe', '--json', specFile], { timeoutMs: 60000, env: reviewEnv() })
    const lines = String(result.out || '').split(/\r?\n/).filter((line) => line.trim().startsWith('{'))
    for (let index = lines.length - 1; index >= 0; index -= 1) {
      try { return JSON.parse(lines[index]) } catch { /* 继续往上找 */ }
    }
    return { ok: false, error: result.timeout ? '模型探活超时' : '模型探活没有返回 JSON', stderr: String(result.err || '').slice(-800) }
  } finally {
    await rm(specFile, { force: true }).catch(() => {})
  }
}

function runPython(args, { timeoutMs = 60000, env = pipelineEnv(), input } = {}) {
  return new Promise((resolvePromise) => {
    const child = spawn(PYTHON, args, { stdio: [input === undefined ? 'ignore' : 'pipe', 'pipe', 'pipe'], env, windowsHide: true })
    if (child.stdin) {
      child.stdin.on('error', () => {}) // A child that exits early reports its error via stderr/close.
      child.stdin.end(JSON.stringify(input), 'utf8')
    }
    let out = ''
    let err = ''
    let settled = false
    const finish = (value) => {
      if (settled) return
      settled = true
      clearTimeout(timer)
      resolvePromise(value)
    }
    const timer = setTimeout(() => {
      try {
        child.kill()
      } catch {
        /* already gone */
      }
      finish({ ok: false, out, err: `${err}\n超时`, timeout: true })
    }, timeoutMs)
    child.stdout.on('data', (chunk) => (out += chunk.toString('utf8')))
    child.stderr.on('data', (chunk) => {
      err += chunk.toString('utf8')
      if (err.length > 8000) err = err.slice(-8000)
    })
    child.on('error', (error) => finish({ ok: false, out, err: String(error?.message ?? error) }))
    child.on('close', (code) => finish({ ok: code === 0, out, err, code }))
  })
}

// ── route handlers ─────────────────────────────────────────────────────────

async function serveApp(req, res) {
  const url = new URL(req.url ?? '/', 'http://localhost')
  let relative = url.pathname.slice((PREFIX + '/app').length)
  if (relative === '' || relative === '/') relative = '/index.html'
  const file = containedPath(DIST, decodeURIComponent(relative))
  if (!file) return sendText(res, 400, 'bad path')
  try {
    const info = await stat(file)
    if (!info.isFile()) throw new Error('not a file')
    res.statusCode = 200
    res.setHeader('content-type', MIME[extname(file).toLowerCase()] ?? 'application/octet-stream')
    res.setHeader('cache-control', 'no-store')
    createReadStream(file).pipe(res)
  } catch {
    sendText(res, 404, 'not found')
  }
}

async function collectVideoFiles(dir, recursive) {
  const files = []
  const entries = await readdir(dir, { withFileTypes: true })
  for (const entry of entries) {
    if (entry.isFile() && VIDEO_EXT.has(extname(entry.name).toLowerCase())) files.push(join(dir, entry.name))
  }
  // recursive means exactly one extra level, which is what the UI advertises.
  if (recursive) {
    for (const entry of entries) {
      if (!entry.isDirectory()) continue
      const child = join(dir, entry.name)
      const inner = await readdir(child, { withFileTypes: true }).catch(() => [])
      for (const item of inner) {
        if (item.isFile() && VIDEO_EXT.has(extname(item.name).toLowerCase())) files.push(join(child, item.name))
      }
    }
  }
  return files
}

async function pickExistingDir(candidates) {
  for (const candidate of candidates) {
    if (!candidate) continue
    const info = await stat(candidate).catch(() => null)
    if (info?.isDirectory()) return candidate
  }
  return ''
}

// A task may be completed by the background importer while its picker is open.
function folderKey(value) {
  const raw = String(value || '').trim()
  if (!raw) return ''
  const dir = resolve(raw)
  return process.platform === 'win32' ? dir.toLowerCase() : dir
}

// Only suppress a numbered download copy if the unsuffixed file is byte-identical.
async function sameDownload(first, second) {
  const [a,b] = await Promise.all([stat(first), stat(second)])
  if (!a.isFile() || !b.isFile() || !a.size || a.size !== b.size) return false
  const digest = async file => {
    const sha = createHash('sha256')
    for await (const data of createReadStream(file)) sha.update(data)
    return sha.digest('hex')
  }
  return (await digest(first)) === (await digest(second))
}

function originalDownload(file) {
  return join(dirname(file), basename(file).replace(/\s*[(（]\d+[)）](?=\.[^.]+$)/, ''))
}

async function taskVideoPaths(files) {
  const byPath = new Map(files.map(file => [folderKey(file),file]))
  const kept = []
  for (const file of byPath.values()) {
    const original = byPath.get(folderKey(originalDownload(file)))
    if (original && original !== file && await sameDownload(original,file).catch(() => false)) continue
    kept.push(file)
  }
  return kept.sort((a,b) => basename(a).localeCompare(basename(b),'zh-CN',{numeric:true}))
}

async function taskCover(dir, previous) {
  if (previous && folderKey(dirname(previous)) === folderKey(dir)) {
    const base = originalDownload(previous)
    if (base !== previous && existsSync(base) &&
        (!existsSync(previous) || await sameDownload(base,previous).catch(() => false))) return base
    if (existsSync(previous)) return previous
  }
  for (const name of ['封面.jpg','封面.jpeg','封面.png','封面.webp']) {
    const file = join(dir,name)
    if (existsSync(file)) return file
  }
  return ''
}

async function _copyImageToCover(dir, sourcePath) {
  try {
    const rawExt = (extname(sourcePath) || '.jpg').toLowerCase()
    const ext = ['.jpg', '.jpeg', '.png', '.webp'].includes(rawExt) ? rawExt : '.jpg'
    const target = join(dir, `封面${ext}`)
    if (folderKey(sourcePath) !== folderKey(target)) {
      await mkdir(dir, { recursive: true })
      await writeFile(target, await readFile(sourcePath))
    }
    return existsSync(target) ? target : ''
  } catch {
    return ''
  }
}

async function downloadTaskCoverTo(dir, coverUrl) {
  const url = String(coverUrl || '').trim()
  if (!/^https?:\/\//i.test(url) || typeof fetch !== 'function') return ''
  try {
    const resp = await fetch(url, {
      redirect: 'follow',
      headers: {
        'user-agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36',
        accept: 'image/*,*/*;q=0.8'
      }
    })
    if (!resp.ok) return ''
    const ct = String(resp.headers.get('content-type') || '')
    if (ct && !/^image\//i.test(ct)) return ''
    const buf = Buffer.from(await resp.arrayBuffer())
    if (buf.length < 500 || buf.length > 20 * 1024 * 1024) return ''
    const isJpg = buf.length > 2 && buf[0] === 0xFF && buf[1] === 0xD8
    const isPng = buf.length > 4 && buf[0] === 0x89 && buf[1] === 0x50 && buf[2] === 0x4E && buf[3] === 0x47
    const isWebp = buf.length > 12 &&
      buf.subarray(0, 4).toString('ascii') === 'RIFF' && buf.subarray(8, 12).toString('ascii') === 'WEBP'
    if (!isJpg && !isPng && !isWebp) return ''
    const ext = isPng ? '.png' : (isWebp ? '.webp' : '.jpg')
    await mkdir(dir, { recursive: true })
    const target = join(dir, `封面${ext}`)
    await writeFile(target, buf)
    return target
  } catch {
    return ''
  }
}

async function ensureTaskCover(dir, task, previous = '') {
  if (!dir) return ''
  const current = await taskCover(dir, previous)
  if (current) return current
  // 1) 文件夹里已有与剧名/任务名匹配的图片（如「剧名.png」），复制成 封面.*
  try {
    const images = await listImages(dir)
    const hints = [
      taskDramaName(task || {}),
      String(task?.title || '').trim().replace(/[《》【】]/g, '')
    ].filter((x) => x && x.length >= 2)
    const matched = images.find((row) => {
      const stem = String(row?.name || '').replace(/\.[^.]+$/, '')
      return hints.some((hint) => stem.includes(hint) || hint.includes(stem))
    })
    if (matched?.path) {
      const copied = await _copyImageToCover(dir, matched.path)
      if (copied) return copied
    }
  } catch {
    // ignore local image scan errors
  }
  // 2) 文件夹没有封面时，直接从任务记录里的封面（星图任务封面 URL 或本地图片路径）获取
  const refs = [String(task?.cover || '').trim(), String(previous || '').trim()].filter(Boolean)
  for (const ref of refs) {
    if (/^https?:\/\//i.test(ref)) {
      const downloaded = await downloadTaskCoverTo(dir, ref)
      if (downloaded) return downloaded
      continue
    }
    if (existsSync(ref) && folderKey(dirname(ref)) !== folderKey(dir)) {
      const copied = await _copyImageToCover(dir, ref)
      if (copied) return copied
    }
  }
  return ''
}

async function scanMaterials(body) {
  const dir = String(body.dir ?? '').trim().replace(/^"(.+)"$/, '$1').trim()
  if (!dir) throw new Error('缺少素材目录')
  if (body.taskId && resolve(dir).toLowerCase() === resolve(SOURCE_DIR).toLowerCase()) {
    throw new Error('请选择原片目录里这部剧的子文件夹，避免把不同剧集混在一起')
  }
  const recursive = Boolean(body.recursive)
  const requested = Number(body.limit)
  const limit = Math.max(1, Math.min(200, Number.isFinite(requested) && requested > 0 ? Math.floor(requested) : DEFAULT_MAX_MATERIALS))

  const info = await stat(dir).catch(() => null)
  let files = []
  if (info?.isDirectory()) files = await collectVideoFiles(dir, recursive)
  else if (info?.isFile()) files = [dir]
  else {
    // 目录不存在时，告诉用户具体路径，并附上一个确实存在的候选目录
    const fallback = await pickExistingDir([
      join(homedir(), 'Desktop', '短剧解说', '原片'),
      join(homedir(), 'Desktop', '短剧解说'),
      join(homedir(), 'Videos'),
      homedir(),
    ])
    const error = new Error(`素材目录不存在：${dir}${fallback ? `（可以改用：${fallback}）` : ''}`)
    error.code = 'MATERIAL_DIR_MISSING'
    error.fallbackDir = fallback || ''
    throw error
  }

  if (body.taskId) files = await taskVideoPaths(files)
  else files.sort((a, b) => basename(a).localeCompare(basename(b), 'zh-CN', { numeric: true }))
  const total = files.length
  const selected = files.slice(0, limit)

  const materials = []
  for (const file of selected) {
    const fileInfo = await stat(file).catch(() => null)
    if (!fileInfo?.isFile()) continue
    let probe
    try {
      probe = await runProbe(file)
    } catch {
      continue
    }
    materials.push({
      path: file,
      name: basename(file),
      size: fileInfo.size,
      duration: probe.duration,
      width: probe.width,
      height: probe.height,
      codec: probe.codec,
      hasAudio: probe.hasAudio,
      thumb: `${PREFIX}/thumb?path=${encodeURIComponent(file)}&t=0.5`
    })
  }

  return {
    dir,
    recursive,
    limit,
    total,
    truncated: total > limit,
    materials,
    totalDuration: materials.reduce((sum, item) => sum + (Number(item.duration) || 0), 0)
  }
}

async function serveThumb(req, res, url) {
  const target = absoluteExistingPath(queryValue(url, 'path'))
  if (!target) return sendJson(res, 404, { error: '缺少或非法的素材路径' })
  const info = await stat(target).catch(() => null)
  if (!info?.isFile()) return sendJson(res, 404, { error: '素材不存在' })

  const requestedTime = Number(queryValue(url, 't'))
  const time = Number.isFinite(requestedTime) && requestedTime >= 0 ? Math.min(requestedTime, 3600) : 0.5
  const cacheName = `${sha1(`${target}\u0000${info.mtimeMs}\u0000${info.size}\u0000${time}`)}.jpg`
  const cached = join(THUMB_DIR, cacheName)

  await mkdir(THUMB_DIR, { recursive: true }).catch(() => {})
  let cachedInfo = existsSync(cached) ? await stat(cached).catch(() => null) : null
  if (!cachedInfo || !cachedInfo.isFile() || cachedInfo.size < 100) {
    try {
      await runFfmpeg(['-y', '-ss', String(time), '-i', target, '-frames:v', '1', '-vf', 'scale=320:-2', '-q:v', '5', cached], { timeoutMs: 30000 })
    } catch {
      /* handled below: a failed frame is a 404, never a 500 */
    }
    cachedInfo = await stat(cached).catch(() => null)
  }
  if (!cachedInfo || !cachedInfo.isFile() || cachedInfo.size < 100) {
    return sendJson(res, 404, { error: '缩略图生成失败' })
  }

  res.statusCode = 200
  res.setHeader('content-type', 'image/jpeg')
  res.setHeader('cache-control', 'public, max-age=3600')
  res.setHeader('content-length', String(cachedInfo.size))
  createReadStream(cached).pipe(res)
}

async function serveMedia(req, res, url) {
  const target = absoluteExistingPath(queryValue(url, 'path'))
  if (!target) return sendJson(res, 403, { error: '缺少或非法的媒体路径' })
  const type = MEDIA_MIME[extname(target).toLowerCase()]
  if (!type) return sendJson(res, 403, { error: '不支持的媒体类型' })
  const info = await stat(target).catch(() => null)
  if (!info?.isFile()) return sendJson(res, 404, { error: '媒体文件不存在' })
  pipeFile(req, res, target, info, type)
}

function runPowerShell(script, timeoutMs) {
  return new Promise((resolvePromise) => {
    const child = spawn('powershell.exe', ['-NoProfile', '-STA', '-Command', script], {
      stdio: ['ignore', 'pipe', 'pipe'],
      windowsHide: true
    })
    let out = ''
    let err = ''
    let settled = false
    const finish = (value) => {
      if (settled) return
      settled = true
      clearTimeout(timer)
      resolvePromise(value)
    }
    const timer = setTimeout(() => {
      try {
        child.kill()
      } catch {
        /* already gone */
      }
      finish({ ok: false, out: '', err: 'timeout' })
    }, timeoutMs)
    child.stdout.on('data', (chunk) => (out += chunk.toString('utf8')))
    child.stderr.on('data', (chunk) => (err += chunk.toString('utf8')))
    child.on('error', (error) => finish({ ok: false, out: '', err: String(error?.message ?? error) }))
    child.on('close', (code) => finish({ ok: code === 0, out, err }))
  })
}

function pickerLines(out) {
  return String(out ?? '')
    .replace(/\uFEFF/g, '')
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean)
}

async function chooseFolder(body) {
  // Start at 原片 unless the caller has a better idea; the dialog is the entry
  // point for "which drama do I commentate today", so it must never open on
  // the last folder the user happened to visit.
  const start = resolvePickerStart({
    initial: body?.initial,
    defaultDir: body?.defaultDir,
    fallback: SOURCE_DIR
  })
  const description = String(body?.description ?? '').trim().slice(0, 80) || '选择文件夹'
  const script = [
    'Add-Type -AssemblyName System.Windows.Forms;',
    '$d=New-Object System.Windows.Forms.FolderBrowserDialog;',
    "$d.Description='" + psQuote(description) + "';",
    '$d.ShowNewFolderButton=$true;',
    start ? `$d.SelectedPath='${psQuote(start)}';` : '',
    "if($d.ShowDialog() -eq 'OK'){[Console]::OutputEncoding=[Text.Encoding]::UTF8; Write-Output $d.SelectedPath}"
  ]
    .filter(Boolean)
    .join(' ')
  const result = await runPowerShell(script, 300000)
  const lines = pickerLines(result.out)
  return {
    path: result.ok && lines.length ? lines[lines.length - 1] : '',
    start
  }
}

const FILE_FILTER = '视频文件|*.mp4;*.mov;*.mkv;*.avi;*.wmv;*.flv;*.webm;*.m4v;*.ts;*.mts|所有文件|*.*'

async function chooseFiles(body, multiple) {
  const start = resolvePickerStart({
    initial: body?.initial,
    defaultDir: body?.defaultDir,
    fallback: body?.fallback === null ? '' : SOURCE_DIR,
    asFile: true
  })
  const title = String(body?.title ?? '').trim().slice(0, 80) || (multiple ? '选择素材视频' : '选择文件')
  const script = [
    'Add-Type -AssemblyName System.Windows.Forms;',
    '$d=New-Object System.Windows.Forms.OpenFileDialog;',
    `$d.Multiselect=${multiple ? '$true' : '$false'};`,
    `$d.Filter='${FILE_FILTER}';`,
    "$d.Title='" + psQuote(title) + "';",
    start ? `$d.InitialDirectory='${psQuote(start)}';` : '',
    "if($d.ShowDialog() -eq 'OK'){[Console]::OutputEncoding=[Text.Encoding]::UTF8; $d.FileNames | ForEach-Object { Write-Output $_ }}"
  ]
    .filter(Boolean)
    .join(' ')
  const result = await runPowerShell(script, multiple ? 600000 : 300000)
  const lines = pickerLines(result.out)
  if (multiple) return { paths: result.ok ? lines : [], start }
  return { path: result.ok && lines.length ? lines[0] : '', start }
}

async function ttsPreview(body) {
  const text = String(body?.text ?? '').trim() || DEFAULT_TTS_TEXT
  const voice = String(body?.voice ?? '').trim() || 'zh-CN-XiaoxiaoNeural'
  const rate = normalizePercent(body?.rate, '+0%')
  const pitch = normalizeHz(body?.pitch, '+0Hz')
  const volume = normalizePercent(body?.volume, '+0%')

  const hash = sha1([text, voice, rate, pitch, volume].join('\u0000'))
  const file = join(PREVIEW_DIR, `tts-${hash}.mp3`)
  await mkdir(PREVIEW_DIR, { recursive: true })

  const existing = existsSync(file) ? await stat(file).catch(() => null) : null
  if (!existing || !existing.isFile() || existing.size < 512) {
    const result = await runPython(['-c', TTS_SCRIPT, text, voice, rate, pitch, volume, file], { timeoutMs: 60000 })
    const fresh = await stat(file).catch(() => null)
    if (!result.ok || !fresh || fresh.size < 512) {
      throw new Error((result.err || 'edge-tts 合成失败').trim().slice(-600))
    }
  }

  return {
    url: `${PREFIX}/media?path=${encodeURIComponent(file)}`,
    voice,
    rate,
    pitch,
    volume,
    text
  }
}

async function bgmLibrary() {
  const dirs = [join(PKG, 'assets', 'bgm'), join(DATA_ROOT, 'bgm')]
  const items = []
  for (const dir of dirs) {
    if (!existsSync(dir)) continue
    let entries = []
    try {
      entries = await readdir(dir, { withFileTypes: true })
    } catch {
      continue
    }
    for (const entry of entries) {
      if (!entry.isFile()) continue
      const ext = extname(entry.name).toLowerCase()
      if (!['.mp3', '.m4a', '.wav', '.aac', '.flac', '.ogg', '.opus'].includes(ext)) continue
      const full = join(dir, entry.name)
      const info = await stat(full).catch(() => null)
      if (!info?.isFile()) continue
      items.push({
        name: basename(entry.name, ext),
        file: entry.name,
        path: full,
        size: info.size,
        source: dir.startsWith(join(PKG, 'assets')) ? 'builtin' : 'user',
        url: `${PREFIX}/media?path=${encodeURIComponent(full)}`
      })
    }
  }
  items.sort((a, b) => a.file.localeCompare(b.file, 'zh-Hans-CN'))
  return { dirs, count: items.length, items }
}

async function bgmPreview(body) {
  const preset = String(body?.preset ?? 'tension').trim().toLowerCase() || 'tension'
  const spec = BGM_PRESETS[preset]
  if (!spec) throw new Error(`未知的 BGM 预设: ${preset}`)

  const requestedSeconds = Number(body?.seconds)
  const seconds = Math.max(2, Math.min(30, Number.isFinite(requestedSeconds) && requestedSeconds > 0 ? requestedSeconds : 8))
  const requestedGain = Number(body?.volume)
  const filter = Number.isFinite(requestedGain)
    ? `${spec.filter},volume=${Math.max(0, Math.min(2, requestedGain)).toFixed(2)}`
    : spec.filter
  const input = spec.input.replace(/duration=\d+(\.\d+)?/, `duration=${seconds}`)

  const hash = sha1([preset, input, filter, seconds].join('\u0000'))
  const file = join(PREVIEW_DIR, `bgm-${hash}.m4a`)
  await mkdir(PREVIEW_DIR, { recursive: true })

  const existing = existsSync(file) ? await stat(file).catch(() => null) : null
  if (!existing || !existing.isFile() || existing.size < 512) {
    try {
      await runFfmpeg(
        ['-y', '-f', 'lavfi', '-i', input, '-t', String(seconds), '-af', filter, '-c:a', 'aac', '-b:a', '128k', '-movflags', '+faststart', file],
        { timeoutMs: 30000 }
      )
    } catch (error) {
      return { error: String(error?.message ?? error) }
    }
    const fresh = await stat(file).catch(() => null)
    if (!fresh || !fresh.isFile() || fresh.size < 512) return { error: 'BGM 合成失败' }
  }

  return { url: `${PREFIX}/media?path=${encodeURIComponent(file)}`, preset, seconds }
}

// ── job runner ─────────────────────────────────────────────────────────────

function startJob(project, mode, extraEnv = {}) {
  const id = project.id
  const state = {
    phase: 'starting',
    progress: 0,
    stage: null,
    message: '启动管线',
    log: [],
    startedAt: new Date().toISOString(),
    endedAt: null,
    error: null,
    artifacts: project.artifacts ?? []
  }
  const record = { proc: null, state, closeWaiters: [] }
  jobs.set(id, record)

  const env = {
    ...pipelineEnv(),
    ...extraEnv,
    DSH_AI_VIDEO_MODE: mode
  }

  const child = spawn(PYTHON, [join(PKG, 'pipeline', 'runner.py'), '--project', projectDir(id)], {
    cwd: join(PKG, 'pipeline'),
    env,
    stdio: ['ignore', 'pipe', 'pipe'],
    windowsHide: true
  })
  record.proc = child

  const onLine = (line) => {
    const text = line.trim()
    if (!text) return
    state.log.push(text)
    if (state.log.length > 400) state.log.splice(0, state.log.length - 400)
    try {
      const event = JSON.parse(text)
      if (event.phase) state.phase = event.phase
      if (event.stage) state.stage = event.stage
      if (Number.isFinite(event.progress)) state.progress = Math.max(0, Math.min(100, event.progress))
      if (event.message) state.message = event.message
      if (Array.isArray(event.artifacts)) state.artifacts = event.artifacts
    } catch {
      state.message = text.slice(0, 200)
    }
  }
  let buffer = ''
  child.stdout.on('data', (chunk) => {
    buffer += chunk.toString('utf8')
    let index
    while ((index = buffer.indexOf('\n')) >= 0) {
      onLine(buffer.slice(0, index))
      buffer = buffer.slice(index + 1)
    }
  })
  let stderr = ''
  child.stderr.on('data', (chunk) => {
    stderr += chunk.toString('utf8')
    if (stderr.length > 8000) stderr = stderr.slice(-8000)
  })
  child.on('close', (code) => {
    state.endedAt = new Date().toISOString()
    state.proc = null
    // `record.proc` must be cleared too; otherwise any later /run for the same
    // project is refused with 409 forever (the ChildProcess object stays truthy).
    record.proc = null
    if (code === 0) {
      // The pipeline itself emits the terminal `plan` phase for plan / script_only
      // runs. Do not overwrite it with `done`, otherwise the UI cannot tell
      // "only a script was produced" from "a finished video exists".
      if (!['plan', 'review'].includes(state.phase)) {
        state.phase = 'done'
        state.progress = 100
        state.message = '完成'
      }
    } else {
      state.phase = 'failed'
      state.error = (stderr.trim() || `pipeline exited ${code}`).slice(-2000)
      state.message = '管线失败'
    }
    state.stage = state.phase
    state.log.push(JSON.stringify({ phase: state.phase, progress: state.progress, message: state.message }))
    if (jobs.get(id) === record) {
      updateProject(id, (latest) => {
        latest.lastPhase = state.phase
        latest.artifacts = state.artifacts
      }).catch((error) => ctxLogger.warn?.('保存任务状态失败', error.message))
    }
    const waiters = record.closeWaiters.splice(0, record.closeWaiters.length)
    for (const waiter of waiters) {
      try {
        waiter()
      } catch {
        /* a broken waiter must not break the job record */
      }
    }
  })
  return { jobId: id, state }
}

function waitJobClose(id) {
  return new Promise((resolveDone) => {
    const record = jobs.get(id)
    if (!record || !record.proc) return resolveDone()
    record.closeWaiters.push(resolveDone)
  })
}

// Serial queue: the next project's pipeline only starts after the previous
// child process emitted 'close'.
async function runBatchQueue(batchId, mode) {
  const queue = batchQueues.get(batchId)
  if (!queue) return
  for (const id of [...queue.ids]) {
    const project = await loadProject(id).catch(() => null)
    if (!project) {
      queue.index += 1
      continue
    }
    queue.running = id
    try {
      startJob(project, mode)
    } catch (error) {
      queue.error = String(error?.message ?? error)
    }
    queue.index += 1
    await waitJobClose(id)
    queue.running = null
  }
  queue.finished = true
  queue.finishedAt = new Date().toISOString()
}

async function createBatch(body) {
  const baseName = String(body.name ?? '未命名项目').slice(0, 60) || '未命名项目'
  const requested = Number(body.count)
  const count = Math.max(1, Math.min(10, Number.isFinite(requested) ? Math.floor(requested) : 1))
  const config = body.config && typeof body.config === 'object' ? body.config : {}
  const materials = Array.isArray(body.materials) ? body.materials : []
  const mode = body.mode === 'plan' ? 'plan' : 'full'
  const stamp = Date.now().toString(36)

  const batchId = `batch-${stamp}-${randomUUID().slice(0, 8)}`
  const projects = []
  for (let index = 1; index <= count; index += 1) {
    const name = `${baseName}（${index}）`
    const id = newProjectId(name)
    const now = new Date().toISOString()
    const project = {
      id,
      name,
      createdAt: now,
      updatedAt: now,
      lastPhase: 'created',
      batchId,
      config: JSON.parse(JSON.stringify(config)),
      materials: JSON.parse(JSON.stringify(materials)),
      artifacts: []
    }
    await saveProject(id, project)
    projects.push({ id, name })
  }

  batchQueues.set(batchId, {
    ids: projects.map((item) => item.id),
    index: 0,
    running: null,
    finished: false,
    error: null,
    mode,
    createdAt: new Date().toISOString()
  })
  void runBatchQueue(batchId, mode).catch((error) => {
    const queue = batchQueues.get(batchId)
    if (queue) {
      queue.error = String(error?.message ?? error)
      queue.finished = true
    }
  })

  return { projects, jobIds: projects.map((item) => item.id), batchId }
}

// ── 星图任务：下载（调本机百度网盘）/ 导入原片 / 自动开解说 ──────────────────

function openWithShell(target) {
  return new Promise((resolvePromise, reject) => {
    const child = spawn('cmd.exe', ['/c', 'start', '', target], { windowsHide: true, detached: true })
    child.on('error', reject)
    child.on('close', (code) => (code === 0 ? resolvePromise(true) : reject(new Error(`start exited ${code}`))))
  })
}

async function downloadTask(task, targetDir = SOURCE_DIR) {
  if (!task.shareUrl) throw new Error('任务没有网盘链接')
  if (!existsSync(BAIDU_EXE)) throw new Error(`找不到百度网盘客户端：${BAIDU_EXE}`)
  const saveDir = String(targetDir || SOURCE_DIR).trim() || SOURCE_DIR
  const url = task.shareUrl
  // 1) 先把链接复制到剪贴板（客户端「新建链接任务」可直接 Ctrl+V）
  const clip = spawn('cmd.exe', ['/c', `echo ${url.replace(/[&|<>^]/g, ' ')}| clip`], { windowsHide: true })
  await new Promise((resolvePromise) => clip.on('close', resolvePromise))
  // 2) 唤起客户端：已在跑时它通常不带参数，所以再开一次尝试
  spawn(BAIDU_EXE, [url], { windowsHide: false, detached: true }).unref()
  // 3) 兜底：浏览器打开分享页，点「下载」会拉起客户端保存框（最稳的路径）
  spawn('cmd.exe', ['/c', 'start', '', url], { windowsHide: true, detached: true }).unref()
  return {
    launched: true,
    client: BAIDU_EXE,
    url,
    targetDir: saveDir,
    hint: `浏览器已打开分享页：点「下载」→ 客户端弹出保存框，保存到「${saveDir}」即可；链接也已复制到剪贴板`
  }
}

async function importTask(task, quietMs = 0, usedCovers = [], windowEnd = 0) {
  const organized = await organizeTaskFiles(task, quietMs, usedCovers, windowEnd)
  if (!organized.videos.length) {
    throw new Error(`原片目录还没有下载完成的视频：${SOURCE_DIR}`)
  }
  const materials = []
  const paths = await taskVideoPaths(organized.videos)
  for (const path of paths.slice(0, 40)) {
    const info = await runProbe(path).catch(() => null)
    const file = await stat(path).catch(() => null)
    if (!file?.isFile() || !info?.width || !info?.height || !(info.duration > 0)) continue
    materials.push({ path, name: basename(path), size: file.size, ...info })
  }
  if (!materials.length) throw new Error('还没有可完整读取的原片')
  organized.cover = await ensureTaskCover(organized.folder, task, organized.cover)
  const now = new Date().toISOString()
  const id = newProjectId(task.title || '星图任务')
  const meta = buildTaskProjectMeta(task)
  const projectConfig = { ...taskProjectConfig(), coverPoster: organized.cover || '' }
  if (task.taskId) projectConfig.taskId = String(task.taskId)
  if (meta.internalDramaTitle) projectConfig.internalDramaTitle = meta.internalDramaTitle
  if (meta.taskTitle) projectConfig.taskTitle = meta.taskTitle
  if (Object.keys(meta.starmapConfig).length) projectConfig.starmapConfig = { ...meta.starmapConfig }
  const taskRequirements = normalizeTaskRequirements(task.requirements)
  if (taskRequirements) projectConfig.taskRequirements = taskRequirements
  const project = {
    id,
    name: meta.name,
    createdAt: now,
    updatedAt: now,
    lastPhase: 'created',
    config: projectConfig,
    materials,
    artifacts: []
  }
  await saveProject(id, project)
  task.projectId = id
  task.status = 'running'
  task.importedAt = now
  task.folder = organized.folder
  task.cover = organized.cover || ''
  // patched: 导入后不自动出脚本，等用户在工作台手动开
  return {
    projectId: id,
    materials: materials.length,
    folder: organized.folder,
    cover: organized.cover || ''
  }
}

function windowEndFor(tasks, task) {
  const sorted = [...tasks].sort((a, b) => Date.parse(a.createdAt || 0) - Date.parse(b.createdAt || 0))
  const index = sorted.findIndex((item) => item.id === task.id)
  const next = index >= 0 ? sorted[index + 1] : null
  return next ? Date.parse(next.createdAt || 0) : 0
}

async function autoImportTasks() {
  const tasks = await loadTasks(TASKS_FILE)
  let touched = false
  for (const task of tasks) {
    if (task.status !== 'downloading') continue
    try {
      const used = tasks.map((item) => item.cover).filter(Boolean)
      const result = await importTask(task, 15000, used, windowEndFor(tasks, task))
      touched = true
      task.status = 'review'
      task.note = `已自动建项目：${result.projectId}（${result.materials} 个素材，封面${result.cover ? '已归档' : '未匹配'}）`
    } catch {
      // 还没下完就跳过，等下一轮
    }
  }
  if (touched) await saveTasks(TASKS_FILE, tasks)
  return touched
}

// The JSON task list is a single read/modify/write store. Background scans
// and manual requests share a queue so neither can overwrite a newer snapshot.
let taskQueue = Promise.resolve()
function withTaskStore(action) {
  const pending = taskQueue.then(action)
  taskQueue = pending.then(() => undefined, () => undefined)
  return pending
}
let autoImportPending = false
setInterval(() => {
  if (autoImportPending) return
  autoImportPending = true
  void withTaskStore(autoImportTasks).catch(error => ctxLogger.warn?.('自动导入失败', error))
    .finally(() => { autoImportPending = false })
}, 45000).unref()

// ── 创作者中心 · 可接短剧列表 / 接单（浏览器自动化，有头模式）────────────────────

const STARMAP_CREATOR_SCRIPT = join(PKG, 'douyin-publisher', 'starmap_creator.py')

async function resolveMainStarmapProfile() {
  const accounts = await publishManager.listAccounts()
  const acc = accounts.find((a) => a.platform === 'douyin' && a.role === 'main_starmap' && !a.sandbox)
    || accounts.find((a) => a.platform === 'douyin' && a.role === 'main_starmap')
  if (!acc) throw new Error('还没有抖音主号（星图）账号：请先在「多账号发布」页添加并扫码授权主号')
  if (acc.authStatus !== 'logged_in') {
    throw new Error('抖音主号登录态未授权或已过期：请先在「多账号发布」页点击「重新授权」')
  }
  const safeId = String(acc.id || '').replace(/[^a-zA-Z0-9_-]/g, '').slice(0, 48)
  if (!safeId) throw new Error('抖音主号标识无效，请重新选择账号')
  const profileDir = join(DATA_ROOT, 'publish', 'profiles', 'douyin', safeId)
  return { account: acc, profileDir }
}

async function syncTaskMetaToProject(task) {
  if (!task || !task.projectId) return
  try {
    const project = await loadProject(task.projectId)
    if (!project) return
    const config = project.config && typeof project.config === 'object' ? { ...project.config } : {}
    let changed = false
    const taskId = String(task.taskId || '').trim()
    if (taskId && config.taskId !== taskId) { config.taskId = taskId; changed = true }
    const title = String(task.title || '').trim().slice(0, 120)
    if (title && config.taskTitle !== title) { config.taskTitle = title; changed = true }
    const drama = taskDramaName(task)
    if (drama) {
      const currentInternal = String(config.internalDramaTitle || '').trim()
      if (!currentInternal || currentInternal === title || (project.name === title && currentInternal === project.name)) {
        if (currentInternal !== drama) { config.internalDramaTitle = drama; changed = true }
      }
      const smBefore = config.starmapConfig && typeof config.starmapConfig === 'object' ? config.starmapConfig : {}
      const currentSmDrama = String(smBefore.dramaTitle || '').trim()
      if (!currentSmDrama || currentSmDrama === title || (project.name === title && currentSmDrama === project.name)) {
        if (currentSmDrama !== drama || !smBefore.dramaTitle) {
          config.starmapConfig = { ...smBefore, dramaTitle: drama }
          changed = true
        }
      }
      if (!project.name || project.name === title) {
        project.name = drama.slice(0, 60)
        changed = true
      }
    }
    const req = normalizeTaskRequirements(task.requirements)
    if (req) {
      const existingReq = normalizeTaskRequirements(config.taskRequirements)
      if (JSON.stringify(existingReq) !== JSON.stringify(req)) {
        config.taskRequirements = req
        changed = true
      }
    }
    const coverRef = String(task.cover || '').trim()
    if (coverRef && !/^https?:\/\//i.test(coverRef) && existsSync(coverRef)) {
      const currentPoster = String(config.coverPoster || '').trim()
      if (!currentPoster || !existsSync(currentPoster)) {
        if (currentPoster !== coverRef) {
          config.coverPoster = coverRef
          changed = true
        }
      }
    }
    if (title) {
      const existingSm = config.starmapConfig && typeof config.starmapConfig === 'object' ? config.starmapConfig : {}
      const nextTaskName = String(title).slice(0, 80)
      if (existingSm.taskName !== nextTaskName) {
        config.starmapConfig = { ...existingSm, taskName: nextTaskName }
        changed = true
      }
    }
    if (changed) {
      project.config = config
      project.updatedAt = new Date().toISOString()
      await saveProject(task.projectId, project)
    }
    if (req) await applyTaskRequirementsToPublishFiles(task.projectId, req)
  } catch {
    // 项目同步失败不影响任务操作
  }
}

async function applyTaskRequirementsToPublishFiles(pid, requirements) {
  const req = normalizeTaskRequirements(requirements)
  if (!pid || !req) return
  const files = [
    { file: join(projectDir(pid), 'output', 'publish.json'), meta: false },
    { file: join(projectDir(pid), 'output', 'editions', 'starmap', 'publish.json'), meta: true }
  ]
  for (const item of files) {
    try {
      if (!existsSync(item.file)) continue
      const current = JSON.parse(await readFile(item.file, 'utf8'))
      const next = applyTaskRequirementsToPublishCopy(current, req)
      if (JSON.stringify(next) === JSON.stringify(current)) continue
      await writeFile(item.file, JSON.stringify(next, null, item.meta ? 2 : 1), 'utf8')
      if (item.meta) {
        const metaPath = join(projectDir(pid), 'output', 'editions', 'starmap', 'meta.json')
        if (existsSync(metaPath)) {
          try {
            const meta = JSON.parse(await readFile(metaPath, 'utf8'))
            if (meta.publishTitle !== next.title) {
              meta.publishTitle = next.title || ''
              await writeFile(metaPath, JSON.stringify(meta, null, 2), 'utf8')
            }
          } catch { /* ignore meta update */ }
        }
      }
    } catch {
      // ignore single publish copy update errors
    }
  }
}

function projectSourceFolder(project) {
  const cfg = project?.config && typeof project.config === 'object' ? project.config : {}
  const direct = String(cfg.sourceDir || '').trim()
  if (direct) return direct
  const first = Array.isArray(project?.materials) && project.materials[0] ? project.materials[0].path : ''
  return first ? dirname(String(first)) : ''
}

function matchStarmapTaskForProject(project, tasks) {
  const pid = String(project?.id || '')
  const cfg = project?.config && typeof project.config === 'object' ? project.config : {}
  if (cfg.taskId) {
    const byId = tasks.find((t) => t && String(t.taskId) === String(cfg.taskId))
    if (byId) return byId
  }
  const direct = tasks.find((t) => t && t.projectId && String(t.projectId) === pid)
  if (direct) return direct
  const folder = projectSourceFolder(project)
  if (folder) {
    const byFolder = tasks.find((t) => t && t.folder && folderKey(t.folder) === folderKey(folder))
    if (byFolder) return byFolder
  }
  const names = [project?.name, cfg.internalDramaTitle, cfg.starmapConfig?.dramaTitle]
    .map((x) => String(x || '').replace(/[《》【】（）()\s]/g, '').trim())
    .filter((x) => x.length >= 2)
  if (names.length) {
    for (const t of tasks) {
      if (!t) continue
      const td = taskDramaName(t).replace(/[《》【】（）()\s]/g, '')
      if (!td || td.length < 2) continue
      if (names.some((name) => name.includes(td) || td.includes(name))) return t
    }
  }
  return null
}

async function backfillProjectTaskMeta(project) {
  if (!project) return project
  try {
    const cfg = project.config && typeof project.config === 'object' ? project.config : {}
    const allTasks = await loadTasks(TASKS_FILE)
    const starmapTasks = allTasks.filter((t) => t && t.taskId)
    if (!starmapTasks.length) return project
    const matched = matchStarmapTaskForProject(project, starmapTasks)
    if (!matched) return project
    const nextCfg = { ...cfg }
    let changed = false
    if (matched.taskId && !nextCfg.taskId) { nextCfg.taskId = String(matched.taskId); changed = true }
    const drama = taskDramaName(matched) || String(nextCfg.internalDramaTitle || '').trim()
    if (drama) {
      if (!nextCfg.internalDramaTitle) { nextCfg.internalDramaTitle = drama; changed = true }
      const sm = nextCfg.starmapConfig && typeof nextCfg.starmapConfig === 'object' ? { ...nextCfg.starmapConfig } : {}
      let smChanged = false
      if (!sm.dramaTitle) { sm.dramaTitle = drama; smChanged = true }
      if (matched.title && !sm.taskName) { sm.taskName = String(matched.title).slice(0, 80); smChanged = true }
      if (smChanged) { nextCfg.starmapConfig = sm; changed = true }
    }
    const req = normalizeTaskRequirements(matched.requirements)
    if (req) {
      const existingReq = normalizeTaskRequirements(nextCfg.taskRequirements)
      if (JSON.stringify(existingReq) !== JSON.stringify(req)) {
        nextCfg.taskRequirements = req
        changed = true
      }
    }
    const coverRef = String(matched.cover || '').trim()
    if (coverRef && !/^https?:\/\//i.test(coverRef) && existsSync(coverRef)) {
      const currentPoster = String(nextCfg.coverPoster || '').trim()
      if (!currentPoster || !existsSync(currentPoster)) {
        nextCfg.coverPoster = coverRef
        changed = true
      }
    }
    if (changed) {
      project.config = nextCfg
      project.updatedAt = new Date().toISOString()
      await saveProject(project.id, project)
    }
    if (req) await applyTaskRequirementsToPublishFiles(project.id, req)
  } catch {
    // 任务信息回填失败不影响项目读取
  }
  return project
}

function runStarmapCreator(action, args = [], { timeoutMs = 180000 } = {}) {
  return new Promise((resolvePromise, rejectPromise) => {
    if (!existsSync(STARMAP_CREATOR_SCRIPT)) {
      return rejectPromise(new Error('找不到创作者中心任务脚本 starmap_creator.py'))
    }
    let settled = false
    let result = null
    let buf = ''
    let errTail = ''
    const settle = (error, value) => {
      if (settled) return
      settled = true
      clearTimeout(timer)
      if (error) rejectPromise(error)
      else resolvePromise(value)
    }
    const child = spawn(PYTHON, [STARMAP_CREATOR_SCRIPT, '--action', action, ...args, '--json-events'], {
      cwd: dirname(STARMAP_CREATOR_SCRIPT),
      env: { ...process.env, PYTHONIOENCODING: 'utf-8' },
      stdio: ['ignore', 'pipe', 'pipe'],
      windowsHide: false
    })
    const timer = setTimeout(() => {
      try { child.kill() } catch { /* ignore */ }
      settle(new Error('操作超时：创作者中心处理时间较长，请稍后重试'))
    }, timeoutMs)
    child.stdout.on('data', (chunk) => {
      buf += chunk.toString('utf8')
      const lines = buf.split(/\r?\n/)
      buf = lines.pop() || ''
      for (const line of lines) {
        if (line.startsWith('@@STARMAP_RESULT@@ ')) {
          try { result = JSON.parse(line.slice('@@STARMAP_RESULT@@ '.length)) } catch { /* ignore */ }
        }
      }
    })
    child.stderr.on('data', (chunk) => {
      errTail = (errTail + chunk.toString('utf8')).slice(-600)
    })
    child.on('error', (error) => {
      settle(new Error(`无法启动创作者中心任务脚本：${String(error?.message ?? error).slice(0, 160)}`))
    })
    child.on('close', (code) => {
      if (!result && buf.trim().startsWith('@@STARMAP_RESULT@@ ')) {
        try { result = JSON.parse(buf.trim().slice('@@STARMAP_RESULT@@ '.length)) } catch { /* ignore */ }
      }
      if (result) return settle(null, result)
      const tail = errTail ? `：${errTail.replace(/\s+/g, ' ').slice(0, 220)}` : ''
      settle(new Error(`创作者中心任务脚本异常退出（退出码 ${code}）${tail}`))
    })
  })
}

// ── 巨量星图 · 任务大厅 / 我的任务（后台静默无头运行，仅扫码登录弹可见窗口）────────

const STARMAP_MARKET_SCRIPT = join(PKG, 'douyin-publisher', 'starmap_market.py')

function runStarmapMarket(action, args = [], { timeoutMs = 160000 } = {}) {
  return new Promise((resolvePromise, rejectPromise) => {
    if (!existsSync(STARMAP_MARKET_SCRIPT)) {
      return rejectPromise(new Error('找不到巨量星图任务脚本 starmap_market.py'))
    }
    let settled = false
    let result = null
    let buf = ''
    let errTail = ''
    const settle = (error, value) => {
      if (settled) return
      settled = true
      clearTimeout(timer)
      if (error) rejectPromise(error)
      else resolvePromise(value)
    }
    const child = spawn(PYTHON, [STARMAP_MARKET_SCRIPT, '--action', action, ...args, '--json-events'], {
      cwd: dirname(STARMAP_MARKET_SCRIPT),
      env: { ...process.env, PYTHONIOENCODING: 'utf-8' },
      stdio: ['ignore', 'pipe', 'pipe'],
      windowsHide: action !== 'login'
    })
    const timer = setTimeout(() => {
      try { child.kill() } catch { /* ignore */ }
      settle(new Error('操作超时：巨量星图处理时间较长，请稍后重试'))
    }, timeoutMs)
    child.stdout.on('data', (chunk) => {
      buf += chunk.toString('utf8')
      const lines = buf.split(/\r?\n/)
      buf = lines.pop() || ''
      for (const line of lines) {
        if (line.startsWith('@@STARMAP_RESULT@@ ')) {
          try { result = JSON.parse(line.slice('@@STARMAP_RESULT@@ '.length)) } catch { /* ignore */ }
        }
      }
    })
    child.stderr.on('data', (chunk) => {
      errTail = (errTail + chunk.toString('utf8')).slice(-600)
    })
    child.on('error', (error) => {
      settle(new Error(`无法启动巨量星图任务脚本：${String(error?.message ?? error).slice(0, 160)}`))
    })
    child.on('close', (code) => {
      if (!result && buf.trim().startsWith('@@STARMAP_RESULT@@ ')) {
        try { result = JSON.parse(buf.trim().slice('@@STARMAP_RESULT@@ '.length)) } catch { /* ignore */ }
      }
      if (result) return settle(null, result)
      const tail = errTail ? `：${errTail.replace(/\s+/g, ' ').slice(0, 220)}` : ''
      settle(new Error(`巨量星图任务脚本异常退出（退出码 ${code}）${tail}`))
    })
  })
}

// ── dispatcher ─────────────────────────────────────────────────────────────

async function handleApi(req, res) {
  const endpoint = String(req.url || '').split('?')[0]
  if (endpoint === PREFIX + '/tasks' || endpoint.startsWith(PREFIX + '/tasks/')) {
    return withTaskStore(() => handleRequest(req, res))
  }
  return handleRequest(req, res)
}

async function handleRequest(req, res) {
  const url = new URL(req.url ?? '/', 'http://localhost')
  const path = url.pathname
  const method = req.method ?? 'GET'

  try {
    if (path === `${PREFIX}/health`) {
      return sendJson(res, 200, {
        ok: true,
        name,
        dataRoot: DATA_ROOT,
        python: PYTHON,
        ffmpeg: FFMPEG,
        gateway: getGatewayUrl() ? new URL(getGatewayUrl()).origin : "",
        version: PKG_VERSION
      })
    }

    if (path === `${PREFIX}/app` || path.startsWith(`${PREFIX}/app/`)) {
      return serveApp(req, res)
    }

    if (path === `${PREFIX}/state`) {
      return sendJson(res, 200, {
        dataRoot: DATA_ROOT,
        python: PYTHON,
        ffmpeg: FFMPEG,
        ffprobe: FFPROBE,
        gateway: getGatewayUrl() ? new URL(getGatewayUrl()).origin : "",
        ffmpegReady: existsSync(FFMPEG),
        pythonReady: existsSync(PYTHON) || PYTHON === 'python',
        sourceDir: SOURCE_DIR,
        outputDir: OUTPUT_DIR,
        version: PKG_VERSION,
        limits: { ...LIMITS }
      })
    }

    if (path === `${PREFIX}/templates`) {
      return sendJson(res, 200, { templates: TEMPLATES })
    }

    if (path === `${PREFIX}/models/config` && method === 'GET') {
      await mkdir(DATA_ROOT, { recursive: true })
      let cliProviders = []
      try {
        const probeData = await runModelProbe(['catalog'], 15000, { gatewayIds: [], gatewayError: '' })
        if (Array.isArray(probeData?.cliProviders)) cliProviders = probeData.cliProviders
      } catch { /* keep empty */ }
      return sendJson(res, 200, {
        ok: true,
        ...sanitizeConfigForClient(localConfig),
        cliProviders
      })
    }

    if (path === `${PREFIX}/models/config` && method === 'POST') {
      const body = await readBody(req).catch(() => ({}))
      try {
        const updated = saveConfigUpdate(body, undefined, process.env)
        applySavedConfig(updated)
        let cliProviders = []
        try {
          const probeData = await runModelProbe(['catalog'], 15000, { gatewayIds: [], gatewayError: '' })
          if (Array.isArray(probeData?.cliProviders)) cliProviders = probeData.cliProviders
        } catch { /* ignore */ }
        return sendJson(res, 200, {
          ok: true,
          ...sanitizeConfigForClient(localConfig),
          cliProviders
        })
      } catch (error) {
        return sendJson(res, 400, { ok: false, error: String(error?.message ?? error) })
      }
    }

    if (path === `${PREFIX}/models/fetch-remote` && method === 'POST') {
      const body = await readBody(req).catch(() => ({}))
      try {
        const gwInput = String(body.gateway || '').trim()
        const targetGw = gwInput ? validateEndpoint(gwInput, 'gateway') : getGatewayUrl()
        if (!targetGw) return sendJson(res, 400, { ok: false, error: '请先填写 API 接口地址（gateway）' })
        const rawKey = String(body.apiKey || '').trim()
        const useKey = rawKey || (!gwInput || targetGw === getGatewayUrl() ? localConfig.key : '')
        const response = await fetch(`${targetGw}/models`, {
          headers: useKey ? { authorization: `Bearer ${useKey}` } : {},
          signal: AbortSignal.timeout(8000),
          redirect: 'error'
        })
        if (!response.ok) {
          return sendJson(res, 200, { ok: false, models: [], error: `拉取模型列表失败 HTTP ${response.status}（也可直接手动输入模型 ID）` })
        }
        const data = await response.json()
        const ids = (data?.data ?? []).filter(item => typeof item?.id === 'string' && item.id && !/^cli:/i.test(item.id)).map(item => item.id)
        return sendJson(res, 200, { ok: true, models: ids })
      } catch (error) {
        return sendJson(res, 200, { ok: false, models: [], error: String(error?.message ?? error) })
      }
    }

    if (path === `${PREFIX}/models`) {
      await mkdir(DATA_ROOT, { recursive: true })
      // The gateway may be down in dev; the UI must keep rendering, so a failed
      // listing degrades to an empty array instead of a 500.
      let models = []
      let gatewayError = null
      const activeGateway = getGatewayUrl()
      try {
        if (!activeGateway) throw new Error('尚未配置全局 API 网关；可在「＋ 增加 / 管理模型」中接入 API 密钥或本机 CLI')
        const key = localConfig.key
        const response = await fetch(`${activeGateway}/models`, {
          headers: key ? { authorization: `Bearer ${key}` } : {},
          signal: AbortSignal.timeout(5000),
          redirect: 'error'
        })
        if (!response.ok) throw new Error('读取模型列表失败 HTTP ' + response.status)
        const data = await response.json()
        models = (data?.data ?? []).filter(item => typeof item?.id === 'string' && item.id && !/^cli:/i.test(item.id))
          .map(({ id }) => ({ id, name: id, tier: modelTier(id) }))
      } catch (error) {
        gatewayError = String(error?.message ?? error)
      }
      // 三槽位预设目录（DUAN-33）：由 Python 侧统一维护模型元数据与本机 CLI 检测
      const gatewayIds = models.map((item) => item?.id).filter(Boolean)
      let catalogPayload = null
      try {
        catalogPayload = await runModelProbe(['catalog'], 15000, { gatewayIds, gatewayError })
      } catch {
        catalogPayload = null
      }
      const hasCustom = (localConfig.customModels || []).some((m) =>
        m.source === 'api' || (localConfig.allowLocalCli && m.source !== 'api')
      )
      const payload = {
        models,
        tiers: MODEL_TIERS,
        catalog: catalogPayload?.catalog || { vision: [], plot: [], copy: [] },
        defaults: getModelDefaults(),
        allowLocalCli: Boolean(localConfig.allowLocalCli),
        cliProviders: catalogPayload?.cliProviders || [],
        configured: Boolean(activeGateway || hasCustom)
      }
      if (catalogPayload?.gateway) payload.gateway = catalogPayload.gateway
      if (gatewayError) payload.gatewayError = gatewayError
      return sendJson(res, 200, payload)
    }

    if (path === `${PREFIX}/models/probe` && method === 'POST') {
      const body = await readBody(req).catch(() => ({}))
      try {
        const payload = await probeModels(body)
        return sendJson(res, payload?.ok ? 200 : 500, payload)
      } catch (error) {
        return sendJson(res, 500, { ok: false, error: String(error?.message ?? error) })
      }
    }

    if (path === `${PREFIX}/scan` && method === 'POST') {
      const body = await readBody(req)
      // 兜底：没传目录但给了项目 → 用项目的素材目录 / 已存素材的父目录
      let dir = String(body.dir || '').trim()
      if (!dir && body.projectId) {
        const project = await loadProject(slug(String(body.projectId))).catch(() => null)
        const config = project?.config || {}
        dir = String(config.sourceDir || '').trim()
        if (!dir) {
          const first = (project?.materials || [])[0]
          if (first?.path) dir = dirname(String(first.path))
        }
      }
      if (!dir) {
        return sendJson(res, 400, {
          ok: false,
          error: '缺少素材目录',
          hint: '这个任务里没有解析出原片目录，请先点「选择文件夹」指定一部剧的文件夹（里面放第1集.mp4 这样的文件）'
        })
      }
      try {
        return sendJson(res, 200, await scanMaterials({ ...body, dir }))
      } catch (error) {
        return sendJson(res, 400, { ok: false, error: String(error?.message ?? error), dir, code: error?.code, fallbackDir: error?.fallbackDir })
      }
    }

    if (path === `${PREFIX}/thumb`) {
      return serveThumb(req, res, url)
    }

    if (path === `${PREFIX}/media`) {
      return serveMedia(req, res, url)
    }

    // ── 审核流 ────────────────────────────────────────────────────────────



    // ── 纯原片高光剪辑 ───────────────────────────────────────────────────
    if (path === `${PREFIX}/review-file` && method === 'GET') { /* 见下方统一处理 */ }
    if (path.endsWith('/highlight') && path.startsWith(`${PREFIX}/review/`) && method === 'POST') {
      const runId = path.slice(`${PREFIX}/review/`.length, -'/highlight'.length)
      const body = await readBody(req)
      const code = [
        'import json, sys, pathlib',
        'sys.path.insert(0, ' + JSON.stringify(join(PKG, 'pipeline')) + ')',
        'import review_flow as rf',
        'import highlight',
        'req = json.loads(sys.stdin.read())',
        'run_id = req["runId"]',
        'run = rf.run_dir(run_id, create=False)',
        'state = rf.load_state(run_id)',
        'story = json.loads((run / "03-assets.json").read_text(encoding="utf-8"))',
        'rows = highlight.plan(story, state["materials"], state.get("episodeOffsets") or [],',
        '                      target_seconds=float(req.get("target") or 60))',
        '(run / "06-highlight-plan.json").write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")',
        'info = highlight.render(rows, run / "highlight", bgm=str(req.get("bgm") or ""),',
        '                        bgm_gain_db=float(req.get("bgmGainDb") if req.get("bgmGainDb") is not None else -26))',
        'print(json.dumps({"ok": True, **info, "plan": len(rows)}, ensure_ascii=False))'
      ].join('\n')
      const result = await runPython(['-c', code], { timeoutMs: 900000, input: { ...body, runId } })
      let payload = null
      try { payload = JSON.parse((result.out || '').trim().split('\n').pop()) } catch { payload = null }
      if (!payload) {
        return sendJson(res, 500, { ok: false, error: String(result.err || '高光剪辑失败').slice(-600) })
      }
      return sendJson(res, 200, payload)
    }

    // ── 原片混剪：剧情连贯（DUAN-28）/ 旧模式；stage=plan|preview|export ──────
    if (path === `${PREFIX}/recut/file` && method === 'GET') {
      const target = absoluteExistingPath(queryValue(url, 'path'))
      const recutRoot = resolve(join(DATA_ROOT, 'recut'))
      const abs = target ? resolve(target) : ''
      if (!target || !(abs === recutRoot || abs.startsWith(recutRoot + sep))) {
        return sendJson(res, 403, { error: '非法的混剪文件路径' })
      }
      const types = {
        '.mp4': 'video/mp4',
        '.json': 'application/json; charset=utf-8',
        '.csv': 'text/csv; charset=utf-8',
        '.srt': 'text/plain; charset=utf-8',
        '.ass': 'text/plain; charset=utf-8',
        '.txt': 'text/plain; charset=utf-8'
      }
      const type = types[extname(abs).toLowerCase()]
      if (!type) return sendJson(res, 403, { error: '不支持的混剪产物类型' })
      const info = await stat(abs).catch(() => null)
      if (!info?.isFile()) return sendJson(res, 404, { error: '文件不存在' })
      return pipeFile(req, res, abs, info, type)
    }

    if (path === `${PREFIX}/recut/confirm` && method === 'POST') {
      const body = await readBody(req)
      const target = absoluteExistingPath(body.output)
      const recutRoot = resolve(join(DATA_ROOT, 'recut'))
      const abs = target ? resolve(target) : ''
      if (!target || !(abs === recutRoot || abs.startsWith(recutRoot + sep)) || !existsSync(abs)) {
        return sendJson(res, 400, { ok: false, error: '成片文件不存在或不在混剪输出目录内' })
      }
      const receipt = {
        ok: true,
        output: abs,
        confirmedAt: new Date().toISOString(),
        durationSeconds: Number(body.duration) || null,
        preset: String(body.preset || ''),
        mode: String(body.mode || '')
      }
      try {
        await writeFile(abs.replace(/\.mp4$/i, '') + '_confirmed.json', JSON.stringify(receipt, null, 2), 'utf8')
      } catch (error) {
        return sendJson(res, 500, { ok: false, error: '写入确认回执失败: ' + String(error?.message || error) })
      }
      return sendJson(res, 200, receipt)
    }

    if (path === `${PREFIX}/recut` && method === 'POST') {
      const body = await readBody(req)
      const stageRaw = String(body.stage || 'export').toLowerCase()
      const stage = ['plan', 'preview', 'export'].includes(stageRaw) ? stageRaw : 'export'
      const spec = { ...body, stage }
      delete spec.__proto__
      if (body.dir) {
        const dir = absoluteExistingPath(body.dir)
        if (!dir || !existsSync(dir)) {
          return sendJson(res, 400, { ok: false, error: '请先选一部剧的原片分集文件夹' })
        }
        spec.dir = dir
      }
      if (body.projectId) {
        try {
          const proj = await loadProject(String(body.projectId))
          spec.projectId = String(body.projectId)
          spec.projectDir = projectDir(String(body.projectId))
          if (proj?.name) spec.dramaName = proj.name
        } catch {
          return sendJson(res, 404, { ok: false, error: '找不到所选项目（已有项目或旧项目默认值不兼容）' })
        }
      }
      if (body.runDir) {
        const rd = absoluteExistingPath(body.runDir)
        if (!rd || !existsSync(rd)) {
          return sendJson(res, 400, { ok: false, error: '所选工作流目录不存在' })
        }
        spec.runDir = rd
      }
      if (!spec.dir && !spec.projectId && !spec.runDir) {
        return sendJson(res, 400, { ok: false, error: '请选择已有项目或原片分集文件夹' })
      }
      const recutRoot = join(DATA_ROOT, 'recut')
      await mkdir(recutRoot, { recursive: true })
      let outDir = ''
      if (body.outDir) {
        const cand = absoluteExistingPath(body.outDir)
        const abs = cand ? resolve(cand) : ''
        const rootResolved = resolve(recutRoot)
        if (cand && (abs === rootResolved || abs.startsWith(rootResolved + sep))) outDir = abs
      }
      if (!outDir) {
        const baseStamp = recutStamp()
        outDir = join(recutRoot, baseStamp)
        let seq = 1
        while (existsSync(outDir)) {
          outDir = join(recutRoot, `${baseStamp}-${++seq}`)
        }
      }
      spec.outDir = outDir
      const specFile = join(recutRoot, `.recut-spec-${Date.now()}-${Math.random().toString(36).slice(2, 8)}.json`)
      await writeFile(specFile, JSON.stringify(spec), 'utf8')
      const code = [
        'import json, sys',
        'sys.path.insert(0, ' + JSON.stringify(join(PKG, 'pipeline')) + ')',
        'import recut',
        'spec = json.loads(open(sys.argv[1], encoding="utf-8").read())',
        'print(json.dumps(recut.run(spec), ensure_ascii=False))'
      ].join('\n')
      let result = { out: '', err: '' }
      try {
        result = await runPython(['-c', code, specFile], { timeoutMs: 1800000 })
      } finally {
        rm(specFile, { force: true }).catch(() => {})
      }
      let payload = null
      try { payload = JSON.parse((result.out || '').trim().split('\n').pop()) } catch { payload = null }
      if (!payload?.ok) {
        return sendJson(res, 500, { ok: false, error: String(result.err || payload?.error || '原片混剪失败').slice(-800) })
      }
      const fileUrl = (p) => p ? `${PREFIX}/recut/file?path=${encodeURIComponent(String(p))}` : ''
      const out = { ...payload }
      if (out.file) out.url = fileUrl(out.file)
      if (out.edlJson) out.edlJsonUrl = fileUrl(out.edlJson)
      if (out.edlCsv) out.edlCsvUrl = fileUrl(out.edlCsv)
      if (typeof out.subtitles === 'string') out.subtitlesUrl = fileUrl(out.subtitles)
      if (out.planJson) out.planJsonUrl = fileUrl(out.planJson)
      return sendJson(res, 200, out)
    }

    // ── 本地 ASR 服务状态 ─────────────────────────────────────────────────
    if (path === `${PREFIX}/asr/status` && method === 'GET') {
      const code = [
        'import json, sys',
        'sys.path.insert(0, ' + JSON.stringify(join(PKG, 'pipeline')) + ')',
        'import review_flow as rf',
        'ok = rf._asr_health()',
        'print(json.dumps({"ok": ok, "url": rf.ASR_URL}, ensure_ascii=False))'
      ].join('\n')
      const result = await runPython(['-c', code], { timeoutMs: 20000 })
      let payload = { ok: false, url: 'http://127.0.0.1:7860' }
      try { payload = JSON.parse((result.out || '').trim().split('\n').pop()) } catch { /* keep */ }
      return sendJson(res, 200, payload)
    }

    if (path === `${PREFIX}/asr/start` && method === 'POST') {
      const code = [
        'import json, sys',
        'sys.path.insert(0, ' + JSON.stringify(join(PKG, 'pipeline')) + ')',
        'import review_flow as rf',
        'ok, why = rf._ensure_asr_service()',
        'print(json.dumps({"ok": ok, "why": why}, ensure_ascii=False))'
      ].join('\n')
      const result = await runPython(['-c', code], { timeoutMs: 90000 })
      let payload = { ok: false, why: '启动失败' }
      try { payload = JSON.parse((result.out || '').trim().split('\n').pop()) } catch { /* keep */ }
      return sendJson(res, payload.ok ? 200 : 500, payload)
    }

    // ── 音色克隆 ──────────────────────────────────────────────────────────
    if (path === `${PREFIX}/voice/clone` && method === 'GET') {
      const projectId = String(url.searchParams.get('projectId') || '')
      let config = {}
      if (projectId) {
        try { config = (await loadProject(projectId)).config || {} } catch { config = {} }
      }
      const code = [
        'import json, sys',
        'sys.path.insert(0, ' + JSON.stringify(join(PKG, 'pipeline')) + ')',
        'import voice_clone',
        'cfg = json.loads(sys.stdin.read() or "{}")',
        'ok, why = voice_clone.clone_available({"voiceClone": cfg})',
        'print(json.dumps({"ok": ok, "why": why}, ensure_ascii=False))'
      ].join('\n')
      const result = await runPython(['-c', code], { timeoutMs: 30000, input: config.voiceClone || {} })
      let payload = { ok: false, why: '探测失败' }
      try { payload = JSON.parse((result.out || '').trim().split('\n').pop()) } catch { /* keep default */ }
      return sendJson(res, 200, { ...payload, config: config.voiceClone || null })
    }

    if (path === `${PREFIX}/voice/reference` && method === 'POST') {
      const body = await readBody(req)
      const video = String(body.video || '')
      if (!video || !existsSync(video)) return sendJson(res, 400, { ok: false, error: '源视频不存在' })
      const target = join(DATA_ROOT, 'ref', `${Date.now()}-${Math.round(Number(body.start) || 0)}.wav`)
      await mkdir(dirname(target), { recursive: true })
      const code = [
        'import json, sys',
        'sys.path.insert(0, ' + JSON.stringify(join(PKG, 'pipeline')) + ')',
        'import voice_clone',
        'req = json.loads(sys.stdin.read())',
        'print(json.dumps(voice_clone.extract_reference(req["video"], req["start"], req["end"], req["target"]), ensure_ascii=False))'
      ].join('\n')
      const input = { video, start: Number(body.start) || 0, end: Number(body.end) || 8, target }
      const result = await runPython(['-c', code], { timeoutMs: 120000, input })
      let payload = null
      try { payload = JSON.parse((result.out || '').trim().split('\n').pop()) } catch { payload = null }
      if (!payload) return sendJson(res, 500, { ok: false, error: (result.err || '提取失败').slice(-400) })
      return sendJson(res, 200, { ok: true, ...payload, url: `${PREFIX}/media?path=${encodeURIComponent(payload.path)}` })
    }
    if (path === `${PREFIX}/review` && method === 'GET') {
      return sendJson(res, 200, await runReviewJson('list', {}, { timeoutMs: 60000 }))
    }
    if (path === `${PREFIX}/review` && method === 'POST') {
      const body = await readBody(req)
      try {
        const spec = await reviewProjectSpec(body)
        if (!(spec.materials || []).length && !spec.video) {
          return sendJson(res, 400, { ok: false, error: '这个项目还没有素材：先去「素材」页扫描或添加文件' })
        }
        const result = await runReviewJson('start', spec, { timeoutMs: 60000 })
        return sendJson(res, result.ok === false ? 400 : 200, result)
      } catch (error) {
        return sendJson(res, 400, { ok: false, error: String(error?.message ?? error) })
      }
    }
    if (path === `${PREFIX}/review-file` && method === 'GET') {
      return serveReviewFile(req, res, url)
    }
    if (path.startsWith(`${PREFIX}/review/`)) {
      const [runId, verb] = path.slice(`${PREFIX}/review/`.length).split('/')
      if (!verb && method === 'GET') {
        const result = await runReviewJson('state', { runId }, { timeoutMs: 60000 })
        return sendJson(res, result.ok === false ? 404 : 200, result)
      }
      if (verb === 'stage' && method === 'POST') {
        const body = await readBody(req)
        if (!body.stage) return sendJson(res, 400, { ok: false, error: '缺少 stage' })
        try {
          const stageParams = { ...(body.params || {}) }
          if (!stageParams.projectDir) {
            const st = await runReviewJson('state', { runId }, { timeoutMs: 30000 }).catch(() => null)
            const pid = st?.state?.projectId || body.projectId || ''
            if (pid) stageParams.projectDir = projectDir(pid)
          }
          return sendJson(res, 200, await spawnReviewStage(runId, body.stage, stageParams))
        } catch (error) {
          return sendJson(res, 500, { ok: false, error: String(error?.message ?? error) })
        }
      }
      if (verb === 'apply' && method === 'POST') {
        const body = await readBody(req)
        let lockedId = ''
        try {
          const state = await runReviewJson('state', { runId }, { timeoutMs: 60000 })
          if (!state?.state) throw new Error(state?.error || '找不到工作流')
          const projectId = state.state.projectId || body.projectId || ''
          if (!projectId || (body.projectId && body.projectId !== projectId)) {
            throw new Error('工作流与所选项目不一致，请切换到这份文案所属的项目')
          }
          const copy = state.state.stages?.find(item => item.key === 'copy')
          if (copy?.status !== 'done') throw new Error('第 6 步还没有生成可用的文案')
          const project = await loadProject(projectId)
          assertReviewOwner(state.state, project, runId)
          if (reviewJobActive(projectId) || applyingReviews.has(projectId)) {
            return sendJson(res, 409, { ok: false, error: '这个项目正在确认文案或生成视频，请等待任务完成' })
          }
          lockedId = projectId
          applyingReviews.add(projectId)
          const spec = { runId, style: body.style || '', projectDir: projectDir(projectId) }
          const applied = await runReviewJson('apply', spec, { timeoutMs: 180000 })
          if (!applied?.ok || !applied.lines || !String(applied.text || '').trim()) {
            throw new Error(applied?.error || '选中的文案没有可用的解说句子')
          }
          const saved = await loadProject(projectId)
          assertReviewOwner(state.state, saved, runId)
          const ready = await inspectReview(saved, { reviewRunId: runId, reviewStyle: body.style || applied.style })
          if (!ready.ok) throw new Error(ready.error)
          if (applied.runId !== runId || (body.style && applied.style !== body.style)) {
            throw new Error('文案版本已经变化，请刷新后重新选择')
          }
          if (!body.forRender) {
            saved.config = { ...saved.config, sourceMode: 'custom', customScript: applied.text, videoSpeed: 1 }
          }
          saved.updatedAt = new Date().toISOString()
          await saveProject(projectId, saved)
          // Python already writes the shot map. Keep its episode metadata and only rebuild when missing.
          const pinnedFile = applied.pinned && existsSync(applied.pinned)
            ? applied.pinned : await writePinnedShots(runId, projectId, applied.style || '')
          return sendJson(res, 200, { ...applied, projectId, reviewHash: ready.reviewHash, pinned: pinnedFile, next: 'render-from-review' })
        } catch (error) {
          return sendJson(res, 400, { ok: false, error: String(error?.message ?? error) })
        } finally {
          if (lockedId) applyingReviews.delete(lockedId)
        }
      }
      if (verb === 'run' && method === 'POST') {
        const body = await readBody(req)
        try {
          const state = await runReviewJson('state', { runId }, { timeoutMs: 60000 })
          const projectId = state?.state?.projectId || body.projectId || ''
          let projConfig = {}
          if (projectId) {
            try { projConfig = (await loadProject(projectId)).config || {} } catch { projConfig = {} }
          }
          const resolvedCopyStyle = normalizeCopyStyleName(
            body.copyStyle || body.style || (Array.isArray(body.styles) && body.styles[0]) || projConfig.copyStyle || '简洁直接'
          )
          const resolvedWritingStyle = normalizeWritingStyleId(
            body.writingStyle || body.technique || projConfig.writingStyle || 'drama_viral'
          )
          const resolvedOpeningMode = normalizeOpeningMode(
            body.openingMode !== undefined
              ? body
              : (body.hotOpening !== undefined ? { hotOpening: body.hotOpening } : projConfig),
            true
          )
          const spec = {
            runId, force: Boolean(body.force), autoApply: body.autoApply !== false,
            style: resolvedCopyStyle,
            copyStyle: resolvedCopyStyle,
            styles: [resolvedCopyStyle],
            writingStyle: resolvedWritingStyle,
            technique: resolvedWritingStyle,
            genre: body.genre || projConfig.genre || 'drama',
            narrationMode: body.narrationMode || projConfig.narrationMode || 'insert',
            addOriginalDensity: body.addOriginalDensity || projConfig.addOriginalDensity || 'auto',
            originalRatioPct: body.originalRatioPct !== undefined ? body.originalRatioPct : (projConfig.originalRatioPct ?? null),
            openingMode: resolvedOpeningMode,
            hotOpening: resolvedOpeningMode === 'highlight_flashback',
            autoRoleNames: body.autoRoleNames !== undefined ? Boolean(body.autoRoleNames) : Boolean(projConfig.autoRoleNames),
            preferRelationNames: body.preferRelationNames !== undefined ? Boolean(body.preferRelationNames) : (projConfig.preferRelationNames !== undefined ? Boolean(projConfig.preferRelationNames) : true),
            timelineMode: body.timelineMode || projConfig.timelineMode || 'normal',
            videoDuration: body.videoDuration || projConfig.videoDuration || 'auto',
            copyModel: normalizeModelId(body.copyModel),
            visionModel: normalizeModelId(body.visionModel),
            plotModel: normalizeModelId(body.plotModel),
            wordCountAuto: body.wordCountAuto !== false,
            projectDir: projectId ? projectDir(projectId) : ''
          }
          return sendJson(res, 200, await spawnReviewAction('run-all', spec, 'runall'))
        } catch (error) {
          return sendJson(res, 500, { ok: false, error: String(error?.message ?? error) })
        }
      }
      if (verb === 'verdict' && method === 'POST') {
        const body = await readBody(req)
        const result = await runReviewJson('verdict', { runId, ...body }, { timeoutMs: 60000 })
        return sendJson(res, result.ok === false ? 400 : 200, result)
      }
      if (verb === 'reset' && method === 'POST') {
        const body = await readBody(req)
        const result = await runReviewJson('reset', { runId, ...body }, { timeoutMs: 60000 })
        return sendJson(res, result.ok === false ? 400 : 200, result)
      }
      // 第 6 步之后：逐句「文案 ↔ 画面」清单（只读预览，不落盘）
      if (verb === 'copy-map' && (method === 'GET' || method === 'POST')) {
        const body = method === 'POST' ? await readBody(req).catch(() => ({})) : {}
        const style = body.style || url.searchParams.get('style') || ''
        try {
          const result = await runReviewJson('copy-map', { ...(body || {}), runId, style }, { timeoutMs: 180000 })
          return sendJson(res, result.ok === false ? 400 : 200, result)
        } catch (error) {
          return sendJson(res, 500, { ok: false, error: String(error?.message ?? error) })
        }
      }
      return sendJson(res, 405, { ok: false, error: `不支持的审核流操作: ${verb || method}` })
    }

    if (path === `${PREFIX}/choose-folder` && (method === 'POST' || method === 'GET')) {
      const body = method === 'POST' ? await readBody(req).catch(() => ({})) : {}
      return sendJson(res, 200, await chooseFolder(body))
    }

    if (path === `${PREFIX}/choose-files` && (method === 'POST' || method === 'GET')) {
      const body = method === 'POST' ? await readBody(req).catch(() => ({})) : {}
      return sendJson(res, 200, await chooseFiles(body, true))
    }

    if (path === `${PREFIX}/choose-file` && (method === 'POST' || method === 'GET')) {
      const body = method === 'POST' ? await readBody(req).catch(() => ({})) : {}
      return sendJson(res, 200, await chooseFiles(body, false))
    }

    if (path === `${PREFIX}/tts/preview` && method === 'POST') {
      const body = await readBody(req)
      try {
        return sendJson(res, 200, await ttsPreview(body))
      } catch (error) {
        return sendJson(res, 500, { error: String(error?.message ?? error) })
      }
    }

    if (path === `${PREFIX}/bgm/library` && (method === 'GET' || method === 'POST')) {
      return sendJson(res, 200, await bgmLibrary())
    }

    if (path === `${PREFIX}/bgm/preview` && method === 'POST') {
      const body = await readBody(req)
      const result = await bgmPreview(body)
      if (result.error) return sendJson(res, 500, { error: result.error })
      return sendJson(res, 200, result)
    }

    if (path === `${PREFIX}/tasks` && method === 'GET') {
      const tasks = await loadTasks(TASKS_FILE)
      return sendJson(res, 200, { tasks, sourceDir: SOURCE_DIR })
    }

    if (path === `${PREFIX}/tasks` && method === 'POST') {
      const body = await readBody(req)
      const parsed = parseTaskText(body.text || '')
      if (!parsed) return sendJson(res, 400, { error: '粘贴内容为空' })
      const tasks = await loadTasks(TASKS_FILE)
      const task = {
        id: `task-${Date.now().toString(36)}`,
        title: parsed.title,
        drama: parsed.drama,
        shareUrl: parsed.shareUrl || String(body.shareUrl || ''),
        status: parsed.shareUrl ? '待下载' : '缺网盘链接',
        note: '',
        createdAt: new Date().toISOString(),
        projectId: ''
      }
      tasks.unshift(task)
      await saveTasks(TASKS_FILE, tasks)
      return sendJson(res, 200, { task, tasks })
    }

    if (path === `${PREFIX}/tasks/open-starmap` && method === 'POST') {
      try {
        await openWithShell(STARMAP_URL)
        return sendJson(res, 200, { ok: true, url: STARMAP_URL })
      } catch (error) {
        return sendJson(res, 500, { error: String(error?.message ?? error) })
      }
    }

    if (path === `${PREFIX}/tasks/market-login` && method === 'POST') {
      try {
        const body = await readBody(req).catch(() => ({}))
        const timeoutSec = Math.max(5, Math.min(400, Number(body.timeout) || 240))
        const { account, profileDir } = await resolveMainStarmapProfile()
        const result = await runStarmapMarket('login', ['--profile-dir', profileDir, '--timeout', String(timeoutSec)], { timeoutMs: 280000 })
        if (result?.ok === false) {
          return sendJson(res, 502, {
            ok: false,
            error: result.error || '巨量星图登录未完成，请重试并完成扫码确认',
            code: result.code || 'login_failed',
            account: { id: account.id, label: account.label }
          })
        }
        return sendJson(res, 200, { ...result, account: { id: account.id, label: account.label } })
      } catch (error) {
        return sendJson(res, 500, { ok: false, error: String(error?.message ?? error) })
      }
    }

    if (path === `${PREFIX}/tasks/market-list` && method === 'POST') {
      try {
        const body = await readBody(req)
        const { account, profileDir } = await resolveMainStarmapProfile()
        const days = Math.max(1, Math.min(365, Number(body.days) || 30))
        const orderBy = String(body.orderBy || 'algorithm').trim().slice(0, 40) || 'algorithm'
        const keyword = String(body.keyword || '').trim().slice(0, 80)
        const page = Math.max(1, Math.min(200, Number(body.page) || 1))
        const limit = Math.max(1, Math.min(50, Number(body.limit) || 20))
        const result = await runStarmapMarket('list', [
          '--profile-dir', profileDir,
          '--days', String(days),
          `--order-by=${orderBy}`,
          `--keyword=${keyword}`,
          '--page', String(page),
          '--limit', String(limit)
        ])
        if (result?.ok === false) {
          const status = result.code === 'login_expired' ? 401 : 502
          return sendJson(res, status, {
            ok: false,
            error: result.error || '读取巨量星图任务大厅失败',
            code: result.code || 'market_failed',
            account: { id: account.id, label: account.label }
          })
        }
        return sendJson(res, 200, { ...result, account: { id: account.id, label: account.label } })
      } catch (error) {
        return sendJson(res, 500, { ok: false, error: String(error?.message ?? error) })
      }
    }

    if (path === `${PREFIX}/tasks/my-list` && method === 'POST') {
      try {
        const body = await readBody(req).catch(() => ({}))
        const { account, profileDir } = await resolveMainStarmapProfile()
        const statusFilter = ['in_progress', 'done', 'cancelled', 'all'].includes(String(body.statusFilter || ''))
          ? String(body.statusFilter)
          : 'in_progress'
        const limit = Math.max(1, Math.min(200, Number(body.limit) || 80))
        const result = await runStarmapMarket('my-tasks', [
          '--profile-dir', profileDir,
          '--status-filter', statusFilter,
          '--limit', String(limit)
        ])
        if (result?.ok === false) {
          const status = result.code === 'login_expired' ? 401 : 502
          return sendJson(res, status, {
            ok: false,
            error: result.error || '读取我的星图任务失败',
            code: result.code || 'my_tasks_failed',
            account: { id: account.id, label: account.label }
          })
        }
        const savedTasks = await loadTasks(TASKS_FILE)
        const savedByTaskId = new Map(
          savedTasks.filter((t) => t && t.taskId).map((t) => [String(t.taskId), t])
        )
        let savedDirty = false
        const mergedTasks = (Array.isArray(result.tasks) ? result.tasks : []).map((item) => {
          const saved = savedByTaskId.get(String(item.taskId))
          if (!saved) return item
          const req = normalizeTaskRequirements(saved.requirements)
          const merged = { ...item }
          if (saved.drama && merged.drama !== saved.drama) merged.drama = saved.drama
          if (saved.brand && !merged.brand) merged.brand = saved.brand
          const savedCoverLocal = saved.cover && !/^https?:\/\//i.test(String(saved.cover)) && existsSync(saved.cover)
          if (item.cover && !savedCoverLocal && saved.cover !== item.cover) {
            saved.cover = item.cover
            savedDirty = true
          }
          if (saved.cover && !merged.cover) merged.cover = saved.cover
          if (req) merged.requirements = req
          if (saved.id) merged.localTaskId = saved.id
          return merged
        })
        if (savedDirty) await saveTasks(TASKS_FILE, savedTasks)
        return sendJson(res, 200, { ...result, tasks: mergedTasks, account: { id: account.id, label: account.label } })
      } catch (error) {
        return sendJson(res, 500, { ok: false, error: String(error?.message ?? error) })
      }
    }

    if (path === `${PREFIX}/tasks/my-download` && method === 'POST') {
      try {
        const body = await readBody(req).catch(() => ({}))
        const taskId = String(body.taskId || '').trim()
        if (!/^\d{6,30}$/.test(taskId)) {
          return sendJson(res, 400, { ok: false, error: '任务ID格式不正确' })
        }
        const rawDir = String(body.targetDir || '').trim()
        const targetDir = rawDir || SOURCE_DIR
        if (rawDir) {
          const dirInfo = await stat(rawDir).catch(() => null)
          if (!dirInfo?.isDirectory()) {
            await mkdir(rawDir, { recursive: true }).catch(() => {
              throw new Error(`无法创建或访问下载目录：${rawDir}`)
            })
          }
        }
        const { account, profileDir } = await resolveMainStarmapProfile()
        const detail = await runStarmapMarket('task-detail', [
          '--profile-dir', profileDir,
          '--task-id', taskId
        ])
        if (detail?.ok === false) {
          const status = detail.code === 'login_expired' ? 401 : 502
          return sendJson(res, status, {
            ok: false,
            error: detail.error || '获取任务素材链接失败',
            code: detail.code || 'detail_failed',
            account: { id: account.id, label: account.label }
          })
        }
        const tasks = await loadTasks(TASKS_FILE)
        const now = new Date().toISOString()
        const taskTitle = String(detail.title || body.title || `星图短剧任务 ${taskId}`).slice(0, 80)
        const dramaName = String(detail.drama || body.drama || (taskTitle.match(/《([^》]{2,40})》/)?.[1] || '')).slice(0, 40)
        const shareUrl = String(detail.materialUrl || '').trim()
        const deadlineAt = String(detail.endAt || body.endAt || '').trim()
        const brand = String(detail.brand || body.brand || '').trim()
        const cover = String(detail.cover || body.cover || '').trim()
        const allowedEpisodes = String(detail.allowedEpisodes || '').trim()
        const requirements = normalizeTaskRequirements(detail.requirements)
        let task = tasks.find((item) => item && item.taskId === taskId) || null
        if (!task) {
          task = {
            id: `task-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 6)}`,
            title: taskTitle,
            drama: dramaName,
            shareUrl,
            pwd: String(detail.pwd || ''),
            status: shareUrl ? '待下载' : '缺网盘链接',
            note: `我的星图任务 · 任务ID ${taskId}${deadlineAt ? ` · 截止 ${deadlineAt}` : ''}${allowedEpisodes ? ` · 可剪 ${allowedEpisodes}` : ''}`,
            source: 'xingtu_my_task',
            taskId,
            brand,
            cover,
            deadlineAt,
            targetDir,
            allowedEpisodes,
            requirements: requirements || null,
            createdAt: now,
            projectId: ''
          }
          tasks.unshift(task)
        } else {
          if (shareUrl) task.shareUrl = shareUrl
          if (detail.pwd) task.pwd = String(detail.pwd)
          if (dramaName) task.drama = dramaName
          if (brand) task.brand = brand
          if (cover) task.cover = cover
          if (deadlineAt) task.deadlineAt = deadlineAt
          if (allowedEpisodes) task.allowedEpisodes = allowedEpisodes
          if (requirements) task.requirements = requirements
          task.targetDir = targetDir
          task.note = `我的星图任务 · 任务ID ${taskId}${deadlineAt ? ` · 截止 ${deadlineAt}` : ''}${allowedEpisodes ? ` · 可剪 ${allowedEpisodes}` : ''}`
        }

        if (!shareUrl) {
          task.status = '缺网盘链接'
          await saveTasks(TASKS_FILE, tasks)
          await syncTaskMetaToProject(task)
          return sendJson(res, 200, {
            ok: true,
            downloaded: false,
            missingLink: true,
            message: '该任务详情未提供网盘素材链接，请点击「打开详情」查看官方说明',
            detail,
            task,
            tasks,
            targetDir,
            account: { id: account.id, label: account.label }
          })
        }

        let dlInfo = null
        let warning = ''
        try {
          dlInfo = await downloadTask(task, targetDir)
          task.status = 'downloading'
          task.startedAt = now
          task.note = `已获取网盘链接并唤起下载 → 保存到 ${targetDir}${detail.pwd ? `（提取码 ${detail.pwd}）` : ''}${allowedEpisodes ? ` · 可剪 ${allowedEpisodes}` : ''}`
        } catch (dlErr) {
          warning = `已获取素材链接，但唤起百度网盘客户端失败：${String(dlErr?.message || dlErr)}`
          task.status = '待下载'
          task.note = `网盘链接已获取（${shareUrl}）→ 请保存到 ${targetDir}`
        }
        await saveTasks(TASKS_FILE, tasks)
        await syncTaskMetaToProject(task)
        return sendJson(res, 200, {
          ok: true,
          downloaded: Boolean(dlInfo),
          warning,
          download: dlInfo,
          shareUrl,
          pwd: String(detail.pwd || ''),
          allowedEpisodes,
          requirements: requirements || detail.requirements || null,
          targetDir,
          detail,
          task,
          tasks,
          account: { id: account.id, label: account.label }
        })
      } catch (error) {
        return sendJson(res, 500, { ok: false, error: String(error?.message ?? error) })
      }
    }

    if (path === `${PREFIX}/tasks/market-detail` && method === 'POST') {
      try {
        const body = await readBody(req).catch(() => ({}))
        const taskId = String(body.taskId || '').trim()
        if (!/^\d{6,30}$/.test(taskId)) return sendJson(res, 400, { ok: false, error: '任务ID格式不正确' })
        const { account, profileDir } = await resolveMainStarmapProfile()
        const result = await runStarmapMarket('market-detail', ['--profile-dir', profileDir, '--task-id', taskId])
        if (result?.ok === false) {
          const status = result.code === 'login_expired' ? 401 : 502
          return sendJson(res, status, {
            ok: false,
            error: result.error || '读取星图任务详情失败',
            code: result.code || 'detail_failed',
            account: { id: account.id, label: account.label }
          })
        }
        const requirements = normalizeTaskRequirements(result.requirements)
        const tasks = await loadTasks(TASKS_FILE)
        const savedTask = tasks.find((item) => item && item.taskId === taskId) || null
        if (savedTask) {
          let savedChanged = false
          const detailDrama = String(result.drama || '').trim().slice(0, 40)
          if (detailDrama && savedTask.drama !== detailDrama) { savedTask.drama = detailDrama; savedChanged = true }
          if (result.title && !savedTask.title) { savedTask.title = String(result.title).slice(0, 80); savedChanged = true }
          if (result.brand && !savedTask.brand) { savedTask.brand = String(result.brand).trim(); savedChanged = true }
          if (result.cover && !savedTask.cover) { savedTask.cover = String(result.cover).trim(); savedChanged = true }
          if (result.endAt && !savedTask.deadlineAt) { savedTask.deadlineAt = String(result.endAt).trim(); savedChanged = true }
          if (result.materialUrl && !savedTask.shareUrl) { savedTask.shareUrl = String(result.materialUrl).trim(); savedChanged = true }
          if (result.pwd && !savedTask.pwd) { savedTask.pwd = String(result.pwd).trim(); savedChanged = true }
          if (result.detailUrl && savedTask.detailUrl !== String(result.detailUrl)) { savedTask.detailUrl = String(result.detailUrl); savedChanged = true }
          if (requirements && JSON.stringify(savedTask.requirements || null) !== JSON.stringify(requirements)) {
            savedTask.requirements = requirements
            savedChanged = true
          }
          if (savedChanged) {
            await saveTasks(TASKS_FILE, tasks)
            await syncTaskMetaToProject(savedTask)
          }
        }
        return sendJson(res, 200, {
          ...result,
          requirements: requirements || result.requirements || null,
          task: savedTask,
          account: { id: account.id, label: account.label }
        })
      } catch (error) {
        return sendJson(res, 500, { ok: false, error: String(error?.message ?? error) })
      }
    }

    if (path === `${PREFIX}/tasks/market-accept` && method === 'POST') {
      try {
        const body = await readBody(req).catch(() => ({}))
        const taskId = String(body.taskId || '').trim()
        if (!/^\d{6,30}$/.test(taskId)) return sendJson(res, 400, { ok: false, error: '任务ID格式不正确' })
        const { account, profileDir } = await resolveMainStarmapProfile()
        const result = await runStarmapMarket('accept', ['--profile-dir', profileDir, '--task-id', taskId], { timeoutMs: 200000 })
        if (result?.ok === false) {
          const status = result.code === 'login_expired' ? 401 : 502
          return sendJson(res, status, {
            ok: false,
            error: result.error || '接受星图任务失败',
            code: result.code || 'accept_failed',
            requirements: result.requirements || null,
            account: { id: account.id, label: account.label }
          })
        }
        const tasks = await loadTasks(TASKS_FILE)
        const now = new Date().toISOString()
        const requirements = normalizeTaskRequirements(result.requirements)
        const taskTitle = String(result.title || body.title || `星图短剧任务 ${taskId}`).slice(0, 80)
        const dramaName = String(result.drama || body.drama || (taskTitle.match(/《([^》]{2,40})》/)?.[1] || '')).slice(0, 40)
        const shareUrl = String(result.materialUrl || '').trim()
        const deadlineAt = String(result.endAt || body.endAt || '').trim()
        const brand = String(result.brand || body.brand || '').trim()
        const cover = String(result.cover || body.cover || '').trim()
        let task = tasks.find((item) => item && item.taskId === taskId) || null
        const noteCore = `星图投稿任务 · 任务ID ${taskId}${deadlineAt ? ` · 截止 ${deadlineAt}` : ''}`
        if (!task) {
          task = {
            id: `task-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 6)}`,
            title: taskTitle,
            drama: dramaName,
            shareUrl,
            pwd: String(result.pwd || ''),
            status: shareUrl ? '待下载' : '缺网盘链接',
            note: noteCore,
            source: 'xingtu_market',
            taskId,
            brand,
            cover,
            deadlineAt,
            requirements: requirements || null,
            createdAt: now,
            projectId: ''
          }
          tasks.unshift(task)
        } else {
          if (result.title) task.title = taskTitle
          if (shareUrl) task.shareUrl = shareUrl
          if (result.pwd) task.pwd = String(result.pwd)
          if (dramaName) task.drama = dramaName
          if (brand) task.brand = brand
          if (cover) task.cover = cover
          if (deadlineAt) task.deadlineAt = deadlineAt
          if (requirements) task.requirements = requirements
          if (!task.shareUrl) task.status = '缺网盘链接'
          task.note = noteCore
          if (!task.source) task.source = 'xingtu_market'
        }
        await saveTasks(TASKS_FILE, tasks)
        await syncTaskMetaToProject(task)
        return sendJson(res, 200, {
          ...result,
          ok: true,
          accepted: true,
          requirements: requirements || result.requirements || null,
          task,
          tasks,
          account: { id: account.id, label: account.label }
        })
      } catch (error) {
        return sendJson(res, 500, { ok: false, error: String(error?.message ?? error) })
      }
    }

    if (path === `${PREFIX}/tasks/creator-list` && method === 'POST') {
      try {
        const body = await readBody(req)
        const { account, profileDir } = await resolveMainStarmapProfile()
        const maxPages = Math.max(1, Math.min(15, Number(body.maxPages) || 6))
        const result = await runStarmapCreator('list', ['--profile-dir', profileDir, '--max-pages', String(maxPages)])
        if (result?.ok === false) {
          const status = result.code === 'login_expired' ? 401 : 502
          return sendJson(res, status, {
            ok: false,
            error: result.error || '读取可接短剧失败',
            code: result.code || 'list_failed',
            account: { id: account.id, label: account.label }
          })
        }
        return sendJson(res, 200, { ...result, account: { id: account.id, label: account.label } })
      } catch (error) {
        return sendJson(res, 500, { ok: false, error: String(error?.message ?? error) })
      }
    }

    if (path === `${PREFIX}/tasks/creator-accept` && method === 'POST') {
      try {
        const body = await readBody(req)
        const taskId = String(body.taskId || '').trim()
        if (!/^\d{6,30}$/.test(taskId)) return sendJson(res, 400, { ok: false, error: '任务ID格式不正确' })
        const { account, profileDir } = await resolveMainStarmapProfile()
        const titleHint = String(body.title || '').trim().slice(0, 120)
        const args = ['--profile-dir', profileDir, '--task-id', taskId]
        if (titleHint) args.push('--title', titleHint)
        const result = await runStarmapCreator('accept', args)
        if (result?.ok === false) {
          const status = result.code === 'login_expired' ? 401 : 502
          return sendJson(res, status, {
            ok: false,
            error: result.error || '接单失败',
            code: result.code || 'accept_failed',
            ...result,
            account: { id: account.id, label: account.label }
          })
        }
        const tasks = await loadTasks(TASKS_FILE)
        let task = tasks.find((item) => item && item.source === 'creator_center' && item.taskId === taskId) || null
        const now = new Date().toISOString()
        const taskTitle = String(result.title || titleHint || `星图短剧任务 ${taskId}`).slice(0, 80)
        const deadlineText = String(result.deadlineAt || result.deadline || '')
        const dramaMatch = taskTitle.match(/《([^》]{2,40})》/)
        if (!task) {
          task = {
            id: `task-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 6)}`,
            title: taskTitle,
            drama: dramaMatch ? dramaMatch[1] : '',
            shareUrl: String(result.materialUrl || ''),
            status: result.materialUrl ? '待下载' : '缺网盘链接',
            note: `创作者中心接单成功 · 任务ID ${taskId}${deadlineText ? ` · 投稿截止 ${deadlineText}` : ''}${result.verified === false ? ' · 请在「我的任务」核对' : ''}`,
            source: 'creator_center',
            taskId,
            brand: String(result.brand || ''),
            deadline: String(result.deadline || ''),
            deadlineAt: deadlineText,
            createdAt: now,
            projectId: ''
          }
          tasks.unshift(task)
        } else {
          if (result.materialUrl) task.shareUrl = String(result.materialUrl)
          if (result.deadline) task.deadline = String(result.deadline)
          if (deadlineText) task.deadlineAt = deadlineText
          if (result.brand) task.brand = String(result.brand)
          task.note = `创作者中心接单成功 · 任务ID ${taskId}${deadlineText ? ` · 投稿截止 ${deadlineText}` : ''}`
        }
        await saveTasks(TASKS_FILE, tasks)
        return sendJson(res, 200, {
          ...result,
          ok: true,
          accepted: true,
          task,
          tasks,
          account: { id: account.id, label: account.label }
        })
      } catch (error) {
        return sendJson(res, 500, { ok: false, error: String(error?.message ?? error) })
      }
    }

    if (path.startsWith(`${PREFIX}/tasks/`)) {
      const rest = decodeURIComponent(path.slice((PREFIX + '/tasks/').length))
      const [taskId, action] = rest.split('/')
      const tasks = await loadTasks(TASKS_FILE)
      const task = tasks.find((item) => item.id === taskId)
      if (!task) return sendJson(res, 404, { error: '任务不存在' })
      if (action === 'folder' && method === 'POST') {
        const body = await readBody(req)
        const dir = String(body.dir || '').trim()
        const info = dir && await stat(dir).catch(() => null)
        if (!info?.isDirectory()) return sendJson(res, 400, { error: '素材目录不存在，请重新选择' })
        if (resolve(dir).toLowerCase() === resolve(SOURCE_DIR).toLowerCase() ||
            !(await collectVideoFiles(dir, true)).length) {
          return sendJson(res, 400, { error: '请选择包含本剧原片的文件夹' })
        }
        const currentKey = folderKey(task.folder)
        const same = currentKey === folderKey(dir)
        if (!same && currentKey !== folderKey(body.previous)) {
          return sendJson(res, 409, { error: '后台已为这部剧登记了另一个原片目录',
            code: 'TASK_FOLDER_CHANGED', currentFolder: task.folder || '' })
        }
        const cover = await ensureTaskCover(dir, task, task.cover)
        const manual = task.status === 'downloading'
        let folderUpdated = false
        if (!same || (task.cover || '') !== cover || manual) {
          task.folder = dir
          task.cover = cover
          if (manual) {
            task.status = 'review'
            task.note = '已手动选定原片目录，按选集导入'
          }
          await saveTasks(TASKS_FILE, tasks)
          folderUpdated = true
        }
        if (folderUpdated) await syncTaskMetaToProject(task)
        return sendJson(res, 200, { ok: true, folder: task.folder, cover, task })
      }
      if (action === 'download' && method === 'POST') {
        try {
          const info = await downloadTask(task)
          task.status = 'downloading'
          task.startedAt = new Date().toISOString()
          task.note = `链接已复制 + 分享页已打开 + 客户端已唤起 → 保存到 ${SOURCE_DIR}（浏览器点「下载」最稳）`
          await saveTasks(TASKS_FILE, tasks)
          return sendJson(res, 200, { ...info, task })
        } catch (error) {
          return sendJson(res, 500, { error: String(error?.message ?? error) })
        }
      }
      if (action === 'import' && method === 'POST') {
        try {
          const used = tasks.map((item) => item.cover).filter(Boolean)
          const result = await importTask(task, 0, used, windowEndFor(tasks, task))
          task.status = 'review'
          task.note = `已建项目 ${result.projectId}（${result.materials} 个素材，封面${result.cover ? '已归档' : '未匹配'}），默认 200–300 秒`
          await saveTasks(TASKS_FILE, tasks)
          return sendJson(res, 200, { ...result, task })
        } catch (error) {
          return sendJson(res, 400, { error: String(error?.message ?? error) })
        }
      }
      if (action === 'reset' && method === 'POST') {
        task.status = task.shareUrl ? '待下载' : '缺网盘链接'
        task.note = ''
        await saveTasks(TASKS_FILE, tasks)
        return sendJson(res, 200, { task })
      }
      if (!action && method === 'DELETE') {
        await saveTasks(TASKS_FILE, tasks.filter((item) => item.id !== taskId))
        return sendJson(res, 200, { ok: true })
      }
    }

    // ── 多平台多账号发布页 API (DUAN-13) ──────────────────────────────────
    if (path.startsWith(`${PREFIX}/publish/`)) {
      const sub = path.slice(`${PREFIX}/publish/`.length)
      try {
        if (sub === 'platforms' && method === 'GET') {
          return sendJson(res, 200, { ok: true, platforms: await publishManager.listPlatforms() })
        }
        if (sub === 'traffic-options' && method === 'GET') {
          return sendJson(res, 200, { ok: true, ...publishManager.getTrafficConfigCatalog() })
        }
        if (sub === 'accounts' && method === 'GET') {
          return sendJson(res, 200, { ok: true, accounts: await publishManager.listAccounts(), platforms: await publishManager.listPlatforms() })
        }
        if (sub === 'accounts' && method === 'POST') {
          const body = await readBody(req)
          const account = await publishManager.createAccount(body)
          return sendJson(res, 200, { ok: true, account })
        }
        if (sub.startsWith('accounts/')) {
          const parts = sub.slice('accounts/'.length).split('/').map((s) => decodeURIComponent(s))
          const [accountId, accAction] = parts
          if (!accAction && method === 'PUT') {
            const body = await readBody(req)
            const account = await publishManager.updateAccount(accountId, body)
            return sendJson(res, 200, { ok: true, account })
          }
          if (!accAction && method === 'DELETE') {
            const removeLocalSession = url.searchParams.get('removeLocalSession') === '1'
            return sendJson(res, 200, await publishManager.deleteAccount(accountId, { removeLocalSession }))
          }
          if (accAction === 'auth-check' && method === 'POST') {
            const body = await readBody(req)
            return sendJson(res, 200, await publishManager.checkAccountAuth(accountId, body))
          }
          if (accAction === 'reauthorize' && method === 'POST') {
            const body = await readBody(req)
            return sendJson(res, 200, await publishManager.reauthorizeAccount(accountId, body))
          }
        }
        if (sub.startsWith('project-bundle/')) {
          const parts = sub.slice('project-bundle/'.length).split('/').map((s) => decodeURIComponent(s))
          const [rawPid, bundleAction] = parts
          const pid = slug(rawPid)
          if (!bundleAction && method === 'GET') {
            const proj = await loadProject(pid).catch(() => null)
            if (proj) await backfillProjectTaskMeta(proj)
            return sendJson(res, 200, { ok: true, ...(await publishManager.getProjectBundle(pid)) })
          }
          if (bundleAction === 'confirm-video' && method === 'POST') {
            const body = await readBody(req)
            return sendJson(res, 200, await publishManager.confirmProjectVideo(pid, body))
          }
          if (bundleAction === 'local-cover' && (method === 'POST' || method === 'DELETE')) {
            const baseDir = join(projectDir(pid), 'output')
            const exts = ['.jpg', '.jpeg', '.png', '.webp']
            const clearOldLocalCover = async () => {
              for (const ext of exts) {
                const oldPath = join(baseDir, `publish_cover_local${ext}`)
                if (existsSync(oldPath)) await rm(oldPath, { force: true }).catch(() => null)
              }
            }
            if (method === 'DELETE') {
              await clearOldLocalCover()
              return sendJson(res, 200, { ok: true, reset: true, ...(await publishManager.getProjectBundle(pid)) })
            }
            const body = await readBody(req, 22 * 1024 * 1024)
            const dataUrl = String(body.dataUrl || '').trim()
            const match = /^data:image\/(jpeg|jpg|png|webp);base64,([A-Za-z0-9+/=\s]+)$/i.exec(dataUrl)
            if (!match) {
              return sendJson(res, 400, { ok: false, error: '请选择有效的 JPG、PNG 或 WEBP 图片' })
            }
            const buf = Buffer.from(match[2].replace(/\s+/g, ''), 'base64')
            if (buf.length < 64 || buf.length > 15 * 1024 * 1024) {
              return sendJson(res, 400, { ok: false, error: '封面图片大小须在 15 MB 以内且内容完整' })
            }
            let ext = ''
            if (buf.length > 4 && buf[0] === 0xff && buf[1] === 0xd8) ext = '.jpg'
            else if (buf.length > 8 && buf[0] === 0x89 && buf[1] === 0x50 && buf[2] === 0x4e && buf[3] === 0x47) ext = '.png'
            else if (buf.length > 12 && buf.subarray(0, 4).toString('ascii') === 'RIFF' && buf.subarray(8, 12).toString('ascii') === 'WEBP') ext = '.webp'
            if (!ext) {
              return sendJson(res, 400, { ok: false, error: '文件内容不是有效的 JPG、PNG 或 WEBP 图片' })
            }
            await mkdir(baseDir, { recursive: true })
            await clearOldLocalCover()
            const targetPath = join(baseDir, `publish_cover_local${ext}`)
            const tmpPath = `${targetPath}.${process.pid}.${Date.now()}.tmp`
            await writeFile(tmpPath, buf)
            await rename(tmpPath, targetPath).catch(async () => {
              await writeFile(targetPath, buf)
              await rm(tmpPath, { force: true }).catch(() => null)
            })
            return sendJson(res, 200, { ok: true, uploaded: true, ...(await publishManager.getProjectBundle(pid)) })
          }
        }
        if (sub === 'preflight' && method === 'POST') {
          const body = await readBody(req)
          if (body && body.projectId) {
            const proj = await loadProject(slug(String(body.projectId))).catch(() => null)
            if (proj) await backfillProjectTaskMeta(proj)
          }
          return sendJson(res, 200, await publishManager.prepareConfirmation(body))
        }
        if (sub === 'jobs' && method === 'GET') {
          const projectId = url.searchParams.get('projectId') || ''
          return sendJson(res, 200, { ok: true, jobs: await publishManager.listJobs({ projectId }) })
        }
        if (sub === 'jobs' && method === 'POST') {
          const body = await readBody(req)
          if (body && body.projectId) {
            const proj = await loadProject(slug(String(body.projectId))).catch(() => null)
            if (proj) await backfillProjectTaskMeta(proj)
          }
          const job = await publishManager.createJob(body)
          return sendJson(res, 200, { ok: true, job })
        }
        if (sub.startsWith('jobs/')) {
          const parts = sub.slice('jobs/'.length).split('/').map((s) => decodeURIComponent(s))
          const [jobId, jobAction, itemId, itemAction] = parts
          if (!jobAction && method === 'GET') {
            return sendJson(res, 200, { ok: true, job: await publishManager.getJob(jobId) })
          }
          if (jobAction === 'cancel' && method === 'POST') {
            return sendJson(res, 200, { ok: true, job: await publishManager.cancelJob(jobId) })
          }
          if (jobAction === 'resume' && method === 'POST') {
            const body = await readBody(req)
            return sendJson(res, 200, { ok: true, ...(await publishManager.resumeJob(jobId, body)) })
          }
          if (jobAction === 'items' && itemId && itemAction === 'cancel' && method === 'POST') {
            return sendJson(res, 200, { ok: true, job: await publishManager.cancelItem(jobId, itemId) })
          }
          if (jobAction === 'items' && itemId && itemAction === 'retry' && method === 'POST') {
            const body = await readBody(req)
            return sendJson(res, 200, { ok: true, job: await publishManager.retryItem(jobId, itemId, body) })
          }
          if (jobAction === 'items' && itemId && itemAction === 'duplicate-check' && method === 'POST') {
            const body = await readBody(req)
            return sendJson(res, 200, await publishManager.duplicateCheckItem(jobId, itemId, body))
          }
          if (jobAction === 'items' && itemId && itemAction === 'query-comment' && method === 'POST') {
            const body = await readBody(req)
            return sendJson(res, 200, await publishManager.queryCommentStatus(jobId, itemId, body))
          }
        }
        return sendJson(res, 404, { error: 'unknown publish endpoint' })
      } catch (err) {
        const statusCode = Number(err?.status) || 500
        return sendJson(res, statusCode, { ok: false, error: String(err?.message || err), details: err?.details || undefined })
      }
    }

    // ── 番茄达人中心 · 别名推广 API (DUAN-22) ─────────────────────────────
    if (path.startsWith(`${PREFIX}/fanqie/`)) {
      const sub = path.slice(`${PREFIX}/fanqie/`.length)
      try {
        if (sub === 'state' && method === 'GET') {
          return sendJson(res, 200, await fanqieManager.getState())
        }
        if (sub === 'auth/check' && method === 'POST') {
          return sendJson(res, 200, await fanqieManager.checkAuth())
        }
        if (sub === 'auth/login' && method === 'POST') {
          const body = await readBody(req).catch(() => ({}))
          return sendJson(res, 200, await fanqieManager.startLogin(body))
        }
        if (sub === 'tasks/refresh' && method === 'POST') {
          const body = await readBody(req).catch(() => ({}))
          return sendJson(res, 200, await fanqieManager.refreshTasks(body))
        }
        if (sub === 'tasks/inspect' && method === 'POST') {
          const body = await readBody(req)
          return sendJson(res, 200, await fanqieManager.inspectTask(body))
        }
        if (sub === 'alias/suggest' && method === 'POST') {
          const body = await readBody(req)
          return sendJson(res, 200, await fanqieManager.suggestAliases(body))
        }
        if (sub === 'alias/apply' && method === 'POST') {
          const body = await readBody(req)
          return sendJson(res, 200, await fanqieManager.applyAlias(body))
        }
        if (sub === 'alias/status' && method === 'POST') {
          const body = await readBody(req)
          return sendJson(res, 200, await fanqieManager.queryApplicationStatus(body))
        }
        if (sub === 'downloads/start' && method === 'POST') {
          const body = await readBody(req)
          return sendJson(res, 200, await fanqieManager.downloadMaterials({ ...body, retryFailedOnly: false }))
        }
        if (sub === 'downloads/retry' && method === 'POST') {
          const body = await readBody(req)
          return sendJson(res, 200, await fanqieManager.downloadMaterials({ ...body, retryFailedOnly: true }))
        }
        if (sub === 'projects/import' && method === 'POST') {
          const body = await readBody(req)
          return sendJson(res, 200, await fanqieManager.importToProject(body))
        }
        if (sub === 'open-dir' && method === 'POST') {
          const body = await readBody(req).catch(() => ({}))
          return sendJson(res, 200, await fanqieManager.openDownloadDir(body))
        }
        return sendJson(res, 404, { ok: false, error: 'unknown fanqie endpoint' })
      } catch (err) {
        const statusCode = Number(err?.status) || 500
        return sendJson(res, statusCode, { ok: false, error: String(err?.message || err) })
      }
    }

    if (path === `${PREFIX}/batch` && method === 'POST') {
      const body = await readBody(req)
      return sendJson(res, 200, await createBatch(body))
    }

    if (path === `${PREFIX}/projects` && method === 'GET') {
      return sendJson(res, 200, { projects: await listProjects() })
    }

    if (path === `${PREFIX}/projects` && method === 'POST') {
      const body = await readBody(req)
      const reuse = await reuseExistingProject(String(body.name ?? '未命名项目').slice(0, 60), body.materials ?? [])
      if (reuse) {
        return sendJson(res, 200, { project: reuse, reused: true })
      }
      const id = newProjectId(body.name)
      const now = new Date().toISOString()
      const project = {
        id,
        name: String(body.name ?? '未命名项目').slice(0, 60),
        createdAt: now,
        updatedAt: now,
        lastPhase: 'created',
        // 字幕字号记忆：新项目默认沿用调好的 0.044（1920 画布下约 84 号），
        // 不再被默认值 0.052 重置。
        config: (() => {
          const cfg = body.config ?? {}
          const sub = cfg.subtitle ?? {}
          const keep = sub.ratio === undefined || sub.ratio === null || Number(sub.ratio) === 0.052
          return { ...cfg, subtitle: { ...sub, ratio: keep ? 0.044 : sub.ratio } }
        })(),
        materials: body.materials ?? [],
        artifacts: []
      }
      await saveProject(id, project)
      return sendJson(res, 200, { project })
    }

    if (path.startsWith(`${PREFIX}/projects/`)) {
      const rest = decodeURIComponent(path.slice((PREFIX + '/projects/').length))
      const [rawId, action, ...tail] = rest.split('/')
      const id = slug(rawId)
      const project = await loadProject(id).catch(() => null)
      if (!project) return sendJson(res, 404, { error: 'project not found' })

      if (!action && method === 'GET') {
        await backfillProjectTaskMeta(project)
        return sendJson(res, 200, { project, job: jobs.get(id)?.state ?? null })
      }


    // ── 文案 ↔ 画面对照 / 微调 ────────────────────────────────────────────
    if (action === 'edl' && !tail.length && method === 'GET') {
      const file = join(projectDir(id), 'output', 'edl.json')
      if (!existsSync(file)) return sendJson(res, 404, { ok: false, error: '还没有 EDL，先跑一次匹配' })
      const raw = JSON.parse(await readFile(file, 'utf8'))
      const rows = Array.isArray(raw) ? raw : (raw.edl || [])
      return sendJson(res, 200, {
        ok: true,
        rows: rows.map((row, index) => ({
          index,
          kind: row.kind || '',
          material: String(row.name || basename(String(row.material || ''))),
          path: String(row.material || ''),
          start: Number(row.start || 0),
          duration: Number(row.duration || 0),
          timelineStart: Number(row.timelineStart || 0),
          score: row.alignmentScore === undefined || row.alignmentScore === null ? null : Number(row.alignmentScore),
          text: String(row.text || '').replace(/\n/g, ' ')
        }))
      })
    }
    if (action === 'edl' && !tail.length && method === 'POST') {
      const body = await readBody(req)
      const file = join(projectDir(id), 'output', 'edl.json')
      if (!existsSync(file)) return sendJson(res, 404, { ok: false, error: '还没有 EDL' })
      const raw = JSON.parse(await readFile(file, 'utf8'))
      const rows = Array.isArray(raw) ? raw : (raw.edl || [])
      const index = Number(body.index)
      const delta = Number(body.delta)
      if (!Number.isInteger(index) || !Number.isFinite(delta) || !rows[index]) {
        return sendJson(res, 400, { ok: false, error: 'index/delta 不合法' })
      }
      const row = rows[index]
      const next = Math.max(0, Number(row.start || 0) + delta)
      row.start = Math.round(next * 1000) / 1000
      row.manualShift = true
      await writeFile(file, JSON.stringify(raw, null, 1), 'utf8')
      return sendJson(res, 200, { ok: true, index, start: row.start })
    }

    if (action === 'voice' && !tail.length && method === 'GET') {
      const work = join(projectDir(id), 'work')
      const candidates = ['voice.m4a', 'voice.mp3', 'voice.wav']
      const found = candidates.map((name) => join(work, name)).find((file) => existsSync(file))
      if (!found) return sendJson(res, 404, { ok: false, error: '还没有配音文件（先跑配音阶段）' })
      const info = await stat(found).catch(() => null)
      return sendJson(res, 200, {
        ok: true,
        file: found,
        bytes: info?.size ?? 0,
        url: `${PREFIX}/media?path=${encodeURIComponent(found)}`,
        ttsLines: (await readdir(work).catch(() => [])).filter((name) => /^tts_\d+\.mp3$/.test(name)).length
      })
    }

      if (!action && method === 'DELETE') {
        await withProjectLock(id, () => rm(projectDir(id), { recursive: true, force: true }))
        jobs.delete(id)
        return sendJson(res, 200, { ok: true })
      }
      if (action === 'update' && method === 'POST') {
        const body = await readBody(req)
        const updated = await updateProject(id, (project) => {
          const nextMaterials = Array.isArray(body.materials) ? body.materials : project.materials
          const prevConfig = project.config && typeof project.config === 'object' ? project.config : {}
          let nextConfig = body.config ?? project.config
          if (nextConfig && typeof nextConfig === 'object' && !Array.isArray(nextConfig)) {
            nextConfig = { ...nextConfig }
            for (const keepKey of ['taskRequirements', 'taskId', 'taskTitle']) {
              if (nextConfig[keepKey] === undefined && prevConfig[keepKey] !== undefined) nextConfig[keepKey] = prevConfig[keepKey]
            }
            const hasIncomingOpening = nextConfig.openingMode !== undefined || nextConfig.opening_mode !== undefined
            const hasIncomingHot = nextConfig.hotOpening !== undefined
            const hasIncomingBurst = nextConfig.videoBurstStart !== undefined
            if (!hasIncomingOpening) {
              if (hasIncomingHot && Boolean(nextConfig.hotOpening) !== Boolean(prevConfig.hotOpening)) {
                nextConfig.openingMode = nextConfig.hotOpening ? 'highlight_flashback' : 'off'
              } else if (hasIncomingBurst && Boolean(nextConfig.videoBurstStart) !== Boolean(prevConfig.videoBurstStart)) {
                nextConfig.openingMode = nextConfig.videoBurstStart ? 'highlight_flashback' : 'off'
              } else if (
                prevConfig.openingMode !== undefined ||
                prevConfig.opening_mode !== undefined ||
                prevConfig.hotOpening !== undefined ||
                prevConfig.videoBurstStart !== undefined
              ) {
                nextConfig.openingMode = normalizeOpeningMode(prevConfig, true)
              }
            }
            if (!hasIncomingBurst && prevConfig.videoBurstStart !== undefined) {
              nextConfig.videoBurstStart = prevConfig.videoBurstStart
            }
            const normalizedOpening = normalizeOpeningMode(nextConfig, true)
            nextConfig.openingMode = normalizedOpening
            nextConfig.hotOpening = normalizedOpening === 'highlight_flashback'
          }
          Object.assign(project, { config: nextConfig, materials: nextMaterials, name: body.name ?? project.name })
        })
        return sendJson(res, 200, { project: updated })
      }
      if (action === 'publish') {
        const publishPath = join(projectDir(id), 'output', 'publish.json')
        if (!existsSync(publishPath)) return sendJson(res, 404, { error: '还没有发布文案（先生成脚本）' })
        await backfillProjectTaskMeta(project)
        let publishCopy = JSON.parse(await readFile(publishPath, 'utf8'))
        const req = normalizeTaskRequirements(project.config?.taskRequirements)
        if (req) publishCopy = applyTaskRequirementsToPublishCopy(publishCopy, req)
        return sendJson(res, 200, publishCopy)
      }
      if (action === 'script') {
        const outDir = join(projectDir(id), 'output')
        const reviewPath = join(outDir, 'script_review.json')
        if (method === 'GET') {
          if (!existsSync(reviewPath)) return sendJson(res, 404, { error: '还没生成脚本' })
          return sendJson(res, 200, JSON.parse(await readFile(reviewPath, 'utf8')))
        }
        if (method === 'POST') {
          const body = await readBody(req)
          const lines = (body.lines || []).map((text) => String(text).trim()).filter(Boolean)
          if (!lines.length) return sendJson(res, 400, { error: '脚本为空' })
          const draftPath = join(outDir, 'script_draft.json')
          let oldLines = []
          let previousReview = null
          try {
            oldLines = JSON.parse(await readFile(draftPath, 'utf8')).lines || []
          } catch {}
          if (existsSync(reviewPath)) {
            try {
              previousReview = JSON.parse(await readFile(reviewPath, 'utf8'))
              if (!oldLines.length) oldLines = previousReview.lines || []
            } catch {}
          }
          let pinnedFallback = null
          if (!Array.isArray(previousReview?.orderedLines) || !previousReview.orderedLines.length) {
            const pinnedPath = join(outDir, 'pinned_shots.json')
            if (existsSync(pinnedPath)) {
              try {
                const candidate = JSON.parse(await readFile(pinnedPath, 'utf8'))
                if (!previousReview?.runId || !candidate?.runId || candidate.runId === previousReview.runId) {
                  pinnedFallback = candidate
                }
              } catch {}
            }
          }
          await mkdir(outDir, { recursive: true })
          await writeFile(draftPath, JSON.stringify({ title: body.title ?? previousReview?.title ?? '', lines: oldLines }, null, 1), 'utf8')
          const { payload, orderedMode, linesUnchanged } = mergeSavedScriptReview(previousReview, {
            title: body.title,
            lines,
            targetChars: body.targetChars,
            pinnedFallback
          })
          await writeFile(reviewPath, JSON.stringify(payload, null, 1), 'utf8')
          const changed = diffScript(oldLines, lines)
          const learned = await learnFromScriptEdits(LEARNING_FILE, changed)
          const preservedOrdered = Array.isArray(payload.orderedLines) ? payload.orderedLines : []
          const matchedCount = preservedOrdered.filter((row) => row && !row.edited).length
          const editedLocatorCount = preservedOrdered.filter((row) => row && row.edited && !row.locatorNeedsRematch).length
          const rematchCount = preservedOrdered.filter((row) => row && row.locatorNeedsRematch).length
          return sendJson(res, 200, {
            ok: true,
            changed: changed.length,
            learned,
            orderedMode,
            linesUnchanged,
            orderedCount: preservedOrdered.length,
            locatorsPreserved: matchedCount,
            locatorsEditedKept: editedLocatorCount,
            locatorsNeedsRematch: rematchCount
          })
        }
      }
      if (action === 'publish-douyin' && method === 'POST') {
        const body = await readBody(req)
        const mode = body?.mode === 'publish' ? 'publish' : 'fill'
        const finalPath = join(projectDir(id), 'output', 'final.mp4')
        if (!existsSync(finalPath)) return sendJson(res, 400, { error: '还没有成片，先渲染' })
        const publishPath = join(projectDir(id), 'output', 'publish.json')
        let title = project.name
        let desc = ''
        let topics = ''
        if (existsSync(publishPath)) {
          try {
            const data = JSON.parse(await readFile(publishPath, 'utf8'))
            title = data.title || title
            desc = data.description || ''
            topics = (data.hashtags ?? []).map((tag) => String(tag).replace(/^#/, '')).join(',')
          } catch { /* 文案读不出来就用项目名 */ }
        }
        const publisherDir = join(PKG, 'douyin-publisher')
        const script = join(publisherDir, 'publish_video.py')
        if (!existsSync(script)) return sendJson(res, 404, { error: `找不到发布器：${script}` })
        const python = PYTHON
        // Playwright 的临时目录必须落在工作区内，否则沙箱会 EPERM
        const tmpDir = join(PKG, '.publish-tmp')
        await mkdir(tmpDir, { recursive: true }).catch(() => null)
        const logPath = join(DATA_ROOT, 'publish.log')
        let logFd = null
        try {
          logFd = openSync(logPath, 'a')
        } catch { /* 日志打不开就退回忽略输出 */ }
        // 优先用 3:4 预裁海报（保留剧名文字），没有就退回原始封面图
        const customStdCover = ['.jpg', '.jpeg', '.png', '.webp'].map((ext) => join(projectDir(id), 'output', `cover_custom${ext}`)).find((f) => existsSync(f))
        const cover34 = join(projectDir(id), 'output', 'cover_3x4.jpg')
        const coverPath = customStdCover || (existsSync(cover34) ? cover34 : join(projectDir(id), 'output', 'cover.jpg'))
        const child = spawn(python, [
          script,
          '--file', finalPath,
          '--title', String(title).slice(0, 55),
          '--desc', String(desc).slice(0, 900),
          '--topics', topics,
          '--cover', coverPath,
          '--task', String(project.name || '').slice(0, 30),
          '--mode', mode
        ], {
          cwd: publisherDir,
          env: { ...process.env, TEMP: tmpDir, TMP: tmpDir, PYTHONIOENCODING: 'utf-8' },
          detached: false,
          stdio: ['ignore', logFd ?? 'ignore', logFd ?? 'ignore'],
          windowsHide: false
        })
        child.on('exit', () => {
          if (logFd !== null) {
            try { closeSync(logFd) } catch { /* ignore */ }
            logFd = null
          }
        })
        child.unref()
        return sendJson(res, 200, {
          launched: true,
          legacySingleAccount: true,
          file: finalPath,
          mode,
          stageNote: mode === 'fill'
            ? '已调起原单账号抖音填表窗口（上传+填表，停在发布前人工复核，未自动提交）'
            : '已调起原单账号抖音发布窗口（请留意页面回执）',
          title,
          python,
          log: logPath
        })
      }
      if (action === 'editions' && method === 'GET') {
        try {
          await backfillProjectTaskMeta(project)
          return sendJson(res, 200, { ok: true, ...(await publishManager.getProjectBundle(id)) })
        } catch (err) {
          return sendJson(res, Number(err?.status) || 500, { ok: false, error: String(err?.message || err) })
        }
      }
      if (action === 'cover' && (method === 'POST' || method === 'DELETE')) {
        try {
          const urlObj = new URL(req.url || '/', 'http://127.0.0.1')
          const body = method === 'POST' ? await readBody(req, 22 * 1024 * 1024) : {}
          const rawEd = String((method === 'DELETE' ? urlObj.searchParams.get('edition') : body.edition) || 'standard').trim()
          if (!['standard', 'starmap', 'alias'].includes(rawEd)) {
            return sendJson(res, 400, { ok: false, error: '无效的版本标识' })
          }
          const baseDir = rawEd === 'standard'
            ? join(projectDir(id), 'output')
            : join(projectDir(id), 'output', 'editions', rawEd)
          const exts = ['.jpg', '.jpeg', '.png', '.webp']
          const clearOld = async () => {
            for (const ext of exts) {
              const oldPath = join(baseDir, `cover_custom${ext}`)
              if (existsSync(oldPath)) await rm(oldPath, { force: true }).catch(() => null)
            }
          }
          if (method === 'DELETE' || body.reset === true) {
            await clearOld()
            return sendJson(res, 200, { ok: true, reset: true, edition: rawEd, ...(await publishManager.getProjectBundle(id)) })
          }
          const dataUrl = String(body.dataUrl || '').trim()
          const match = /^data:image\/(jpeg|jpg|png|webp);base64,([A-Za-z0-9+/=\s]+)$/i.exec(dataUrl)
          if (!match) {
            return sendJson(res, 400, { ok: false, error: '请选择有效的 JPG、PNG 或 WEBP 图片' })
          }
          const buf = Buffer.from(match[2].replace(/\s+/g, ''), 'base64')
          if (buf.length < 64 || buf.length > 15 * 1024 * 1024) {
            return sendJson(res, 400, { ok: false, error: '封面图片大小须在 15 MB 以内且内容完整' })
          }
          let ext = ''
          if (buf.length > 4 && buf[0] === 0xff && buf[1] === 0xd8) ext = '.jpg'
          else if (buf.length > 8 && buf[0] === 0x89 && buf[1] === 0x50 && buf[2] === 0x4e && buf[3] === 0x47) ext = '.png'
          else if (buf.length > 12 && buf.subarray(0, 4).toString('ascii') === 'RIFF' && buf.subarray(8, 12).toString('ascii') === 'WEBP') ext = '.webp'
          if (!ext) {
            return sendJson(res, 400, { ok: false, error: '文件内容不是有效的 JPG、PNG 或 WEBP 图片' })
          }
          await mkdir(baseDir, { recursive: true })
          await clearOld()
          const targetPath = join(baseDir, `cover_custom${ext}`)
          const tmpPath = `${targetPath}.${process.pid}.${Date.now()}.tmp`
          await writeFile(tmpPath, buf)
          await rename(tmpPath, targetPath).catch(async () => {
            await writeFile(targetPath, buf)
            await rm(tmpPath, { force: true }).catch(() => null)
          })
          return sendJson(res, 200, { ok: true, custom: true, edition: rawEd, ...(await publishManager.getProjectBundle(id)) })
        } catch (err) {
          const msg = String(err?.message || err)
          return sendJson(res, /body too large/i.test(msg) ? 413 : (Number(err?.status) || 500), { ok: false, error: msg })
        }
      }
      if (action === 'render-editions' && method === 'POST') {
        const body = await readBody(req)
        const runningJob = jobs.get(id)
        if (runningJob?.proc && runningJob.proc.exitCode === null) {
          return sendJson(res, 409, { ok: false, error: '任务正在运行' })
        }
        if (body.config && typeof body.config === 'object') {
          project.config = { ...(project.config || {}), ...body.config }
          project.updatedAt = new Date().toISOString()
          await saveProject(id, project)
        }
        const settings = normalizeEditionSettings(project.config, project.name || '')
        const rawEd = Array.isArray(body.editions)
          ? body.editions.filter((x) => x === 'starmap' || x === 'alias')
          : (settings.editionMode === 'both' ? ['starmap', 'alias'] : (settings.editionMode === 'alias' ? ['alias'] : ['starmap']))
        if (!rawEd.length) {
          return sendJson(res, 400, { ok: false, error: '请选择要导出的版本（星图版、别名分佣版或双版）' })
        }
        if (rawEd.includes('alias')) {
          const check = validateAliasEdition(settings)
          if (!check.ok) {
            return sendJson(res, 400, {
              ok: false,
              error: check.blockers.map((b) => b.message).join('；'),
              blockers: check.blockers
            })
          }
        }
        const { state } = startJob(project, 'render-editions', { DSH_AI_VIDEO_EDITIONS: rawEd.join(',') })
        if (body.sync) {
          await waitJobClose(id)
          if (state.phase === 'failed') {
            return sendJson(res, 500, { ok: false, error: state.error || state.message || '分版导出失败', state })
          }
          return sendJson(res, 200, { ok: true, jobId: id, state, bundle: await publishManager.getProjectBundle(id) })
        }
        return sendJson(res, 200, { ok: true, jobId: id, state })
      }
      if (action === 'export-jianying' && method === 'POST') {
        const runningJob = jobs.get(id)
        if (runningJob?.proc && runningJob.proc.exitCode === null) {
          return sendJson(res, 409, { error: '任务正在运行' })
        }
        const { state } = startJob(project, 'export-jianying')
        return sendJson(res, 200, { jobId: id, state })
      }
      if (action === 'resume' && method === 'POST') {
        const reviewPath = join(projectDir(id), 'output', 'script_review.json')
        if (!existsSync(reviewPath)) {
          const ready = await ensureScriptReview(id)
          if (!ready.ok) return sendJson(res, 400, { ok: false, error: ready.error })
        }
        // 没有对应表就按当前剧本回推一份，保证成片与预览一致
        if (!existsSync(join(projectDir(id), 'output', 'pinned_shots.json'))) {
          const review = await readFile(reviewPath, 'utf8').then((text) => JSON.parse(text)).catch(() => null)
          const runIdForMap = review?.runId
          if (runIdForMap) await writePinnedShots(runIdForMap, id, review?.style || '')
        }
        const runningJob = jobs.get(id)
        if (runningJob?.proc && runningJob.proc.exitCode === null) {
          return sendJson(res, 409, { error: '任务正在运行' })
        }
        const { state } = startJob(project, 'render-from-review')
        return sendJson(res, 200, { jobId: id, state })
      }
      if (action === 'run' && method === 'POST') {
        const body = await readBody(req)
        if (applyingReviews.has(id)) return sendJson(res, 409, { error: '正在确认文案，请稍后再试' })
        const running = jobs.get(id)
        // A stale record can survive an earlier run in the same Host process;
        // only refuse when the tracked child is actually still alive.
        if (running?.proc) {
          const alive = running.proc.exitCode === null && running.proc.signalCode === null
          if (alive) return sendJson(res, 409, { error: '任务正在运行' })
          running.proc = null
        }
        const mode = ['plan', 'review', 'render-from-review', 'rematch', 'render-existing'].includes(body.mode) ? body.mode : 'full'
        if (mode === 'render-from-review') {
          const ready = await ensureScriptReview(id, body, project)
          if (!ready.ok) return sendJson(res, 400, { ok: false, error: ready.error })
          if (reviewJobActive(id) || applyingReviews.has(id)) return sendJson(res, 409, { error: '任务正在运行' })
        }
        // The explicit workflow already wrote its own project. Never replace it with a different tab's form.
        if (mode !== 'render-from-review' || !(body.reviewRunId || body.reviewHash || body.reviewStyle)) {
          if (body.materials) project.materials = body.materials
          if (body.config) project.config = body.config
          project.updatedAt = new Date().toISOString()
          await saveProject(id, project)
        }
        const { state } = startJob(project, mode)
        return sendJson(res, 200, { jobId: id, state })
      }
      if (action === 'status') {
        const job = jobs.get(id)
        if (job) return sendJson(res, 200, { state: job.state })
        try {
          const saved = JSON.parse(await readFile(join(projectDir(id), 'job.json'), 'utf8'))
          return sendJson(res, 200, { state: saved })
        } catch {
          return sendJson(res, 200, {
            state: {
              phase: 'idle',
              progress: 0,
              stage: null,
              message: '未运行',
              log: [],
              artifacts: project.artifacts ?? []
            }
          })
        }
      }
      if (action === 'cancel' && method === 'POST') {
        const job = jobs.get(id)
        if (job?.proc) job.proc.kill()
        return sendJson(res, 200, { ok: true })
      }
      if (action === 'artifact' && tail.length) {
        const relative = tail.join('/')
        const base = projectDir(id)
        const file = containedPath(base, relative)
        if (!file) return sendText(res, 400, 'bad path')
        try {
          const info = await stat(file)
          if (!info.isFile()) throw new Error('not a file')
          res.statusCode = 200
          res.setHeader('content-type', MIME[extname(file).toLowerCase()] ?? 'application/octet-stream')
          res.setHeader('content-length', String(info.size))
          const range = req.headers.range
          if (range && /^bytes=\d*-\d*$/.test(range)) {
            const [startText, endText] = range.slice(6).split('-')
            const start = startText ? Number(startText) : 0
            const end = endText ? Number(endText) : info.size - 1
            res.statusCode = 206
            res.setHeader('content-range', `bytes ${start}-${end}/${info.size}`)
            res.setHeader('content-length', String(end - start + 1))
            createReadStream(file, { start, end }).pipe(res)
            return
          }
          createReadStream(file).pipe(res)
        } catch {
          sendText(res, 404, 'not found')
        }
        return
      }
      return sendJson(res, 404, { error: 'unknown project action' })
    }

    return sendJson(res, 404, { error: 'not found' })
  } catch (error) {
    ctxLogger.error?.('ai-video-commentary route failed', error)
    if (!res.headersSent) sendJson(res, 500, { error: String(error?.message ?? error) })
    else res.end()
  }
}

let ctxLogger = {}

// ── plugin entry ───────────────────────────────────────────────────────────

export function apply(ctx, config) {
  ctxLogger = ctx.logger ?? {}
  const server = ctx.webServer
  if (!server) {
    ctx.logger?.warn?.('ai-video-commentary: webServer unavailable; plugin inactive')
    return
  }
  ctx.effect(
    () => server.register({ kind: 'prefix', path: PREFIX, handler: (req, res) => { void handleApi(req, res) } }),
    'ai-video-commentary: api routes'
  )
  ctx.logger?.info?.(`ai-video-commentary ready (data=${DATA_ROOT}, dist=${DIST})`)
}
