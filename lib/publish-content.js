// Platform-specific publish content builders (Douyin alias vs WeChat Channels alias).
// Shared single source of truth for publish-manager preflight/job creation.

import { stripEpisodeSuffix } from './edition-helpers.js'

export const DOUYIN_ALIAS_LEAD_TOPIC = '红果短剧'

const CATEGORY_TAG_MAP = {
  家庭伦理: '家庭伦理短剧',
  家长里短: '家长里短',
  乡村: '乡村短剧',
  群像: '群像短剧',
  都市: '都市短剧',
  古装: '古装短剧',
  甜宠: '甜宠短剧',
  逆袭: '逆袭短剧',
  复仇: '复仇短剧',
  虐恋: '虐恋短剧',
  悬疑: '悬疑短剧',
  穿越: '穿越短剧',
  重生: '重生短剧',
  战神: '战神短剧',
  玄幻: '玄幻短剧',
  言情: '言情短剧',
  霸总: '霸总短剧',
  神医: '神医短剧',
  萌宝: '萌宝短剧',
  年代: '年代短剧',
  职场: '职场短剧',
  婆媳: '婆媳关系',
  婆媳关系: '婆媳关系',
  智斗婆婆: '智斗婆婆',
  修仙: '修仙',
  仙侠: '修仙',
  鬼怪: '恐怖故事',
  恐怖: '恐怖故事',
  惊悚: '恐怖故事',
  灵异: '恐怖故事',
  民间故事: '民间故事',
  民间: '民间故事',
  漫剧: '漫剧'
}

const GENERIC_CATEGORY_SKIP = new Set(['短剧', '剧情', '电视剧', '短视频', '其他', '全部'])

function normalizeCategories(raw) {
  const list = Array.isArray(raw)
    ? raw
    : (typeof raw === 'string' ? raw.split(/[|｜,，、/\s]+/) : [])
  return list
    .map((c) => String(c || '').replace(/^#+/, '').trim())
    .filter(Boolean)
}

export function cleanAliasName(raw) {
  return stripEpisodeSuffix(String(raw || '').replace(/[《》]/g, '').trim()).slice(0, 40)
}

export function buildCategoryDramaTags(categories, { limit = 3 } = {}) {
  const out = []
  const seen = new Set()
  for (const cat of normalizeCategories(categories)) {
    if (GENERIC_CATEGORY_SKIP.has(cat)) continue
    let tag = CATEGORY_TAG_MAP[cat] || ''
    if (!tag) {
      if (/短剧|剧$/.test(cat)) tag = cat
      else if (cat.length >= 2 && cat.length <= 6) tag = `${cat}短剧`
    }
    if (!tag) continue
    const key = tag.toLowerCase()
    if (seen.has(key)) continue
    seen.add(key)
    out.push(tag)
    if (out.length >= limit) break
  }
  return out
}

function dedupeTags(list) {
  const out = []
  const seen = new Set()
  for (const raw of list) {
    const tag = String(raw || '').replace(/^#+/, '').trim()
    if (!tag) continue
    const key = tag.toLowerCase()
    if (seen.has(key)) continue
    seen.add(key)
    out.push(tag)
  }
  return out
}

/**
 * 抖音分佣模式发文内容：
 * - 主标题固定为《别名名称》
 * - 副标题（作品描述）只放标签
 * - 第一个标签固定 #红果短剧，其余为短剧/短剧类型相关标签
 */
export function buildDouyinAliasContent({ aliasName, categories } = {}) {
  const alias = cleanAliasName(aliasName)
  const title = alias ? `《${alias}》` : ''
  const tags = dedupeTags([
    DOUYIN_ALIAS_LEAD_TOPIC,
    '短剧',
    '短剧推荐',
    ...buildCategoryDramaTags(categories, { limit: 3 })
  ])
  const tagsText = tags.map((t) => `#${t}`).join(' ')
  return {
    scheme: 'douyin_alias',
    platform: 'douyin',
    aliasName: alias,
    title,
    shortTitle: title,
    description: tagsText,
    hashtags: tags,
    tagsText,
    leadTag: DOUYIN_ALIAS_LEAD_TOPIC
  }
}

export function buildChannelsShortTitle(aliasName) {
  const alias = cleanAliasName(aliasName)
  if (!alias) return ''
  let chars = [...alias]
  let title = `《${chars.join('')}》`
  if ([...title].length > 16) {
    chars = chars.slice(0, 14)
    title = `《${chars.join('')}》`
  }
  if ([...title].length < 6) {
    title = `${title}短剧`
  }
  return [...title].slice(0, 16).join('')
}

/**
 * 微信视频号分佣模式独立发布内容（贴合视频号发布页：视频描述 + 短标题）：
 * - 短标题：《别名名称》（6~16 字）
 * - 视频描述：《别名名称》+ 追剧钩子 + 商业/AI 声明 + 短剧/类型标签
 * - 不自动写入 #红果短剧 等视频号站外导流敏感词（避免触发平台审核与自动拦截）
 */
export function buildChannelsAliasContent({ aliasName, hook = '', categories, declaration = '' } = {}) {
  const alias = cleanAliasName(aliasName)
  const shortTitle = buildChannelsShortTitle(alias)
  const hookClean = String(hook || '').replace(/\s+/g, ' ').trim().slice(0, 60)
  const declClean = String(declaration || '').replace(/\s+/g, ' ').trim() || '商业推广 · 内容由AI辅助生成'
  const tags = dedupeTags([
    '短剧',
    '短剧推荐',
    ...buildCategoryDramaTags(categories, { limit: 3 })
  ]).filter((t) => !/红果|番茄/.test(t))
  const tagsText = tags.map((t) => `#${t}`).join(' ')
  const lines = []
  if (alias) {
    lines.push(hookClean ? `《${alias}》 ${hookClean}` : `《${alias}》`)
  } else if (hookClean) {
    lines.push(hookClean)
  }
  if (declClean) lines.push(declClean)
  if (tagsText) lines.push(tagsText)
  const description = lines.join('\n').slice(0, 900)
  return {
    scheme: 'channels_alias',
    platform: 'channels',
    aliasName: alias,
    title: shortTitle,
    shortTitle,
    description,
    hashtags: tags,
    tagsText,
    hook: hookClean,
    declaration: declClean
  }
}

export function buildPlatformContentFor({ platform, promotionType, aliasName, categories, hook, declaration }) {
  if (promotionType !== 'alias') return null
  if (platform === 'douyin') return buildDouyinAliasContent({ aliasName, categories })
  if (platform === 'channels') return buildChannelsAliasContent({ aliasName, hook, categories, declaration })
  return null
}
