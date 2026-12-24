"""老 run 的 state 里没有新节点键（assets），读出来就 KeyError → 加一次性迁移。"""

from __future__ import annotations

import pathlib

P = pathlib.Path(__file__).resolve().parents[1] / 'pipeline/review_flow.py'
text = P.read_text(encoding="utf-8")

if "def _migrate(" in text:
    print("已有迁移，跳过")
    raise SystemExit(0)

old = '''def load_state(run_id: str) -> dict:
    path = run_dir(run_id, create=False) / "state.json"
    if not path.is_file():
        raise FileNotFoundError(f"找不到这条审核流程: {run_id}")
    return json.loads(path.read_text(encoding="utf-8"))'''
new = '''def _migrate(state: dict) -> dict:
    """老 run 的 stages 可能少/多键（例如去掉了 proofread、新增了 assets），补齐并丢掉已删节点。"""
    stages = state.get("stages") or {}
    fixed = {}
    for key in STAGE_KEYS:
        fixed[key] = stages.get(key) or {
            "key": key, "status": "pending", "verdict": "pending", "note": "",
            "summary": None, "artifacts": [], "log": [], "seconds": None,
            "startedAt": None, "finishedAt": None, "error": None,
        }
    # 保留旧键里可能有的产物（如 02-corrected.srt 对应已删除的 proofread）
    for key, value in stages.items():
        if key not in fixed and isinstance(value, dict) and value.get("status") == "done":
            fixed.setdefault("_legacy", {})[key] = value
    state["stages"] = fixed
    return state


def load_state(run_id: str) -> dict:
    path = run_dir(run_id, create=False) / "state.json"
    if not path.is_file():
        raise FileNotFoundError(f"找不到这条工作流: {run_id}")
    return _migrate(json.loads(path.read_text(encoding="utf-8")))'''
if old not in text:
    raise SystemExit("找不到 load_state")
text = text.replace(old, new, 1)
P.write_text(text, encoding="utf-8")
print("已加 state 迁移")
