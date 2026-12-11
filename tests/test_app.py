"""서버 응답 모양 시험.

SERVICE.md 3절 "답변 형식": POST /query 에 {"question": "..."} 을 보내면
answer, contexts, trace 가 돌아온다.

가짜 답변 함수를 넣어 서버의 모양만 봅니다. 모델은 부르지 않습니다.
"""

import logging
import sys
import unittest

from fastapi.testclient import TestClient

from app import create_app


# 서버가 넘겨준 대화 번호를 순서대로 적어 둡니다.
seen_sessions: list = []


def fake_answer(question: str, session_id: str | None = None) -> dict:
    seen_sessions.append(session_id)
    return {
        "answer": f"가짜 답: {question}",
        "contexts": [{"doc_id": "pro_players.md#정현", "text": "정현 소개", "source": "테니스 정보 도우미 DB"}],
        "trace": [{"step": "search_pro_players", "input": {"query": "정현", "group": ""}, "output": "글 조각"}],
    }


def broken_answer(question: str, session_id: str | None = None) -> dict:
    raise RuntimeError("일부러 낸 오류")


class AppTest(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(create_app(fake_answer))

    def test_query_returns_three_fields(self):
        response = self.client.post("/query", json={"question": "정현 선수 알려줘"})
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(sorted(body), ["answer", "contexts", "trace"])
        self.assertEqual(body["answer"], "가짜 답: 정현 선수 알려줘")

    def test_contexts_have_doc_id_and_text_only(self):
        body = self.client.post("/query", json={"question": "정현 선수 알려줘"}).json()
        self.assertEqual(body["contexts"], [{"doc_id": "pro_players.md#정현", "text": "정현 소개"}])

    def test_trace_values_are_strings(self):
        step = self.client.post("/query", json={"question": "정현 선수 알려줘"}).json()["trace"][0]
        self.assertEqual(sorted(step), ["input", "output", "step"])
        # 도구에 넘긴 값은 묶음이지만, 응답에서는 글자(JSON)로 나갑니다. 한글은 깨지지 않습니다.
        self.assertEqual(step["input"], '{"query": "정현", "group": ""}')
        self.assertEqual(step["step"], "search_pro_players")

    def test_question_is_trimmed(self):
        body = self.client.post("/query", json={"question": "  정현 선수 알려줘  "}).json()
        self.assertEqual(body["answer"], "가짜 답: 정현 선수 알려줘")

    def test_blank_or_missing_question_is_rejected(self):
        for payload in ({"question": ""}, {"question": "   "}, {}, {"question": None}):
            with self.subTest(payload=payload):
                self.assertEqual(self.client.post("/query", json=payload).status_code, 422)

    def test_session_id_is_passed_to_the_answer_function(self):
        seen_sessions.clear()
        self.client.post("/query", json={"question": "권순우 선수 알려줘", "session_id": "대화-1"})
        self.client.post("/query", json={"question": "그 선수 최근 소식은?", "session_id": "  대화-1  "})
        self.assertEqual(seen_sessions, ["대화-1", "대화-1"])

    def test_missing_or_blank_session_id_means_no_session(self):
        seen_sessions.clear()
        for payload in ({"question": "가"}, {"question": "가", "session_id": None}, {"question": "가", "session_id": "   "}):
            self.assertEqual(self.client.post("/query", json=payload).status_code, 200)
        self.assertEqual(seen_sessions, [None, None, None])

    def test_too_long_session_id_is_rejected(self):
        response = self.client.post("/query", json={"question": "가", "session_id": "가" * 101})
        self.assertEqual(response.status_code, 422)

    def test_chat_page_is_served(self):
        # 브라우저로 서버 주소를 열면 채팅 화면이 나옵니다. 화면은 POST /query 를 부릅니다.
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertIn("text/html", response.headers["content-type"])
        self.assertIn("테니스 정보 도우미", response.text)
        # 화면은 진행 단계를 먼저 받으려고 /query/stream 을 부릅니다(답의 모양은 /query 와 같음).
        self.assertIn('fetch("/query/stream"', response.text)
        self.assertIn("session_id", response.text)

    def test_stream_sends_progress_lines_then_the_result(self):
        import json

        def answer_with_progress(question, session_id=None, on_progress=None):
            on_progress("search")
            return fake_answer(question, session_id)

        client = TestClient(create_app(answer_with_progress))
        response = client.post("/query/stream", json={"question": "정현 선수 알려줘", "session_id": "대화-1"})
        self.assertEqual(response.status_code, 200)
        events = [json.loads(line) for line in response.text.splitlines() if line.strip()]
        self.assertEqual(events[0], {"type": "progress", "stage": "search"})
        self.assertEqual(events[-1]["type"], "result")
        self.assertEqual(sorted(events[-1]), ["answer", "contexts", "trace", "type"])
        self.assertEqual(events[-1]["answer"], "가짜 답: 정현 선수 알려줘")

    def test_stream_works_with_an_answer_function_without_progress(self):
        import json

        response = self.client.post("/query/stream", json={"question": "정현 선수 알려줘"})
        events = [json.loads(line) for line in response.text.splitlines() if line.strip()]
        self.assertEqual([e["type"] for e in events], ["result"])

    def test_stream_reports_errors_without_details(self):
        import json

        client = TestClient(create_app(broken_answer))
        logging.disable(logging.CRITICAL)
        try:
            response = client.post("/query/stream", json={"question": "아무거나"})
        finally:
            logging.disable(logging.NOTSET)
        events = [json.loads(line) for line in response.text.splitlines() if line.strip()]
        self.assertEqual(events[-1]["type"], "error")
        self.assertNotIn("일부러 낸 오류", response.text)

    def test_latest_news_and_shop_map_are_served(self):
        news = self.client.get("/news/latest").json()
        self.assertIn("items", news)
        for item in news["items"]:
            self.assertEqual(sorted(item), ["published", "source", "title", "url"])
        page = self.client.get("/map")
        self.assertEqual(page.status_code, 200)
        self.assertIn("text/html", page.headers["content-type"])

    def test_too_long_question_is_rejected_before_the_model(self):
        seen_sessions.clear()
        response = self.client.post("/query", json={"question": "가" * 1001})
        self.assertEqual(response.status_code, 422)
        self.assertEqual(self.client.post("/query", json={"question": "가" * 1000}).status_code, 200)
        # 거절된 질문은 답변 함수(모델)까지 가지 않습니다.
        self.assertEqual(len(seen_sessions), 1)

    def test_oversized_request_is_rejected(self):
        seen_sessions.clear()
        response = self.client.post("/query", json={"question": "정현", "session_id": None, "extra": "가" * 30000})
        self.assertEqual(response.status_code, 413)
        self.assertEqual(seen_sessions, [])

    def test_too_many_questions_from_one_place_are_rejected(self):
        seen_sessions.clear()
        client = TestClient(create_app(fake_answer, rate_limit=3))
        codes = [client.post("/query", json={"question": "정현"}).status_code for _ in range(5)]
        self.assertEqual(codes, [200, 200, 200, 429, 429])
        self.assertEqual(len(seen_sessions), 3)
        # 화면과 상태 확인은 횟수 제한에 걸리지 않습니다.
        self.assertEqual(client.get("/health").status_code, 200)
        self.assertEqual(client.get("/").status_code, 200)
        # 채팅 화면이 쓰는 창구에도 같은 제한이 걸립니다.
        self.assertEqual(client.post("/query/stream", json={"question": "정현"}).status_code, 429)

    def test_request_without_a_stated_size_is_rejected(self):
        seen_sessions.clear()

        def pieces():
            yield b'{"question": "'
            yield "정현".encode("utf-8") + b'"}'

        response = self.client.post("/query", content=pieces(), headers={"Content-Type": "application/json"})
        self.assertEqual(response.status_code, 411)
        self.assertEqual(seen_sessions, [])

    def test_responses_carry_protective_headers(self):
        page = self.client.get("/")
        self.assertEqual(page.headers["X-Content-Type-Options"], "nosniff")
        self.assertEqual(page.headers["X-Frame-Options"], "SAMEORIGIN")
        policy = page.headers["Content-Security-Policy"]
        self.assertIn("default-src 'self'", policy)
        self.assertIn("object-src 'none'", policy)
        self.assertEqual(self.client.post("/query", json={"question": "정현"}).headers["X-Content-Type-Options"], "nosniff")

    def test_map_page_tells_the_tile_server_where_requests_come_from(self):
        # 지도 그림 서버(OpenStreetMap)는 어디서 온 요청인지 밝히지 않으면 403 으로 막습니다.
        for path in ("/map", "/"):
            policy = self.client.get(path).headers["Referrer-Policy"]
            self.assertEqual(policy, "strict-origin-when-cross-origin", path)

    def test_chat_page_escapes_text_before_showing_it(self):
        html = self.client.get("/").text
        # 답은 글자를 먼저 안전하게 바꾼 뒤에만 HTML로 넣고, 질문과 처리 과정은 글자 그대로 넣습니다.
        self.assertIn("var out = escapeHtml(text);", html)
        self.assertEqual(html.count(".innerHTML = render("), 1)
        self.assertIn('maxlength="1000"', html)

    def test_question_waits_only_a_limited_time_for_the_one_before_it(self):
        import threading

        started, release = threading.Event(), threading.Event()

        def slow_answer(question, session_id=None):
            started.set()
            release.wait(5)
            return {"answer": "늦은 답", "contexts": [], "trace": []}

        client = TestClient(create_app(slow_answer, max_wait=0.2))
        first = {}
        worker = threading.Thread(target=lambda: first.update(response=client.post("/query", json={"question": "첫 질문"})))
        worker.start()
        self.assertTrue(started.wait(5))
        try:
            # 앞 질문이 끝나지 않았으면 끝없이 기다리지 않고 "잠시 뒤 다시" 로 돌려보냅니다.
            busy = client.post("/query", json={"question": "둘째 질문"})
            self.assertEqual(busy.status_code, 503)
            self.assertIn("잠시 뒤", busy.json()["detail"])
            self.assertEqual(busy.headers["Retry-After"], "30")
            stream = client.post("/query/stream", json={"question": "셋째 질문"})
            self.assertIn('"type": "error"', stream.text)
            self.assertIn("잠시 뒤", stream.text)
        finally:
            release.set()
            worker.join(10)
        # 앞 질문은 그대로 답을 받고, 그 뒤에는 다시 질문을 받습니다.
        self.assertEqual(first["response"].status_code, 200)
        self.assertEqual(client.post("/query", json={"question": "넷째 질문"}).status_code, 200)

    def test_health(self):
        response = self.client.get("/health")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok"})

    def test_error_inside_gives_500_with_short_message(self):
        client = TestClient(create_app(broken_answer), raise_server_exceptions=False)
        logging.disable(logging.CRITICAL)  # 일부러 낸 오류의 기록이 시험 출력에 섞이지 않게 합니다.
        try:
            response = client.post("/query", json={"question": "아무거나"})
        finally:
            logging.disable(logging.NOTSET)
        self.assertEqual(response.status_code, 500)
        self.assertIn("오류가 났습니다", response.json()["detail"])
        # 안쪽 오류 내용은 사용자에게 보여 주지 않습니다.
        self.assertNotIn("일부러 낸 오류", response.text)

    def test_app_import_does_not_load_the_model_library(self):
        # 앱을 불러오는 것만으로 Bedrock 라이브러리가 따라 불려 오면 안 됩니다.
        self.assertNotIn("langchain_aws", sys.modules)
        self.assertNotIn("boto3", sys.modules)


if __name__ == "__main__":
    unittest.main()
