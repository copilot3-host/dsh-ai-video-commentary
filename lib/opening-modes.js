// Single source of truth for narration opening modes (JS host/UI side, DUAN-40).
// Kept 100% aligned with pipeline/opening_modes.py so config normalization,
// legacy compatibility, precedence, and hints match across UI, API, and Python.

export const OPENING_MODE_OFF = 'off'
export const OPENING_MODE_HIGHLIGHT = 'highlight_flashback'
export const OPENING_MODE_SUMMARY = 'summary_hook'

export const OPENING_MODES = [
  {
    id: OPENING_MODE_HIGHLIGHT,
    name: '高光原片开头（原声高光 + 倒叙补前因）',
    shortName: '高光原片开头',
    desc: '跨全部已选集综合对白、画面与剧情挑出最有槽点/反差的原声高光，播完原声后接 1–2 句倒叙补前因，再顺叙正文（不漏前情、不复播该段）。'
  },
  {
    id: OPENING_MODE_SUMMARY,
    name: '总结式开头（第三人称爽文开场，直接配音）',
    shortName: '总结式开头',
    desc: '0 秒直接配音，用第三人称短剧爽文节奏 2–3 句点破困境与反差回报并留悬念，再顺接正文（无额外原声预告，不改后文口吻、穿插密度与时长）。'
  },
  {
    id: OPENING_MODE_OFF,
    name: '关（不加额外片头）',
    shortName: '关',
    desc: '不额外插入原声高光或总结式开场，直接按所选写作手法与文案口吻进入正文。'
  }
]

const MODE_ALIASES = {
  off: OPENING_MODE_OFF,
  none: OPENING_MODE_OFF,
  close: OPENING_MODE_OFF,
  closed: OPENING_MODE_OFF,
  false: OPENING_MODE_OFF,
  '0': OPENING_MODE_OFF,
  '关': OPENING_MODE_OFF,
  highlight_flashback: OPENING_MODE_HIGHLIGHT,
  highlight: OPENING_MODE_HIGHLIGHT,
  original_highlight: OPENING_MODE_HIGHLIGHT,
  original_opening: OPENING_MODE_HIGHLIGHT,
  teaser_flashback: OPENING_MODE_HIGHLIGHT,
  '高光原片开头': OPENING_MODE_HIGHLIGHT,
  '高光原声开头': OPENING_MODE_HIGHLIGHT,
  summary_hook: OPENING_MODE_SUMMARY,
  summary: OPENING_MODE_SUMMARY,
  summary_opening: OPENING_MODE_SUMMARY,
  shuangwen_summary: OPENING_MODE_SUMMARY,
  '总结式开头': OPENING_MODE_SUMMARY
}

export function normalizeOpeningMode(input, fallbackHotOpening = true) {
  if (input && typeof input === 'object') {
    const raw = String(input.openingMode ?? input.opening_mode ?? '').trim().toLowerCase()
    if (raw && MODE_ALIASES[raw]) return MODE_ALIASES[raw]
    if (input.hotOpening !== undefined && input.hotOpening !== null) {
      return input.hotOpening ? OPENING_MODE_HIGHLIGHT : OPENING_MODE_OFF
    }
    if (input.videoBurstStart !== undefined && input.videoBurstStart !== null) {
      return input.videoBurstStart ? OPENING_MODE_HIGHLIGHT : OPENING_MODE_OFF
    }
    return fallbackHotOpening ? OPENING_MODE_HIGHLIGHT : OPENING_MODE_OFF
  }
  const raw = String(input ?? '').trim().toLowerCase()
  if (raw && MODE_ALIASES[raw]) return MODE_ALIASES[raw]
  return fallbackHotOpening ? OPENING_MODE_HIGHLIGHT : OPENING_MODE_OFF
}

export function resolveOpeningPolicy(config) {
  const cfg = config && typeof config === 'object' ? config : {}
  const hasExplicit = Boolean(String(cfg.openingMode ?? cfg.opening_mode ?? '').trim())
  const requestedMode = normalizeOpeningMode(cfg, true)
  const timelineMode = String(cfg.timelineMode || 'normal').trim().toLowerCase()
  let narrationMode = String(cfg.narrationMode || '').trim().toLowerCase()
  if (!narrationMode) {
    const legacyNarrate = String(cfg.narrateMode || '').trim().toLowerCase()
    narrationMode = legacyNarrate === 'fragment' ? 'insert' : (legacyNarrate === 'full' ? 'full' : 'insert')
  }
  const lockedScript = Boolean(String(cfg.lockedScript || '').trim()) || String(cfg.sourceMode || '').trim().toLowerCase() === 'custom'
  const writingStyle = String(cfg.writingStyle || 'drama_viral').trim()

  let effectiveMode = requestedMode
  let blockedBy = ''
  let notice = ''
  let isWarning = false

  if (timelineMode === 'source_locked') {
    effectiveMode = OPENING_MODE_OFF
    if (requestedMode !== OPENING_MODE_OFF) {
      blockedBy = 'timelineMode=source_locked'
      notice = '当前为「固定时长（单素材）」，片头模式自动按「关」处理（保留你的选择，切回「普通」后恢复）。'
      isWarning = true
    }
  } else if (requestedMode === OPENING_MODE_HIGHLIGHT && narrationMode === 'full') {
    effectiveMode = OPENING_MODE_OFF
    blockedBy = 'narrationMode=full'
    notice = '当前为「全解说（0% 原声）」，无法插入「高光原片开头」原声片段；切回「原片穿插」即可生效，或改选「总结式开头」（全解说可用）。'
    isWarning = true
  } else if (requestedMode === OPENING_MODE_HIGHLIGHT) {
    notice = writingStyle === 'highlight_flashback'
      ? '高光原片开头已与写作手法「高光倒叙」协同：原声高光 + 1–2 句倒叙补前因即作为开场，不会生成两次开头。'
      : '跨全部已选集综合对白、画面与剧情挑选最有槽点/反差的原声高光，播完接 1–2 句倒叙补前因，再顺叙正文（不漏前情、不复播该段）。'
  } else if (requestedMode === OPENING_MODE_SUMMARY) {
    notice = writingStyle === 'highlight_flashback'
      ? '0 秒直接配音，用 2–3 句第三人称爽文总结开场留悬念，正文顺接展开（不会再起第二次头），不改后文口吻、原片穿插密度与时长。'
      : '0 秒直接配音，用第三人称短剧爽文节奏 2–3 句先讲困境与出人意料的选择/回报并留悬念，再顺接正文（无额外原声预告，不改后文口吻、穿插密度与时长）。'
  } else {
    notice = '已关闭额外片头：不插入原声高光或总结式开场，直接从第一集顺叙进入正文。'
  }

  if (lockedScript && requestedMode === OPENING_MODE_SUMMARY && !blockedBy) {
    notice += '（当前为自定义/锁定稿：已确认文字不会被改写，如需重新生成总结式开场旁白请走自动写稿/重跑第 6 步。）'
  }

  return {
    requestedMode,
    effectiveMode,
    allowOriginalTeaser: effectiveMode === OPENING_MODE_HIGHLIGHT,
    allowSummaryOpening: effectiveMode === OPENING_MODE_SUMMARY,
    hotOpeningCompat: requestedMode === OPENING_MODE_HIGHLIGHT,
    hasExplicitOpeningMode: hasExplicit,
    blockedBy,
    notice,
    isWarning
  }
}
