"""대화 기억을 담는 곳.

같은 대화 번호(session_id)로 이어서 물으면 앞에서 주고받은 질문과 답을 기억합니다(SERVICE.md 3절).
LangGraph 의 SqliteSaver 가 대화 번호별로 주고받은 글을 파일 하나(checkpoints.sqlite)에 적습니다.
서버를 껐다 켜도 남습니다. 이 파일은 저장소에 올리지 않습니다.

저장소는 모듈을 불러올 때 만들지 않고 open_checkpointer 안에서 만듭니다.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

DB_PATH = Path(__file__).resolve().parent.parent / "checkpoints.sqlite"


def open_checkpointer(path: str | Path | None = None):
    """대화 기억 저장소를 열어 돌려줍니다.

    Args:
        path: 저장할 파일. 주지 않으면 프로젝트 폴더의 checkpoints.sqlite 를 씁니다.
              시험할 때는 임시 파일을 넣습니다.
    """
    from langgraph.checkpoint.sqlite import SqliteSaver

    # 서버는 요청을 다른 스레드에서 처리하므로 같은 스레드 검사를 끕니다.
    # 질문은 app.py 의 잠금으로 한 번에 하나씩만 처리되어 동시에 쓰는 일이 없습니다.
    conn = sqlite3.connect(str(path or DB_PATH), check_same_thread=False)
    return SqliteSaver(conn)


# ---------- 대화 번호별 근거 글 ----------
# 같은 대화에서 앞서 찾아 둔 글로 답할 때(도구를 다시 부르지 않을 때) 그 글을 근거로 다시 내보내려고 적어 둡니다.
# 대화 기억과 같은 파일에 표 하나를 더 씁니다. 긴 대화가 요약으로 줄어도 근거 글은 여기 남습니다.

MAX_REMEMBERED_CONTEXTS = 12


def _conn(checkpointer):
    """저장소의 sqlite 연결을 돌려줍니다. 저장소가 없거나 sqlite 가 아니면 None."""
    conn = getattr(checkpointer, "conn", None)
    if conn is None:
        return None
    conn.execute(
        "CREATE TABLE IF NOT EXISTS session_contexts ("
        "seq INTEGER PRIMARY KEY AUTOINCREMENT, thread_id TEXT NOT NULL, doc_id TEXT NOT NULL, text TEXT NOT NULL)"
    )
    return conn


def save_contexts(checkpointer, session_id: str, contexts: list[dict]) -> None:
    """이번 질문에서 찾은 근거 글을 대화 번호와 함께 적어 둡니다."""
    conn = _conn(checkpointer)
    if conn is None or not contexts:
        return
    conn.executemany(
        "INSERT INTO session_contexts (thread_id, doc_id, text) VALUES (?, ?, ?)",
        # 뒤에서부터 적어 둡니다. 꺼낼 때 최근 것부터 읽으므로, 가장 잘 맞는 글(목록의 맨 앞)이 먼저 나옵니다.
        [(session_id, c["doc_id"], c["text"]) for c in reversed(contexts)],
    )
    conn.commit()


def load_contexts(checkpointer, session_id: str, limit: int = MAX_REMEMBERED_CONTEXTS) -> list[dict]:
    """이 대화에서 앞서 찾아 둔 근거 글을 최근 것부터 돌려줍니다. 같은 글은 한 번만 넣습니다."""
    conn = _conn(checkpointer)
    if conn is None:
        return []
    rows = conn.execute(
        "SELECT doc_id, text FROM session_contexts WHERE thread_id = ? ORDER BY seq DESC", (session_id,)
    ).fetchall()
    found: list[dict] = []
    seen: set[str] = set()
    for doc_id, text in rows:
        if doc_id in seen:
            continue
        seen.add(doc_id)
        found.append({"doc_id": doc_id, "text": text})
        if len(found) >= limit:
            break
    return found
