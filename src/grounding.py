"""근거 판정: 찾아온 글만으로 질문에 답할 수 있는지 봅니다.

SERVICE.md 4절 1번 "지어내지 않는다"를 지키기 위한 단계입니다.
에이전트가 스스로 "글에 답이 있나"를 가늠하게 두면, 글에 답이 없는데도 그대로 답하는 일이 있습니다.
그래서 판정을 따로 떼어, 예/아니오와 이유를 정해진 모양(구조화 출력)으로 받습니다.

구조: 지시문 -> 모델(구조화 출력)을 이은 사슬(LCEL)입니다.
evaluation/run_eval.py 의 채점 모델, ref/llm_judge.py 와 같은 방식입니다.

모델은 모듈을 불러올 때 만들지 않고 judge_grounding 안에서 만듭니다.
llm 인자로 가짜 모델을 넣으면 실제 호출 없이 시험할 수 있습니다.
"""

from __future__ import annotations

from pydantic import BaseModel, Field


# 모델에 넘기는 글의 양을 줄이는 한도. 도구가 한 번에 6건을 가져오므로 보통은 전부 들어갑니다.
MAX_CONTEXTS = 8
MAX_CHARS_PER_CONTEXT = 1500

SYSTEM_TEXT = """너는 검색으로 찾아온 글이 사용자의 질문에 답하기에 충분한지 판정한다. 답을 쓰지 말고 판정만 한다.

[판정 기준]
- 글에 질문의 답이 직접 적혀 있으면 answerable 은 true 다.
- 관련된 글은 있지만 묻는 내용이 적혀 있지 않으면 false 다. 상식이나 추측으로 채워야 하면 false 다.
- 질문이 여러 가지를 묻는데 묻는 핵심이 글에 있으면 true 로 보고, 빠진 부분을 missing 에 적는다. 핵심이 글에 없을 때만 false 다.
- 질문이 두 가지를 이어서 묻는 경우(예: 선수가 쓰는 라켓과 그것을 살 수 있는 곳)에는 그중 하나라도 글에 있으면 true 로 보고, 글에 없는 쪽을 missing 에 적는다.
- 누가 이길지나 경기 전망을 묻는 질문은 예측이 글에 없어도 된다. 답은 예측하지 않고 기록만 전하기 때문이다. 관련 전적, 순위, 경기 결과, 일정 같은 기록이 글에 하나라도 있으면 true 로 보고 missing 에 "전망"이라고 적는다. 다음 경기의 일정이나 상대가 글에 없어도, 그 팀이나 선수의 지난 경기 기록이 있으면 true 다. 관련 기록이 하나도 없을 때만 false 다.
- 최근 뉴스 글에는 기사 제목, 게시 시각, 매체, 링크만 있다. 최근 소식이나 뉴스를 알려 달라는 질문은 묻는 대상과 관련된 기사 제목이 있으면 true 다. 기사 본문이 없다는 이유로 false 로 하지 않는다. 제목에 없는 구체적인 내용(점수, 경기 내용 등)을 묻는 질문이면 false 다.
- 질문에 "앞선 질문", "앞선 답", "앞선 대화 요약"이 함께 적혀 있으면, "그 선수", "거기", "그거" 같은 말이 무엇을 가리키는지 알아내는 데만 쓴다. 판정은 "이번 질문"에 대해서만 하고, 앞선 답에 적힌 내용은 근거로 삼지 않는다. 근거는 [찾아온 글]뿐이다.
- 글에 적힌 것만 본다. 네가 알고 있는 지식은 쓰지 않는다.

[적는 방법]
- missing: 답하는 데 빠진 정보를 짧게 적는다. answerable 이 true 면 빈칸으로 둔다.
- reason: 판정 이유를 한국어 한 문장으로 적는다."""

HUMAN_TEXT = """[질문]
{question}

[찾아온 글]
{contexts}"""


class GroundingVerdict(BaseModel):
    """근거 판정 결과."""

    answerable: bool = Field(description="찾아온 글만으로 질문에 답할 수 있으면 true")
    missing: str = Field(default="", description="답하는 데 빠진 정보. 답할 수 있으면 빈칸")
    reason: str = Field(description="판정 이유 한 문장")


def _default_llm():
    from .models import GROUNDING_MODEL_ID, chat_model

    return chat_model(GROUNDING_MODEL_ID)


def _fallback_llm():
    from .models import chat_model

    return chat_model()


def format_contexts(contexts: list[dict]) -> str:
    """찾아온 글을 모델에 넘길 글로 묶습니다. 너무 많거나 긴 글은 줄입니다."""
    parts = []
    for number, context in enumerate(contexts[:MAX_CONTEXTS], start=1):
        text = (context.get("text") or "")[:MAX_CHARS_PER_CONTEXT]
        parts.append(f"<글 번호=\"{number}\">\n{text}\n</글>")
    return "\n\n".join(parts)


def build_chain(llm=None):
    """판정 사슬을 만듭니다: 지시문 -> 모델(구조화 출력)."""
    from langchain_core.prompts import ChatPromptTemplate

    prompt = ChatPromptTemplate.from_messages([("system", SYSTEM_TEXT), ("human", HUMAN_TEXT)])
    return prompt | (llm or _default_llm()).with_structured_output(GroundingVerdict)


def judge_grounding(question: str, contexts: list[dict], llm=None) -> GroundingVerdict:
    """찾아온 글만으로 질문에 답할 수 있는지 판정합니다.

    Args:
        question: 사용자 질문
        contexts: 찾아온 글 목록. [{"doc_id", "text"}]
        llm: 판정에 쓸 모델. 주지 않으면 근거 판정용 모델(Claude Haiku 4.5)을 만듭니다.
             그 모델을 쓸 수 없으면(계정에 사용 권한이 없는 경우 등) 답을 쓰는 모델로 한 번 더 판정합니다.
    """
    # 찾아온 글이 없다는 것은 코드로 알 수 있으므로 모델을 부르지 않습니다.
    if not contexts or not any((c.get("text") or "").strip() for c in contexts):
        return GroundingVerdict(answerable=False, missing="찾아온 글이 없음", reason="도구가 찾아온 글이 한 건도 없습니다.")

    payload = {"question": question, "contexts": format_contexts(contexts)}
    try:
        return build_chain(llm).invoke(payload)
    except Exception as error:
        if llm is None:
            # 근거 판정용 모델이 안 되면 답을 쓰는 모델로 한 번 더 해 봅니다.
            try:
                return build_chain(_fallback_llm()).invoke(payload)
            except Exception as second:
                error = second
        # 판정이 고장 나도 챗봇이 답을 못 하게 되지는 않게, 답할 수 있는 것으로 보고 넘어갑니다.
        return GroundingVerdict(answerable=True, missing="", reason=f"판정 실패로 그대로 진행합니다: {type(error).__name__}")
