"""把审核流改成「挂在项目上」：不输入视频/字幕，读项目素材，第6步出多风格文案并可回填开渲。

改动点：
  1. action_start 支持 materials（项目素材路径数组）与 projectId；
  2. node1 逐素材 ASR（带缓存），合并成带「# 视频 N」的台词稿；
  3. node6 批量生成多风格文案：06-copy-<style>.md + 06-copy.json；
  4. 新增 action_apply：把选中那版写成项目 output/script_review.json（{title, lines}）。
"""

from __future__ import annotations

import json
import pathlib
import re

PATH = pathlib.Path(__file__).resolve().parents[1] / 'pipeline/review_flow.py'
text = PATH.read_text(encoding="utf-8")

# ── 1) node1：支持多素材 ────────────────────────────────────────────────────
old_asr = '''def stage_asr(state: dict, out: Path, params: dict) -> tuple[dict, list[str], list[str]]:
    log: list[str] = []
    video = state.get("video") or ""
    target = out / "01-transcript.srt"
    existing = params.get("srt") or state.get("srt") or ""
    mode = (params.get("asrMode") or state.get("asrMode") or "auto").lower()

    if existing and Path(existing).is_file() and mode != "force":
        shutil.copyfile(existing, target)
        origin = "现成字幕"
        log.append(f"使用现成字幕：{existing}")
    else:
        started = time.time()
        log.append(f"抽音频 → 本地 ASR（{ASR_URL}）")
        audio = extract_audio(video, out / "audio.wav")
        text = asr_transcribe(audio, language=state.get("languageCode") or "zh")
        target.write_text(text, encoding="utf-8")
        origin = "本地 ASR"
        log.append(f"转写完成，用时 {time.time() - started:.1f}s（{(out / 'audio.wav').stat().st_size // 1024} KB 音频）")
'''

new_asr = '''def stage_asr(state: dict, out: Path, params: dict) -> tuple[dict, list[str], list[str]]:
    """原片字幕获取：对项目素材逐集转录，合并成一份带「# 视频 N」的台词稿。"""
    log: list[str] = []
    target = out / "01-transcript.srt"
    materials = [str(item) for item in (state.get("materials") or []) if item]
    existing = params.get("srt") or state.get("srt") or ""
    mode = (params.get("asrMode") or state.get("asrMode") or "auto").lower()

    if not materials:
        materials = [state.get("video") or ""] if state.get("video") else []

    if existing and Path(existing).is_file() and mode != "force":
        shutil.copyfile(existing, target)
        log.append(f"使用现成字幕：{existing}")
        origin = "现成字幕"
    else:
        cache_dir = out / "asr-cache"
        cache_dir.mkdir(parents=True, exist_ok=True)
        blocks: list[str] = []
        total_started = time.time()
        hit = 0
        for index, material in enumerate(materials, start=1):
            path = Path(material)
            if not path.is_file():
                log.append(f"  第 {index} 集素材不存在，跳过：{path.name}")
                continue
            cached = cache_dir / f"{path.stem}.srt"
            if cached.is_file() and cached.stat().st_size > 0 and state.get("reuseAsr", True):
                body = cached.read_text(encoding="utf-8-sig")
                hit += 1
                log.append(f"  第 {index} 集复用缓存：{path.name}")
            else:
                started = time.time()
                audio = extract_audio(str(path), cache_dir / f"{path.stem}.wav")
                body = asr_transcribe(audio, language=state.get("languageCode") or "zh")
                cached.write_text(body, encoding="utf-8")
                audio.unlink(missing_ok=True)
                log.append(f"  第 {index} 集转写完成 {time.time() - started:.1f}s：{path.name}")
            blocks.append(f"# 视频 {index}: {path.name}\\n\\n{body.strip()}")
        if not blocks:
            raise RuntimeError("没有可用素材，无法转录")
        target.write_text("\\n\\n".join(blocks), encoding="utf-8")
        origin = f"本地 ASR（{len(blocks)} 集，缓存命中 {hit}）"
        log.append(f"合并台词稿完成，总用时 {time.time() - started if False else time.time() - total_started:.1f}s")
'''
if old_asr not in text:
    raise SystemExit("找不到 stage_asr 原文")
text = text.replace(old_asr, new_asr, 1)

# ── 2) node6：多风格批量 ────────────────────────────────────────────────────
old_copy = '''    started = time.time()
    copy = llm_chat(prompt, system="你是成熟的短剧解说文案作者。", temperature=0.9, timeout=300).strip()
    log.append(f"文案生成完成，用时 {time.time() - started:.1f}s")
    target = out / "06-copy.md"
    target.write_text(copy, encoding="utf-8")
    sentences = [s for s in re.split(r"[。！？!?\\n]+", copy) if s.strip()]
    summary = {
        "字数": len(re.sub(r"\\s+", "", copy)),
        "句数": len(sentences),
        "口吻": style or "插件默认",
        "结构": technique or "插件默认",
        "开头": (sentences[0][:60] + "。") if sentences else "",
        "结尾": (sentences[-1][-40:] + "。") if sentences else "",
    }
    return summary, [str(target)], log
'''

