import { readFileSync, renameSync, rmSync, writeFileSync } from 'node:fs'
import { randomUUID } from 'node:crypto'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const PKG_ROOT = dirname(dirname(fileURLToPath(import.meta.url)))
const DEFAULT_CONFIG_FILE = join(PKG_ROOT, 'config.local.json')
const ALLOWED_SOURCES = new Set(['api', 'codex', 'agy', 'workbuddy', 'codebuddy', 'mcode'])
const ALL_SLOTS = ['vision', 'plot', 'copy']

export function resolveConfigFile(file, env = process.env) {
  if (file) return file instanceof URL ? fileURLToPath(file) : String(file)
  if (env.DSH_AI_VIDEO_CONFIG_FILE) return resolve(String(env.DSH_AI_VIDEO_CONFIG_FILE))
  return DEFAULT_CONFIG_FILE
}

export function maskSecret(raw) {
  const s = String(raw || '').trim()
  if (!s) return ''
  if (s.length <= 6) return '••••'
  return s.slice(0, 3) + '••••' + s.slice(-4)
}

export function validateEndpoint(raw, field = 'gateway') {
  const text = String(raw || '').trim()
  if (!text) return ''
  if (/[\r\n]/.test(text)) throw new Error(field + ' 必须为单行字符串')
  let url
  try { url = new URL(text) } catch {}
  const local = url && ['localhost', '127.0.0.1', '[::1]'].includes(url.hostname)
  if (!url || url.username || url.password || url.search || url.hash ||
      !(url.protocol === 'https:' || (local && url.protocol === 'http:'))) {
    throw new Error(field + ' 请填 HTTPS 地址或本机 HTTP 地址，不要带账号、参数或密钥')
  }
  const clean = url.href.replace(/\/+$/, '')
  if (field === 'gateway' && /\/(chat\/completions|models)$/i.test(clean)) {
    throw new Error('gateway 只填基础地址，去掉 /chat/completions 或 /models')
  }
  return clean
}

function normalizeCustomModel(item) {
  if (!item || typeof item !== 'object') return null
  let source = String(item.source || '').trim().toLowerCase()
  const rawId = String(item.id || '').trim()
  let model = String(item.model || '').trim()
  if (!source) {
    if (/^cli:/i.test(rawId)) {
      const rest = rawId.slice(4)
      const slash = rest.indexOf('/')
      source = slash > 0 ? rest.slice(0, slash).toLowerCase() : 'api'
      if (!model && slash > 0) model = rest.slice(slash + 1).trim()
    } else {
      source = 'api'
    }
  }
  if (source === 'codebuddy') source = 'workbuddy'
  if (!ALLOWED_SOURCES.has(source)) throw new Error('不支持的模型来源：' + source)
  if (!model) {
    if (source === 'api') model = rawId
    else if (/^cli:/i.test(rawId) && rawId.includes('/')) model = rawId.slice(rawId.indexOf('/') + 1).trim()
  }
  if (!model || /[\r\n]/.test(model)) throw new Error('模型 ID 不能为空且必须为单行字符串')
  const isCli = source !== 'api'
  if (isCli && !/^[a-zA-Z0-9][a-zA-Z0-9_.:/-]*$/.test(model)) {
    throw new Error('CLI 模型名包含非法字符：' + model)
  }
  const id = isCli ? `cli:${source}/${model}` : (rawId || model)
  if (/[\r\n]/.test(id)) throw new Error('模型标识必须为单行字符串')
  const label = String(item.label || '').trim()
  const gateway = isCli ? '' : validateEndpoint(item.gateway || '', 'gateway')
  const apiKey = isCli ? '' : String(item.apiKey || '').trim()
  if (/[\r\n]/.test(apiKey)) throw new Error('apiKey 必须为单行字符串')
  const rawSlots = Array.isArray(item.slots) && item.slots.length ? item.slots : (isCli ? ['plot', 'copy'] : ALL_SLOTS)
  const slots = [...new Set(rawSlots.map(s => String(s || '').trim()).filter(s => ALL_SLOTS.includes(s) && (!isCli || s !== 'vision')))]
  if (!slots.length) slots.push('plot', 'copy')
  return { id, label: label || model, source, model, gateway, apiKey, slots }
}

