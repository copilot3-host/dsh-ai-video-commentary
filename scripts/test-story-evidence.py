"""Offline regressions. Pass --live for the two-episode envelope acceptance test via the configured gateway."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pipeline"))
import review_flow as review
import runner
import script_spec
import story_evidence as evidence
import story_graph

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "envelopes"


class StoryTests(unittest.TestCase):
    def test_observations_use_local_frames_but_global_dialogue(self):
        paths = [str(FIXTURE / name) for name in ("上集.mp4", "下集.mp4")]
        scenes = [row for i, path in enumerate(paths)
                  for row in evidence.scene_windows([], 12, path, i+1, i*12)]
        calls = []

        def grab(path, seconds, target):
            self.assertLess(seconds, 12)
            calls.append(path)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b"image")
            return True

        def analyze(parts, model):
            ids = {p["text"].split()[0] for p in parts if p.get("text", "").startswith("e")}
            return {"scenes": [{"id": sid, "visual": "交换信封" if sid == "e2s1" else "静止"} for sid in ids]}

        cues = [{"start": 20.25, "end": 23.5, "text": "保护证人"}]
        with tempfile.TemporaryDirectory() as tmp:
            result = evidence.observe(scenes, cues, Path(tmp), True, "vision", grab, analyze, Mock())
            changed = [{"start": 20.25, "end": 23.5, "text": "校正后的对白"}]
            cached = evidence.observe(scenes, changed, Path(tmp), True, "vision", grab,
                                      Mock(side_effect=AssertionError("identical frames were sent again")), Mock())
            self.assertEqual(cached[-1]["dialogue"], "校正后的对白")
            self.assertEqual(cached[-1]["picture"], result[-1]["picture"])
        self.assertEqual([calls.count(path) for path in paths], [6, 6])
        self.assertEqual([s["dialogue"] for s in result], ["", "", "", "保护证人"])
        chat = Mock(return_value="调包是为了保护证人")
        self.assertEqual(evidence.synopsis(result, chat, "model"), "调包是为了保护证人")
        prompt = chat.call_args.args[0]
        self.assertIn("交换信封", prompt)
        self.assertIn("保护证人", prompt)
        self.assertIn("e2s2", prompt)

    def test_late_beats_and_whole_plot_reach_normal_writer(self):
        beats = [dict(id=f"b{i:02}", start=f"00:00:{i:02}", what=f"事件{i}", importance=3,
                      type="动作", line="", emotion="", seconds=1) for i in range(50)]
        self.assertIn("事件49", story_graph.render_beat_block({"beats": beats}, limit=8))
        story = {"plot": "结尾解释调包是为了保护证人", "sources": [], "scenes": [{"end": 24}]}
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            (out / "05-plot.md").write_text(story["plot"], encoding="utf8")
            evidence.save(out / "story_context.json", story)
            generated = {"text": "两只信封交换了位置。", "tries": 1, "check": {"ok": True}}
            with patch.object(evidence, "sources", return_value=[]), patch.object(review, "live"), \
                    patch.object(evidence, "revise_generated", side_effect=lambda lines, *args: lines), \
                    patch("script_spec.generate", return_value=generated) as write:
                review.stage_copy({"video": "fixture"}, out, {"wordCount": 65})
            self.assertIn(story["plot"], write.call_args.kwargs["story_block"])
            self.assertTrue(write.call_args.kwargs["complete_story"])
        self.assertIn(story["plot"], runner.build_script_prompt({}, 65, "重复台词", plot_text=story["plot"]))

    def test_sparse_long_transcript_is_context_not_a_shot_quote(self):
        windows = evidence.scene_windows([], 30, "1.mp4", 1, 0)
        cue = {"start": 1, "end": 29, "text": "回头见"}
        rows = evidence.observe(windows, [cue], None, False, "", None, None, None)
        self.assertTrue(all(not r["dialogue"] for r in rows))
        self.assertEqual([r["looseDialogue"] for r in rows if r["looseDialogue"]], ["回头见"])
        chat = Mock(return_value="梗概")
        evidence.synopsis(rows, chat, "")
        self.assertIn("回头见", chat.call_args.args[0])

    def test_explicit_vision_refusal_records_text_only_and_reuses_it(self):
        shot = evidence.scene_windows([], 4, str(FIXTURE / "上集.mp4"), 1, 0)
        refusal = Mock(side_effect=evidence.VisionRefused())
        with tempfile.TemporaryDirectory() as tmp, patch.object(evidence, "frame_content", return_value=[]), \
                patch.object(evidence, "read_frame_text", return_value={"e1s1": "家书", "ocrOnly": ["e1s1"]}) as ocr:
            for _ in range(2):
                row, = evidence.observe(shot, [], Path(tmp), True, "model", Mock(), refusal, Mock())
                self.assertEqual(row["observationMode"], "ocr")
                self.assertIn("家书", row["picture"])
            refusal.assert_called_once()
            ocr.assert_called_once()

    def test_complete_recaps_can_disclose_a_resolved_ending(self):
        prompt = script_spec.build_prompt("最后她收到回信。", complete_story=True)
        self.assertNotIn("不许剧透结局", prompt)
        self.assertIn("原片有结局就讲完", prompt)
        result = script_spec.check_script("女孩等到了回信。", complete_story=True)
        self.assertFalse(any(i["rule"].startswith(("R4 ", "R18 ")) for i in result["issues"]))
        self.assertIn("不许剧透结局", script_spec.build_prompt("预告"))

    def test_only_final_synthesis_knows_the_whole_story(self):
        scenes = []
        for i in range(3):
            scene = evidence.scene_windows([], 4, f"e{i+1}.mp4", i+1, i*4)[0]
            scene.update(picture="画" * 7500, dialogue="")
            scenes.append(scene)
        def chat(prompt, **kwargs):
            if "这只是连续的一部分" in prompt:
                return next(s["id"] for s in scenes if s["id"] in prompt)
            self.assertTrue(all(s["id"] in prompt for s in scenes))
            return "完整结局"
        self.assertEqual(evidence.synopsis(scenes, chat, "model"), "完整结局")

    def test_matching_true_lines_alone_cannot_pass_an_incomplete_recap(self):
        scenes = []
        for i in (1, 2):
            s = evidence.scene_windows([], 4, f"{i}.mp4", i, (i-1)*4)[0]
            s.update(picture="等待" if i == 1 else "收到回信", dialogue="")
            scenes.append(s)
        story = {"scenes": scenes, "plot": "等待 e1s1，收到回信 e2s1。"}
        corrected = ["她一直在等。", "最后收到了回信。"]
        ask = Mock(side_effect=[{"issues": ["缺少收信结局"]}, {"lines": ["她一直在等。最后收到了回信。"]}, {"issues": []}])
        with patch.object(evidence, "sentence_map", return_value=[{"path": "1"}, {"path": "2"}]):
            self.assertEqual(evidence.revise_generated(corrected[:1], story, None, "model", ask), corrected)
        self.assertIn("收到回信", ask.call_args.args[0])
        self.assertIn("缺少收信结局", ask.call_args_list[1].args[0])

    def test_one_utterance_is_not_rendered_twice_but_distinct_replies_survive(self):
        lines = ["她对师傅说，我是来给您送信的。", "她问：您还记得我吗？",
                 "她抱着信笺对师傅说“我是来给您送信的”。", "他说：我是来给您送信的。",
                 "她对师傅说，我是来给您送信的。"]
        shot = {"sceneId": "e1s4", "path": "s.mp4", "cueText": "我是来给您送信的。您还记得我吗？"}
        selected = evidence.unique_grounded_rows(lines, [shot] * 4 + [dict(shot, sceneId="e2s9")])
        self.assertEqual([line for line, _ in selected], [lines[i] for i in [0, 1, 3, 4]])

    def test_listener_gets_only_narration_before_comparison_with_the_plot(self):
        scene = evidence.scene_windows([], 4, "a.mp4", 1, 0)[0]
        scene.update(picture="一封信", dialogue="岛上族人委托送信")
        story = {"plot": "岛上族人委托送信 e1s1", "scenes": [scene]}
        ask = Mock(side_effect=[{"retelling": "她要送信", "unclear": ["听不出谁委托"]},
                                {"issues": ["漏了族人的委托"]}])
        problems = evidence.story_arc_issues(["她要送信。"], story, "", ask, [{"sceneId": scene["id"]}])
        blind, critic = [call.args[0] for call in ask.call_args_list]
        self.assertIn("她要送信", blind)
        self.assertNotIn("族人", blind)
        self.assertIn("岛上族人", critic)
        self.assertIn("听不出谁委托", critic)
        self.assertEqual(problems, ["漏了族人的委托"])

    def test_paraphrase_pruning_preserves_a_witness_in_the_same_scene(self):
        rows = [(text, {"sceneId": scene}) for scene, text in [
            ("a", "她来交信。"), ("b", "对方收到信。"), ("a", "她说我是来送信的。"), ("a", "第三人叫住她。")]]
        ask = Mock(return_value={"duplicates": [{"drop": 3, "keep": 1}, {"drop": 1, "keep": 3},
                                            {"drop": 2, "keep": 1}, {"drop": 4, "keep": 4}]})
        self.assertEqual(evidence.prune_repeated_claims(rows, None, "", ask), [rows[0], rows[1], rows[3]])

    def test_repeated_speech_is_checked_against_adjacent_shots_in_the_same_episode(self):
        scenes = []
        for ep, n in [(1, 1), (2, 1), (2, 2)]:
            shot = evidence.scene_windows([], 4, f"{ep}.mp4", ep, 0)[0]
            shot.update(id=f"e{ep}s{n}", picture="说话人" if n == 1 else "听者的反应", dialogue="我想回家")
            scenes.append(shot)
        rows = [{"sceneId": s["id"]} for s in scenes[1:]]
        claims = evidence.speech_attributions(["她说想回家。", "他复述了她的话。"], rows, scenes)
        self.assertEqual([s["id"] for s in claims[0]["context"]], ["e2s1", "e2s2"])
        self.assertEqual(claims[0]["previous"], "她说想回家。")

    def test_failed_middle_chunk_blocks_story_even_if_others_work(self):
        body = "\n".join(marker * 6100 for marker in ("甲", "乙", "丙"))
        def analyze(prompt, **kwargs):
            if "乙" * 50 in prompt:
                raise TimeoutError("middle")
            return {"beats": [{"what": "开场"}]}
        with self.assertRaisesRegex(RuntimeError, r"\[2\]"):
            story_graph.extract(body, llm=analyze)

    def test_unsupported_detail_can_be_dropped_only_with_complete_remaining_arc(self):
        story = {"scenes": [{"episode": 1}, {"episode": 2}], "plot": "收信，回家"}
        lines = ["她拿到信。", "信封是蓝色。", "她决定回去。"]
        good = [{"no": 1, "path": "a"}, {"no": 3, "path": "b"}]
        all_rows = [good[0], {"no": 2, "path": ""}, good[1]]
        for gaps in ([], ["缺少回去的决定"]):
            with patch.object(evidence, "review_story_arc", return_value=(lines, [])), \
                    patch.object(evidence, "repair_generated", return_value=lines), \
                    patch.object(evidence, "story_arc_issues", return_value=gaps), \
                    patch.object(evidence, "sentence_map", side_effect=[all_rows, good, good, good, good]):
                if gaps:
                    with self.assertRaisesRegex(ValueError, "没有修正"):
                        evidence.revise_generated(lines, story, None, "", Mock(return_value={
                            "edits": [], "lines": [lines[0], lines[2]]}))
                else:
                    self.assertEqual(evidence.revise_generated(lines, story, None, "", None), [lines[0], lines[2]])

    def test_final_audit_restores_a_direction_lost_during_evidence_repairs(self):
        lines = ["船送到了信。", "她说要回去。"]
        ask = Mock(return_value={"edits": [{"line": 2, "sentences": ["她决定返回海岛。"]}]})
        check = Mock(return_value=[{"path": "source"}, {"path": "source"}])
        with patch.object(evidence, "sentence_map", check), \
                patch.object(evidence, "story_arc_issues", side_effect=[["回去的目的地没有交代"], []]):
            final = evidence.finalize_story(lines, {"plot": "她从岛上来，决定返回海岛。"}, None, "", ask)
        self.assertEqual(final, [lines[0], "她决定返回海岛。"])
        self.assertEqual(check.call_args.args[0], final)

    def test_cross_episode_reference_preserves_the_primary_decision_shot(self):
        scenes = [evidence.scene_windows([], 4, f"{i}.mp4", i, 4*(i-1))[0] for i in (1, 2)]
        scenes[0].update(picture="乘客说自己从海岛来", dialogue="")
        scenes[1].update(picture="字卡：我决定回去", dialogue="")
        story = {"plot": "e1s1 说明来处，e2s1 作出返回决定。", "scenes": scenes}
        link = {"line": 1, "primary": {"id": "e2s1", "kind": "visual", "quote": "我决定回去"},
                "reference": {"id": "e1s1", "kind": "visual", "quote": "从海岛来"}}
        matches = evidence.resolve_references([("", "她决定返回海岛。")], story, "",
                                              Mock(side_effect=[{"links": [link]}, {"accepted": [1]}]))
        self.assertEqual((matches[1]["sceneId"], matches[1]["referenceSceneId"]), ("e2s1", "e1s1"))
        link["reference"]["quote"] = "从码头来"
        self.assertEqual(evidence.resolve_references([("", "她决定返回码头。")], story, "",
                                                     Mock(return_value={"links": [link]})), {})

    def test_ranked_candidates_fall_back_to_the_full_catalogue(self):
        scenes = evidence.scene_windows([], 510, "1.mp4", 1, 0)
        for scene in scenes:
            scene.update(picture="静止", dialogue="")
        last = scenes[-1]
        last["picture"] = "藏着的纸露出"
        story = {"plot": "e1s1 开头", "sources": [], "scenes": scenes}
        def ask(prompt, **kwargs):
            if "核对每句与所引证据" in prompt:
                return {"accepted": [{"line": 1, "id": last["id"]}]}
            if last["id"] in prompt:
                return {"matches": [{"line": 1, "id": last["id"], "kind": "visual", "quote": last["picture"]}]}
            return {"matches": []}
        with tempfile.TemporaryDirectory() as tmp:
            row, = evidence.sentence_map(["秘密浮现了。"], story, Path(tmp), "model", ask)
        self.assertEqual(row["sceneId"], last["id"])

    def test_whole_seconds_and_episode_filenames(self):
        for stamp, expected in [("00:06:34", 394), ("00:06:34.5", 394.5),
                                ("00:06:34,025", 394.025)]:
            self.assertEqual(story_graph._ts_to_seconds(stamp), expected)
        with self.assertRaises(ValueError):
            story_graph._ts_to_seconds("invalid")
        names = ["上集.mp4", "10.mp4", "下集.mp4", "2.mp4"]
        episodes = list(evidence.source_episodes(names))
        self.assertEqual(episodes, [1, 10, 3, 2])
        idx = review.build_episode_index({}, names)
        self.assertEqual([idx[i]["path"] for i in episodes], names)

    def test_quoted_sentences_and_unicode_pins(self):
        self.assertEqual(evidence.generated_sentences(["她收到来信；她决定回去。信寄走了。"]),
                         ["她收到来信。", "她决定回去。", "信寄走了。"])
        self.assertEqual(review.narration_sentences('有人说：“信在桌上。”然后他走了。'),
                         ['有人说：“信在桌上。”', '然后他走了。'])
        self.assertEqual(review.narration_sentences('He left. She stayed.'), ['He left.', 'She stayed.'])
        self.assertFalse(runner.pinned_matches_script([{"text": "он ушёл"}], [{"text": "он вошёл"}]))

    def test_final_edl_uses_local_scene_and_never_spills_into_next_scene(self):
        project = {"materials": [{"path": str(FIXTURE / name), "name": name, "duration": 12}
                                 for name in ("上集.mp4", "下集.mp4")], "config": {"narrationMode": "full"}}
        row = {"no": 1, "text": "换了信封。", "sceneId": "e2s2", "path": project["materials"][1]["path"],
               "epName": "下集.mp4", "episode": 2, "t": 3.25, "end": 7.625, "cueText": "交换信封"}
        cues = [{"text": text, "sentence": 0, "index": i, "duration": 4.0} for i, text in enumerate(("换了", "信封"))]
        with tempfile.TemporaryDirectory() as tmp, patch.object(runner, "emit"):
            edl, _, _ = runner._legacy_match_stage(project, cues, [], Path(tmp), grounded=[row])
        self.assertEqual([r["sceneId"] for r in edl], ["e2s2", "e2s2"])
        self.assertTrue(all(r["material"] == row["path"] and 3.25 <= r["start"] < r["sourceEnd"] <= 7.625 for r in edl))
        self.assertEqual(edl[0]["sourceEnd"], edl[1]["start"])

    def test_splits_cross_scene_draft_without_rewriting_confirmed_lines(self):
        story = {"plot": "先发现信封，最后解释动机"}
        def row(i, text, ok):
            return {"no": i, "text": text, "path": "source" if ok else "", "cueText": "证据" if ok else ""}
        checked = [row(1, "两个场景合成的一句。", False), row(2, "说出了动机。", True)]
        ask = Mock(return_value={"repairs": [{"line": 1, "sentences": ["第一场发现信封。", "第二场取走信封。"]}]})
        with patch.object(evidence, "sentence_map", return_value=checked):
            lines = evidence.revise_generated([r["text"] for r in checked], story, None, "model", ask)
        self.assertEqual(lines, ["第一场发现信封。", "第二场取走信封。", "说出了动机。"])
        ask.assert_called_once()

    def test_same_length_edit_and_missing_or_invented_evidence(self):
        scene = evidence.scene_windows([], 4, "下集.mp4", 2, 12)[0]
        scene.update(picture="红信封向右移动", dialogue="信在桌上")
        story = {"sources": [], "scenes": [scene], "plot": "调换信封"}
        model = Mock(side_effect=[{"matches": [{"line": 1, "id": scene["id"], "kind": "visual", "quote": scene["picture"]}]},
                                  {"accepted": [{"line": 1, "id": scene["id"]}]},
                                  {"matches": [{"line": 1, "id": scene["id"], "kind": "visual", "quote": "向左移动"}]}])
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            positive = evidence.sentence_map(["红信封向右。"], story, out, "model", model)
            self.assertEqual(positive, evidence.sentence_map(["红信封向右。"], story, out, "model", model))
            opposite = evidence.sentence_map(["红信封向左。"], story, out, "model", model)
            self.assertEqual(model.call_count, 3)
            self.assertEqual(positive[0]["episode"], 2)
            self.assertIn(scene["dialogue"], model.call_args_list[1].args[0])
            self.assertIn(story["plot"], model.call_args_list[1].args[0])
            self.assertEqual(opposite[0]["frameFrom"], "unmatched")
            with self.assertRaisesRegex(ValueError, "缺少原片证据"):
                evidence.require_matches(opposite)


def live():
    import os
    import shutil
    model = os.environ.get("DSH_AI_VIDEO_TEXT_MODEL", "deepseek-account/deepseek-flash")
    for folder, has_action in [(FIXTURE, True), (FIXTURE / "no-swap", False)]:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            paths = [str(FIXTURE / "上集.mp4"), str(folder / "下集.mp4")]
            state = {"video": paths[0], "materials": paths, "vlm": True, "copyModel": model}
            shutil.copyfile(FIXTURE / "source.srt", out / "01-transcript.srt")
            review.stage_shots(state, out, {})
            review.stage_timeline(state, out, {})
            review.stage_plot(state, out, {})
            story = evidence.read(out / "story_context.json")
            assert "保护证人" in story["plot"]
            for i, line in enumerate(["红信封从左移到了右边。", "红信封从右移到了左边。", "有人说，换信是为了保护证人。"]):
                row, = evidence.sentence_map([line], story, out, model, review.llm_json)
                print(folder.name, line, row["epName"], row["t"], row["end"], row["frameFrom"])
                if i == 2:
                    assert row["episode"] == 2 and row["t"] <= 8.5 < row["end"]
                elif i == 0 and has_action:
                    assert row["episode"] == 2 and row["frameFrom"] == "visual" and row["t"] < 6.4 and row["end"] > 3.2
                else:
                    assert not row["path"]


if __name__ == "__main__":
    if sys.argv[1:] == ["--live"]:
        live()
    else:
        unittest.main()
