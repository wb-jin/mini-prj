"""도구 시험.

SERVICE.md 3절 "도구": 도구는 열 개이고, 검색 도구는 받은 조건을 검색에 넘긴다.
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

        self.tools = {tool.name: tool for tool in make_tools(fake_search, self.collector, web_search_fn=lambda query: [])}

    def test_tool_names_match_service_md(self):
        documented = tool_names_in_service_md()
        self.assertEqual(len(documented), 10)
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

        tools = {tool.name: tool for tool in make_tools(unmatched_search, ContextCollector(), web_search_fn=lambda query: [])}
        text = tools["search_news"].invoke({"query": "테니스", "date": "2026-12-10"})
        self.assertTrue(text.startswith("[안내] 조건(2026-12-10)에 맞는 글이 없습니다."))
        self.assertIn("어제 기사 본문", text)

    def test_no_notice_when_conditions_matched(self):
        text = self.tools["search_news"].invoke({"query": "테니스", "date": "2026-12-10"})
        self.assertNotIn("[안내]", text)

    def test_result_text_names_the_source(self):
        text = self.tools["search_lessons"].invoke({"query": "레슨"})
        self.assertIn("모아 둔 글 · 테니스 레슨 · 가", text)
        self.assertIn("원문 링크: http://example.com/a", text)


if __name__ == "__main__":
    unittest.main()
