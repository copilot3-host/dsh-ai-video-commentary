import { build } from 'esbuild'
import { mkdir, copyFile, readFile, writeFile } from 'node:fs/promises'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { createHash } from 'node:crypto'

const root = dirname(dirname(fileURLToPath(import.meta.url)))
const outdir = join(root, 'dist')
await mkdir(outdir, { recursive: true })

await build({
  entryPoints: [join(root, 'web/src/main.jsx')],
  bundle: true,
  minify: false,
  sourcemap: false,
  format: 'iife',
  target: ['chrome110'],
  outfile: join(outdir, 'app.js'),
  loader: { '.js': 'jsx' },
  define: {
    'process.env.NODE_ENV': '"production"',
    __UI_BUILD__: JSON.stringify(new Date().toISOString())
  },
  logLevel: 'info'
})

const html = await readFile(join(root, 'web/index.html'), 'utf8')
// Only index the shipped UI. Personal file names and paths belong to the runtime library.
await copyFile(join(root, 'web/src/styles.css'), join(outdir, 'styles.css'))
let stamped = html
for (const [, file] of html.matchAll(/(?:href|src)="\.\/([\w.-]+\.(?:js|css))"/g)) {
  const hash = createHash('sha256').update(await readFile(join(outdir, file))).digest('hex').slice(0, 12)
  stamped = stamped.replace('./' + file + '"', './' + file + '?v=' + hash + '"')
}
await writeFile(join(outdir, 'index.html'), stamped)
await writeFile(join(outdir, 'bgm-library.json'), JSON.stringify({ dirs: [], count: 0, items: [] }) + '\n')
