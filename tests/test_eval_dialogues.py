"""이어 묻기 평가의 배선 시험. 모델을 부르지 않습니다."""

import unittest

from evaluation import run_eval


class FakeJudge:
    """기대 항목을 모두 만족한 것으로 채점하는 가짜 채점 모델."""

    def invoke(self, prompt):
        return run_eval.JudgeResult()


class DialogueFileTest(unittest.TestCase):
    def test_dialogues_are_grouped_and_ordered(self):
        dialogues = run_eval.load_dialogues()
        self.assertGreaterEqual(len(dialogues), 4)
        for dialogue in dialogues:
            turns = [int(t["turn"]) for t in dialogue["turns"]]
            self.assertEqual(turns, sorted(turns))
            self.assertGreaterEqual(len(turns), 2, dialogue["id"])
            for turn in dialogue["turns"]:
                self.assertTrue(turn["input"].strip())
                self.assertTrue(turn["expected_traits"].strip())


class EvaluateDialogueTest(unittest.TestCase):
    DIALOGUE = {"id": "T1", "turns": [
        {"turn": "1", "input": "정현 선수 키가 몇이야?", "expected_traits": "", "forbidden": "", "expected_tools": "search_pro_players", "note": ""},
        {"turn": "2", "input": "그 선수 최근 소식은?", "expected_traits": "", "forbidden": "", "expected_tools": "", "note": ""},
    ]}

    def test_every_turn_uses_the_same_session(self):
        seen = []

        def answer(question, session_id):
            seen.append((question, session_id))
            return {"answer": "답", "contexts": [], "trace": [{"step": "search_pro_players"}]}

        result = run_eval.evaluate_dialogue(self.DIALOGUE, answer, FakeJudge(), "eval-T1")
        self.assertEqual([s for _, s in seen], ["eval-T1", "eval-T1"])
        self.assertEqual([q for q, _ in seen], ["정현 선수 키가 몇이야?", "그 선수 최근 소식은?"])
        self.assertTrue(result["passed"])
        self.assertEqual([t["id"] for t in result["turns"]], ["T1-1", "T1-2"])

    def test_dialogue_fails_when_one_turn_fails(self):
        def answer(question, session_id):
            return {"answer": "답", "contexts": [], "trace": []}  # 첫 물음에서 불러야 할 도구를 안 부름

        result = run_eval.evaluate_dialogue(self.DIALOGUE, answer, FakeJudge(), "eval-T1")
        self.assertFalse(result["passed"])
        self.assertEqual([t["passed"] for t in result["turns"]], [False, True])

    def test_report_has_a_separate_dialogue_section(self):
        import tempfile
        from pathlib import Path
        from unittest import mock

        def answer(question, session_id):
            return {"answer": "답", "contexts": [], "trace": [{"step": "search_pro_players"}]}

        dialogue = run_eval.evaluate_dialogue(self.DIALOGUE, answer, FakeJudge(), "eval-T1")
        summary = {"total": 0, "passed": 0, "tools_ok": 0, "by_category": {}, "avg_seconds": 0}
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(run_eval, "EVAL_DIR", Path(folder)):
            text = run_eval.write_report(9, [], summary, "data/posts", None, [dialogue]).read_text(encoding="utf-8")
        self.assertIn("## 이어 묻기 (대화 문항)", text)
        self.assertIn("통과한 대화: **1 / 1**", text)
        self.assertIn("| T1 | 2 | 그 선수 최근 소식은? | 통과 |", text)


if __name__ == "__main__":
    unittest.main()
