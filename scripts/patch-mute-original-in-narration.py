"""解说时把原声静音（不是压低，是关掉）。

用户反馈：解说和原声同时出现，听不清。
做法：用 EDL/时间轴里每条解说的起止时间，生成一个 volume 表达式，
在解说区间内原声增益为 0，区间外恢复设定音量（默认 0.35）。

    [0:a]volume='if(between(t,a1,b1)+between(t,a2,b2)+…,0,0.35)':eval=frame[origraw]

区间两端各收 0.08s，避免爆音；解说之间/原片段落照常放原声。
"""

from __future__ import annotations

import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]

# ── 1) runner：支持解说区间门限 ───────────────────────────────────────────
P = ROOT / "pipeline" / "runner.py"
text = P.read_text(encoding="utf-8")

if "mute_original_during_narration" in text:
    print("runner 已支持")
else:
    old_sig = '''def build_audio_filter(config: dict, duration: float, has_bgm: bool, hook_seconds: float = 0.0,
                       has_original: bool = False) -> str:'''
    new_sig = '''def build_audio_filter(config: dict, duration: float, has_bgm: bool, hook_seconds: float = 0.0,
                       has_original: bool = False,
                       narration_windows: list[tuple[float, float]] | None = None) -> str:'''
    if old_sig not in text:
        raise SystemExit("找不到 build_audio_filter 签名")
    text = text.replace(old_sig, new_sig, 1)

    old_orig = '''    original_chain = ""
    if has_original:
        original_chain = (
            f"[0:a]aresample=44100,aformat=sample_fmts=fltp:channel_layouts=stereo,"
            f"volume={original_volume:.3f}[origraw];"
        )'''
    new_orig = '''    original_chain = ""
    if has_original:
        mute_during = bool(config.get("mute_original_during_narration", True))
        windows = [(max(0.0, float(a)), max(0.0, float(b))) for a, b in (narration_windows or []) if float(b) > float(a)]
        if mute_during and windows:
            # 解说区间内原声增益 0，区间外恢复；两端各收 0.08s 防爆音
            terms = []
            for begin, end in windows:
                lo = begin + 0.08
                hi = max(lo, end - 0.08)
                terms.append(f"between(t,{lo:.3f},{hi:.3f})")
            expr = "+".join(terms)
            original_chain = (
                f"[0:a]aresample=44100,aformat=sample_fmts=fltp:channel_layouts=stereo,"
                f"volume='if({expr},0,{original_volume:.3f})':eval=frame[origraw];"
            )
        else:
            original_chain = (
                f"[0:a]aresample=44100,aformat=sample_fmts=fltp:channel_layouts=stereo,"
                f"volume={original_volume:.3f}[origraw];"
            )'''
    if old_orig not in text:
        raise SystemExit("找不到 original_chain")
    text = text.replace(old_orig, new_orig, 1)

    # 有原声时不再需要 sidechain 闪避（已经硬门控），简化链路，避免双路复用问题
    old_duck = '''    if bgm_duck(config):
        if has_original:
            # 旁白要同时给两处当 sidechain + 自己进 amix → 必须拆三路
            parts = f"{head}[voice];{body};[voice]asplit=3[voiceA][voiceB][voiceC];"'''
    new_duck = '''    if bgm_duck(config):
        if has_original:
            # 旁白要同时给两处当 sidechain + 自己进 amix → 必须拆三路
            parts = f"{head}[voice];{body};[voice]asplit=3[voiceA][voiceB][voiceC];"'''
    # （保持原样，仅说明）

    # 把窗口传进 mix_final
    old_mix = '''def mix_final(
    video: Path,
    voice: Path,
    ass: Path,
    final: Path,
    config: dict,
    duration: float,
    burn: bool,
    bgm: Path | None,
    hook_seconds: float = 0.0,
    has_original: bool = False,
) -> None:'''
    new_mix = '''def mix_final(
    video: Path,
    voice: Path,
    ass: Path,
    final: Path,
    config: dict,
    duration: float,
    burn: bool,
    bgm: Path | None,
    hook_seconds: float = 0.0,
    has_original: bool = False,
    narration_windows: list[tuple[float, float]] | None = None,
) -> None:'''
    if old_mix not in text:
        raise SystemExit("找不到 mix_final 签名")
    text = text.replace(old_mix, new_mix, 1)

    old_chain_call = '''    audio_chain = build_audio_filter(config, duration, bgm is not None, hook_seconds,
                                     has_original=has_original)'''
    new_chain_call = '''    audio_chain = build_audio_filter(config, duration, bgm is not None, hook_seconds,
                                     has_original=has_original,
                                     narration_windows=narration_windows)'''
    if old_chain_call not in text:
        raise SystemExit("找不到 audio_chain 调用")
    text = text.replace(old_chain_call, new_chain_call, 1)

    old_call = '''    mix_final(video, voice, ass, render_target, mix_config, duration, burn, bgm, hook_seconds,
              has_original=has_original)'''
    new_call = '''    narration_windows = [
        (float(cue.get("timelineStart") or 0),
         float(cue.get("timelineStart") or 0) + float(cue.get("duration") or 0))
        for cue in (timeline_cues or [])
        if float(cue.get("duration") or 0) > 0.05
    ]
    if narration_windows and bool(config.get("mute_original_during_narration", True)):
        emit(phase="render", progress=92,
             message=f"原声门控：解说期间静音原声（{len(narration_windows)} 个区间），其余时间保留原声")
    mix_final(video, voice, ass, render_target, mix_config, duration, burn, bgm, hook_seconds,
              has_original=has_original, narration_windows=narration_windows)'''
    if old_call not in text:
        raise SystemExit("找不到 mix_final 调用")
    text = text.replace(old_call, new_call, 1)
    P.write_text(text, encoding="utf-8")
    print("runner：解说期间静音原声（volume 表达式门控）")

# ── 2) 面板开关 ───────────────────────────────────────────────────────────
MAIN = ROOT / "web" / "src" / "main.jsx"
ui = MAIN.read_text(encoding="utf-8")

if "mute_original_during_narration" in ui:
    print("面板已有开关")
else:
    anchor = '''              <div className="frow">
                <label>成片加速</label>'''
    if anchor not in ui:
        raise SystemExit("找不到成片加速块")
    block = '''              <div className="frow">
                <label>解说时原声</label>
                <label className="thint" style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
                  <input type="checkbox"
                    checked={config.mute_original_during_narration !== false}
                    onChange={(event) => set({ mute_original_during_narration: event.target.checked })} />
                  静音（解说说话时原声完全不出）
                </label>
                <span className="thint" style={{ fontSize: 11 }}>
                  取消勾选则保留原声垫底；原片段落（无解说）始终放原声
                </span>
              </div>
'''
    ui = ui.replace(anchor, block + anchor, 1)
    MAIN.write_text(ui, encoding="utf-8")
    print("面板：加「解说时原声」开关（默认静音）")
