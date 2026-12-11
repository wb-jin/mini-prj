"""질문을 받는 서버.

과제 가이드가 정한 창구를 그대로 따릅니다.

    GET  /        채팅 화면 (web/chat.html)
    POST /query
    Body:     {"question": "사용자 질의"}
              이어서 물으려면 {"question": "...", "session_id": "대화 번호"} (session_id 는 없어도 됨)
    Response: {"answer": "...",
               "contexts": [{"doc_id": "...", "text": "..."}],
               "trace": [{"step": "...", "input": "...", "output": "..."}]}

하는 일은 이미 있는 에이전트(src/agent.py 의 run_query)를 이 창구로 감싸는 것뿐입니다.
에이전트의 동작은 여기서 바꾸지 않습니다.

실행: (mini_prj 폴더에서)
    python -m uvicorn app:app --port 8000
"""

from __future__ import annotations

import inspect
import json
import logging
import queue
import threading
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager, contextmanager
from typing import Any, Callable

from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel, Field, field_validator

logger = logging.getLogger("tennis.app")

# 서버 보호용 제한. 질문 하나가 모델 호출 여러 번으로 이어지므로, 지나치게 긴 질문과 지나치게 잦은 요청을 미리 막습니다.
MAX_QUESTION_CHARS = 1000      # 질문 글자 수
MAX_BODY_BYTES = 20_000        # 요청 본문 크기
RATE_LIMIT_PER_MINUTE = 30     # 한 곳(IP)에서 1분 동안 보낼 수 있는 질문 수
MAX_TRACKED_CLIENTS = 5000     # 횟수를 적어 두는 곳의 수. 넘으면 지난 기록을 지움
MAX_WAIT_SECONDS = 60          # 앞 질문이 끝나기를 기다리는 시간. 넘으면 503 으로 돌려보냄
BUSY_MESSAGE = "지금 질문이 몰려 있습니다. 잠시 뒤 다시 보내 주세요."
# 채팅 화면이 불러올 수 있는 것을 이 서버의 것으로 묶습니다. 답에 섞여 들어온 글이 바깥의 스크립트를 불러오거나 내용을 바깥으로 보내지 못합니다.
CHAT_PAGE_POLICY = ("default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
                    "img-src 'self' data:; connect-src 'self'; frame-src 'self'; object-src 'none'; base-uri 'none'; "
                    "form-action 'self'; frame-ancestors 'self'")

# 채팅 화면. 파일 하나로 된 화면이고 POST /query 를 그대로 부릅니다.
CHAT_PAGE = Path(__file__).resolve().parent / "web" / "chat.html"

# (질문, 대화 번호)를 받아 {"answer", "contexts", "trace"} 를 돌려주는 함수의 모양. 대화 번호는 없으면 None.
AnswerFn = Callable[[str, "str | None"], dict]


# ---------- 요청과 응답의 모양 ----------


class QueryRequest(BaseModel):
    """POST /query 로 들어오는 요청."""

    question: str = Field(..., max_length=MAX_QUESTION_CHARS, description="사용자 질의 (1,000자까지)")

    @field_validator("question")
    @classmethod
    def question_must_not_be_blank(cls, value: str) -> str:
        # 빈칸만 있는 질문은 받지 않습니다(422 로 돌려보냄).
        value = value.strip()
        if not value:
            raise ValueError("question 이 비어 있습니다.")
        return value

    # 대화 번호. 같은 번호로 이어서 물으면 앞에서 주고받은 질문과 답을 기억합니다.
    # 없으면 질문마다 따로 처리합니다. 가이드의 요청 모양({"question"})은 그대로 통합니다.
    session_id: str | None = Field(default=None, max_length=100, description="대화 번호 (선택)")

    @field_validator("session_id")
    @classmethod
    def blank_session_means_none(cls, value: str | None) -> str | None:
        # 빈칸만 있는 대화 번호는 없는 것으로 봅니다.
        if value is None:
            return None
        return value.strip() or None


class ContextItem(BaseModel):
    """답의 근거가 된 글 한 건."""

    doc_id: str
    text: str


class TraceStep(BaseModel):
    """에이전트가 거친 단계 하나(도구를 한 번 부른 것)."""

    step: str
    input: str
    output: str