function readRawConfig(filePath) {
  try {
    const parsed = JSON.parse(readFileSync(filePath, 'utf8').replace(/^\uFEFF/, ''))
    if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) throw new Error()
    return parsed
  } catch (err) {
    if (err.code === 'ENOENT') return {}
    throw new Error('config.local.json 格式错误，请按 config.example.json 填写并保存为 UTF-8')
  }
}

// Keep credentials on the host. Never return this object to the page or save it in a project.
export function loadConfig(file, env = process.env) {
  const configFile = resolveConfigFile(file, env)
  const saved = readRawConfig(configFile)
  function value(name, field) {
    const item = env['DSH_AI_VIDEO_' + name] ?? saved[field] ?? ''
    if (typeof item !== 'string' || /[\r\n]/.test(item)) throw new Error(field + ' 必须为单行字符串')
    return item.trim()
  }
  const gateway = validateEndpoint(value('GATEWAY', 'gateway'), 'gateway')
  // An environment override must never forward a saved key to a different provider.
  const key = env.DSH_AI_VIDEO_GATEWAY !== undefined && env.DSH_AI_VIDEO_GATEWAY_KEY === undefined
    ? '' : value('GATEWAY_KEY', 'gatewayKey')
  if (!gateway && key) throw new Error('请同时设置 gateway 和 gatewayKey')
  const allowLocalCli = env.DSH_AI_VIDEO_ALLOW_CLI !== undefined
    ? env.DSH_AI_VIDEO_ALLOW_CLI === '1' : saved.allowLocalCli === true
  const defaults = {
    vision: value('VISION_MODEL', 'visionModel'),
    plot: value('PLOT_MODEL', 'plotModel'),
    copy: value(env.DSH_AI_VIDEO_TEXT_MODEL !== undefined ? 'TEXT_MODEL' : 'COPY_MODEL', 'copyModel')
  }
  for (const [slot, id] of Object.entries(defaults)) {
    if (/^cli:/i.test(id) && (!allowLocalCli || slot === 'vision')) {
      throw new Error('CLI 仅用于剧情和脚本，需显式设置 allowLocalCli 为 true')
    }
  }
  const asr = validateEndpoint(value('ASR_URL', 'asrUrl'), 'asrUrl') || 'http://127.0.0.1:7860'
  const rawModels = Array.isArray(saved.customModels) ? saved.customModels : []
  const customModels = []
  const seen = new Set()
  for (const row of rawModels) {
    try {
      const entry = normalizeCustomModel(row)
      if (entry && !seen.has(entry.id)) {
        seen.add(entry.id)
        customModels.push(entry)
      }
    } catch {
      /* ignore malformed legacy row */
    }
  }
  return { configFile, gateway, key, defaults, asr, allowLocalCli, customModels }
}

export function sanitizeConfigForClient(cfg) {
  return {
    configFile: cfg.configFile,
    gateway: cfg.gateway,
    hasGatewayKey: Boolean(cfg.key),
    gatewayKeyMask: maskSecret(cfg.key),
    defaults: { ...cfg.defaults },
    allowLocalCli: Boolean(cfg.allowLocalCli),
    asrUrl: cfg.asr,
    customModels: (cfg.customModels || []).map((m) => ({
      id: m.id,
      label: m.label,
      source: m.source,
      model: m.model,
      gateway: m.gateway || '',
      hasKey: Boolean(m.apiKey),
      keyMask: maskSecret(m.apiKey),
      slots: [...m.slots]
    }))
  }
}

