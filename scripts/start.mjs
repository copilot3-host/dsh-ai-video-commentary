import http from 'node:http'
import { fileURLToPath } from 'node:url'
import { apply } from '../dsh/index.js'

// The UI can read local files and trigger publishing. Only accept this loopback origin.
export function createWorkbench() {
  const routes = []
  apply({
    logger: { error: (...args) => console.error(...args) },
    webServer: { register: route => { routes.push(route) } },
    effect: fn => fn()
  }, {})
  return http.createServer((req, res) => {
    const host = '127.0.0.1:' + req.socket.localPort
    const { origin, 'sec-fetch-site': site } = req.headers
    res.setHeader('X-Content-Type-Options', 'nosniff')
    res.setHeader('Cross-Origin-Resource-Policy', 'same-origin')
    res.setHeader('X-Frame-Options', 'DENY')
    if (req.headers.host !== host || (origin && origin !== 'http://' + host) ||
        (site && site !== 'same-origin' && site !== 'none')) {
      res.writeHead(403).end('Only the local workbench can access this service.')
      return
    }
    if (req.url === '/') {
      res.writeHead(302, { Location: '/api/ai-video/app/' }).end()
      return
    }
    const route = routes.find(item => req.url === item.path || req.url.startsWith(item.path + '/'))
    if (!route) return res.writeHead(404).end('Not found')
    route.handler(req, res)
  })
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const port = Number(process.env.DSH_AI_VIDEO_PORT || 8791)
  const server = createWorkbench()
  server.once('error', err => {
    console.error(err.code === 'EADDRINUSE' ? '端口已被占用，请关闭旧实例或设置 DSH_AI_VIDEO_PORT。' : err.message)
    process.exitCode = 1
  })
  server.listen(port, '127.0.0.1', () => {
    console.log('在本机浏览器中打开 http://127.0.0.1:' + server.address().port + '/  ，按 Ctrl+C 停止工作台。')
  })
}
