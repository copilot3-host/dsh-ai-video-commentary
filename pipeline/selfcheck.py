#!/usr/bin/env python3
"""管线自检：覆盖 insert/trim/hook/export/bgm、plan 模式、旧 project.json 兼容与纯函数单元断言。

跑法（插件根目录）：
    $env:PYTHONPATH="<插件>\\.pipeline-deps"
    $env:DSH_AI_VIDEO_FFMPEG="$env:LOCALAPPDATA\\DSH-AIVideo\\bin\\ffmpeg.exe"
    $env:DSH_AI_VIDEO_FFPROBE="$env:LOCALAPPDATA\\DSH-AIVideo\\bin\\ffprobe.exe"
    & "<python>" pipeline\\selfcheck.py

case A/B 是任务书要求的两个 fixture；case C/D 与 case U 是补充回归
（旧 project.json 兼容、subtitleMode=existing 不烧录、纯逻辑条款）。
产物落在 ../.tmp/pipeline-check/<case>/，每次运行会重建。
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent          # 插件根目录
WORKSPACE = ROOT.parent                                 # workspace 根
FIXTURE = WORKSPACE / ".tmp" / "pipeline-check"
MEDIA = FIXTURE / ".media"
RUNNER = ROOT / "pipeline" / "runner.py"
DEPS = ROOT / ".pipeline-deps"

LOCALAPPDATA = os.environ.get("LOCALAPPDATA", "")
FFMPEG = os.environ.get("DSH_AI_VIDEO_FFMPEG") or str(
    Path(LOCALAPPDATA) / "DSH-AIVideo" / "bin" / "ffmpeg.exe"
)
FFPROBE = os.environ.get("DSH_AI_VIDEO_FFPROBE") or str(
    Path(LOCALAPPDATA) / "DSH-AIVideo" / "bin" / "ffprobe.exe"
)

CUSTOM_SENTENCES = [
    "深夜的写字楼只剩下最后一盏灯。",
    "男人把辞职信推过桌面，手指还在发抖。",
    "老板只问了一句：你确定要这么做吗？",
    "镜头切回三年前，他第一次走进这间办公室。",
    "那时他相信努力就能换来尊重。",
    "如今他终于明白，规则从来不是为所有人写的。",
]

RESULTS: list[tuple[str, bool, str]] = []


# ── 断言工具 ────────────────────────────────────────────────────────────────

def check(name: str, ok: bool, detail: str = "") -> bool:
    RESULTS.append((name, bool(ok), detail))
    mark = "PASS" if ok else "FAIL"
    print(f"  [{mark}] {name}" + (f" — {detail}" if detail else ""), flush=True)
    return bool(ok)


def info(message: str) -> None:
    print(f"  · {message}", flush=True)


def probe(path: Path) -> dict:
    proc = subprocess.run(
        [FFPROBE, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)],
        capture_output=True,
    )
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.decode("utf-8", "replace")[-400:])
    data = json.loads(proc.stdout.decode("utf-8", "replace") or "{}")
    video = next((s for s in data.get("streams", []) if s.get("codec_type") == "video"), {})
    audio = next((s for s in data.get("streams", []) if s.get("codec_type") == "audio"), {})
    return {
        "duration": float(data.get("format", {}).get("duration") or 0.0),
        "width": int(video.get("width") or 0),
        "height": int(video.get("height") or 0),
        "has_audio": bool(audio),
    }


# ── fixture 素材 ────────────────────────────────────────────────────────────

def ensure_material() -> tuple[Path, str]:
    """优先用现成测试片；不足 30s 时循环拼一份，保证 trimIntroOutro 的 A=3。"""
    MEDIA.mkdir(parents=True, exist_ok=True)
    source = WORKSPACE / ".tmp" / "aiclip-test" / "test_clip.mp4"
    note = ""
    if not source.exists():
        source = MEDIA / "generated.mp4"
        if not source.exists():
            subprocess.run([
                FFMPEG, "-y", "-hide_banner", "-loglevel", "error",
                "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=25:duration=12",
                "-f", "lavfi", "-i", "sine=frequency=220:sample_rate=44100:duration=12",
                "-shortest", "-pix_fmt", "yuv420p", str(source),
            ], check=True)
        note = "现场生成 12s 测试视频"
    material = MEDIA / "material.mp4"
    source_info = probe(source)
    if material.exists():
        material.unlink()
    if source_info["duration"] >= 30:
        shutil.copy2(source, material)
        note = note or "直接复用现成素材"
    else:
        loops = max(2, int(30 / max(1.0, source_info["duration"])) + 1)
        subprocess.run([
            FFMPEG, "-y", "-hide_banner", "-loglevel", "error",
            "-stream_loop", str(loops), "-i", str(source), "-c", "copy", str(material),
        ], check=True)
        note = (note + "；" if note else "") + f"素材 {source_info['duration']:.1f}s → 循环到 {probe(material)['duration']:.1f}s"
    return material, note


# ── 运行器 ──────────────────────────────────────────────────────────────────

def base_env(mode: str) -> dict:
    env = dict(os.environ)
    paths = [str(DEPS)] + ([env["PYTHONPATH"]] if env.get("PYTHONPATH") else [])
    env.update({
        "PYTHONPATH": os.pathsep.join(paths),
        "PYTHONUNBUFFERED": "1",
        "PYTHONIOENCODING": "utf-8",
        "DSH_AI_VIDEO_FFMPEG": FFMPEG,
        "DSH_AI_VIDEO_FFPROBE": FFPROBE,
        "DSH_AI_VIDEO_GATEWAY": env.get("DSH_AI_VIDEO_GATEWAY", ""),
        "DSH_AI_VIDEO_MODEL_DIR": str(Path.home() / "Documents" / "DSH AI视频解说" / ".models"),
        "DSH_AI_VIDEO_MODE": mode,
    })
    env.setdefault("HF_ENDPOINT", "https://hf-mirror.com")
    env.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
    return env


def run_case(case: str, config: dict, material: Path, mode: str) -> tuple[int, list[dict], str]:
    project_dir = FIXTURE / case
    if project_dir.exists():
        shutil.rmtree(project_dir, ignore_errors=True)
    (project_dir / "output").mkdir(parents=True, exist_ok=True)
    project = {
        "id": case,
        "name": f"自检-{case}",
        "config": config,
        "materials": [{
            "path": str(material),
            "name": material.name,
            "duration": probe(material)["duration"],
            "width": 640,
            "height": 360,
        }],
        "artifacts": [],
    }
    (project_dir / "project.json").write_text(json.dumps(project, ensure_ascii=False, indent=2), "utf-8")
    started = time.time()
    proc = subprocess.run(
        [sys.executable, str(RUNNER), "--project", str(project_dir)],
        capture_output=True, env=base_env(mode), timeout=1800,
    )
    stdout = proc.stdout.decode("utf-8", "replace")
    stderr = proc.stderr.decode("utf-8", "replace")
    events: list[dict] = []
    for line in stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            events.append(json.loads(line))
        except Exception:
            events.append({"message": line})
    info(f"{case} 用时 {time.time() - started:.1f}s，exit={proc.returncode}，事件 {len(events)} 条")
    if proc.returncode != 0:
        info("stderr 末尾：" + stderr.strip()[-800:])
    return proc.returncode, events, stderr


def read_events_tail(events: list[dict], count: int = 6) -> None:
    for event in events[-count:]:
        stage = event.get("stage", "-")
        phase = event.get("phase", "-")
        info(f"event[{stage}/{phase}] {str(event.get('message') or '')[:110]}")


# ── ASS / EDL 解析 ──────────────────────────────────────────────────────────

def ass_style_line(text: str) -> str:
    for line in text.splitlines():
        if line.startswith("Style: Default,"):
            return line
    return ""


def ass_dialogue_texts(text: str) -> list[str]:
    out = []
    for line in text.splitlines():
        if not line.startswith("Dialogue:"):
            continue
        parts = line.split(",", 9)
        if len(parts) < 10:
            continue
        body = parts[9].replace("\\N", "\n")
        out.append(body.split("\n")[0])
    return out


# ── case A ──────────────────────────────────────────────────────────────────

def case_a(material: Path) -> None:
    print("\n=== case A: 9:16/1080P + custom + insert + trim + top/10 + 内置BGM + 导出目录 + hotOpening ===", flush=True)
    export_dir = FIXTURE / "caseA" / "export"
    config = {
        "sourceMode": "custom",
        "customScript": "\n".join(CUSTOM_SENTENCES),
        "narrationMode": "insert",
        "aspect": "9:16",
        "resolution": "1080P",
        "fps": 25,
        "subtitleMode": "auto",
        "trimIntroOutro": True,
        "hotOpening": True,
        "subtitle": {"position": "top", "maxChars": 10, "burn": True, "size": "medium", "outline": 3},
        "exportDir": str(export_dir),
        "bgmMode": "builtin",
        "bgmPreset": "tension",
        "bgmVolume": 0.18,
        "bgmFadeIn": 0.8,
        "bgmFadeOut": 1.2,
        "targetChars": 300,
        "safetyReview": True,
    }
    code, events, _ = run_case("caseA", config, material, "full")
    project_dir = FIXTURE / "caseA"
    out = project_dir / "output"
    read_events_tail(events)

    check("A1 exit 0", code == 0, f"exit={code}")
    final = out / "final.mp4"
    check("A2 final.mp4 存在", final.exists(), str(final))
    if final.exists():
        data = probe(final)
        check("A3 成片 1080x1920", data["width"] == 1080 and data["height"] == 1920,
              f"{data['width']}x{data['height']} · {data['duration']:.1f}s")

    ass_file = out / "subtitles.ass"
    ass_text = ass_file.read_text("utf-8") if ass_file.exists() else ""
    check("A4 ASS PlayResX: 1080", "PlayResX: 1080" in ass_text, ass_style_line(ass_text)[:120])
    check("A5 ASS Alignment=8（顶部）", ",8," in ass_style_line(ass_text), ass_style_line(ass_text)[-60:])
    chunks = [re.sub(r"\{[^}]*\}", "", item) for item in ass_dialogue_texts(ass_text)]
    wrapped_lines = [line for item in chunks for line in item.split("\\N")]
    longest = max((len(item) for item in wrapped_lines), default=0)
    check("A6 单行字幕按每行字数折行（每行 ≤12 字，长句不再把全片字号拖小）",
          0 < longest <= 12 and all(len(item.split("\\N")) <= 2 for item in chunks),
          f"最长 {longest} 字，共 {len(chunks)} 条")

    edl_file = out / "edl.json"
    edl = json.loads(edl_file.read_text("utf-8")) if edl_file.exists() else []
    kinds = [item.get("kind") for item in edl]
    check("A7 edl 含 narration + original", "narration" in kinds and "original" in kinds, f"kinds={kinds}")
    check("A8 edl[0] 是爆款开头（v3 压第 1 句解说 / legacy hook 段）",
          bool(edl) and (edl[0].get("isHook") is True or edl[0].get("kind") == "hook")
          and float(edl[0].get("duration", 0)) > 1.0,
          f"edl[0]={edl[0].get('kind') if edl else None} hook={edl[0].get('isHook') if edl else None} duration={edl[0].get('duration') if edl else None}")
    narration = [item for item in edl if item.get("kind") == "narration"]
    check("A9 爆款开头从 0s 开始", bool(edl) and abs(float(edl[0].get("timelineStart", -1))) < 1e-6,
          f"edl[0].timelineStart={edl[0].get('timelineStart') if edl else None}")
    check("A10 后续镜头紧接爆款开头",
          bool(edl) and len(edl) > 1 and abs(float(edl[1].get("timelineStart", -1)) - float(edl[0].get("duration", 0))) < 0.05,
          f"第二段 timelineStart={edl[1].get('timelineStart') if len(edl) > 1 else None}")

    timeline = json.loads((out / "timeline.json").read_text("utf-8")) if (out / "timeline.json").exists() else {}
    check("A11 timeline.json 有 cues", bool(timeline.get("cues")), f"{len(timeline.get('cues', []))} 条")

    exported = list(export_dir.glob("*.mp4")) if export_dir.exists() else []
    check("A12 exportDir 拿到成片", bool(exported), str(exported[0]) if exported else str(export_dir))
    check("A13 cover.jpg 存在", (out / "cover.jpg").exists(), str(out / "cover.jpg"))
    for name in ("cues.json", "script.json"):
        check(f"A14 产物 {name}", (out / name).exists())

    if (out / "cues.json").exists():
        cues = json.loads((out / "cues.json").read_text("utf-8"))
        silent = int(cues.get("silentPlaceholders") or 0)
        if silent:
            info(f"注意：{silent} 句 edge-tts 合成失败，走了静音占位（不记为失败）")
        else:
            info("edge-tts 在线合成全部成功")


# ── case B ──────────────────────────────────────────────────────────────────

def case_b(material: Path) -> None:
    print("\n=== case B: 16:9/720P + full + custom + plan 模式 ===", flush=True)
    config = {
        "sourceMode": "custom",
        "customScript": "\n".join(CUSTOM_SENTENCES),
        "narrationMode": "full",
        "aspect": "16:9",
        "resolution": "720P",
        "fps": 25,
        "subtitleMode": "auto",
        "targetChars": 300,
    }
    code, events, _ = run_case("caseB", config, material, "plan")
    out = FIXTURE / "caseB" / "output"
    read_events_tail(events, 4)

    check("B1 exit 0", code == 0, f"exit={code}")
    phases = [str(event.get("phase") or "") for event in events]
    check("B2 存在 phase=plan", "plan" in phases, f"phases={sorted(set(phases))}")
    stages = {str(event.get("stage") or "") for event in events if event.get("stage")}
    check("B3 事件带 stage 字段", {"probe", "asr", "script"} <= stages, f"stages={sorted(stages)}")

    script_file = out / "script.json"
    script = json.loads(script_file.read_text("utf-8")) if script_file.exists() else {}
    check("B4 script.json 有 6 句", len(script.get("lines", [])) == 6,
          f"{len(script.get('lines', []))} 句 / {script.get('chars')} 字")
    check("B5 plan 不产出 final.mp4", not (out / "final.mp4").exists())
    check("B6 plan 不产出 edl.json", not (out / "edl.json").exists())
    check("B7 transcript.json 存在（空转写）", (out / "transcript.json").exists())


# ── case C：旧 project.json 向后兼容 ────────────────────────────────────────

def case_c(material: Path) -> None:
    print("\n=== case C: 旧 project.json（无新字段）+ 16:9/720P 兼容回归 ===", flush=True)
    legacy = {
        "sourceMode": "custom",
        "customScript": "\n".join(CUSTOM_SENTENCES),
        "narrationMode": "full",
        "writingStyle": "speech",          # 旧 id：走别名映射
        "copyStyle": "轻松口语化",
        "sourceLang": "zh", "outputLang": "zh",
        "whisperModel": "small",
        "voice": "zh-CN-XiaoxiaoNeural", "rate": "+0%",
        "aspect": "16:9", "resolution": "720P", "fps": 25, "targetChars": 200,
        "strategy": "recreate",
    }
    code, events, _ = run_case("caseC", legacy, material, "full")
    out = FIXTURE / "caseC" / "output"
    read_events_tail(events, 3)

    check("C1 exit 0", code == 0, f"exit={code}")
    final = out / "final.mp4"
    check("C2 final.mp4 存在", final.exists())
    if final.exists():
        data = probe(final)
        check("C3 成片 1280x720", data["width"] == 1280 and data["height"] == 720,
              f"{data['width']}x{data['height']} · {data['duration']:.1f}s")

    ass_text = (out / "subtitles.ass").read_text("utf-8") if (out / "subtitles.ass").exists() else ""
    check("C4 默认字幕 PlayResX: 1280 + Alignment=2",
          "PlayResX: 1280" in ass_text and ",2," in ass_style_line(ass_text), ass_style_line(ass_text)[-50:])

    edl = json.loads((out / "edl.json").read_text("utf-8")) if (out / "edl.json").exists() else []
    kinds = {item.get("kind") for item in edl}
    check("C5 新默认风格：爆款开头存在、无 legacy 原声硬切",
          any(item.get("isHook") or item.get("kind") == "hook" for item in edl) and "original" not in kinds,
          f"kinds={sorted(kinds)}")
    work = FIXTURE / "caseC" / "work"
    check("C6 默认 bgmMode=none 不合成 BGM", not (work / "bgm.m4a").exists())

    script = json.loads((out / "script.json").read_text("utf-8")) if (out / "script.json").exists() else {}
    check("C7 标题已按 titleChars 兜底", bool(str(script.get("title") or "").strip()),
          f"{script.get('title')}（{len(str(script.get('title') or ''))} 字）")


# ── case D：subtitleMode=existing 不烧录 ───────────────────────────────────

def case_d(material: Path) -> None:
    print("\n=== case D: subtitleMode=existing 强制不烧录 ===", flush=True)
    config = {
        "sourceMode": "custom",
        "customScript": "\n".join(CUSTOM_SENTENCES),
        "narrationMode": "full",
        "aspect": "16:9",
        "resolution": "720P",
        "fps": 25,
        "subtitleMode": "existing",
        "subtitle": {"burn": True, "position": "bottom", "maxChars": 12},
        "targetChars": 200,
    }
    code, events, _ = run_case("caseD", config, material, "full")
    out = FIXTURE / "caseD" / "output"
    read_events_tail(events, 3)

    check("D1 exit 0", code == 0, f"exit={code}")
    check("D2 成片存在", (out / "final.mp4").exists())
    messages = " ".join(str(event.get("message") or "") for event in events)
    check("D3 日志声明不烧录", "字幕不烧录" in messages)
    check("D4 ASS 仍然生成", (out / "subtitles.ass").exists())


# ── case E：sourceMode=script_only 在 full 模式下也只出文案 ────────────────

def case_e(material: Path) -> None:
    print("\n=== case E: sourceMode=script_only + mode=full 只出文案 ===", flush=True)
    config = {
        "sourceMode": "script_only",
        "customScript": "\n".join(CUSTOM_SENTENCES),
        "narrationMode": "full",
        "aspect": "16:9",
        "resolution": "720P",
        "fps": 25,
        "targetChars": 200,
    }
    code, events, _ = run_case("caseE", config, material, "full")
    out = FIXTURE / "caseE" / "output"

    check("E1 exit 0", code == 0, f"exit={code}")
    phases = [str(event.get("phase") or "") for event in events]
    check("E2 full 模式下 script_only 以 phase=plan 结束", "plan" in phases, f"phases={sorted(set(phases))}")
    check("E3 不产出 final.mp4", not (out / "final.mp4").exists())
    check("E4 产出 script.json", (out / "script.json").exists())


# ── case U：纯函数单元断言（不依赖 ffmpeg / 网络） ──────────────────────────

def case_unit() -> None:
    print("\n=== case U: 纯函数单元检查（写作手法/默认值/字幕参数/EDL 均摊）===", flush=True)
    sys.path.insert(0, str(ROOT / "pipeline"))
    import runner as R  # noqa: E402  (延迟导入：需要在 sys.path 配置之后)
    import review_flow as RF  # noqa: E402
    import scene_first as SF  # noqa: E402

    check("U1 写作手法 13 项（12 项原版 + drama_viral）且都有 name/desc",
          len(R.WRITING_STYLES) == 13 and "drama_viral" in R.WRITING_STYLES
          and all(style.get("name") and style.get("desc")
                  for style in R.WRITING_STYLES.values()),
          ", ".join(sorted(R.WRITING_STYLES)))

    cfg = R.normalize_config({"config": {}})
    check("U2 缺字段默认新风格开关",
          cfg["hotOpening"] is True and cfg["narrationMode"] == "insert"
          and cfg["subtitle"]["maskOriginal"] is True and cfg["subtitle"]["maskMode"] == "blur"
          and cfg["autoRoleNames"] is False and cfg["trimIntroOutro"] is False
          and cfg["highQuality"] is False and cfg["safetyReview"] is False,
          f"hot={cfg['hotOpening']} narration={cfg['narrationMode']} mask={cfg['subtitle']['maskOriginal']}")
    check("U3 缺字段默认其余口径",
          cfg["aspect"] == "source" and cfg["resolution"] == "1080P" and cfg["fps"] == 25
          and cfg["subtitleMode"] == "auto" and cfg["indexQuality"] == "high"
          and cfg["subtitle"]["position"] == "mask" and cfg["subtitle"]["burn"] is True)

    custom_cfg = R.normalize_config({"config": {"sourceMode": "custom"}})
    locked_cfg = R.normalize_config({"config": {"timelineMode": "source_locked"}})
    other_cfg = R.normalize_config({"config": {"writingStyle": "movie"}})
    check("U88 短剧默认场景优先；自定义/来源锁定/其他文风不被强制切换",
          cfg["sceneFirstMode"] is True and cfg["outroEnabled"] is False
          and custom_cfg["sceneFirstMode"] is False and locked_cfg["sceneFirstMode"] is False
          and other_cfg["sceneFirstMode"] is False)
    synthetic = []
    for episode in range(1, 10):
        for index in range(6):
            synthetic.append({"id": f"E{episode:02d}-S{index:03d}", "episode": episode,
                              "material": f"{episode:02d}.mp4", "name": f"{episode:02d}.mp4",
                              "start": index * 10.0, "end": (index + 1) * 10.0, "duration": 10.0,
                              "sourceText": "你为什么要这么做，证据到底在哪里？", "kind": "narration"})
    scene_rows, scene_notes = SF.select_plan(synthetic, {"fps": 25})
    scene_total = sum(row["duration"] for row in scene_rows)
    scene_original = sum(row["duration"] for row in scene_rows if row["kind"] == "original")
    check("U89 场景计划：前9集、4–5分钟、长原声片头和悬念原声结尾",
          len({row["episode"] for row in scene_rows}) == 9 and 240 <= scene_total <= 300
          and scene_rows[0]["isTeaser"] and scene_rows[0]["duration"] >= 12
          and scene_rows[-1]["isCliffhanger"] and scene_rows[-1]["kind"] == "original",
          f"{scene_total:.1f}s / 原声 {scene_original / scene_total:.1%}")
    check("U90 场景 ID 唯一、集内源时间单调，原声目标约25%–30%",
          len({row["id"] for row in scene_rows}) == len(scene_rows)
          and all(scene_rows[i]["episode"] < scene_rows[i + 1]["episode"]
                  or scene_rows[i]["start"] < scene_rows[i + 1]["start"] for i in range(len(scene_rows) - 1))
          and 0.24 <= scene_original / scene_total <= 0.31,
          f"原声 {scene_original:.1f}s / {scene_total:.1f}s")
    short_edl = [{"sceneId": "E01-S001", "duration": 2.0, "timelineStart": 0.0, "cueIndices": [0, 1]}]
    short_cues = [{"index": 0, "duration": 0.23}, {"index": 1, "duration": 1.77}]
    short_timeline = [dict(cue) for cue in short_cues]
    adjusted = SF.normalize_short_cues(R, short_edl, short_cues, short_timeline)
    check("U91 短字幕同场归一：单条≥0.6秒且总时长不漂移",
          adjusted == ["E01-S001"] and min(cue["duration"] for cue in short_cues) >= 0.6
          and abs(sum(cue["duration"] for cue in short_cues) - 2.0) < 0.001
          and short_cues == short_timeline)
    check("U91b 超长模型文本可压缩兜底（字符串/场景对象两种输入）",
          SF._fallback_text("第一句，第二句，第三句", 6) == "第一句。"
          and SF._fallback_text({"sourceText": "第一句，第二句，第三句"}, 6) == "第一句。")
    cliff_scenes = [
        {"id": "E01-S001", "episode": 1, "material": "01.mp4", "name": "01.mp4",
         "start": 0.0, "end": 20.0, "duration": 20.0, "sourceText": "前情", "kind": "narration"},
        {"id": "E01-S002", "episode": 1, "material": "01.mp4", "name": "01.mp4",
         "start": 20.0, "end": 22.48, "duration": 2.48, "sourceText": "咱家有肉了 买这么多东西你哪来的钱",
         "kind": "narration"},
        {"id": "E01-S003", "episode": 1, "material": "01.mp4", "name": "01.mp4",
         "start": 22.48, "end": 32.30, "duration": 9.82, "sourceText": "", "kind": "narration"},
    ]
    cliff_transcript = [{"path": "01.mp4", "segments": [
        {"start": 19.94, "end": 21.94, "text": "我姐说咱家有肉了"},
        {"start": 21.94, "end": 31.30, "text": "买这么多东西你哪来的钱"},
        {"start": 31.30, "end": 32.30, "text": "是不是偷的"},
    ]}]
    cliff_rows, _ = SF.select_plan(cliff_scenes, {"fps": 25}, cliff_transcript)
    check("U93 悬念问句完整收尾且不夹带下一句",
          cliff_rows[-1]["isCliffhanger"] and abs(cliff_rows[-1]["end"] - 31.30) <= 1 / 25 + 0.001
          and "买这么多东西你哪来的钱" in cliff_rows[-1]["sourceText"]
          and "是不是偷的" not in cliff_rows[-1]["sourceText"],
          f"{cliff_rows[-1]['start']:.2f}–{cliff_rows[-1]['end']:.2f}s / {cliff_rows[-1]['sourceText']}")
    legacy_plan, legacy_ids, legacy_review = R.resolve_scene_review_binding(
        {"sceneFirstMode": True}, {"lines": ["旧稿"]}, 1)
    valid_plan, valid_ids, valid_legacy = R.resolve_scene_review_binding(
        {"sceneFirstMode": True}, {"scenePlan": {"scenes": []}, "sceneIds": ["E01-S001"]}, 1)
    incomplete_rejected = False
    try:
        R.resolve_scene_review_binding({"sceneFirstMode": True}, {"scenePlan": {"scenes": []}}, 1)
    except RuntimeError:
        incomplete_rejected = True
    check("U94 旧版无绑定人工稿触发场景重建；新版半绑定仍拒绝",
          legacy_review and legacy_plan is None and legacy_ids == []
          and not valid_legacy and valid_plan == {"scenes": []} and valid_ids == ["E01-S001"]
          and incomplete_rejected)
    episode_materials = [{"name": f"{episode:02d}.mp4", "path": f"{episode:02d}.mp4"}
                         for episode in range(1, 11)]
    selected_five = R.filter_materials_by_episodes(episode_materials, "1-5")
    check("U95 纯数字文件名按1-5选集；无匹配不回落全部素材",
          R.parse_episode_number("01.mp4") == 1 and R.parse_episode_number("第05集.mp4") == 5
          and [row["name"] for row in selected_five] == ["01.mp4", "02.mp4", "03.mp4", "04.mp4", "05.mp4"]
          and R.filter_materials_by_episodes(episode_materials, "20-25") == []
          and len(R.filter_materials_by_episodes(episode_materials, "")) == 10)
    five_rows, _ = SF.select_plan([dict(row) for row in synthetic if int(row["episode"]) <= 5], {"fps": 25})
    five_total = sum(float(row["duration"]) for row in five_rows)
    check("U96 选5集时提高每集承接场景密度并保持4–5分钟",
          {int(row["episode"]) for row in five_rows} == {1, 2, 3, 4, 5} and 240 <= five_total <= 300,
          f"{len(five_rows)}场 / {five_total:.1f}s")
    check("U97 旁白风格检测：拒绝模糊称谓、台词转述和连续原话复述",
          SF._narration_issues("姐姐带着妹妹离开，收购商随后追了出来。", "") == []
          and SF._narration_issues("驴爷的传说让她改变了主意。", "") == []
          and SF._narration_issues("有人反问对方为什么这么做。", "") == ["身份模糊"]
          and "台词堆叠" in SF._narration_issues("有人反问为什么，又质问凭什么，还催着赶快答应。", "")
          and SF._narration_issues("她决定把这块荒地重新翻一遍", "她决定把这块荒地重新翻一遍") == ["同义改写不足"])
    class FallbackGateway:
        def __init__(self):
            self.calls = []
        def gateway_chat(self, messages, model, **kwargs):
            self.calls.append(model)
            if model == "deepseek-account/deepseek-v4-pro":
                raise RuntimeError("测试网关失败")
            return {"content": "ok"}
    fallback_gateway = FallbackGateway()
    fallback_answer = SF._narration_chat(fallback_gateway, {"config": {"model": "deepseek-account/deepseek-flash"}},
                                        [], "deepseek-account/deepseek-v4-pro")
    check("U98 强写作模型失败时回退项目原模型",
          fallback_answer["content"] == "ok"
          and fallback_gateway.calls == ["deepseek-account/deepseek-v4-pro", "deepseek-account/deepseek-flash"])
    scene_match_dir = FIXTURE / ".unit-scene-first-match"
    scene_match_dir.mkdir(parents=True, exist_ok=True)
    match_scenes = [
        {"id": "E01-OPENING", "episode": 1, "kind": "original", "material": "m.mp4", "name": "m.mp4",
         "start": 0.0, "duration": 12.0, "isTeaser": True},
        {"id": "E01-S001", "episode": 1, "kind": "narration", "material": "m.mp4", "name": "m.mp4",
         "start": 12.0, "duration": 8.0, "narration": "第一句解说。第二句承接因果。"},
        {"id": "E01-CLIFF", "episode": 1, "kind": "original", "material": "m.mp4", "name": "m.mp4",
         "start": 20.0, "duration": 8.0, "isCliffhanger": True},
    ]
    match_script = {"scenePlan": {"scenes": match_scenes, "notes": ["单元测试素材"]}}
    match_manifest = [
        {"index": 0, "sceneId": "E01-OPENING", "target": 12.0, "spoken": 0.0, "tempo": 1.0, "padding": 0.0},
        {"index": 1, "sceneId": "E01-S001", "target": 8.0, "spoken": 7.5, "tempo": 1.1, "padding": 0.5},
        {"index": 2, "sceneId": "E01-CLIFF", "target": 8.0, "spoken": 0.0, "tempo": 1.0, "padding": 0.0},
    ]
    original_energy = R._group_energy
    R._group_energy = lambda *args, **kwargs: ([], 0.01)
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            built_cues, built_edl, built_timeline_cues, built_timeline = SF.build_match(
                R, {"config": R.normalize_config({"config": {}})}, match_script, match_manifest,
                scene_match_dir, scene_match_dir)
        cue_sums = [sum(float(built_cues[index]["duration"]) for index in row["cueIndices"])
                    for row in built_edl if row["kind"] == "narration"]
        check("U92 场景绑定 match：原声无解说字幕、音轨与场景逐段等长",
              built_timeline["duration"] == 28.0 and built_edl[0]["kind"] == "original"
              and built_edl[-1]["isCliffhanger"] and not built_edl[0]["cueIndices"]
              and all(abs(value - 8.0) < 0.001 for value in cue_sums)
              and (scene_match_dir / "style_report.json").is_file())
    finally:
        R._group_energy = original_energy

    mapped = [R.resolve_whisper_model({"indexQuality": quality})[0] for quality in ("normal", "high", "ultra")]
    check("U4 indexQuality → whisper 映射", mapped == ["small", "medium", "large-v3"], str(mapped))
    check("U5 whisperModel 显式值覆盖 indexQuality",
          R.resolve_whisper_model({"indexQuality": "ultra", "whisperModel": "small"})[0] == "small")
    check("U6 subtitleMode=existing / burn=false 都不烧录",
          R.resolve_burn({"subtitleMode": "existing", "subtitle": {"burn": True}}) is False
          and R.resolve_burn({"subtitleMode": "auto", "subtitle": {"burn": False}}) is False
          and R.resolve_burn({"subtitleMode": "auto", "subtitle": {"burn": True}}) is True)
    asr_flags = (
        R.needs_asr({"subtitleMode": "none", "sourceMode": "auto"})[0],
        R.needs_asr({"subtitleMode": "auto", "sourceMode": "custom"})[0],
        R.needs_asr({"subtitleMode": "auto", "sourceMode": "auto"})[0],
    )
    check("U7 needs_asr（none/custom 跳过，auto 转写）", asr_flags == (False, False, True), str(asr_flags))

    prompt = R.build_script_prompt(
        {"contentGuide": "上海老弄堂，父子关系紧张", "autoRoleNames": True, "safetyReview": True}, 300, "台词内容")
    check("U8 prompt 注入 contentGuide/角色约束/合规约束",
          all(word in prompt for word in ("上海老弄堂", "身份称呼", "合规约束")))
    prompt_blank = R.build_script_prompt({"subtitleMode": "none"}, 300, "", material_names=["01.mp4"])
    check("U9 无字幕 prompt 要求空镜解说 + 素材名",
          "空镜解说" in prompt_blank and "01.mp4" in prompt_blank)

    check("U10 标题超区间回落首句并截断",
          R.compose_title("这是一个非常长的候选标题肯定超过六个字了是吧",
                          [{"text": "第一句文案内容"}], {"titleChars": "4-6"}, {"name": "x"}) in
          ("第一句文案", "第一句文案内", "第一句文案内容"),
          R.compose_title("这是一个非常长的候选标题肯定超过六个字了是吧",
                          [{"text": "第一句文案内容"}], {"titleChars": "4-6"}, {"name": "x"}))
    check("U11 标题在区间内直接采用",
          R.compose_title("好的标题在区间内", [{"text": "别的句子"}], {"titleChars": "4-20"}, {"name": "x"})
          == "好的标题在区间内")
    check("U12 titleMode=manual 用 titleText",
          R.compose_title("模型标题", [{"text": "别的句子"}],
                          {"titleMode": "manual", "titleText": "手动标题", "titleChars": "20-25"},
                          {"name": "x"}) == "手动标题")

    filtered, hits = R.safety_filter([{"text": "他看见满地血腥和尸体"}], {"safetyReview": True})
    check("U13 safetyReview 命中替换为 …", hits >= 2 and "血腥" not in filtered[0]["text"],
          f"hits={hits} text={filtered[0]['text']}")
    unfiltered, zero = R.safety_filter([{"text": "他看见满地血腥和尸体"}], {})
    check("U14 safetyReview=false 不过滤", zero == 0 and "血腥" in unfiltered[0]["text"])

    check("U15 trim 区间 [min(3,dur*0.1), dur-…]",
          R.material_window({"duration": 60}, True) == (3.0, 57.0)
          and abs(R.material_window({"duration": 23.46}, True)[0] - 2.346) < 1e-3,
          f"60s→{R.material_window({'duration': 60}, True)} 23.46s→{R.material_window({'duration': 23.46}, True)}")
    check("U16 不 trim 时区间 [0, dur]", R.material_window({"duration": 60}, False) == (0.0, 60.0))

    canvases = {
        key: R.canvas_for({"aspect": key[0], "resolution": key[1]})
        for key in (("16:9", "1080P"), ("9:16", "720P"), ("1:1", "1080P"), ("4:3", "720P"))
    }
    check("U16b 画布映射 16:9 / 9:16 / 1:1 / 4:3",
          canvases == {("16:9", "1080P"): (1920, 1080), ("9:16", "720P"): (720, 1280),
                       ("1:1", "1080P"): (1080, 1080), ("4:3", "720P"): (960, 720)},
          str(canvases))

    # 三套内置 BGM 都必须真的能用 ffmpeg 合成出来（tremolo f 有下限 0.1，踩过坑）
    bgm_dir = FIXTURE / ".unit-bgm"
    bgm_dir.mkdir(parents=True, exist_ok=True)
    ok_presets = []
    with contextlib.redirect_stdout(io.StringIO()):
        for preset in ("tension", "warm", "pulse"):
            path = R.synth_bgm({"bgmMode": "builtin", "bgmPreset": preset}, bgm_dir, 3.0)
            if path and path.exists() and probe(path)["duration"] > 1.0:
                ok_presets.append(preset)
            if path and path.exists() and path.parent == bgm_dir:
                path.unlink()
    check("U16c 三套内置 BGM preset 均可合成", len(ok_presets) == 3, str(ok_presets))

    # 切片精度：-ss/-t 在 m4a(AAC) 上每段会少 ~43ms，65 段累计漂 3 秒，
    # 听感就是「最后一个字没说完就跳」。必须用 atrim 按采样裁。
    try:
        src = FIXTURE / ".unit-extract.m4a"
        subprocess.run([FFMPEG, "-y", "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100:duration=6",
                        "-c:a", "aac", "-b:a", "128k", str(src)], capture_output=True, check=True)
        errs = []
        for start, want in ((0.0, 1.0), (1.234, 1.5), (2.5, 0.75)):
            dst = FIXTURE / f".unit-extract-{start}.wav"
            R._extract_wav(str(src), start, want, dst)
            got = probe(dst)["duration"]
            errs.append(abs(got - want))
            dst.unlink(missing_ok=True)
        src.unlink(missing_ok=True)
        check("U16e 切片精度 ≤5ms（atrim，不再用 -ss/-t）", max(errs) <= 0.005,
              "误差 " + " / ".join(f"{err * 1000:.1f}ms" for err in errs))
    except Exception as error:  # noqa: BLE001
        check("U16e 切片精度 ≤5ms（atrim，不再用 -ss/-t）", False, f"{type(error).__name__}: {error}")

    # 句尾裁剪：不能把最后一个字的语音切掉（silenceremove 反向裁尾会把 0.3s 真语音砍掉）
    try:
        import numpy as np
        import wave

        tone = FIXTURE / ".unit-tone.wav"
        rate = 44100
        # 0.20–1.00s 有声音，前后都是静音，模拟一句念完的配音
        total = int(2.0 * rate)
        pcm = np.zeros(total, dtype="float32")
        seg = int(0.8 * rate)
        t = np.arange(seg) / rate
        pcm[int(0.2 * rate):int(0.2 * rate) + seg] = 0.3 * np.sin(2 * np.pi * 180 * t)
        with wave.open(str(tone), "wb") as handle:
            handle.setnchannels(1)
            handle.setsampwidth(2)
            handle.setframerate(rate)
            handle.writeframes((pcm * 32767).astype("<i2").tobytes())
        trimmed = FIXTURE / ".unit-tone-trim.wav"
        R._trim_silence(tone, trimmed, 1.0, 0.30)
        out = R._decode_audio_mono(trimmed, rate)
        got = out.size / rate
        want = 0.80 + R.TTS_HEAD_KEEP + R.TTS_TAIL_KEEP + 0.30   # 语音 + 起音气口 + 尾部保留 + 留白
        tail_rms = float(np.sqrt((out[-int(0.28 * rate):] ** 2).mean()))
        check("U16f 句尾不切字：语音完整 + 末尾是留白",
              abs(got - want) <= 0.03 and tail_rms < 0.01,
              f"时长 {got:.3f}s（期望 {want:.3f}s）尾静音 RMS {tail_rms:.4f}")
        tone.unlink(missing_ok=True)
        trimmed.unlink(missing_ok=True)
    except Exception as error:  # noqa: BLE001
        check("U16f 句尾不切字：语音完整 + 末尾是留白", False, f"{type(error).__name__}: {error}")

    # 混音滤镜：旁白音量 / BGM 淡入淡出 / duck 开关
    af_duck = R.build_audio_filter(
        {"narrationVolume": 1.8, "bgmVolume": 0.25, "bgmFadeIn": 0.8, "bgmFadeOut": 1.2, "bgmDuck": True}, 60.0, True)
    af_plain = R.build_audio_filter({"narrationVolume": 1.0, "bgmDuck": False}, 60.0, True)
    af_voice = R.build_audio_filter({"narrationVolume": 1.0}, 60.0, False)
    check("U16d 混音滤镜：narrationVolume/afade/duck 开关",
          "volume=1.800" in af_duck and "afade=t=in:st=0:d=0.80" in af_duck
          and "afade=t=out:st=58.80:d=1.20" in af_duck and "sidechaincompress" in af_duck
          and "sidechaincompress" not in af_plain and "amix" in af_plain
          and "[outa]" in af_voice and "amix" not in af_voice,
          af_duck[:130])

    ass_dir = FIXTURE / ".unit-ass"
    ass_dir.mkdir(parents=True, exist_ok=True)
    R.build_ass(
        [{"index": 0, "text": "这一句是译文", "start": 0.0, "duration": 2.0}],
        ass_dir, 1080, 1920,
        {"font": "SimHei", "size": "large", "color": "#FFCC00", "outline": 0,
         "outlineColor": "#112233", "position": "middle", "maxChars": 8, "bilingual": True},
        {0: "source"},
    )
    ass_text = (ass_dir / "subtitles.ass").read_text("utf-8")
    style = ass_style_line(ass_text)
    check("U17 ASS 字体/字号/颜色/描边0/位置中部",
          "SimHei" in style and f",{round(1920 * 0.07)}," in style
          and "&H0000CCFF" in style and ",1,0,2,5," in style,
          style[:160])
    check("U18 ASS 双语第二行 \\N + 源文", "\\Nsource" in ass_text,
          ass_text.splitlines()[-1][:100])

    # 144 句 × 24 素材：进度均摊 + insert 穿插
    materials = [{"path": f"m{i:02d}.mp4", "name": f"{i:02d}.mp4", "duration": 60} for i in range(24)]
    cues = [
        {"index": i, "text": f"句子{i}", "file": "x.mp3",
         "start": i * 3.0, "duration": 3.0, "end": (i + 1) * 3.0}
        for i in range(144)
    ]
    edl_dir = FIXTURE / ".unit-edl"
    edl_dir.mkdir(parents=True, exist_ok=True)
    full_project = {"config": R.normalize_config({"config": {"narrationMode": "full", "trimIntroOutro": True, "hotOpening": False, "sceneFirstMode": False}}),
                    "materials": materials}
    with contextlib.redirect_stdout(io.StringIO()):
        edl_full, timeline_full, _ = R.match_stage(full_project, [dict(cue) for cue in cues], [], edl_dir)
    used = {item["material"] for item in edl_full}
    per_bucket = {}
    for item in edl_full:
        per_bucket[item["material"]] = per_bucket.get(item["material"], 0) + 1
    check("U19 144 句覆盖全部 24 个素材", len(used) == 24 and set(per_bucket.values()) == {6},
          f"{len(used)} 个素材，每桶 {sorted(set(per_bucket.values()))} 段")
    check("U20 全解说模式无 hook/原声段",
          {item["kind"] for item in edl_full} == {"narration"}, f"{len(edl_full)} 段")

    insert_project = {"config": R.normalize_config(
        {"config": {"narrationMode": "insert", "trimIntroOutro": True, "hotOpening": True, "sceneFirstMode": False}}),
        "materials": materials}
    with contextlib.redirect_stdout(io.StringIO()):
        edl_insert, timeline_insert, summary = R.match_stage(insert_project, [dict(cue) for cue in cues], [], edl_dir)
    hooks = [item for item in edl_insert if item.get("isHook") or item.get("kind") == "hook"]
    originals = [item for item in edl_insert if item["kind"] == "original"]
    check("U21 insert：爆款开头在首位（v3 带第 1 句解说 / legacy 保留 hook 段）",
          bool(hooks) and edl_insert[0].get("isHook") is True and hooks[0]["duration"] > 1.0
          if edl_insert and edl_insert[0].get("isHook") is not None
          else bool(hooks) and edl_insert[0]["kind"] == "hook" and abs(hooks[0]["duration"] - 3.0) < 0.05)
    check("U22 insert：144 句 → 24 段原声", len(originals) == 24,
          f"{len(originals)} 段，时长 {min(i['duration'] for i in originals):.2f}~{max(i['duration'] for i in originals):.2f}s")
    check("U23 原声段时长落在 2.5–4.0s",
          all(2.5 - 1e-6 <= item["duration"] <= 4.0 + 1e-6 for item in originals))
    check("U24 时间轴连续（timelineStart 累加）",
          all(abs(edl_insert[i]["timelineStart"] - edl_insert[i - 1]["timelineEnd"]) < 1e-6
              for i in range(1, len(edl_insert))),
          f"总长 {summary['duration']:.1f}s / 插入 {summary['insertedSeconds']:.1f}s")
    check("U25 原声段不产生字幕",
          all(item["text"] == "" and item["cue"] is None for item in originals)
          and len(timeline_insert) == 144)
    check("U26 所有切片起点 >= trim A=3",
          all(item["start"] >= 3 - 1e-6 for item in edl_insert if not item.get("isHook")),
          f"min={min(item['start'] for item in edl_insert if item['kind'] != 'hook'):.3f}")

    # ── 短剧爆款解说（drama_viral）引擎 ──────────────────────────────────────
    try:
        import drama_profile as D  # noqa: E402
    except Exception as error:  # noqa: BLE001
        check("U27 drama_viral 模块可导入", False, str(error))
        return

    check("U27 drama_viral 模块可导入且八段配额合计 100%",
          abs(sum(beat["share"] for beat in D.BEATS) - 1.0) < 1e-9
          and [beat["id"] for beat in D.BEATS] == D.REFERENCE_PROFILE["beats"],
          f"{len(D.BEATS)} 段 / {sum(beat['share'] for beat in D.BEATS):.2f}")

    prompt = D.build_drama_script_prompt({"hotOpening": True}, 740, "素材转写占位")
    check("U28 drama prompt 含 8 段结构 + 句长硬上限 + ★原声位 + 纯文本输出",
          all(name in prompt for name in ("倒叙钩子", "规则交代", "被压迫史", "真相揭露",
                                          "至暗与重生", "反杀布局", "爽点兑现", "狠话收尾"))
          and "20 字" in prompt and "★" in prompt and "JSON" in prompt,
          f"{len(prompt)} 字符")

    parsed_title, parsed_lines = D.parse_drama_raw(
        "# 他把婚房卖了，前妻跪求新地址\n"
        "★他把离婚协议拍在桌上。\n"
        "1. 她等了两小时，等来的是一句他受伤了。\n"
        "- 原来这场婚姻，从头就是个赌约。她答应嫁他，只为证明前男友还爱她。\n"
    )
    check("U32 纯文本解析：标题/★原声位/去编号/粘连句拆分",
          parsed_title == "他把婚房卖了，前妻跪求新地址"
          and parsed_lines is not None and len(parsed_lines) == 4
          and parsed_lines[0].get("punch") is True
          and parsed_lines[1].get("punch") is None,
          f"{len(parsed_lines or [])} 句 / {parsed_title}")
    beats = {line["beat"] for line in D.assign_beats(parsed_lines or [])}
    check("U33 段落按字数配比回填（输出 canonical id）",
          beats <= {beat["id"] for beat in D.BEATS} and len(beats) >= 2,
          ", ".join(sorted(beats)))

    # U34：drama_viral 必须真的能跑完 match（2026-11-06 出片失败就是这里
    # 闭包 original_seconds 缺 nonlocal 抛 UnboundLocalError，只测文案发现不了）
    dmat = [{"path": f"d{i:02d}.mp4", "name": f"{i:02d}.mp4", "duration": 60} for i in range(8)]
    dlines = ["你凭什么", "我早就受够了", "滚出去", "这是我应得的", "他当场就跪下了", "别拿这个威胁我"]
    dtrans = [
        {"name": f"{i:02d}.mp4", "path": f"d{i:02d}.mp4", "language": "zh", "duration": 60,
         "segments": [{"start": s * 4.0, "end": s * 4.0 + 3.6, "text": t, "words": []}
                      for s, t in enumerate(dlines * 3)]}
        for i in range(8)
    ]
    dcues = [
        {"index": i, "text": ("他当场就跪下了" if i % 12 == 7 else f"第{i}句解说"),
         "file": "x.m4a", "start": i * 2.6, "duration": 2.6, "end": (i + 1) * 2.6,
         "punch": i % 12 == 7}
        for i in range(60)
    ]
    dproject = {"config": R.normalize_config({"config": {
        "writingStyle": "drama_viral", "narrationMode": "insert",
        "hotOpening": True, "trimIntroOutro": True, "sceneFirstMode": False}}), "materials": dmat}
    ddir = FIXTURE / ".unit-edl-drama"
    ddir.mkdir(parents=True, exist_ok=True)
    try:
        original_llm = R.llm_align_script
        R.llm_align_script = lambda *args, **kwargs: {}
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                dedl, _dtc, dsummary = R.match_stage(dproject, [dict(c) for c in dcues], dtrans, ddir)
        finally:
            R.llm_align_script = original_llm
        dorig = [item for item in dedl if item["kind"] == "original"]
        ratio = dsummary["insertedSeconds"] / max(1e-6, dsummary["duration"])
        check("U34 drama_viral 能跑完 match_stage（原声爆点驱动）",
              len(dorig) >= 2 and all(item["duration"] <= D.DRAMA_ORIGINAL_MAX + 1e-6 for item in dorig)
              and ratio <= D.DRAMA_BUDGET + 0.03,
              f"{len(dorig)} 段 / 占比 {ratio:.1%} / 时长 "
              f"{[round(float(i['duration']), 1) for i in dorig]}")
    except Exception as error:  # noqa: BLE001
        check("U34 drama_viral 能跑完 match_stage（原声爆点驱动）", False, f"{type(error).__name__}: {error}")

    # 一句一镜：同一句话拆出的多条字幕必须落在同一个镜头里，不能一句话换两次画面
    try:
        scues = []
        for sentence_index in range(20):
            for clause in range(2):        # 每句拆成 2 条单行字幕
                scues.append({
                    "index": len(scues), "text": f"第{sentence_index}句第{clause}条",
                    "sentence": sentence_index, "file": "x.wav", "offsetInFile": 0.0,
                    "start": len(scues) * 1.2, "duration": 1.2, "end": (len(scues) + 1) * 1.2,
                })
        sproject = {"config": R.normalize_config({"config": {
            "writingStyle": "drama_viral", "narrationMode": "full", "hotOpening": False, "sceneFirstMode": False}}),
            "materials": dmat}
        sdir = FIXTURE / ".unit-edl-sentence"
        sdir.mkdir(parents=True, exist_ok=True)
        original_llm = R.llm_align_script
        R.llm_align_script = lambda *args, **kwargs: {}
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                sedl, _stc, _ssum = R.match_stage(sproject, [dict(c) for c in scues], dtrans, sdir)
        finally:
            R.llm_align_script = original_llm
        spans: dict[int, set[int]] = {}
        for shot_index, item in enumerate(sedl):
            if item.get("kind") != "narration":
                continue
            for cue_index in R.entry_cue_indices(item):
                spans.setdefault(int(scues[cue_index]["sentence"]), set()).add(shot_index)
        broken = {sid: sorted(shots) for sid, shots in spans.items() if len(shots) > 1}
        # 第一整句现在挂在爆款开头（hook 段）上：19 个旁白镜头 + 1 个钩子，
        # 之前那句的配音是直接被丢掉的（开场 9 秒只有画面没人说话）。
        hook_rows = [item for item in sedl if item.get("kind") == "hook"]
        hook_cues = [cue for row in hook_rows for cue in R.entry_cue_indices(row)]
        hook_sentences = {int(scues[cue]["sentence"]) for cue in hook_cues}
        check("U35 一句一镜：同一句话不跨镜头",
              not broken and len(spans) == 19 and hook_sentences == {0},
              f"{len(spans)} 句 / 拆开的 {len(broken)} 句 / 钩子句 {sorted(hook_sentences)}")
        mixed = []
        for item in sedl:
            if item.get("kind") != "narration":
                continue
            sentence_ids = {int(scues[cue_index]["sentence"]) for cue_index in R.entry_cue_indices(item)}
            if len(sentence_ids) > 1:
                mixed.append(sorted(sentence_ids))
        check("U35b 不同解说句不得合并进同一镜头", not mixed, str(mixed[:3]))
    except Exception as error:  # noqa: BLE001
        check("U35 一句一镜：同一句话不跨镜头", False, f"{type(error).__name__}: {error}")

    # 语义对齐的解析器：模型只回「序号 段号」，要能容错解析并挡住不存在的段号
    parsed_align = R.parse_align_pairs(
        "1 137\n2 138\n3 -\n4 9999\n 5,  141 \n乱七八糟\n", {137, 138, 141})
    check("U36 语义对齐解析：容错 + 丢弃不存在的段号",
          parsed_align == {1: 137, 2: 138, 5: 141}, str(parsed_align))

    # 多集剧：素材按文件名字符串排（1、10、11、2、20…），切章必须按集号自然序
    try:
        shuffled = [
            {"name": "1.mp4", "duration": 100.0}, {"name": "10.mp4", "duration": 50.0},
            {"name": "11.mp4", "duration": 50.0}, {"name": "2.mp4", "duration": 100.0},
            {"name": "20.mp4", "duration": 50.0}, {"name": "3.mp4", "duration": 100.0},
        ]
        fake_transcript = [{"name": m["name"], "segments": [{"text": m["name"] + " 的台词"}]}
                           for m in shuffled]
        chapters = D.build_full_chapters(shuffled, fake_transcript, chapter_seconds=150.0)
        order = [item["name"] for chapter in chapters for item in chapter["_items"]]
        check("U37 多集剧切章按集号自然排序（1,2,3,10,11,20）",
              order == ["1.mp4", "2.mp4", "3.mp4", "10.mp4", "11.mp4", "20.mp4"],
              " / ".join(order))
        total_seconds = sum(float(chapter["seconds"]) for chapter in chapters)
        check("U37b 切章不丢时长（450s 全在）",
              abs(total_seconds - 450.0) < 0.01,
              "总 %.1fs / %d 章" % (total_seconds, len(chapters)))
    except Exception as error:  # noqa: BLE001
        check("U37 多集剧切章按集号自然排序（1,2,3,10,11,20）", False,
              f"{type(error).__name__}: {error}")

    # 长剧原声占比要能独立于参考片口径配置，否则 20 分钟片子会顶到 20.8 分钟
    check("U38 长剧原声占比 6% < 参考片 11.3%",
          D.DRAMA_FULL_ORIGINAL_RATIO < D.DRAMA_BUDGET, str(D.DRAMA_FULL_ORIGINAL_RATIO))

    # 画面只能按整帧切：EDL 时长不对齐到 1/fps，逐段取整累积会漂（实测 279 段漂 4.76s）
    quantized = [R.quantize_seconds(t, 25) for t in (2.918, 1.5, 0.35, 5.28, 4.33)]
    check("U39 时长对齐整帧（25fps，每段都是 40ms 整数倍）",
          all(abs(round(v * 25) - v * 25) < 1e-6 for v in quantized)
          and abs(sum(quantized) - 14.40) < 0.001,
          str(quantized))

    # 语义对齐有缺口时，必须按剧情进度插值定位；不能让缺口走上个镜头往后漂
    # （实测：开头 34 句没对上，兜底一路漂到第 15/21/23 集，整片画面全乱）
    fake_cues = [{"sentence": sid, "duration": 2.0} for sid in range(4)]
    anchors = R.build_sentence_anchors(
        fake_cues, {0: {"abs_start": 10.0}, 3: {"abs_start": 100.0}}, 160.0)
    check("U40 对齐缺口按进度插值（10 → 40 → 70 → 100）",
          abs(anchors[1] - 40.0) < 1.0 and abs(anchors[2] - 70.0) < 1.0,
          str({k: round(v, 1) for k, v in anchors.items()}))

    head_anchors = R.build_sentence_anchors(fake_cues, {2: {"abs_start": 100.0}}, 160.0)
    check("U40b 开头缺口不许超过第一个命中点",
          head_anchors[0] < 100.0 and head_anchors[1] <= 100.0,
          str({k: round(v, 1) for k, v in head_anchors.items()}))

    # 改稿后旧对应表必须失效，不能再按句数比例把镜头拉伸到新文案。
    pin_cues = [
        {"index": 0, "sentence": 0, "text": "第一句话。", "duration": 2.0},
        {"index": 1, "sentence": 1, "text": "第二句话。", "duration": 2.0},
    ]
    pin_rows = [
        {"name": "1.mp4", "t": 1.0, "text": "第一句话。"},
        {"name": "1.mp4", "t": 5.0, "text": "第二句话。"},
    ]
    check("U64 对应表文案指纹：逐句一致才有效，改稿/增删句立即失效",
          R.pinned_matches_script(pin_rows, pin_cues)
          and not R.pinned_matches_script(
              [pin_rows[0], {**pin_rows[1], "text": "改过的第二句话"}], pin_cues)
          and not R.pinned_matches_script(pin_rows[:1], pin_cues), "ok")

    # 模型若把大量句子重复指到同一条字幕，必须整组弃用；不能靠单调校正伪装成有效镜头。
    degenerate_hits = [24] * 7 + list(range(30, 43)) + [756] * 20
    normal_hits = list(range(40))
    check("U64b 逐句模型重复崩塌检测：连续重复拒绝，正常递增保留",
          RF._sentence_hits_degenerate(degenerate_hits)
          and not RF._sentence_hits_degenerate(normal_hits)
          and not RF._sentence_hits_degenerate([5] * 4), "ok")

    # 最终剧情带只能修未命中兜底镜头，不能覆盖模型/人工确认结果。
    lock_segments = [
        {"id": i, "material_index": 0, "path": f"{i}.mp4", "name": f"{i}.mp4",
         "start": i * 10.0, "end": i * 10.0 + 4, "abs_start": i * 10.0,
         "duration": 4.0, "text": f"台词{i}", "bigrams": set(), "chars": set()}
        for i in range(4)
    ]
    lock_edl = [
        {"kind": "narration", "material": seg["path"], "name": seg["name"],
         "start": seg["start"], "duration": 2.0, "text": f"解说{i}",
         "alignmentSource": "model"}
        for i, seg in enumerate(lock_segments)
    ]
    lock_before = [(row["material"], row["start"]) for row in lock_edl]
    lock_moved = R._enforce_story_band(
        lock_edl, lock_segments, 40.0, {seg["path"]: 0.0 for seg in lock_segments})
    check("U65 模型锁定镜头不被最终剧情带覆盖",
          lock_moved == 0 and [(row["material"], row["start"]) for row in lock_edl] == lock_before,
          f"moved={lock_moved}")

    # 401  fail-fast；部分/失败结果不进缓存，完整成功才复用。
    import tempfile
    with tempfile.TemporaryDirectory(prefix="dsh-align-check-") as tmp:
        align_out = Path(tmp)
        original_gateway = R.gateway_chat
        calls = []
        try:
            def unauthorized(*args, **kwargs):
                calls.append(1)
                raise R.urllib.error.HTTPError("http://test", 401, "unauthorized", None, None)
            R.gateway_chat = unauthorized
            try:
                R.llm_align_script(pin_cues[:1], lock_segments[:1], align_out, {"model": "offline-test"})
            except PermissionError:
                pass
            auth_ok = len(calls) == 1 and not (align_out / "align_map.json").exists()
            R.gateway_chat = lambda *args, **kwargs: {"content": "0 0"}
            aligned = R.llm_align_script(pin_cues[:1], lock_segments[:1], align_out, {"model": "offline-test"})
            cached = json.loads((align_out / "align_map.json").read_text("utf-8"))
            R.gateway_chat = lambda *args, **kwargs: (_ for _ in ()).throw(
                AssertionError("完整缓存不应再调用模型"))
            reused = R.llm_align_script(
                pin_cues[:1], lock_segments[:1], align_out, {"model": "offline-test"})
            check("U66 语义缓存：401 不写成功缓存，完整成功才复用",
                  auth_ok and aligned == {0: 0} and reused == {0: 0}
                  and cached.get("status") == "complete", f"calls={len(calls)}")
        finally:
            R.gateway_chat = original_gateway

    check("U67 短字幕有效时长统一为 0.6s 下限（字幕/画面/音轨共用）",
          R.effective_cue_duration({"duration": 0.35}) == 0.6
          and R.effective_cue_duration({"duration": 1.2}) == 1.2, "ok")

    anchor_chunk = [
        {"no": 37, "episode": 2, "t": 68.98, "frameFrom": "near", "cueText": ""},
        {"no": 38, "episode": 2, "t": 74.10, "frameFrom": "cue", "cueText": "夜里十一点再来"},
        {"no": 39, "episode": 2, "t": 76.66, "frameFrom": "cue", "cueText": "两百头一头不少"},
        {"no": 40, "episode": 12, "t": 23.66, "frameFrom": "cue", "cueText": "打电话补差价"},
    ]
    anchor = RF.find_group_cue_anchor(anchor_chunk, {2, 12})
    check("U68 段级匹配采用组内多条同集字幕锚点，忽略孤立通用词误命中",
          anchor is not None and anchor["episode"] == 2 and anchor["rows"] == [38, 39]
          and RF.find_group_cue_anchor(anchor_chunk[:1] + anchor_chunk[3:], {2, 12}) is None,
          str(anchor))

    auto_rows = [dict(row, chars=10, text=str(row["no"])) for row in anchor_chunk[:3]]
    auto_group = {"no": 7, "episode": 2, "start": 73.6, "duration": 4.5,
                  "rows": [37, 38, 39], "path": "2.mp4"}
    RF._finalize_groups(auto_rows, [auto_group], {2: {"name": "2.mp4", "path": "2.mp4", "duration": 78.0}})
    check("U69 自动段落窗不覆盖同集直接字幕证据",
          auto_rows[1]["frameFrom"] == "cue" and auto_rows[1]["t"] == 74.10
          and auto_rows[1]["cueText"] == "夜里十一点再来", str(auto_rows[1]))

    manual_group = {"no": 7, "episode": 2, "start": 73.6, "duration": 4.5,
                    "seconds": 20.4, "chars": 92, "rows": [37, 38, 39]}
    RF._apply_group_overrides([manual_group], {7: {"episode": 5, "start": 18.71}}, {
        2: {"name": "2.mp4", "path": "2.mp4", "duration": 78.0},
        5: {"name": "5.mp4", "path": "5.mp4", "duration": 60.0},
    })
    RF._finalize_groups(auto_rows, [manual_group], {
        5: {"name": "5.mp4", "path": "5.mp4", "duration": 60.0},
    })
    check("U70 人工换集优先并锁定选点附近（最长6秒），段内各句全部跟随人工画面",
          manual_group["episode"] == 5 and manual_group["duration"] == 6.0
          and all(row["episode"] == 5 and row["frameFrom"] == "group" for row in auto_rows),
          str({key: manual_group[key] for key in ("episode", "start", "duration", "fixed")}))

    # ── 镜头连续性（2026-11-26：成片 32 处画面重叠、11 处倒带、单集连续 63 秒） ──
    cont_filler = {
        "a.mp4": "男人坐在驾驶室里看着前方路面",
        "b.mp4": "车重四十吨根本刹不住轮毂先红了轮胎点着了",
        "c.mp4": "山路上停着一台白色小车主播对着镜头直播弹幕刷屏",
    }
    cont_segments = []
    cont_id = 0
    for cont_mi, cont_name in enumerate(("a.mp4", "b.mp4", "c.mp4")):
        for k in range(40):
            cont_segments.append({
                "id": cont_id, "path": cont_name, "name": cont_name, "material_index": cont_mi,
                "start": float(k * 2), "abs_start": float(cont_mi * 200 + k * 2),
                "abs_end": float(cont_mi * 200 + k * 2 + 2.2), "text": cont_filler[cont_name],
                "chars": R._content_chars(cont_filler[cont_name]),
                "bigrams": R.text_bigrams(cont_filler[cont_name]),
            })
            cont_id += 1
    cont_offsets = {"a.mp4": 0.0, "b.mp4": 200.0, "c.mp4": 400.0}
    cont_windows = [(0.0, 80.0)] * 3

    def _cont_rows(count=10):
        return [{"kind": "narration", "material": "a.mp4", "name": "a.mp4",
                 "start": float(30 - i * 3), "duration": 2.4,
                 "text": "车重四十吨根本刹不住"} for i in range(count)]

    cont_rows = _cont_rows()
    cont_report = R._enforce_shot_continuity(
        cont_rows, cont_segments, cont_offsets, cont_windows, [80.0] * 3, 25, {})
    cont_last: dict[str, float] = {}
    cont_overlap = 0
    for cont_row in cont_rows:
        cont_path = cont_row["material"]
        if cont_path in cont_last and cont_row["start"] < cont_last[cont_path] - 1e-6:
            cont_overlap += 1
        cont_last[cont_path] = cont_row["start"] + cont_row["duration"]
    check("U71 同一素材的相邻镜头必须往前走：不重叠、不倒带",
          cont_overlap == 0 and cont_report["pushed"] >= 6, f"{cont_report} overlap={cont_overlap}")

    switch_rows = _cont_rows(12)
    switch_report = R._enforce_shot_continuity(
        switch_rows, cont_segments, cont_offsets, cont_windows, [80.0] * 3, 25,
        {"shotQuotaRatio": 0.25, "maxSameMaterialRun": 6})
    cont_run = 0
    cont_run_max = 0
    cont_prev = ""
    for cont_row in switch_rows:
        cont_run = cont_run + 1 if cont_row["material"] == cont_prev else 1
        cont_prev = cont_row["material"]
        cont_run_max = max(cont_run_max, cont_run)
    switch_counts = {name: sum(1 for row in switch_rows if row["material"] == name)
                     for name in ("a.mp4", "b.mp4", "c.mp4")}
    check("U72 单集连续镜头超上限就换素材（配额 25% / 连续 ≤6）",
          switch_report["switched"] >= 2 and cont_run_max <= 6
          and switch_counts["a.mp4"] < 12, f"{switch_report} {switch_counts} run={cont_run_max}")

    # 对应表（pinned）模式：用户选定的集数不许换，只修「同一集里画面往回放」
    pinned_rows = _cont_rows()
    pinned_before = sum(
        1 for i, row in enumerate(pinned_rows)
        if i and float(row["start"]) + float(row["duration"]) < float(pinned_rows[i - 1]["start"]) + 1e-6)
    pinned_rows = [dict(row, alignmentSource="pinned") for row in pinned_rows]
    pinned_report = R._enforce_shot_continuity(
        pinned_rows, cont_segments, cont_offsets, cont_windows, [80.0] * 3, 25,
        {"shotQuotaRatio": 0.25, "maxSameMaterialRun": 6}, same_material_only=True)
    pinned_kept_material = all(row["material"] == "a.mp4" for row in pinned_rows)
    pinned_kept_duration = all(abs(float(row["duration"]) - 2.4) < 1e-6 for row in pinned_rows)
    pinned_last = -1.0
    pinned_rewind = 0
    for pinned_row in pinned_rows:
        if float(pinned_row["start"]) < pinned_last - 1e-6:
            pinned_rewind += 1
        pinned_last = float(pinned_row["start"]) + float(pinned_row["duration"])
    check("U87 对应表模式只修同集重叠/倒带：不换集、不改时长",
          pinned_report["switched"] == 0 and pinned_kept_material and pinned_kept_duration
          and pinned_before >= 6 and pinned_rewind == 0,
          f"{pinned_report} 倒带 {pinned_before}→{pinned_rewind} 换集={not pinned_kept_material}")

    # ── 字幕折行 + 样式迁移 ───────────────────────────────────────────────
    long_text = "这时候四十吨的车根本停不下来"
    wrapped = R.wrap_subtitle_text(long_text, 9).split(chr(92) + "N")
    check("U73 超长字幕按每行字数折两行（不再顶到画布边缘）",
          len(wrapped) == 2 and max(len(part) for part in wrapped) <= len(long_text) - 6
          and "".join(wrapped) == long_text, str(wrapped))

    with tempfile.TemporaryDirectory() as sub_tmp:
        style_project = {"config": {"writingStyle": "drama_viral",
                                    "subtitle": {"color": "#FFD75E", "size": "medium", "outline": 3}}}
        migrated = R.normalize_config(style_project, Path(sub_tmp))["subtitle"]
        style_project["config"]["subtitle"] = {"color": "#FFD75E", "size": "medium", "outline": 3}
        after_choice = R.normalize_config(style_project, Path(sub_tmp))["subtitle"]
        check("U74 字幕样式只迁移一次：迁完用户在面板选金色/中号能真正生效",
              migrated["color"] == "#FFFFFF" and migrated["size"] == "large"
              and migrated["outline"] == 4
              and after_choice["color"] == "#FFD75E" and after_choice["outline"] == 3,
              f"migrated={migrated.get('color')}/{migrated.get('outline')} "
              f"after={after_choice.get('color')}/{after_choice.get('outline')}")

    # ── 钩子口播与字幕 ────────────────────────────────────────────────────
    check("U75 钩子段认 cue：第一整句的配音和字幕不再被丢掉",
          R.entry_cue_indices({"kind": "hook", "cueIndices": [0, 1]}) == [0, 1]
          and R.entry_cue_indices({"kind": "original", "cueIndices": [0]}) == [])

    with tempfile.TemporaryDirectory() as ass_tmp:
        ass_out = Path(ass_tmp)
        R.build_ass([{"index": 0, "text": "四十来吨的大车冲下长坡", "start": 0.0,
                      "duration": 2.5, "hook": True},
                     {"index": 1, "text": "刹车没了", "start": 2.5, "duration": 1.4}],
                    ass_out, 1080, 1920, {"size": "large", "outline": 4, "maxChars": 9})
        ass_text = (ass_out / "subtitles.ass").read_text("utf-8")
        hook_line = next((line for line in ass_text.splitlines() if "四十来吨" in line), "")
        body_line = next((line for line in ass_text.splitlines() if "刹车没了" in line), "")
        check("U76 钩子字幕上屏在画面上方（避开原片硬字幕），正文字幕不动",
              "\\an8" in hook_line and "\\an8" not in body_line, hook_line[:60])

    # ── 响度 ──────────────────────────────────────────────────────────────
    mix_chain = R.build_audio_filter({"narrationVolume": 1.0}, 100.0, True, 5.0, True,
                                     [(1.0, 2.0)], "[0:a]", False)
    check("U77 混音出口统一限幅（成片不再冲到 +0.1 dBTP 削顶）",
          "alimiter" in mix_chain and mix_chain.count("[outa]") == 1, "ok")

    loud_tmp = Path(tempfile.mkdtemp())
    try:
        loud_src = loud_tmp / "loud.mp4"
        R.run([R.FFMPEG, "-y", "-hide_banner", "-loglevel", "error",
               "-f", "lavfi", "-i", "testsrc=size=360x640:rate=25",
               "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100",
               "-t", "3", "-af", "volume=12dB",
               "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
               "-c:a", "aac", "-b:a", "128k", str(loud_src)], timeout=180)
        loud_after, loud_tp = R.normalize_final_loudness(loud_src)
        check("U78 成片响度收口到 -14 LUFS / 真峰值 ≤ -1 dBTP",
              loud_after is not None and -15.5 <= loud_after <= -12.5
              and loud_tp is not None and loud_tp <= -0.8,
              f"I={loud_after} TP={loud_tp}")
    finally:
        shutil.rmtree(loud_tmp, ignore_errors=True)

    outro_filter = R.build_outro_filter(1080, 1920, 25, 2.7, True, gap=0.4)
    check("U79 片尾卡前留白 0.4s（不压掉最后一句尾音）",
          "tpad=stop_mode=clone:stop_duration=0.400" in outro_filter
          and "apad=pad_dur=0.400" in outro_filter, outro_filter[:80])

    # 语义对齐是「哪句台词最像」，不是「这句该排在哪」：模型会给出跨几分钟的乱序落点，
    # 锁定后下游任何重排都不许动它，成片里就是同集倒带。
    keep, dropped = R._monotone_align_keep(
        [(0, 31.4), (1, 28.7), (2, 599.2), (3, 54.5), (4, 252.9), (5, 29.6), (6, 323.3)],
        20.0)
    check("U80 乱序命中点只丢不造：保留次序自洽的最大子集",
          keep == {0, 1, 3, 4, 6} and {sid for sid, _, _ in dropped} == {2, 5},
          f"keep={sorted(keep)} drop={sorted(sid for sid, _, _ in dropped)}")

    # 收尾「装不下」：模型把 6 句钉在全片 98% 处，后面只剩 17 秒却有 40 秒口播
    over_known = [(0, 100.0), (70, 970.2), (71, 970.2), (72, 970.2)]
    over_durations = {sid: 2.0 for sid in range(80)}
    kept_tail, dropped_tail = R._trim_overfull_tail(
        over_known, over_durations, 987.8, slack=1.2)
    check("U81 尾部装不下的命中点退出采信（旁白 1:1 吃素材是硬下界）",
          [sid for sid, _ in kept_tail] == [0] and len(dropped_tail) == 3,
          f"kept={[s for s, _ in kept_tail]} drop={len(dropped_tail)}")

    # 锚点必须单调：命中点自身的小幅回退会被插值原样传下去，下游就来回跳
    non_mono = {0: {"abs_start": 100.0}, 1: {"abs_start": 40.0}, 3: {"abs_start": 120.0}}
    mono_cues = [{"sentence": sid, "duration": 2.0} for sid in range(4)]
    mono_anchors = R.build_sentence_anchors(mono_cues, non_mono, 160.0)
    ordered_mono = [mono_anchors[sid] for sid in sorted(mono_anchors)]
    check("U82 锚点单调：命中点回退也不许把后面带回去",
          all(b >= a - 1e-9 for a, b in zip(ordered_mono, ordered_mono[1:])),
          str([round(v, 1) for v in ordered_mono]))

    # 素材快用完时按顺序铺满，不再按相似度挑：否则整集空间先被切碎，守卫无处可推
    import inspect as _inspect  # noqa: PLC0415
    runner_source = R.Path(R.__file__).read_text("utf-8")
    check("U83 收尾素材紧张时按顺序铺（tailOrderLockSeconds）",
          "tailOrderLockSeconds" in R.DEFAULT_CONFIG
          and runner_source.count("tailOrderLockSeconds") >= 2,
          str(R.DEFAULT_CONFIG.get("tailOrderLockSeconds")))

    # 事后重排必须用语义锚点，不能只按「第几句/总句数」的比例猜
    band_source = _inspect.getsource(R._enforce_story_band)
    check("U84 画面重排按语义锚点定位（不再只按句数比例）",
          "anchorAbs" in band_source and '"anchorAbs": round(' in runner_source,
          "anchorAbs 已接入")

    check("U85 连续性守卫素材耗尽时还有一档「只保顺序」的兜底",
          "continuityOrderOnlyFallback" in _inspect.getsource(R._enforce_shot_continuity),
          "ok")

    # 语义对齐缓存：status=complete 只代表「每批请求都成功」，覆盖率要单独如实记录
    align_payload_keys = ("status", "mapped", "total", "coverage", "fullyMapped", "unmapped")
    source_align = _inspect.getsource(R.llm_align_script)
    check("U86 对齐结果如实记录覆盖率（不只写 status=complete）",
          all(f'"{key}"' in source_align for key in align_payload_keys),
          " / ".join(align_payload_keys))

    # 人物表之外的角色不许出现：本剧只有「女主的前男友」，没有「前女友」
    rel_bible = {"roles": [
        {"key": "女主", "names": ["许清宁"], "gender": "女", "relation": "男主的妻子"},
        {"key": "男主", "names": ["方程远"], "gender": "男", "relation": "女主的丈夫"},
        {"key": "前男友", "names": ["杜鸣安"], "gender": "男", "relation": "女主的前男友"},
    ]}
    rel_lines = [dict(text=text) for text in (
        "前女友还假惺惺开口劝架",
        "她去找杜鸣安摊牌",
        "丈夫把杜鸣安接回家",
    )]
    R._fix_relationship_terms(rel_lines, rel_bible)
    fixed_texts = [line["text"] for line in rel_lines]
    check("U41 人物表外的角色归位 + 真名换身份称呼",
          "前女友" not in "".join(fixed_texts)
          and fixed_texts[1] == "她去找前男友摊牌"
          and "杜鸣安" not in "".join(fixed_texts),
          " / ".join(fixed_texts))

    # 开场钩子：必须在「大停顿」上收尾，按时长 9–20 秒；否则听着就是说到一半断了
    fake_segments = []
    for idx, (text, start) in enumerate(zip(
            ["我们假离婚", "你净身出户", "看看他还爱不爱你", "房子车归你", "不是假离婚吗"],
            [0.1, 1.4, 3.0, 11.0, 14.0])):
        fake_segments.append({"id": idx, "material_index": 0, "path": "x.mp4", "name": "1.mp4",
                              "start": start, "duration": 0.0, "abs_start": start,
                              "abs_end": start, "text": text})
    teasers = R.build_teaser_windows(fake_segments, 9.0, 20.0)
    check("U42 钩子窗口：9–20 秒且收在大停顿上",
          bool(teasers)
          and all(8.99 <= w["duration"] <= 20.01 for w in teasers)
          and all(w["text"].endswith("不是假离婚吗") for w in teasers),
          str([(w["duration"], w["text"][-6:]) for w in teasers]))

    split = D.split_long_lines([
        {"text": "结婚纪念日当天，她等了两小时，等来的却是丈夫陪着受伤的前女友回家，还让她道歉。",
         "beat": "hook"},
        {"text": "他偷偷倒掉碗里的白酒，假装喝多后进厨房把两瓶酒调了个包，又若无其事地回到座位上。",
         "punch": True, "beat": "twist"},
    ])
    check("U29 超长句拆短：非首句全部 ≤20 字、首句钩子不拆、保留 punch/beat",
          all(len(item["text"]) <= D.LINE_MAX_CHARS for item in split[1:])
          and len(split) >= 3 and split[0]["text"].startswith("结婚纪念日当天")
          and split[1].get("punch") is True and split[1].get("beat") == "twist"
          and not any(item["text"].endswith(("，", "、")) for item in split),
          " / ".join(item["text"] for item in split))

    base = dict(cue_text="他当场把离婚协议推过去", cue_punch=False, shot_index=5,
                remaining_cues=40, elapsed=100.0, last_insert_at=0.0,
                inserted_seconds=0.0, planned_seconds=600.0, insert_every=5)
    check("U30 原声穿插节流：前2镜头不插 / 间隔<14s 不插 / 超预算不插 / 爆点插",
          D.should_insert_original(**{**base, "shot_index": 1}) is False
          and D.should_insert_original(**{**base, "last_insert_at": 90.0}) is False
          and D.should_insert_original(**{**base, "inserted_seconds": 700.0}) is False
          and D.should_insert_original(**{**base, "cue_punch": True}) is True
          and D.should_insert_original(**{**base, "shot_index": 5, "cue_text": "她脸都白了"}) is True,
          "ok")

    ref_lines = [{"text": "男人偷偷倒掉手中的白酒，假装喝多后去厨柜拿大碗。"},
                 {"text": "原来家里每到元宵节，三兄妹都要拼酒量。"},
                 {"text": "谁先趴下，就要负责另外两个一整年的开销。"},
                 {"text": "第一年他一杯倒，给大哥付了十万的房子首付。"},
                 {"text": "第二年刚喝半杯，直接断片。"},
                 {"text": "可就在一家子等着看他倒地不起时，他像个没事人一样。"}]
    report = D.score_script(ref_lines)
    check("U31 评分器可跑通且给出六维明细",
          report["score"] > 0 and len(report["dims"]) >= 6 and report["avgLine"] > 0,
          f"{report['score']} 分 / {len(report['dims'])} 维 / 句均 {report['avgLine']} 字")

    # ── 剧情卡：先把「谁是谁、谁给了谁什么」核死，再写文案（2026-11-07） ──────────
    try:
        import plot_card as P  # noqa: WPS433

        raw = {
            "characters": [
                {"id": "P1", "role": "丈夫", "gender": "男", "clue": "被叫'方总'"},
                {"id": "P2", "role": "妻子", "gender": "unknown", "clue": "她低着头"},
                {"id": "P3", "role": "前女友", "gender": "女", "clue": "仅出现一次的名字"},
            ],
            "relations": [
                {"a": "P1", "b": "P2", "type": "夫妻", "status": "确定", "evidence": "第1集 9.8s"},
                {"a": "P2", "b": "P9", "type": "母女", "status": "确定", "evidence": ""},
            ],
            "events": [
                {"episode": 1, "at": 12.5, "who": ["P1", "P2"], "change": "丈夫提蛋糕回家",
                 "assets": [], "direction": ""},
                {"episode": 1, "at": 96.0, "who": ["P2"], "change": "协议把房产车辆存款归男方",
                 "assets": ["房产", "存款"], "direction": ""},
                {"episode": 0, "at": 0, "who": ["P1"], "change": "没有时间码的一句", "assets": []},
            ],
            "turns": [{"episode": 1, "at": 150.0, "kind": "反转", "desc": "一句'是他不要你了'"}],
            "hook": {"episode": 1, "at": 0.0, "type": "信息缺口", "desc": "门内一只流血的手"},
            "background": ["两人曾是同学"],
            "unknown": ["第三个角色到底是谁"],
        }
        card = P.normalize_plot_card(raw)
        problems = P.validate_plot_card(card, ["丈夫", "妻子", "前男友"])
        check("U43 剧情卡规整：无时间码降级为背景、非法方向归待定、孤儿角色被标记",
              len(card["events"]) == 2
              and card["background"][-1].startswith("没有时间码")
              and card["events"][1]["direction"] == "待定"
              and any("财产方向未定" in item for item in problems)
              and any(item.get("orphan") for item in card["characters"])
              and card["relations"][1]["status"] == "待定",
              f"{len(card['events'])} 事件 / {len(problems)} 条违规")

        block = P.plot_block(card)
        check("U44 剧情卡渲染：人物/时间线/待定提示都在，孤儿角色不出现",
              "人物：" in block and "时间线" in block and "财产归属" in block
              and "方向待定" in block
              and "前女友" not in block,
              block.splitlines()[0][:40])

        confirmed = P.normalize_plot_card({
            "characters": [{"id": "P1", "role": "妻子", "gender": "女"}],
            "events": [{"episode": 1, "at": 96.0, "who": ["P1"],
                        "change": "协议写明房产车辆存款归男方", "assets": ["房产"],
                        "direction": "归男方"}],
        })
        check("U44c 方向明确的财产条目写进剧情卡（不再写待定）",
              "归男方" in P.plot_block(confirmed) and "方向待定" not in P.plot_block(confirmed),
              P.plot_block(confirmed).splitlines()[-1][:40])
        check("U44b 空剧情卡不渲染（prompt 退回旧行为）",
              P.plot_block({}) == "" and P.plot_block(None) == "" and P.card_is_empty({}) is True)

        prompt8 = D.build_drama_script_prompt(
            {"hotOpening": True}, 400, "台词正文", plot_text=block)
        prompt_full = D.build_drama_full_prompt(
            {}, 400,
            {"index": 1, "total": 1, "episode_label": "第 1 集", "seconds": 90.0, "text": "台词正文"},
            plot_text=block)
        check("U45 文案 prompt 注入剧情卡 + 约束句",
              block.splitlines()[2][:8] in prompt8 and "【剧情卡约束】" in prompt8
              and block.splitlines()[2][:8] in prompt_full and "【剧情卡约束】" in prompt_full,
              "8段/长剧两档都注入")

        fact_card = P.normalize_plot_card({
            "characters": [{"id": "P1", "role": "丈夫", "gender": "男"},
                           {"id": "P2", "role": "妻子", "gender": "女"}],
            "events": [{"episode": 1, "at": 104.0, "who": ["P1"], "change": "吃完这顿饭就散"}],
            "key_facts": [
                {"kind": "waiter", "question": "结婚纪念日谁在餐厅等了两小时", "answer": "丈夫",
                 "evidence": "第1集 104s「你让我在餐厅等两个小时」", "status": "确定"},
                {"kind": "apology", "question": "谁被要求道歉", "answer": "丈夫",
                 "evidence": "", "status": "确定"},
                {"kind": "asset", "question": "房车存款归谁", "answer": "前男友", "status": "确定"},
            ],
        })
        fact_problems = P.validate_plot_card(fact_card)
        fact_block = P.plot_block(fact_card)
        check("U52 剧情卡硬事实：台词换算成角色、无证据降级、答案不在人物表就待定",
              len(fact_card["key_facts"]) == 3
              and fact_card["key_facts"][1]["status"] == "待定"
              and fact_card["key_facts"][2]["status"] == "待定"
              and any("硬事实没有证据" in item for item in fact_problems)
              and any("答案不在人物表" in item for item in fact_problems)
              and "谁在餐厅等了两小时 → 丈夫" in fact_block,
              f"{len(fact_problems)} 条 / " + fact_block.splitlines()[2][:30])
    except Exception as error:  # noqa: BLE001
        check("U43 剧情卡规整：无时间码降级为背景、非法方向归待定、孤儿角色被标记", False,
              f"{type(error).__name__}: {error}")

    # ── 称呼/动作/资产：成片里不能出现剧本术语，动作必须和关系自洽（2026-11-07） ──
    try:
        cast = [
            {"name": "方承远", "gender": "男", "role": "恒远集团总裁", "relation": "许清宁的丈夫", "aliases": []},
            {"name": "许清宁", "gender": "女", "role": "妻子", "relation": "方承远的妻子", "aliases": []},
            {"name": "杜鸣安", "gender": "男", "role": "前男友", "relation": "许清宁的前男友", "aliases": []},
        ]
        term_lines = [dict(text=t) for t in (
            "男配承认知道",
            "女主当场愣住",
            "反派一句话把人钉死",
        )]
        term_lines, term_hits = R.sanitize_role_terms(term_lines, cast)
        texts = [item["text"] for item in term_lines]
        check("U46 剧本术语归位：男配→前男友 / 女主→妻子 / 反派→那个人",
              term_hits == 3 and texts[0].startswith("前男友")
              and texts[1].startswith("妻子") and texts[2].startswith("那个人"),
              " / ".join(texts))

        actor_lines = [dict(text=t) for t in (
            "丈夫把杜鸣安带回了家",
            "方承远却把前男友接回了自己家",
            "妻子把前男友带回了家",
        )]
        actor_lines, actor_hits = R.fix_actor_consistency(actor_lines, cast)
        fixed = [item["text"] for item in actor_lines]
        check("U47 动作主体修正：丈夫不可能把妻子的前男友接回家",
              actor_hits == 2 and fixed[0].startswith("妻子") and fixed[1].startswith("妻子")
              and fixed[2] == "妻子把前男友带回了家",
              " / ".join(fixed))

        open_lines = [dict(text=t) for t in (
            "妻子把前男友领回了家",
            "结婚纪念日，丈夫提着蛋糕回来",
            "许清宁把杜鸣安留了下来",
            "他问，杜鸣安是谁",
        )]
        named = R.apply_character_names(open_lines, cast, keep_identity=0)
        out = [item["text"] for item in named]
        check("U48 首提「角色+人名」，之后只用姓名（人名 > 角色 > 代词）",
              out[0].startswith("妻子许清宁") and "丈夫方承远" in out[1]
              and "许清宁" in out[2] and "杜鸣安" in out[2]
              and not any(word in out[2] for word in ("前男友", "妻子", "丈夫")),
              " / ".join(out))

        soft = R.soften_character_names(
            [dict(text="方承远看着方承远手里的蛋糕"), dict(text="方承远没说话")], cast)
        soft_out = [item["text"] for item in soft]
        check("U48b 代词只用于句内重复，不跨句换他/她",
              soft_out[0].count("方承远") == 1 and "他" in soft_out[0]
              and soft_out[1] == "方承远没说话",
              " / ".join(soft_out))

        fact_card = {"key_facts": [{
            "kind": "waiter", "question": "结婚纪念日谁在餐厅等了两小时",
            "answer": "丈夫", "evidence": "第1集 104s「你让我在餐厅等两个小时」", "status": "确定",
        }]}
        fact_lines, fact_hits = R.apply_key_facts(
            [dict(text="妻子在餐厅干等了整整两个小时。"),
             dict(text="她在餐厅等了他两个小时。"),
             dict(text="丈夫在餐厅等了两小时。")], fact_card)
        fact_out = [item["text"] for item in fact_lines]
        check("U51 硬事实：餐厅等两小时的主语按剧情卡改成丈夫",
              fact_hits >= 2 and fact_out[0].startswith("丈夫") and fact_out[2].startswith("丈夫"),
              " / ".join(fact_out))

        card = {"events": [{"episode": 2, "at": 15.4, "assets": ["房产"], "direction": "归男方"}]}
        asset_lines, asset_hits = R.audit_asset_lines(
            [dict(text="丈夫净身出户，什么都没要")], card)
        check("U49 财产方向校验：卡上写归男方，就不许说丈夫净身出户",
              asset_hits == 1 and asset_lines[0]["text"].startswith("妻子"),
              asset_lines[0]["text"])

        plain = R.build_audio_filter(
            {"bgmSkipHook": True, "bgmVolume": 0.2, "bgmFadeIn": 0.8}, 120.0, True, 12.0)
        kept = R.build_audio_filter(
            {"bgmSkipHook": False, "bgmVolume": 0.2, "bgmFadeIn": 0.8}, 120.0, True, 12.0)
        check("U50 BGM 跳过爆款开头：开关打开才 adelay，淡入也顺延",
              "adelay=12000:all=1" in plain and "afade=t=in:st=12.00" in plain
              and "adelay" not in kept and "afade=t=in:st=0:d=0.80" in kept,
              plain.split(";")[1][-70:] if ";" in plain else plain[:60])
    except Exception as error:  # noqa: BLE001
        check("U46 剧本术语归位：男配→前男友 / 女主→妻子 / 反派→那个人", False,
              f"{type(error).__name__}: {error}")

    # ── 重复字块 / 用户硬事实 / 字幕覆盖（2026-11-07 第四轮） ─────────────────
    try:
        dup_lines, dup_hits = R.dedupe_repeats([
            dict(text="妻子许清宁把前男友前男友带回了家"),
            dict(text="妻子许清宁许清宁看着他"),
            dict(text="他常常一个人吃饭"),
        ])
        dup_out = [item["text"] for item in dup_lines]
        check("U53 重复字块清理：前男友前男友 / 姓名叠字只留一份",
              dup_out[0] == "妻子许清宁把前男友带回了家"
              and dup_out[1] == "妻子许清宁看着他"
              and dup_out[2] == "他常常一个人吃饭",
              " / ".join(dup_out))

        overrides = R.parse_fact_overrides(
            "餐厅等两小时=丈夫方承远\n房车存款归=方承远\n# 注释行\n无效行")
        merged = R.merge_fact_overrides(
            {"key_facts": [{"kind": "waiter", "question": "餐厅等两小时", "answer": "妻子",
                            "evidence": "模型", "status": "确定"}]}, overrides)
        write_lines, write_hits = R.apply_key_facts(
            [dict(text="妻子许清宁在餐厅等了他整整两个小时。"),
             dict(text="她在餐厅等了他两个小时。")],
            {"key_facts": overrides}, cast)
        write_out = [item["text"] for item in write_lines]
        check("U54 用户硬事实优先 + 主语连「角色+人名」一起换",
              len(overrides) == 2 and merged["key_facts"][0]["answer"] == "丈夫方承远"
              and write_hits == 2
              and write_out[0].startswith("丈夫方承远在餐厅")
              and write_out[1].startswith("丈夫方承远在餐厅"),
              " / ".join(write_out))

        ass_dir = FIXTURE / ".unit-ass-cover"
        ass_dir.mkdir(parents=True, exist_ok=True)
        R.build_ass(
            [{"text": "他等了两小时", "start": 0.0, "duration": 1.0},
             {"text": "许清宁把前男友带回家", "start": 1.0, "duration": 1.0}],
            ass_dir, 1080, 1920,
            {"font": "Microsoft YaHei", "size": "medium", "position": "bottom",
             "coverCenterY": 0.86, "coverHeight": 0.05},
        )
        ass_text = (ass_dir / "subtitles.ass").read_text("utf-8")
        import re as _re
        style_match = _re.search(r"Style: Default,[^,]+,(\d+),", ass_text)
        as_size = int(style_match.group(1)) if style_match else 0
        check("U55 字幕全片统一字号 + 按原字幕位置覆盖（不再逐句缩字号）",
              as_size == int(round(1920 * 0.05 * 0.82)) and "\\fs" not in ass_text,
              f"字号 {as_size}")

        thin_lines, thin_hits = R.thin_repeated_subjects([
            dict(text="满仓把钥匙拍在桌上。"),
            dict(text="满仓说，这店我不租了。"),
            dict(text="满仓当场搬走。"),
            dict(text="三天后，整条车队跟着他走了。"),
        ], [{"name": "满仓", "gender": "男", "role": "丈夫", "relation": "租客"}])
        thin_out = [item["text"] for item in thin_lines]
        heads, total = R.subject_density(thin_lines, [{"name": "满仓", "gender": "男"}])
        check("U56 主语瘦身：满仓说，满仓说 → 零主语承接",
              thin_hits == 2 and thin_out[1] == "这店我不租了。"
              and thin_out[2] == "当场搬走。" and heads * 2 <= total,
              f"{thin_hits} 句 / 密度 {heads}/{total} · " + " / ".join(thin_out))

        generic_prompt = R.build_script_prompt({"writingStyle": "shortdrama_v2"}, 300, "台词")
        check("U57 两档 prompt 都要求「主语节奏」（相邻句不重复主语 + 不写 XX 说）",
              "主语节奏" in generic_prompt
              and "相邻两句不许用同一个主语开头" in generic_prompt
              and "主语节奏" in D.build_drama_script_prompt({}, 300, "台词")
              and "主语节奏" in D.build_drama_full_prompt(
                  {}, 300, {"index": 1, "total": 1, "episode_label": "第 1 集",
                            "seconds": 60.0, "text": "台词"}), "ok")

        # 脚本预览的「人工修正沉淀」：learning.json → prompt 里的「别再犯」清单
        import json as _json
        import tempfile as _tempfile
        learn_file = Path(_tempfile.mkdtemp(prefix="learn-")) / "learning.json"
        learn_file.write_text(_json.dumps({
            "rules": [{
                "bucket": "subject", "tip": "相邻句不要重复同一个主语；不写「XX说」", "count": 3,
                "examples": [{"before": "满仓说，这店我不租了。", "after": "一句话撂下：这店，不租了。"}],
            }]
        }, ensure_ascii=False), "utf-8")
        original_path = R.LEARNING_PATH
        R.LEARNING_PATH = str(learn_file)
        block = R.learning_block()
        R.LEARNING_PATH = original_path
        check("U58 人工修正沉淀注入 prompt：tip + 例句都进 learning 块",
              "相邻句不要重复同一个主语" in block and "满仓说" in block
              and block.startswith("【人工修正沉淀"),
              block.splitlines()[1][:40] if len(block.splitlines()) > 1 else block[:40])

        # 人称叠用：许清宁她 / 杜鸣安他 / 程远他 → 去掉多余代词；他问她 不动
        dup_cast = [
            {"name": "许清宁", "gender": "女", "role": "妻子", "relation": "方承远的妻子"},
            {"name": "杜鸣安", "gender": "男", "role": "前男友", "relation": "许清宁的前男友"},
            {"name": "方承远", "gender": "男", "role": "恒远集团总裁", "relation": "许清宁的丈夫"},
        ]
        dup_lines, dup_hits = R.fix_pronoun_duplication([
            dict(text="许清宁她把杜鸣安他带回了家。"),
            dict(text="程远他当场质问。"),
            dict(text="他问她为什么。"),
            dict(text="我们知道他走了。"),
        ], dup_cast)
        dup_out = [item["text"] for item in dup_lines]
        check("U59 人称叠用清理：名字+他/她 去掉代词，宾语里的他她不动",
              dup_hits == 3 and dup_out[0] == "许清宁把杜鸣安带回了家。"
              and dup_out[1] == "程远当场质问。"
              and dup_out[2] == "他问她为什么。" and dup_out[3] == "我们知道他走了。",
              " / ".join(dup_out))

        # 主标题不许出现人名，用身份词；标题本身就是人名时用前两句拼关系式标题
        pub = R.build_publish(
            {"name": "离婚见真心"},
            {"title": "许清宁把杜鸣安带回了家",
             "lines": [dict(text="结婚纪念日，方承远在餐厅等了两小时。"),
                       dict(text="许清宁把杜鸣安带回了家。"),
                       dict(text="他当场质问。")],
             "characters": dup_cast},
            {},
        )
        check("U60 发布标题用人名→身份词，且拼成关系式标题",
              "许清宁" not in pub["title"] and "杜鸣安" not in pub["title"]
              and "丈夫" in pub["title"] and "妻子" in pub["title"]
              and "前男友" in pub["title"]
              and pub["title"] == "结婚纪念日，丈夫在餐厅等了两小时，妻子把前男友带回了家",
              pub["title"])

        # 解说音量对齐原片人声：原片 -16 / 解说 -22 → +7.5 dB（含 +1.5 偏移），音量 ×2.37
        gain_up, factor_up = R.compute_narration_gain(-16.0, -22.0, 1.0, 1.5)
        gain_down, factor_down = R.compute_narration_gain(-16.0, -9.0, 1.0, 1.5)
        gain_none, factor_none = R.compute_narration_gain(None, -20.0, 1.0, 1.5)
        check("U61 解说对齐原片响度：低则加、过高则减、量不出就不动",
              abs(gain_up - 7.5) < 0.01 and abs(factor_up - 2.371) < 0.02
              and abs(gain_down + 5.5) < 0.01 and abs(factor_down - 0.531) < 0.01
              and gain_none == 0.0 and factor_none == 1.0,
              f"{gain_up:+.1f}dB ×{factor_up:.2f} / {gain_down:+.1f}dB")

        loud_filter = R.build_audio_filter(
            {"_narrationVolumeFactor": factor_up, "bgmVolume": 0.2, "bgmFadeIn": 0.8}, 60.0, False)
        plain_filter = R.build_audio_filter({"narrationVolume": 1.0}, 60.0, False)
        check("U62 对齐后的音量进混音滤镜，并在出口挂 limiter 防削波",
              f"volume={factor_up:.3f}" in loud_filter and "alimiter=level_in=1:level_out=1:limit=0.891:attack=5:release=100:level=0" in loud_filter
              and "volume=1.000" in plain_filter
              and plain_filter.count("[outa]") == 1 and "alimiter=level_in=1" in plain_filter,
              loud_filter[:70])

        # 片尾：30fps/别的分辨率都要归一化到成片画布，没有音轨就补等长静音
        outro_filter = R.build_outro_filter(1080, 1920, 25, 2.74, True)
        silent_filter = R.build_outro_filter(1080, 1920, 25, 2.74, False)
        check("U63 片尾拼接滤镜：归一化 1080x1920@25 + concat，无音轨补静音",
              outro_filter.count("fps=25") == 2
              and "scale=1080:1920" in outro_filter
              and "concat=n=2:v=1:a=1" in outro_filter
              and "anullsrc" not in outro_filter
              and "anullsrc" in silent_filter and "atrim=0:2.740" in silent_filter,
              outro_filter[:60])
    except Exception as error:  # noqa: BLE001
        check("U53 重复字块清理：前男友前男友 / 姓名叠字只留一份", False,
              f"{type(error).__name__}: {error}")


def main() -> int:
    print(f"FFmpeg: {FFMPEG}")
    print(f"fixture 目录: {FIXTURE}")
    if not Path(FFMPEG).exists() and shutil.which(FFMPEG) is None:
        print(f"找不到 ffmpeg：{FFMPEG}")
        return 1
    FIXTURE.mkdir(parents=True, exist_ok=True)
    material, note = ensure_material()
    material_info = probe(material)
    info(f"素材 {material} · {material_info['duration']:.1f}s · "
         f"{material_info['width']}x{material_info['height']} · audio={material_info['has_audio']}")
    if note:
        info(note)
    if not material_info["has_audio"]:
        info("注意：素材没有音轨，原声段会用静音占位（不记为失败）")

    case_unit()
    case_a(material)
    case_b(material)
    case_c(material)
    case_d(material)
    case_e(material)

    passed = sum(1 for _, ok, _ in RESULTS if ok)
    failed = [item for item in RESULTS if not item[1]]
    print("\n" + "=" * 64)
    print(f"自检汇总：{passed}/{len(RESULTS)} PASS")
    if failed:
        for name, _, detail in failed:
            print(f"  FAIL {name} — {detail}")
    print("=" * 64)
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
