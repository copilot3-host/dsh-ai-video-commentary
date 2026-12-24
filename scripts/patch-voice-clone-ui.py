"""音色克隆：宿主路由 + 配音页 UI 区块。

路由：
    GET  /api/ai-video/voice/clone        探测克隆服务是否可用
    POST /api/ai-video/voice/reference    {video,start,end} → 截参考音 wav
"""

from __future__ import annotations

import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]

# 0) 参考音提取加存在性检查
VC = ROOT / "pipeline" / "voice_clone.py"
vt = VC.read_text(encoding="utf-8")
if "源视频不存在" not in vt:
    old = '''    if end <= start:
        raise ValueError("时间区间不合法")'''
    new = '''    if not Path(video).is_file():
        raise FileNotFoundError(f"源视频不存在: {video}")
    if end <= start:
        raise ValueError("时间区间不合法")'''
    vt = vt.replace(old, new, 1)
    VC.write_text(vt, encoding="utf-8")
    print("voice_clone：加了源视频存在性检查")

# 1) 宿主路由
HOST = ROOT / "dsh" / "index.js"
js = HOST.read_text(encoding="utf-8")

if "/voice/clone" in js:
    print("宿主已有 voice 路由，跳过")
else:
    routes = '''
    // ── 音色克隆 ──────────────────────────────────────────────────────────
    if (path === `${PREFIX}/voice/clone` && method === 'GET') {
      const projectId = String(url.searchParams.get('projectId') || '')
      let config = {}
      if (projectId) {
        try { config = (await loadProject(projectId)).config || {} } catch { config = {} }
      }
      const code = [
        'import json, sys',
        'sys.path.insert(0, ' + JSON.stringify(join(PKG, 'pipeline')) + ')',
        'import voice_clone',
        'cfg = json.loads(sys.stdin.read() or "{}")',
        'ok, why = voice_clone.clone_available({"voiceClone": cfg})',
        'print(json.dumps({"ok": ok, "why": why}, ensure_ascii=False))'
      ].join('\\n')
      const result = await runPython(['-c', code], { timeoutMs: 30000 })
      let payload = { ok: false, why: '探测失败' }
      try { payload = JSON.parse((result.out || '').trim().split('\\n').pop()) } catch { /* keep default */ }
      return sendJson(res, 200, { ...payload, config: config.voiceClone || null })
    }

    if (path === `${PREFIX}/voice/reference` && method === 'POST') {
      const body = await readBody(req)
      const video = String(body.video || '')
      if (!video || !existsSync(video)) return sendJson(res, 400, { ok: false, error: '源视频不存在' })
      const target = join(DATA_ROOT, 'ref', `${Date.now()}-${Math.round(Number(body.start) || 0)}.wav`)
      await mkdir(dirname(target), { recursive: true })
      const code = [
        'import json, sys',
        'sys.path.insert(0, ' + JSON.stringify(join(PKG, 'pipeline')) + ')',
        'import voice_clone',
        'req = json.loads(sys.stdin.read())',
        'print(json.dumps(voice_clone.extract_reference(req["video"], req["start"], req["end"], req["target"]), ensure_ascii=False))'
      ].join('\\n')
      const spec = JSON.stringify({ video, start: Number(body.start) || 0, end: Number(body.end) || 8, target })
      const specFile = join(DATA_ROOT, `.voice-ref-${Date.now()}.json`)
      await writeFile(specFile, spec, 'utf8')
      const result = await runPython(['-c', code], { timeoutMs: 120000 })
      rm(specFile, { force: true }).catch(() => {})
      let payload = null
      try { payload = JSON.parse((result.out || '').trim().split('\\n').pop()) } catch { payload = null }
      if (!payload) return sendJson(res, 500, { ok: false, error: (result.err || '提取失败').slice(-400) })
      return sendJson(res, 200, { ok: true, ...payload, url: `${PREFIX}/media?path=${encodeURIComponent(payload.path)}` })
    }
'''
    anchor = "    if (path === `${PREFIX}/review` && method === 'GET') {"
    if anchor not in js:
        raise SystemExit("找不到 review 路由锚点")
    js = js.replace(anchor, routes + anchor, 1)
    HOST.write_text(js, encoding="utf-8")
    print("宿主已加 /voice/clone 与 /voice/reference")

