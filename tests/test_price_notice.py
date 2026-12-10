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


class PerPersonNoticeTest(unittest.TestCase):
    """2:1 레슨 비용을 답할 때 한 사람당 금액이라는 안내가 빠지지 않는지 봅니다."""

    def trace(self, lesson_format):
        return [{"step": "estimate_start_cost", "input": {"lesson_format": lesson_format, "lessons_per_week": 2, "months": 3}, "output": ""}]

    def test_added_when_two_to_one_and_missing(self):
        from src.agent import PER_PERSON_NOTICE, add_per_person_notice

        answer = add_per_person_notice("레슨비는 평균 1,151,256원입니다.", self.trace("2:1"))
        self.assertTrue(answer.endswith(PER_PERSON_NOTICE))

    def test_not_added_when_already_said_or_one_to_one_or_no_cost_tool(self):
        from src.agent import add_per_person_notice

        said = "한 사람당 평균 1,151,256원입니다."
        self.assertEqual(add_per_person_notice(said, self.trace("2:1")), said)
        plain = "레슨비는 평균 1,500,000원입니다."
        self.assertEqual(add_per_person_notice(plain, self.trace("1:1")), plain)
        self.assertEqual(add_per_person_notice(plain, [{"step": "search_lessons", "input": {"query": "2:1"}, "output": ""}]), plain)
