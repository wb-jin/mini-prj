#!/usr/bin/env bash
# 서버를 띄웁니다. 색인(chroma_db)이 없으면 처음 한 번 만듭니다. 브라우저에서 http://127.0.0.1:8000 을 열면 채팅 화면이 나옵니다.
set -e
cd "$(dirname "$0")"
python -m uvicorn app:app --host 0.0.0.0 --port "${PORT:-8000}"
