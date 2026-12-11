"""색인을 열어 둔 채로 다른 프로세스가 색인을 고쳐도 검색이 되는지 시험합니다. 모델을 부르지 않습니다."""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from src import retriever

WRITER = """
import sys, chromadb
path, start = sys.argv[1], int(sys.argv[2])
col = chromadb.PersistentClient(path=path).get_collection("tennis_posts")
ids = [f"news/new-{start + i}" for i in range(4)]
col.add(ids=ids, embeddings=[[0.1 * (start + i + 1)] * 8 for i in range(4)], documents=[f"새 기사 {start + i}" for i in range(4)],
        metadatas=[{"category": "news", "doc_id": d, "title": f"새 기사 {start + n}"} for n, d in enumerate(ids)])
"""


class FakeEmbeddings:
    """글자 수로 벡터를 만드는 가짜 임베딩."""

    def embed_documents(self, texts):
        return [[float(len(t) % 7 + 1)] * 8 for t in texts]

    def embed_query(self, text):
        return [float(len(text) % 7 + 1)] * 8


class LiveIndexRulesTest(unittest.TestCase):
    """가짜 색인으로 다시 여는 규칙만 봅니다."""

    def make(self, search_fn, stamps):
        opened = []

        def reopen():
            opened.append(f"store-{len(opened) + 2}")
            return opened[-1]

        live = retriever.LiveIndex("store-1", reopen=reopen, stamp_fn=lambda: stamps[0], search_fn=search_fn)
        return live, opened

    def test_same_store_is_used_while_nothing_changed(self):
        used = []
        live, opened = self.make(lambda store, *a: used.append(store) or ["hit"], ["t1"])
        self.assertEqual(live.search("news", "테니스"), ["hit"])
        live.search("news", "테니스")
        self.assertEqual(used, ["store-1", "store-1"])
        self.assertEqual(opened, [])

    def test_index_is_reopened_when_the_update_mark_changes(self):
        used, stamps = [], ["t1"]
        live, opened = self.make(lambda store, *a: used.append(store) or [], stamps)
        live.search("news", "테니스")
        stamps[0] = "t2"  # 수집기가 색인을 고치고 표시를 남김
        live.search("news", "테니스")
        live.search("news", "테니스")
        self.assertEqual(used, ["store-1", "store-2", "store-2"])
        self.assertEqual(live.reopened, 1)

    def test_failed_search_reopens_once_and_tries_again(self):
        used = []

        def search(store, *a):
            used.append(store)
            if store == "store-1":
                raise RuntimeError("Error finding id")
            return ["hit"]

        live, opened = self.make(search, ["t1"])
        self.assertEqual(live.search("news", "테니스"), ["hit"])
        self.assertEqual(used, ["store-1", "store-2"])

    def test_error_is_raised_when_reopening_does_not_help(self):
        def search(store, *a):
            raise RuntimeError("계속 실패")

        live, opened = self.make(search, ["t1"])
        with self.assertRaises(RuntimeError):
            live.search("news", "테니스")
        self.assertEqual(len(opened), 1)  # 끝없이 다시 열지 않습니다.


class LiveIndexWithRealChromaTest(unittest.TestCase):
    """실제 Chroma 색인으로, 다른 프로세스가 글을 넣은 뒤에도 검색이 되는지 봅니다(2026-12-11 에 서버가 500 을 낸 경우)."""

    def test_search_still_works_after_another_process_adds_articles(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            with mock.patch.object(retriever, "PERSIST_DIR", Path(folder) / "chroma_db"):
                embeddings = FakeEmbeddings()
                store = retriever.open_index(embeddings)
                store.add_texts(["예전 기사 하나", "예전 기사 둘"], ids=["news/old-1", "news/old-2"],
                                metadatas=[{"category": "news", "doc_id": f"news/old-{n}", "title": f"예전 기사 {n}"} for n in (1, 2)])
                # 이 시험은 색인을 다시 여는지만 봅니다. 거리가 먼 글을 빼는 일은 끕니다.
                live = retriever.LiveIndex(store, embeddings=embeddings,
                                           search_fn=lambda st, c, q, f, k: retriever.search(st, c, q, f, k, gap=None))
                self.assertEqual(len(live.search("news", "테니스", k=20)), 2)

                def add_from_another_process(start):
                    subprocess.run([sys.executable, "-c", WRITER, str(retriever.PERSIST_DIR), str(start)], check=True, capture_output=True)

                # 1) 표시 없이 글이 들어온 경우: 검색이 한 번 실패하지만 새로 열어 다시 찾습니다.
                add_from_another_process(0)
                with self.assertRaises(Exception):
                    retriever.search(store, "news", "테니스", k=20)  # 열어 둔 연결을 그대로 쓰면 실패합니다.
                self.assertEqual(len(live.search("news", "테니스", k=20)), 6)
                self.assertEqual(live.reopened, 1)

                # 2) 표시를 남긴 경우(수집기가 하는 방식): 실패하기 전에 미리 다시 엽니다.
                add_from_another_process(10)
                retriever.mark_index_updated()
                self.assertEqual(len(live.search("news", "테니스", k=20)), 10)
                self.assertEqual(live.reopened, 2)


if __name__ == "__main__":
    unittest.main()
