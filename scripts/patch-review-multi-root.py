"""修「根目录漂移」：切换可写根后老 run 找不到 → 多个候选根一起找。"""

from __future__ import annotations

import pathlib

P = pathlib.Path(__file__).resolve().parents[1] / 'pipeline/review_flow.py'
text = P.read_text(encoding="utf-8")

if "def _all_roots(" in text:
    print("已有，跳过")
    raise SystemExit(0)

# 1) 候选根列表
old = '''_ROOT_CACHE = None'''
new = '''_ROOT_CACHE = None


def _all_roots() -> list[Path]:
    """所有可能的历史根（切换可写目录后老 run 仍能被读到）。"""
    roots: list[Path] = []
    explicit = os.environ.get("DSH_AI_VIDEO_REVIEW_ROOT")
    if explicit:
        roots.append(Path(explicit))
    marker = Path(__file__).resolve().parent.parent / ".review-root"
    try:
        cached = marker.read_text(encoding="utf-8").strip()
        if cached:
            roots.append(Path(cached))
    except Exception:  # noqa: BLE001
        pass
    roots.append(DATA_ROOT / "review")
    local = os.environ.get("LOCALAPPDATA")
    if local:
        roots.append(Path(local) / "DSH-AIVideo" / "review")
    roots.append(Path(__file__).resolve().parent.parent / ".review-runs")
    seen, unique = set(), []
    for root in roots:
        key = str(root).lower()
        if key not in seen:
            seen.add(key)
            unique.append(root)
    return unique'''
if old not in text:
    raise SystemExit("找不到 _ROOT_CACHE")
text = text.replace(old, new, 1)

# 2) run_dir：先在各候选根里找工作流
old2 = '''def run_dir(run_id: str, create: bool = True) -> Path:
    safe = re.sub(r"[^0-9A-Za-z_.-]", "_", run_id or "") or f"r{int(time.time())}"
    path = review_root(create=create) / safe
    if create:
        path.mkdir(parents=True, exist_ok=True)
    return path'''
new2 = '''def run_dir(run_id: str, create: bool = True) -> Path:
    safe = re.sub(r"[^0-9A-Za-z_.-]", "_", run_id or "") or f"r{int(time.time())}"
    if not create:
        # 读：任一候选根里有就直接用（根漂移后老 run 仍能打开）
        for root in _all_roots():
            candidate = root / safe
            if (candidate / "state.json").is_file():
                return candidate
        for root in _all_roots():
            candidate = root / safe
            if candidate.is_dir():
                return candidate
    path = review_root(create=create) / safe
    if create:
        path.mkdir(parents=True, exist_ok=True)
    return path'''
if old2 not in text:
    raise SystemExit("找不到 run_dir")
text = text.replace(old2, new2, 1)

# 3) list：扫所有根
old3 = '''    for path in sorted(review_root().glob("*/state.json"), key=lambda p: p.stat().st_mtime, reverse=True):'''
new3 = '''    state_files = []
    for root in _all_roots():
        if root.is_dir():
            state_files.extend(root.glob("*/state.json"))
    for path in sorted(state_files, key=lambda p: p.stat().st_mtime, reverse=True):'''
if old3 not in text:
    raise SystemExit("找不到 list 扫描")
text = text.replace(old3, new3, 1)

P.write_text(text, encoding="utf-8")
print("多根查找已加")
