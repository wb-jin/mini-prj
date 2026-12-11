"""에이전트가 쓰는 도구 모음입니다.

분야마다 글의 모양과 찾는 기준이 달라서 검색 도구를 분야별로 나눴습니다.
에이전트는 질문을 보고 어떤 도구를 부를지 스스로 고릅니다(Day 3 과제의 TOOLS + build_agent 방식).
여러 분야에 걸친 질문이면 도구를 여러 개 부릅니다.

도구가 찾은 글은 `collector`에 모아 둡니다. /query 응답의 contexts와 RAGAS 평가에 쓰기 위해서입니다.
"""

from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Callable

from langchain_core.tools import tool

from .loader import CATEGORY_NAMES


class ContextCollector:
    """질문 하나를 처리하는 동안 도구가 찾아온 글을 모읍니다."""

    def __init__(self) -> None:
        self.contexts: list[dict] = []

    def add(self, doc_id: str, text: str, source: str) -> None:
        if any(c["doc_id"] == doc_id for c in self.contexts):
            return  # 같은 글을 두 번 넣지 않습니다.
        self.contexts.append({"doc_id": doc_id, "text": text, "source": source})


WEEKDAYS = "월화수목금토일"
# 최근 소식을 찾을 때 한 날짜에서 가져오는 기사 수와, 모두 합쳐 가져오는 기사 수
NEWS_PER_DAY = 3
NEWS_TOTAL = 8
NEWS_MAX_DAYS = 14
# 검색어에 흔히 들어가지만 무엇을 묻는지는 알려 주지 않는 말. 이 말만 있으면 "요사이 테니스 소식 전체"를 묻는 것으로 봅니다.
NEWS_GENERAL_WORDS = {"테니스", "소식", "뉴스", "기사", "최근", "요즘", "이번", "오늘", "어제", "대회", "경기", "선수", "일정", "결과", "근황", "새"}


def topic_words(query: str) -> list[str]:
    """검색어에서 무엇을 묻는지 알려 주는 말(선수 이름, 대회 이름 등)만 골라냅니다."""
    words = [w for w in re.split(r"[\s,·/()]+", query) if len(w) >= 2]
    return [w for w in words if w not in NEWS_GENERAL_WORDS]


def on_topic(hits: list[dict], words: list[str]) -> list[dict]:
    """제목에 그 말이 가장 많이 들어간 기사만 남깁니다. 하나도 없으면 빈 목록입니다."""
    counted = [(sum(1 for w in words if w in hit.get("title", "")), hit) for hit in hits]
    best = max((count for count, _ in counted), default=0)
    return [hit for count, hit in counted if count == best] if best > 0 else []


def news_day(doc_id: str) -> date | None:
    """뉴스 글의 게시 날짜를 돌려줍니다. 뉴스 글의 이름은 "news/2026-12-09/..." 모양입니다. 뉴스가 아니면 None."""
    parts = doc_id.split("/")
    if len(parts) < 3 or parts[0] != "news":
        return None
    try:
        return date.fromisoformat(parts[1])
    except ValueError:
        return None


def newest_first(hits: list[dict]) -> list[dict]:
    """뉴스 글을 최근 날짜부터 늘어놓습니다. 같은 날짜 안에서는 찾아온 순서(질문과 비슷한 순서)를 그대로 둡니다."""
    return sorted(hits, key=lambda hit: news_day(hit["doc_id"]) or date.min, reverse=True)


def shown_text(hit: dict) -> str:
    """모델에게 보여 주는 글의 본문. 근거 글로 남기는 글도 이것과 같아야 합니다.

    뉴스는 게시 날짜와 요일을 코드가 계산해 맨 앞에 적어 줍니다. 모델이 요일을 스스로 계산하면 틀릴 때가 있습니다.
    """
    day = news_day(hit["doc_id"])
    when = f"게시 날짜: {day.isoformat()} ({WEEKDAYS[day.weekday()]}요일)\n" if day else ""
    return when + hit["text"]


def _format_hits(category: str, hits: list[dict]) -> str:
    """검색 결과를 모델이 읽기 좋은 글로 바꿉니다. 항목마다 출처를 붙입니다."""
    name = CATEGORY_NAMES.get(category, category)
    if not hits:
        return f"[{name}] 테니스 정보 도우미 DB에서 관련 항목을 찾지 못했습니다."
    parts = []
    for hit in hits:
        links = "\n".join(f"원문 링크: {u}" for u in hit["links"][:3])
        parts.append(f"<글 출처=\"테니스 정보 도우미 DB · {name} · {hit['title']}\">\n{shown_text(hit)}\n{links}\n</글>")
    return "\n\n".join(parts)


