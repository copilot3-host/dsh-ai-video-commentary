"""BGM 音量语义改成「相对响度」：1.00 = 目标 -22 LUFS，滑杆 0.2–1.5。

之前 bgmVolume 是纯线性系数，默认 0.18，用户看到的滑杆上限只有 0.6，
拉满了也只有 0.6×1.58≈0.95 且不做响度归一 → 不同曲子差别巨大、整体偏小。
现在：先按 LUFS 归一（目标 -22 LUFS，比解说低 8 dB），滑杆再乘一个相对系数。
"""

from __future__ import annotations

import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]

# ── runner：默认 1.0 / 目标 -22 / 上限 1.6 ────────────────────────────────
P = ROOT / "pipeline" / "runner.py"
text = P.read_text(encoding="utf-8")

text = text.replace(
    'bgm_volume = float(config.get("bgmVolume") if config.get("bgmVolume") is not None else 0.40)',
    'bgm_volume = float(config.get("bgmVolume") if config.get("bgmVolume") is not None else 1.0)',
    1,
)
text = text.replace(
    "    except (TypeError, ValueError):\n        bgm_volume = 0.40",
    "    except (TypeError, ValueError):\n        bgm_volume = 1.0",
    1,
)
text = text.replace(
    'bgm_gain_db = float(config.get("bgmGainDb") if config.get("bgmGainDb") is not None else 2.0)',
    'bgm_gain_db = float(config.get("bgmGainDb") if config.get("bgmGainDb") is not None else 0.0)',
    1,
)
text = text.replace(
    "    except (TypeError, ValueError):\n        bgm_gain_db = 2.0",
    "    except (TypeError, ValueError):\n        bgm_gain_db = 0.0",
    1,
)
text = text.replace(
    'target_lufs = float(config.get("bgmTargetLufs") if config.get("bgmTargetLufs") is not None else -24.0)',
    'target_lufs = float(config.get("bgmTargetLufs") if config.get("bgmTargetLufs") is not None else -22.0)',
    1,
)
text = text.replace(
    "    except (TypeError, ValueError):\n        target_lufs = -24.0",
    "    except (TypeError, ValueError):\n        target_lufs = -22.0",
    1,
)
text = text.replace(
    "    # 上限 0.95：真正的防盖靠 sidechain 闪避，不靠把音乐压死\n    bgm_volume = max(0.0, min(0.95, bgm_volume))",
    "    # 上限 1.6（= 目标 LUFS 再 +4 dB）：真正的防盖靠 sidechain 闪避，不靠把音乐压死\n    bgm_volume = max(0.0, min(1.6, bgm_volume))",
    1,
)
P.write_text(text, encoding="utf-8")
print("runner：bgmVolume 语义改成相对系数（1.0 = 目标 -22 LUFS）")

# ── 面板：滑杆范围 0.2–1.5，显示相对 dB ──────────────────────────────────
MAIN = ROOT / "web" / "src" / "main.jsx"
ui = MAIN.read_text(encoding="utf-8")

old_range = """              <Range value={config.bgmVolume} min={0} max={0.6} step={0.01} onChange={(value) => set({ bgmVolume: value })} />"""
new_range = """              <Range value={config.bgmVolume ?? 1} min={0.2} max={1.5} step={0.05}
                onChange={(value) => set({ bgmVolume: value })}
                suffix={(config.bgmVolume ?? 1) >= 1
                  ? ` · 目标 +${(20 * Math.log10(config.bgmVolume ?? 1)).toFixed(1)} dB`
                  : ` · 目标 ${(20 * Math.log10(config.bgmVolume ?? 1)).toFixed(1)} dB`} />"""
if old_range not in ui:
    raise SystemExit("找不到 BGM 音量 Range")
ui = ui.replace(old_range, new_range, 1)

# 默认与模板值统一到新语义
ui = ui.replace("bgmVolume: 0.2,", "bgmVolume: 1.0,", 1)
ui = ui.replace("bgmVolume: 0.16,", "bgmVolume: 1.0,", 1)
ui = ui.replace("bgmVolume: 0.1,", "bgmVolume: 1.0,", 1)
ui = ui.replace("bgmVolume: 0.14,", "bgmVolume: 1.0,", 1)
ui = ui.replace("  bgmVolume: 0.18,", "  bgmVolume: 1.0,", 1)

MAIN.write_text(ui, encoding="utf-8")
print("面板：音量滑杆改成 0.2–1.5 相对系数，并显示 dB")

# ── 现有项目：把旧的线性值迁到新语义（0.18 → 1.0 之类） ──────────────────
import json  # noqa: E402

data_root = pathlib.Path.home() / "Documents" / "DSH AI视频解说"
migrated = []
for path in data_root.glob("*/project.json"):
    try:
        project = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        continue
    config = project.get("config") or {}
    value = config.get("bgmVolume")
    if isinstance(value, (int, float)) and value is not None and float(value) <= 0.6:
        config["bgmVolume"] = 1.0
        config.setdefault("bgmTargetLufs", -22.0)
        project["config"] = config
        path.write_text(json.dumps(project, ensure_ascii=False, indent=2), encoding="utf-8")
        migrated.append(path.parent.name)
print("迁移了", len(migrated), "个项目的 bgmVolume（旧的 ≤0.6 线性值 → 1.0 相对系数）")
