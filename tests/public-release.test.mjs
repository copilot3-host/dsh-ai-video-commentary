import assert from 'node:assert/strict'
import { createServer } from 'node:http'
import { mkdtemp, rm, writeFile, readdir } from 'node:fs/promises'
import { once } from 'node:events'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { test } from 'node:test'
import { loadConfig } from '../lib/local-config.js'

async function scratch(t) {
  const dir = await mkdtemp(join(tmpdir(), 'video-test-'))
  t.after(() => rm(dir, { recursive: true, force: true }))
  return dir
}

async function listen(t, server) {
  server.listen(0, '127.0.0.1')
  await once(server, 'listening')
  t.after(() => new Promise(resolve => server.close(resolve)))
  return 'http://127.0.0.1:' + server.address().port
}

test('blank install, invalid endpoints, switching provider and CLI opt-in', async t => {
  const file = join(await scratch(t), 'config.local.json')
  const blank = loadConfig(file, {})
  assert.equal(blank.key, '')
  assert.equal(blank.gateway, '')
  assert.equal(blank.allowLocalCli, false)
  assert.deepEqual(blank.defaults, { vision: '', plot: '', copy: '' })
  await writeFile(file, JSON.stringify({ gateway: 'https://example.org/v1/', gatewayKey: 'test-only', copyModel: 'writer' }))
  assert.equal(loadConfig(file, {}).gateway, 'https://example.org/v1')
  assert.equal(loadConfig(file, { DSH_AI_VIDEO_GATEWAY: 'https://example.net/v1' }).key, '')
  assert.equal(loadConfig(file, { DSH_AI_VIDEO_COPY_MODEL: 'mine' }).defaults.copy, 'mine')
  for (const url of ['http://example.org', 'https://a:b@example.org', 'https://example.org?key=1', 'https://example.org/v1/chat/completions']) {
    assert.throws(() => loadConfig(file, { DSH_AI_VIDEO_GATEWAY: url }))
  }
  assert.throws(() => loadConfig(file, { DSH_AI_VIDEO_TEXT_MODEL: 'cli:codex/test' }))
})

test('first launch, authenticated model list and all three probes with only a loopback provider', async t => {
  const calls = []
  let status = 200
  const key = 'local-probe-only-' + Date.now()
  const gateway = await listen(t, createServer(async (req, res) => {
    let raw = ''
    for await (const part of req) raw += part
    const payload = raw && JSON.parse(raw)
    calls.push({ path: req.url, authorized: req.headers.authorization === 'Bearer ' + key, payload })
    res.writeHead(status, { 'Content-Type': 'application/json' })
    if (status !== 200) return res.end(JSON.stringify({ error: 'invalid key ' + key }))
    if (req.url === '/v1/models') return res.end(JSON.stringify({ data: [{ id: 'other', privateData: key }] }))
    res.end(JSON.stringify({ choices: [{ message: { content: 'OK' } }] }))
  }))
  const tmp = await scratch(t)
  const defaults = { vision: 'Vision/Cased', plot: 'plot', copy: 'writer' }
  Object.assign(process.env, {
    DSH_AI_VIDEO_ROOT: join(tmp, 'empty'),
    DSH_AI_VIDEO_CONFIG_FILE: join(tmp, 'config.local.json'),
    DSH_AI_VIDEO_GATEWAY: gateway + '/v1/',
    DSH_AI_VIDEO_GATEWAY_KEY: key, DSH_AI_VIDEO_ALLOW_CLI: '0',
    DSH_AI_VIDEO_VISION_MODEL: defaults.vision, DSH_AI_VIDEO_PLOT_MODEL: defaults.plot,
    DSH_AI_VIDEO_TEXT_MODEL: defaults.copy
  })
  const { createWorkbench } = await import('../scripts/start.mjs')
  const base = await listen(t, createWorkbench()) + '/api/ai-video'
  async function api(path, data) {
    const response = await fetch(base + path, data ? {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(data)
    } : {})
    const raw = await response.text()
    assert.equal(raw.includes(key), false, 'credential returned in API response')
    assert.equal(response.status, 200, raw.slice(0, 200))
    return JSON.parse(raw)
  }
  assert.equal((await fetch(base + '/state', { headers: { origin: 'https://example.org' } })).status, 403)
  const listing = await api('/models')
  assert.deepEqual(listing.defaults, defaults)
  assert.equal(listing.models[0].id, 'other')
  for (const [slot, id] of Object.entries(defaults)) assert.equal(listing.catalog[slot][0].id, id)
  for (const path of ['/health', '/state', '/projects']) await api(path)
  const probe = await api('/models/probe', { visionModel: defaults.vision, plotModel: 'plot', copyModel: 'writer' })
  assert.equal(probe.allOk, true, JSON.stringify(probe))
  const chats = calls.filter(row => row.path === '/v1/chat/completions')
  assert.deepEqual(chats.map(row => row.payload.model).sort(), Object.values(defaults).sort())
  assert.equal(chats.find(row => row.payload.model === defaults.vision).payload.messages[0].content[1].type, 'image_url')
  assert.ok(calls.every(row => row.authorized))
  status = 404
  const unavailable = await api('/models')
  assert.ok(unavailable.gatewayError.includes('404'))
  assert.equal(unavailable.catalog.copy[0].id, 'writer')
  status = 401
  const denied = await api('/models/probe', { model: 'writer' })
  assert.equal(denied.allOk, false)
  assert.equal((await readdir(process.env.DSH_AI_VIDEO_ROOT)).some(file => file.includes('model-probe')), false)

  // Test in-app model manager: add per-model API key + CLI models (codex/agy/workbuddy/mcode) without leaking secrets
  const secondKey = 'second-provider-secret-' + Date.now()
  const addedApi = await api('/models/config', {
    action: 'add_model',
    applyToSlots: true,
    entry: {
      source: 'api',
      model: 'Vision/Second',
      label: '二号视觉',
      gateway: gateway + '/v1',
      apiKey: secondKey,
      slots: ['vision']
    }
  })
  assert.equal(JSON.stringify(addedApi).includes(secondKey), false, 'per-model API key leaked')
  assert.equal(addedApi.customModels.some(m => m.id === 'Vision/Second' && m.hasKey === true), true)
  const addedWb = await api('/models/config', {
    action: 'add_model',
    entry: { source: 'workbuddy', model: 'deepseek-v4.1-flash', slots: ['plot', 'copy'] }
  })
  assert.equal(addedWb.allowLocalCli, true)
  assert.equal(addedWb.customModels.some(m => m.id === 'cli:workbuddy/deepseek-v4.1-flash'), true)
  const refreshed = await api('/models')
  assert.equal(refreshed.catalog.plot.some(m => m.id === 'cli:workbuddy/deepseek-v4.1-flash'), true)
  assert.equal(refreshed.catalog.vision.some(m => m.id === 'cli:workbuddy/deepseek-v4.1-flash'), false)
  assert.equal(Array.isArray(refreshed.cliProviders) && refreshed.cliProviders.length === 4, true)
  const deleted = await api('/models/config', { action: 'delete_model', id: 'cli:workbuddy/deepseek-v4.1-flash' })
  assert.equal(deleted.customModels.some(m => m.id === 'cli:workbuddy/deepseek-v4.1-flash'), false)
})
