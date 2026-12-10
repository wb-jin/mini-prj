"""RAGAS 지표 4종을 계산해 리포트로 저장합니다.

- 지표: context_recall, context_precision, faithfulness, answer_relevancy
- 채점 모델: Bedrock Claude Sonnet 4.5, 임베딩: Titan v2 (교육 저장소의 고정 스택)
- 문항: evaluation/test_queries.csv 의 positive, edge 문항
  (negative, guardrail 문항은 근거 글을 찾지 않거나 거절하는 문항이라 RAGAS 대상에서 뺍니다)
- 정답 예시: evaluation/ragas_references.csv (열: id, reference)
  context_recall 과 context_precision 은 정답 예시가 있어야 계산됩니다.
  정답 예시가 없는 문항은 faithfulness 와 answer_relevancy 만 계산합니다.

실행: (mini_prj 폴더에서)
    python -m evaluation.run_ragas --round 1            # 전체
    python -m evaluation.run_ragas --round 1 --limit 3  # 앞의 3건만 시험
"""

from __future__ import annotations

import argparse
import csv
import math
import sys
from datetime import datetime
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
EVAL_DIR = BASE_DIR / "evaluation"
QUERIES_PATH = EVAL_DIR / "test_queries.csv"
REFERENCES_PATH = EVAL_DIR / "ragas_references.csv"

MODEL_ID = "us.anthropic.claude-sonnet-4-5-20250929-v1:0"
EMBED_MODEL = "amazon.titan-embed-text-v2:0"
REGION = "us-east-1"

# RAGAS 대상 문항 유형
TARGET_CATEGORIES = {"positive", "edge"}


def _finished(result) -> bool:
    """Bedrock 응답이 끝까지 생성됐는지 알려 줍니다.

    ragas 는 OpenAI 식 종료 표시("stop")만 알아봐서, Bedrock 의 "end_turn" 을
    미완료로 잘못 봅니다. 길이 제한(max_tokens)으로 잘린 경우만 미완료로 처리합니다.
    """
    for generations in result.generations:
        for generation in generations:
            meta = getattr(getattr(generation, "message", None), "response_metadata", {}) or {}
            if meta.get("stopReason") == "max_tokens":
                return False
    return True


def make_judge():
    """채점에 쓰는 모델과 임베딩을 ragas 가 쓰는 모양으로 감싸서 돌려줍니다."""
    # 모듈을 불러올 때 실제 모델을 만들지 않도록 함수 안에서 만듭니다.
    from langchain_aws import BedrockEmbeddings, ChatBedrockConverse
    from ragas.embeddings import LangchainEmbeddingsWrapper
    from ragas.llms import LangchainLLMWrapper

    chat = ChatBedrockConverse(model=MODEL_ID, region_name=REGION, temperature=0, max_tokens=4096)
    embeddings = BedrockEmbeddings(model_id=EMBED_MODEL, region_name=REGION)
    return LangchainLLMWrapper(chat, is_finished_parser=_finished), LangchainEmbeddingsWrapper(embeddings)


def load_cases(limit: int | None = None) -> list[dict]:
    """평가 문항 중 RAGAS 대상만 읽고, 정답 예시가 있으면 붙입니다."""
    references: dict[str, str] = {}
    if REFERENCES_PATH.exists():
        with REFERENCES_PATH.open(encoding="utf-8", newline="") as f:
            references = {row["id"]: row["reference"].strip() for row in csv.DictReader(f) if row.get("reference")}
    with QUERIES_PATH.open(encoding="utf-8", newline="") as f:
        cases = [row for row in csv.DictReader(f) if row["category"] in TARGET_CATEGORIES]
    for case in cases:
        case["reference"] = references.get(case["id"], "")
    return cases[:limit] if limit else cases


def collect_answers(cases: list[dict], answer_fn=None) -> list[dict]:
    """문항마다 에이전트에 물어 답과 근거 글을 모읍니다."""
    if answer_fn is None:
        from src.agent import build_agent, run_query

        agent, collector = build_agent()
        answer_fn = lambda question: run_query(question, agent, collector)  # noqa: E731

    rows = []
    for case in cases:
        output = answer_fn(case["input"])
        contexts = [c["text"] for c in output["contexts"]]
        rows.append({**case, "answer": output["answer"], "contexts": contexts})
        print(f"[{case['id']:>2}] 근거 글 {len(contexts)}건 · {case['input'][:30]}")
    return rows


