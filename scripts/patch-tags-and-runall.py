"""A. 清掉 @bXX 标签（不许进 TTS/字幕）  B. 连续运行 run-all"""

from __future__ import annotations

import pathlib
import re

P = pathlib.Path(__file__).resolve().parents[1] / 'pipeline/review_flow.py'
text = P.read_text(encoding="utf-8")

if "def strip_beat_tags(" in text:
    print("已修过 A，跳过 A")
else:
    helper = '''

def strip_beat_tags(text: str) -> str:
    """去掉写稿用的 @bXX 引用标记——它只服务时间线，绝不能进配音和字幕。"""
    return re.sub(r"\\s*@b\\d+", "", str(text or "")).strip()


'''
    anchor = "def _srt_seconds(stamp: str) -> float:"
    if anchor not in text:
        raise SystemExit("找不到 _srt_seconds")
    text = text.replace(anchor, helper + anchor, 1)

    # action_apply：改写正文与标题时清标签
    old = '''    body = chosen.get("text") or ""
    sentences = [s.strip() for s in re.split(r"[。！？!?\\n]+", body) if s.strip()]
    lines = [s + "。" for s in sentences]
    title = (sentences[0][:28] + "…") if sentences else (state.get("name") or "")'''
    new = '''    body = strip_beat_tags(chosen.get("text") or "")
    sentences = [s.strip() for s in re.split(r"[。！？!?\\n]+", body) if s.strip()]
    lines = [strip_beat_tags(s) + "。" for s in sentences if strip_beat_tags(s)]
    title = (sentences[0][:28] + "…") if sentences else (state.get("name") or "")
    title = strip_beat_tags(title) or (state.get("name") or "")'''
    if old not in text:
        raise SystemExit("action_apply 正文段未命中")
    text = text.replace(old, new, 1)
    P.write_text(text, encoding="utf-8")
    print("A 已修：apply 时清掉 @bXX")

# ── B. 连续运行 ────────────────────────────────────────────────────────────
if "def action_run_all(" in text:
    print("已修过 B，跳过 B")
else:
    runner = '''def action_run_all(spec: dict) -> dict:
    """连续运行：按 1→6 顺序把没完成的节点依次跑完，最后自动落成 script_review.json。"""
    run_id = spec.get("runId") or ""
    force = bool(spec.get("force"))
    stop_on_error = bool(spec.get("stopOnError", True))
    done, skipped, failed = [], [], []

    for stage_key in STAGE_KEYS:
        state = load_state(run_id)
        _reap_stale(state)
        state = load_state(run_id)
        record = state.get("stages", {}).get(stage_key) or {}
        if record.get("status") == "done" and not force:
            skipped.append(stage_key)
            continue
        try:
            result = action_stage({"runId": run_id, "stage": stage_key, **spec})
            if result.get("ok"):
                done.append(stage_key)
            else:
                failed.append({"stage": stage_key, "error": result.get("error")})
                if stop_on_error:
                    break
        except Exception as error:  # noqa: BLE001
            failed.append({"stage": stage_key, "error": f"{type(error).__name__}: {error}"})
            if stop_on_error:
                break

    applied = None
    if not failed and "copy" in done and spec.get("autoApply", True):
        try:
            applied = action_apply({"runId": run_id, "style": spec.get("style") or "",
                                    "projectDir": spec.get("projectDir") or ""})
        except Exception as error:  # noqa: BLE001
            failed.append({"stage": "apply", "error": f"{type(error).__name__}: {error}"})

    return {"ok": not failed, "runId": run_id, "done": done, "skipped": skipped,
            "failed": failed, "applied": applied, "state": public_state(load_state(run_id))}


'''
    anchor = "def action_state(spec: dict) -> dict:"
    text = text.replace(anchor, runner + anchor, 1)
    text = text.replace(
        '''           "reset": action_reset, "state": action_state, "list": action_list,
           "apply": action_apply, "plan": action_plan}''',
        '''           "reset": action_reset, "state": action_state, "list": action_list,
           "apply": action_apply, "plan": action_plan, "run-all": action_run_all}''',
        1,
    )
    P.write_text(text, encoding="utf-8")
    print("B 已加：run-all")

print("done")
