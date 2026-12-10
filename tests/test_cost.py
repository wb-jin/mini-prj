"""비용 계산 시험.

SERVICE.md 3절 "데이터": 비용 계산 도구는 가격표로 평균을 낸다. 모델이 직접 계산하지 않는다.

실제 가격표는 내용이 바뀌므로, 시험 안에서 작은 가격표를 임시 폴더에 만들어 씁니다.
기대 값은 모두 손으로 계산한 값입니다.
"""

import tempfile
import unittest
from pathlib import Path

from src.cost import estimate_start_cost, format_estimate, lesson_cost, racket_cost, shoe_cost

LESSONS = """place,area,type,format,lesson_minutes,ball_machine_minutes,when,sessions,price,basis
가 아카데미,송파구,사설,1:1,30,0,전체,4,200000,시험용
나 아카데미,하남시,사설,1:1,20,10,전체,4,240000,시험용
다 아카데미,송파구,사설,2:1,30,0,전체,4,160000,시험용
라 공공 테니스장,송파구,공공,1:1,30,0,전체,7,210000,시험용
"""

RACKETS = """brand,model,level,head_size,weight_g,list_price,sale_price,shop,url,basis
가,입문 A,입문용,,265,200000,,가게,http://example.com/a,시험용
가,입문 B,입문용,,270,300000,250000,가게,http://example.com/b,시험용
가,선수 C,상급자용,,305,400000,,가게,http://example.com/c,시험용
"""

SHOES = """brand,model,court_type,gender,list_price,sale_price,shop,url,basis
가,신발 A,올코트,남성,100000,,가게,http://example.com/a,시험용
가,신발 B,클레이,여성,200000,150000,가게,http://example.com/b,시험용
"""


class CostTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        (self.dir / "lesson_prices.csv").write_text(LESSONS, encoding="utf-8")
        (self.dir / "racket_prices.csv").write_text(RACKETS, encoding="utf-8")
        (self.dir / "shoe_prices.csv").write_text(SHOES, encoding="utf-8")

    def tearDown(self):
        self._tmp.cleanup()

    def test_lesson_cost_one_on_one(self):
        # 사설 1:1 두 곳: 200,000/4 = 50,000원, 240,000/4 = 60,000원. 공공 테니스장은 빼고 계산합니다.
        result = lesson_cost("1:1", price_dir=self.dir)
        self.assertEqual(result["count"], 2)
        self.assertEqual(result["places"], 2)
        self.assertEqual(result["mean"], 55000)
        self.assertEqual(result["min"], 50000)
        self.assertEqual(result["max"], 60000)

    def test_lesson_cost_does_not_mix_formats(self):
        # 2:1 은 한 곳뿐: 160,000/4 = 40,000원. 1:1 가격이 섞이면 안 됩니다.
        result = lesson_cost("2:1", price_dir=self.dir)
        self.assertEqual(result["count"], 1)
        self.assertEqual(result["mean"], 40000)

    def test_lesson_cost_by_minutes(self):
        result = lesson_cost("1:1", minutes=20, price_dir=self.dir)
        self.assertEqual(result["count"], 1)
        self.assertEqual(result["mean"], 60000)

    def test_racket_cost_uses_sale_price_and_level(self):
        # 입문용 두 종: 200,000원(정가), 250,000원(할인가). 상급자용은 뺍니다.
        result = racket_cost("입문용", self.dir)
        self.assertEqual(result["count"], 2)
        self.assertEqual(result["mean"], 225000)
        self.assertEqual(result["min"], 200000)
        self.assertEqual(result["max"], 250000)

    def test_shoe_cost_uses_sale_price(self):
        # 100,000원(정가), 150,000원(할인가)
        result = shoe_cost(self.dir)
        self.assertEqual(result["count"], 2)
        self.assertEqual(result["mean"], 125000)

    def test_estimate_total_is_sum_of_parts(self):
        # 주 2회 3개월 = 4주 × 2회 × 3개월 = 24회. 레슨 55,000 × 24 = 1,320,000원.
        result = estimate_start_cost("1:1", 2, 3, price_dir=self.dir)
        means = [part["mean"] for part in result["parts"]]
        self.assertEqual(means, [1320000, 225000, 125000])
        self.assertEqual(result["total_mean"], 1670000)
        self.assertEqual(result["total_min"], 50000 * 24 + 200000 + 100000)
        self.assertEqual(result["total_max"], 60000 * 24 + 250000 + 150000)

    def test_estimate_limits_strange_inputs(self):
        # 주 9회는 5회로, 0개월은 1개월로 맞춥니다. 4주 × 5회 × 1개월 = 20회.
        result = estimate_start_cost("1:1", 9, 0, price_dir=self.dir)
        self.assertIn("모두 20회", result["parts"][0]["item"])

    def test_two_to_one_lesson_says_the_price_is_per_person(self):
        # 2:1 레슨 금액은 한 사람이 내는 금액입니다. 계산 결과 글에 그 말이 들어가야 답에서 빠지지 않습니다.
        two = estimate_start_cost("2:1", 2, 3, price_dir=self.dir)
        self.assertIn("한 사람당 금액", two["parts"][0]["item"])
        self.assertIn("한 사람당 금액", format_estimate(two))
        one = estimate_start_cost("1:1", 2, 3, price_dir=self.dir)
        self.assertNotIn("한 사람당", format_estimate(one))

    def test_missing_price_tables_give_empty_result(self):
        with tempfile.TemporaryDirectory() as empty:
            self.assertIsNone(lesson_cost("1:1", price_dir=Path(empty)))
            result = estimate_start_cost(price_dir=Path(empty))
            self.assertEqual(result["parts"], [])
            self.assertEqual(result["total_mean"], 0)
            self.assertIn("계산하지 못했습니다", format_estimate(result))

    def test_format_shows_numbers_with_commas(self):
        text = format_estimate(estimate_start_cost("1:1", 1, 1, price_dir=self.dir))
        # 레슨 55,000 × 4 = 220,000원, 합계 220,000 + 225,000 + 125,000 = 570,000원
        self.assertIn("220,000원", text)
        self.assertIn("합계: 평균 570,000원", text)


if __name__ == "__main__":
    unittest.main()
