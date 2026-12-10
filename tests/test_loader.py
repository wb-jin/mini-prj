"""자료 읽기 시험.

CLAUDE.md "자료 규칙": 글은 "구역(##) > 항목(###)" 구조이고 항목 하나가 검색 단위다.
항목마다 "- 분류:" 줄이 꼬리표가 되고, "- 원문 링크:" 줄이 링크가 된다.
선수 파일 두 개만 선수가 "##"이다. 뉴스는 data/news/날짜/ 아래에서 함께 읽는다.
"""

import tempfile
import unittest
from pathlib import Path

from src.loader import load_items, parse_file

LESSONS_MD = """# 테니스 레슨

> 검토 전 초안

## 송파구

### 가 아카데미
- 분류: 송파구 · 실내 · 사설
- 수강료: 1:1 레슨 주 1회 200,000원
- 원문 링크: http://example.com/a
- 원문 링크: http://example.com/a2

### 나 아카데미
- 분류: 송파구 · 실외
- 위치: 송파구 어딘가

---

## 하남시

### 다 아카데미
- 분류: 하남시 · 실내
- 원문 링크: http://example.com/c
"""

PLAYERS_MD = """# 국내 남자 선수

## 가 선수
- 분류: 국내 남자

### 최근 소식
- 지난주 대회에서 우승

### 프로필
- 키 180cm

## 나 선수

### 대회 안내
- 내년 대회 일정
"""

NEWS_MD = """# 테니스 소식 2026-12-10

> 2026-12-10에 게시된 테니스 뉴스입니다.

## 2026-12-10

### 가 선수 우승
- 분류: 최근 소식 · 2026년 · 2026-12-10
- 게시 시각: 2026-12-10 08:00
- 매체: 가 신문
- 원문 링크: http://example.com/news1
"""


class LoaderTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.posts = self.root / "posts"
        self.posts.mkdir()

    def tearDown(self):
        self._tmp.cleanup()

    def write(self, name: str, text: str, folder: Path | None = None) -> Path:
        path = (folder or self.posts) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def test_one_heading_is_one_item(self):
        items = parse_file(self.write("lessons.md", LESSONS_MD))
        self.assertEqual([item.title for item in items], ["가 아카데미", "나 아카데미", "다 아카데미"])
        self.assertEqual({item.category for item in items}, {"lessons"})

    def test_group_tags_and_links(self):
        first, second, third = parse_file(self.write("lessons.md", LESSONS_MD))
        self.assertEqual(first.group, "송파구")
        self.assertEqual(third.group, "하남시")
        self.assertEqual(first.tags, "송파구 · 실내 · 사설")
        self.assertEqual(first.links, ["http://example.com/a", "http://example.com/a2"])
        self.assertEqual(second.links, [])
        self.assertEqual(first.doc_id, "lessons.md#송파구#가 아카데미")

    def test_text_has_heading_but_not_file_title(self):
        first = parse_file(self.write("lessons.md", LESSONS_MD))[0]
        # 본문 머리에 분야, 구역, 제목이 붙습니다. 파일 제목과 안내 인용문은 본문에 넣지 않습니다.
        self.assertTrue(first.text.startswith("[테니스 레슨 > 송파구 > 가 아카데미]"))
        self.assertIn("200,000원", first.text)
        self.assertNotIn("검토 전 초안", first.text)

    def test_player_file_uses_second_level_heading(self):
        items = parse_file(self.write("pro_players.md", PLAYERS_MD))
        # 선수 파일은 "## 선수 이름"이 항목 하나이고, 그 아래 "###"는 본문에 들어갑니다.
        self.assertEqual([item.title for item in items], ["가 선수", "나 선수"])
        self.assertIn("최근 소식", items[0].text)
        self.assertIn("키 180cm", items[0].text)
        self.assertEqual(items[0].category, "pro_players")

    def test_unregistered_file_is_skipped(self):
        self.assertEqual(parse_file(self.write("memo.md", LESSONS_MD)), [])

    def test_load_items_reads_news_folder_next_to_data_folder(self):
        self.write("lessons.md", LESSONS_MD)
        self.write("tennis_news.md", NEWS_MD, self.root / "news" / "2026-12-10")
        # 이어지는 뉴스 파일도 같은 규칙으로 읽습니다.
        self.write("tennis_news_2.md", NEWS_MD.replace("가 선수 우승", "나 선수 준우승"), self.root / "news" / "2026-12-10")
        items = load_items(self.posts)
        news = [item for item in items if item.category == "news"]
        self.assertEqual(len(items), 5)
        self.assertEqual(len(news), 2)
        self.assertTrue(all(item.doc_id.startswith("news/2026-12-10/") for item in news))
        self.assertEqual(news[0].tags, "최근 소식 · 2026년 · 2026-12-10")

    def test_empty_folder_gives_no_items(self):
        self.assertEqual(load_items(self.posts), [])


if __name__ == "__main__":
    unittest.main()
