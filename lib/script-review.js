// 脚本预览的 diff + 易错点沉淀（Host 半）。
// 独立成模块便于离线测试：node --test 或直接 import 跑。
import { mkdir, readFile, writeFile } from 'node:fs/promises'
import { dirname } from 'node:path'

export const LEARNING_TIPS = {
  subject: '相邻句不要重复同一个主语；同一个人连续出现时省掉主语、动词起句，不写「XX说」',
  fact: '谁做了什么、房车存款归谁，一律以剧情硬事实为准；拿不准就写被动句',
  number: '数字只能用素材里真实出现的，不许换成约数或自己编',
  length: '单句控制在 20 字以内，太长就在逗号处拆开',
  oral: '多用口语推进词（当场/转头/下一秒/结果），少用书面连接词',
  term: '禁止「男主/女主/男配/女配」这类剧本术语，用身份称呼或姓名',
  other: '按人工改后的说法写，别再退回旧表达'
}

export function classifyEdit(before, after) {
  const a = String(before || '')
  const b = String(after || '')
  if (/(男主|女主|男配|女配|男二|女二|反派|配角)/.test(a)) return 'term'
  if (/^[\u4e00-\u9fa5]{2,6}(说|道)[，,：:]/.test(a.trim()) || /(说|道)[，,：:]/.test(a)) return 'subject'
  if (/\d|[两三四五六七八九]|万|千/.test(a)) return 'number'
  if (Math.abs(a.length - b.length) >= 8) return 'length'
  if (/(丈夫|妻子|前男友|前女友|房东|总裁|老板|爸|妈|儿子|女儿)/.test(a)) return 'fact'
  if (/(当场|转头|直接|硬|下一秒|结果)/.test(b)) return 'oral'
  return 'other'
}

// LCS 对齐，只把「变了的那几句」配对；长度不一致也能对齐
export function diffScript(oldLines, newLines) {
  const n = oldLines.length
  const m = newLines.length
  const dp = Array.from({ length: n + 1 }, () => new Uint16Array(m + 1))
  for (let i = n - 1; i >= 0; i -= 1) {
    for (let j = m - 1; j >= 0; j -= 1) {
      dp[i][j] = oldLines[i] === newLines[j]
        ? dp[i + 1][j + 1] + 1
        : Math.max(dp[i + 1][j], dp[i][j + 1])
    }
  }
  const pairs = []
  let bufOld = []
  let bufNew = []
  const flush = () => {
    if (!bufOld.length && !bufNew.length) return
    pairs.push({ before: bufOld.join(' ').trim(), after: bufNew.join(' ').trim() })
    bufOld = []
    bufNew = []
  }
  let i = 0
  let j = 0
  while (i < n && j < m) {
    if (oldLines[i] === newLines[j]) {
      flush()
      i += 1
      j += 1
    } else if (dp[i + 1][j] >= dp[i][j + 1]) {
      bufOld.push(oldLines[i])
      i += 1
    } else {
      bufNew.push(newLines[j])
      j += 1
    }
  }
  while (i < n) { bufOld.push(oldLines[i]); i += 1 }
  while (j < m) { bufNew.push(newLines[j]); j += 1 }
  flush()
  return pairs.filter((pair) => pair.before || pair.after)
}

export async function learnFromScriptEdits(file, pairs) {
  if (!pairs.length) return []
  let data = { rules: [] }
  try {
    data = JSON.parse(await readFile(file, 'utf8'))
  } catch {}
  const rules = new Map((data.rules || []).map((rule) => [rule.bucket, rule]))
  const touched = []
  for (const pair of pairs) {
    const bucket = classifyEdit(pair.before, pair.after)
    const rule = rules.get(bucket) || {
      bucket, tip: LEARNING_TIPS[bucket], count: 0, examples: []
    }
    rule.count += 1
    if (rule.examples.length < 3 && !rule.examples.some((ex) => ex.before === pair.before)) {
      rule.examples.push({ before: pair.before.slice(0, 90), after: pair.after.slice(0, 90) })
    }
    rules.set(bucket, rule)
    touched.push({ bucket, tip: rule.tip, before: pair.before.slice(0, 60), after: pair.after.slice(0, 60) })
  }
  const payload = {
    rules: [...rules.values()].sort((a, b) => b.count - a.count).slice(0, 10),
    updatedAt: new Date().toISOString()
  }
  await mkdir(dirname(file), { recursive: true })
  await writeFile(file, JSON.stringify(payload, null, 1), 'utf8')
  return touched
}

