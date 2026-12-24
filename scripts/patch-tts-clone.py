"""把克隆配音接进 tts_stage：开启且服务可用时用克隆，否则回落 edge-tts（并记日志）。"""

from __future__ import annotations

import pathlib

P = pathlib.Path(__file__).resolve().parents[1] / 'pipeline/runner.py'
text = P.read_text(encoding="utf-8")

if "voice_clone" in text:
    print("已有克隆接线，跳过")
    raise SystemExit(0)

# 1) import（放在 tts_stage 的 config 读取之前）
old_import = '''    config = project.get("config", {})
    voice = str(config.get("voice") or "zh-CN-XiaoxiaoNeural")'''
new_import = '''    config = project.get("config", {})
    # 音色克隆：开启且服务在线才用，任何异常都回落 edge-tts
    try:
        from voice_clone import clone_available, synthesize as clone_synthesize
    except Exception:  # noqa: BLE001
        clone_available = None  # type: ignore
        clone_synthesize = None  # type: ignore
    clone_ok, clone_why = (False, "未启用")
    if clone_available is not None:
        try:
            clone_ok, clone_why = clone_available(config)
        except Exception as error:  # noqa: BLE001
            clone_ok, clone_why = False, f"{type(error).__name__}"
    print(json.dumps({"phase": "tts", "voiceClone": {"enabled": bool((config.get("voiceClone") or {}).get("enabled")),
                                                     "ok": clone_ok, "why": clone_why}},
                     ensure_ascii=False), flush=True)
    voice = str(config.get("voice") or "zh-CN-XiaoxiaoNeural")'''
if old_import not in text:
    raise SystemExit("找不到 tts_stage 的 config 段")
text = text.replace(old_import, new_import, 1)

# 2) synth_group 里先试克隆
old_group = '''            async with semaphore:
                try:
                    communicate = edge_tts.Communicate(spoken, voice, rate=rate, pitch=pitch, volume=volume)'''
new_group = '''            async with semaphore:
                try:
                    if clone_ok and clone_synthesize is not None:
                        ok_clone, detail = await asyncio.to_thread(
                            clone_synthesize, spoken, str(raw), config
                        )
                        if ok_clone:
                            produced.append((index, raw))
                            return index, raw
                        print(json.dumps({"phase": "tts", "voiceCloneFallback": detail,
                                          "line": index}, ensure_ascii=False), flush=True)
                    communicate = edge_tts.Communicate(spoken, voice, rate=rate, pitch=pitch, volume=volume)'''
if old_group not in text:
    raise SystemExit("找不到 synth_group 的 edge 调用")
text = text.replace(old_group, new_group, 1)

P.write_text(text, encoding="utf-8")
print("tts_stage 已接克隆（失败回落 edge-tts）")
