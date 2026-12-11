"""실행 기록(트레이스). 질문 하나가 어떤 단계를 거쳐 답이 됐는지 남깁니다.

두 군데에 남깁니다.
1. 파일: trace_log.jsonl 에 질문 하나가 한 줄(JSON)로 쌓입니다. 키나 계정 없이 항상 남습니다.
2. LangSmith: .env 에 LANGSMITH_API_KEY 가 있을 때만 켜집니다. 켜지면 LangChain 이 모델 호출과 도구 호출을
   LangSmith 로 보내므로, 질문과 답의 내용이 LangSmith 서버에 저장됩니다. 키가 없으면 아무것도 보내지 않습니다.

응답의 trace(POST /query 가 돌려주는 것)와 같은 내용이고, 여기에 걸린 시간과 시각을 더합니다.
"""

from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path

TRACE_PATH = Path(__file__).resolve().parent.parent / "trace_log.jsonl"
LANGSMITH_PROJECT = "tennis-helper"
# 기록 한 줄이 지나치게 길어지지 않도록 자르는 길이
MAX_TEXT = 300


def _short(value) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    return text if len(text) <= MAX_TEXT else text[: MAX_TEXT - 1] + "…"


def trace_record(question: str, result: dict, seconds: float, session_id: str | None = None, now: datetime | None = None) -> dict:
    """질문 하나의 실행 기록을 만듭니다. 개인정보와 자격증명 모양은 가린 뒤에 적습니다."""
    from .guards import mask_pii

    steps = [
        {"step": step.get("step", ""), "input": _short(mask_pii(_short(step.get("input", "")))), "output": _short(mask_pii(_short(step.get("output", ""))))}
        for step in result.get("trace", [])
    ]
    first = steps[0] if steps else {}
    return {
        "time": (now or datetime.now()).isoformat(timespec="seconds"),
        "question": _short(mask_pii(question)),
        "has_session": bool(session_id),
        "seconds": round(seconds, 2),
        "blocked": first.get("step") == "input_guard" and first.get("output", "").startswith("차단"),
        "steps": steps,
        "tools": [s["step"] for s in steps if s["step"] not in ("input_guard", "grounding_check")],
        "context_ids": [c.get("doc_id", "") for c in result.get("contexts", [])],
        "answer_chars": len(result.get("answer", "")),
    }


def write_trace(question: str, result: dict, seconds: float, session_id: str | None = None, path: Path | None = None) -> bool:
    """실행 기록 한 줄을 파일에 보탭니다. 기록에 실패해도 답은 나가야 하므로 오류를 올리지 않습니다."""
    try:
        record = trace_record(question, result, seconds, session_id)
        with (path or TRACE_PATH).open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
        return True
    except Exception:
        return False


def trace_inputs(question, session_id=None) -> dict:
    """LangSmith 에 남길 입력. 질문의 개인정보와 자격증명 모양은 가린 뒤에 보냅니다."""
    from .guards import mask_pii

    return {"question": mask_pii(question) if isinstance(question, str) else question, "has_session": bool(session_id)}


def as_one_trace(fn, enabled: bool, name: str = "tennis-helper 질문"):
    """질문 하나를 LangSmith 의 기록 한 줄로 묶습니다.

    묶지 않으면 에이전트 실행과 근거 판정이 따로따로 올라가 어느 것이 같은 질문인지 알기 어렵습니다.
    LangSmith 가 꺼져 있으면 함수를 그대로 돌려줍니다.
    """
    if not enabled:
        return fn
    try:
        from langsmith import traceable
    except Exception:
        return fn

    def inputs(values: dict) -> dict:
        # 질문과 대화 번호가 있는지만 남깁니다. 대화 번호 자체와 화면 알림 함수는 남기지 않습니다.
        return trace_inputs(values.get("question"), values.get("session_id"))

    def outputs(result) -> dict:
        if not isinstance(result, dict):
            return {"result": str(result)[:MAX_TEXT]}
        return {"answer": result.get("answer", ""), "steps": [s.get("step") for s in result.get("trace", [])],
                "context_ids": [c.get("doc_id") for c in result.get("contexts", [])]}

    return traceable(name=name, run_type="chain", process_inputs=inputs, process_outputs=outputs)(fn)


def setup_langsmith(environ=None) -> bool:
    """LangSmith 키가 있으면 LangSmith 기록을 켭니다. 켰으면 True 를 돌려줍니다.

    키(LANGSMITH_API_KEY 또는 예전 이름 LANGCHAIN_API_KEY)가 없으면 아무것도 바꾸지 않습니다.
    사용자가 LANGSMITH_TRACING 을 직접 "false" 로 적어 두었으면 켜지 않습니다.
    """
    environ = os.environ if environ is None else environ
    key = environ.get("LANGSMITH_API_KEY") or environ.get("LANGCHAIN_API_KEY")
    if not key:
        return False
    if environ.get("LANGSMITH_TRACING", "").lower() in ("false", "0", "no"):
        return False
    environ["LANGSMITH_TRACING"] = "true"
    environ.setdefault("LANGSMITH_PROJECT", LANGSMITH_PROJECT)
    return True
