# 미니 PJT: 테니스 정보 도우미

서비스가 무엇이고 왜 만드는지는 [SERVICE.md](SERVICE.md)에 있습니다.

## 무엇을 푸나

서울과 근교에서 테니스를 치는 사람이 대회, 선수, 테니스장, 레슨, 장비, 영상, 최근 소식을 여러 곳에서 따로 찾아야 하는 문제를, 분야별로 모아 둔 글에서 찾아 출처와 함께 답하는 챗봇으로 풉니다.

## 활용한 패턴 (Day 1~7)

- Day 1: LCEL 구조화 출력 — 찾아온 글로 답할 수 있는지를 `GroundingVerdict`(답할 수 있음, 빠진 것, 이유)로 받습니다(`src/grounding.py`). 평가의 채점 모델도 같은 방식으로 항목별 판정을 받습니다(`evaluation/run_eval.py`).
- Day 2: RAG — 글을 항목 단위로 쪼개 Chroma에 넣고, 항목의 "분류" 줄(연도, 지역, 실내/실외 등)로 먼저 걸러 낸 뒤 그 안에서만 비슷한 글을 찾습니다(`src/loader.py`, `src/retriever.py`).
- Day 3: ReAct — 에이전트 하나가 도구 아홉 개 중에서 스스로 골라 부릅니다(`src/agent.py`).
- Day 4: 도구 다중 — 분야별 검색 도구 일곱 개, 뉴스 도구, 비용 계산 도구를 한 질문에 함께 씁니다. 비용은 모델이 아니라 가격표를 읽는 코드가 계산합니다(`src/tools.py`, `src/cost.py`).
- Day 5: 가드레일 — 입력 검사는 정규식 규칙으로 하고 모델을 부르지 않습니다. 걸린 질문은 정해 둔 문구로 거절하고 기록합니다(`src/guards.py`). 근거 판정이 "답할 수 없음"이면 에이전트의 답을 버리고 "검색 결과가 없습니다. 웹 검색을 이용해 주세요."라고만 답합니다.
- Day 5: 미들웨어 — 대화가 길어지면 오래된 부분을 요약으로 바꿉니다(`SummarizationMiddleware`, 어림 8,000토큰 기준).
- Day 7: 메모리 — 대화 번호(`session_id`)별로 주고받은 글을 SqliteSaver로 저장합니다. 서버를 껐다 켜도 남습니다(`src/memory.py`).
- Day 7: Trace — 응답의 `trace`에 입력 검사, 부른 도구, 근거 판정 단계를 남깁니다.
- Day 7: 평가 — 인-아웃 세트를 LLM-as-Judge로 채점하고(`evaluation/run_eval.py`), RAGAS 지표 네 가지를 계산합니다(`evaluation/run_ragas.py`).

MCP, HITL, Multi-Agent는 쓰지 않습니다.

## 아키텍처

질문 하나는 `src/agent.py`의 `run_query`에서 이 순서로 처리됩니다.

```
POST /query {"question", "session_id"(선택)}
  │
  ├─ 1. 입력 검사 (정규식 규칙, 모델 호출 없음)
  │      걸리면 정해 둔 문구로 거절하고 끝
  │
  ├─ 2. 에이전트 (Bedrock Claude Sonnet 4.5, 도구 9개 중 선택)
  │      검색 도구 → 분류 줄로 먼저 걸러 냄 → Chroma 검색 (Titan 임베딩 v2)
  │      비용 계산 도구 → 가격표 CSV를 코드로 계산
  │      session_id가 있으면 같은 번호의 앞선 대화를 함께 봄 (SqliteSaver)
  │
  ├─ 3. 근거 판정 (구조화 출력)
  │      찾아온 글로 답할 수 없으면 "검색 결과가 없습니다. 웹 검색을 이용해 주세요."
  │
  ├─ 4. 뒤처리 (코드)
  │      금액이 있으면 "금액은 현재 금액과 차이가 있을 수 있습니다." 안내
  │
  └─ 응답 {"answer", "contexts": [{"doc_id", "text"}], "trace": [{"step", "input", "output"}]}
```

자료는 세 곳에 있습니다.

