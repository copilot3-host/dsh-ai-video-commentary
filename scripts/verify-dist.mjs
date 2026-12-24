// 校验 dist/ 与源码是否同步（工作流这类前端功能的「同步」就看这个）。
//
// 用法：node scripts/verify-dist.mjs
//   一致   → 打印 OK，退出码 0
//   有漂移 → 打印差异位置与修复命令，退出码 1
//
// 为什么需要：dist/app.js 是 Host 实时读盘的构建产物。历史上出现过直接手改
// dist 而源码没跟上的情况（例如「自动出片」被手改移除），结果仓库里的源码和
// 实际运行的面板不是一套东西。每次改完 web/src/main.jsx 都要 build 一次，
// 并用本脚本确认两者一致。
import { build } from 'esbuild'
import { mkdir, readFile, rm } from 'node:fs/promises'
import { join, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'

const root = dirname(dirname(fileURLToPath(import.meta.url)))
const STAMP = /"20\d\d-\d\d-\d\dT[\d:.]+Z"/
const norm = (text) => text.replace(/\r\n/g, '\n').replace(STAMP, '"__UI_BUILD__"')

// 探针产物放在仓库内（.tmp/，已 gitignore），避免系统临时目录的权限/8.3 短路径问题
const dir = join(root, '.tmp', 'verify-dist')
await mkdir(dir, { recursive: true })
const probeFile = join(dir, 'app.js')
let failed = false

try {
  await build({
    entryPoints: [join(root, 'web/src/main.jsx')],
    bundle: true,
    minify: false,
    sourcemap: false,
    format: 'iife',
    target: ['chrome110'],
    outfile: probeFile,
    loader: { '.js': 'jsx' },
    define: { 'process.env.NODE_ENV': '"production"', __UI_BUILD__: '"__UI_BUILD__"' },
    logLevel: 'error'
  })

  const shipped = norm(await readFile(join(root, 'dist', 'app.js'), 'utf8'))
  const fresh = norm(await readFile(probeFile, 'utf8'))

  if (shipped === fresh) {
    console.log('OK  dist/app.js 与 build(web/src/main.jsx) 一致')
  } else {
    failed = true
    const a = shipped.split('\n')
    const b = fresh.split('\n')
    const n = Math.min(a.length, b.length)
    let first = -1
    let changed = 0
    for (let i = 0; i < n; i++) {
      if (a[i] !== b[i]) {
        changed++
        if (first < 0) first = i
      }
    }
    changed += Math.abs(a.length - b.length)
    console.error(`FAIL dist/app.js 与源码不一致：${changed} 行差异，首个差异在第 ${first + 1} 行`)
    if (first >= 0) {
      console.error(`  dist  : ${a[first].slice(0, 200)}`)
      console.error(`  源码  : ${b[first].slice(0, 200)}`)
    }
    console.error('修复：node scripts/build.mjs   然后 node scripts/verify-dist.mjs')
  }

  const cssA = (await readFile(join(root, 'dist', 'styles.css'), 'utf8')).replace(/\r\n/g, '\n')
  const cssB = (await readFile(join(root, 'web/src/styles.css'), 'utf8')).replace(/\r\n/g, '\n')
  if (cssA === cssB) {
    console.log('OK  dist/styles.css 与 web/src/styles.css 一致')
  } else {
    failed = true
    console.error('FAIL dist/styles.css 与 web/src/styles.css 不一致（node scripts/build.mjs 重新生成）')
  }
} finally {
  await rm(dir, { recursive: true, force: true })
}

process.exit(failed ? 1 : 0)
