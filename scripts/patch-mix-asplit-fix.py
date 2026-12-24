"""真正的原因（第 N 次定位）：BGM+原声同开时，滤镜图把 [voiceA] 用了两次 → ffmpeg 失败 →
render 落回"只拷画面"，成片没有任何旁白。

渲染时实际生成的滤镜：
    [voice]asplit=2[voiceA][voiceB];
    [bgmraw][voiceB]sidechaincompress=...[bgmd];
    [origraw][voiceA]sidechaincompress=...[origd];   ← 这里消耗了 [voiceA]
    [voiceA][bgmd][origd]amix=inputs=3...            ← 又用 [voiceA] → 图非法

修法：需要几处 sidechain 就拆几路（asplit=3），旁白本体单独留一路进 amix。
"""

from __future__ import annotations

import pathlib

P = pathlib.Path(__file__).resolve().parents[1] / 'pipeline/runner.py'
text = P.read_text(encoding="utf-8")

if "asplit=3[voiceA][voiceB][voiceC]" in text:
    print("已改过")
    raise SystemExit(0)

old = '''    if bgm_duck(config):
        parts = f"{head}[voice];{body};[voice]asplit=2[voiceA][voiceB];"
        parts += "[bgmraw][voiceB]sidechaincompress=threshold=0.04:ratio=8:attack=15:release=320[bgmd];"
        if has_original:
            parts += (
                f"{original_chain}[origraw][voiceA]"
                "sidechaincompress=threshold=0.05:ratio=6:attack=12:release=300[origd];"
            )
            parts += "[voiceA][bgmd][origd]amix=inputs=3:duration=first:dropout_transition=0:normalize=0[outa]"
        else:
            parts += "[voiceA][bgmd]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[outa]"
        return parts'''
new = '''    if bgm_duck(config):
        if has_original:
            # 旁白要同时给两处当 sidechain + 自己进 amix → 必须拆三路
            parts = f"{head}[voice];{body};[voice]asplit=3[voiceA][voiceB][voiceC];"
            parts += "[bgmraw][voiceB]sidechaincompress=threshold=0.04:ratio=8:attack=15:release=320[bgmd];"
            parts += (
                f"{original_chain}[origraw][voiceC]"
                "sidechaincompress=threshold=0.05:ratio=6:attack=12:release=300[origd];"
            )
            parts += "[voiceA][bgmd][origd]amix=inputs=3:duration=first:dropout_transition=0:normalize=0[outa]"
            return parts
        parts = f"{head}[voice];{body};[voice]asplit=2[voiceA][voiceB];"
        parts += "[bgmraw][voiceB]sidechaincompress=threshold=0.04:ratio=8:attack=15:release=320[bgmd];"
        parts += "[voiceA][bgmd]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[outa]"
        return parts'''
if old not in text:
    raise SystemExit("找不到 duck 分支")
text = text.replace(old, new, 1)

# 无 duck 但有原声：同样要拆两路（origd 用 voiceB，voice 本体进 amix）
old2 = '''    parts = f"{head}[voice];{body};"
    if has_original:
        parts += (
            f"{original_chain}[origraw][voice]"
            "sidechaincompress=threshold=0.05:ratio=6:attack=12:release=300[origd];"
        )
        return parts + "[voice][bgmraw][origd]amix=inputs=3:duration=first:dropout_transition=0:normalize=0[outa]"
    return parts + "[voice][bgmraw]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[outa]"'''
new2 = '''    parts = f"{head}[voice];{body};"
    if has_original:
        parts += "[voice]asplit=2[voiceA][voiceB];"
        parts += (
            f"{original_chain}[origraw][voiceB]"
            "sidechaincompress=threshold=0.05:ratio=6:attack=12:release=300[origd];"
        )
        return parts + "[voiceA][bgmraw][origd]amix=inputs=3:duration=first:dropout_transition=0:normalize=0[outa]"
    return parts + "[voice][bgmraw]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[outa]"'''
if old2 not in text:
    raise SystemExit("找不到非 duck 分支")
text = text.replace(old2, new2, 1)

P.write_text(text, encoding="utf-8")
print("已修：BGM+原声同开时把旁白拆三路，避免 [voiceA] 被用两次")