new_copy = '''    styles = params.get("styles") or state.get("styles") or []
    if not styles:
        styles = [style] if style else [""]

    variants = []
    artifacts: list[str] = []
    started = time.time()
    for index, item in enumerate(styles, start=1):
        label = str(item).strip()
        variant_prompt = prompt
        if label:
            variant_prompt = prompt + f"\\n\\n口吻要求（本版）：{label}"
        body = llm_chat(variant_prompt, system="你是成熟的短剧解说文案作者。", temperature=0.95, timeout=300).strip()
        sentences = [s for s in re.split(r"[。！？!?\\n]+", body) if s.strip()]
        key = re.sub(r"[^0-9A-Za-z\\u4e00-\\u9fa5]+", "_", label)[:24] or f"v{index}"
        variant_file = out / f"06-copy-{key}.md"
        variant_file.write_text(body, encoding="utf-8")
        artifacts.append(str(variant_file))
        variants.append({
            "key": key,
            "style": label or "插件默认",
            "chars": len(re.sub(r"\\s+", "", body)),
            "sentences": len(sentences),
            "opening": (sentences[0][:60] + "。") if sentences else "",
            "ending": (sentences[-1][-40:] + "。") if sentences else "",
            "file": str(variant_file),
            "text": body,
        })
        log.append(f"  第 {index}/{len(styles)} 版（{label or '默认'}）：{variants[-1]['chars']} 字")
    log.append(f"多风格文案完成，用时 {time.time() - started:.1f}s")

    manifest = out / "06-copy.json"
    manifest.write_text(json.dumps(variants, ensure_ascii=False, indent=2), encoding="utf-8")
    artifacts.append(str(manifest))
    first = variants[0] if variants else None
    summary = {
        "版本数": len(variants),
        "风格": "、".join(v["style"] for v in variants),
        "字数": "、".join(str(v["chars"]) for v in variants),
        "首版开头": first["opening"] if first else "",
        "提示": "选中一版后点「用这份开渲」，会写回项目 script_review.json 并交给插件渲染链",
    }
    return summary, artifacts, log
'''
if old_copy not in text:
    raise SystemExit("找不到 stage_copy 原文")
text = text.replace(old_copy, new_copy, 1)

# ── 3) action_start 支持 projectId/materials ────────────────────────────────
old_start = '''    run_id = spec.get("runId") or f"r{datetime.now().strftime('%m%d%H%M%S')}"
    video = str(spec.get("video") or "")
    if not Path(video).is_file():
        raise FileNotFoundError(f"源视频不存在: {video}")
    state = {
        "runId": run_id,
        "createdAt": datetime.now().isoformat(timespec="seconds"),
        "video": video,'''
new_start = '''    run_id = spec.get("runId") or f"r{datetime.now().strftime('%m%d%H%M%S')}"
    materials = [str(item) for item in (spec.get("materials") or []) if item]
    video = str(spec.get("video") or "")
    if not video and materials:
        video = materials[0]
    if not video or not Path(video).is_file():
        raise FileNotFoundError(f"源视频不存在: {video or '（未提供）'}")
    state = {
        "runId": run_id,
        "createdAt": datetime.now().isoformat(timespec="seconds"),
        "projectId": spec.get("projectId") or "",
        "materials": materials,
        "styles": spec.get("styles") or ([spec["style"]] if spec.get("style") else []),
        "video": video,'''
if old_start not in text:
    raise SystemExit("找不到 action_start 原文")
text = text.replace(old_start, new_start, 1)

# ── 4) 新增 action_apply ────────────────────────────────────────────────────
anchor = "def action_state(spec: dict) -> dict:"
apply_fn = '''def action_apply(spec: dict) -> dict:
    """把某风格版本落成项目可渲的 script_review.json（{title, lines}）。"""
    run_id = spec.get("runId") or ""
    state = load_state(run_id)
    out = run_dir(run_id)
    manifest = out / "06-copy.json"
    if not manifest.is_file():
        raise RuntimeError("先跑第 6 步「生成解说文案」")
    variants = json.loads(manifest.read_text(encoding="utf-8"))
    if not variants:
        raise RuntimeError("没有可用的文案版本")
    want = str(spec.get("style") or "").strip()
    chosen = next((item for item in variants if item.get("style") == want), variants[0])
    body = chosen.get("text") or ""
    sentences = [s.strip() for s in re.split(r"[。！？!?\\n]+", body) if s.strip()]
    lines = [s + "。" for s in sentences]
    title = (sentences[0][:28] + "…") if sentences else (state.get("name") or "")

    payload = {"title": title, "lines": lines, "style": chosen.get("style"),
               "runId": run_id, "createdAt": datetime.now().isoformat(timespec="seconds")}
    target = out / "script_review.json"
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")

    # 项目目录里也放一份：render-from-review 读的是 <project>/output/script_review.json
    applied_to = ""
    project_dir = str(spec.get("projectDir") or "")
    if project_dir:
        output_dir = Path(project_dir) / "output"
        output_dir.mkdir(parents=True, exist_ok=True)
        (output_dir / "script_review.json").write_text(
            json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8"
        )
        applied_to = str(output_dir / "script_review.json")

    return {"ok": True, "runId": run_id, "style": chosen.get("style"),
            "lines": len(lines), "chars": len(re.sub(r"\\s+", "", body)),
            "scriptReview": applied_to or str(target), "title": title}


''' + anchor
text = text.replace(anchor, apply_fn, 1)

# 注册 action
old_actions = '''ACTIONS = {"start": action_start, "stage": action_stage, "verdict": action_verdict,
           "reset": action_reset, "state": action_state, "list": action_list}'''
new_actions = '''ACTIONS = {"start": action_start, "stage": action_stage, "verdict": action_verdict,
           "reset": action_reset, "state": action_state, "list": action_list,
           "apply": action_apply}'''
if old_actions not in text:
    raise SystemExit("找不到 ACTIONS")
text = text.replace(old_actions, new_actions, 1)

PATH.write_text(text, encoding="utf-8")
print("review_flow.py 已改：多素材 ASR / 多风格文案 / apply 写 script_review.json")
