"""字幕：描边加粗到 4px + 关键词高亮（数字/金额 + 人物名）。

高亮做法：`{\\c&HBBGGRR&}关键词{\\r}` —— `\\r` 回到样式默认色，不会污染整行。
关键词来源：
    1) 数字/金额/时间（正则抓）；
    2) 人物名：读项目 output/characters.json（plot_card 产物），最多取 8 个；
    3) 项目 config.subtitle.highlightKeywords 可手工补充。
"""

from __future__ import annotations

import pathlib

P = pathlib.Path(__file__).resolve().parents[1] / 'pipeline/runner.py'
text = P.read_text(encoding="utf-8")

if "def _highlight_keywords(" in text:
    print("已加过高亮，跳过")
    raise SystemExit(0)

# ── 1) 描边默认 4px（上限 8） ──────────────────────────────────────────────
text = text.replace(
    '        outline = int(style.get("outline", 3))\n    except (TypeError, ValueError):\n        outline = 3\n    outline = max(0, min(6, outline))',
    '        outline = int(style.get("outline", 4))\n    except (TypeError, ValueError):\n        outline = 4\n    outline = max(0, min(8, outline))',
    1,
)

# ── 2) 高亮工具函数（插在 build_ass 之前） ────────────────────────────────
helper = '''
_NUMBER_KEYWORD = re.compile(r"\\d+(?:\\.\\d+)?\\s*(?:万亿|万|亿|千|百)?\\s*(?:元|块|万块|亿|天|年|岁|次|个|条|集|秒)?")


def _highlight_keywords(text: str, keywords: list[str] | None, color: str = "#FFD75E") -> str:
    """把数字/人名包成彩色：{\\\\c&HBBGGRR&}词{\\\\r}。已含 {} 的行不再处理，避免破坏覆盖标签。"""
    if not text or "{" in text:
        return text
    words = [word for word in (keywords or []) if word and len(word) >= 2]
    pattern_parts = [re.escape(word) for word in sorted(set(words), key=len, reverse=True)]
    pattern = "|".join(pattern_parts + [_NUMBER_KEYWORD.pattern])
    if not pattern.strip("|"):
        return text
    ass = ass_color(color)

    def wrap(match: re.Match) -> str:
        token = match.group(0)
        if not token.strip():
            return token
        return f"{{\\\\c{ass}}}{token}{{\\\\r}}"

    try:
        return re.sub(pattern, wrap, text, count=6)
    except Exception:  # noqa: BLE001
        return text


'''
anchor = "def build_ass("
if anchor not in text:
    raise SystemExit("找不到 build_ass")
text = text.replace(anchor, helper + anchor, 1)

# ── 3) build_ass 签名加 keywords / highlight ───────────────────────────────
old_sig = '''    bilingual_rows: dict[int, str] | list[str] | None = None,
    role_tags: list[dict] | None = None,
) -> None:'''
new_sig = '''    bilingual_rows: dict[int, str] | list[str] | None = None,
    role_tags: list[dict] | None = None,
    keywords: list[str] | None = None,
    highlight: str | None = None,
) -> None:'''
if old_sig not in text:
    raise SystemExit("找不到 build_ass 签名")
text = text.replace(old_sig, new_sig, 1)

# ── 4) 每句文本上色 ───────────────────────────────────────────────────────
old_row = '''            display = _bilingual_text(display, source, per_line)
        rows.append(f"Dialogue: 0,{stamp(start)},{stamp(end)},Default,,0,0,0,,{display}")'''
new_row = '''            display = _bilingual_text(display, source, per_line)
        if highlight:
            display = _highlight_keywords(display, keywords, highlight)
        rows.append(f"Dialogue: 0,{stamp(start)},{stamp(end)},Default,,0,0,0,,{display}")'''
if old_row not in text:
    raise SystemExit("找不到 rows.append 段")
text = text.replace(old_row, new_row, 1)

# ── 5) 调用点：传人物名 + 高亮色 ─────────────────────────────────────────
old_call = '''    build_ass(timeline_cues, out, width, height, style, sources, role_tags)'''
new_call = '''    highlight_enabled = bool(style.get("highlight", True))
    highlight_color = str(style.get("highlightColor") or "#FFD75E")
    keyword_names: list[str] = []
    try:
        characters_file = out.parent / "characters.json"
            if characters_file.is_file():
                payload = json.loads(characters_file.read_text(encoding="utf-8"))
                rows_char = payload.get("characters") if isinstance(payload, dict) else payload
                for item in (rows_char or [])[:8]:
                    name = str((item or {}).get("name") or "").strip()
                    if name:
                        keyword_names.append(name)
        except Exception:  # noqa: BLE001
            keyword_names = []
        for extra in (style.get("highlightKeywords") or []):
            extra = str(extra).strip()
            if extra:
                keyword_names.append(extra)
        build_ass(timeline_cues, out, width, height, style, sources, role_tags,
                  keywords=keyword_names if highlight_enabled else None,
                  highlight=highlight_color if highlight_enabled else None)'''
if old_call not in text:
    raise SystemExit("找不到 build_ass 调用点")
text = text.replace(old_call, new_call, 1)

P.write_text(text, encoding="utf-8")
print("字幕：描边 4px + 关键词高亮 已加")