# 2) 配音页 UI
MAIN = ROOT / "web" / "src" / "main.jsx"
ui = MAIN.read_text(encoding="utf-8")
if "音色克隆" in ui:
    print("面板已有音色克隆区块")
else:
    block = '''          <div className="frow" style={{ alignItems: 'flex-start', gap: 10 }}>
            <label>音色克隆</label>
            <div style={{ flex: 1, display: 'grid', gap: 6 }}>
              <label className="thint" style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
                <input type="checkbox"
                  checked={Boolean(config.voiceClone?.enabled)}
                  onChange={(event) => set({ voiceClone: { ...(config.voiceClone || {}), enabled: event.target.checked } })} />
                用「主角本人声音」配音（需要本机跑一个克隆服务，如 GPT-SoVITS / CosyVoice）
              </label>
              <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                <input style={{ flex: '1 1 200px' }} placeholder="克隆服务地址，例如 http://127.0.0.1:9880"
                  value={config.voiceClone?.url || ''}
                  onChange={(event) => set({ voiceClone: { ...(config.voiceClone || {}), url: event.target.value } })} />
                <input style={{ flex: '1 1 200px' }} placeholder="参考音 wav 路径"
                  value={config.voiceClone?.refAudio || ''}
                  onChange={(event) => set({ voiceClone: { ...(config.voiceClone || {}), refAudio: event.target.value } })} />
              </div>
              <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                <input style={{ flex: '1 1 220px' }} placeholder="参考音对应的台词（prompt_text）"
                  value={config.voiceClone?.promptText || ''}
                  onChange={(event) => set({ voiceClone: { ...(config.voiceClone || {}), promptText: event.target.value } })} />
                <button type="button" className="fbtn ghost" onClick={async () => {
                  try {
                    const first = materials.find((item) => item.path)
                    if (!first) { fail('先在「素材」页添加并选中素材'); return }
                    const start = Number(prompt('从第几秒开始截？（默认 10）') || 10)
                    const end = Number(prompt('到第几秒？（默认 16，最长 6 秒最佳）') || 16)
                    const result = await api('/voice/reference', {
                      method: 'POST', body: JSON.stringify({ video: first.path, start, end })
                    })
                    set({ voiceClone: { ...(config.voiceClone || {}), refAudio: result.path } })
                    ok(`已截参考音 ${result.seconds}s → ${result.path}`)
                  } catch (error) {
                    fail(String(error.message || error))
                  }
                }}>从原片截一段主角台词</button>
                <button type="button" className="fbtn ghost" onClick={async () => {
                  try {
                    const result = await api(`/voice/clone?projectId=${encodeURIComponent(project?.id || '')}`)
                    if (result.ok) ok('克隆服务在线，可以开始配音')
                    else fail(`克隆不可用：${result.why}（会自动回落系统音色）`)
                  } catch (error) {
                    fail(String(error.message || error))
                  }
                }}>测试克隆服务</button>
              </div>
              <span className="thint">说明：真克隆必须本机跑服务；服务不在时自动回落 edge-tts，不会让配音失败。</span>
            </div>
          </div>
'''
    anchor2 = '''        {tab === 'voice' ? (
          <div className="pane-card">
            <div className="setgrid">'''
    if anchor2 not in ui:
        raise SystemExit("找不到配音页锚点")
    ui = ui.replace(anchor2, anchor2 + "\n" + block, 1)
    MAIN.write_text(ui, encoding="utf-8")
    print("配音页已加音色克隆区块")

print("done")
