"""검토한 글을 색인하고 검색하는 모듈입니다(RAG 파이프라인).

- 임베딩: Amazon Bedrock의 Titan 임베딩 v2 (교육 저장소 고정 스택)
- 벡터 저장소: Chroma. 사내 규정 실습용 컬렉션과 섞이지 않도록 폴더와 컬렉션 이름을 따로 둡니다.
- 검색: 분야(category)와 도구가 넘긴 조건(예: "실내", "2026년")으로 먼저 걸러 낸 뒤,
  남은 글 안에서만 질문과 비슷한 글을 찾습니다(SERVICE.md 3절).
  조건은 항목의 분야 이름, "분류" 꼬리표, 구역 제목, 항목 제목에 들어 있는지로 맞춰 봅니다.

모델과 저장소는 모듈을 불러올 때 만들지 않고 함수 안에서 만듭니다.
채점이나 테스트에서 가짜 임베딩을 넣을 수 있게 embeddings 인자를 받습니다.
"""

from __future__ import annotations

import os
import re
import shutil
import threading
import time
from pathlib import Path

from .loader import load_items

BASE_DIR = Path(__file__).resolve().parent.parent
# 챗봇은 검토가 끝난 글 폴더만 읽습니다. 시험할 때만 환경 변수로 다른 폴더를 가리킬 수 있습니다.
DEFAULT_DATA_DIR = BASE_DIR / "data" / "posts"
PERSIST_DIR = BASE_DIR / "chroma_db"
COLLECTION_NAME = "tennis_posts"
EMBED_MODEL = "amazon.titan-embed-text-v2:0"
REGION = "us-east-1"


def data_dir() -> Path:
    """자료 폴더 경로를 돌려줍니다. TENNIS_DATA_DIR 환경 변수가 있으면 그 값을 씁니다."""
    # 환경 변수가 빈 값으로 잡혀 있으면 없는 것으로 봅니다. 빈 값을 그대로 쓰면 현재 폴더를 읽게 됩니다.
    return Path(os.environ.get("TENNIS_DATA_DIR") or DEFAULT_DATA_DIR)


def _default_embeddings():
    from langchain_aws import BedrockEmbeddings

    return BedrockEmbeddings(model_id=EMBED_MODEL, region_name=REGION)


def _to_document(item):
    """자료 항목 하나를 색인에 넣을 모양으로 바꿉니다."""
    from langchain_core.documents import Document

    return Document(
        page_content=item.text,
        metadata={
            "doc_id": item.doc_id,
            "category": item.category,
            "category_name": item.category_name,
            "group": item.group,
            "title": item.title,
            "tags": item.tags,
            "links": "\n".join(item.links),
        },
    )


def build_index(source_dir: str | Path | None = None, embeddings=None, reset: bool = True):
    """자료 폴더를 읽어 Chroma 색인을 새로 만듭니다.

    Returns:
        (vectorstore, 항목 수)
    """
    from langchain_chroma import Chroma
    from langchain_core.documents import Document

    items = load_items(source_dir or data_dir())
    clear_in_place = False
    if reset and PERSIST_DIR.exists():
        try:
            shutil.rmtree(PERSIST_DIR)  # 예전 색인이 남아 있으면 지운 글이 계속 검색됩니다.
        except PermissionError:
            # 서버가 떠 있으면 윈도우에서는 색인 파일을 지울 수 없습니다. 폴더는 두고 안의 글만 모두 비운 뒤 다시 채웁니다.
            clear_in_place = True

    docs = [_to_document(item) for item in items]
    store = Chroma(
        persist_directory=str(PERSIST_DIR),
        collection_name=COLLECTION_NAME,
        embedding_function=embeddings or _default_embeddings(),
    )
    if clear_in_place:
        old_ids = store.get()["ids"]
        if old_ids:
            store.delete(ids=old_ids)
    if docs:
        store.add_documents(docs, ids=[item.doc_id for item in items])
    mark_index_updated()
    return store, len(docs)


def open_index(embeddings=None):
    """이미 만들어 둔 색인을 엽니다."""
    from langchain_chroma import Chroma

    return Chroma(
        persist_directory=str(PERSIST_DIR),
        collection_name=COLLECTION_NAME,
        embedding_function=embeddings or _default_embeddings(),
    )