class QueryResponse(BaseModel):
    """POST /query 가 돌려주는 응답."""

    answer: str
    contexts: list[ContextItem]
    trace: list[TraceStep]


# ---------- 도우미 ----------


def _to_text(value: Any) -> str:
    """trace 의 값을 글자로 바꿉니다.

    에이전트는 도구에 넘긴 값을 {"query": "...", "date": "..."} 같은 묶음으로 남깁니다.
    가이드의 응답 예시는 글자이므로, 내보낼 때 JSON 글자로 바꿉니다.
    """
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False)


def _make_answer_fn() -> AnswerFn:
    """실제 에이전트를 만들어, 질문에 답하는 함수로 돌려줍니다.

    모듈을 불러올 때가 아니라 서버가 뜰 때(또는 첫 질문이 올 때) 불립니다.
    """
    from dotenv import find_dotenv, load_dotenv

    # API 키는 .env 에서 읽습니다. 상위 폴더까지 올라가며 찾습니다.
    load_dotenv(find_dotenv(usecwd=True))

    from src.agent import build_agent, run_query
    from src.memory import open_checkpointer
    from src.tracing import as_one_trace, setup_langsmith, write_trace

    # LangSmith 키가 .env 에 있으면 LangSmith 에도 실행 기록을 남깁니다. 없으면 파일에만 남깁니다.
    langsmith_on = setup_langsmith()
    logger.info("LangSmith 실행 기록: %s", "켜짐" if langsmith_on else "꺼짐 (LANGSMITH_API_KEY 없음)")

    # 대화 기억 저장소를 달아 에이전트를 만듭니다. 대화 번호가 온 질문만 기억에 남습니다.
    agent, collector = build_agent(checkpointer=open_checkpointer())

    def answer(question: str, session_id: str | None = None, on_progress=None) -> dict:
        started = time.monotonic()
        result = run_query(question, agent, collector, session_id=session_id, on_progress=on_progress)
        # 질문마다 거친 단계와 걸린 시간을 trace_log.jsonl 에 한 줄로 남깁니다.
        write_trace(question, result, time.monotonic() - started, session_id)
        return result

    # LangSmith 가 켜져 있으면 질문 하나의 모든 단계를 기록 한 줄로 묶습니다.
    return as_one_trace(answer, langsmith_on)


# ---------- 앱 조립 ----------


