// Dev server: loads the plugin Host half with a fake cordis context and serves
// it on a fixed port, so the SPA can be opened/screenshotted outside DSH.
// Usage: node scripts/serve-dev.mjs [port]

import http from 'node:http'
import { pathToFileURL } from 'node:url'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

const root = dirname(dirname(fileURLToPath(import.meta.url)))
const port = Number(process.argv[2] || 47100)

process.env.DSH_AI_VIDEO_ROOT ||= join(root, '..', '.tmp', 'dev-ui-data')
process.env.DSH_AI_VIDEO_PYTHON ||= join(process.env.LOCALAPPDATA || '', 'Programs', 'DSH Desktop', 'resources', 'office-runtime', 'primary-runtime', 'dependencies', 'python', 'python.exe')
process.env.DSH_AI_VIDEO_FFMPEG ||= join(process.env.LOCALAPPDATA || '', 'DSH-AIVideo', 'bin', 'ffmpeg.exe')
process.env.DSH_AI_VIDEO_FFPROBE ||= join(process.env.LOCALAPPDATA || '', 'DSH-AIVideo', 'bin', 'ffprobe.exe')

const routes = []
const fakeCtx = {
  logger: { info: () => {}, warn: () => {}, error: (...args) => console.error('[plugin:error]', ...args) },
  webServer: { register: (route) => { routes.push(route); return () => {} } },
  effect: (fn) => { fn(); return () => {} }
}

const mod = await import(pathToFileURL(join(root, 'dsh', 'index.js')).href)
mod.apply(fakeCtx, {})

http
  .createServer((req, res) => {
    const route = routes.find((item) => (item.kind === 'exact' ? req.url?.split('?')[0] === item.path : req.url?.startsWith(item.path)))
    if (!route) {
      res.statusCode = 404
      res.end('no route')
      return
    }
    Promise.resolve(route.handler(req, res)).catch((error) => {
      res.statusCode = 500
      res.end(String(error))
    })
  })
  .listen(port, '127.0.0.1', () => console.log(`dev server: http://127.0.0.1:${port}/api/ai-video/app/`))
