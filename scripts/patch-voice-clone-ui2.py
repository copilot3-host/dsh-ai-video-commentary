"""在配音页真正插入音色克隆区块（用唯一锚点，替换旧的「不提供」说明）。"""

from __future__ import annotations

import pathlib

MAIN = pathlib.Path(__file__).resolve().parents[1] / 'web/src/main.jsx'
ui = MAIN.read_text(encoding="utf-8")

old_note = """            <div className="notes">
              <p>edge-tts 在线合成；音色克隆需 GPU/云端，本插件不提供。</p>
            </div>"""
if old_note not in ui:
    raise SystemExit("找不到旧说明块")

block = """            <div className="frow" style={{ alignItems: 'flex-start', gap: 10 }}>
              <label>音色克隆</label>
              <div style={{ flex: 1, display: 'grid', gap: 6 }}>
                <label className="thint" style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
                  <input type="checkbox"
                    checked={Boolean(config.voiceClone?.enabled)}
                    onChange={(event) => set({ voiceClone: { ...(config.voiceClone || {}), enabled: event.target.checked } })} />
                  用「主角本人声音」配音（需要本机跑克隆服务：GPT-SoVITS / CosyVoice，接口 /tts）
                </label>
                <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                  <input style={{ flex: '1 1 220px' }} placeholder="克隆服务地址，例如 http://127.0.0.1:9880"
                    value={config.voiceClone?.url || ''}
                    onChange={(event) => set({ voiceClone: { ...(config.voiceClone || {}), url: event.target.value } })} />
                  <input style={{ flex: '1 1 220px' }} placeholder="参考音 wav 路径"
                    value={config.voiceClone?.refAudio || ''}
                    onChange={(event) => set({ voiceClone: { ...(config.voiceClone || {}), refAudio: event.target.value } })} />
                </div>
                <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                  <input style={{ flex: '1 1 240px' }} placeholder="参考音说的那句台词（prompt_text）"
                    value={config.voiceClone?.promptText || ''}
                    onChange={(event) => set({ voiceClone: { ...(config.voiceClone || {}), promptText: event.target.value } })} />
                  <button type="button" className="fbtn ghost" onClick={async () => {
                    try {
                      const first = (materials || []).find((item) => item.path)
                      if (!first) { fail('先在「素材」页选一部剧'); return }
                      const start = Number(window.prompt('从第几秒开始截？（默认 10）', '10') || 10)
                      const end = Number(window.prompt('到第几秒？（默认 16，3–6 秒最好）', '16') || 16)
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
                <span className="thint">开启后每一句都发克隆服务合成；服务不在线自动回落 edge-tts，配音不会失败。</span>
              </div>
            </div>
            <div className="notes">
              <p>默认 edge-tts 在线合成；勾选上面的「音色克隆」并填好服务地址 + 参考音，才会用主角声音。</p>
            </div>"""

ui = ui.replace(old_note, block, 1)
MAIN.write_text(ui, encoding="utf-8")
print("配音页已插入音色克隆区块")
