"""Offline regressions for reviewed scripts, ASR reuse and editable exports."""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from types import ModuleType
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pipeline"))
import review_flow
import runner
import voice_clone


class ReviewPipelineTests(unittest.TestCase):
    def test_malformed_model_json_is_requested_again_without_changing_evidence_quotes(self):
        with patch.object(review_flow, "llm_chat", side_effect=['{"line": “坏”}', '{"line":"她说“好”"}']) as chat:
            self.assertEqual(review_flow.llm_json("提取原文"), {"line": "她说“好”"})
        self.assertEqual(chat.call_count, 2)

    def test_burned_title_uses_project_metadata_before_the_folder_name(self):
        self.assertEqual(runner.resolve_drama_title({}, self.out, project_name="海岛来信"), "《海岛来信》")
        self.assertEqual(runner.resolve_drama_title({"dramaTitle": "手设片名"}, self.out, project_name="海岛来信"),
                         "《手设片名》")

    def test_explicit_review_root_wins_and_existing_runs_stay_in_place(self):
        old, new = self.root / "old", self.root / "new"
        old_run = old / "old_run"
        old_run.mkdir(parents=True)
        (old_run / "state.json").write_text("{}", encoding="utf-8")
        (self.root / ".review-root").write_text(str(old), encoding="utf-8")
        with patch.object(review_flow, "__file__", str(self.root / "pipeline" / "review_flow.py")), \
                patch.object(review_flow, "_ROOT_CACHE", None), \
                patch.object(review_flow, "_ffmpeg_can_write", return_value=True), \
                patch.dict(os.environ, {"DSH_AI_VIDEO_REVIEW_ROOT": str(new)}):
            self.assertEqual(review_flow.run_dir("new_run").parent, new)
            self.assertEqual(review_flow.run_dir("old_run"), old_run)

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.out = self.root / "output"
        self.work = self.root / "work"
        self.work.mkdir()
        self.out.mkdir()
        self.sources = [self.root / folder / "01.mp4" for folder in ("A", "B")]
        for source in self.sources:
            source.parent.mkdir()
            source.write_bytes(b"sample")
        self.materials = [{"path": str(p), "name": p.name, "duration": 120} for p in self.sources]

    def test_workflow_asr_cache_keys_and_force(self):
        calls = []

        def extract(video, target):
            target.write_text(video, encoding="utf-8")
            return target

        def transcribe(audio, language):
            tag = Path(audio.read_text(encoding="utf-8")).parent.name
            calls.append((tag, language))
            return f"1\n00:00:00,000 --> 00:00:01,000\nLine {tag}\n"

        state = {"materials": [str(p) for p in self.sources], "languageCode": "en"}
        with patch.object(review_flow, "extract_audio", side_effect=extract), \
             patch.object(review_flow, "asr_transcribe_safe", side_effect=transcribe), \
             patch.object(review_flow, "probe", return_value={"duration": 10}):
            def run(**params):
                calls.clear()
                review_flow.stage_asr(state, self.out, params)
                return calls.copy()

            self.assertEqual(run(), [("A", "en"), ("B", "en")])
            srt = (self.out / "01-transcript.srt").read_text(encoding="utf-8")
            self.assertIn("Line A", srt)
            self.assertIn("00:00:10,000 --> 00:00:11,000\nLine B", srt)
            self.assertEqual(run(), [])
            self.assertEqual(run(asrMode="force"), [("A", "en"), ("B", "en")])
            self.assertEqual(run(force=True), [("A", "en"), ("B", "en")])
            self.sources[0].write_bytes(b"new material")
            self.assertEqual(run(), [("A", "en")])
            self.assertEqual(run(languageCode="jp"), [("A", "ja"), ("B", "ja")])

    def test_project_transcript_uses_order_files_model_and_language(self):
        project = {"config": {"sourceLang": "en", "whisperModel": "small"}, "materials": self.materials}
        entries = [{"cacheKey": runner.transcript_key(m, project["config"]), "path": m["path"]}
                   for m in self.materials]
        file = self.out / "transcript.json"
        file.write_text(json.dumps(entries), encoding="utf-8")
        self.assertEqual(runner.reusable_transcript(project, self.out), entries)
        for change in ({"sourceLang": "zh"}, {"whisperModel": "large"}):
            modified = {**project, "config": {**project["config"], **change}}
            self.assertEqual(runner.reusable_transcript(modified, self.out), [])
        self.assertEqual(runner.reusable_transcript({**project, "materials": self.materials[::-1]}, self.out), [])
        self.sources[1].write_bytes(b"changed")
        self.assertEqual(runner.reusable_transcript(project, self.out), [])
        file.write_text(json.dumps([{"path": self.materials[0]["path"]}]), encoding="utf-8")
        self.assertEqual(runner.reusable_transcript({**project, "materials": self.materials[:1]}, self.out), [])

    def test_two_workflows_started_in_one_second_keep_their_projects(self):
        class FixedClock(datetime):
            @classmethod
            def now(cls):
                return cls(2026, 1, 2, 3, 4, 5)

        runs = self.root / "runs"
        with patch.object(review_flow, "_ROOT_CACHE", runs), \
             patch.object(review_flow, "_all_roots", return_value=[runs]), \
             patch.object(review_flow, "datetime", FixedClock):
            a, b = [review_flow.action_start({"video": str(p), "projectId": p.parent.name})["runId"]
                    for p in self.sources]
            self.assertNotEqual(a, b)
            with self.assertRaises(FileExistsError):
                review_flow.action_start({"video": str(self.sources[1]), "projectId": "B", "runId": a})
            self.assertEqual([review_flow.load_state(i)["projectId"] for i in (a, b)], ["A", "B"])

    def test_first_render_pins_split_sentence_to_exact_source(self):
        cues = [{"index": i, "sentence": 0, "text": t, "start": i * 2,
                 "end": (i + 1) * 2, "duration": 2} for i, t in enumerate(["一半", "另一半"])]
        project = {"config": {}, "materials": self.materials}
        source = str(self.sources[1])
        row = {"no": 1, "path": source, "t": 45, "text": "一半，另一半。"}
        (self.out / "pinned_shots.json").write_text(json.dumps({"rows": [row]}), encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()):
            edl, _, _ = runner.match_stage(project, cues, [], self.out)
            self.assertEqual([(item["material"], item["start"]) for item in edl], [(source, 45), (source, 47)])
            cues[0]["text"] = "新文案"
            changed, _, _ = runner.match_stage(project, cues, [], self.out)
        self.assertEqual(changed[0]["material"], str(self.sources[0]))

    def test_jianying_export_follows_manifest_and_preserves_last_good_package(self):
        def set_manifest(*numbers):
            (self.work / "clips.txt").write_text(
                "".join(f"file 'clip_{n:05d}.mp4'\n" for n in numbers), encoding="utf-8")
        for i in range(3):
            (self.work / f"clip_{i:05d}.mp4").write_bytes(bytes([i]))
        with contextlib.redirect_stdout(io.StringIO()):
            set_manifest(0, 1, 2)
            info = runner.export_jianying(self.root)
            clips = Path(info["package"]) / "clips"
            self.assertEqual(len(list(clips.glob("*.mp4"))), 3)
            set_manifest(2, 0)
            self.assertEqual(runner.export_jianying(self.root)["clips"], 2)
            (self.work / "clip_00002.mp4").write_bytes(b"replaced")
            set_manifest(1, 7)
            with self.assertRaises(FileNotFoundError):
                runner.export_jianying(self.root)
        self.assertEqual([p.read_bytes() for p in sorted(clips.glob("*.mp4"))], [bytes([2]), bytes([0])])

    def test_successful_voice_clone_is_used_as_narration(self):
        def synthesize(text, filename, config):
            Path(filename).write_bytes(b"audio-from-clone")
            return True, ""

        with patch.dict(sys.modules, {"edge_tts": ModuleType("edge_tts")}), \
             patch.object(voice_clone, "clone_available", return_value=(True, "")), \
             patch.object(voice_clone, "synthesize", side_effect=synthesize) as clone, \
             patch.object(runner, "_tts_audio_ok", side_effect=lambda p: p.read_bytes() == b"audio-from-clone"), \
             patch.object(runner, "probe", return_value={"duration": 1.0}), \
             patch.object(runner, "_group_energy", return_value=([], 0.01)), \
             contextlib.redirect_stdout(io.StringIO()):
            cues = runner.tts_stage({"config": {"voiceClone": {"enabled": True}}},
                                    {"lines": [{"text": "第一句话。"}]}, self.work, self.out)
        clone.assert_called_once()
        self.assertEqual((self.work / cues[0]["file"]).read_bytes(), b"audio-from-clone")
        self.assertEqual(json.loads((self.out / "cues.json").read_text(encoding="utf-8"))["silentPlaceholders"], 0)


if __name__ == "__main__":
    unittest.main()