def make_tools(search_fn: Callable[..., list[dict]], collector: ContextCollector, today_fn: Callable[[], date] = date.today) -> list:
    """검색 도구 여덟 개와 비용 계산 도구 하나를 만들어 돌려줍니다.

    Args:
        search_fn: (category, query, filters) -> 검색 결과 목록. 실제로는 retriever.search를 감싼 함수입니다.
        collector: 찾은 글을 모아 둘 곳
    """

    def run(category: str, query: str, filters: list[str]) -> str:
        wanted = [f for f in filters if f]
        hits = search_fn(category, query, wanted)
        if category == "news":
            hits = newest_first(hits)
        return finish(category, hits, wanted)

    def finish(category: str, hits: list[dict], wanted: list[str]) -> str:
        for hit in hits:
            # 모델이 본 글과 근거 글이 같아야 합니다. 뉴스의 요일 줄도 근거 글에 함께 남깁니다.
            collector.add(hit["doc_id"], shown_text(hit), "테니스 정보 도우미 DB")
        text = _format_hits(category, hits)
        # 조건에 맞는 글이 하나도 없어 조건 없이 찾은 경우, 모델이 그 글을 조건에 맞는 글로 착각하지 않게 알립니다.
        if wanted and hits and not all(hit.get("matched", True) for hit in hits):
            notice = f"[안내] 조건({', '.join(wanted)})에 맞는 글이 없습니다. 아래는 조건 없이 찾은 글입니다. 조건에 맞는 글인 것처럼 답하지 않는다."
            text = notice + "\n\n" + text
        return text

    @tool
    def search_pro_matches(query: str, year: str = "", region: str = "") -> str:
        """프로 테니스 대회 일정과 경기 결과를 테니스 정보 도우미 DB에서 찾는다. 데이비스컵, 코리아오픈, 챌린저, 그랜드슬램 일정 등.

        Args:
            query: 검색어 (예: "데이비스컵 이탈리아전 결과")
            year: 연도로 걸러 낼 때 "2026년" 또는 "2027년". 모르면 비워 둔다.
            region: 한국에서 열린 대회만 볼 때 "국내", 해외 개최만 볼 때 "국외". 모르면 비워 둔다.
        """
        return run("pro_matches", query, [year, region])

    @tool
    def search_pro_players(query: str, group: str = "") -> str:
        """테니스 선수의 프로필, 최근 소식, 성적, 인스타그램 주소를 테니스 정보 도우미 DB에서 찾는다.

        Args:
            query: 검색어 (예: "권순우 키 최고 랭킹")
            group: "국내 남자", "국내 여자", "해외 선수" 중 하나로 걸러 낼 때 적는다. 모르면 비워 둔다.
        """
        return run("pro_players", query, [group])

    @tool
    def search_beginner_tournaments(query: str, year: str = "") -> str:
        """테니스 입문자(테린이)와 동호인이 나갈 수 있는 대회, 부서 구분, 대회를 신청하는 앱과 사이트를 테니스 정보 도우미 DB에서 찾는다.

        Args:
            query: 검색어 (예: "테린이 대회 참가 자격")
            year: 연도로 걸러 낼 때 "2025년"처럼 적는다. 모르면 비워 둔다.
        """
        return run("beginner_tournaments", query, [year])

    @tool
    def search_courts(query: str, area: str = "", indoor: str = "") -> str:
        """서울, 구리, 하남의 테니스장(코트 대여) 정보와 코트 종류 설명을 테니스 정보 도우미 DB에서 찾는다. 예약 방법, 운영 시간, 이용 요금, 바닥 종류 등.

        Args:
            query: 검색어 (예: "예약 방법 이용 요금")
            area: 위치로 걸러 낼 때 "송파구", "구리", "하남"처럼 적는다. 모르면 비워 둔다.
            indoor: "실내" 또는 "실외"로 걸러 낼 때 적는다. 모르면 비워 둔다.
        """
        return run("courts", query, [area, indoor])

    @tool
    def search_lessons(query: str, area: str = "", indoor: str = "") -> str:
        """테니스 레슨을 받을 수 있는 기관, 아카데미, 앱을 테니스 정보 도우미 DB에서 찾는다. 위치, 수업 형태, 수강료, 신청 방법 등.

        Args:
            query: 검색어 (예: "1:1 레슨 수강료")
            area: 위치로 걸러 낼 때 "송파구", "하남시"처럼 적는다. 모르면 비워 둔다.
            indoor: "실내" 또는 "실외"로 걸러 낼 때 적는다. 모르면 비워 둔다.
        """
        return run("lessons", query, [area, indoor])

    @tool
    def search_gear(query: str, kind: str = "") -> str:
        """테니스 장비 정보를 테니스 정보 도우미 DB에서 찾는다. 구매처(오프라인 매장, 온라인 쇼핑몰), 신제품 라켓, 테니스화, 할인과 브랜드 이벤트.

        Args:
            query: 검색어 (예: "라켓 파는 매장 위치")
            kind: "오프라인", "온라인", "2026년형"(신제품 라켓), "진행 중"(할인·이벤트), "테니스화" 중 하나로 걸러 낼 때 적는다. 모르면 비워 둔다.
        """
        return run("gear", query, [kind])

    @tool
    def search_videos(query: str, platform: str = "") -> str:
        """혼자 테니스를 공부할 때 볼 유튜브 채널과 인스타그램 계정을 테니스 정보 도우미 DB에서 찾는다.

        Args:
            query: 검색어 (예: "서브 레슨 채널")
            platform: "유튜브" 또는 "인스타그램"으로 걸러 낼 때 적는다. 모르면 비워 둔다.
        """
        return run("videos", query, [platform])

    @tool
    def search_news(query: str, date: str = "", recent_days: int = 0) -> str:
        """최근 테니스 뉴스(매일 저녁 모은 기사의 제목과 링크, 게시 날짜별로 정리)에서 찾는다.
        "최근 소식", "요즘", "이번 주", "오늘" 같은 질문이나 선수·대회의 새 소식을 물을 때 쓴다.

        Args:
            query: 검색어 (예: "이알라", "호주오픈 엔트리", "홍성찬")
            date: "오늘", "어제", "12월 9일"처럼 특정 날짜를 가리키면 그 날짜를 "2026-12-09" 모양으로 적는다.
                  날짜를 가리키지 않으면 비워 둔다.
            recent_days: "최근", "요즘", "이번 주"처럼 요사이 소식을 물으면 며칠 치를 볼지 적는다(이번 주, 최근은 7).
                  최근 날짜의 기사부터 찾아 준다. 특정 날짜를 물었거나 기간과 상관없는 질문이면 0으로 둔다.
        """
        if date or recent_days <= 0:
            return run("news", query, [date])
        # 오늘부터 하루씩 거슬러 올라가며 그 날짜의 기사를 찾습니다. 그래서 가장 최근 날짜의 기사가 맨 앞에 옵니다.
        words = topic_words(query)
        hits: list[dict] = []
        today = today_fn()
        for back in range(min(int(recent_days), NEWS_MAX_DAYS)):
            day = (today - timedelta(days=back)).isoformat()
            found = [hit for hit in search_fn("news", query, [day]) if hit.get("matched", True)]
            if words:
                # 선수나 대회처럼 특정한 대상을 물었으면, 그 대상이 제목에 나온 기사만 모읍니다.
                # 그러지 않으면 그 날짜의 아무 기사나 섞여 들어옵니다.
                hits += found
            else:
                hits += found[:NEWS_PER_DAY]
                if len(hits) >= NEWS_TOTAL:
                    break
        if words:
            hits = on_topic(hits, words)
        if not hits:
            # 그 기간에 맞는 기사가 없으면 날짜 조건 없이 찾고, 최근 순으로 늘어놓습니다.
            return run("news", query, [])
        return finish("news", hits[:NEWS_TOTAL], [])

    @tool
    def estimate_start_cost(lesson_format: str = "1:1", lessons_per_week: int = 1, months: int = 1) -> str:
        """테니스를 처음 시작할 때 드는 비용을 가격표로 계산한다. 레슨비, 입문용 라켓, 테니스화의 평균과 범위, 합계를 돌려준다.
        "처음 시작하면 얼마 들어?", "레슨 한 달에 평균 얼마야?", "입문용 라켓은 보통 얼마야?" 같은 질문에 쓴다. 숫자를 직접 계산하지 말고 이 도구를 부른다.

        Args:
            lesson_format: "1:1" 또는 "2:1" (2:1은 한 사람당 금액)
            lessons_per_week: 일주일에 레슨을 몇 번 받는지 (기본 1)
            months: 몇 달 치를 계산할지 (기본 1)
        """
        from .cost import estimate_start_cost as calculate, format_estimate

        text = format_estimate(calculate(lesson_format, lessons_per_week, months))
        collector.add(f"cost#{lesson_format}:{lessons_per_week}:{months}", text, "가격표 계산")
        return text

    return [
        estimate_start_cost,
        search_pro_matches,
        search_pro_players,
        search_beginner_tournaments,
        search_courts,
        search_lessons,
        search_gear,
        search_videos,
        search_news,
    ]