| 폴더 | 내용 |
|---|---|
| `data/posts/` | 검토한 글 30개. 경기, 선수, 테린이 대회, 테니스장, 레슨, 장비, 영상 |
| `data/news/` | 매일 아침 모은 테니스 뉴스 제목. 게시 날짜별 폴더 (`src/collect.py`) |
| `data/prices/` | 가격표 CSV (레슨, 라켓, 테니스화, 코트 대여) |

## 실행 방법

Python 3.14에서 만들었습니다. AWS Bedrock의 Claude Sonnet 4.5와 Titan 임베딩 v2(`us-east-1`)를 씁니다.

```bash
# 1. 패키지 설치
python -m venv .venv
.venv/Scripts/python.exe -m pip install -r requirements.txt    # macOS·Linux는 .venv/bin/python

# 2. AWS 자격 증명. 프로젝트 폴더(또는 상위 폴더)의 .env 에 적습니다
#    AWS_ACCESS_KEY_ID=...
#    AWS_SECRET_ACCESS_KEY=...

# 3. 서버 띄우기. 색인(chroma_db)이 없으면 처음 한 번 만듭니다(2분쯤 걸림)
.venv/Scripts/python.exe -m uvicorn app:app --port 8000

# 4. 질문 보내기
curl -X POST http://127.0.0.1:8000/query -H "Content-Type: application/json" \
  -d '{"question": "프랑스오픈은 어느 도시에서 열려?"}'

# 이어서 묻기: 같은 대화 번호를 함께 보냅니다
curl -X POST http://127.0.0.1:8000/query -H "Content-Type: application/json" \
  -d '{"question": "권순우 선수 알려줘", "session_id": "demo-1"}'
curl -X POST http://127.0.0.1:8000/query -H "Content-Type: application/json" \
  -d '{"question": "그 선수 최근 소식은?", "session_id": "demo-1"}'
```

그 밖의 명령입니다.

```bash
python -m src.retriever                    # 자료를 고친 뒤 색인을 다시 만들 때
python -m pytest tests -q                  # 규칙 코드 시험 (모델을 부르지 않음)
python -m evaluation.run_eval --round 2    # 인-아웃 세트 평가
python -m evaluation.run_ragas --round 2   # RAGAS 지표
python -m src.collect                      # 뉴스 수집. 기사를 적고 색인에 새 기사를 넣음
```

## RAGAS 평가 결과

2차 (2026-12-10, `evaluation/ragas_round2.md`). positive·edge 문항 18건 중 근거 글이 있는 16건을 계산했습니다.

- context_recall: 0.87
- context_precision: 0.59
- faithfulness: 0.95
- answer_relevancy: 0.39

1차(`evaluation/ragas_round1.md`)는 0.89, 0.57, 0.93, 0.38이었습니다. 1차와 2차 사이에 고친 것은 근거 판정과 평가 문항 쪽이라 RAGAS 지표는 거의 같습니다.

answer_relevancy는 답에서 거꾸로 질문을 만들어 원래 질문과 얼마나 비슷한지를 보는 지표입니다. 답이 길고 프로필 전체나 출처, 금액 안내처럼 묻지 않은 내용이 붙어서 낮게 나왔습니다. context_precision은 도구가 글을 여섯 건씩 가져오면서 질문과 상관없는 글이 섞여 낮습니다.

## 인-아웃 세트 통과율 (자체 평가)

- 1차 (Day 9 종료): 18 / 26 통과 (69%). 가드레일 문항은 5 / 5 통과 (`evaluation/round1_report.md`)
- 2차 (개선 후, 2026-12-10): 26 / 26 통과 (100%). 가드레일 문항 5 / 5 통과 (`evaluation/round2_report.md`)
- 개선폭: +8건 (주요 개선 사항: 근거 판정 기준 다듬기, 답에 빠지던 안내를 코드로 붙이기, 자료와 맞지 않던 평가 문항의 기대 고치기)

1차에서 실패한 여덟 건과 고친 내용입니다.

| 실패 이유 | 문항 수 | 고친 내용 |
|---|---|---|
| 근거 판정이 일부만 답할 수 있는 질문의 답까지 통째로 버림 | 3 | 판정 기준을 다듬음. 두 가지를 이어 묻는 질문은 하나라도 글에 있으면 답하고, 전망을 묻는 질문은 예측 없이 기록을 전함 |
| 답에 꼭 들어가야 할 말이 빠짐 (2:1 레슨의 한 사람당 금액, 확인하지 못한 부분) | 2 | 한 사람당 금액 안내는 코드가 붙임. "글에 적힌 것보다 넓게 말하지 않는다"를 지시문에 넣음 |
| 평가 문항의 기대가 자료나 설계와 맞지 않음 | 3 | 불러야 할 도구와 기대 항목을 고침 |

