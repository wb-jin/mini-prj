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
import json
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

    # 긴 답의 faithfulness 를 계산할 때 채점 모델의 응답이 잘리지 않도록 넉넉히 둡니다.
    chat = ChatBedrockConverse(model=MODEL_ID, region_name=REGION, temperature=0, max_tokens=8192)
    embeddings = BedrockEmbeddings(model_id=EMBED_MODEL, region_name=REGION)
    return LangchainLLMWrapper(chat, is_finished_parser=_finished), LangchainEmbeddingsWrapper(embeddings)


KOREAN_QUESTION_RULE = " Write the generated question in Korean, the same language as the answer."


def relevancy_metrics() -> list:
    """answer_relevancy 지표 두 개를 돌려줍니다.

    이 지표는 답을 보고 "이 답의 질문은 무엇이었을까"를 되짚어 만든 뒤 원래 질문과 견줍니다.
    ragas 의 지시문이 영어라서 되짚은 질문이 영어로 만들어지는데, 그러면 뜻이 같아도 한국어 질문과의
    유사도가 낮게 나옵니다(2차 평가의 0.39). 그래서 질문을 한국어로 만들게 한 것을 answer_relevancy 로 쓰고,
    고치기 전 방식은 견주어 볼 수 있게 answer_relevancy_en 으로 함께 남깁니다.
    """
    import copy

    from ragas.metrics import ResponseRelevancy

    korean = ResponseRelevancy(name="answer_relevancy")
    # 지시문 객체는 지표들이 함께 쓰는 것이라, 복사본을 만들어 고칩니다.
    korean.question_generation = copy.deepcopy(korean.question_generation)
    korean.question_generation.instruction += KOREAN_QUESTION_RULE
    return [korean, ResponseRelevancy(name="answer_relevancy_en")]


KOREAN_CLAIM_RULE = " Write every claim in Korean, the same language as the input text."


def metric_key(name: str) -> str:
    """ragas 가 돌려주는 지표 이름을 리포트에서 쓰는 이름으로 맞춥니다.

    ragas 는 일부 지표 이름 뒤에 설정을 붙입니다(예: "factual_correctness(mode=recall)"). 그 부분을 떼어 냅니다.
    """
    name = name.split("(")[0]
    return "context_precision" if name.startswith("llm_context_precision") else name


EXAMPLE_MARK = "예: "


def core_reference(reference: str) -> str:
    """정답 예시에서 "예: "로 시작하는 줄을 뺀 글을 돌려줍니다.

    해당하는 곳이 많은 질문(테니스장, 레슨, 매장, 영상)에는 챗봇이 몇 곳만 예로 듭니다. 정답 예시와 다른 곳을
    예로 들어도 맞는 답이므로, 예로 든 줄은 "답에 담겼는가"를 따지지 않습니다. 예로 든 곳이 실제 자료에 있는지는
    faithfulness 가 봅니다.
    """
    return "\n".join(line for line in reference.split("\n") if not line.strip().startswith(EXAMPLE_MARK)).strip()


def coverage_score(verdicts) -> float | None:
    """정답 예시에서 뽑은 주장마다 "답에 들어 있는가"를 판정한 결과로 점수를 냅니다. 들어 있는 주장의 비율입니다."""
    verdicts = [bool(v) for v in verdicts]
    return round(sum(verdicts) / len(verdicts), 2) if verdicts else None


def coverage_metric():
    """reference_coverage: 정답 예시의 내용이 답에 얼마나 담겼는지 재는 지표를 돌려줍니다.

    ragas 의 factual_correctness(recall) 는 "답의 주장 가운데 정답 예시로 뒷받침되는 것"을 세어 점수를 냅니다.
    정답 예시는 핵심만 적은 짧은 글이라, 답이 맞아도 정답 예시보다 자세하면 뒷받침되는 주장이 0개가 되어 0점이 됩니다
    ("테니스메트로 서초점 주소" 문항). 그래서 방향을 바꿔, 정답 예시의 주장이 답에 들어 있는 비율을 잽니다.
    주장을 뽑고 판정하는 일은 ragas 의 지시문을 그대로 씁니다.
    """
    from ragas.metrics import FactualCorrectness

    class ReferenceCoverage(FactualCorrectness):
        async def _single_turn_ascore(self, sample, callbacks) -> float:
            core = core_reference(sample.reference)
            if not core:  # 예로 든 줄만 있는 정답 예시는 계산하지 않습니다.
                return float("nan")
            claims = await self.decompose_claims(core, callbacks)
            if not claims:
                return float("nan")
            verdicts = await self.verify_claims(premise=sample.response, hypothesis_list=claims, callbacks=callbacks)
            if len(verdicts) != len(claims):  # 판정이 주장 수와 맞지 않으면 계산하지 못한 것으로 둡니다.
                return float("nan")
            return coverage_score(verdicts)

    metric = ReferenceCoverage(name="reference_coverage")
    # 주장을 영어로 옮겨 적는 일이 있어서 한국어로 적게 합니다.
    metric.claim_decomposition_prompt.instruction += KOREAN_CLAIM_RULE
    return metric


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
    from ragas.metrics import FactualCorrectness, Faithfulness, LLMContextPrecisionWithReference, LLMContextRecall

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
                row[metric_key(name)] = None if value is None or (isinstance(value, float) and math.isnan(value)) else float(value)

    # 근거 글이 없는 문항(도구가 글을 찾지 못함)은 계산할 수 없으므로 뺍니다.
    with_contexts = [r for r in rows if r["contexts"]]
    run(with_contexts, [Faithfulness(), *relevancy_metrics()])
    # reference_coverage 는 정답 예시의 내용이 답에 담긴 비율입니다. ragas 의 factual_correctness(recall) 는
    # 견주어 볼 수 있게 함께 계산합니다(coverage_metric 의 설명 참고).
    run([r for r in with_contexts if r["reference"]],
        [LLMContextRecall(), LLMContextPrecisionWithReference(), coverage_metric(), FactualCorrectness(mode="recall")])
    return rows


