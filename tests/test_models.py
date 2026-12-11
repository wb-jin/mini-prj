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
            self.assertIn("from .models import chat_model", source, name)
            self.assertNotIn("ChatBedrockConverse(", source, name)


if __name__ == "__main__":
    unittest.main()
