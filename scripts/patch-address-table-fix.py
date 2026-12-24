"""称呼表修正：只把出场最多的男女各一位当主角，其余用身份词。"""
from __future__ import annotations

import pathlib

P = pathlib.Path(__file__).resolve().parents[1] / 'pipeline/story_graph.py'
lines = P.read_text(encoding="utf-8").splitlines()

start = next(i for i, line in enumerate(lines) if "称呼表：主角" in line)
end = next(i for i in range(start, len(lines)) if "lines[:limit + 8]" in lines[i])

new_block = '''    # 称呼表：只把「出场最多的男女各一位」当主角，其余一律用身份词
    counts: dict[str, int] = {}
    for beat in story.get("beats") or []:
        for who in (beat.get("who") or []):
            counts[str(who)] = counts.get(str(who), 0) + 1
    ranked = sorted(characters, key=lambda item: counts.get(str(item.get("name")), 0), reverse=True)
    female = next((item for item in ranked if str(item.get("role") or "") == "女主"), None)
    male = next((item for item in ranked if str(item.get("role") or "") == "男主"), None)
    if female is None and ranked:
        female = ranked[0]
    if male is None:
        male = next((item for item in ranked if item is not female), None)

    address: list[str] = []
    if female is not None:
        address.append(f"{female.get('name')}=**女人**（主角，全文用这个称呼）")
    if male is not None:
        address.append(f"{male.get('name')}=**男人**（主角，全文用这个称呼）")
    for item in ranked:
        if item is female or item is male:
            continue
        label = str(item.get("identity") or "").strip() or str(item.get("role") or "").strip() or "配角"
        label = label.split("，")[0].split(",")[0].replace("的", "").strip()[:6] or "配角"
        address.append(f"{item.get('name')}={label}")
    if address:
        lines.append("- **称呼表（按下表叫，禁止用「他/她」指代）**：" + "；".join(address[:9]))
'''.splitlines()

lines[start:end] = new_block + [lines[end]]
P.write_text("\n".join(lines) + "\n", encoding="utf-8")
print("称呼表已重写")