# 가장 가까운 글보다 이만큼 넘게 먼 글은 검색 결과에서 뺍니다. None 이면 빼지 않습니다.
# 지금은 빼지 않습니다(2026-12-11 실험). 폭 0.3 으로 자르면 검색 결과 가운데 쓸모 있는 글의 비율은 0.47 에서 0.74 로
# 올랐지만, RAGAS 의 context_precision 은 오르지 않았습니다(켰을 때 0.75, 껐을 때 0.69~0.82).
# 그리고 "서울에서 예약할 수 있는 테니스장"처럼 여러 곳을 예로 드는 질문에서 요금이 적힌 글이 빠져 평가 한 문항이 실패했습니다.
# 환경 변수 TENNIS_SEARCH_GAP 에 값을 넣으면 켜 볼 수 있습니다.
SEARCH_GAP: float | None = None

# 색인을 고친 프로세스가 "고쳤다"고 남기는 표시 파일. 색인을 열어 둔 서버가 이것을 보고 색인을 다시 엽니다.
STAMP_FILE = "index_updated.txt"


def mark_index_updated() -> None:
    """색인을 고쳤다는 표시를 남깁니다. 표시를 남기지 못해도 색인 작업은 그대로 둡니다."""
    try:
        PERSIST_DIR.mkdir(parents=True, exist_ok=True)
        (PERSIST_DIR / STAMP_FILE).write_text(str(time.time_ns()), encoding="utf-8")
    except OSError:
        pass


def index_stamp() -> str:
    """색인이 마지막으로 고쳐진 때의 표시를 돌려줍니다. 표시가 없으면 빈 글자입니다."""
    try:
        return (PERSIST_DIR / STAMP_FILE).read_text(encoding="utf-8")
    except OSError:
        return ""


def reopen_index(embeddings=None):
    """색인 연결을 완전히 새로 엽니다.

    Chroma 는 한 프로세스 안에서 색인 연결을 붙잡아 두고 다시 씁니다. 다른 프로세스가 글을 넣으면
    붙잡아 둔 연결로는 검색이 "Error finding id" 로 실패하고, 같은 방법으로 다시 열어도 같은 연결이 돌아옵니다.
    붙잡아 둔 연결 정보를 지운 뒤에 열어야 새 글이 보입니다.
    """
    try:
        from chromadb.api.shared_system_client import SharedSystemClient

        SharedSystemClient.clear_system_cache()
    except Exception:  # Chroma 안쪽 구조가 바뀌어도 여는 것은 시도합니다.
        pass
    return open_index(embeddings)


class LiveIndex:
    """색인을 열어 두고 검색합니다. 다른 프로세스(뉴스 수집기, 색인 다시 만들기)가 색인을 고치면 다시 엽니다.

    서버는 한 번 뜨면 오래 떠 있고, 뉴스 수집기는 날마다 따로 돌며 색인에 기사를 넣습니다.
    다시 열지 않으면 수집기가 돈 뒤로 서버의 검색이 모두 실패합니다.
    """

    def __init__(self, store, embeddings=None, reopen=None, stamp_fn=None, search_fn=None):
        self._store = store
        self._reopen = reopen or (lambda: reopen_index(embeddings))
        self._stamp_fn = stamp_fn or index_stamp
        self._search = search_fn or search
        self._stamp = self._stamp_fn()
        self._lock = threading.Lock()  # 도구 여러 개가 동시에 검색할 수 있어서, 다시 여는 일은 한 번에 하나만 합니다.
        self.reopened = 0

    def _current_store(self, failed=None):
        with self._lock:
            stamp = self._stamp_fn()
            # 색인이 고쳐졌다는 표시가 바뀌었거나, 지금 연결로 검색이 실패했으면 다시 엽니다.
            if stamp != self._stamp or (failed is not None and failed is self._store):
                self._store = self._reopen()
                self._stamp = stamp
                self.reopened += 1
            return self._store

    def search(self, category: str, query: str, filters: list[str] | None = None, k: int = 6) -> list[dict]:
        store = self._current_store()
        try:
            return self._search(store, category, query, filters, k)
        except Exception:
            # 표시 없이 색인이 고쳐진 경우에도 한 번은 새로 열어 다시 찾습니다. 그래도 실패하면 오류를 그대로 올립니다.
            store = self._current_store(failed=store)
            return self._search(store, category, query, filters, k)