METRICS = ["context_recall", "context_precision", "faithfulness", "answer_relevancy", "reference_coverage"]
# 리포트에 견주어 보려고 함께 적는 값. answer_relevancy_en 은 2차 평가까지 쓰던, 되짚은 질문을 영어로 만드는 방식이고
# factual_correctness 는 ragas 의 계산식 그대로입니다.
EXTRA_METRICS = ["answer_relevancy_en", "factual_correctness"]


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
    shown = METRICS + EXTRA_METRICS
    for name in shown:
        value, count = average(rows, name)
        lines.append(f"| {name} | {fmt(value)} | {count} |")
    lines += ["", "- answer_relevancy: 답에서 되짚어 만든 질문이 원래 질문과 얼마나 비슷한지. 되짚은 질문을 한국어로 만들게 해서 잽니다.",
              "- answer_relevancy_en: 2차 평가까지 쓰던 방식. 되짚은 질문이 영어로 만들어져 한국어 질문과의 유사도가 낮게 나옵니다. 견주어 보려고 남깁니다.",
              "- reference_coverage: 정답 예시에서 뽑은 주장 가운데 답에 들어 있는 것의 비율. 답이 정답 예시의 내용을 얼마나 담았는지 봅니다. "
              "정답 예시에서 \"예: \"로 시작하는 줄(여러 곳 가운데 예로 든 곳)은 빼고 셉니다. 챗봇이 다른 곳을 예로 들어도 맞는 답이기 때문입니다.",
              "- factual_correctness: ragas 의 계산식(recall) 그대로. 답의 주장 가운데 정답 예시로 뒷받침되는 것을 세기 때문에, "
              "정답 예시가 짧으면 맞는 답도 낮게 나옵니다. 견주어 보려고 남깁니다."]
    lines += ["", "## 문항별", "", "| id | 질문 | " + " | ".join(shown) + " |", "|---|---|" + "---|" * len(shown)]
    for r in rows:
        lines.append(f"| {r['id']} | {r['input'][:28]} | " + " | ".join(fmt(r.get(n)) for n in shown) + " |")
    lines += ["", "값이 `-`인 칸은 계산하지 못한 것입니다. 근거 글을 찾지 못했거나 정답 예시가 없는 문항입니다."]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def main() -> None:
    parser = argparse.ArgumentParser(description="RAGAS 지표 5종 계산")
    parser.add_argument("--round", type=int, default=1, help="평가 차수")
    parser.add_argument("--limit", type=int, default=None, help="앞의 몇 건만 시험할 때")
    args = parser.parse_args()

    from dotenv import find_dotenv, load_dotenv

    load_dotenv(find_dotenv(usecwd=True))
    rows = score(collect_answers(load_cases(args.limit)))
    path = write_report(args.round, rows)
    # 점수가 이상할 때 어떤 답을 채점했는지 볼 수 있게, 답과 점수를 따로 적어 둡니다(저장소에는 올리지 않음).
    saved = [{k: v for k, v in row.items() if k != "contexts"} | {"context_count": len(row["contexts"])} for row in rows]
    (EVAL_DIR / f"ragas_round{args.round}_results.json").write_text(json.dumps(saved, ensure_ascii=False, indent=1), encoding="utf-8")
    for name in METRICS:
        value, count = average(rows, name)
        print(f"{name}: {'-' if value is None else f'{value:.2f}'} ({count}건)")
    print(f"리포트: {path.relative_to(BASE_DIR).as_posix()}")


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    main()
