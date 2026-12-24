"""按真实结构插入 speed_up_final（函数 + render 调用点）。"""

from __future__ import annotations

import pathlib

P = pathlib.Path(__file__).resolve().parents[1] / 'pipeline/runner.py'
text = P.read_text(encoding="utf-8")

if "def speed_up_final(" in text:
    print("已改过")
    raise SystemExit(0)

helper = '''def speed_up_final(path: Path, speed: float) -> float:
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

old = '''            shutil.copy2(render_target, final)

    try:
        run([FFMPEG, "-y", "-ss", "0.5", "-i", str(final), "-frames:v", "1", "-q:v", "3", str(out / "cover.jpg")],'''
new = '''            shutil.copy2(render_target, final)

    # 成片整体加速：合成完成后再整条加速（字幕已烧进画面，会一起变快）
    try:
        final_speed = float(config.get("videoSpeed") or 1.0)
    except (TypeError, ValueError):
        final_speed = 1.0
    if abs(final_speed - 1.0) >= 0.01:
        try:
            duration = speed_up_final(final, final_speed)
        except Exception as error:  # noqa: BLE001
            emit(phase="render", progress=96, message=f"整片加速失败，保留原速成片：{error}")

    try:
        run([FFMPEG, "-y", "-ss", "0.5", "-i", str(final), "-frames:v", "1", "-q:v", "3", str(out / "cover.jpg")],'''
if old not in text:
    raise SystemExit("找不到出封面锚点")
text = text.replace(old, new, 1)

P.write_text(text, encoding="utf-8")
print("已插入 speed_up_final 与 render 调用")