def score(rows: list[dict], llm=None, embeddings=None) -> list[dict]:
    """문항별 지표를 계산해 rows 에 붙여 돌려줍니다. 계산하지 못한 값은 None 입니다."""
    from ragas import EvaluationDataset, SingleTurnSample, evaluate
    from ragas.metrics import Faithfulness, LLMContextPrecisionWithReference, LLMContextRecall, ResponseRelevancy

    if llm is None or embeddings is None:
        llm, embeddings = make_judge()

    def run(subset: list[dict], metrics: list) -> None:
        if not subset:
            return
        samples = [
            SingleTurnSample(user_input=r["input"], response=r["answer"], retrieved_contexts=r["contexts"],
                             reference=r["reference"] or None)
            for r in subset
        ]
        result = evaluate(EvaluationDataset(samples=samples), metrics=metrics, llm=llm, embeddings=embeddings,
                          show_progress=False)
        for row, scores in zip(subset, result.scores):
            for name, value in scores.items():
                # 이름이 긴 지표는 가이드가 쓰는 이름으로 맞춥니다.
                key = "context_precision" if name.startswith("llm_context_precision") else name
                row[key] = None if value is None or (isinstance(value, float) and math.isnan(value)) else float(value)

    # 근거 글이 없는 문항(도구가 글을 찾지 못함)은 계산할 수 없으므로 뺍니다.
    with_contexts = [r for r in rows if r["contexts"]]
    run(with_contexts, [Faithfulness(), ResponseRelevancy()])
    run([r for r in with_contexts if r["reference"]], [LLMContextRecall(), LLMContextPrecisionWithReference()])
    return rows


METRICS = ["context_recall", "context_precision", "faithfulness", "answer_relevancy"]


def average(rows: list[dict], name: str) -> tuple[float | None, int]:
    values = [r[name] for r in rows if r.get(name) is not None]
    return (sum(values) / len(values) if values else None), len(values)


def write_report(round_no: int, rows: list[dict]) -> Path:
    """evaluation/ragas_round{N}.md 로 저장합니다."""
    path = EVAL_DIR / f"ragas_round{round_no}.md"
    fmt = lambda v: "-" if v is None else f"{v:.2f}"  # noqa: E731
    lines = [f"# {round_no}차 RAGAS 평가 결과", "",
             f"- 실행 시각: {datetime.now():%Y-%m-%d %H:%M}",
             f"- 대상: positive, edge 문항 {len(rows)}건 (근거 글이 있는 문항 {sum(1 for r in rows if r['contexts'])}건, "
             f"정답 예시가 있는 문항 {sum(1 for r in rows if r['reference'])}건)",
             "- 채점 모델: Bedrock Claude Sonnet 4.5, 임베딩: Titan v2", "",
             "## 평균", "", "| 지표 | 평균 | 계산한 문항 수 |", "|---|---|---|"]
    for name in METRICS:
        value, count = average(rows, name)
        lines.append(f"| {name} | {fmt(value)} | {count} |")
    lines += ["", "## 문항별", "", "| id | 질문 | " + " | ".join(METRICS) + " |", "|---|---|" + "---|" * len(METRICS)]
    for r in rows:
        lines.append(f"| {r['id']} | {r['input'][:28]} | " + " | ".join(fmt(r.get(n)) for n in METRICS) + " |")
    lines += ["", "값이 `-`인 칸은 계산하지 못한 것입니다. 근거 글을 찾지 못했거나 정답 예시가 없는 문항입니다."]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def main() -> None:
    parser = argparse.ArgumentParser(description="RAGAS 지표 4종 계산")
    parser.add_argument("--round", type=int, default=1, help="평가 차수")
    parser.add_argument("--limit", type=int, default=None, help="앞의 몇 건만 시험할 때")
    args = parser.parse_args()

    from dotenv import find_dotenv, load_dotenv

    load_dotenv(find_dotenv(usecwd=True))
    rows = score(collect_answers(load_cases(args.limit)))
    path = write_report(args.round, rows)
    for name in METRICS:
        value, count = average(rows, name)
        print(f"{name}: {'-' if value is None else f'{value:.2f}'} ({count}건)")
    print(f"리포트: {path.relative_to(BASE_DIR).as_posix()}")


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    main()
