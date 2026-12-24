"""核对工作流页改造是否到位。"""
from __future__ import annotations

import pathlib

p = pathlib.Path(__file__).resolve().parent.parent / "web" / "src" / "main.jsx"
t = p.read_text(encoding="utf-8")

checks = [
    ('风格下拉', 'aria-label="解说文案风格"'),
    ('手法下拉', 'aria-label="写作手法"'),
    ('去掉视觉描述开关', '视觉描述（第4步）'),
    ('去掉事实卡开关', '人物/事件事实卡'),
    ('风格默认值', "styles: ['轻松口语化']"),
    ('手法默认值', "technique: '钩子-反转-留扣'"),
    ('12 种风格清单', '富有画面感'),
    ('写作手法清单', '钩子-反转-留扣'),
]
for label, needle in checks:
    print(("有   " if needle in t else "无   ") + label + f"  <{needle}>")

# 统计下拉数量
print("\nselect[aria-label] 数量:", t.count('aria-label="解说文案风格"') + t.count('aria-label="写作手法"'))
