"""字幕滑杆生效的关键：ratio 优先 + 跳过两个自动压小的钳制。

上一版补丁没匹配上（文本对不上），且实测发现即使给了 ratio，后面还有两处会把字号压小：
    ① `if cover_height > 0:` 用原字幕高度覆盖
    ② `font_size = max(24, min(font_size, fitted))` 用「最长一句放得下」压
滑杆给的是"用户明确要的大小"，这两处必须让路（改为：滑杆值只受画布上限约束）。
"""

from __future__ import annotations

import pathlib

P = pathlib.Path(__file__).resolve().parents[1] / 'pipeline/runner.py'
text = P.read_text(encoding="utf-8")

if "explicit_ratio" in text:
    print("已改过，跳过")
    raise SystemExit(0)

old1 = '''ratio = SUBTITLE_SIZE_RATIO.get(str(style.get("size") or "medium").lower(), SUBTITLE_SIZE_RATIO["medium"])
# 解说字幕默认放大 25%（可在项目 config.subtitleScale 覆盖）
scale = float(style.get("scale") or 1.25)
font_size = max(12, int(round(height * ratio * max(0.6, min(2.0, scale)))))'''
new1 = '''# 滑杆给的 ratio 是"最终比例"，优先级最高；没给才用档位 + 默认放大 1.25
explicit_ratio = None
try:
    if style.get("ratio") not in (None, ""):
        explicit_ratio = max(0.03, min(0.14, float(style["ratio"])))
except (TypeError, ValueError):
    explicit_ratio = None
if explicit_ratio:
    ratio = explicit_ratio
    scale = 1.0
else:
    ratio = SUBTITLE_SIZE_RATIO.get(str(style.get("size") or "medium").lower(), SUBTITLE_SIZE_RATIO["medium"])
    scale = float(style.get("scale") or 1.25)
font_size = max(12, int(round(height * ratio * max(0.6, min(2.0, scale)))))'''
if old1 not in text:
    raise SystemExit("ratio 段未命中")
text = text.replace(old1, new1, 1)

old2 = '''if cover_height > 0:
    font_size = max(24, min(int(round(height * 0.12)), int(round(height * cover_height * 0.82))))'''
new2 = '''if cover_height > 0 and not explicit_ratio:
    font_size = max(24, min(int(round(height * 0.12)), int(round(height * cover_height * 0.82))))'''
if old2 not in text:
    raise SystemExit("cover_height 段未命中")
text = text.replace(old2, new2, 1)

old3 = '''if longest > 0:
    available = max(1, width - 2 * margin_lr)
    fitted = int(available / (longest * 1.02))
    font_size = max(24, min(font_size, fitted))'''
new3 = '''if longest > 0:
    available = max(1, width - 2 * margin_lr)
    fitted = int(available / (longest * 1.02))
    if explicit_ratio:
        # 滑杆模式：字号为用户指定，不因长句压小；只保证不超过画布 18%
        font_size = max(24, min(font_size, int(round(height * 0.18))))
    else:
        font_size = max(24, min(font_size, fitted))'''
if old3 not in text:
    raise SystemExit("fitted 段未命中")
text = text.replace(old3, new3, 1)

P.write_text(text, encoding="utf-8")
print("runner：ratio 优先 + 跳过两处自动压小")
