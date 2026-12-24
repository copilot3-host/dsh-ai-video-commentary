// New multi-select traffic diversion options (DUAN-12 overhaul).
// Replaces legacy single hard-sell comment ("打开红果，搜索【别名名称】...") with 5 multi-selectable methods:
//   1. 合集引流 (collection)                — default ON
//   2. 评论区引流 - 文字引流法 (comment.text) — default ON
//   3. 评论区引流 - 图片引流法 (comment.image) — default OFF (5 selectable tutorial-style sticker images)
//   4. 评论区引流 - 藏头诗引流法 (comment.acrostic) — default OFF
//   5. 标题引流 (titleTopic, pure #红果短剧)  — default ON

import { existsSync } from 'node:fs'
import { join } from 'node:path'
import { stripEpisodeSuffix } from './edition-helpers.js'

export const DEFAULT_TITLE_TOPIC = '红果短剧'

// Tutorial rule (00:55): Topic MUST be pure platform name (e.g. #红果短剧), NEVER directive like #来红果短剧看
export const DIRECTIVE_TOPIC_RE = /(?:^来.+看$|去.+看|去.+搜|打开.+搜|来.+搜|看全集|搜别名|搜索)/i

export const TRAFFIC_IMAGE_CATALOG = [
  {
    id: 'hongguo-sticker-1',
    name: '萌娃指路款',
    styleTag: '视频同款萌系',
    description: 'Q版萌娃笑指红果短剧图标，还原教学视频表情包风格',
    filename: 'hongguo-sticker-1.png',
    relativeUrl: 'assets/traffic-images/hongguo-sticker-1.png'
  },
  {
    id: 'hongguo-sticker-2',
    name: '橘猫举牌款',
    styleTag: '软萌吸睛',
    description: '圆润胖橘猫捧出红果短剧图标，评论区点击率高',
    filename: 'hongguo-sticker-2.png',
    relativeUrl: 'assets/traffic-images/hongguo-sticker-2.png'
  },
  {
    id: 'hongguo-sticker-3',
    name: '柴犬安利款',
    styleTag: '元气比赞',
    description: '墨镜柴犬竖大拇指安利，搭配醒目红果短剧徽章',
    filename: 'hongguo-sticker-3.png',
    relativeUrl: 'assets/traffic-images/hongguo-sticker-3.png'
  },
  {
    id: 'hongguo-sticker-4',
    name: '兔兔追剧款',
    styleTag: '温馨追剧',
    description: '抱爆米花小白兔追剧贴纸，温暖清新不突兀',
    filename: 'hongguo-sticker-4.png',
    relativeUrl: 'assets/traffic-images/hongguo-sticker-4.png'
  },
  {
    id: 'hongguo-sticker-5',
    name: '熊猫吃瓜款',
    styleTag: '搞笑种草',
    description: '吃瓜Q版小熊猫推荐款式，轻松幽默贴合评论氛围',
    filename: 'hongguo-sticker-5.png',
    relativeUrl: 'assets/traffic-images/hongguo-sticker-5.png'
  }
]

export const TEXT_REPLY_PRESETS = {
  homophone: {
    id: 'homophone',
    label: '谐音/表情拆字版（防吞）',
    lines: ['红🌹🌹🌹', '🍎🌹🌹🌹', '短🌹🌹🌹', '剧🌹🌹🌹']
  },
  plain: {
    id: 'plain',
    label: '纯单字+小花版',
    lines: ['红🌹🌹🌹', '果🌹🌹🌹', '短🌹🌹🌹', '剧🌹🌹🌹']
  }
}

export const ACROSTIC_PRESETS = {
  poetic: {
    id: 'poetic',
    label: '追剧诗意版（竖读红果短剧）',
    text: [
      '🌹藏头诗🌹',
      '🌹红尘好剧竖着读🌹',
      '🌹果然精彩停不下🌹',
      '🌹短剧反转真过瘾🌹',
      '🌹剧情高能直冲结局🌹'
    ].join('\n')
  },
  classic: {
    id: 'classic',
    label: '教学视频同款直白版',
    text: [
      '🌹藏头诗🌹',
      '🌹红聪明的人都是竖着读🌹',
      '🌹果聪明的人都是竖着读🌹',
      '🌹短聪明的人都是竖着读🌹',
      '🌹剧聪明的人都是竖着读🌹'
    ].join('\n')
  }
}

