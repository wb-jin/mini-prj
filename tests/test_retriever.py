"""검색 순서 시험.

SERVICE.md 3절: 도구는 받은 조건으로 꼬리표를 먼저 걸러 낸 뒤 그 안에서만 검색한다.
조건에 맞는 글이 하나도 없으면 조건 없이 찾고, 그 사실을 밝힌다.

실제 색인 대신 가짜 색인을 씁니다. 가짜 색인은 글마다 정해 둔 "거리"(작을수록 질문과 비슷함)
순서로 글을 돌려주므로, 모델과 임베딩을 부르지 않습니다.
"""

import unittest
from types import SimpleNamespace

from src.retriever import matches_filters, search


class FakeStore:
    """Chroma 색인 흉내. search 가 쓰는 두 가지(get, similarity_search_with_score)만 있습니다."""

    def __init__(self, docs: list[dict]):
        # docs: [{"doc_id", "category", "category_name", "group", "title", "tags", "distance"}]
        self.docs = docs
        self.queries: list[dict] = []  # 어떤 조건으로 검색이 들어왔는지 기록

    def _passes(self, meta: dict, where: dict | None) -> bool:
        if not where:
            return True
        if "$and" in where:
            return all(self._passes(meta, part) for part in where["$and"])
        for key, cond in where.items():
            if isinstance(cond, dict) and "$in" in cond:
                if meta.get(key) not in cond["$in"]:
                    return False
            elif meta.get(key) != cond:
                return False
        return True

    def get(self, where=None, include=None):
        metas = [d for d in self.docs if self._passes(d, where)]
        return {"ids": [d["doc_id"] for d in metas], "metadatas": metas}

    def similarity_search_with_score(self, query, k=4, filter=None):
        self.queries.append({"k": k, "filter": filter})
        found = sorted((d for d in self.docs if self._passes(d, filter)), key=lambda d: d["distance"])[:k]
        return [(SimpleNamespace(metadata={**d, "links": ""}, page_content=f"{d['title']} 본문"), d["distance"]) for d in found]


def doc(doc_id: str, tags: str, distance: float, category: str = "news", title: str | None = None, group: str = "") -> dict:
    return {"doc_id": doc_id, "category": category, "category_name": "시험 분야", "group": group,
            "title": title or doc_id, "tags": tags, "distance": distance}


class FilterFirstTest(unittest.TestCase):
    def test_matching_docs_are_found_even_when_least_similar(self):
        # 어제 기사 36건이 질문과 더 비슷하고(거리 0.01~0.36), 오늘 기사 4건은 가장 덜 비슷합니다(거리 0.9대).
        # 예전 방식(비슷한 36건을 먼저 뽑고 나중에 조건을 거름)으로는 오늘 기사가 한 건도 안 잡힙니다.
        docs = [doc(f"어제{i}", "최근 소식 · 2026년 · 2026-12-09", 0.01 * (i + 1)) for i in range(36)]
        docs += [doc(f"오늘{i}", "최근 소식 · 2026년 · 2026-12-10", 0.9 + 0.01 * i) for i in range(4)]
        hits = search(FakeStore(docs), "news", "테니스", ["2026-12-10"])
        self.assertEqual([h["doc_id"] for h in hits], ["오늘0", "오늘1", "오늘2", "오늘3"])
        self.assertTrue(all(h["matched"] for h in hits))

    def test_search_runs_only_inside_matching_docs(self):
        docs = [doc("가", "하남시 · 실외", 0.5, "courts"), doc("나", "송파구 · 실내", 0.1, "courts")]
        store = FakeStore(docs)
        search(store, "courts", "테니스장", ["하남시"])
        # 비슷한 글을 찾는 단계에 이미 "조건에 맞는 글 목록"이 걸려 있어야 합니다.
        self.assertEqual(store.queries[0]["filter"], {"$and": [{"category": "courts"}, {"doc_id": {"$in": ["가"]}}]})

    def test_all_conditions_must_match(self):
        docs = [
            doc("하남 실외", "하남시 · 실외 · 하드", 0.4, "courts"),
            doc("하남 실내", "하남시 · 실내", 0.1, "courts"),
            doc("송파 실외", "송파구 · 실외", 0.2, "courts"),
        ]
        hits = search(FakeStore(docs), "courts", "테니스장", ["하남", "실외"])
        self.assertEqual([h["doc_id"] for h in hits], ["하남 실외"])

    def test_spelling_differences_still_match(self):
        self.assertTrue(matches_filters({"tags": "송파구 · 실내"}, ["송파"]))
        self.assertTrue(matches_filters({"tags": "송파 · 실내"}, ["송파구"]))
        self.assertTrue(matches_filters({"tags": "2026년 · 국내"}, ["2026"]))
        self.assertTrue(matches_filters({"tags": "2026 · 국내"}, ["2026년"]))
        self.assertTrue(matches_filters({"tags": "", "category_name": "테니스 프로 > 선수 > 국내 남자"}, ["국내 남자"]))
        self.assertFalse(matches_filters({"tags": "하남시 · 실내"}, ["송파구"]))

    def test_other_categories_are_never_returned(self):
        docs = [doc("뉴스", "2026-12-10", 0.1, "news"), doc("레슨", "2026-12-10", 0.05, "lessons")]
        hits = search(FakeStore(docs), "news", "테니스", ["2026-12-10"])
        self.assertEqual([h["doc_id"] for h in hits], ["뉴스"])


class NoFilterTest(unittest.TestCase):
    def test_without_conditions_closest_docs_come_first(self):
        docs = [doc("멀다", "", 0.9), doc("가깝다", "", 0.1), doc("중간", "", 0.5)]
        store = FakeStore(docs)
        hits = search(store, "news", "소식")
        self.assertEqual([h["doc_id"] for h in hits], ["가깝다", "중간", "멀다"])
        self.assertEqual(store.queries[0]["filter"], {"category": "news"})
        self.assertTrue(all(h["matched"] for h in hits))

    def test_name_in_title_comes_before_closer_docs(self):
        # "권순우 키"를 물으면, 거리가 조금 멀어도 제목에 "권순우"가 있는 글이 앞에 옵니다.
        docs = [doc("a", "", 0.1, "pro_players", title="정현"), doc("b", "", 0.3, "pro_players", title="권순우")]
        hits = search(FakeStore(docs), "pro_players", "권순우 키")
        self.assertEqual([h["title"] for h in hits], ["권순우", "정현"])

    def test_returns_at_most_k(self):
        docs = [doc(f"글{i}", "", 0.01 * i) for i in range(20)]
        self.assertEqual(len(search(FakeStore(docs), "news", "소식", k=6)), 6)


class NothingMatchesTest(unittest.TestCase):
    def test_falls_back_and_marks_hits_as_unmatched(self):
        docs = [doc("어제1", "2026-12-09", 0.1), doc("어제2", "2026-12-09", 0.2)]
        hits = search(FakeStore(docs), "news", "테니스", ["2026-12-10"])
        # 조건에 맞는 글이 없으면 조건 없이 찾은 글을 주되, 조건에 맞아서 온 글이 아니라고 표시합니다.
        self.assertEqual([h["doc_id"] for h in hits], ["어제1", "어제2"])
        self.assertTrue(all(h["matched"] is False for h in hits))

    def test_empty_category_gives_nothing(self):
        self.assertEqual(search(FakeStore([]), "news", "테니스", ["2026-12-10"]), [])


if __name__ == "__main__":
    unittest.main()
