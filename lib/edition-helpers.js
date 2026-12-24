// Dual-edition & alias commission helpers shared between publish-manager.js and dsh/index.js (DUAN-20).
// Kept 100% deterministic with pipeline/editions.py so configHash matches byte-for-byte.

import { createHash } from 'node:crypto'

export const ALLOWED_EDITION_MODES = new Set(['standard', 'starmap', 'alias', 'both'])
export const ALLOWED_ALIAS_STATUSES = new Set(['approved', 'missing', 'expired', 'mismatch'])

const EPISODE_SUFFIXES = [
  /[\s\-_·—–]*(?:[（(\[【]\s*)?第?\s*\d{1,4}\s*(?:[-–—~至到]\s*\d{1,4}\s*)?[集话期回部季](?:\s*[）)\]】])?\s*$/,
  /[\s\-_·—–]*[（(\[【]\s*\d{1,4}\s*[-–—~至到]\s*\d{1,4}\s*[）)\]】]\s*$/,
  /(?:EP|Ep|ep|E)\s*\d{1,4}(?:\s*[-–—~]\s*\d{1,4})?\s*$/,
  /[\s\-_·—–]+\d{1,10}(?:\s*[-–—~至到]\s*\d{1,10})*(?:\s*[\-_·—–]\s*\d{1,10})*\s*$/
]

export const TITLE_SEARCH_CMD_RE = /(?:打开红果.{0,6}搜|去红果.{0,4}搜|红果.{0,4}搜索|搜索【|搜【|评论区置顶看|看置顶评论|口令码)/i

export function stripEpisodeSuffix(raw) {
  let s = String(raw || '').replace(/[《》]/g, '').trim()
  if (!s) return ''
  s = s.replace(/-[0-9a-z]{6,10}$/, '').trim()
  while (true) {
    const before = s
    for (const pattern of EPISODE_SUFFIXES) {
      s = s.replace(pattern, '').trim()
    }
    s = s.replace(/^[\s\-_·—–~]+|[\s\-_·—–~]+$/g, '')
    if (s === before) break
  }
  return s
}

export function wrapBookTitle(raw) {
  const cleaned = stripEpisodeSuffix(raw)
  return cleaned ? `《${cleaned}》` : ''
}

export function normalizeEditionSettings(config, fallbackDramaTitle = '') {
  const cfg = config && typeof config === 'object' ? config : {}
  const rawMode = String(cfg.editionMode || 'standard').trim().toLowerCase()
  const editionMode = ALLOWED_EDITION_MODES.has(rawMode) ? rawMode : 'standard'

  const rawInternal = String(
    cfg.internalDramaTitle ||
    cfg.starmapConfig?.dramaTitle ||
    cfg.dramaTitle ||
    fallbackDramaTitle ||
    cfg.title ||
    ''
  ).trim()
  const internalDramaTitle = stripEpisodeSuffix(rawInternal)

  const rawSm = cfg.starmapConfig && typeof cfg.starmapConfig === 'object' ? cfg.starmapConfig : {}
  const smDrama = stripEpisodeSuffix(String(rawSm.dramaTitle || '').trim()) || internalDramaTitle
  const starmapConfig = {
    dramaTitle: smDrama,
    taskName: String(rawSm.taskName || cfg.starmapTaskName || '').trim().slice(0, 80),
    commercialDeclaration: String(
      rawSm.commercialDeclaration || '本视频含星图官方短剧推广内容，部分内容由 AI 辅助生成'
    ).trim().slice(0, 160),
    copyrightNotice: String(
      rawSm.copyrightNotice || '使用巨量星图官方授权短剧素材制作'
    ).trim().slice(0, 160)
  }

  const rawAl = cfg.aliasConfig && typeof cfg.aliasConfig === 'object' ? cfg.aliasConfig : {}
  const aliasName = stripEpisodeSuffix(String(rawAl.aliasName || '').trim()).slice(0, 40)
  const rawStatus = String(rawAl.aliasStatus || (aliasName ? 'approved' : 'missing')).trim().toLowerCase()
  const aliasStatus = ALLOWED_ALIAS_STATUSES.has(rawStatus) ? rawStatus : 'missing'
  const allowedPlatforms = Array.isArray(rawAl.allowedPlatforms) && rawAl.allowedPlatforms.length
    ? rawAl.allowedPlatforms.map((p) => String(p || '').trim().toLowerCase()).filter(Boolean)
    : ['douyin']

  const aliasConfig = {
    taskId: String(rawAl.taskId || '').trim().slice(0, 60),
    taskName: String(rawAl.taskName || '').trim().slice(0, 80),
    aliasName,
    aliasStatus,
    taskAuthorized: !!rawAl.taskAuthorized,
    allowedPlatforms: allowedPlatforms.length ? allowedPlatforms : ['douyin'],
    allEpisodesFreeVerified: !!rawAl.allEpisodesFreeVerified,
    freeEvidence: String(rawAl.freeEvidence || '').trim().slice(0, 160),
    completedVerified: !!rawAl.completedVerified,
    completedEvidence: String(rawAl.completedEvidence || '').trim().slice(0, 160),
    platformAllowsStatusBadge: rawAl.platformAllowsStatusBadge !== undefined ? !!rawAl.platformAllowsStatusBadge : true,
    promoTitle: String(rawAl.promoTitle || '').trim().slice(0, 55),
    commentTemplate: String(rawAl.commentTemplate || '').trim().slice(0, 220),
    commercialDeclaration: String(
      rawAl.commercialDeclaration || '商业推广 · 内容由 AI 辅助生成（请按平台要求勾选商业/AI声明）'
    ).trim().slice(0, 160),
    copyrightNotice: String(
      rawAl.copyrightNotice || '使用番茄达人中心授权素材制作，版权归原著作权方所有'
    ).trim().slice(0, 160)
  }

  return {
    editionMode,
    internalDramaTitle,
    starmapConfig,
    aliasConfig
  }
}

