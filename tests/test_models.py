"""모델 설정 시험. 실제 모델은 부르지 않습니다."""

import unittest

from src import models


class BedrockConfigTest(unittest.TestCase):
    def test_retries_and_timeouts_are_set(self):
        config = models.bedrock_config()
        # 호출이 잠깐 막히면 다시 시도하고, 응답이 없으면 끝없이 기다리지 않습니다.
        self.assertEqual(config.retries["max_attempts"], models.MAX_ATTEMPTS)
        self.assertEqual(config.retries["mode"], "standard")
        self.assertGreaterEqual(models.MAX_ATTEMPTS, 3)
        self.assertEqual(config.read_timeout, models.READ_TIMEOUT_SECONDS)
        self.assertLessEqual(config.read_timeout, 120)
        self.assertEqual(config.connect_timeout, models.CONNECT_TIMEOUT_SECONDS)

    def test_all_three_places_use_the_shared_model(self):
        from pathlib import Path

        for name in ("agent.py", "grounding.py", "guards.py"):
            source = (Path(models.__file__).parent / name).read_text(encoding="utf-8")
            self.assertIn("chat_model", source, name)
            self.assertIn("from .models import", source, name)
            self.assertNotIn("ChatBedrockConverse(", source, name)


class GroundingModelTest(unittest.TestCase):
    def test_grounding_uses_the_small_model_by_default(self):
        self.assertIn("haiku", models.HAIKU_MODEL_ID)
        self.assertIn(models.GROUNDING_MODEL_ID, (models.HAIKU_MODEL_ID, __import__("os").environ.get("TENNIS_GROUNDING_MODEL")))

    def test_grounding_falls_back_to_the_answer_model_when_the_small_one_fails(self):
        from unittest import mock

        from src import grounding

        class Broken:
            def with_structured_output(self, schema):
                raise RuntimeError("AccessDenied")

        class Working:
            def with_structured_output(self, schema):
                from langchain_core.runnables import RunnableLambda

                return RunnableLambda(lambda _: grounding.GroundingVerdict(answerable=False, missing="혈액형", reason="글에 없음"))

        contexts = [{"doc_id": "a", "text": "권순우 프로필"}]
        with mock.patch.object(grounding, "_default_llm", lambda: Broken()), mock.patch.object(grounding, "_fallback_llm", lambda: Working()):
            verdict = grounding.judge_grounding("권순우 혈액형이 뭐야?", contexts)
        self.assertFalse(verdict.answerable)  # 판정을 건너뛰지 않고 다른 모델로 판정했습니다.

        with mock.patch.object(grounding, "_default_llm", lambda: Broken()), mock.patch.object(grounding, "_fallback_llm", lambda: Broken()):
            verdict = grounding.judge_grounding("권순우 혈액형이 뭐야?", contexts)
        self.assertTrue(verdict.answerable)  # 둘 다 안 되면 예전처럼 그대로 진행합니다.
        self.assertIn("판정 실패", verdict.reason)


if __name__ == "__main__":
    unittest.main()
