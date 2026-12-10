"""검토한 글을 색인하고 검색하는 모듈입니다(RAG 파이프라인).

- 임베딩: Amazon Bedrock의 Titan 임베딩 v2 (교육 저장소 고정 스택)
- 벡터 저장소: Chroma. 사내 규정 실습용 컬렉션과 섞이지 않도록 폴더와 컬렉션 이름을 따로 둡니다.
- 검색: 분야(category)로 먼저 걸러 낸 뒤 그 안에서만 비슷한 글을 찾습니다.
  도구가 넘긴 조건(예: "실내", "2026년")은 항목의 "분류" 꼬리표와 제목에 들어 있는지로 한 번 더 걸러 냅니다.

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
    return Path(os.environ.get("TENNIS_DATA_DIR", DEFAULT_DATA_DIR))


def _default_embeddings():
    from langchain_aws import BedrockEmbeddings

    return BedrockEmbeddings(model_id=EMBED_MODEL, region_name=REGION)


def build_index(source_dir: str | Path | None = None, embeddings=None, reset: bool = True):
    """자료 폴더를 읽어 Chroma 색인을 새로 만듭니다.

    Returns:
        (vectorstore, 항목 수)
    """
    from langchain_chroma import Chroma
    from langchain_core.documents import Document

    items = load_items(source_dir or data_dir())
    if reset and PERSIST_DIR.exists():
        shutil.rmtree(PERSIST_DIR)  # 예전 색인이 남아 있으면 지운 글이 계속 검색됩니다.

    docs = [
        Document(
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
        for item in items
    ]
    store = Chroma(
        persist_directory=str(PERSIST_DIR),
        collection_name=COLLECTION_NAME,
        embedding_function=embeddings or _default_embeddings(),
    )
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


def search(store, category: str, query: str, filters: list[str] | None = None, k: int = 6) -> list[dict]:
    """분야 안에서 질문과 비슷한 항목을 찾습니다.

    Args:
        store: Chroma 색인
        category: 분야 키(예: "courts")
        query: 검색어
        filters: 꼬리표나 구역, 제목에 들어 있어야 하는 말들(예: ["송파구", "실내"]). 비어 있으면 걸러 내지 않습니다.
        k: 돌려줄 항목 수

    Returns:
        [{"doc_id", "title", "group", "tags", "text", "links", "score"}]
    """
    wanted = [f.strip() for f in (filters or []) if f and f.strip()]
    # 넉넉히 가져온 뒤 조건으로 걸러 내고, 제목에 검색어가 들어 있는 항목을 앞으로 올립니다.
    # 벡터 검색만 쓰면 "권순우 키"처럼 이름이 들어간 질문에서 다른 선수가 먼저 나오는 일이 있습니다.
    fetch_k = max(k * 6, 30)
    hits = store.similarity_search_with_score(query, k=fetch_k, filter={"category": category})
    words = [w for w in re.split(r"[\s,·/()]+", query) if len(w) >= 2]

    def norm(text: str) -> str:
        # "2026년"과 "2026", "송파구"와 "송파"처럼 표기가 조금 달라도 걸리게 합니다.
        return text.replace(" ", "").replace("년", "")

    def collect(apply_filters: bool) -> list[tuple[tuple, dict]]:
        found: list[tuple[tuple, dict]] = []
        for doc, score in hits:
            meta = doc.metadata
            title = meta.get("title", "")
            group = meta.get("group", "")
            # 분야 이름(예: "테니스 프로 > 선수 > 국내 남자")도 함께 봅니다. 분류 줄이 없는 항목도 걸러 낼 수 있습니다.
            haystack = norm(" ".join([meta.get("category_name", ""), meta.get("tags", ""), group, title]))
            if apply_filters and not all(norm(w) in haystack or norm(w).rstrip("구시") in haystack for w in wanted):
                continue
            # 제목이나 구역 이름에 검색어가 들어 있으면 먼저 보여 줍니다(이름, 상호, 대회명 질문).
            name_hits = sum(1 for w in words if w in title or w in group)
            found.append(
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
                    },
                )
            )
        return found

    scored = collect(apply_filters=bool(wanted))
    if wanted and not scored:
        # 조건이 너무 좁아 한 건도 안 남으면 조건 없이 다시 찾습니다. 빈손으로 돌아가는 것보다 낫습니다.
        scored = collect(apply_filters=False)
    scored.sort(key=lambda pair: pair[0])
    return [item for _, item in scored[:k]]
