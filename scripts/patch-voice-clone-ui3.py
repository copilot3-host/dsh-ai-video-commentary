"""按真实缩进插入音色克隆区块（14 空格）。"""

from __future__ import annotations

import pathlib

MAIN = pathlib.Path(__file__).resolve().parents[1] / 'web/src/main.jsx'
lines = MAIN.read_text(encoding="utf-8").splitlines()

target_index = None
for index, line in enumerate(lines):
    if "edge-tts 在线合成；音色克隆需 GPU/云端，本插件不提供。" in line:
        target_index = index
        break
if target_index is None:
    raise SystemExit("找不到旧说明行")

indent = " " * 14
block = f'''{indent}<div className="frow" style={{{{ alignItems: 'flex-start', gap: 10 }}}}>
{indent}  <label>音色克隆</label>
{indent}  <div style={{{{ flex: 1, display: 'grid', gap: 6 }}}}>
{indent}    <label className="thint" style={{{{ display: 'flex', gap: 6, alignItems: 'center' }}}}>
{indent}      <input type="checkbox"
{indent}        checked={{Boolean(config.voiceClone?.enabled)}}
{indent}        onChange={{(event) => set({{ voiceClone: {{ ...(config.voiceClone || {{}}), enabled: event.target.checked }} }})}} />
{indent}      用「主角本人声音」配音（需本机跑克隆服务：GPT-SoVITS / CosyVoice，接口 /tts）
{indent}    </label>
{indent}    <div style={{{{ display: 'flex', gap: 6, flexWrap: 'wrap' }}}}>
{indent}      <input style={{{{ flex: '1 1 220px' }}}} placeholder="克隆服务地址，例如 http://127.0.0.1:9880"
{indent}        value={{config.voiceClone?.url || ''}}
{indent}        onChange={{(event) => set({{ voiceClone: {{ ...(config.voiceClone || {{}}), url: event.target.value }} }})}} />
{indent}      <input style={{{{ flex: '1 1 220px' }}}} placeholder="参考音 wav 路径"
{indent}        value={{config.voiceClone?.refAudio || ''}}
{indent}        onChange={{(event) => set({{ voiceClone: {{ ...(config.voiceClone || {{}}), refAudio: event.target.value }} }})}} />
{indent}    </div>
{indent}    <div style={{{{ display: 'flex', gap: 6, flexWrap: 'wrap' }}}}>
{indent}      <input style={{{{ flex: '1 1 240px' }}}} placeholder="参考音说的那句台词（prompt_text）"
{indent}        value={{config.voiceClone?.promptText || ''}}
{indent}        onChange={{(event) => set({{ voiceClone: {{ ...(config.voiceClone || {{}}), promptText: event.target.value }} }})}} />
{indent}      <button type="button" className="fbtn ghost" onClick={{async () => {{
{indent}        try {{
{indent}          const first = (materials || []).find((item) => item.path)
{indent}          if (!first) {{ fail('先在「素材」页选一部剧'); return }}
{indent}          const start = Number(window.prompt('从第几秒开始截？（默认 10）', '10') || 10)
{indent}          const end = Number(window.prompt('到第几秒？（默认 16，3–6 秒最好）', '16') || 16)
{indent}          const result = await api('/voice/reference', {{
{indent}            method: 'POST', body: JSON.stringify({{ video: first.path, start, end }})
{indent}          }})
{indent}          set({{ voiceClone: {{ ...(config.voiceClone || {{}}), refAudio: result.path }} }})
{indent}          ok(`已截参考音 ${{result.seconds}}s → ${{result.path}}`)
{indent}        }} catch (error) {{
{indent}          fail(String(error.message || error))
{indent}        }}
{indent}      }}}}>从原片截一段主角台词</button>
{indent}      <button type="button" className="fbtn ghost" onClick={{async () => {{
{indent}        try {{
{indent}          const result = await api(`/voice/clone?projectId=${{encodeURIComponent(project?.id || '')}}`)
{indent}          if (result.ok) ok('克隆服务在线，可以开始配音')
{indent}          else fail(`克隆不可用：${{result.why}}（会自动回落系统音色）`)
{indent}        }} catch (error) {{
{indent}          fail(String(error.message || error))
{indent}        }}
{indent}      }}}}>测试克隆服务</button>
{indent}    </div>
{indent}    <span className="thint">开启后逐句走克隆服务；服务不在线自动回落 edge-tts，配音不会失败。</span>
{indent}  </div>
{indent}</div>'''

lines[target_index] = f'{indent}  <p>默认 edge-tts 在线合成；勾选上面的「音色克隆」并填好服务地址 + 参考音，才会用主角声音。</p>'
lines.insert(target_index, block)

MAIN.write_text("\n".join(lines) + "\n", encoding="utf-8")
print("已插入音色克隆区块（行号", target_index + 1, "）")
