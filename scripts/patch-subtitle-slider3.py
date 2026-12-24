"""滑杆生效（修正缩进版）：build_ass 里代码是 4 空格缩进，上一版按 0 缩进匹配失败。"""

from __future__ import annotations

import pathlib

P = pathlib.Path(__file__).resolve().parents[1] / 'pipeline/runner.py'
text = P.read_text(encoding="utf-8")

if "explicit_ratio" in text:
    print("已改过，跳过")
    raise SystemExit(0)

I = "    "
old1 = (
    I + 'ratio = SUBTITLE_SIZE_RATIO.get(str(style.get("size") or "medium").lower(), SUBTITLE_SIZE_RATIO["medium"])\n'
    + I + '# 解说字幕默认放大 25%（可在项目 config.subtitleScale 覆盖）\n'
    + I + 'scale = float(style.get("scale") or 1.25)\n'
    + I + 'font_size = max(12, int(round(height * ratio * max(0.6, min(2.0, scale)))))'
)
new1 = (
    I + '# 滑杆给的 ratio 是"最终比例"，优先级最高；没给才用档位 + 默认放大 1.25\n'
    + I + 'explicit_ratio = None\n'
    + I + 'try:\n'
    + I + '    if style.get("ratio") not in (None, ""):\n'
    + I + '        explicit_ratio = max(0.03, min(0.14, float(style["ratio"])))\n'
    + I + 'except (TypeError, ValueError):\n'
    + I + '    explicit_ratio = None\n'
    + I + 'if explicit_ratio:\n'
    + I + '    ratio = explicit_ratio\n'
    + I + '    scale = 1.0\n'
    + I + 'else:\n'
    + I + '    ratio = SUBTITLE_SIZE_RATIO.get(str(style.get("size") or "medium").lower(), SUBTITLE_SIZE_RATIO["medium"])\n'
    + I + '    scale = float(style.get("scale") or 1.25)\n'
    + I + 'font_size = max(12, int(round(height * ratio * max(0.6, min(2.0, scale)))))'
)
if old1 not in text:
    raise SystemExit("ratio 段仍未命中（缩进/文本）")
text = text.replace(old1, new1, 1)

old2 = I + 'if cover_height > 0:\n' + I * 2 + 'font_size = max(24, min(int(round(height * 0.12)), int(round(height * cover_height * 0.82))))'
new2 = I + 'if cover_height > 0 and not explicit_ratio:\n' + I * 2 + 'font_size = max(24, min(int(round(height * 0.12)), int(round(height * cover_height * 0.82))))'
if old2 not in text:
    raise SystemExit("cover_height 段未命中")
text = text.replace(old2, new2, 1)

old3 = (
    I + 'if longest > 0:\n'
    + I * 2 + 'available = max(1, width - 2 * margin_lr)\n'
    + I * 2 + 'fitted = int(available / (longest * 1.02))\n'
    + I * 2 + 'font_size = max(24, min(font_size, fitted))'
)
new3 = (
    I + 'if longest > 0:\n'
    + I * 2 + 'available = max(1, width - 2 * margin_lr)\n'
    + I * 2 + 'fitted = int(available / (longest * 1.02))\n'
    + I * 2 + 'if explicit_ratio:\n'
    + I * 3 + '# 滑杆模式：字号由用户指定，不因长句压小；只受画布 18% 上限约束\n'
    + I * 3 + 'font_size = max(24, min(font_size, int(round(height * 0.18))))\n'
    + I * 2 + 'else:\n'
    + I * 3 + 'font_size = max(24, min(font_size, fitted))'
)
if old3 not in text:
    raise SystemExit("fitted 段未命中")
text = text.replace(old3, new3, 1)

P.write_text(text, encoding="utf-8")
print("runner：ratio 优先 + 跳过两处压小（缩进已对齐）")
