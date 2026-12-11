"""검색 순서 시험.

SERVICE.md 3절: 도구는 받은 조건으로 꼬리표를 먼저 걸러 낸 뒤 그 안에서만 검색한다.
조건에 맞는 글이 하나도 없으면 조건 없이 찾고, 그 사실을 밝힌다.

실제 색인 대신 가짜 색인을 씁니다. 가짜 색인은 글마다 정해 둔 "거리"(작을수록 질문과 비슷함)
순서로 글을 돌려주므로, 모델과 임베딩을 부르지 않습니다.
"""

import unittest
from types import SimpleNamespace

from src import retriever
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
        hits = search(store, "news", "소식", gap=None)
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


class EnsureIndexTest(unittest.TestCase):
    """색인이 비어 있을 때만 새로 만드는지 봅니다. 저장소를 새로 받은 곳에는 색인 폴더가 없습니다."""

    class Store:
        def __init__(self, size):
            self._collection = self
            self.size = size

        def count(self):
            return self.size

    def test_builds_when_index_is_empty(self):
        built = []

        def builder(embeddings=None, reset=True):
            built.append(reset)  # 열려 있는 색인 폴더를 지우지 않도록 reset=False 로 불러야 합니다.
            return self.Store(5), 5

        store = retriever.ensure_index(opener=lambda embeddings: self.Store(0), builder=builder)
        self.assertEqual(built, [False])
        self.assertEqual(retriever.index_size(store), 5)

    def test_does_not_rebuild_when_index_exists(self):
        def builder(embeddings=None, reset=True):
            raise AssertionError("이미 있는 색인을 다시 만들면 안 됩니다")

        store = retriever.ensure_index(opener=lambda embeddings: self.Store(447), builder=builder)
        self.assertEqual(retriever.index_size(store), 447)


class RefreshNewsIndexTest(unittest.TestCase):
    """뉴스 수집 뒤 색인 갱신: 새 기사만 넣고, 사라진 기사는 빼고, 다른 분야는 건드리지 않습니다."""

    class Store:
        def __init__(self, ids_by_category):
            self._collection = self
            self.ids_by_category = ids_by_category
            self.added: list[str] = []
            self.deleted: list[str] = []

        def count(self):
            return sum(len(v) for v in self.ids_by_category.values())

        def get(self, where=None):
            return {"ids": list(self.ids_by_category.get(where["category"], []))}

        def delete(self, ids):
            self.deleted += ids

        def add_documents(self, docs, ids):
            self.added += ids
            self.categories = [d.metadata["category"] for d in docs]

    def item(self, doc_id, category="news"):
        return SimpleNamespace(doc_id=doc_id, category=category, category_name="테니스 최근 뉴스", group="", title=doc_id,
                               tags="", links=[], text=f"{doc_id} 본문")

    def test_adds_new_articles_and_removes_gone_ones(self):
        store = self.Store({"news": ["news/어제#가", "news/어제#사라진 기사"], "courts": ["courts.md#장충"]})
        items = [self.item("news/어제#가"), self.item("news/오늘#나"), self.item("news/오늘#다"), self.item("courts.md#장충", "courts")]
        result = retriever.refresh_news_index(store=store, items=items)
        self.assertEqual(result, (2, 1))
        self.assertEqual(store.added, ["news/오늘#나", "news/오늘#다"])
        self.assertEqual(store.deleted, ["news/어제#사라진 기사"])
        # 뉴스가 아닌 글은 넣지도 빼지도 않습니다.
        self.assertEqual(store.categories, ["news", "news"])

    def test_nothing_to_do_when_already_in_sync(self):
        store = self.Store({"news": ["news/어제#가"]})
        self.assertEqual(retriever.refresh_news_index(store=store, items=[self.item("news/어제#가")]), (0, 0))
        self.assertEqual((store.added, store.deleted), ([], []))


class TrimByGapTest(unittest.TestCase):
    """가장 가까운 글보다 훨씬 먼 글은 검색 결과에서 뺍니다."""

    @staticmethod
    def items(*pairs):
        return [(name_hits, {"title": f"글{n}", "score": score}) for n, (name_hits, score) in enumerate(pairs)]

    def titles(self, items, gap):
        return [item["title"] for item in retriever.trim_by_gap(items, gap)]

    def test_far_items_are_dropped(self):
        items = self.items((1, 0.84), (0, 1.55), (0, 1.60), (0, 1.70))
        self.assertEqual(self.titles(items, 0.3), ["글0"])

    def test_items_within_the_gap_are_kept(self):
        items = self.items((0, 1.00), (0, 1.20), (0, 1.29), (0, 1.31))
        self.assertEqual(self.titles(items, 0.3), ["글0", "글1", "글2"])

    def test_items_whose_title_has_the_search_word_are_kept(self):
        items = self.items((1, 0.90), (0, 1.50), (1, 1.60))
        self.assertEqual(self.titles(items, 0.3), ["글0", "글2"])

    def test_first_item_is_always_kept(self):
        # 이름이 맞아 맨 앞에 온 글이 거리로는 더 멀어도 뺄 수 없습니다.
        items = self.items((0, 1.50), (0, 1.00))
        self.assertEqual(self.titles(items, 0.3), ["글0", "글1"])
        self.assertEqual(self.titles(self.items((0, 1.0)), 0.3), ["글0"])

    def test_nothing_is_dropped_without_a_gap(self):
        items = self.items((0, 0.5), (0, 1.9))
        self.assertEqual(self.titles(items, None), ["글0", "글1"])
        self.assertEqual(retriever.trim_by_gap([], 0.3), [])

    def test_trimming_is_off_by_default(self):
        # 실험해 보니 평가가 나아지지 않아 꺼 두었습니다.
        self.assertIsNone(retriever.SEARCH_GAP)


if __name__ == "__main__":
    unittest.main()
