"""① 去掉「解说速度」（narrationTempo 强制 1.0、移除界面滑杆）
   ② cue 边界改为「按实际音频能量找静音点」，不再按字数比例估算

为什么：cue 的 offset/duration 现在按字数比例切，切点常常落在字中间；
        改了句间停顿（0.45→0.20）后切点整体平移 → 你看到的"解说和画面对不上"。
        按能量找静音点后，每条字幕都切在句与句之间的静音上。
"""

from __future__ import annotations

import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]

# ── 1) runner：能量切点 ──────────────────────────────────────────────────
P = ROOT / "pipeline" / "runner.py"
text = P.read_text(encoding="utf-8")

if "_snap_boundaries" in text:
    print("runner 已改")
else:
    helpers = '''

def _group_energy(path: Path, frame: float = 0.01) -> tuple[list[float], float]:
    """返回 (每帧能量列表, 帧长)。用于把切点吸附到静音处。"""
    import numpy as np  # noqa: PLC0415

    try:
        proc = run_capture([FFMPEG, "-v", "error", "-i", str(path), "-f", "s16le",
                            "-ac", "1", "-ar", "16000", "-"], timeout=600)
        data = np.frombuffer(proc, dtype=np.int16).astype(np.float32) / 32768.0
    except Exception:  # noqa: BLE001
        return [], frame
    step = max(1, int(16000 * frame))
    count = data.size // step
    if count <= 0:
        return [], frame
    energy = np.abs(data[: count * step]).reshape(count, step).max(axis=1).tolist()
    return energy, frame


def _snap_boundaries(energy: list[float], frame: float, rough: list[float],
                     window: float = 0.35) -> list[float]:
    """把每个粗略切点吸附到 ±window 内能量最低的帧，保持单调。"""
    if not energy:
        return rough
    span = int(window / frame)
    snapped = [rough[0]]
    for point in rough[1:-1]:
        center = int(point / frame)
        lo = max(1, center - span)
        hi = min(len(energy) - 1, center + span)
        best_index, best_value = center, None
        for index in range(lo, hi + 1):
            value = energy[index]
            if best_value is None or value < best_value:
                best_index, best_value = index, value
        position = best_index * frame
        snapped.append(max(snapped[-1] + 0.15, position))
    snapped.append(rough[-1])
    return snapped

'''
    anchor = "def tts_stage("
    if anchor not in text:
        raise SystemExit("找不到 tts_stage")
    text = text.replace(anchor, helpers + anchor, 1)

    # 在 cue 构建里使用吸附后的切点
    old = '''        shares = _allocate_shares(weights, visible, minimum)
        offset = 0.0'''
    new = '''        shares = _allocate_shares(weights, visible, minimum)
        # 用实际音频能量把切点吸到静音处（按字数比例切会切到字中间）
        energy, frame = _group_energy(files[group_index])
        rough = [0.0]
        acc = 0.0
        for share in shares[:-1]:
            acc += share
            rough.append(acc)
        rough.append(visible)
        edges = _snap_boundaries(energy, frame, rough) if energy else rough
        shares = [max(0.15, edges[i + 1] - edges[i]) for i in range(len(edges) - 1)]
        offset = 0.0'''
    if old not in text:
        raise SystemExit("找不到 shares 计算")
    text = text.replace(old, new, 1)

    # 需要一个能拿 stdout bytes 的 run 变体
    if "def run_capture(" not in text:
        runner_helper = '''def run_capture(args: list[str], timeout: int = 600) -> bytes:
    """执行命令并返回 stdout 原始字节（用于音频能量分析）。"""
    proc = subprocess.run(args, capture_output=True, timeout=timeout,
                          creationflags=CREATE_NO_WINDOW if os.name == "nt" else 0)
    if proc.returncode != 0:
        raise RuntimeError(f"{Path(args[0]).name} 失败({proc.returncode})")
    return proc.stdout


'''
        text = text.replace("def run(", runner_helper + "def run(", 1)

    P.write_text(text, encoding="utf-8")
    print("runner：cue 边界改为能量吸附；新增 run_capture")

# ── 2) 关掉解说速度（默认 1.0） ─────────────────────────────────────────
if "narrationTempo = max(" not in text:
    text = P.read_text(encoding="utf-8")
    old_tempo = '    tempo = float(config.get("narrationTempo") or 0) or ('
    if old_tempo in text:
        text = text.replace(
            old_tempo,
            '    # 解说速度已下线：统一 1.0，避免 atempo 改变音频长度导致时间轴错位\n'
            '    tempo = 1.0 or float(config.get("narrationTempo") or 0) or (',
            1,
        )
        P.write_text(text, encoding="utf-8")
        print("runner：解说速度强制 1.0")

# ── 3) 面板：移除「解说速度」滑杆 ───────────────────────────────────────
MAIN = ROOT / "web" / "src" / "main.jsx"
ui = MAIN.read_text(encoding="utf-8")
if '<label>解说速度</label>' in ui:
    start = ui.rfind('<div className="frow">', 0, ui.find('<label>解说速度</label>'))
    end = ui.find('</div>', ui.find('aria-label="解说速度"'))
    end = ui.find('</div>', end + 6) + len('</div>')
    ui = ui[:start] + ui[end:]
    MAIN.write_text(ui, encoding="utf-8")
    print("面板：已移除「解说速度」滑杆")
else:
    print("面板：没有解说速度滑杆（可能已移除）")