function normLineText(text) {
  return String(text || '').trim()
}

function finiteNumber(value, fallback = 0) {
  const num = Number(value)
  return Number.isFinite(num) ? num : fallback
}

// 从 pinned_shots.json 恢复逐句定位表（仅作旧版/受损 script_review.json 缺少 orderedLines 时的兜底）
export function orderedLinesFromPinned(pinned) {
  const rows = Array.isArray(pinned?.rows) ? pinned.rows : []
  if (!rows.length) return []
  const result = []
  for (const row of rows) {
    if (!row || typeof row !== 'object') continue
    const text = normLineText(row.text)
    const rawPath = String(row.epName || row.path || '').trim()
    const source = rawPath.split(/[\\/]/).pop() || ''
    const episode = Math.max(1, Math.round(finiteNumber(row.episode, 1)))
    const time = Math.max(0, finiteNumber(row.t, 0))
    if (!text || !source) continue
    const entry = { source, episode, time, text }
    if (row.beat) entry.cue = String(row.beat)
    if (row.shotRole) entry.role = String(row.shotRole)
    if (row.frameFrom === 'manual') {
      entry.shot = { source, episode, time, role: 'manual', cue: String(row.beat || '') }
    }
    result.push(entry)
  }
  return result
}

function entryTime(entry) {
  if (!entry || typeof entry !== 'object') return 0
  if (entry.shot && Number.isFinite(Number(entry.shot.time))) return Math.max(0, Number(entry.shot.time))
  return Math.max(0, finiteNumber(entry.time, 0))
}

function buildInterpolatedEntry(text, prevEntry, nextEntry, ratio = 0.5) {
  const clamped = Math.max(0, Math.min(1, ratio))
  if (prevEntry && nextEntry && prevEntry.source === nextEntry.source) {
    const t0 = entryTime(prevEntry)
    const t1 = Math.max(t0, entryTime(nextEntry))
    const time = Number((t0 + (t1 - t0) * clamped).toFixed(3))
    return {
      source: prevEntry.source,
      episode: prevEntry.episode,
      time,
      text,
      edited: true,
      locatorNeedsRematch: true,
      locatorSource: 'interpolated-insert'
    }
  }
  const base = prevEntry || nextEntry
  if (!base) {
    return { text, edited: true, locatorNeedsRematch: true, locatorSource: 'unanchored-insert' }
  }
  return {
    source: base.source,
    episode: base.episode,
    time: Number(entryTime(base).toFixed(3)),
    text,
    edited: true,
    locatorNeedsRematch: true,
    locatorSource: prevEntry ? 'neighbor-prev-insert' : 'neighbor-next-insert'
  }
}

