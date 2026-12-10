"""뉴스 수집기 시험.

CLAUDE.md "자료 규칙": 기사는 게시된 날짜의 파일 하나에만 들어간다. 같은 기사는 한 번만 적는다.
기관이나 지역 단체의 내부 친선 대회 기사는 뺀다. 사람이 직접 넣은 소식은 지워지지 않는다.
하루 기사가 200줄을 넘으면 같은 날짜 폴더에 이어지는 파일로 적는다.

실제 뉴스 검색은 하지 않습니다. 가짜 검색 함수와 임시 폴더를 씁니다.
"""

import contextlib
import io
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

from src import collect as collector
from src.collect import MAX_LINES, PINNED_HEADING, is_repeat, is_wanted, title_words, write_day

NOW = datetime(2026, 12, 10, 12, 0).astimezone()


def hit(title: str, published: datetime, n: int = 0) -> dict:
    return {"title": title, "source": "가 신문", "url": f"http://example.com/{abs(hash(title))}-{n}", "published": published}


def run_collect(news_dir: Path, hits: list[dict]) -> list[str]:
    """가짜 검색 결과로 수집기를 한 번 돌립니다. 화면 출력은 숨깁니다."""
    with contextlib.redirect_stdout(io.StringIO()):
        return collector.collect(search_fn=lambda query: list(hits), now=NOW, news_dir=news_dir)


def titles_in(path: Path) -> list[str]:
    return [line[4:] for line in path.read_text(encoding="utf-8").splitlines() if line.startswith("### ")]


class FilterTest(unittest.TestCase):
    def test_tennis_articles_pass(self):
        for title in ("권순우, 호주오픈 본선 진출", "서울 테니스장 새 단장", "ATP 파이널스 대진 발표"):
            with self.subTest(title=title):
                self.assertTrue(is_wanted(title))

    def test_other_topics_are_dropped(self):
        for title in ("매킬로이, 2027년 라이더 컵 뒤 장기 휴식 예고", "NBA 유럽 리그 2027년 가을 출범 추진"):
            with self.subTest(title=title):
                self.assertFalse(is_wanted(title))

    def test_internal_events_and_promotions_are_dropped(self):
        for title in (
            "동삼혁신지구 해양클러스터, 첫 기관장 협의회장배 테니스대회 개최",
            "해양클러스터, 제1회 테니스대회 성료",
            "○○군수배 테니스 대회 열려",
            "지앤디씨, 스크린 테니스 브랜드 모바일 앱 출시",
            "테니스 엘보 치료 가능성 확인",
        ):
            with self.subTest(title=title):
                self.assertFalse(is_wanted(title))

    def test_same_story_with_slightly_different_title_is_repeat(self):
        taken = [title_words("스포츠토토 휠체어테니스팀, 광주서 테니스 대회 개최")]
        self.assertTrue(is_repeat("스포츠토토 휠체어테니스팀, 광주서 테니스 대회 개최 성황", taken))
        self.assertFalse(is_repeat("권순우, 호주오픈 본선 진출", taken))


class CollectTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.news = Path(self._tmp.name) / "news"
        # 시험 중에 실제 뉴스 검색 주소로 요청이 나가면 바로 실패하게 합니다.
        patcher = mock.patch("urllib.request.urlopen", side_effect=AssertionError("시험 중 네트워크 호출"))
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        self._tmp.cleanup()

    def test_article_goes_only_to_its_publication_date(self):
        hits = [
            hit("권순우, 호주오픈 본선 진출", NOW - timedelta(hours=3)),             # 12월 10일
            hit("알카라스, ATP 파이널스 정상", NOW - timedelta(days=1, hours=2)),      # 12월 9일
            hit("서울 테니스장 새 단장 마쳐", NOW - timedelta(days=2, hours=1)),       # 12월 8일
        ]
        changed = run_collect(self.news, hits)
        self.assertEqual(sorted(changed), ["2026-12-08", "2026-12-09", "2026-12-10"])
        self.assertEqual(titles_in(self.news / "2026-12-10" / "tennis_news.md"), ["권순우, 호주오픈 본선 진출"])
        self.assertEqual(titles_in(self.news / "2026-12-09" / "tennis_news.md"), ["알카라스, ATP 파이널스 정상"])
        self.assertEqual(titles_in(self.news / "2026-12-08" / "tennis_news.md"), ["서울 테니스장 새 단장 마쳐"])

    def test_no_title_appears_twice_across_files(self):
        # 검색어 여러 개가 같은 기사를 돌려줘도 한 번만 적습니다.
        hits = [hit("권순우, 호주오픈 본선 진출", NOW - timedelta(hours=3), n) for n in range(3)]
        run_collect(self.news, hits)
        all_titles = [t for path in self.news.glob("*/tennis_news*.md") for t in titles_in(path)]
        self.assertEqual(all_titles, ["권순우, 호주오픈 본선 진출"])

    def test_running_again_adds_nothing(self):
        hits = [hit("권순우, 호주오픈 본선 진출", NOW - timedelta(hours=3))]
        run_collect(self.news, hits)
        before = (self.news / "2026-12-10" / "tennis_news.md").read_text(encoding="utf-8")
        changed = run_collect(self.news, hits)
        self.assertEqual(changed, [])
        self.assertEqual((self.news / "2026-12-10" / "tennis_news.md").read_text(encoding="utf-8"), before)

    def test_old_and_unwanted_articles_are_left_out(self):
        hits = [
            hit("권순우, 호주오픈 본선 진출", NOW - timedelta(days=10)),           # 너무 오래됨
            hit("○○군수배 테니스 대회 열려", NOW - timedelta(hours=2)),           # 내부 대회
        ]
        run_collect(self.news, hits)
        self.assertEqual(list(self.news.glob("*/tennis_news*.md")), [])

    def test_pinned_section_survives(self):
        folder = self.news / "2026-12-09"
        folder.mkdir(parents=True)
        (folder / "tennis_news.md").write_text(
            "\n".join(["# 테니스 소식 2026-12-09", "", PINNED_HEADING, "", "### 직접 넣은 소식", "- 게시 시각: 2026-11-24", "- 원문 링크: http://example.com/pinned", ""]),
            encoding="utf-8",
        )
        run_collect(self.news, [hit("알카라스, ATP 파이널스 정상", NOW - timedelta(days=1, hours=2))])
        text = (folder / "tennis_news.md").read_text(encoding="utf-8")
        self.assertIn(PINNED_HEADING, text)
        self.assertIn("### 직접 넣은 소식", text)
        self.assertIn("### 알카라스, ATP 파이널스 정상", text)
        # 직접 넣은 소식이 새 기사보다 위에 있습니다.
        self.assertLess(text.index("직접 넣은 소식"), text.index("알카라스"))

    def test_newest_article_comes_first(self):
        hits = [hit("테니스 아침 소식 가나", NOW - timedelta(hours=5)), hit("테니스 점심 소식 다라", NOW - timedelta(hours=1))]
        run_collect(self.news, hits)
        self.assertEqual(titles_in(self.news / "2026-12-10" / "tennis_news.md"), ["테니스 점심 소식 다라", "테니스 아침 소식 가나"])

    def test_long_day_is_split_into_files_under_the_line_limit(self):
        day = "2026-12-10"
        base = datetime(2026, 12, 10, 0, 0).astimezone()
        items = [hit(f"테니스 소식{i} 가나{i} 다라{i}", base + timedelta(minutes=i)) for i in range(40)]
        write_day(self.news, day, items, [])
        files = sorted((self.news / day).glob("tennis_news*.md"))
        self.assertEqual([f.name for f in files], ["tennis_news.md", "tennis_news_2.md"])
        for path in files:
            self.assertLessEqual(len(path.read_text(encoding="utf-8").splitlines()), MAX_LINES)
        # 나뉘어도 기사는 하나도 빠지지 않습니다.
        self.assertEqual(sum(len(titles_in(f)) for f in files), 40)


class RefreshIndexTest(unittest.TestCase):
    """수집 뒤 색인 갱신이 실패해도 수집 자체는 멈추지 않는지 봅니다."""

    def test_reports_what_was_added(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertTrue(collector.refresh_index(refresh_fn=lambda: (3, 1)))
        self.assertIn("뉴스 3건 넣음, 1건 뺌", out.getvalue())

    def test_failure_is_reported_but_not_raised(self):
        def broken():
            raise RuntimeError("자격 증명 없음")

        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertFalse(collector.refresh_index(refresh_fn=broken))
        self.assertIn("색인 갱신 실패", out.getvalue())
        self.assertIn("python -m src.retriever", out.getvalue())


if __name__ == "__main__":
    unittest.main()
