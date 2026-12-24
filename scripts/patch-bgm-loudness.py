"""BGM 修复：① mode=none 但选了曲子也能响；② 响度归一到目标 LUFS（比原来明显一点但不盖旁白）。

原来三个坑：
    a) 默认配置 bgmMode='none'，用户只选了预设/文件而没切换"音乐来源"→ 完全不混 BGM；
    b) bgmVolume 是线性系数，0.18×1.58≈0.28（≈ -11 dB），听着偏小；
    c) 完全没有响度校验，不同曲子差别巨大。

改法：
    1) synth_bgm：mode='none' 但有 bgm 路径/非空 preset → 视为 file/builtin 并打印提示；
    2) 音量改为「目标 LUFS 归一」：measure_loudness 量 BGM，压到 bgmTargetLufs（默认 -24，
       比解说的 -14 低 10 dB），再乘用户音量系数；系数上限 0.95，靠 sidechain 闪避防盖；
    3) 出片日志打印：曲子响度 / 目标 / 最终系数 / ducking 状态，便于核对。
"""

from __future__ import annotations

import pathlib

P = pathlib.Path(__file__).resolve().parents[1] / 'pipeline/runner.py'
text = P.read_text(encoding="utf-8")

if "bgmTargetLufs" in text:
    print("已改过，跳过")
    raise SystemExit(0)

# ── 1) mode 宽进 ───────────────────────────────────────────────────────────
old_mode = '''    mode = str(config.get("bgmMode") or ("file" if str(config.get("bgm") or "").strip() else "none")).lower()
    if mode == "none":
        return None'''
new_mode = '''    mode = str(config.get("bgmMode") or ("file" if str(config.get("bgm") or "").strip() else "none")).lower()
    if mode == "none":
        # 宽进：用户选了文件/预设但没切"音乐来源"时，仍然把 BGM 混进去，而不是静默不加
        if str(config.get("bgm") or "").strip():
            mode = "file"
            emit(phase="render", progress=86, message="BGM：检测到已选音乐文件（来源为「无」），按本地文件混入")
        elif str(config.get("bgmPreset") or "").strip() not in ("", "none"):
            mode = "builtin"
            emit(phase="render", progress=86, message="BGM：检测到已选内置音色（来源为「无」），按内置铺底混入")
        else:
            return None'''
if old_mode not in text:
    raise SystemExit("synth_bgm mode 段未命中")
text = text.replace(old_mode, new_mode, 1)

# ── 2) 音量：LUFS 归一 ────────────────────────────────────────────────────
old_vol = '''    try:
        bgm_volume = float(config.get("bgmVolume") if config.get("bgmVolume") is not None else 0.26)
    except (TypeError, ValueError):
        bgm_volume = 0.26
    try:
        bgm_gain_db = float(config.get("bgmGainDb") if config.get("bgmGainDb") is not None else 4.0)
    except (TypeError, ValueError):
        bgm_gain_db = 4.0
    # 用户实测 BGM 偏小：默认再抬 4 dB，上限压到 0.9 防盖过解说
    bgm_volume = bgm_volume * (10 ** (max(-12.0, min(12.0, bgm_gain_db)) / 20.0))
    bgm_volume = max(0.0, min(0.9, bgm_volume))'''
new_vol = '''    try:
        bgm_volume = float(config.get("bgmVolume") if config.get("bgmVolume") is not None else 0.40)
    except (TypeError, ValueError):
        bgm_volume = 0.40
    try:
        bgm_gain_db = float(config.get("bgmGainDb") if config.get("bgmGainDb") is not None else 2.0)
    except (TypeError, ValueError):
        bgm_gain_db = 2.0
    try:
        target_lufs = float(config.get("bgmTargetLufs") if config.get("bgmTargetLufs") is not None else -24.0)
    except (TypeError, ValueError):
        target_lufs = -24.0
    # 响度归一：把曲子压/抬到 target_lufs，再乘用户音量系数（默认 0.40 ≈ 再低 8 dB）
    measure_path = config.get("_bgmPath") or ""
    measured = None
    try:
        if measure_path:
            measured = measure_loudness(measure_path)
    except Exception:  # noqa: BLE001
        measured = None
    normalize = 1.0
    if measured is not None:
        normalize = 10 ** ((target_lufs - measured) / 20.0)
        normalize = max(0.05, min(6.0, normalize))
    bgm_volume = bgm_volume * normalize * (10 ** (max(-12.0, min(12.0, bgm_gain_db)) / 20.0))
    # 上限 0.95：真正的防盖靠 sidechain 闪避，不靠把音乐压死
    bgm_volume = max(0.0, min(0.95, bgm_volume))
    emit(phase="render", progress=88,
         message=(f"BGM：实测 {measured:.1f} LUFS → 目标 {target_lufs:.0f} LUFS，"
                  f"归一 ×{normalize:.2f}，最终音量 {bgm_volume:.2f}，"
                  f"闪避 {'开' if bgm_duck(config) else '关'}") if measured is not None
         else f"BGM：最终音量 {bgm_volume:.2f}（曲子响度未量到，按系数混音）")'''
if old_vol not in text:
    raise SystemExit("音量段未命中")
text = text.replace(old_vol, new_vol, 1)

# ── 3) 把 BGM 路径塞进 config，供上面测量 ────────────────────────────────
old_call = '''    bgm = synth_bgm(config, work, duration)'''
new_call = '''    bgm = synth_bgm(config, work, duration)
    if bgm:
        config["_bgmPath"] = str(bgm)'''
if old_call not in text:
    raise SystemExit("synth_bgm 调用点未命中")
text = text.replace(old_call, new_call, 1)

P.write_text(text, encoding="utf-8")
print("BGM：宽进 + LUFS 归一 + 日志 已加")