// 用 LCS 对齐旧 orderedLines 与新 lines：
// - 未改句：原样保留全部定位字段（source / episode / time / at / cue / shot / openingRole）
// - 1 对 1 修改句：保留原定位，仅更新 text 并标记 edited=true
// - 新增/拆分句：在相邻锚点之间插值并标记 locatorNeedsRematch=true（绝不清空整表）
// - 删除句：移除对应条目
export function reconcileOrderedLines(oldOrdered, newLines) {
  const oldRows = Array.isArray(oldOrdered)
    ? oldOrdered.filter((row) => row && typeof row === 'object' && row.source && Number.isFinite(Number(row.time)))
    : []
  const cleanedNew = (Array.isArray(newLines) ? newLines : []).map(normLineText).filter(Boolean)
  if (!oldRows.length || !cleanedNew.length) return []

  const oldTexts = oldRows.map((row) => normLineText(row.text))
  const n = oldTexts.length
  const m = cleanedNew.length
  const dp = Array.from({ length: n + 1 }, () => new Uint16Array(m + 1))
  for (let i = n - 1; i >= 0; i -= 1) {
    for (let j = m - 1; j >= 0; j -= 1) {
      dp[i][j] = oldTexts[i] === cleanedNew[j]
        ? dp[i + 1][j + 1] + 1
        : Math.max(dp[i + 1][j], dp[i][j + 1])
    }
  }

  // 生成操作序列：match / hunk
  const ops = []
  let i = 0
  let j = 0
  let oldBuf = []
  let newBuf = []
  const flushHunk = () => {
    if (!oldBuf.length && !newBuf.length) return
    ops.push({ type: 'hunk', oldIdx: oldBuf, newIdx: newBuf })
    oldBuf = []
    newBuf = []
  }
  while (i < n && j < m) {
    if (oldTexts[i] === cleanedNew[j]) {
      flushHunk()
      ops.push({ type: 'match', oldI: i, newJ: j })
      i += 1
      j += 1
    } else if (dp[i + 1][j] >= dp[i][j + 1]) {
      oldBuf.push(i)
      i += 1
    } else {
      newBuf.push(j)
      j += 1
    }
  }
  while (i < n) { oldBuf.push(i); i += 1 }
  while (j < m) { newBuf.push(j); j += 1 }
  flushHunk()

  const result = new Array(m).fill(null)
  for (let k = 0; k < ops.length; k += 1) {
    const op = ops[k]
    if (op.type === 'match') {
      result[op.newJ] = { ...oldRows[op.oldI], text: cleanedNew[op.newJ] }
      continue
    }
    if (!op.newIdx.length) continue
    // 找到 hunk 前后的参考锚点
    let prevEntry = null
    for (let p = k - 1; p >= 0; p -= 1) {
      if (ops[p].type === 'match') { prevEntry = oldRows[ops[p].oldI]; break }
    }
    let nextEntry = null
    for (let p = k + 1; p < ops.length; p += 1) {
      if (ops[p].type === 'match') { nextEntry = oldRows[ops[p].oldI]; break }
    }
    const pairCount = Math.min(op.oldIdx.length, op.newIdx.length)
    for (let t = 0; t < pairCount; t += 1) {
      const oldEntry = oldRows[op.oldIdx[t]]
      const newJ = op.newIdx[t]
      const preserved = {
        ...oldEntry,
        text: cleanedNew[newJ],
        edited: true,
        locatorSource: 'preserved-edit'
      }
      result[newJ] = preserved
      prevEntry = preserved
    }
    const extraCount = op.newIdx.length - pairCount
    for (let t = 0; t < extraCount; t += 1) {
      const newJ = op.newIdx[pairCount + t]
      const ratio = (t + 1) / (extraCount + 1)
      result[newJ] = buildInterpolatedEntry(cleanedNew[newJ], prevEntry, nextEntry, ratio)
    }
  }
  return result
}

// 构造保存后的 script_review.json：保留原有元数据和逐句定位，只在正文改动时清掉过期 scenePlan 触发重绑
export function mergeSavedScriptReview(previousReview, { title, lines, targetChars, pinnedFallback } = {}) {
  const prev = previousReview && typeof previousReview === 'object' ? previousReview : {}
  const cleanedLines = (Array.isArray(lines) ? lines : []).map(normLineText).filter(Boolean)
  const prevLines = Array.isArray(prev.lines) ? prev.lines.map(normLineText).filter(Boolean) : []
  const linesUnchanged = prevLines.length === cleanedLines.length && prevLines.every((t, idx) => t === cleanedLines[idx])

  let sourceOrdered = Array.isArray(prev.orderedLines) && prev.orderedLines.length ? prev.orderedLines : []
  if (!sourceOrdered.length && pinnedFallback) {
    sourceOrdered = orderedLinesFromPinned(pinnedFallback)
  }

  let nextOrdered = []
  let orderedMode = 'none'
  if (sourceOrdered.length) {
    nextOrdered = reconcileOrderedLines(sourceOrdered, cleanedLines)
    if (nextOrdered.length === cleanedLines.length) {
      orderedMode = prev.orderedLines?.length ? 'preserved' : 'recovered-from-pinned'
    } else {
      nextOrdered = []
    }
  }

  const next = { ...prev }
  next.title = title ?? prev.title ?? ''
  next.lines = cleanedLines
  next.chars = cleanedLines.join('').length
  next.targetChars = targetChars !== undefined ? targetChars : (prev.targetChars ?? null)
  next.runId = prev.runId ?? null
  next.style = prev.style ?? ''
  next.editedAt = new Date().toISOString()

  if (nextOrdered.length) {
    next.orderedLines = nextOrdered
  }
  if (!linesUnchanged) {
    // 正文已改动：旧 scenePlan / sceneIds / boundAt 已过期，清掉以便按保留下来的 orderedLines 重新拟合窗口
    delete next.scenePlan
    delete next.sceneIds
    delete next.boundAt
  }
  return { payload: next, orderedMode, linesUnchanged }
}