def index_size(store) -> int:
    """색인에 들어 있는 항목 수를 돌려줍니다."""
    return store._collection.count()


def ensure_index(embeddings=None, opener=None, builder=None):
    """색인을 엽니다. 비어 있으면 자료 폴더를 읽어 새로 만듭니다.

    색인 폴더(chroma_db)는 저장소에 올리지 않으므로, 저장소를 새로 받은 곳에서는 처음 한 번 만들어야 합니다.
    opener, builder 는 시험할 때 가짜를 넣는 자리입니다.
    """
    store = (opener or open_index)(embeddings)
    if index_size(store) > 0:
        return store
    # 방금 연 색인 폴더를 지우지 않고 그 안에 채웁니다. 윈도우에서는 열려 있는 색인 파일을 지울 수 없습니다.
    store, _ = (builder or build_index)(embeddings=embeddings, reset=False)
    return store


def refresh_news_index(embeddings=None, store=None, items=None) -> tuple[int, int]:
    """뉴스만 색인과 맞춥니다. 수집기가 기사를 적은 뒤에 부릅니다.

    색인에 없는 기사를 넣고, 파일에서 사라진 기사를 뺍니다. 다른 분야의 글은 건드리지 않으므로
    새 기사 수만큼만 임베딩을 계산합니다. 색인이 비어 있으면 전체를 만듭니다.

    Args:
        store, items: 시험할 때 가짜 색인과 항목을 넣는 자리

    Returns:
        (넣은 기사 수, 뺀 기사 수)
    """
    injected = store is not None  # 시험용 가짜 색인이면 실제 색인 폴더에 표시를 남기지 않습니다.
    store = store or open_index(embeddings)
    if index_size(store) == 0:
        _, count = build_index(embeddings=embeddings, reset=False)
        return count, 0
    all_items = items if items is not None else load_items(data_dir())
    news = [item for item in all_items if item.category == "news"]
    existing = set(store.get(where={"category": "news"})["ids"])
    wanted = {item.doc_id for item in news}
    to_add = [item for item in news if item.doc_id not in existing]
    to_delete = sorted(existing - wanted)
    if to_delete:
        store.delete(ids=to_delete)
    if to_add:
        store.add_documents([_to_document(item) for item in to_add], ids=[item.doc_id for item in to_add])
    if (to_add or to_delete) and not injected:
        mark_index_updated()
    return len(to_add), len(to_delete)


def _norm(text: str) -> str:
    """조건을 맞춰 볼 때 표기 차이를 없앱니다. "2026년"과 "2026", "송파 구"와 "송파구"가 같아집니다."""
    return text.replace(" ", "").replace("년", "")


def matches_filters(meta: dict, wanted: list[str]) -> bool:
    """글 하나가 조건을 모두 만족하는지 봅니다.

    분야 이름(예: "테니스 프로 > 선수 > 국내 남자"), 꼬리표, 구역 제목, 항목 제목을 이어 붙인 글에
    조건의 말이 모두 들어 있어야 합니다. "송파구"는 "송파"로도 맞춰 봅니다.
    """
    haystack = _norm(" ".join([meta.get("category_name", ""), meta.get("tags", ""), meta.get("group", ""), meta.get("title", "")]))
    return all(_norm(w) in haystack or _norm(w).rstrip("구시") in haystack for w in wanted)


def _default_gap() -> float | None:
    """거리로 걸러 내는 폭의 기본값. 환경 변수 TENNIS_SEARCH_GAP 로 바꿔 볼 수 있습니다."""
    value = os.environ.get("TENNIS_SEARCH_GAP", "").strip()
    return float(value) if value else SEARCH_GAP


def trim_by_gap(items: list[tuple[int, dict]], gap: float | None, keep: int = 1) -> list[dict]:
    """가장 가까운 글보다 거리가 gap 넘게 먼 글을 뺍니다. 제목에 검색어가 있는 글과 앞의 keep 건은 남깁니다.

    items 는 (제목에 든 검색어 수, 글)의 목록이고 이미 보여 줄 순서로 늘어서 있습니다.
    """
    if gap is None or not items:
        return [item for _, item in items]
    best = min(item["score"] for _, item in items)
    return [item for position, (name_hits, item) in enumerate(items)
            if position < keep or name_hits > 0 or item["score"] <= best + gap]


