"""Bedrock 모델을 만드는 곳. 에이전트, 근거 판정, 입력 검사가 모두 여기서 만든 모델을 씁니다.

모델 호출이 잠깐 막히거나(요청이 몰림) 응답이 오지 않을 때를 대비한 설정을 한 곳에 모아 둡니다.
"""

from __future__ import annotations

import os

MODEL_ID = "us.anthropic.claude-sonnet-4-5-20250929-v1:0"
# 근거 판정에 쓰는 모델. 찾아온 글로 답할 수 있는지만 가리는 일이라 작은 모델(Claude Haiku 4.5)을 씁니다.
# 평가 38문항을 두 번 돌려 Sonnet 으로 판정할 때와 통과 수(38/38)와 "검색 결과 없음" 판정이 모두 같았고,
# 평균 응답이 10.5초에서 9.5초로 줄었습니다(2026-12-11). 환경 변수 TENNIS_GROUNDING_MODEL 로 바꿀 수 있습니다.
HAIKU_MODEL_ID = "us.anthropic.claude-haiku-4-5-20251001-v1:0"
GROUNDING_MODEL_ID = os.environ.get("TENNIS_GROUNDING_MODEL") or HAIKU_MODEL_ID
REGION = "us-east-1"

# 호출이 실패하면 간격을 늘려 가며 다시 시도하는 횟수(처음 시도는 빼고 셈)
MAX_ATTEMPTS = 5
# 응답을 기다리는 시간(초). 서버는 질문을 한 번에 하나씩 처리하므로, 한 호출이 끝없이 걸려 있으면 뒤의 질문이 모두 멈춥니다.
READ_TIMEOUT_SECONDS = 90
CONNECT_TIMEOUT_SECONDS = 10


def bedrock_config():
    """다시 시도 횟수와 시간 제한을 담은 설정을 돌려줍니다."""
    from botocore.config import Config

    return Config(retries={"max_attempts": MAX_ATTEMPTS, "mode": "standard"},
                  read_timeout=READ_TIMEOUT_SECONDS, connect_timeout=CONNECT_TIMEOUT_SECONDS)


def chat_model(model: str | None = None, **options):
    """답을 쓰거나 판정하는 데 쓰는 모델을 만듭니다. 모듈을 불러올 때가 아니라 부를 때 만듭니다."""
    from langchain_aws import ChatBedrockConverse

    return ChatBedrockConverse(model=model or MODEL_ID, region_name=REGION, temperature=0, config=bedrock_config(), **options)
