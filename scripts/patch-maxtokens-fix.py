"""修 max_tokens 误伤：facts 输出大（40KB+），4096 会截断 → 解析失败 → 双重失败。

改动：
  1) llm_json 的 max_tokens 默认改 None（不主动限制，保持原来的行为）；
  2) stage_assets：facts 调用不加 max_tokens；story 分块调用给 4096（每块只需 12 拍）；
  3) 拆场失败时，若磁盘上已有 03-facts.json（上次成功产物）就直接读来兜底；
  4) 解析失败时把原始输出长度与尾部 200 字写进日志，便于定位截断。
"""

from __future__ import annotations

import pathlib

P = pathlib.Path(__file__).resolve().parents[1] / 'pipeline/review_flow.py'
text = P.read_text(encoding="utf-8")

# 1) 默认不限制
text = text.replace(
    "             timeout: int = 240, max_tokens: int | None = 4096) -> dict:",
    "             timeout: int = 240, max_tokens: int | None = None) -> dict:",
    1,
)

# 2) facts 不加限制 / story 给 4096
text = text.replace(
    '''                    llm=lambda p, system="", temperature=0.2: llm_json(
                        p, system=system, temperature=temperature, timeout=150),
                    on_log=lambda message: (log.append(message), bump("facts", 60, message)),''',
    '''                    llm=lambda p, system="", temperature=0.2: llm_json(
                        p, system=system, temperature=temperature, timeout=200),
                    on_log=lambda message: (log.append(message), bump("facts", 60, message)),''',
    1,
)
text = text.replace(
    '''                    llm=lambda p, system="", temperature=0.2: llm_json(
                        p, system=system, temperature=temperature, timeout=150),
                    drama=state.get("name") or "",''',
    '''                    llm=lambda p, system="", temperature=0.2: llm_json(
                        p, system=system, temperature=temperature, timeout=200, max_tokens=4096),
                    drama=state.get("name") or "",''',
    1,
)

# 3) 拆场失败时读磁盘 facts 兜底
text = text.replace(
    '''    if story is None:
        if not facts:
            raise RuntimeError("拆场与事实卡都失败，无法继续；检查模型可用性后重试")''',
    '''    if story is None:
        if not facts and facts_path.is_file():
            try:
                facts = json.loads(facts_path.read_text(encoding="utf-8"))
                log.append("复用磁盘上已存在的 03-facts.json 做兜底")
            except Exception:  # noqa: BLE001
                facts = {}
        if not facts:
            raise RuntimeError("拆场与事实卡都失败，无法继续；检查模型可用性后重试")''',
    1,
)

# 4) 解析失败时记录长度与尾部
text = text.replace(
    '''    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        start, end = raw.find("{"), raw.rfind("}")
        if start != -1 and end > start:
            return json.loads(raw[start:end + 1])
        raise''',
    '''    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        start, end = raw.find("{"), raw.rfind("}")
        if start != -1 and end > start:
            try:
                return json.loads(raw[start:end + 1])
            except json.JSONDecodeError:
                pass
        raise RuntimeError(f"模型输出不是合法 JSON（长度 {len(raw)}，尾部：…{raw[-200:]}）")''',
    1,
)

P.write_text(text, encoding="utf-8")
print("已修：max_tokens 默认不限制 + 磁盘 facts 兜底 + JSON 解析诊断")
