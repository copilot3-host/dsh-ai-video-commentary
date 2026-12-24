// Download static ffmpeg + ffprobe into ./bin (no npm postinstall scripts, which
// pnpm blocks for dependencies; plain files travel with the plugin).
import { createWriteStream, existsSync } from 'node:fs'
import { mkdir, rm } from 'node:fs/promises'
import { pipeline } from 'node:stream/promises'
import { spawnSync } from 'node:child_process'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

const root = dirname(dirname(fileURLToPath(import.meta.url)))
// Binaries must live OUTSIDE the workspace: this environment write-confines
// processes whose executable image sits under the workspace, so a workspace
// ffmpeg cannot write output into the user's Documents folder.
const bin = process.env.DSH_AI_VIDEO_BIN_DIR
  || join(process.env.LOCALAPPDATA ?? join(root, 'bin'), 'DSH-AIVideo', 'bin')
await mkdir(bin, { recursive: true })

const ffmpeg = join(bin, 'ffmpeg.exe')
const ffprobe = join(bin, 'ffprobe.exe')
if (existsSync(ffmpeg) && existsSync(ffprobe)) {
  console.log('ffmpeg/ffprobe already present')
  process.exit(0)
}

const url = process.env.FFMPEG_ZIP_URL || 'https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-win64-gpl.zip'
const zip = join(bin, 'ffmpeg.zip')
console.log('downloading', url)
const response = await fetch(url, { redirect: 'follow' })
if (!response.ok) throw new Error(`download failed: HTTP ${response.status}`)
await pipeline(response.body, createWriteStream(zip))

const tmp = join(bin, 'tmp-extract')
await rm(tmp, { recursive: true, force: true })
await mkdir(tmp, { recursive: true })
const extract = spawnSync('tar.exe', ['-xf', zip, '-C', tmp], { stdio: 'inherit' })
if (extract.status !== 0) throw new Error('tar extraction failed')

const { readdir, copyFile } = await import('node:fs/promises')
const walk = async (dir) => {
  for (const entry of await readdir(dir, { withFileTypes: true })) {
    const full = join(dir, entry.name)
    if (entry.isDirectory()) {
      const found = await walk(full)
      if (found) return found
    } else if (entry.name === 'ffmpeg.exe' || entry.name === 'ffprobe.exe') {
      return full
    }
  }
  return null
}
for (const name of ['ffmpeg.exe', 'ffprobe.exe']) {
  const found = await walk(tmp)
  // walk returns the first executable it sees; search explicitly per name
  const stack = [tmp]
  let match = null
  while (stack.length && !match) {
    const dir = stack.pop()
    for (const entry of await readdir(dir, { withFileTypes: true })) {
      const full = join(dir, entry.name)
      if (entry.isDirectory()) stack.push(full)
      else if (entry.name.toLowerCase() === name) match = full
    }
  }
  if (!match) throw new Error(`${name} not found in archive`)
  await copyFile(match, join(bin, name))
  console.log('installed', name)
}
await rm(tmp, { recursive: true, force: true })
await rm(zip, { force: true })
console.log('ffmpeg ready:', bin)
