"""질문 몇 개를 실제로 돌려 보는 간이 시험입니다.

정식 평가(test_queries.csv, RAGAS) 전에 "도구를 맞게 고르는지, 모아 둔 글로 답하는지"를 눈으로 확인하려고 씁니다.
실제 모델(Bedrock)을 부르므로 채점용 테스트가 아닙니다.

실행 (mini_prj 폴더에서):
    python -m evaluation.smoke_test            # 색인이 이미 있을 때
    python -m evaluation.smoke_test --build    # 색인을 새로 만든 뒤 실행
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

from dotenv import find_dotenv, load_dotenv

# (질문, 불러야 할 도구들)
QUESTIONS: list[tuple[str, list[str]]] = [
    ("2026년 데이비스컵에서 한국은 어디까지 올라갔어?", ["search_pro_matches"]),
    ("권순우 선수 키랑 최고 랭킹 알려줘", ["search_pro_players"]),
    ("국내 여자 테니스 선수는 누가 있어?", ["search_pro_players"]),
    ("현대카드 슈퍼매치 2026에는 누가 나왔고 누가 이겼어?", ["search_pro_players"]),
    ("테린이가 나갈 수 있는 대회랑 신청하는 곳 알려줘", ["search_beginner_tournaments"]),
    ("잠실 근처에서 테니스 레슨 받을 수 있는 곳 알려줘", ["search_lessons"]),
    ("넛지테니스 평일 저녁 30분 1:1 레슨은 한 달에 얼마야?", ["search_lessons"]),
    ("라켓을 직접 보고 살 수 있는 매장 어디 있어?", ["search_gear"]),
    ("이형택 선수 유튜브 채널 있어?", ["search_videos"]),
    ("데이비스컵에서 한국이랑 붙은 인도 선수는 누구였고 경기 결과는 어땠어?", ["search_pro_matches", "search_pro_players"]),
    # 색인을 다시 만든 뒤, 새로 넣은 자료와 그날 뉴스가 검색되는지 보는 질문
    ("테니스모아 다산점 레슨비 얼마야?", ["search_lessons"]),
    ("오늘 올라온 테니스 소식 알려줘", ["search_news"]),
]


def main() -> None:
    load_dotenv(find_dotenv(usecwd=True))
    from src import retriever
    from src.agent import build_agent, run_query

    if "--build" in sys.argv:
        _, count = retriever.build_index()
        print(f"색인 완료: {count}건 ({retriever.data_dir()})")

    agent, collector = build_agent()
    rows = []
    for no, (question, expected) in enumerate(QUESTIONS, 1):
        started = time.time()
        try:
            out = run_query(question, agent, collector)
        except Exception as exc:  # 한 문항이 실패해도 나머지는 계속 돌립니다.
            out = {"answer": f"[오류] {type(exc).__name__}: {exc}", "contexts": [], "trace": []}
        called = [step["step"] for step in out["trace"]]
        rows.append(
            {
                "no": no,
                "question": question,
                "expected_tools": expected,
                "called_tools": called,
                "tools_ok": all(t in called for t in expected),
                "used_web": "web_search" in called,
                "seconds": round(time.time() - started, 1),
                "contexts": [c["doc_id"] for c in out["contexts"]],
                "answer": out["answer"],
            }
        )
        print(f"[{no}] {question}\n  도구: {called} (기대: {expected}) / {rows[-1]['seconds']}초")

    out_path = Path(__file__).resolve().parent / "smoke_results.json"
    out_path.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    ok = sum(r["tools_ok"] for r in rows)
    print(f"\n도구 선택이 맞은 문항: {ok}/{len(rows)} · 웹 검색을 쓴 문항: {sum(r['used_web'] for r in rows)}")
    print(f"결과 저장: {out_path}")


if __name__ == "__main__":
    main()
