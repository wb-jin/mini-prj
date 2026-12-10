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
from pathlib import Path

from .loader import Item, load_items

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
    return store, len(docs)


def open_index(embeddings=None):
    """이미 만들어 둔 색인을 엽니다."""
    from langchain_chroma import Chroma

    return Chroma(
        persist_directory=str(PERSIST_DIR),
        collection_name=COLLECTION_NAME,
        embedding_function=embeddings or _default_embeddings(),
    )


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


def search(store, category: str, query: str, filters: list[str] | None = None, k: int = 6) -> list[dict]:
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
    return [item for _, item in scored[:k]]


if __name__ == "__main__":
    # 색인을 손으로 다시 만들 때: python -m src.retriever
    from dotenv import find_dotenv, load_dotenv

    load_dotenv(find_dotenv(usecwd=True))
    _, built = build_index()
    print(f"색인을 만들었습니다: {built}건 (자료 폴더: {data_dir()})")
