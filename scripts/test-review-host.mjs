// Run with node --test scripts/test-review-host.mjs. Set DSH_AI_VIDEO_FFMPEG
// and DSH_AI_VIDEO_FFPROBE to include the real-media checks.
import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import http from 'node:http'
import { cp, mkdir, mkdtemp, readFile, rm, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { dirname, join } from 'node:path'
import { setTimeout as delay } from 'node:timers/promises'
import test from 'node:test'
import { fileURLToPath, pathToFileURL } from 'node:url'

const repo = dirname(dirname(fileURLToPath(import.meta.url)))

test('review and project HTTP contracts', async (t) => {
  const temp = await mkdtemp(join(tmpdir(), 'dsh-review-test-'))
  const pkg = join(temp, 'plugin')
  const data = join(temp, 'data')
  const reviews = join(data, 'review')
  process.env.DSH_AI_VIDEO_ROOT = data
  process.env.DSH_AI_VIDEO_REVIEW_ROOT = reviews
  process.env.DSH_AI_VIDEO_PYTHON ||= 'python'
  process.env.DSH_AI_VIDEO_GATEWAY = 'http://127.0.0.1:1/v1'
  process.env.DSH_AI_VIDEO_GATEWAY_KEY = 'local-test'
  t.after(() => rm(temp, { recursive: true, force: true }))
  await mkdir(join(pkg, 'pipeline'), { recursive: true })
  for (const name of ['dsh', 'lib', 'package.json', 'pipeline']) {
    await cp(join(repo, name), join(pkg, name), { recursive: true })
  }
  // A deterministic completion gate lets an edit arrive while the job is alive.
  await writeFile(join(pkg, 'pipeline', 'runner.py'), [
    'import sys, time', 'from pathlib import Path', 'p = Path(sys.argv[-1])',
    'for _ in range(500):', "    if not (p / 'hold').exists(): break", '    time.sleep(0.02)'
  ].join('\n'))
  let handler
  const { apply } = await import(pathToFileURL(join(pkg, 'dsh', 'index.js')))
  apply({ effect: fn => fn(), webServer: { register(route) { handler = route.handler } } })
  const server = http.createServer(handler)
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve))
  t.after(() => new Promise(resolve => server.close(resolve)))
  const base = 'http://127.0.0.1:' + server.address().port + '/api/ai-video'
  const api = async (path, body) => {
    const response = await fetch(base + path, body === undefined ? {} : {
      method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(body)
    })
    const payload = await response.json()
    assert.equal(response.status, 200, JSON.stringify(payload))
    return payload
  }

  const { project } = await api('/projects', { name: '剪辑测试', materials: [{ path: '素材.mp4' }], config: { fps: 25 } })
  const path = '/projects/' + encodeURIComponent(project.id)
  const projectDir = join(data, project.id)
  await mkdir(join(projectDir, 'output'))
  await mkdir(join(projectDir, 'work'))
  await writeFile(join(projectDir, 'output', 'edl.json'), '[{"start":1}]')
  await writeFile(join(projectDir, 'work', 'voice.m4a'), 'audio')
  assert.equal((await api(path + '/edl')).rows.length, 1)
  assert.equal((await api(path + '/edl', { index: 0, delta: 1 })).start, 2)
  assert.equal((await api(path + '/voice')).bytes, 5)
  await writeFile(join(projectDir, 'hold'), '')
  await api(path + '/run', { mode: 'plan' })
  await api(path + '/update', { config: { fps: 30, voiceClone: { enabled: true } } })
  assert.equal((await api(path)).project.materials.length, 1)
  await api(path + '/update', { materials: [] })
  await rm(join(projectDir, 'hold'))
  for (let n = 0; n < 150 && (await api(path)).project.lastPhase !== 'done'; n++) await delay(20)
  const saved = (await api(path)).project
  assert.equal(saved.lastPhase, 'done')
  assert.equal(saved.config.fps, 30)
  assert.deepEqual(saved.materials, [])
  assert.match((await api('/voice/clone?projectId=' + encodeURIComponent(project.id))).why, /没填克隆服务地址/)
  const batch = await api('/batch', { name: '长'.repeat(58), count: 2, mode: 'plan' })
  const ids = batch.projects.map(row => row.id)
  assert.equal(new Set(ids).size, 2)
  for (const id of ids) {
    const p = '/projects/' + encodeURIComponent(id)
    for (let n = 0; n < 150 && (await api(p)).project.lastPhase !== 'done'; n++) await delay(20)
    assert.equal((await api(p)).project.lastPhase, 'done')
    assert.equal(JSON.parse(await readFile(join(data, id, 'project.json'))).id, id)
  }

  await t.test('reference, highlight and simultaneous recuts use distinct inputs and outputs',
    { skip: !process.env.DSH_AI_VIDEO_FFMPEG || !process.env.DSH_AI_VIDEO_FFPROBE }, async () => {
      const dir = join(temp, '素材')
      await mkdir(dir)
      const video = join(dir, '1.mp4')
      execFileSync(process.env.DSH_AI_VIDEO_FFMPEG, ['-v', 'error', '-f', 'lavfi', '-i', 'color=blue:s=96x96:r=12',
        '-f', 'lavfi', '-i', 'sine=frequency=300', '-t', '8', '-c:v', 'libx264', '-c:a', 'aac', video])
      const ref = await api('/voice/reference', { video, start: 1, end: 4 })
      assert.ok(ref.bytes > 1000)
      const { runId } = await api('/review', { video, materials: [video] })
      await writeFile(join(reviews, runId, '03-assets.json'), JSON.stringify({ beats: [
        { id: 'b01', episode: 1, start: '00:00:01,000', seconds: 4, importance: 5 }
      ] }))
      const high = await api('/review/' + runId + '/highlight', { target: 4 })
      assert.equal(high.segments, 1)
      assert.ok(high.bytes > 0)
      const cuts = await Promise.all([api('/recut', { dir }), api('/recut', { dir })])
      assert.notEqual(cuts[0].file, cuts[1].file)
      for (const cut of cuts) assert.ok((await readFile(cut.file)).length > 0)
    })
})
