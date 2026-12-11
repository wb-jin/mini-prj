"""Bedrock 모델을 만드는 곳. 에이전트, 근거 판정, 입력 검사가 모두 여기서 만든 모델을 씁니다.

모델 호출이 잠깐 막히거나(요청이 몰림) 응답이 오지 않을 때를 대비한 설정을 한 곳에 모아 둡니다.
"""

from __future__ import annotations

MODEL_ID = "us.anthropic.claude-sonnet-4-5-20250929-v1:0"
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


def chat_model(**options):
    """답을 쓰거나 판정하는 데 쓰는 모델을 만듭니다. 모듈을 불러올 때가 아니라 부를 때 만듭니다."""
    from langchain_aws import ChatBedrockConverse

    return ChatBedrockConverse(model=MODEL_ID, region_name=REGION, temperature=0, config=bedrock_config(), **options)
