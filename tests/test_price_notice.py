"""금액 안내 시험.

SERVICE.md 3절 "답변 형식": 답에 금액이 들어가면
"금액은 현재 금액과 차이가 있을 수 있습니다."라고 밝힌다. 모델이 빠뜨려도 코드가 붙인다.
"""

import unittest

from src.agent import PRICE_NOTICE, add_price_notice


class PriceNoticeTest(unittest.TestCase):
    def test_notice_text_is_the_agreed_sentence(self):
        # 안내 문구 자체가 정한 문장과 같은지 봅니다.
        self.assertEqual(PRICE_NOTICE, "금액은 현재 금액과 차이가 있을 수 있습니다.")

    def test_adds_notice_when_answer_has_price(self):
        answer = "1:1 레슨은 주 1회 220,000원입니다."
        result = add_price_notice(answer)
        self.assertTrue(result.startswith(answer))
        self.assertTrue(result.endswith(PRICE_NOTICE))
        self.assertEqual(result.count(PRICE_NOTICE), 1)

    def test_keeps_answer_when_notice_already_there(self):
        answer = "대관료는 35,000원입니다.\n\n금액은 현재 금액과 차이가 있을 수 있습니다."
        self.assertEqual(add_price_notice(answer), answer)

    def test_keeps_answer_without_price(self):
        answer = "정현 선수는 1996년에 태어났습니다."
        self.assertEqual(add_price_notice(answer), answer)

    def test_recognises_man_won_style(self):
        # "22만 원", "22만원" 같은 표기도 금액으로 봅니다.
        for answer in ("레슨비는 22만 원입니다.", "레슨비는 22만원입니다."):
            with self.subTest(answer=answer):
                self.assertIn(PRICE_NOTICE, add_price_notice(answer))

    def test_year_or_count_is_not_a_price(self):
        # 연도나 횟수처럼 "원"이 붙지 않은 숫자는 금액이 아닙니다.
        answer = "2026년 대회에는 32명이 나왔습니다."
        self.assertEqual(add_price_notice(answer), answer)


if __name__ == "__main__":
    unittest.main()
