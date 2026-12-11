# 테니스 정보 도우미 서버를 깨끗한 환경에서 띄웁니다.
#
#   docker build -t tennis-helper .
#   docker run --rm -p 8000:8000 --env-file ../.env tennis-helper
#
# AWS 키(AWS_ACCESS_KEY_ID, AWS_SECRET_ACCESS_KEY, AWS_DEFAULT_REGION)는 이미지에 넣지 않고 실행할 때 넘깁니다.
# 색인(chroma_db)도 이미지에 넣지 않습니다. 처음 뜰 때 자료 폴더를 읽어 만들며 2분쯤 걸립니다.
FROM python:3.14-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONIOENCODING=utf-8 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# 라이브러리부터 설치합니다. 코드만 바뀌면 이 단계는 다시 하지 않습니다.
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY . .

EXPOSE 8000
CMD ["python", "-m", "uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8000"]
