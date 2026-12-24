// 星图任务：任务存储 + 粘贴解析 + 原片/封面整理（Host 半，纯 Node）。
import { existsSync } from 'node:fs'
import { mkdir, readFile, readdir, rename, stat, writeFile } from 'node:fs/promises'
import { basename, extname, join } from 'node:path'
import { homedir } from 'node:os'

export const DESKTOP = join(homedir(), 'Desktop', '短剧解说')
export const SOURCE_DIR = join(DESKTOP, '原片')
export const OUTPUT_DIR = join(DESKTOP, '成片')
export const VIDEO_EXT = new Set(['.mp4', '.mov', '.mkv', '.flv', '.ts', '.m4v'])
export const IMAGE_EXT = new Set(['.jpg', '.jpeg', '.png', '.webp'])
export const BAIDU_EXE = join(
  process.env.APPDATA || '',
  'baidu',
  'BaiduNetdisk',
  'BaiduNetdisk.exe'
)
export const STARMAP_URL = 'https://www.xingtu.cn/'

export async function loadTasks(file) {
  try {
    const data = JSON.parse(await readFile(file, 'utf8'))
    return Array.isArray(data.tasks) ? data.tasks : []
  } catch {
    return []
  }
}

export async function saveTasks(file, tasks) {
  await writeFile(file, JSON.stringify({ tasks }, null, 1), 'utf8')
}