export function resolveLeftPromoBadge(aliasCfg) {
  const freeChecked = !!aliasCfg?.allEpisodesFreeVerified
  const freeEv = String(aliasCfg?.freeEvidence || '').trim()
  const freeOk = freeChecked && !!freeEv

  const completedChecked = !!aliasCfg?.completedVerified
  const completedEv = String(aliasCfg?.completedEvidence || '').trim()
  const completedOk = completedChecked && !!completedEv

  const platformOk = aliasCfg?.platformAllowsStatusBadge !== undefined ? !!aliasCfg.platformAllowsStatusBadge : true
  const warnings = []
  if (!platformOk) {
    warnings.push('当前平台或任务不允许画面状态贴字，已自动移除左侧「免费看全集【已完结】」贴字。')
    return { text: '', freeVerified: freeOk, completedVerified: completedOk, platformAllowed: false, warnings }
  }
  const parts = []
  if (freeOk) {
    parts.push('免费看全集')
  } else {
    warnings.push(
      freeChecked && !freeEv
        ? '已勾选「全集免费」但未填写核实依据，已去掉「免费看全集」避免未经证实的宣传。'
        : '「全集免费」未核实，已去掉「免费看全集」表述。'
    )
  }
  if (completedOk) {
    parts.push('【已完结】')
  } else {
    warnings.push(
      completedChecked && !completedEv
        ? '已勾选「已完结」但未填写核实依据，已去掉「【已完结】」避免未经证实的宣传。'
        : '「已完结」未核实，已去掉「【已完结】」表述。'
    )
  }
  return {
    text: parts.join(''),
    freeVerified: freeOk,
    completedVerified: completedOk,
    platformAllowed: true,
    warnings
  }
}

export function detectRealTitleLeak(texts, internalDramaTitle) {
  const realClean = stripEpisodeSuffix(internalDramaTitle)
  if (!realClean || realClean.length < 2) return []
  const list = Array.isArray(texts) ? texts : [texts]
  for (const raw of list) {
    if (String(raw || '').includes(realClean)) return [realClean]
  }
  return []
}

export function validateAliasEdition(settings) {
  const aliasCfg = settings.aliasConfig
  const internalTitle = settings.internalDramaTitle
  const aliasName = aliasCfg.aliasName
  const status = aliasCfg.aliasStatus
  const blockers = []
  const warnings = []

  if (!aliasName || status === 'missing') {
    blockers.push({ code: 'alias_missing', message: '别名缺失：请填写任务核准入库的专属别名（阻止使用分佣版，绝不自动回退到真实剧名）。' })
  } else if (status === 'expired') {
    blockers.push({ code: 'alias_expired', message: `别名「${aliasName}」已失效或任务已下架，阻止错用。` })
  } else if (status === 'mismatch') {
    blockers.push({ code: 'alias_task_mismatch', message: `别名「${aliasName}」与绑定任务不符，阻止错用。` })
  } else if (status !== 'approved') {
    blockers.push({ code: 'alias_unapproved', message: `别名状态「${status}」未获准使用。` })
  }

  if (aliasName && internalTitle && aliasName.toLowerCase() === internalTitle.toLowerCase()) {
    blockers.push({ code: 'alias_equals_real_title', message: `对外别名不得直接使用内部真实剧名「${internalTitle}」，请填写获准的区分别名。` })
  }

  if (!aliasCfg.taskId && !aliasCfg.taskName) {
    blockers.push({ code: 'alias_task_unbound', message: '分佣版必须绑定对应的推广任务（任务编号或任务名称）。' })
  }

  const badge = resolveLeftPromoBadge(aliasCfg)
  warnings.push(...badge.warnings)

  if (aliasCfg.promoTitle) {
    if (TITLE_SEARCH_CMD_RE.test(aliasCfg.promoTitle)) {
      blockers.push({ code: 'title_contains_search_cmd', message: '分佣标题禁止硬加搜索指令，请改为追剧感受文案。' })
    }
    if (internalTitle && detectRealTitleLeak(aliasCfg.promoTitle, internalTitle).length) {
      blockers.push({ code: 'real_title_leak_in_title', message: `分佣标题包含内部真实剧名「${internalTitle}」。` })
    }
  }
  if (aliasCfg.commentTemplate && internalTitle && detectRealTitleLeak(aliasCfg.commentTemplate, internalTitle).length) {
    blockers.push({ code: 'real_title_leak_in_comment', message: `号主评论模板包含内部真实剧名「${internalTitle}」。` })
  }

  return { ok: blockers.length === 0, blockers, warnings, badge }
}

