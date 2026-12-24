// 用真实路径验证宿主 /review-file 的包含判定（跑一次就够，不需要宿主在线）。
import { relative, isAbsolute, join, normalize } from 'node:path'

const base = 'C:\\Users\\Example\\Documents\\deepseek-harness\\default-workspace\\dsh-ai-video-commentary\\.review-runs'
const run = join(base, 'tn2')

const inside = (parent, file) => {
  const rel = relative(normalize(parent), file)
  return rel === '' || (!rel.startsWith('..') && !isAbsolute(rel))
}

const cases = [
  ['合法产物', join(run, '01-transcript.srt'), true],
  ['合法子目录', join(run, 'frames', 'shot_001.jpg'), true],
  ['同级其它 run', join(base, 'other', 'x.json'), true], // 允许（同根下）
  ['越界系统文件', 'C:\\Windows\\win.ini', false],
  ['越界用户目录', 'C:\\Users\\Example\\Desktop\\a.txt', false],
  ['相对穿越', join(run, '..', '..', '..', '..', '..', 'secret.txt'), false]
]

let failed = 0
for (const [label, file, expect] of cases) {
  const ok = inside(run, file) || inside(base, file)
  const pass = ok === expect
  if (!pass) failed += 1
  console.log(`${pass ? 'PASS' : 'FAIL'}  ${label.padEnd(10)} inside=${ok} 期望=${expect}`)
}
console.log(failed === 0 ? '\n全部通过：合法路径放行，越界路径拦截' : `\n失败 ${failed} 例`)
