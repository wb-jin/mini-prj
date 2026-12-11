"""도구 시험.

SERVICE.md 3절 "도구": 도구는 아홉 개이고, 검색 도구는 받은 조건을 검색에 넘긴다.
여기서는 가짜 검색 함수를 넣어 도구의 이름과 배선만 봅니다. 모델은 부르지 않습니다.
"""

import re
import unittest
from pathlib import Path

from src.tools import ContextCollector, make_tools

SERVICE_MD = Path(__file__).resolve().parent.parent / "SERVICE.md"


def tool_names_in_service_md() -> set[str]:
    """SERVICE.md 의 도구 표에서 도구 이름을 뽑습니다."""
    names: set[str] = set()
    in_tools = False
    for line in SERVICE_MD.read_text(encoding="utf-8").splitlines():
        if line.startswith("### "):
            in_tools = line.strip() == "### 도구"
        elif in_tools:
            match = re.match(r"\| `([a-z_]+)` \|", line)
            if match:
                names.add(match.group(1))
    return names


class ToolsTest(unittest.TestCase):
    def setUp(self):
        self.calls: list[tuple] = []
        self.collector = ContextCollector()

        def fake_search(category, query, filters):
            self.calls.append((category, query, list(filters)))
            return [{"doc_id": f"{category}#가", "title": "가", "group": "", "tags": "", "text": "가 본문", "links": ["http://example.com/a"], "score": 0.1}]

        self.tools = {tool.name: tool for tool in make_tools(fake_search, self.collector)}

    def test_tool_names_match_service_md(self):
        documented = tool_names_in_service_md()
        self.assertEqual(len(documented), 9)
        self.assertEqual(set(self.tools), documented)

    def test_news_tool_passes_date_as_filter(self):
        self.tools["search_news"].invoke({"query": "테니스", "date": "2026-12-10"})
        self.assertEqual(self.calls, [("news", "테니스", ["2026-12-10"])])

    def test_empty_filters_are_not_passed(self):
        self.tools["search_courts"].invoke({"query": "테니스장", "area": "하남시", "indoor": ""})
        self.assertEqual(self.calls, [("courts", "테니스장", ["하남시"])])

    def test_found_text_is_collected_once(self):
        self.tools["search_lessons"].invoke({"query": "레슨"})
        self.tools["search_lessons"].invoke({"query": "레슨 다시"})
        # 같은 글을 두 번 찾아와도 근거 글 통에는 한 번만 들어갑니다.
        self.assertEqual([c["doc_id"] for c in self.collector.contexts], ["lessons#가"])

    def test_notice_is_added_when_conditions_matched_nothing(self):
        # 조건에 맞는 글이 없어 조건 없이 찾은 글이면, 결과 맨 위에 안내 한 줄이 붙습니다.
        def unmatched_search(category, query, filters):
            return [{"doc_id": "news#어제", "title": "어제 기사", "group": "", "tags": "2026-12-09", "text": "어제 기사 본문", "links": [], "score": 0.1, "matched": False}]

        tools = {tool.name: tool for tool in make_tools(unmatched_search, ContextCollector())}
        text = tools["search_news"].invoke({"query": "테니스", "date": "2026-12-10"})
        self.assertTrue(text.startswith("[안내] 조건(2026-12-10)에 맞는 글이 없습니다."))
        self.assertIn("어제 기사 본문", text)

    def test_no_notice_when_conditions_matched(self):
        text = self.tools["search_news"].invoke({"query": "테니스", "date": "2026-12-10"})
        self.assertNotIn("[안내]", text)

    def test_result_text_names_the_source(self):
        text = self.tools["search_lessons"].invoke({"query": "레슨"})
        self.assertIn("테니스 정보 도우미 DB · 테니스 레슨 · 가", text)
        self.assertIn("원문 링크: http://example.com/a", text)