function stableJsonStringify(obj) {
  if (Array.isArray(obj)) return `[${obj.map(stableJsonStringify).join(', ')}]`
  if (obj && typeof obj === 'object') {
    const keys = Object.keys(obj).sort()
    return `{${keys.map((k) => `${JSON.stringify(k)}: ${stableJsonStringify(obj[k])}`).join(', ')}}`
  }
  return JSON.stringify(obj)
}

export function computeEditionConfigHash(settings, editionKey) {
  let payload
  if (editionKey === 'starmap') {
    // 仅对真正写入成片画面的字段（顶部《剧名》）做失效哈希；
    // taskName（星图挂载关键词）/ 商业声明 / 版权说明仅用于发布元数据，修改不应使已生成的成片失效或迫使重渲。
    payload = {
      edition: 'starmap',
      dramaTitle: settings.starmapConfig.dramaTitle
    }
  } else if (editionKey === 'alias') {
    const al = settings.aliasConfig
    const badge = resolveLeftPromoBadge(al)
    payload = {
      edition: 'alias',
      internalDramaTitle: settings.internalDramaTitle,
      taskId: al.taskId,
      taskName: al.taskName,
      aliasName: al.aliasName,
      aliasStatus: al.aliasStatus,
      taskAuthorized: al.taskAuthorized,
      badgeText: badge.text,
      freeVerified: badge.freeVerified,
      completedVerified: badge.completedVerified,
      platformAllowed: badge.platformAllowed,
      promoTitle: al.promoTitle,
      commentTemplate: al.commentTemplate,
      commercialDeclaration: al.commercialDeclaration,
      copyrightNotice: al.copyrightNotice
    }
  } else {
    payload = {
      edition: 'standard',
      dramaTitle: settings.internalDramaTitle
    }
  }
  return createHash('sha256').update(stableJsonStringify(payload), 'utf8').digest('hex').slice(0, 16)
}

export function buildDefaultAliasTitle(aliasCfg, badge) {
  if (aliasCfg?.promoTitle) return aliasCfg.promoTitle
  if (badge?.freeVerified && badge?.completedVerified) return '一口气追到大结局，这反转太过瘾了！'
  if (badge?.completedVerified) return '一口气追到大结局，这反转太过瘾了！'
  if (badge?.freeVerified) return '免费追剧太上头，这反转太过瘾了！'
  return '一口气追到高能反转处，这剧情太过瘾了！'
}

export function buildDefaultAliasComment(aliasName, badge, customTemplate = '') {
  const cleanAlias = stripEpisodeSuffix(aliasName)
  if (!cleanAlias) return ''
  const custom = String(customTemplate || '').trim()
  if (custom) {
    return custom.replace(/【别名名称】/g, `【${cleanAlias}】`).replace(/\{别名名称\}/g, cleanAlias)
  }
  // Overhauled comment method (DUAN-12): primary pinned comment is concise keyword + rose,
  // followed by replies (text split / image / acrostic) configured in trafficOptions.
  return `${cleanAlias}🌹`
}

