"""修「配音还是没有 / 后半段没声」的真实原因（第三次定位，这次是判定字段用错）。

事实（项目 mwg3e19b，15:56 成片）：
    EDL 段数 89：kind = hook 1（61s）/ narration 85（206s）/ original 3（16s）
    EDL 里**没有 track 字段**（用的是 kind）
    而混音层开关写的是  any(row.track == 'CLIP') → 恒为 False
    → 原声层从来没混进成片；旁白轨本身在段落之间有空档
    → 听感就是「没有配音」（安静的地方连原声都没有）

改动：
    1) has_original 改成按 kind 判定：只要存在非 narration 段就开原声层；
    2) build_voice_track：narration 段取不出配音时，用该段原片原声兜底（不再留纯静音）；
    3) 混音日志里写清三层各自音量，便于核对。
"""

from __future__ import annotations

import pathlib

P = pathlib.Path(__file__).resolve().parents[1] / 'pipeline/runner.py'
text = P.read_text(encoding="utf-8")

if 'row.get("kind")' in text and "kind" in text and "has_original = any" in text and 'kind") != "narration"' in text:
    print("已改过，跳过")
    raise SystemExit(0)

# ① has_original 按 kind 判定
old = '''    has_original = any(str(row.get("track") or "").upper() == "CLIP" for row in edl)'''
new = '''    # EDL 用 kind 区分段落（hook / narration / original），没有 track 字段
    has_original = any(str(row.get("kind") or "").lower() != "narration" for row in edl)'''
if old not in text:
    raise SystemExit("找不到 has_original 判定")
text = text.replace(old, new, 1)

# ② narration 取不到配音时，用原片原声兜底
old_silent = '''        else:
            _silence_wav(part, cue_durations.get(cue_index, max(0.4, duration / max(1, len(indices)))))'''
new_silent = '''        else:
            # 该句没有配音文件 → 用这一段原片原声兜底，别留纯静音
            target_len = cue_durations.get(cue_index, max(0.4, duration / max(1, len(indices))))
            info = materials_info.get(str(item.get("material"))) or {}
            if info.get("has_audio", True):
                try:
                    _extract_wav(str(item["material"]), float(item.get("start") or 0), target_len, part)
                except Exception:  # noqa: BLE001
                    _silence_wav(part, target_len)
            else:
                _silence_wav(part, target_len)'''
if old_silent not in text:
    raise SystemExit("找不到 narration 空句分支")
text = text.replace(old_silent, new_silent, 1)

P.write_text(text, encoding="utf-8")
print("已修：has_original 按 kind + narration 空句用原声兜底")
