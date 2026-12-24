// Standalone smoke test for the plugin's Host half.
//
// Loads dsh/index.js with a minimal fake cordis context, captures the routes it
// registers on ctx.webServer, then serves them on a real local port so every
// endpoint can be exercised without restarting DSH Desktop.
//
// Usage: node scripts/test-host.mjs [full|plan]

import http from 'node:http'
import { pathToFileURL } from 'node:url'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

const mode = process.argv[2] || 'plan'
const root = dirname(dirname(fileURLToPath(import.meta.url)))

process.env.DSH_AI_VIDEO_ROOT ||= join(root, '..', '.tmp', 'host-selftest-data')

process.env.DSH_AI_VIDEO_PYTHON ||= join(process.env.LOCALAPPDATA || '', 'Programs', 'DSH Desktop', 'resources', 'office-runtime', 'primary-runtime', 'dependencies', 'python', 'python.exe')
process.env.DSH_AI_VIDEO_FFMPEG ||= join(process.env.LOCALAPPDATA || '', 'DSH-AIVideo', 'bin', 'ffmpeg.exe')
process.env.DSH_AI_VIDEO_FFPROBE ||= join(process.env.LOCALAPPDATA || '', 'DSH-AIVideo', 'bin', 'ffprobe.exe')
process.env.DSH_AI_VIDEO_MODE ||= mode

const routes = []
const fakeCtx = {
  logger: {
    info: (...args) => console.log('[plugin]', ...args),
    warn: (...args) => console.warn('[plugin:warn]', ...args),
    error: (...args) => console.error('[plugin:error]', ...args)
  },
  webServer: {
    register(route) {
      routes.push(route)
      return () => {}
    }
  },
  effect(fn) {
    fn()
    return () => {}
  }
}

const mod = await import(pathToFileURL(join(root, 'dsh', 'index.js')).href)
mod.apply(fakeCtx, {})

const handler = (req, res) => {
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
}

const server = http.createServer(handler)
await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve))
const base = `http://127.0.0.1:${server.address().port}`
console.log('fake host listening at', base, '| routes:', routes.length)

async function request(path, options) {
  const response = await fetch(base + path, {
    headers: { 'content-type': 'application/json' },
    ...options
  })
  const text = await response.text()
  return { status: response.status, type: response.headers.get('content-type'), text }
}

const health = await request('/api/ai-video/health')
console.log('health =>', health.status, health.text.slice(0, 160))

const state = await request('/api/ai-video/state')
console.log('state =>', state.status, state.text.slice(0, 300))

const app = await request('/api/ai-video/app/')
console.log('app =>', app.status, app.type, app.text.slice(0, 80).replace(/\n/g, ' '))

const appJs = await request('/api/ai-video/app/app.js')
console.log('app.js =>', appJs.status, appJs.type, appJs.text.length, 'bytes')

const models = await request('/api/ai-video/models')
console.log('models =>', models.status, models.text.slice(0, 140))

const sampleDir = process.env.DSH_AI_VIDEO_TEST_SAMPLE || join(root, '..', '.tmp', 'aiclip-test')
const scan = await request('/api/ai-video/scan', { method: 'POST', body: JSON.stringify({ dir: sampleDir }) })
console.log('scan =>', scan.status, scan.text.slice(0, 260))

let scanJson = {}
try { scanJson = JSON.parse(scan.text) } catch {}
const materials = scanJson.materials || []
const created = await request('/api/ai-video/projects', {
  method: 'POST',
  body: JSON.stringify({
    name: 'host-selftest',
    config: {
      sourceMode: 'auto', writingStyle: 'shortdrama_v2', copyStyle: '轻松口语化',
      hotOpening: true, sourceLang: 'zh', outputLang: 'zh',
      model: 'deepseek-account/deepseek-flash', whisperModel: 'small',
      voice: 'zh-CN-XiaoxiaoNeural', rate: '+0%',
      aspect: '16:9', resolution: '720P', fps: 25, targetChars: 200
    },
    materials
  })
})
console.log('create =>', created.status, created.text.slice(0, 160))
const projectJson = JSON.parse(created.text)
const id = projectJson.project.id

const run = await request(`/api/ai-video/projects/${id}/run`, { method: 'POST', body: JSON.stringify({ mode }) })
console.log('run =>', run.status, run.text.slice(0, 160))

const deadline = Date.now() + 1000 * 60 * 10
let last = ''
while (Date.now() < deadline) {
  await new Promise((resolve) => setTimeout(resolve, 2000))
  const status = await request(`/api/ai-video/projects/${id}/status`)
  const stateText = status.text
  let parsed = {}
  try { parsed = JSON.parse(stateText).state || {} } catch {}
  const line = `${parsed.phase} ${parsed.progress}% ${parsed.message}`
  if (line !== last) {
    console.log('status =>', line)
    last = line
  }
  if (['done', 'failed', 'plan'].includes(parsed.phase)) {
    if (parsed.artifacts?.length) {
      for (const artifact of parsed.artifacts) {
        const file = await request(`/api/ai-video/projects/${id}/artifact/${artifact.path}`)
        console.log('artifact =>', artifact.path, file.status, file.type, file.text.length || 'binary')
      }
    }
    if (parsed.error) console.log('error =>', parsed.error)
    break
  }
}

server.close()
process.exit(0)