/** 规范化星图任务发布要求（来自 starmap_market.py 识别结果或任务存储）。 */
export function normalizeTaskRequirements(raw) {
  const obj = raw && typeof raw === 'object' ? raw : {}
  const topics = []
  const seenTopics = new Set()
  for (const item of Array.isArray(obj.topics) ? obj.topics : []) {
    const topic = String(item || '').replace(/^[#＃]+/, '').trim().slice(0, 40)
    const key = topic.toLowerCase()
    if (!topic || seenTopics.has(key)) continue
    seenTopics.add(key)
    topics.push(topic)
    if (topics.length >= 10) break
  }
  const mentions = []
  const seenMentions = new Set()
  for (const item of Array.isArray(obj.mentions) ? obj.mentions : []) {
    const mention = String(item || '').replace(/^[@＠]+/, '').trim().slice(0, 40)
    const key = mention.toLowerCase()
    if (!mention || seenMentions.has(key)) continue
    seenMentions.add(key)
    mentions.push(mention)
    if (mentions.length >= 10) break
  }
  const items = (Array.isArray(obj.items) ? obj.items : [])
    .map((it) => {
      const label = String(it?.label || '').trim().slice(0, 40)
      const content = String(it?.content || '').trim().replace(/\s+/g, ' ').slice(0, 400)
      if (!content) return null
      return { label: label || '发布要求', content, required: !!it?.required }
    })
    .filter(Boolean)
    .slice(0, 16)
  const summary = String(obj.summary || '').trim() || [
    topics.length ? `话题 ${topics.map((t) => `#${t}`).join(' ')}` : '',
    mentions.length ? `提及 ${mentions.map((m) => `@${m}`).join(' ')}` : ''
  ].filter(Boolean).join('；')
  if (!topics.length && !mentions.length && !items.length) return null
  return { topics, mentions, items, summary }
}

/** 发布时把星图任务发布要求自动合并到星图路线的话题/描述（返回新增项用于提示与回执）。 */
export function mergeTaskRequirementsForPublish({ promotionType, hashtags, description, requirements }) {
  const baseTags = Array.isArray(hashtags)
    ? hashtags.map((t) => String(t || '').replace(/^[#＃]+/, '').trim()).filter(Boolean)
    : []
  const out = {
    hashtags: [...baseTags],
    description: String(description || ''),
    mentions: [],
    applied: { topics: [], mentions: [] }
  }
  const req = normalizeTaskRequirements(requirements)
  if (promotionType !== 'starmap' || !req) return out
  if (req.topics.length) {
    const existing = new Set(out.hashtags.map((t) => t.toLowerCase()))
    out.applied.topics = req.topics.filter((t) => !existing.has(t.toLowerCase()))
    const merged = [...req.topics, ...out.hashtags]
    const dedup = []
    const seen = new Set()
    for (const topic of merged) {
      const key = topic.toLowerCase()
      if (!key || seen.has(key)) continue
      seen.add(key)
      dedup.push(topic)
    }
    out.hashtags = dedup.slice(0, Math.max(10, req.topics.length))
  }
  if (req.mentions.length) {
    const desc = out.description
    const missing = req.mentions.filter((m) => !desc.includes(`@${m}`))
    if (missing.length) {
      const suffix = missing.map((m) => `@${m}`).join(' ')
      const base = desc.slice(0, Math.max(0, 900 - suffix.length - 1)).trim()
      out.description = [base, suffix].filter(Boolean).join(' ').replace(/\s+/g, ' ').trim().slice(0, 900)
      out.applied.mentions = missing
    }
    out.mentions = req.mentions
  }
  return out
}


/** 把星图任务发布要求合并进发布文案（title/description/hashtags/text），用于发布文案文件与界面展示同步。 */
export function applyTaskRequirementsToPublishCopy(publish, requirements) {
  const out = publish && typeof publish === 'object' ? { ...publish } : {}
  const req = normalizeTaskRequirements(requirements)
  if (!req) return out
  const rawTags = Array.isArray(out.hashtags)
    ? out.hashtags.map((t) => String(t || '').trim()).filter(Boolean)
    : []
  const existing = new Set(rawTags.map((t) => t.replace(/^[#＃]+/, '').toLowerCase()))
  const reqTags = []
  for (const topic of req.topics) {
    const key = topic.toLowerCase()
    if (!existing.has(key)) {
      reqTags.push(`#${topic}`)
      existing.add(key)
    }
  }
  const mergedTags = []
  const seen = new Set()
  for (const tag of [...reqTags, ...rawTags]) {
    const clean = String(tag || '').replace(/^[#＃]+/, '').trim()
    const key = clean.toLowerCase()
    if (!clean || seen.has(key)) continue
    seen.add(key)
    mergedTags.push(`#${clean}`)
  }
  if (mergedTags.length) out.hashtags = mergedTags
  let description = String(out.description || '').trim()
  const missingMentions = req.mentions.filter((m) => !description.includes(`@${m}`))
  if (missingMentions.length) {
    const suffix = missingMentions.map((m) => `@${m}`).join(' ')
    const base = description.slice(0, Math.max(0, 900 - suffix.length - 1)).trim()
    description = [base, suffix].filter(Boolean).join(' ')
    out.description = description
  }
  if (req.mentions.length) out.mentions = req.mentions
  const title = String(out.title || '')
  if ('text' in out || title || description || mergedTags.length) {
    out.text = `${title}\n\n${description} ${mergedTags.join(' ')}`.trim()
  }
  out.titleChars = title.length
  out.descChars = description.length
  return out
}
