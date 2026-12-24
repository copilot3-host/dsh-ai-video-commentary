// One-off: verify artifact serving from an existing project (full pipeline output).
import http from 'node:http'
import { pathToFileURL } from 'node:url'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

const root = dirname(dirname(fileURLToPath(import.meta.url)))
process.env.DSH_AI_VIDEO_ROOT = join(process.env.USERPROFILE || '', 'Documents', 'DSH AI视频解说')
process.env.DSH_AI_VIDEO_PYTHON ||= join(process.env.LOCALAPPDATA || '', 'Programs', 'DSH Desktop', 'resources', 'office-runtime', 'primary-runtime', 'dependencies', 'python', 'python.exe')
process.env.DSH_AI_VIDEO_FFMPEG ||= join(process.env.LOCALAPPDATA || '', 'DSH-AIVideo', 'bin', 'ffmpeg.exe')
process.env.DSH_AI_VIDEO_FFPROBE ||= join(process.env.LOCALAPPDATA || '', 'DSH-AIVideo', 'bin', 'ffprobe.exe')

const routes = []
const ctx = {
  logger: { info: () => {}, warn: () => {}, error: console.error },
  webServer: { register: (r) => { routes.push(r); return () => {} } },
  effect: (fn) => { fn(); return () => {} }
}
const mod = await import(pathToFileURL(join(root, 'dsh', 'index.js')).href)
mod.apply(ctx, {})
const server = http.createServer((req, res) => {
  const route = routes.find((r) => r.kind === 'prefix' && req.url?.startsWith(r.path))
  if (!route) { res.statusCode = 404; res.end('no route'); return }
  Promise.resolve(route.handler(req, res)).catch((e) => { res.statusCode = 500; res.end(String(e)) })
})
await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve))
const base = `http://127.0.0.1:${server.address().port}`

for (const path of [
  '/api/ai-video/projects/_selftest/artifact/output/final.mp4',
  '/api/ai-video/projects/_selftest/artifact/output/subtitles.ass',
  '/api/ai-video/projects/_selftest/artifact/output/script.json',
  '/api/ai-video/projects/_selftest'
]) {
  const response = await fetch(base + path, { headers: { range: 'bytes=0-99' } })
  const buffer = Buffer.from(await response.arrayBuffer())
  console.log(path, '=>', response.status, response.headers.get('content-type'), 'bytes:', buffer.length, '|', buffer.toString('utf8', 0, Math.min(60, buffer.length)).replace(/\n/g, ' '))
}
server.close()