export function listTrafficImages(pkgDir = '') {
  return TRAFFIC_IMAGE_CATALOG.map((img) => {
    const filePath = pkgDir ? join(pkgDir, 'dist', 'assets', 'traffic-images', img.filename) : ''
    return {
      ...img,
      exists: filePath ? existsSync(filePath) : true,
      filePath: filePath || undefined
    }
  })
}

export function resolveTrafficImage(imageId, pkgDir = '') {
  const found = TRAFFIC_IMAGE_CATALOG.find((x) => x.id === imageId) || TRAFFIC_IMAGE_CATALOG[0]
  const filePath = pkgDir ? join(pkgDir, 'dist', 'assets', 'traffic-images', found.filename) : ''
  return {
    ...found,
    filePath,
    exists: filePath ? existsSync(filePath) : false
  }
}

export function buildDefaultKeywordComment(aliasName) {
  const clean = stripEpisodeSuffix(aliasName)
  return clean ? `${clean}🌹` : ''
}

export function buildDefaultTrafficOptions(aliasName = '') {
  const cleanAlias = stripEpisodeSuffix(aliasName)
  return {
    collection: {
      enabled: true,
      name: cleanAlias ? `${cleanAlias}` : '',
      description: cleanAlias ? `《${cleanAlias}》精彩合集，持续更新中` : ''
    },
    comment: {
      enabled: true,
      pinEnabled: true,
      keywordText: buildDefaultKeywordComment(cleanAlias),
      methods: {
        text: true,
        image: false,
        acrostic: false
      },
      textStyle: 'homophone',
      textReplies: [...TEXT_REPLY_PRESETS.homophone.lines],
      imageId: TRAFFIC_IMAGE_CATALOG[0].id,
      acrosticPreset: 'poetic',
      acrosticText: ACROSTIC_PRESETS.poetic.text
    },
    titleTopic: {
      enabled: true,
      topic: DEFAULT_TITLE_TOPIC
    }
  }
}