class NewsRecencyTest(unittest.TestCase):
    """뉴스 도구: 최근 날짜부터 답하고, 요일은 코드가 계산해 적습니다."""

    @staticmethod
    def hit(day, title, matched=True):
        return {"doc_id": f"news/{day}/tennis_news.md#{day}#{title}", "title": title, "text": f"[{title}] 게시 시각: {day} 10:00",
                "links": [f"https://example.com/{title}"], "matched": matched}

    def tool(self, search_fn):
        from datetime import date

        from src.tools import ContextCollector, make_tools

        self.collector = ContextCollector()
        tools = make_tools(search_fn, self.collector, today_fn=lambda: date(2026, 12, 10))
        return next(tool for tool in tools if tool.name == "search_news")

    def test_results_are_ordered_newest_first(self):
        hits = [self.hit("2026-12-05", "닷새"), self.hit("2026-12-09", "어제"), self.hit("2026-12-07", "사흘 전")]
        text = self.tool(lambda category, query, filters: hits).invoke({"query": "이알라"})
        self.assertLess(text.index("어제"), text.index("사흘 전"))
        self.assertLess(text.index("사흘 전"), text.index("닷새"))

    def test_weekday_comes_from_code(self):
        # 2026년 12월 7일은 월요일입니다. 모델이 요일을 지어내지 않도록 도구 결과에 적어 줍니다.
        text = self.tool(lambda category, query, filters: [self.hit("2026-12-07", "기사")]).invoke({"query": "소식"})
        self.assertIn("게시 날짜: 2026-12-07 (월요일)", text)

    def test_recent_days_looks_at_the_latest_dates_first(self):
        asked = []

        def search(category, query, filters):
            asked.append(filters)
            day = filters[0]
            if day == "2026-12-10":
                return [self.hit(day, f"오늘 {n}") for n in range(5)]
            if day == "2026-12-09":
                return []  # 그 날짜에 기사가 없는 날
            return [self.hit(day, f"{day} 기사 {n}") for n in range(4)]

        text = self.tool(search).invoke({"query": "테니스 소식", "recent_days": 7})
        # 오늘부터 하루씩 거슬러 올라가며 찾고, 충분히 모이면 멈춥니다.
        self.assertEqual(asked[:3], [["2026-12-10"], ["2026-12-09"], ["2026-12-08"]])
        self.assertLess(len(asked), 7)
        # 한 날짜에서 세 건까지만 가져오고, 맨 앞은 가장 최근 날짜의 기사입니다.
        self.assertIn("오늘 2", text)
        self.assertNotIn("오늘 3", text)
        self.assertLess(text.index("오늘 0"), text.index("2026-12-08 기사 0"))
        self.assertLessEqual(len(self.collector.contexts), 8)

    def test_recent_days_ignores_results_that_do_not_match_the_date(self):
        # 그 날짜의 기사가 없어서 조건 없이 찾아온 글은 그 날짜 기사로 치지 않습니다.
        def search(category, query, filters):
            if filters:
                return [self.hit("2026-11-01", "예전 기사", matched=False)]
            return [self.hit("2026-11-01", "예전 기사")]

        text = self.tool(search).invoke({"query": "테니스 소식", "recent_days": 3})
        self.assertIn("예전 기사", text)
        self.assertIn("게시 날짜: 2026-11-01", text)

    def test_recent_days_keeps_only_articles_about_the_asked_subject(self):
        # 선수 이름으로 물으면, 그 날짜의 아무 기사가 아니라 이름이 제목에 나온 기사만 돌려줍니다.
        def search(category, query, filters):
            day = filters[0]
            if day == "2026-12-10":
                return [self.hit(day, "호주오픈 결장자 명단"), self.hit(day, "복식 상금 축소")]
            if day == "2026-12-08":
                return [self.hit(day, "이알라 아부다비 오픈 출전"), self.hit(day, "주니어 대회 개막")]
            if day == "2026-12-06":
                return [self.hit(day, "이알라 시즌 결산")]
            return []

        text = self.tool(search).invoke({"query": "이알라 최근 소식", "recent_days": 7})
        self.assertIn("이알라 아부다비 오픈 출전", text)
        self.assertIn("이알라 시즌 결산", text)
        self.assertNotIn("호주오픈 결장자 명단", text)
        self.assertNotIn("주니어 대회 개막", text)
        self.assertLess(text.index("아부다비"), text.index("시즌 결산"))

    def test_recent_days_falls_back_when_the_subject_has_no_recent_article(self):
        # 그 기간에 그 대상의 기사가 없으면 날짜 조건 없이 찾아 최근 순으로 돌려줍니다.
        def search(category, query, filters):
            if filters:
                return [self.hit(filters[0], "복식 상금 축소")]
            return [self.hit("2026-11-20", "데이비스컵 8강 대진"), self.hit("2026-11-27", "데이비스컵 이탈리아전 결과")]

        text = self.tool(search).invoke({"query": "데이비스컵", "recent_days": 7})
        self.assertNotIn("복식 상금 축소", text)
        self.assertLess(text.index("이탈리아전 결과"), text.index("8강 대진"))

    def test_general_words_do_not_count_as_a_subject(self):
        from src.tools import topic_words

        self.assertEqual(topic_words("최근 테니스 대회 소식"), [])
        self.assertEqual(topic_words("이알라 최근 소식"), ["이알라"])

    def test_source_text_kept_for_the_answer_matches_what_the_model_saw(self):
        # 모델에게 알려 준 요일이 근거 글에도 남아야, 답의 요일이 근거 없는 말이 되지 않습니다.
        text = self.tool(lambda category, query, filters: [self.hit("2026-12-07", "기사")]).invoke({"query": "소식"})
        kept = self.collector.contexts[0]["text"]
        self.assertIn("게시 날짜: 2026-12-07 (월요일)", kept)
        self.assertIn(kept, text)

    def test_specific_date_is_used_as_before(self):
        asked = []

        def search(category, query, filters):
            asked.append(filters)
            return [self.hit("2026-12-09", "기사")]

        self.tool(search).invoke({"query": "소식", "date": "2026-12-09", "recent_days": 7})
        self.assertEqual(asked, [["2026-12-09"]])


if __name__ == "__main__":
    unittest.main()