/** 从粘贴文本里抠出 标题 / 剧名 / 网盘链接。星图任务页直接全选复制就能用。 */
export function parseTaskText(text) {
  const raw = String(text || '').trim()
  if (!raw) return null
  const share = raw.match(/https?:\/\/pan\.baidu\.com\/[^\s"'<>]+/i)
  const lines = raw.split(/\r?\n/).map((line) => line.trim()).filter(Boolean)
  const titleLine = lines.find((line) => !/^https?:/i.test(line)) || ''
  const dramaMatch = raw.match(/(?:剧名|短剧名|作品名)[:：]\s*([^\n]+)/)
  const title = (dramaMatch ? dramaMatch[1] : titleLine).replace(/^【|】$/g, '').slice(0, 60)
  return {
    title: title || '未命名任务',
    drama: dramaMatch ? dramaMatch[1].trim().slice(0, 40) : '',
    shareUrl: share ? share[0] : ''
  }
}

async function listFiles(dir, allowed, depth = 1) {
  if (!existsSync(dir)) return []
  const rows = []
  const entries = await readdir(dir, { withFileTypes: true }).catch(() => [])
  for (const entry of entries) {
    const full = join(dir, entry.name)
    if (entry.isDirectory()) {
      if (depth > 1) rows.push(...(await listFiles(full, allowed, depth - 1)))
      continue
    }
    if (!entry.isFile()) continue
    // 百度网盘下到一半的文件：`xxx.mp4.baiduyun.p.downloading`
    if (/\.(downloading|tmp|part)$/i.test(entry.name)) continue
    const ext = extname(entry.name).toLowerCase()
    if (!allowed.has(ext)) continue
    const info = await stat(full).catch(() => null)
    if (!info?.isFile()) continue
    rows.push({ path: full, name: entry.name, size: info.size, mtime: info.mtimeMs })
  }
  return rows.sort((a, b) => b.mtime - a.mtime)
}

/** 原片目录里的视频（按修改时间倒序，含百度网盘自动建的子文件夹）。 */
export function listVideos(dir = SOURCE_DIR) {
  return listFiles(dir, VIDEO_EXT, 2)
}

/** 原片目录里的封面图。 */
export function listImages(dir = SOURCE_DIR) {
  return listFiles(dir, IMAGE_EXT, 2)
}

/** 任务创建之后落进来的新视频（下载完成的判定：最近 15 秒没有新写入）。
 *  windowEnd：下一个任务的创建时间，用来把「同一批下载」按任务切开。 */
export async function pickNewVideos(task, dir = SOURCE_DIR, quietMs = 15000, windowEnd = 0) {
  const since = Date.parse(task?.createdAt || '') || 0
  // 只看原片根目录：子文件夹是网盘自动建的、或者是别的任务已经归好的
  const rows = await listFiles(dir, VIDEO_EXT, 1)
  let fresh = rows.filter((row) => row.mtime >= since - 60000)
  if (windowEnd) fresh = fresh.filter((row) => row.mtime < windowEnd)
  if (!fresh.length) return []
  const newest = Math.max(...fresh.map((row) => row.mtime))
  if (Date.now() - newest < quietMs) return []
  return fresh.sort((a, b) => a.name.localeCompare(b.name, 'zh-Hans-CN'))
}

function titleTokens(task) {
  const raw = String(task?.title || task?.drama || '')
    .replace(/[《》【】「」（）()：:，,、。.\-—\s]/g, '')
    .replace(/第\s*\d+\s*[-–~至]?\s*\d*\s*集/g, '')
  const tokens = new Set()
  for (const len of [8, 6, 5, 4, 3]) {
    for (let index = 0; index + len <= raw.length; index += 1) {
      const slice = raw.slice(index, index + len)
      if (/^[\d集第]+$/.test(slice)) continue
      tokens.add(slice)
    }
  }
  return [...tokens].slice(0, 60)
}

function folderNameOf(task) {
  const raw = String(task?.title || task?.drama || 'task')
  const cleaned = raw
    .replace(/[\\/:*?"<>|]/g, ' ')
    .replace(/第\s*\d+\s*[-–~至]\s*\d+\s*集/g, '')
    .replace(/[《》【】]/g, '')
    .replace(/\s+/g, ' ')
    .trim()
  return (cleaned || 'task').slice(0, 40)
}

/**
 * 把下载好的原片 + 对应封面收进 `原片/<剧名>/`。
 * 封面判断：同目录、任务创建之后落进来的图片里，取修改时间最接近视频中位时间的那张，重命名成 `封面.<ext>`。
 */
export async function organizeTaskFiles(task, quietMs = 15000, usedCovers = [], windowEnd = 0) {
  const tokens = titleTokens(task).filter((token) => token.length >= 3)
  const hint = folderNameOf(task)
  const matches = (name) => tokens.some((token) => name.includes(token)) || (hint && name.includes(hint))

  // 百度网盘会自己建一个「剧名 卡点NN」子文件夹：直接认它，别把文件搬来搬去
  if (existsSync(SOURCE_DIR)) {
    const entries = await readdir(SOURCE_DIR, { withFileTypes: true }).catch(() => [])
    for (const entry of entries) {
      if (!entry.isDirectory()) continue
      if (!matches(entry.name)) continue
      const dir = join(SOURCE_DIR, entry.name)
      const videos = await listVideos(dir)
      if (!videos.length) continue
      // 还在下（最近 quietMs 内还有写入）就先不动，等下轮
      const newest = Math.max(...videos.map((row) => row.mtime))
      if (quietMs > 0 && Date.now() - newest < quietMs) continue
      const images = await listImages(dir)
      return {
        folder: dir,
        videos: videos.map((row) => row.path),
        cover: images[0]?.path || '',
        moved: 0
      }
    }
  }

  const folder = join(SOURCE_DIR, hint)
  if (existsSync(folder)) {
    const existing = await listVideos(folder)
    if (existing.length) {
      const images = await listImages(folder)
      return { folder, videos: existing.map((row) => row.path), cover: images[0]?.path || '', moved: 0 }
    }
  }
  const picked = await pickNewVideos(task, SOURCE_DIR, quietMs, windowEnd)
  if (!picked.length) return { folder, videos: [], cover: '', moved: 0 }
  // 文件名里带剧名的优先（多部剧同时下也能对号入座）
  const named = tokens.length
    ? picked.filter((row) => tokens.some((token) => row.name.includes(token)))
    : []
  const videos = named.length ? named : picked

  await mkdir(folder, { recursive: true })
  const since = Date.parse(task?.createdAt || '') || 0
  const used = new Set(usedCovers.filter(Boolean))
  const pool = (await listImages()).filter((row) => !used.has(row.path))
  let images = pool.filter((row) => row.mtime >= since - 60000)
  if (!images.length) {
    // 封面多半是先一步下载好的（早于任务时间）：按剧名匹配 → 没匹配就「最新一张还没被别的任务用过」
    const hint = folderNameOf(task)
    const byName = pool.filter((row) => {
      const stem = row.name.replace(/\.[^.]+$/, '')
      return hint && (row.name.includes(hint) || stem.includes(hint) || hint.includes(stem))
    })
    images = byName.length ? byName : pool.slice().sort((a, b) => b.mtime - a.mtime)
  }
  const videoMedian = videos[Math.floor(videos.length / 2)].mtime
  const cover = images.length
    ? images.sort((a, b) => Math.abs(a.mtime - videoMedian) - Math.abs(b.mtime - videoMedian))[0]
    : null

  let moved = 0
  const targets = []
  for (const video of videos) {
    const target = join(folder, video.name)
    try {
      await rename(video.path, target)
      targets.push(target)
      moved += 1
    } catch {
      targets.push(video.path)
    }
  }
  let coverPath = ''
  if (cover) {
    const ext = extname(cover.name) || '.jpg'
    coverPath = join(folder, `封面${ext}`)
    try {
      await rename(cover.path, coverPath)
    } catch {
      coverPath = ''
    }
  }
  return { folder, videos: targets, cover: coverPath, moved }
}

/** 从任务记录里取官方剧名：优先任务详情抓取到的 drama，其次任务标题里的《剧名》兜底。 */
export function taskDramaName(task) {
  const raw = String(task?.drama || '').trim().replace(/^[《【\s]+/, '').replace(/[》】\s]+$/, '')
  if (raw.length >= 2) return raw.slice(0, 40)
  const match = String(task?.title || '').match(/《([^》]{2,40})》/)
  return match ? match[1].trim().slice(0, 40) : ''
}

/**
 * 从星图任务生成项目的基础元数据：
 * - 剧名（内部真实剧名 / 星图版《剧名》/ 项目名）来自任务详情抓取的真实剧名，不再把星图任务名当剧名；
 * - 星图挂载任务（星图搜索关键词）填星图任务名；
 * - taskTitle/taskId 保留原始星图任务信息。
 */
export function buildTaskProjectMeta(task) {
  const drama = taskDramaName(task)
  const taskTitle = String(task?.title || '').trim().slice(0, 120)
  const taskName = taskTitle.slice(0, 80)
  const starmapConfig = {}
  if (taskName) starmapConfig.taskName = taskName
  if (drama) starmapConfig.dramaTitle = drama
  return {
    name: String(drama || taskTitle || '星图任务').slice(0, 60),
    internalDramaTitle: drama,
    taskTitle,
    starmapConfig
  }
}

/** 星图任务默认的出片配置：短剧爆款 + 自动时长 + 成片落桌面目录。 */
export function taskProjectConfig() {
  return {
    writingStyle: 'drama_viral',
    videoDuration: 'auto',
    aspect: 'source',
    resolution: '1080P',
    fps: 25,
    narrationMode: 'insert',
    openingMode: 'highlight_flashback',
    hotOpening: true,
    sourceMode: 'auto',
    exportDir: OUTPUT_DIR,
    outroEnabled: true,
    outroPath: join(DESKTOP, '片尾.mp4'),
    matchSourceLoudness: true,
    model: '',
    // 星图获取素材建出的项目默认出星图版（顶部官方《剧名》、官方挂载），用户仍可在制作页手动切换
    editionMode: 'starmap'
  }
}