def search(store, category: str, query: str, filters: list[str] | None = None, k: int = 6, gap: float | None = -1.0) -> list[dict]:
    """분야 안에서 질문과 비슷한 항목을 찾습니다.

    조건이 있으면 조건에 맞는 글을 먼저 골라내고, 그 글들 안에서만 비슷한 글을 찾습니다.
    (비슷한 글을 먼저 뽑고 나중에 조건을 걸면, 조건에 맞는 글이 뒤로 밀려 아예 빠지는 일이 생깁니다.)

    Args:
        store: Chroma 색인
        category: 분야 키(예: "courts")
        query: 검색어
        filters: 꼬리표나 구역, 제목에 들어 있어야 하는 말들(예: ["송파구", "실내"]). 비어 있으면 걸러 내지 않습니다.
        k: 돌려줄 항목 수

    Returns:
        [{"doc_id", "title", "group", "tags", "text", "links", "score", "matched"}]
        matched 는 조건에 맞아서 온 글이면 True 입니다. 조건에 맞는 글이 하나도 없어
        조건 없이 찾은 글이면 False 입니다. 조건이 없었으면 True 입니다.
    """
    wanted = [f.strip() for f in (filters or []) if f and f.strip()]
    # 제목에 검색어가 들어 있는 항목을 앞으로 올리려고 k 보다 넉넉히 가져옵니다.
    # 벡터 검색만 쓰면 "권순우 키"처럼 이름이 들어간 질문에서 다른 선수가 먼저 나오는 일이 있습니다.
    fetch_k = max(k * 6, 30)
    where: dict = {"category": category}
    matched = True

    if wanted:
        # 1) 그 분야의 모든 글의 꼬리표를 읽어 조건에 맞는 글을 먼저 골라냅니다.
        everything = store.get(where={"category": category}, include=["metadatas"])
        allowed = [meta.get("doc_id", "") for meta in everything.get("metadatas") or [] if matches_filters(meta, wanted)]
        if allowed:
            # 2) 골라낸 글 안에서만 비슷한 글을 찾습니다.
            where = {"$and": [{"category": category}, {"doc_id": {"$in": allowed}}]}
            fetch_k = min(fetch_k, len(allowed))
        else:
            # 조건에 맞는 글이 하나도 없으면 조건 없이 찾고, 그 사실을 표시해 둡니다.
            matched = False

    hits = store.similarity_search_with_score(query, k=fetch_k, filter=where)
    words = [w for w in re.split(r"[\s,·/()]+", query) if len(w) >= 2]

    scored: list[tuple[tuple, dict]] = []
    for doc, score in hits:
        meta = doc.metadata
        title = meta.get("title", "")
        group = meta.get("group", "")
        # 제목이나 구역 이름에 검색어가 들어 있으면 먼저 보여 줍니다(이름, 상호, 대회명 질문).
        name_hits = sum(1 for w in words if w in title or w in group)
        scored.append(
            (
                (-name_hits, float(score)),  # 이름이 맞는 것 먼저, 그다음 거리가 가까운 순
                {
                    "doc_id": meta.get("doc_id", ""),
                    "title": title,
                    "group": group,
                    "tags": meta.get("tags", ""),
                    "text": doc.page_content,
                    "links": [u for u in meta.get("links", "").splitlines() if u],
                    "score": float(score),
                    "matched": matched,
                },
            )
        )
    scored.sort(key=lambda pair: pair[0])
    # gap 을 따로 주지 않으면 기본값을 씁니다(-1 은 "주지 않음" 표시).
    gap = _default_gap() if gap == -1.0 else gap
    return trim_by_gap([(-key[0], item) for key, item in scored[:k]], gap)


if __name__ == "__main__":
    # 색인을 손으로 다시 만들 때: python -m src.retriever
    from dotenv import find_dotenv, load_dotenv

    load_dotenv(find_dotenv(usecwd=True))
    _, built = build_index()
    print(f"색인을 만들었습니다: {built}건 (자료 폴더: {data_dir()})")
