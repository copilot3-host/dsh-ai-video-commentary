# -*- coding: utf-8 -*-
"""DUAN-40 单元测试与回归测试：两种片头模式（高光原片开头 / 总结式开头 / 关）与全链路一致性。"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parent.parent
for extra in (APP_ROOT / ".pipeline-deps", APP_ROOT / "pipeline"):
    s = str(extra)
    if extra.is_dir() and s not in sys.path:
        sys.path.insert(0, s)

import opening_modes as om  # noqa: E402
import review_flow as rf  # noqa: E402
import runner as R  # noqa: E402
import scene_first as sf  # noqa: E402

BIN_DIR = APP_ROOT / "bin"
FFMPEG = str(BIN_DIR / "ffmpeg.exe") if (BIN_DIR / "ffmpeg.exe").is_file() else "ffmpeg"
if (BIN_DIR / "ffmpeg.exe").is_file():
    R.FFMPEG = FFMPEG
if (BIN_DIR / "ffprobe.exe").is_file():
    R.FFPROBE = str(BIN_DIR / "ffprobe.exe")


def check(name: str, cond: bool, detail: str = "") -> None:
    if not cond:
        raise AssertionError(f"[FAIL] {name}: {detail}")
    print("[PASS]", name)


def test_policy_and_legacy_compat() -> None:
    # 老项目兼容：缺 openingMode 时按 hotOpening / videoBurstStart 映射
    p_old_on = om.resolve_opening_policy({"hotOpening": True, "narrationMode": "insert"})
    check("老项目 hotOpening=True 兼容为 highlight_flashback",
          p_old_on["requestedMode"] == "highlight_flashback" and p_old_on["effectiveMode"] == "highlight_flashback" and p_old_on["allowOriginalTeaser"])

    p_old_off = om.resolve_opening_policy({"hotOpening": False, "narrationMode": "insert"})
    check("老项目 hotOpening=False 兼容为 off",
          p_old_off["requestedMode"] == "off" and p_old_off["effectiveMode"] == "off" and not p_old_off["allowOriginalTeaser"])

    p_burst_off = om.resolve_opening_policy({"videoBurstStart": False, "narrationMode": "insert"})
    check("老项目 videoBurstStart=False 兼容为 off", p_burst_off["requestedMode"] == "off")

    # 显式 openingMode 优先于旧 hotOpening
    p_explicit = om.resolve_opening_policy({"openingMode": "summary_hook", "hotOpening": True, "narrationMode": "insert"})
    check("显式 openingMode=summary_hook 优先于旧 hotOpening=True",
          p_explicit["requestedMode"] == "summary_hook" and p_explicit["effectiveMode"] == "summary_hook"
          and p_explicit["allowSummaryOpening"] and not p_explicit["allowOriginalTeaser"])

    # 全解说模式冲突处理：高光原片开头被明确提示阻断，不默默改用户选择；总结式开头可用
    p_full_hi = om.resolve_opening_policy({"openingMode": "highlight_flashback", "narrationMode": "full"})
    check("全解说下 highlight_flashback 生效为 off 且带 blockedBy=narrationMode=full",
          p_full_hi["requestedMode"] == "highlight_flashback" and p_full_hi["effectiveMode"] == "off"
          and p_full_hi["blockedBy"] == "narrationMode=full" and not p_full_hi["allowOriginalTeaser"])

    p_full_sum = om.resolve_opening_policy({"openingMode": "summary_hook", "narrationMode": "full"})
    check("全解说下 summary_hook 正常生效（0% 原声纯配音）",
          p_full_sum["effectiveMode"] == "summary_hook" and p_full_sum["allowSummaryOpening"] and not p_full_sum["allowOriginalTeaser"])

    # 固定时长模式优先级
    p_locked = om.resolve_opening_policy({"openingMode": "summary_hook", "timelineMode": "source_locked"})
    check("固定时长 source_locked 下片头按 off 生效并保留用户选择",
          p_locked["requestedMode"] == "summary_hook" and p_locked["effectiveMode"] == "off"
          and p_locked["blockedBy"] == "timelineMode=source_locked")

    # runner.normalize_config 不覆盖显式 openingMode
    cfg_sum = R.normalize_config({"config": {"openingMode": "summary_hook", "writingStyle": "drama_viral"}})
    check("runner.normalize_config 保留 summary_hook 且同步 hotOpening=False",
          cfg_sum["openingMode"] == "summary_hook" and cfg_sum["hotOpening"] is False and cfg_sum["sceneFirstMode"] is True)
    cfg_off = R.normalize_config({"config": {"openingMode": "off", "writingStyle": "drama_viral"}})
    check("runner.normalize_config 保留 off 且同步 hotOpening=False",
          cfg_off["openingMode"] == "off" and cfg_off["hotOpening"] is False)
    cfg_legacy_off = R.normalize_config({"config": {"hotOpening": False, "writingStyle": "drama_viral"}})
    check("runner.normalize_config 兼容老项目 hotOpening=False -> off",
          cfg_legacy_off["openingMode"] == "off" and cfg_legacy_off["hotOpening"] is False)


def test_prompt_coordination_and_cache_hash() -> None:
    # 写作手法「高光倒叙闭环」与两种片头协同，避免二次起头
    pol_hi = om.resolve_opening_policy({"openingMode": "highlight_flashback", "narrationMode": "insert"})
    fake_sel = {
        "winner": {"episode": 2, "start": 7.4, "end": 14.3, "duration": 6.9, "sourceText": "我是你最心爱的小粉。好好一辆华夏车，你学什么夹子音啊。", "visualEvidence": ["仪表盘亮起"]},
        "flashbackFocus": "交代破电驴为什么会开口说话",
    }
    blk_hi = om.build_opening_prompt_block(pol_hi, opening_selection=fake_sel, writing_style_id="highlight_flashback", copy_style="简洁直接")
    check("高光原片开头 + 高光倒叙闭环写作手法带防两次开头提示",
          "严禁在正文再写第二遍倒叙开场" in blk_hi and "第 2 集" in blk_hi and "严禁逐字复述" in blk_hi)

    pol_sum = om.resolve_opening_policy({"openingMode": "summary_hook", "narrationMode": "insert"})
    blk_sum = om.build_opening_prompt_block(pol_sum, writing_style_id="highlight_flashback", copy_style="幽默诙谐")
    check("总结式开头指令明确要求 2–3 句爽文开场、不编造且保留正文口吻",
          "总结式开头" in blk_sum and "严禁写两次开头" in blk_sum and "幽默诙谐" in blk_sum)

    # 第 6 步缓存哈希随 openingMode 变化
    base_state = {"writingStyle": "drama_viral", "copyStyle": "简洁直接", "narrationMode": "insert"}
    h_off = rf._resolve_stage_copy_options(base_state, {"openingMode": "off"})["copyConfigHash"]
    h_hi = rf._resolve_stage_copy_options(base_state, {"openingMode": "highlight_flashback"})["copyConfigHash"]
    h_sum = rf._resolve_stage_copy_options(base_state, {"openingMode": "summary_hook"})["copyConfigHash"]
    h_hi_full = rf._resolve_stage_copy_options(base_state, {"openingMode": "highlight_flashback", "narrationMode": "full"})["copyConfigHash"]
    check("第 6 步 copyConfigHash 在 off / highlight_flashback / summary_hook / 全解说间全部不同",
          len({h_off, h_hi, h_sum, h_hi_full}) == 4, f"{h_off}, {h_hi}, {h_sum}, {h_hi_full}")


def test_cross_episode_highlight_selector_and_degradation() -> None:
    eps = [
        {"episode": 1, "name": "1.mp4", "path": "1.mp4", "duration": 126.0},
        {"episode": 2, "name": "2.mp4", "path": "2.mp4", "duration": 71.0},
        {"episode": 3, "name": "3.mp4", "path": "3.mp4", "duration": 73.0},
        {"episode": 4, "name": "4.mp4", "path": "4.mp4", "duration": 66.0},
    ]
    transcript = [
        {"path": "1.mp4", "name": "1.mp4", "segments": [
            {"start": 41.7, "end": 44.0, "text": "欢迎来到全民公路求生游戏。"},
            {"start": 54.2, "end": 57.5, "text": "第一条每位玩家可选择一辆初始载具。"},
            {"start": 60.3, "end": 63.1, "text": "第二条每天必须完成规定里程未完成者淘汰。"},
            {"start": 90.7, "end": 93.3, "text": "上一世就选了你，百公里耗油25升！"},
            {"start": 93.4, "end": 96.2, "text": "找不到汽油，差点连每天的生存里程都跑不完。"},
            {"start": 110.4, "end": 114.4, "text": "检测到玩家选择现实名下车辆，载具契合度100%，"},
            {"start": 114.5, "end": 116.8, "text": "解锁特殊能力：载具沟通！"},
        ]},
        {"path": "2.mp4", "name": "2.mp4", "segments": [
            {"start": 7.4, "end": 11.7, "text": "啊，我是你最心爱的小粉！"},
            {"start": 11.8, "end": 14.3, "text": "好好一辆华夏车，你学什么夹子音啊！"},
            {"start": 14.5, "end": 19.2, "text": "主人，左前方那个亮晶晶的箱子要不要呀？"},
        ]},
        {"path": "3.mp4", "name": "3.mp4", "segments": [
            {"start": 52.1, "end": 55.8, "text": "恭喜玩家成为全服首位获得制作台的玩家，"},
            {"start": 55.9, "end": 58.8, "text": "获得特殊称号欧皇，双倍掉落！"},
        ]},
        {"path": "4.mp4", "name": "4.mp4", "segments": [
            {"start": 38.5, "end": 45.5, "text": "全服第一位升级载具的玩家诞生，太好了终于不用风吹日晒了！"},
            {"start": 62.2, "end": 66.0, "text": "前方服务区高级怪物商店！"},
        ]},
    ]
    visual_tl = {
        "shots": [
            {"source": "2.mp4", "localStart": 7.5, "localEnd": 14.5, "picture": "粉色小电驴仪表盘亮起发光，女孩露出震惊嫌弃的吐槽表情特写"},
            {"source": "1.mp4", "localStart": 90.0, "localEnd": 96.5, "picture": "女孩看着高油耗油车皱眉转向自家小电驴"},
        ]
    }
    sel = om.select_highlight_opening(eps, transcript, visual_timeline=visual_tl, config={"fps": 25})
    check("跨集评选扫描全部 4 集且产生多集候选比较",
          sel["signals"]["episodesScanned"] == 4 and len(sel["candidates"]) >= 3
          and len({c["episode"] for c in sel["candidates"]}) >= 3,
          f"eps={sorted({c['episode'] for c in sel['candidates']})}")
    check("未写死首集前几秒：胜出候选包含真实对白/画面证据与理由",
          sel["winner"] is not None and sel["winner"]["reason"] and "第一条" not in sel["winner"]["sourceText"])
    check("末集尾段 62.2s（剧透区）与规则播报被淘汰",
          all(not (c["episode"] == 4 and c["start"] >= 60.0) for c in sel["candidates"])
          and any("末集尾段" in r["reason"] or "规则播报" in r["reason"] for r in sel["rejectedSamples"]))

    # 缺字幕降级测试
    sel_empty = om.select_highlight_opening(eps, [], config={"fps": 25})
    check("缺字幕时如实降级跳过片头原声，不虚构画面",
          sel_empty["degraded"] is True and sel_empty["winner"] is None and not sel_empty["signals"]["hasTranscript"])

    # 黑帧淘汰真实 ffmpeg 测试
    # 总结式开场画面纠偏与防撞镜测试
    sum_eps = [
        {"episode": 1, "name": "1.mp4", "events": [
            (20.7, "台词 刚才那是一场梦"),
            (22.7, "台词 还有三分钟游戏开始"),
            (70.8, "台词 但里面也可能藏着怪物"),
            (92.0, "台词 上一世就选了你百公里耗油25升"),
            (112.7, "台词 载具契合度100%解锁特殊能力载具沟通"),
        ]},
        {"episode": 4, "name": "4.mp4", "events": [
            (45.5, "台词 成为全服第一位升级载具的玩家"),
        ]},
    ]
    snapped = om.validate_summary_opening_lines([
        {"shotEpisode": 1, "shotAt": 3, "text": "上一世选油车耗油25升差点淘汰，重生后她果断改选自家小电驴。"},
        {"shotEpisode": 1, "shotAt": 5, "text": "不仅解锁载具沟通，还成了全服第一位升级载具的玩家。"},
        {"shotEpisode": 1, "shotAt": 5, "text": "这到底是怎么回事？一切要从梦醒后仅剩三分钟说起。"},
    ], sum_eps)
    check("总结式开场自动纠偏错选的怪物插画镜头且不撞镜",
          len(snapped) == 3
          and abs(snapped[0]["shot"]["time"] - 92.0) < 0.1
          and len({(r["shot"]["episode"], r["shot"]["time"]) for r in snapped}) == 3,
          str([r["shot"] for r in snapped]))

    # 黑帧淘汰真实 ffmpeg 测试 (ffmpeg)
    with tempfile.TemporaryDirectory(prefix="duan40-black-") as td:
        root = Path(td)
        black_mp4 = root / "1.mp4"
        bright_mp4 = root / "2.mp4"
        R.run([FFMPEG, "-y", "-hide_banner", "-loglevel", "error",
               "-f", "lavfi", "-i", "color=c=black:s=320x180:d=8:r=25",
               "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(black_mp4)], timeout=60)
        R.run([FFMPEG, "-y", "-hide_banner", "-loglevel", "error",
               "-f", "lavfi", "-i", "testsrc2=s=320x180:d=8:r=25",
               "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(bright_mp4)], timeout=60)
        sel_blk = om.select_highlight_opening(
            [
                {"episode": 1, "name": "1.mp4", "path": str(black_mp4), "duration": 8.0},
                {"episode": 2, "name": "2.mp4", "path": str(bright_mp4), "duration": 8.0},
            ],
            [
                {"path": str(black_mp4), "name": "1.mp4", "segments": [
                    {"start": 0.5, "end": 5.5, "text": "居然解锁了全服第一超级反差秘密，百公里耗油25升不可能！"}
                ]},
                {"path": str(bright_mp4), "name": "2.mp4", "segments": [
                    {"start": 0.5, "end": 5.5, "text": "好好一辆小电驴怎么突然开口说话学夹子音啊！"}
                ]},
            ],
            config={"fps": 25},
            ffmpeg_bin=FFMPEG,
        )
        check("抽帧核验淘汰黑帧候选，胜出亮画面候选",
              sel_blk["signals"]["hasFrameMetrics"] is True
              and sel_blk["winner"] is not None and sel_blk["winner"]["episode"] == 2
              and any("黑帧" in r["reason"] for r in sel_blk["rejectedSamples"]),
              str(sel_blk.get("winner")))


def test_scene_first_binding_cursor_antireplay_and_summary() -> None:
    # 模拟 2 集短剧场景：验证跨集高光（选第 2 集）不推第 1 集游标、正文不复播第 2 集高光、总结式开头无额外原声预告且绑定精准镜头
    orig_detect = sf.detect_scenes

    def fake_detect(_R, _project, _transcript, _out):
        rows = []
        for ep, name, dur in ((1, "1.mp4", 60.0), (2, "2.mp4", 60.0)):
            for idx in range(6):
                rows.append({
                    "id": f"E{ep:02d}-S{idx:03d}",
                    "episode": ep,
                    "name": name,
                    "material": f"/fake/{name}",
                    "start": idx * 10.0,
                    "end": (idx + 1) * 10.0,
                    "duration": 10.0,
                    "sourceText": "",
                    "kind": "narration",
                })
        return rows

    sf.detect_scenes = fake_detect
    try:
        transcript = [
            {"path": "/fake/1.mp4", "name": "1.mp4", "segments": [
                {"start": 2.0, "end": 6.0, "text": "还有三分钟游戏开始，赶紧收拾物资。"},
                {"start": 35.0, "end": 41.0, "text": "上一世选油车太费油，这次选小电驴！"},
            ]},
            {"path": "/fake/2.mp4", "name": "2.mp4", "segments": [
                {"start": 8.0, "end": 12.0, "text": "啊，我是你最心爱的小粉！"},
                {"start": 12.1, "end": 14.5, "text": "好好一辆华夏车，你学什么夹子音啊！"},
                {"start": 42.0, "end": 48.0, "text": "三块电池换食物，这波交易太划算了！"},
            ]},
        ]
        ordered_hi = [
            {"source": "1.mp4", "episode": 1, "at": 1, "time": 2.0, "text": "好好的末日小电驴怎么会撒娇说话？原来三分钟前她刚重生回来。"},
            {"source": "1.mp4", "episode": 1, "at": 2, "time": 35.0, "text": "吸取上辈子油车耗油的教训，她果断选了自家粉色小电驴。"},
            {"source": "2.mp4", "episode": 2, "at": 1, "time": 10.0, "text": "刚上路不久，小电驴的特殊能力果然派上了用场。"},
            {"source": "2.mp4", "episode": 2, "at": 2, "time": 42.0, "text": "她顺手在聊天频道用食物换来大把电池。"},
        ]
        opening_sel = {
            "mode": "highlight_flashback",
            "degraded": False,
            "winner": {
                "id": "H1", "episode": 2, "name": "2.mp4", "material": "/fake/2.mp4",
                "start": 8.0, "end": 14.6, "duration": 6.6,
                "sourceText": "啊，我是你最心爱的小粉！ 好好一辆华夏车，你学什么夹子音啊！",
                "reason": "第2集槽点反差最强",
            },
            "candidates": [],
        }
        with tempfile.TemporaryDirectory(prefix="duan40-bind-") as td:
            out = Path(td)
            proj_hi = {
                "materials": [{"path": "/fake/1.mp4", "name": "1.mp4", "duration": 60.0}, {"path": "/fake/2.mp4", "name": "2.mp4", "duration": 60.0}],
                "config": {"fps": 25, "narrationMode": "insert", "addOriginalDensity": "middle", "openingMode": "highlight_flashback"},
            }
            plan_hi, lines_hi, _ids = sf.bind_external_lines(
                R, proj_hi, transcript, out, [r["text"] for r in ordered_hi], ordered_hi, opening_selection=opening_sel
            )
            scenes_hi = plan_hi["scenes"]
            check("高光原片开头：首位为第 2 集跨集原声高光（isTeaser=True）",
                  scenes_hi[0]["kind"] == "original" and scenes_hi[0]["isTeaser"] is True
                  and scenes_hi[0]["episode"] == 2 and abs(scenes_hi[0]["start"] - 8.0) < 0.05)
            ep1_narrs = [s for s in scenes_hi if s.get("reviewWindow") and s["episode"] == 1]
            check("高光原片开头：不推进第 1 集前情游标（第 1 集首句从开头附近切入）",
                  ep1_narrs and ep1_narrs[0]["start"] < 10.0, f"ep1 start={ep1_narrs[0]['start']}")
            ep2_body = [s for s in scenes_hi if not s.get("isTeaser") and s["material"] == "/fake/2.mp4"]
            overlap_teaser = [
                s for s in ep2_body
                if not (float(s["end"]) <= 8.0 + 0.05 or float(s["start"]) >= 14.6 - 0.05)
            ]
            check("高光原片开头：正文经过第 2 集时跳过已播高光窗口 [8.0, 14.6]（不复播音画）",
                  len(overlap_teaser) == 0, f"overlapping={overlap_teaser}")
            check("高光原片开头：已确认旁白逐字无损保留",
                  [l["text"] for l in lines_hi] == [r["text"] for r in ordered_hi])

            # 总结式开头：0 秒直接配音、无额外原声预告、开场句按 shot 绑定第 2 集画面且不破坏第 1 集顺叙
            ordered_sum = [
                {
                    "source": "1.mp4", "episode": 1, "at": 1, "time": 0.0,
                    "text": "末日公路求生突袭，别人抢油车，她偏偏选了自家小电驴还让车开口说话。",
                    "shot": {"source": "2.mp4", "time": 9.0, "episode": 2, "role": "opening", "cue": "小电驴仪表盘亮起"},
                },
                {
                    "source": "1.mp4", "episode": 1, "at": 1, "time": 0.0,
                    "text": "这辆破电驴怎么能带她逆袭？故事要从游戏开始前三分钟说起。",
                    "shot": {"source": "1.mp4", "time": 3.0, "episode": 1, "role": "opening", "cue": "主角抢收物资"},
                },
                {"source": "1.mp4", "episode": 1, "at": 2, "time": 35.0, "text": "吸取上辈子油车耗油教训，她果断选了自家粉色小电驴。"},
                {"source": "2.mp4", "episode": 2, "at": 2, "time": 42.0, "text": "很快她用多余食物换到了充足电池。"},
            ]
            proj_sum = {
                "materials": proj_hi["materials"],
                "config": {"fps": 25, "narrationMode": "insert", "addOriginalDensity": "middle", "openingMode": "summary_hook"},
            }
            plan_sum, lines_sum, _ = sf.bind_external_lines(
                R, proj_sum, transcript, out, [r["text"] for r in ordered_sum], ordered_sum
            )
            scenes_sum = plan_sum["scenes"]
            check("总结式开头：0 秒直接配音，无额外原声高光（isTeaser=False）",
                  scenes_sum[0]["kind"] == "narration" and not any(s.get("isTeaser") for s in scenes_sum))
            check("总结式开头：首句精准绑定其第 2 集画面锚点，不破坏后文顺叙",
                  scenes_sum[0]["episode"] == 2 and 4.0 <= scenes_sum[0]["start"] <= 10.0
                  and scenes_sum[1]["episode"] == 1 and scenes_sum[2]["episode"] == 1)
            check("总结式开头：保留原有原片穿插密度（中段/片尾原声策略未被改写）",
                  plan_sum["interleavePolicy"]["density"] == "middle" and plan_sum["interleavePolicy"]["targetRatio"] == 0.28)

            # 关闭模式：无原声片头、signature 与前两者不同
            proj_off = {
                "materials": proj_hi["materials"],
                "config": {"fps": 25, "narrationMode": "insert", "addOriginalDensity": "middle", "openingMode": "off"},
            }
            plan_off, _, _ = sf.bind_external_lines(
                R, proj_off, transcript, out, [r["text"] for r in ordered_hi], ordered_hi
            )
            check("关闭模式：无片头原声，且三种模式 interleaveSignature 均不同（改模式即重绑）",
                  not any(s.get("isTeaser") for s in plan_off["scenes"])
                  and len({plan_hi["interleaveSignature"], plan_sum["interleaveSignature"], plan_off["interleaveSignature"]}) == 3)
    finally:
        sf.detect_scenes = orig_detect


def test_round2_identity_flashback_windows_and_audio_snap():
    print("\n== 5. Round 2：角色证据核验、倒叙桥接校验、同集多窗口对比与音频收句核验 ==")
    import tempfile
    import wave
    import math
    import struct

    # 5a) 人物卡优先提取真名 + 识别混合玩家 ID 截半 + 中性回退
    with tempfile.TemporaryDirectory() as td:
        out_dir = Path(td)
        (out_dir / "04-timeline.json").write_text(json.dumps({
            "shots": [
                {"source": "1.mp4", "localStart": 21.0, "picture": "金发年轻女性特写，画面字幕卡写着「林清 女主」。"},
                {"source": "3.mp4", "localStart": 10.0, "picture": "屏幕弹出公告界面。"},
            ]
        }, ensure_ascii=False), encoding="utf-8")
        eps = [
            {"episode": 1, "name": "1.mp4", "events": [(2.0, "台词 终于重来了"), (90.0, "台词 上辈子油车耗油太猛"), (105.0, "台词 我选自家小电驴，解锁载具沟通")]},
            {"episode": 3, "name": "3.mp4", "events": [(12.0, "台词 恭喜玩家暗影PRO成为全服第一")]},
        ]
        ident = rf._extract_protagonist_identity(out_dir, eps)
        check("角色核验：从首集画面人物卡提取真名与女性代词，并识别玩家ID截半",
              ident["canonicalName"] == "林清" and ident["gender"] == "female"
              and ident["pronoun"] == "她" and "暗影" in ident["truncatedPlayerIds"],
              f"ident={ident}")

        # 清洗 03-assets 中误把截半玩家 ID 和“玩家/主人”当角色名/别名的污染
        dirty_chars = [
            {"name": "暗影", "role": "主角", "aliases": ["玩家", "主人"], "identity": "暗影是一名前世求生者"},
            {"name": "小白", "role": "助攻", "aliases": ["电驴"], "identity": "暗影的载具"},
        ]
        cleaned = rf._sanitize_story_characters(dirty_chars, ident)
        check("角色清洗：剔除截半玩家ID与通用词别名，并升级为画面核验真名",
              cleaned[0]["name"] == "林清" and "玩家" not in cleaned[0]["aliases"]
              and "暗影" not in cleaned[1]["identity"] and "林清" in cleaned[1]["identity"],
              f"cleaned={cleaned}")

        # 跨开场与正文校准：修掉截半玩家 ID 与女主误写“他”，保留“其他/他们”与明确男性语境
        sample_rows = [
            {"text": "末日降临，暗影果断抛弃豪车，他只带着小电驴上路。"},
            {"text": "其他玩家都在抢汽油，他们却没想到她另有后手。"},
            {"text": "屏幕里弹出公告：玩家暗影PRO拿下全服首升。"},
            {"text": "路边一名男子拦住去路，他伸手索要汽油却被怼了回去。"},
        ]
        fix_stats = rf._audit_and_fix_protagonist_consistency(sample_rows, ident)
        check("角色与代词校准：修掉截半玩家ID与错用男代词，保留完整玩家ID、其他/他们与男性语境",
              fix_stats["truncatedIdFixes"] == 1 and fix_stats["pronounFixes"] == 1
              and "林清果断抛弃豪车，她只带着" in sample_rows[0]["text"]
              and "其他玩家" in sample_rows[1]["text"] and "他们" in sample_rows[1]["text"]
              and "玩家暗影PRO" in sample_rows[2]["text"]
              and "他伸手索要" in sample_rows[3]["text"],
              f"stats={fix_stats}, rows={[r['text'] for r in sample_rows]}")

        # 无人物卡时：仅凭视觉性别 + 玩家ID 应降级为中性称呼，绝不把截半ID当真名
        (out_dir / "04-timeline.json").write_text(json.dumps({
            "shots": [{"source": "1.mp4", "localStart": 5.0, "picture": "一名年轻女子在车内惊醒。"}]
        }, ensure_ascii=False), encoding="utf-8")
        ident_nocard = rf._extract_protagonist_identity(out_dir, eps)
        check("角色核验：无人物卡时不编造姓名，使用有依据的中性称呼并仍拦截截半玩家ID",
              ident_nocard["canonicalName"] == "" and ident_nocard["neutralCall"] == "女孩"
              and ident_nocard["pronoun"] == "她" and "暗影" in ident_nocard["truncatedPlayerIds"],
              f"ident_nocard={ident_nocard}")

    # 5b) 倒叙桥接校验：淘汰复述高光原声的句子，保留因果前因并绑定真实前因画面
    winner_mock = {
        "episode": 2, "start": 8.0, "end": 15.0,
        "sourceText": "哈喽主人，我是你最心爱的小车！这怎么还是个夹子音？",
    }
    eps_fb = [
        {
            "episode": 1, "name": "1.mp4",
            "events": [
                (2.0, "台词 她从梦中惊醒"),
                (70.0, "台词 接下来介绍规则，但里面也可能藏着怪物"),
                (92.0, "台词 上一世选的油车百公里耗油二十五升直接拖垮了她"),
                (108.0, "台词 这回她选了自家小电驴，竟解锁了载具沟通"),
            ],
        },
        {
            "episode": 2, "name": "2.mp4",
            "events": [
                (9.0, "台词 哈喽主人，我是你最心爱的小车！这怎么还是个夹子音？"),
                (30.0, "台词 前方发现物资箱"),
            ],
        },
    ]
    raw_fb = [
        {"shotEpisode": 1, "shotAt": 1, "text": "哈喽主人我是你最心爱的小车，竟然还是个夹子音。"},  # 复述高光应被淘汰
        {"shotEpisode": 1, "shotAt": 3, "text": "上一世她差点被百公里耗油二十五升的油车拖垮。"},
        {"shotEpisode": 1, "shotAt": 2, "text": "重来一次她果断选了自家小电驴，竟解锁了载具沟通。"},  # 错绑规则插画应自动纠偏到 at=4
    ]
    fb_valid = om.validate_flashback_bridge_lines(raw_fb, eps_fb, winner=winner_mock)
    check("倒叙桥接校验：剔除高光复述，保留真实前因并自动避开规则插画绑定到对应前因镜头",
          len(fb_valid) == 1 and fb_valid[0]["shot"]["role"] == "opening_flashback"
          and fb_valid[0]["shot"]["episode"] == 1 and fb_valid[0]["shot"]["time"] == 92.0,
          f"fb_valid={fb_valid}")
    fb_valid2 = om.validate_flashback_bridge_lines(raw_fb[1:], eps_fb, winner=winner_mock)
    check("倒叙桥接校验：两句有效前因全部保留且第2句自动纠偏到载具沟通镜头(108s)",
          len(fb_valid2) == 2 and fb_valid2[0]["shot"]["time"] == 92.0 and fb_valid2[1]["shot"]["time"] == 108.0,
          f"fb_valid2={fb_valid2}")

    # 5c) 同集不同窗口横向对比：两个部分重叠但起止各差 >=2.2s 的窗口可同时进入 shortlist
    eps_win = [
        {"episode": 1, "name": "1.mp4", "material": "/fake/1.mp4", "duration": 120.0},
        {"episode": 2, "name": "2.mp4", "material": "/fake/2.mp4", "duration": 120.0},
    ]
    tr_win = [
        {"episode": 1, "name": "1.mp4", "start": 20.0, "end": 25.0, "text": "游戏正式开始了，先检查物资。"},
        {"episode": 2, "name": "2.mp4", "start": 7.5, "end": 10.5, "text": "哈喽主人，我是你最心爱的小粉！"},
        {"episode": 2, "name": "2.mp4", "start": 11.8, "end": 14.2, "text": "这竟然还是个夹子音？"},
        {"episode": 2, "name": "2.mp4", "start": 16.5, "end": 20.0, "text": "主人前面有物资箱，冲呀！"},
    ]
    sel_win = om.select_highlight_opening(
        eps_win, tr_win,
        visual_timeline={"shots": [
            {"source": "2.mp4", "localStart": 8.0, "localEnd": 15.0, "picture": "女子震惊瞪大眼盯着亮起的粉色仪表盘。"},
            {"source": "2.mp4", "localStart": 15.5, "localEnd": 21.0, "picture": "她转头发现路边金色物资箱，神情反差。"},
        ]},
        config={"fps": 25},
    )
    ep2_cands = [c for c in sel_win["candidates"] if c["episode"] == 2]
    check("同集窗口对比：第2集两个不同焦点窗口可并列进入候选 shortlist 且视觉状态为 semantic_vlm",
          len(ep2_cands) >= 2 and sel_win["signals"]["visualEvidenceStatus"] == "semantic_vlm",
          f"ep2_cands={[(c['start'], c['end']) for c in ep2_cands]}, signals={sel_win['signals']}")

    # 5d) 音频收句顺延核验：若切出点正落在连续语音中，应顺延至停顿处避免截断漏转写回嘴
    ffmpeg_bin = str(Path(__file__).resolve().parent.parent / "bin" / "ffmpeg.exe")
    if Path(ffmpeg_bin).is_file():
        with tempfile.TemporaryDirectory() as td:
            wav_path = Path(td) / "tone.wav"
            sr = 8000
            total_s = 12.0
            with wave.open(str(wav_path), "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(sr)
                frames = bytearray()
                for i in range(int(sr * total_s)):
                    t = i / sr
                    # 0–9.2s 有明显语音能量（含未转写回嘴），9.2s 以后静音停顿
                    amp = 14000 if 2.0 <= t <= 9.2 else 0
                    val = int(amp * math.sin(2.0 * math.pi * 440.0 * t))
                    frames.extend(struct.pack("<h", val))
                wf.writeframes(bytes(frames))
            snapped, info = om._snap_end_to_audio_pause(
                str(wav_path), 2.0, 8.0, 12.0, 10.5, ffmpeg_bin=ffmpeg_bin
            )
            check("音频收句核验：切出点8.0s仍在持续发声时自动顺延至停顿处(~9.3s)",
                  info is not None and info.get("extended") is True and 9.1 <= snapped <= 9.8,
                  f"snapped={snapped}, info={info}")


def test_round3_opening_grounding_order_bridge_and_alignment():
    print("\n== 6. Round 3：总结开场证据/时序核验、倒叙去复述、中段防复读与黑帧前缘跳过 ==")
    import tempfile

    # 6a) 总结式开头质量核验：拦截倒序镜头、同色叠词、疑似 ASR 孤立错词；放行顺叙动作/后果/疑问
    eps_q = [
        {
            "episode": 1, "name": "1.mp4",
            "events": [
                (95.0, "画面 女性在黑色越野车与粉色踏板车悬浮卡间选择"),
                (96.5, "台词 放着越野车不选，我选自家小电驴"),
                (103.0, "画面 踏板车落地停稳"),
                (114.0, "画面 蓝色面板显示载具契合度百分之百，解锁特殊能力"),
                (116.5, "台词 还有个孤词奖励"),  # 模拟单次孤立 ASR 错词，画面无印证
                (121.5, "画面 踏板车外壳分离升级变形"),
            ],
        }
    ]
    bad_rows = [
        {"text": "末日求生，她偏偏选了粉色小粉。", "shot": {"episode": 1, "time": 121.5}},
        {"text": "绑定后竟然解锁了孤词奖励。", "shot": {"episode": 1, "time": 114.0}},
        {"text": "这辆车真能带她活下去吗？", "shot": {"episode": 1, "time": 96.5}},
    ]
    bad_issues = om.check_summary_opening_quality(bad_rows, eps_q)
    check("总结式开头核验：同时拦截倒序镜头、同色叠词与孤立无印证 ASR 错词",
          any("倒序" in x for x in bad_issues)
          and any("同色叠词" in x for x in bad_issues)
          and any("孤词奖励" in x for x in bad_issues),
          f"issues={bad_issues}")

    good_rows = [
        {"text": "求生开局，她放着越野车不选，偏选了自家小电驴。", "shot": {"episode": 1, "time": 96.5}},
        {"text": "车刚到手，竟然直接解锁了载具沟通。", "shot": {"episode": 1, "time": 114.0}},
        {"text": "一辆会开口说话的小电驴，怎么帮她跑赢每天里程？", "shot": {"episode": 1, "time": 121.5}},
    ]
    good_issues = om.check_summary_opening_quality(good_rows, eps_q)
    check("总结式开头核验：按选车→触发→回报顺叙且无错词/叠词时零告警通过",
          len(good_issues) == 0, f"issues={good_issues}")

    # 6b) 倒叙桥接禁止把高光表现说成“系统自带某某功能”
    winner_r3 = {
        "episode": 2, "start": 11.75, "end": 20.19,
        "sourceText": "好好一辆车你学什么卖萌语气呀。主人左前方有个发光箱子要不要。",
        "beatEvidence": "爽点:卖萌报箱子",
    }
    eps_fb3 = [
        {
            "episode": 1, "name": "1.mp4",
            "events": [
                (92.0, "台词 上一世选的油车百公里耗油二十五升差点跑不完"),
                (112.0, "台词 这次她换选自家小电驴，解锁了载具沟通"),
            ],
        },
        {"episode": 2, "name": "2.mp4", "events": [(12.0, "台词 卖萌语气")]},
    ]
    raw_fb3 = [
        {"shotEpisode": 1, "shotAt": 1, "text": "上一世她被耗油二十五升的油车拖垮。"},
        {"shotEpisode": 1, "shotAt": 2, "text": "这次改选电驴，车才自带卖萌语气和箱子探测。"},  # 把高光表现编成自带功能，应被淘汰
    ]
    res_fb3 = om.validate_flashback_bridge_lines(raw_fb3, eps_fb3, winner=winner_r3)
    check("倒叙桥接去复述：拦截把高光表现编成「自带某某功能」的句子",
          len(res_fb3) == 1 and "自带" not in res_fb3[0]["text"], f"res={res_fb3}")

    # 6c) 画面对齐审计：确认稿逐字保留前提下，跨越防复播窗或大幅漂移必须产出显式 alignmentWarnings
    fake_scenes = [
        {"id": "S1", "name": "2.mp4", "material": "/fake/2.mp4", "reviewWindow": True,
         "anchor": 2.0, "start": 20.2, "end": 24.6, "shotRole": "story"},
        {"id": "S2", "name": "2.mp4", "material": "/fake/2.mp4", "reviewWindow": True,
         "anchor": 25.0, "start": 24.6, "end": 28.0, "shotRole": "story"},
    ]
    warns = sf._audit_scene_alignment(fake_scenes, teaser_exclusion={"material": "/fake/2.mp4", "start": 11.75, "end": 20.19})
    check("画面对齐审计：前段旁白被推过防复播窗时输出显式告警（不静默假装对齐）",
          len(warns) == 1 and "高光前" in warns[0] and "未截断" in warns[0], f"warns={warns}")

    # 6d) 转场黑帧前缘跳过：合成前 0.8s 黑屏 + 后 4.2s 亮画面，验证起点自动顺延越过黑帧
    ffmpeg_bin = str(Path(__file__).resolve().parent.parent / "bin" / "ffmpeg.exe")
    if Path(ffmpeg_bin).is_file():
        import subprocess
        with tempfile.TemporaryDirectory() as td:
            mp4_p = Path(td) / "fade_test.mp4"
            p = subprocess.run([
                ffmpeg_bin, "-y", "-v", "error",
                "-f", "lavfi", "-i", "color=c=black:s=320x180:d=0.8:r=25",
                "-f", "lavfi", "-i", "color=c=white:s=320x180:d=5.2:r=25",
                "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0[v]",
                "-map", "[v]", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(mp4_p),
            ], capture_output=True, timeout=30)
            if p.returncode == 0 and mp4_p.is_file():
                test_sc = [{
                    "id": "E1-01", "name": "fade_test.mp4", "material": str(mp4_p),
                    "reviewWindow": True, "shotRole": "story",
                    "start": 0.0, "end": 3.0, "duration": 3.0, "sourceHigh": 6.0,
                }]
                fnotes = sf._trim_leading_black_fade(test_sc, 25, ffmpeg_bin=ffmpeg_bin)
                check("转场黑帧前缘跳过：起点自动跳过前 0.8s 纯黑帧落到亮画面且保持时长不变",
                      test_sc[0]["start"] >= 0.8 and abs((test_sc[0]["end"] - test_sc[0]["start"]) - 3.0) < 0.05 and len(fnotes) == 1,
                      f"sc={test_sc[0]}, notes={fnotes}")


def test_round4_failure_sample_regressions():
    print("\n== 7. Round 4：失败样本确定性回归（繁简归一、短句查重、过窗首句同事件、类别词保护）==")

    # 7a) 繁简归一翻转：繁体原声“解鎖…載具溝通…獎勵” vs 简体旁白“解锁载具沟通和奖励”必须判复读
    ok_trad, _, ov_trad = sf._bridge_fit_score("解鎖特殊能力，載具溝通，還有獎勵。", "绑定后直接解锁了载具沟通和奖励。", "")
    check("失败样本回归(繁简归一)：繁体原声「解鎖…載具溝通…獎勵」与简体旁白判为复读",
          (not ok_trad) and ov_trad >= 0.35, f"ok={ok_trad}, ov={ov_trad}")

    # 7b) 原声夹带倒数短句语义查重：“等等，还有狗粮？ 三，二，一。” vs “连狗粮和发财宝宝都没落下”必须判复读；无关喂狗不误伤
    ok_dog, _, ov_dog = sf._bridge_fit_score("等等，还有狗粮？ 三，二，一。", "她连狗粮和发财宝宝都没落下。", "")
    ok_unrelated, _, _ = sf._bridge_fit_score("等等，还有狗粮？ 三，二，一。", "她决定先跑完今天保底里程再歇脚。", "")
    check("失败样本回归(短句+倒数查重)：拦截「等等，还有狗粮？三二一」与相邻狗粮旁白复述且不误伤无关句",
          (not ok_dog) and ov_dog >= 0.35 and ok_unrelated, f"ok_dog={ok_dog}, ov={ov_dog}, ok_unrelated={ok_unrelated}")

    # 7c) 角色替换与类别词保护：不得将“粉色小电驴”改为“粉色小粉”或“一辆小电驴”改为“一辆小粉”
    rp_cat = rf.build_canonical_role_plan([
        {"id": "c1", "name": "小粉", "role": "助攻", "aliases": ["小电驴", "电瓶车", "粉车"], "identity": "主角的载具"},
    ])
    check("失败样本回归(类别词保护)：小电驴/电瓶车等物件类别词不进入 role_plan.aliasMap",
          "小电驴" not in rp_cat["aliasMap"] and "电瓶车" not in rp_cat["aliasMap"], f"aliasMap={rp_cat['aliasMap']}")
    fake_rp = {"enabled": True, "canonicals": ["小粉"], "aliasMap": {"粉车": "小粉"}}
    sample_rows = [
        {"text": "她选了那辆粉色粉车，又顺手拍了拍一辆粉车。"},
        {"text": "粉车突然开口说话了。"},
    ]
    fixed_rows, n_rep = rf.apply_canonical_role_plan(sample_rows, fake_rp)
    check("失败样本回归(语境防叠词/量词保护)：保留「粉色粉车」「一辆粉车」，仅替换独立主语「粉车→小粉」",
          "粉色小粉" not in fixed_rows[0]["text"] and "一辆小粉" not in fixed_rows[0]["text"]
          and fixed_rows[1]["text"].startswith("小粉突然"),
          f"rows={[r['text'] for r in fixed_rows]}, n_rep={n_rep}")

    # 7d) 总结式开头：拦截“一辆小粉”及“前句已给回报、末句又空问藏着什么回报”
    eps_b4 = [{"episode": 1, "name": "1.mp4", "events": [(96.0, "画面 选卡"), (112.0, "画面 解锁")]},
              {"episode": 2, "name": "2.mp4", "events": [(8.5, "台词 哈喽主人")]}]
    bad_b4 = [
        {"text": "她放着越野车不选，偏挑了粉色踏板车。", "shot": {"episode": 1, "time": 96.0}},
        {"text": "刚绑定就解锁了载具沟通奖励。", "shot": {"episode": 1, "time": 112.0}},
        {"text": "一辆小粉竟能开口，到底藏着什么回报？", "shot": {"episode": 2, "time": 8.5}},
    ]
    b4_issues = om.check_summary_opening_quality(bad_b4, eps_b4)
    check("失败样本回归(Mode B)：同时拦截「一辆小粉」与「先给回报再空问回报」",
          any("量词直搭专名" in x for x in b4_issues) and any("空问" in x for x in b4_issues),
          f"issues={b4_issues}")

    # 7e) 过窗首句同事件断言：高光前预算内的 2 句留在 [0, 11.75]，过窗后首句锚点 >= 20.19 且画面与旁白同一开箱事件
    import tempfile
    orig_detect = sf.detect_scenes
    try:
        sf.detect_scenes = lambda R, proj, tr, out: [
            {"id": "S1", "episode": 1, "name": "1.mp4", "material": "/fake/1.mp4", "start": 0.0, "end": 60.0, "duration": 60.0},
            {"id": "S2", "episode": 2, "name": "2.mp4", "material": "/fake/2.mp4", "start": 0.0, "end": 75.0, "duration": 75.0},
        ]
        class DummyR:
            FFMPEG = ""
            @staticmethod
            def quantize_seconds(s, fps):
                return round(round(s * fps) / fps, 6)

        with tempfile.TemporaryDirectory() as td:
            out_d = Path(td)
            tr4 = [
                {"path": "/fake/1.mp4", "name": "1.mp4", "segments": [
                    {"start": 20.0, "end": 23.0, "text": "梦醒后只剩三分钟。"},
                    {"start": 24.3, "end": 29.1, "text": "没时间了，得赶紧拿物资。发财宝宝也不能忘。"},
                ]},
                {"path": "/fake/2.mp4", "name": "2.mp4", "segments": [
                    {"start": 11.75, "end": 14.2, "text": "好好一辆车你学什么夹子音啊。"},
                    {"start": 16.0, "end": 20.19, "text": "主人左前方亮晶晶的箱子要不要呀，物资箱！"},
                    {"start": 22.8, "end": 26.0, "text": "恭喜获得背包扩展格与三块电池。"},
                ]},
            ]
            # 确认稿前段 2 句（合计 ~7.6s <= 11.75s）+ 过窗首句锚定 22.8s（开箱收获）
            ordered4 = [
                {"source": "1.mp4", "episode": 1, "at": 1, "time": 20.0, "text": "她从梦中惊醒，只剩三分钟。"},
                {"source": "1.mp4", "episode": 1, "at": 2, "time": 24.03, "text": "她立刻冲去冰箱收拢物资和狗粮。"},
                {"source": "2.mp4", "episode": 2, "at": 1, "time": 0.0, "text": "光柱里装上粉色推进器，小粉悬空升级。"},
                {"source": "2.mp4", "episode": 2, "at": 2, "time": 4.0, "text": "她抱臂打量，觉得前期没人敢招惹自己。"},
                {"source": "2.mp4", "episode": 2, "at": 3, "time": 22.87, "text": "随后开箱收获背包扩展格与三块电池。"},
                {"source": "2.mp4", "episode": 2, "at": 4, "time": 35.0, "text": "一块电池能跑一百公里，足够甩开其他玩家。"},
            ]
            open_sel4 = {
                "mode": "highlight_flashback",
                "degraded": False,
                "winner": {
                    "episode": 2, "name": "2.mp4", "material": "/fake/2.mp4",
                    "start": 11.75, "end": 20.19, "duration": 8.44,
                    "sourceText": "好好一辆车你学什么夹子音啊。主人左前方亮晶晶的箱子要不要呀，物资箱！",
                    "reason": "mock",
                },
            }
            proj4 = {
                "materials": [
                    {"path": "/fake/1.mp4", "name": "1.mp4", "duration": 60.0},
                    {"path": "/fake/2.mp4", "name": "2.mp4", "duration": 75.0},
                ],
                "config": {"fps": 25, "narrationMode": "insert", "addOriginalDensity": "middle", "openingMode": "highlight_flashback"},
            }
            plan4, _, _ = sf.bind_external_lines(
                DummyR, proj4, tr4, out_d, [r["text"] for r in ordered4], ordered4, opening_selection=open_sel4
            )
            ep2_body = [s for s in plan4["scenes"] if s["episode"] == 2 and not s.get("isTeaser")]
            post_teaser = [s for s in ep2_body if float(s["start"]) >= 20.19 - 0.05]
            first_post = post_teaser[0] if post_teaser else None
            # 1) 过窗后首句必须就是开箱收获（anchor >= 20.19 且画面窗覆盖同一开箱事件，而非高光前句子被挤过去）
            check("失败样本回归(过窗首句同事件)：跳过 [11.75,20.19] 后首句锚点与画面均为开箱收获，零对齐告警",
                  first_post is not None
                  and "开箱收获" in str(first_post.get("narration") or "")
                  and float(first_post["anchor"]) >= 20.19
                  and 20.19 <= float(first_post["start"]) <= 25.0
                  and len(plan4.get("alignmentWarnings") or []) == 0,
                  f"first_post={first_post}, warns={plan4.get('alignmentWarnings')}")
            # 2) 第1集 24.3–29.1 原声不得插在 24.03 翻冰箱旁白之前（防倒讲翻冰箱）
            ep1_sc = [s for s in plan4["scenes"] if s["episode"] == 1]
            fridge_idx = next((i for i, s in enumerate(ep1_sc) if "冰箱" in str(s.get("narration") or "")), -1)
            orig_before_fridge = [
                s for s in ep1_sc[:fridge_idx]
                if s["kind"] == "original" and float(s["start"]) >= 24.0
            ] if fridge_idx >= 0 else []
            check("失败样本回归(同集防倒讲)：24.3s 原声不得插在 24.03s 翻冰箱旁白之前",
                  len(orig_before_fridge) == 0, f"orig_before_fridge={orig_before_fridge}")
    finally:
        sf.detect_scenes = orig_detect


def main() -> int:
    test_policy_and_legacy_compat()
    test_prompt_coordination_and_cache_hash()
    test_cross_episode_highlight_selector_and_degradation()
    test_scene_first_binding_cursor_antireplay_and_summary()
    test_round2_identity_flashback_windows_and_audio_snap()
    test_round3_opening_grounding_order_bridge_and_alignment()
    test_round4_failure_sample_regressions()
    print("\nALL DUAN-40 PYTHON TESTS PASSED!")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
