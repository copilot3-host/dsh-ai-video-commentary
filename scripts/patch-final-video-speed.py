"""成片整体加速：合成完成后再对整条视频（画面+音轨）按倍速处理。

用户场景：原剧台词本身很慢，所以不能只改解说速度——要等成片合成好，再把整条视频加速，
字幕因为已经烧进画面，会跟着一起变快（不需要重新对时间轴）。

实现：
    render 末尾（含片尾拼接之后）调用 speed_up_final()：
        [0:v]setpts=PTS/speed            → 画面加速
        [0:a]atempo=speed                → 音轨同步加速（>2.0 自动拆成两级）
        -c:v libx264 -crf 20 -c:a aac
    输出写回 final.mp4，时长 = 原时长 / speed。

config:
    videoSpeed（默认 1.0，范围 0.5–3.0）；narrationTempo 保持 1.0，不再兼职"变速"。
"""

from __future__ import annotations

import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]

# ── 1) runner：新增 speed_up_final 并接到 render 末尾 ─────────────────────
P = ROOT / "pipeline" / "runner.py"
text = P.read_text(encoding="utf-8")

if "def speed_up_final(" in text:
    print("runner 已有 speed_up_final")
else:
    helper = '''

def speed_up_final(path: Path, speed: float) -> float:
    """整条成片按 speed 倍加速（画面 + 音轨同步），返回新时长。

    字幕已烧进画面，加速后自动同步变快，不需要重新对时间轴。
    atempo 单级只支持 0.5–2.0，超过就拆成两级串联。
    """
    if speed is None:
        return probe_duration(path)
    speed = max(0.5, min(3.0, float(speed)))
    if abs(speed - 1.0) < 0.01:
        return probe_duration(path)
    stages: list[str] = []
    remaining = speed
    while remaining > 2.0:
        stages.append("atempo=2.0")
        remaining /= 2.0
    stages.append(f"atempo={remaining:.4f}")
    tmp = path.with_name(path.stem + ".speed" + path.suffix)
    emit(phase="render", progress=97, message=f"成片加速 ×{speed:.2f}（画面与音轨同步）")
    run([FFMPEG, "-y", "-hide_banner", "-loglevel", "error", "-i", str(path),
         "-filter_complex", f"[0:v]setpts=PTS/{speed:.4f}[v];[0:a]{','.join(stages)}[a]",
         "-map", "[v]", "-map", "[a]",
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
         "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(tmp)], timeout=3600)
    if not tmp.is_file() or tmp.stat().st_size < 1024:
        raise RuntimeError("成片加速失败：输出为空")
    tmp.replace(path)
    duration = probe_duration(path)
    emit(phase="render", progress=98, message=f"成片加速完成：{duration:.1f}s（×{speed:.2f}）")
    return duration

'''
    anchor = "def render_stage("
    if anchor not in text:
        raise SystemExit("找不到 render_stage")
    text = text.replace(anchor, helper + anchor, 1)

    # 接到 render 结束处：片尾拼接/silent copy 之后
    old_tail = '''    if outro_ok:
        try:
            append_outro(render_target, outro_path, final, width, height, fps)
        except Exception as error:  # noqa: BLE001
            emit(phase="render", progress=96, message=f"片尾拼接失败，保留无片尾成片：{error}")
            shutil.copy2(render_target, final)
    else:
        shutil.copy2(render_target, final)'''
    new_tail = '''    if outro_ok:
        try:
            append_outro(render_target, outro_path, final, width, height, fps)
        except Exception as error:  # noqa: BLE001
            emit(phase="render", progress=96, message=f"片尾拼接失败，保留无片尾成片：{error}")
            shutil.copy2(render_target, final)
    else:
        shutil.copy2(render_target, final)

    # 成片整体加速（用户要求：合成成功后再整条加速，字幕已烧进画面会同步变快）
    try:
        speed = float(config.get("videoSpeed") or 1.0)
    except (TypeError, ValueError):
        speed = 1.0
    if abs(speed - 1.0) >= 0.01:
        try:
            speed_up_final(final, speed)
        except Exception as error:  # noqa: BLE001
            emit(phase="render", progress=96, message=f"整片加速失败，保留原速成片：{error}")'''
    if old_tail not in text:
        raise SystemExit("找不到 render 结尾")
    text = text.replace(old_tail, new_tail, 1)
    P.write_text(text, encoding="utf-8")
    print("runner：speed_up_final 已加并接到 render 末尾")

# ── 2) 面板：滑杆改成「成片加速」，写 videoSpeed ──────────────────────────
MAIN = ROOT / "web" / "src" / "main.jsx"
ui = MAIN.read_text(encoding="utf-8")

if 'aria-label="成片加速"' in ui:
    print("面板已有成片加速滑杆")
else:
    start = ui.find('<label>解说速度</label>')
    if start == -1:
        raise SystemExit("找不到解说速度滑杆")
    # 找到该 frow 的结束
    end = ui.find('</div>', ui.find('</div>', start) + 6)
    block_start = ui.rfind('<div className="frow">', 0, start)
    block_end = ui.find('</div>', end) + len('</div>')
    old_block = ui[block_start:block_end]
    new_block = '''<div className="frow">
                <label>成片加速</label>
                <div style={{ flex: 1, display: 'flex', gap: 8, alignItems: 'center' }}>
                  <span className="thint" style={{ fontSize: 11 }}>原速</span>
                  <input
                    type="range" min="1.00" max="2.00" step="0.05"
                    value={Number(config.videoSpeed ?? 1.0)}
                    onChange={(event) => set({ videoSpeed: Number(event.target.value) })}
                    style={{ flex: 1, accentColor: 'var(--accent)' }}
                    aria-label="成片加速"
                  />
                  <span className="thint" style={{ fontSize: 11 }}>2×</span>
                  <span className="thint" style={{ minWidth: 150, textAlign: 'right' }}>
                    ×{Number(config.videoSpeed ?? 1.0).toFixed(2)} · 成片时长 ÷{Number(config.videoSpeed ?? 1.0).toFixed(2)}
                  </span>
                </div>
                <span className="thint" style={{ fontSize: 11 }}>
                  合成完成后再整条加速（画面+原声+解说同步，字幕已烧进画面会一起变快）
                </span>
              </div>'''
    ui = ui.replace(old_block, new_block, 1)
    MAIN.write_text(ui, encoding="utf-8")
    print("面板：滑杆改成「成片加速」（videoSpeed）")

# ── 3) 现有项目迁移：narrationTempo 兼职的那种，转成 videoSpeed ──────────
import json  # noqa: E402

data_root = pathlib.Path.home() / "Documents" / "DSH AI视频解说"
migrated = 0
for path in data_root.glob("*/project.json"):
    try:
        project = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        continue
    config = project.get("config") or {}
    tempo = config.get("narrationTempo")
    if tempo and float(tempo) > 1.01 and not config.get("videoSpeed"):
        config["videoSpeed"] = float(tempo)
        config["narrationTempo"] = 1.0
        project["config"] = config
        path.write_text(json.dumps(project, ensure_ascii=False, indent=2), encoding="utf-8")
        migrated += 1
print(f"迁移 {migrated} 个项目：narrationTempo → videoSpeed（解说本身回到原速）")