def create_app(answer_fn: AnswerFn | None = None, rate_limit: int = RATE_LIMIT_PER_MINUTE,
               max_wait: float = MAX_WAIT_SECONDS) -> FastAPI:
    """서버 앱을 만들어 돌려줍니다.

    Args:
        answer_fn: 질문에 답하는 함수. 시험할 때 가짜 함수를 넣을 수 있습니다.
        rate_limit: 한 곳에서 1분 동안 받을 질문 수. 시험할 때 작게 넣습니다.
        max_wait: 앞 질문이 끝나기를 기다리는 시간(초). 시험할 때 작게 넣습니다.
                   주지 않으면 서버가 뜰 때 실제 에이전트를 만듭니다.
    """
    state: dict[str, AnswerFn | None] = {"answer_fn": answer_fn}
    # 근거 글을 모으는 통이 에이전트 하나에 하나라서, 두 질문을 동시에 처리하면 근거 글이 섞입니다.
    # 그래서 질문을 한 번에 하나씩 처리합니다.
    lock = threading.Lock()

    class Busy(Exception):
        """앞 질문이 한도 시간 안에 끝나지 않았을 때."""

    @contextmanager
    def turn():
        # 질문이 몰리면 끝없이 줄을 세우지 않고, 한도 시간까지만 기다립니다.
        if not lock.acquire(timeout=max_wait):
            raise Busy()
        try:
            yield
        finally:
            lock.release()

    def get_answer_fn() -> AnswerFn:
        if state["answer_fn"] is None:
            state["answer_fn"] = _make_answer_fn()
        return state["answer_fn"]

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        # 서버가 뜰 때 에이전트를 한 번만 만들어 둡니다. 질문마다 새로 만들지 않습니다.
        get_answer_fn()
        yield

    app = FastAPI(title="테니스 정보 도우미", lifespan=lifespan)

    # 요청한 곳(IP)마다 최근 1분 동안 질문을 보낸 시각을 적어 둡니다.
    recent: dict[str, deque] = defaultdict(deque)
    recent_lock = threading.Lock()

    @app.middleware("http")
    async def protect(request: Request, call_next):
        """질문 창구에 들어오는 요청을 모델을 부르기 전에 걸러 냅니다."""
        if request.method == "POST" and request.url.path.startswith("/query"):
            size = request.headers.get("content-length", "")
            if not size.isdigit():
                # 크기를 밝히지 않고 조금씩 흘려보내는 요청은 받지 않습니다. 크기 제한을 피해 갈 수 있기 때문입니다.
                return JSONResponse({"detail": "요청 크기(Content-Length)를 알 수 없습니다."}, status_code=411)
            if int(size) > MAX_BODY_BYTES:
                return JSONResponse({"detail": "요청이 너무 큽니다. 질문은 1,000자까지 보낼 수 있습니다."}, status_code=413)
            client = request.client.host if request.client else "unknown"
            now = time.monotonic()
            with recent_lock:
                if len(recent) > MAX_TRACKED_CLIENTS:
                    # 적어 둔 곳이 너무 많아지면 1분이 지난 기록을 지웁니다. 기록이 끝없이 쌓이지 않게 합니다.
                    for key in [k for k, v in recent.items() if not v or now - v[-1] > 60]:
                        del recent[key]
                stamps = recent[client]
                while stamps and now - stamps[0] > 60:
                    stamps.popleft()
                if len(stamps) >= rate_limit:
                    return JSONResponse({"detail": "질문이 너무 잦습니다. 잠시 뒤 다시 보내 주세요."}, status_code=429,
                                        headers={"Retry-After": "60"})
                stamps.append(now)
        response = await call_next(request)
        # 브라우저가 응답을 다른 종류의 파일로 짐작해 실행하지 않게 하고, 다른 사이트가 이 화면을 틀 안에 넣지 못하게 합니다.
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        # 바깥으로 나가는 요청에는 주소 전체가 아니라 이 서버의 주소(출처)만 알립니다. 아예 알리지 않으면(no-referrer)
        # 지도 그림을 주는 OpenStreetMap 이 "어디서 온 요청인지 밝혀야 한다"며 403 으로 막습니다.
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        return response

    @app.get("/", response_class=HTMLResponse, include_in_schema=False)
    def chat_page() -> HTMLResponse:
        """브라우저로 열면 나오는 채팅 화면입니다."""
        # 화면 파일을 고친 뒤 브라우저가 예전 화면을 계속 보여 주지 않도록, 저장해 두지 말라고 알립니다.
        return HTMLResponse(CHAT_PAGE.read_text(encoding="utf-8"),
                            headers={"Cache-Control": "no-store", "Content-Security-Policy": CHAT_PAGE_POLICY})

    @app.get("/health")
    def health() -> dict:
        """서버가 떴는지 확인하는 용도입니다."""
        return {"status": "ok"}

    @app.post("/query", response_model=QueryResponse)
    def query(request: QueryRequest) -> QueryResponse:
        """질문 하나에 답합니다."""
        try:
            with turn():
                result = get_answer_fn()(request.question, request.session_id)
        except Busy:
            raise HTTPException(status_code=503, detail=BUSY_MESSAGE, headers={"Retry-After": "30"})
        except Exception:
            # 자세한 오류는 서버 기록에만 남기고, 사용자에게는 짧게 알립니다.
            logger.exception("답을 만드는 중 오류: %s", request.question)
            raise HTTPException(status_code=500, detail="답을 만드는 중 오류가 났습니다. 잠시 뒤 다시 시도해 주세요.")

        return QueryResponse(
            answer=result.get("answer", ""),
            contexts=[ContextItem(doc_id=c["doc_id"], text=c["text"]) for c in result.get("contexts", [])],
            trace=[
                TraceStep(step=t.get("step", ""), input=_to_text(t.get("input", "")), output=_to_text(t.get("output", "")))
                for t in result.get("trace", [])
            ],
        )

    def to_response(result: dict) -> QueryResponse:
        return QueryResponse(
            answer=result.get("answer", ""),
            contexts=[ContextItem(doc_id=c["doc_id"], text=c["text"]) for c in result.get("contexts", [])],
            trace=[
                TraceStep(step=t.get("step", ""), input=_to_text(t.get("input", "")), output=_to_text(t.get("output", "")))
                for t in result.get("trace", [])
            ],
        )

    @app.post("/query/stream", include_in_schema=False)
    def query_stream(request: QueryRequest) -> StreamingResponse:
        """채팅 화면용. POST /query 와 같은 답을 주되, 그 전에 진행 단계를 한 줄씩 먼저 보냅니다.

        한 줄이 JSON 하나입니다.
            {"type": "progress", "stage": "search"}      검색 도구를 불러 DB 에서 찾는 중
            {"type": "progress", "stage": "calculate"}   가격표로 계산하는 중
            {"type": "result", "answer": ..., "contexts": [...], "trace": [...]}
            {"type": "error", "detail": "..."}
        """
        events: queue.Queue = queue.Queue()

        def work() -> None:
            try:
                answer_fn = get_answer_fn()
                with turn():
                    # 진행 단계를 받을 수 있는 답변 함수에만 알림 함수를 넘깁니다(시험용 가짜 함수는 받지 않을 수 있음).
                    if "on_progress" in inspect.signature(answer_fn).parameters:
                        result = answer_fn(
                            request.question, request.session_id,
                            on_progress=lambda stage: events.put({"type": "progress", "stage": stage}),
                        )
                    else:
                        result = answer_fn(request.question, request.session_id)
                events.put({"type": "result", **to_response(result).model_dump()})
            except Busy:
                events.put({"type": "error", "detail": BUSY_MESSAGE})
            except Exception:
                logger.exception("답을 만드는 중 오류: %s", request.question)
                events.put({"type": "error", "detail": "답을 만드는 중 오류가 났습니다. 잠시 뒤 다시 시도해 주세요."})
            events.put(None)

        def lines():
            threading.Thread(target=work, daemon=True).start()
            while True:
                event = events.get()
                if event is None:
                    break
                yield json.dumps(event, ensure_ascii=False) + "\n"

        return StreamingResponse(lines(), media_type="application/x-ndjson", headers={"Cache-Control": "no-store"})

    @app.get("/map", response_class=HTMLResponse, include_in_schema=False)
    def shop_map() -> HTMLResponse:
        """오프라인 테니스 물품 판매점 지도. 자료 폴더의 지도 파일을 그대로 보여 줍니다."""
        from src import retriever

        path = retriever.data_dir() / "gear_offline_map.html"
        if not path.exists():
            raise HTTPException(status_code=404, detail="지도 파일이 없습니다.")
        return HTMLResponse(path.read_text(encoding="utf-8"), headers={"Cache-Control": "no-store"})

    @app.get("/news/latest", include_in_schema=False)
    def latest_news(limit: int = 1) -> JSONResponse:
        """가장 최근에 수집한 테니스 기사. 채팅 화면의 첫 화면에 보여 줍니다. 모델을 부르지 않고 뉴스 파일만 읽습니다."""
        from src import collect, retriever

        news_dir = retriever.data_dir().parent / "news"
        items: list[dict] = []
        for folder in sorted((d for d in news_dir.glob("*") if d.is_dir()), reverse=True):
            for path in sorted(folder.glob("tennis_news*.md")):
                _, parsed = collect.parse_news_file(path)
                # 링크는 웹 주소(http, https)인 것만 내보냅니다. 수집한 글은 바깥에서 온 것이라 다른 모양의 주소는 믿지 않습니다.
                items += [i for i in parsed if i.get("published") and str(i.get("url", "")).startswith(("https://", "http://"))]
            if items:
                break  # 가장 최근 날짜 폴더의 기사만 씁니다.
        items.sort(key=lambda i: i["published"], reverse=True)
        chosen = items[: max(1, min(limit, 5))]
        return JSONResponse(
            {"items": [{"title": i["title"], "source": i["source"], "url": i["url"],
                        "published": i["published"].strftime("%Y-%m-%d %H:%M")} for i in chosen]},
            headers={"Cache-Control": "no-store"},
        )

    return app


# uvicorn 이 찾는 앱. 여기서는 앱만 만들고, 실제 모델은 서버가 뜰 때 만듭니다.
app = create_app()