export function summarizeTrafficOptions(opts) {
  if (!opts) return '未启用引流'
  const parts = []
  if (opts.collection?.enabled) {
    parts.push(opts.collection.name ? `合集引流（${opts.collection.name}）` : '合集引流')
  }
  const cMethods = opts.comment?.methods || {}
  if (opts.comment?.enabled) {
    const subs = []
    if (cMethods.text) subs.push('文字引流')
    if (cMethods.image) {
      const img = TRAFFIC_IMAGE_CATALOG.find((x) => x.id === opts.comment.imageId) || TRAFFIC_IMAGE_CATALOG[0]
      subs.push(`图片引流(${img.name})`)
    }
    if (cMethods.acrostic) subs.push('藏头诗引流')
    if (subs.length) {
      parts.push(`评论区[${subs.join('+')}]`)
    } else if (opts.comment.keywordText) {
      parts.push('评论区[仅关键词置顶]')
    }
  }
  if (opts.titleTopic?.enabled) {
    const tag = String(opts.titleTopic.topic || DEFAULT_TITLE_TOPIC).replace(/^#+/, '').trim() || DEFAULT_TITLE_TOPIC
    parts.push(`标题引流(#${tag})`)
  }
  return parts.length ? parts.join(' + ') : '未启用引流'
}

export function normalizeTrafficOptions(raw, { aliasName = '', pkgDir = '', fallbackCommentPlan = null } = {}) {
  const defaults = buildDefaultTrafficOptions(aliasName)
  const src = raw && typeof raw === 'object' ? raw : {}
  const hasExplicit = Boolean(raw && typeof raw === 'object' && (
    src.collection !== undefined ||
    src.comment !== undefined ||
    src.titleTopic !== undefined
  ))

  // Legacy compatibility: if caller only passed old commentPlan with enabled=false and no trafficOptions,
  // respect comment disabled while keeping defaults for collection/titleTopic unless explicitly set.
  const rawCol = src.collection && typeof src.collection === 'object' ? src.collection : {}
  const colEnabled = rawCol.enabled !== undefined ? !!rawCol.enabled : (hasExplicit ? false : defaults.collection.enabled)
  const colName = String(rawCol.name !== undefined && rawCol.name !== '' ? rawCol.name : defaults.collection.name).trim().slice(0, 40)
  const colDesc = String(rawCol.description !== undefined ? rawCol.description : defaults.collection.description).trim().slice(0, 140)

  const rawCmt = src.comment && typeof src.comment === 'object' ? src.comment : {}
  const rawMethods = rawCmt.methods && typeof rawCmt.methods === 'object' ? rawCmt.methods : {}

  let methodText
  let methodImage
  let methodAcrostic
  if (src.comment !== undefined) {
    methodText = rawMethods.text !== undefined ? !!rawMethods.text : (rawCmt.enabled === false ? false : defaults.comment.methods.text)
    methodImage = rawMethods.image !== undefined ? !!rawMethods.image : false
    methodAcrostic = rawMethods.acrostic !== undefined ? !!rawMethods.acrostic : false
  } else if (fallbackCommentPlan && typeof fallbackCommentPlan === 'object' && fallbackCommentPlan.enabled !== undefined) {
    methodText = !!fallbackCommentPlan.enabled
    methodImage = false
    methodAcrostic = false
  } else {
    methodText = defaults.comment.methods.text
    methodImage = defaults.comment.methods.image
    methodAcrostic = defaults.comment.methods.acrostic
  }

  const anySubMethod = methodText || methodImage || methodAcrostic
  const cmtEnabled = rawCmt.enabled !== undefined
    ? (!!rawCmt.enabled && (anySubMethod || Boolean(String(rawCmt.keywordText || '').trim())))
    : (fallbackCommentPlan?.enabled !== undefined ? !!fallbackCommentPlan.enabled : anySubMethod)

  const pinEnabled = rawCmt.pinEnabled !== undefined
    ? !!rawCmt.pinEnabled
    : (fallbackCommentPlan?.pinEnabled !== undefined ? !!fallbackCommentPlan.pinEnabled : cmtEnabled)

  const rawKeyword = rawCmt.keywordText !== undefined && rawCmt.keywordText !== ''
    ? rawCmt.keywordText
    : (fallbackCommentPlan?.text && !hasExplicit ? fallbackCommentPlan.text : defaults.comment.keywordText)
  const keywordText = String(rawKeyword || '').trim().slice(0, 120)

  const textStyle = rawCmt.textStyle === 'plain' ? 'plain' : 'homophone'
  const presetLines = TEXT_REPLY_PRESETS[textStyle].lines
  const rawLines = Array.isArray(rawCmt.textReplies)
    ? rawCmt.textReplies
    : (typeof rawCmt.textReplies === 'string' ? rawCmt.textReplies.split(/\r?\n/) : presetLines)
  const textReplies = rawLines
    .map((s) => String(s || '').trim())
    .filter(Boolean)
    .slice(0, 8)

  const imgInfo = resolveTrafficImage(rawCmt.imageId || defaults.comment.imageId, pkgDir)

  const acrosticPreset = rawCmt.acrosticPreset === 'classic' ? 'classic' : 'poetic'
  const acrosticText = String(
    rawCmt.acrosticText !== undefined && rawCmt.acrosticText !== ''
      ? rawCmt.acrosticText
      : ACROSTIC_PRESETS[acrosticPreset].text
  ).trim().slice(0, 320)

  const rawTopic = src.titleTopic && typeof src.titleTopic === 'object' ? src.titleTopic : {}
  const topicEnabled = rawTopic.enabled !== undefined
    ? !!rawTopic.enabled
    : (hasExplicit ? false : defaults.titleTopic.enabled)
  const cleanTopic = String(rawTopic.topic !== undefined && rawTopic.topic !== '' ? rawTopic.topic : DEFAULT_TITLE_TOPIC)
    .replace(/^#+/, '')
    .trim()
    .slice(0, 24)

  const normalized = {
    collection: {
      enabled: colEnabled,
      name: colName,
      description: colDesc
    },
    comment: {
      enabled: cmtEnabled,
      pinEnabled: cmtEnabled && pinEnabled,
      keywordText,
      methods: {
        text: cmtEnabled && methodText,
        image: cmtEnabled && methodImage,
        acrostic: cmtEnabled && methodAcrostic
      },
      textStyle,
      textReplies: textReplies.length ? textReplies : [...presetLines],
      imageId: imgInfo.id,
      imageName: imgInfo.name,
      imageRelativeUrl: imgInfo.relativeUrl,
      imagePath: imgInfo.filePath,
      imageExists: imgInfo.exists,
      acrosticPreset,
      acrosticText
    },
    titleTopic: {
      enabled: topicEnabled,
      topic: cleanTopic || DEFAULT_TITLE_TOPIC
    }
  }
  normalized.summary = summarizeTrafficOptions(normalized)
  return normalized
}

export function validateTrafficOptions(opts, { internalDramaTitle = '' } = {}) {
  const blockers = []
  const warnings = []

  if (opts.titleTopic?.enabled) {
    const topic = String(opts.titleTopic.topic || '').replace(/^#+/, '').trim()
    if (!topic) {
      blockers.push({ code: 'title_topic_empty', message: '已开启「标题引流」，请填写平台名称话题（默认 #红果短剧）' })
    } else if (DIRECTIVE_TOPIC_RE.test(topic)) {
      blockers.push({
        code: 'title_topic_directive',
        message: `标题引流话题「#${topic}」包含引导指令，按教学规范仅可写纯平台名话题（如 #红果短剧，不能写成 #来红果短剧看）`
      })
    }
  }

  if (opts.collection?.enabled && !opts.collection.name) {
    warnings.push('已开启「合集引流」但未填合集名称，将默认以任务别名作为合集标题')
  }

  if (opts.comment?.enabled) {
    if (!opts.comment.keywordText) {
      blockers.push({ code: 'comment_keyword_required', message: '已开启「评论区引流」，请填写关键词主评论（默认为别名名称，如「凤鸣长安🌹」）' })
    }
    if (opts.comment.methods?.text && (!opts.comment.textReplies || !opts.comment.textReplies.length)) {
      blockers.push({ code: 'comment_text_replies_empty', message: '已开启「文字引流法」，请至少填写一条拆字回复内容' })
    }
    if (opts.comment.methods?.image && !opts.comment.imageExists) {
      blockers.push({ code: 'comment_image_missing', message: `已开启「图片引流法」，但所选引流图（${opts.comment.imageName || opts.comment.imageId}）文件缺失` })
    }
    if (opts.comment.methods?.acrostic && !opts.comment.acrosticText) {
      blockers.push({ code: 'comment_acrostic_empty', message: '已开启「藏头诗引流法」，请填写藏头诗回复正文' })
    }
  }

  const realClean = stripEpisodeSuffix(internalDramaTitle)
  if (realClean && realClean.length >= 2) {
    const checkList = [
      opts.collection?.enabled ? opts.collection.name : '',
      opts.collection?.enabled ? opts.collection.description : '',
      opts.comment?.enabled ? opts.comment.keywordText : '',
      opts.comment?.enabled && opts.comment.methods?.text ? (opts.comment.textReplies || []).join('\n') : '',
      opts.comment?.enabled && opts.comment.methods?.acrostic ? opts.comment.acrosticText : '',
      opts.titleTopic?.enabled ? opts.titleTopic.topic : ''
    ]
    if (checkList.some((s) => String(s || '').includes(realClean))) {
      blockers.push({
        code: 'real_title_leak_in_traffic',
        message: `引流配置（合集/评论/话题）检测到内部真实剧名「${realClean}」，请改用获准别名后再发布`
      })
    }
  }

  return { ok: blockers.length === 0, blockers, warnings }
}