export function saveConfigUpdate(payload = {}, file, env = process.env) {
  const configFile = resolveConfigFile(file, env)
  const saved = readRawConfig(configFile)
  const next = { ...saved }
  const action = String(payload.action || 'update').trim()

  if (action === 'toggle_cli') {
    next.allowLocalCli = Boolean(payload.allowLocalCli)
  } else if (action === 'save_gateway' || action === 'update') {
    if (payload.gateway !== undefined) {
      next.gateway = validateEndpoint(payload.gateway, 'gateway')
    }
    if (payload.clearGatewayKey) {
      next.gatewayKey = ''
    } else if (typeof payload.gatewayKey === 'string' && payload.gatewayKey.trim()) {
      const k = payload.gatewayKey.trim()
      if (/[\r\n]/.test(k)) throw new Error('gatewayKey 必须为单行字符串')
      next.gatewayKey = k
    }
    if (payload.allowLocalCli !== undefined) {
      next.allowLocalCli = Boolean(payload.allowLocalCli)
    }
    if (payload.visionModel !== undefined) next.visionModel = String(payload.visionModel || '').trim()
    if (payload.plotModel !== undefined) next.plotModel = String(payload.plotModel || '').trim()
    if (payload.copyModel !== undefined) next.copyModel = String(payload.copyModel || '').trim()
  } else if (action === 'add_model') {
    const incoming = payload.entry || payload
    const normalized = normalizeCustomModel(incoming)
    if (!normalized) throw new Error('模型参数无效')
    const isCli = normalized.source !== 'api'
    if (isCli) {
      next.allowLocalCli = true
    } else {
      const effectiveGw = normalized.gateway || validateEndpoint(next.gateway || '', 'gateway')
      if (!effectiveGw) throw new Error('请填写 API 接口地址（gateway）')
      // If no global gateway is configured yet, also adopt it as global gateway so /models works nicely.
      if (!next.gateway && normalized.gateway) {
        next.gateway = normalized.gateway
        if (!next.gatewayKey && normalized.apiKey) next.gatewayKey = normalized.apiKey
      }
    }
    const existing = Array.isArray(next.customModels) ? next.customModels.slice() : []
    const idx = existing.findIndex((row) => row && row.id === normalized.id)
    if (idx >= 0) {
      // Preserve existing per-model apiKey if user left apiKey blank when editing.
      const prevKey = String(existing[idx].apiKey || '')
      if (!normalized.apiKey && !incoming.clearApiKey && prevKey) {
        normalized.apiKey = prevKey
      }
      existing[idx] = normalized
    } else {
      existing.push(normalized)
    }
    next.customModels = existing
    if (payload.applyToSlots) {
      for (const slot of normalized.slots) {
        if (slot === 'vision' && !isCli) next.visionModel = normalized.id
        if (slot === 'plot') next.plotModel = normalized.id
        if (slot === 'copy') next.copyModel = normalized.id
      }
    }
  } else if (action === 'delete_model') {
    const targetId = String(payload.id || '').trim()
    if (!targetId) throw new Error('缺少要删除的模型 ID')
    const existing = Array.isArray(next.customModels) ? next.customModels : []
    next.customModels = existing.filter((row) => row && row.id !== targetId)
    for (const field of ['visionModel', 'plotModel', 'copyModel']) {
      if (next[field] === targetId) next[field] = ''
    }
  } else {
    throw new Error('未知操作：' + action)
  }

  // Validate full resulting config (using empty env so we validate the saved file itself)
  const validated = loadConfig(configFile, { DSH_AI_VIDEO_CONFIG_FILE: configFile })
  void validated

  const tmpFile = `${configFile}.${randomUUID()}.tmp`
  try {
    writeFileSync(tmpFile, JSON.stringify(next, null, 2) + '\n', 'utf8')
    // Validate the temp file before swapping it into place
    const checked = loadConfig(tmpFile, {})
    renameSync(tmpFile, configFile)
    return { ...checked, configFile }
  } catch (err) {
    try { rmSync(tmpFile, { force: true }) } catch {}
    throw err
  }
}
