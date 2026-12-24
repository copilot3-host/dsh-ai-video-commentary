"""Regression tests for the opt-in short drama rough cut. No outside services."""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pipeline"))
import recut
import recut_rough as rough
import recut_story as story


def cue(n, start, end, text):
    return dict(episode=n, start=start, end=end, text=text)


class RoughCut(unittest.TestCase):
    def setUp(self):
        self.cfg = recut._normalize_config({"preset": "drama_rough"})
        self.eps = [dict(number=n, file=str(n), duration=10., position=n) for n in [1, 2]]
        self.ctx = dict(episodes=self.eps, byNumber={e["number"]: e for e in self.eps},
                        cues=[], voice={n: dict(speech=[(.1, 1.5)], vadSpeech=[(.15, 1.5)],
                                         audioOk=True, videoOk=True, source="subtitle") for n in [1, 2]})
        self.ev = {"frames": [50,50], "packaging": None}
        self.match = dict(leftStart=8, leftEnd=10, rightStart=0, rightEnd=2,
                          seconds=2, audio=.91, video=.96, sustained=True)
        self.pair = patch.object(rough, "_pair", return_value=(self.ev, "id"))
        self.pair.start()
        self.addCleanup(self.pair.stop)

    def run_plan(self, **extra):
        cfg = {**self.cfg, **extra}
        return story.auto_story_plan(self.ctx, cfg, {}, [], [], [], set(cfg.get("restoreBeats", [])), [])

    def test_profile(self):
        self.assertEqual(self.cfg["paceMode"], "rough")
        self.assertEqual(self.cfg["speed"], 1)
        self.assertFalse(self.cfg["gapCompress"] or self.cfg["trimEdges"] or self.cfg["subtitles"]["burn"])
        self.assertTrue(recut._normalize_config({"paceMode":"rough","burnSubtitles":True})["subtitles"]["burn"])

    def test_split_and_repeated_text_only(self):
        self.ctx["cues"] = [cue(1, 6, 7, "等一下"),cue(1,7,8,"听我说完！"),cue(2,0,2,"等一下，听我说完。")]
        self.assertFalse(self.run_plan()["storyCuts"])
        self.assertTrue(self.ctx["roughJoins"][0]["review"])
        self.assertNotIn("choiceId", self.ctx["roughJoins"][0])

    def test_opt_in_and_recheck(self):
        self.ctx["cues"] = [cue(1, 6, 8, "等一下听我说完！"),cue(2,0,1,"等一下"),cue(2,1,2,"听我说完。")]
        self.assertFalse(self.run_plan(approvedReplays=["other"])["storyCuts"])
        key = self.ctx["roughJoins"][0]["choiceId"]
        self.assertEqual(self.run_plan(approvedReplays=[key])["storyCuts"][0]["subkind"], "take")
        self.ctx["voice"][2]["vadSpeech"] = [(0, 3.5)]
        self.assertFalse(self.run_plan(approvedReplays=[key])["storyCuts"])

    def test_replay_and_restore(self):
        self.ev["match"] = self.match
        plan = self.run_plan()
        self.assertEqual(plan["clips"][1]["sourceStart"], 2)
        key = plan["storyCuts"][0]["id"]
        self.assertFalse(self.run_plan(restoreBeats=[key])["storyCuts"])
        self.assertFalse(self.run_plan(keepOriginal=True)["storyCuts"])
        self.assertFalse(self.run_plan(protectedRanges=[dict(episode=2,start=.4,end=1)])["storyCuts"])

    def test_do_not_cut_cue_or_vad(self):
        self.ev["match"] = self.match
        self.ctx["voice"][2]["vadSpeech"] = [(0, 2.04)]
        self.assertFalse(self.run_plan()["storyCuts"])
        self.ctx["voice"][2]["vadSpeech"] = []
        self.ctx["cues"] = [cue(2,0,1,"这是一条新消息")]
        self.assertFalse(self.run_plan()["storyCuts"])

    def test_missing_sample(self):
        with patch.object(rough, "_pair", side_effect=OSError):
            self.assertFalse(self.run_plan()["storyCuts"])
            self.assertTrue(self.ctx["roughJoins"][0]["review"])

    def test_missing_voice(self):
        self.ev["match"] = self.match
        self.ctx["voice"][1]["source"] = "none"
        self.assertFalse(self.run_plan()["storyCuts"])

    def test_flash_and_speech_release(self):
        f = np.full((30, 48, 32), .25, dtype=np.float32)
        self.assertIsNone(rough._packaging(4, f))
        f[15] = .98
        self.ev["packaging"] = rough._packaging(4, f)
        self.assertIsNotNone(self.ev["packaging"])
        self.ctx["voice"][1]["vadSpeech"] = [(6, 7.7)]
        self.assertGreaterEqual(self.run_plan()["storyCuts"][0]["start"], 7.94)
        self.ctx["voice"][1]["events"] = [dict(start=8.8,end=9)]
        self.assertFalse(self.run_plan()["storyCuts"])

    def test_continuous_action(self):
        self.ctx["cues"] = [cue(1,.1,1,"还给我"),cue(1,9,10,"接住了")]
        plan = self.run_plan()
        self.assertFalse(plan["storyCuts"])
        self.assertEqual(len(plan["clips"]), 2)

    def test_moving_audio_visual_replay(self):
        rand = np.random.default_rng(123)
        v = rand.random((90, 48, 32),dtype=np.float32)
        a = rand.uniform(-.2,.2, 18*rough.RATE).astype(np.float32)
        def compare():
            return rough._compare((0,v[:50],a[:10*rough.RATE]),(0,v[40:],a[8*rough.RATE:]))
        self.assertEqual(compare()["match"]["rightEnd"], 2)
        v[:] = v[0].copy()
        self.assertNotIn("match",compare())

    def test_single_group(self):
        self.ctx["episodes"] = self.eps[1:]
        self.assertFalse(self.run_plan()["storyCuts"])
        self.assertEqual(self.ctx["roughJoins"], [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
