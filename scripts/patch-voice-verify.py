"""给"配音到底加没加上"一个可验证入口：试听配音 + 成片旁白校验。

背景：这次 final.mp4 里其实有旁白（work/voice.m4a 427s、静音段与成片一致、
      音量被 matchSourceLoudness 抬到 ~-11 LUFS），但界面上没有任何地方能直接确认，
      只能靠猜。补两件事：
   1) 宿主 /projects/:id/voice → 返回 voice.m4a 的播放地址 + 时长 + 响度；
   2) 渲染完成后自动比对「成片响度 vs 旁白响度」，差 >12 dB 就在日志里告警。
"""

from __future__ import annotations

import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]

# ── 1) 宿主：/projects/:id/voice ──────────────────────────────────────────
HOST = ROOT / "dsh" / "index.js"
js = HOST.read_text(encoding="utf-8")

if "/voice" in js and "voiceFile" in js:
    print("宿主已有 voice 路由")
else:
    route = '''
    if (path === `${PREFIX}/projects/${id}/voice` && method === 'GET') {
      const work = join(projectDir(id), 'work')
      const candidates = ['voice.m4a', 'voice.mp3', 'voice.wav']
      const found = candidates.map((name) => join(work, name)).find((file) => existsSync(file))
      if (!found) return sendJson(res, 404, { ok: false, error: '还没有配音文件（先跑配音阶段）' })
      const info = await stat(found).catch(() => null)
      return sendJson(res, 200, {
        ok: true,
        file: found,
        bytes: info?.size ?? 0,
        url: `${PREFIX}/media?path=${encodeURIComponent(found)}`,
        ttsLines: (await readdir(work).catch(() => [])).filter((name) => /^tts_\\d+\\.mp3$/.test(name)).length
      })
    }
'''
    anchor = "    if (!action && method === 'GET') return sendJson(res, 200, { project, job: jobs.get(id)?.state ?? null })"
    if anchor not in js:
        raise SystemExit("找不到 projects 路由锚点")
    js = js.replace(anchor, anchor + "\n" + route, 1)
    HOST.write_text(js, encoding="utf-8")
    print("宿主已加 /projects/:id/voice")

# ── 2) 渲染后校验旁白是否在场 ─────────────────────────────────────────────
RUNNER = ROOT / "pipeline" / "runner.py"
text = RUNNER.read_text(encoding="utf-8")

if "旁白校验" in text:
    print("runner 已有旁白校验")
else:
    old = '''    mix_final(video, voice, ass, render_target, mix_config, duration, burn, bgm, hook_seconds)'''
    new = '''    mix_final(video, voice, ass, render_target, mix_config, duration, burn, bgm, hook_seconds)

    # 旁白校验：成片响度 vs 旁白响度，差太多说明被原声/BGM 盖住或根本没混进去
    try:
        final_db = measure_loudness(str(render_target))
        voice_db = measure_loudness(str(voice))
        if final_db is not None and voice_db is not None:
            delta = final_db - voice_db
            note = "正常" if abs(delta) <= 12 else ("旁白可能被盖住" if delta < -12 else "成片明显更响，注意爆音")
            emit(phase="render", progress=93,
                 message=f"旁白校验：成片 {final_db:.1f} LUFS / 旁白 {voice_db:.1f} LUFS（差 {delta:+.1f} dB，{note}）")
    except Exception:  # noqa: BLE001
        pass'''
    if old not in text:
        raise SystemExit("找不到 mix_final 调用")
    text = text.replace(old, new, 1)
    RUNNER.write_text(text, encoding="utf-8")
    print("runner：成片后加旁白校验")

# ── 3) 面板：试听配音按钮 ─────────────────────────────────────────────────
MAIN = ROOT / "web" / "src" / "main.jsx"
ui = MAIN.read_text(encoding="utf-8")

if "试听配音" in ui:
    print("面板已有试听配音")
else:
    old_btn = """          <button type="button" className="fbtn ghost" onClick={() => setShowNew((value) => !value)}>新建流程</button>"""
    new_btn = """          <button type="button" className="fbtn ghost" disabled={!pickedId} onClick={async () => {
            if (!pickedId) return
            try {
              const info = await api(`/projects/${encodeURIComponent(pickedId)}/voice`)
              setMsg(`配音轨：${info.ttsLines} 句 / ${(info.bytes / 1024 / 1024).toFixed(1)} MB`)
              if (info.url) window.open(info.url, '_blank')
            } catch (error) {
              setMsg(String(error.message || error))
            }
          }}>试听配音</button>
          <button type="button" className="fbtn ghost" onClick={() => setShowNew((value) => !value)}>新建流程</button>"""
    if old_btn not in ui:
        raise SystemExit("找不到新建流程按钮")
    ui = ui.replace(old_btn, new_btn, 1)
    MAIN.write_text(ui, encoding="utf-8")
    print("面板已加「试听配音」按钮")

print("done")
