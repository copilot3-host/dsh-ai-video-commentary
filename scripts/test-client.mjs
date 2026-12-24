// Client-bundle smoke test for dsh-ai-video-commentary.
//
// Emulates the DSH client module loader + the WorkbenchRegistry validations we
// extracted from the shipped Desktop build, so a bad register() call is caught
// here instead of inside a real DSH boot (which would drop the app into safe
// mode). Run: node scripts/test-client.mjs

import { readFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

const root = dirname(dirname(fileURLToPath(import.meta.url)))
const code = readFileSync(join(root, 'lib', 'client.js'), 'utf8')

// ── DSH client validators (extracted from app.asar) ────────────────────────
const GITHUB_RE = /^https:\/\/github\.com\/([a-zA-Z0-9_.-]+)\/([a-zA-Z0-9_.-]+?)(?:\.git)?\/?$/i

function validateRegister(options, panel) {
  const errors = []
  if (typeof panel !== 'function') errors.push('panel must be a component function')
  if (typeof options?.title !== 'string' || !options.title.trim()) errors.push('title required')
  if (typeof options?.icon !== 'string' || !options.icon.trim()) errors.push('icon required')
  if (options?.repository !== undefined) {
    if (typeof options.repository !== 'string') errors.push('repository must be a string')
    else if (!GITHUB_RE.test(options.repository)) errors.push('Workbench repository must be a GitHub URL.')
  }
  const width = options?.layout?.businessWidth
  if (width !== undefined && !(typeof width === 'number' && width >= 0.25 && width <= 0.7)) {
    errors.push('Workbench business width must be between 0.25 and 0.7')
  }
  if (options?.initialization !== undefined && !['empty', 'last', 'restore'].includes(options.initialization)) {
    errors.push('unsupported initialization')
  }
  return errors
}

// ── fake browser + loader ──────────────────────────────────────────────────
const h = () => ({ rendered: true })
let captured = null
const fakeWindow = {
  __ModuleLoader__: {
    load(spec) {
      captured = spec
    }
  }
}
const reactStub = { createElement: h, Fragment: 'Fragment' }
const requireStub = (name) => {
  if (name === 'react') return reactStub
  throw new Error('unknown module: ' + name)
}

new Function('window', code)(fakeWindow)
if (!captured) throw new Error('bundle did not call window.__ModuleLoader__.load')
if (captured.id !== 'dsh-ai-video-commentary') throw new Error('unexpected bundle id: ' + captured.id)

const mod = captured.factory(requireStub)
if (!mod || typeof mod.apply !== 'function') throw new Error('bundle must export apply')
if (!Array.isArray(mod.inject) || !mod.inject.includes('desktopWorkbenches')) throw new Error('bundle must inject desktopWorkbenches')

// ── fake cordis context (same shape the shell provides) ────────────────────
const registered = []
const ctx = {
  fiber: { entry: { options: { name: 'dsh-ai-video-commentary' } } },
  effect(fn, label) {
    const dispose = fn()
    return typeof dispose === 'function' ? dispose : () => {}
  },
  desktopWorkbenches: {
    register(options, panel) {
      const errors = validateRegister(options, panel)
      if (errors.length) throw new Error(errors.join('; '))
      registered.push(options)
      return () => {}
    }
  }
}

mod.apply(ctx)

const errors = []
if (registered.length !== 1) errors.push(`expected 1 workbench registration, got ${registered.length}`)
const options = registered[0] || {}
const panelElement = options.panelTitle ? null : null

console.log('bundle id:', captured.id)
console.log('inject:', mod.inject.join(', '))
console.log('registered workbench:', {
  title: options.title,
  icon: options.icon,
  repository: options.repository,
  businessWidth: options.layout?.businessWidth,
  embedded: options.embedded,
  initialization: options.initialization
})
console.log('validators:', validateRegister(options, () => {}).length ? 'FAIL' : 'pass')
if (errors.length) {
  console.error('FAIL:', errors.join('; '))
  process.exit(1)
}
console.log('RESULT: client bundle OK — bundle loads, apply() runs, register() passes DSH validators')
