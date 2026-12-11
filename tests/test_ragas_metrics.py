"""RAGAS 채점 보조 코드 시험. 모델을 부르지 않습니다."""

import unittest

from evaluation import run_ragas


class CoverageScoreTest(unittest.TestCase):
    def test_score_is_the_share_of_reference_claims_found_in_the_answer(self):
        self.assertEqual(run_ragas.coverage_score([True, True, False, True]), 0.75)
        self.assertEqual(run_ragas.coverage_score([True]), 1.0)
        self.assertEqual(run_ragas.coverage_score([False, False]), 0.0)

    def test_no_claims_means_not_scored(self):
        self.assertIsNone(run_ragas.coverage_score([]))


class MetricKeyTest(unittest.TestCase):
    def test_settings_added_to_the_name_are_dropped(self):
        self.assertEqual(run_ragas.metric_key("reference_coverage(mode=f1)"), "reference_coverage")
        self.assertEqual(run_ragas.metric_key("factual_correctness(mode=recall)"), "factual_correctness")
        self.assertEqual(run_ragas.metric_key("llm_context_precision_with_reference"), "context_precision")
        self.assertEqual(run_ragas.metric_key("faithfulness"), "faithfulness")
        self.assertEqual(run_ragas.metric_key("answer_relevancy_en"), "answer_relevancy_en")


class MetricListTest(unittest.TestCase):
    def test_report_shows_five_metrics_and_two_for_comparison(self):
        self.assertEqual(run_ragas.METRICS, ["context_recall", "context_precision", "faithfulness", "answer_relevancy", "reference_coverage"])
        self.assertEqual(run_ragas.EXTRA_METRICS, ["answer_relevancy_en", "factual_correctness"])

    def test_coverage_metric_checks_the_reference_against_the_answer(self):
        import asyncio
        from types import SimpleNamespace

        metric = run_ragas.coverage_metric()
        self.assertEqual(metric.name, "reference_coverage")
        self.assertIn("Korean", metric.claim_decomposition_prompt.instruction)
        seen = {}

        async def fake_decompose(text, callbacks):
            seen["decomposed"] = text
            return ["주소는 효령로 320이다", "장소는 1층이다"]

        async def fake_verify(premise, hypothesis_list, callbacks):
            seen["premise"] = premise
            return [True, False]

        metric.decompose_claims = fake_decompose
        metric.verify_claims = fake_verify
        sample = SimpleNamespace(reference="정답 예시", response="챗봇의 답")
        score = asyncio.run(metric._single_turn_ascore(sample, None))
        # 정답 예시에서 주장을 뽑고, 그 주장이 답에 들어 있는지를 봅니다. 방향이 거꾸로 되면 안 됩니다.
        self.assertEqual(seen["decomposed"], "정답 예시")
        self.assertEqual(seen["premise"], "챗봇의 답")
        self.assertEqual(score, 0.5)


if __name__ == "__main__":
    unittest.main()