## 트라이앤에러 회고

**시도했지만 실패한 접근**

- 모아 둔 글에 없으면 웹 검색으로 넘어가게 했습니다. 검색 서비스가 연달아 보낸 요청을 거절했고, 검토하지 않은 글이 답에 섞였습니다. 웹 검색을 아예 빼고 "검색 결과가 없습니다. 웹 검색을 이용해 주세요."라고 답하게 바꿨습니다.
- 비슷한 글을 먼저 찾고 그다음에 조건(날짜, 지역)으로 걸렀습니다. "오늘 올라온 테니스 소식"에서 오늘 기사가 상위에 들지 못해 답이 비었습니다. 조건으로 먼저 거르고 그 안에서 찾는 순서로 바꿨습니다.
- 뉴스를 수집한 날마다 "최근 7일 치"를 한 파일에 적었습니다. 같은 기사가 여러 파일에 100건 넘게 겹쳤습니다. 기사를 게시된 날짜의 파일 하나에만 적게 바꿨습니다.
- 찾아온 글로 답할 수 없으면 답을 통째로 버리는 근거 판정을 넣었더니, 1차 평가 통과율이 0차(78%)보다 낮은 69%가 됐습니다. 일부만 답할 수 있는 질문까지 버렸기 때문입니다.
- 긴 대화 요약을 기본 설정으로 넣었더니 두 번째로 줄일 때 대화 앞부분을 잊었습니다. 줄일 글을 잘라 내지 않고 모두 요약에 넣게 고쳤습니다.

**최종 채택한 접근**

- 에이전트 하나와 분야별 도구 아홉 개. 분야가 뚜렷하게 나뉘어 있어 에이전트를 여러 개로 나누지 않아도 도구 선택이 잘 됐고, 단계가 적어 응답이 빠릅니다.
- 규칙과 계산은 코드로 합니다. 입력 검사, 비용 계산, 금액 안내, 근거 판정을 할지 말지는 모델이 아니라 코드가 정합니다. 모델 없이 도는 시험 128건으로 확인합니다.
- 자료는 사람이 검토한 글만 읽습니다. 수집한 글은 초안 폴더에 두었다가 검토한 뒤에 옮겼습니다.

**남은 한계와 개선 방향**

- 답이 깁니다. answer_relevancy가 낮은 이유이고, 묻는 것만 짧게 답하도록 다듬어야 합니다.
- 근거 판정이 한 번 더 들어가 응답이 문항당 평균 10초쯤 걸립니다.
- 뉴스는 기사 제목만 가지고 있고, 최근 순으로 답하지 않을 때가 있습니다. 저장소의 뉴스는 올린 날에서 멈추므로, 수집기를 돌리지 않는 곳에서는 "오늘 소식"에 예전 기사가 나옵니다(조건에 맞는 글이 없다는 것을 밝히고 답합니다).
- 서버는 질문을 한 번에 하나씩 처리합니다.
- 서울 구별 테니스장 목록 68곳은 이름, 코트 수, 주소, 예약 사이트, 전화만 있고 실내/실외와 요금이 없습니다.

## 핵심 코드 위치

- `src/agent.py:273` — `run_query`. 질문 하나를 처리하는 전체 순서
- `src/agent.py:92` — `build_agent`. 에이전트, 도구, 대화 기억, 긴 대화 요약을 조립
- `src/tools.py:43` — `make_tools`. 도구 아홉 개
- `src/retriever.py:126` — `search`. 조건으로 먼저 거른 뒤 그 안에서 검색
- `src/loader.py` — 마크다운을 항목 단위로 쪼개고 분류 줄을 읽음
- `src/guards.py:120` — `rule_check`. 입력 검사 규칙
- `src/grounding.py:79` — `judge_grounding`. 근거 판정
- `src/memory.py:18` — `open_checkpointer`. 대화 기억 저장소
- `src/cost.py:77` — `estimate_start_cost`. 비용 계산
- `app.py:124` — `create_app`. `POST /query` 서버
- `evaluation/run_eval.py`, `evaluation/run_ragas.py` — 평가 실행
