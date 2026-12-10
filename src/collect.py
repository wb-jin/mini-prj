"""매일 아침 도는 테니스 최근 뉴스 수집기.

- 하는 일: 검색어 여러 개로 최근 일주일의 테니스 뉴스를 찾아 파일 하나에 적습니다.
- 출처: 구글 뉴스 검색 피드(RSS). 기사마다 실제 게시 시각이 들어 있어
  최근 기사만 가려낼 수 있습니다.
- 일정: 매일 오전 9시 10분에 시작해 오전 중에 파일을 만들어 둡니다.
  사람은 점심 이후에 파일을 읽고 확인합니다.
- 저장 위치: data/news/날짜/tennis_news.md (예: data/news/2026-12-10/tennis_news.md)
  파일 안에서는 최근 기사가 위에 옵니다.
- 초안이 아닙니다. 뉴스 검색 결과이므로 사람의 검토 없이 에이전트가 읽습니다(색인에 들어갑니다).
- 기관이나 지역 단체가 내부에서 연 친선 대회 기사는 관심 밖이라 뺍니다.
- 사람이 직접 넣은 소식은 "## 직접 추가한 소식" 구역에 두면 다시 돌려도 지워지지 않습니다.
- 파일 하나는 200줄을 넘기지 않습니다. 넘치는 기사는 버리지 않고
  tennis_news_2.md, tennis_news_3.md 로 이어 적습니다. 파일 제목에 그 파일이 담은
  기사 날짜 범위를 적습니다(예: "12월 7일 이전 기사").
- 모델을 부르지 않습니다. 기사 제목, 게시 시각, 매체, 링크만 적으므로
  내용을 지어낼 여지가 없고 Bedrock 비용도 들지 않습니다.

실행: (mini_prj 폴더에서) python -m src.collect
"""

from __future__ import annotations

import re
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
NEWS_DIR = BASE_DIR / "data" / "news"
NEWS_FILE = "tennis_news.md"

# 매일 수집을 시작하는 시각. 예약 작업을 등록할 때 이 값을 씁니다.
COLLECT_TIME = "09:10"

# 최근 며칠 동안의 기사만 모읍니다.
RECENT_DAYS = 7

# 파일 하나에 적는 최대 줄 수.
MAX_LINES = 200

# 사람이 직접 넣은 소식을 두는 구역 제목. 이 구역은 다시 수집해도 그대로 둡니다.
PINNED_HEADING = "## 직접 추가한 소식"

# 검색어 목록. 프로 경기와 선수 소식, 앞으로 열릴 대회, 장비, 테니스장 순서입니다.
QUERIES: list[str] = [
    "테니스", "ATP 테니스", "WTA 테니스", "데이비스컵", "호주오픈 테니스",
    "권순우", "정현 테니스", "알카라스", "신네르", "이알라",
    "테니스 대회 개최 확정", "2027 테니스 일정",
    "테니스 라켓", "테니스장",
]

# 제목에 이런 말이 있으면 뺍니다. 기관·지역 단체의 내부 친선 대회와 다른 종목입니다.
EXCLUDE_PATTERNS: list[str] = [
    r"(군수|시장|구청장|도지사|회장|의장|총장|교육감|이사장|기관장)\s?(배|기)",  # ○○회장배, ○○군수기
    r"임직원|기관장|협의회|클러스터|어울림|친선|성료|동계훈련",
    r"소프트테니스|프리테니스|정구|피클볼|패들",
    r"엘보|치료|시술",              # 치료·시술 기사는 다루지 않습니다
    r"경기 결과 & 세트 스코어",      # 점수만 자동으로 찍어 내는 페이지
    r"스크린 테니스|테니스팟|앱 출시",  # 스크린 테니스 업체의 앱 출시 홍보 기사
]

# 제목에 "테니스"가 없어도 테니스 기사로 보는 말. 선수 이름과 대회·단체 이름입니다.
TENNIS_WORDS: list[str] = [
    "ATP", "WTA", "데이비스컵", "빌리진킹컵", "호주오픈", "윔블던", "US오픈", "롤랑가로스", "프랑스오픈",
    "권순우", "정현", "홍성찬", "알카라스", "신네르", "시너", "조코비치", "사발렌카", "이알라",
]


def search_news(query: str, days: int = RECENT_DAYS) -> list[dict]:
    """검색어 하나로 최근 며칠의 뉴스를 찾습니다. 실패하면 빈 목록을 돌려줍니다.

    돌려주는 값: [{"title", "source", "url", "published"(datetime)}]
    """
    params = {"q": f"{query} when:{days}d", "hl": "ko", "gl": "KR", "ceid": "KR:ko"}
    url = "https://news.google.com/rss/search?" + urllib.parse.urlencode(params)
    request = urllib.request.Request(url, headers={"User-Agent": "tennis-news-collector/0.1"})
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            root = ET.fromstring(response.read())
    except Exception as error:  # 검색 한 건이 실패해도 나머지 수집은 계속합니다.
        print(f"  검색 실패: {query} ({type(error).__name__})")
        return []
    finally:
        time.sleep(1)  # 요청을 연달아 보내지 않도록 잠깐 쉽니다.

    hits: list[dict] = []
    for node in root.findall("./channel/item"):
        try:
            published = parsedate_to_datetime(node.findtext("pubDate") or "").astimezone()
        except (TypeError, ValueError):
            continue  # 게시 시각을 알 수 없는 기사는 최근 기사인지 가릴 수 없으므로 뺍니다.
        source = (node.findtext("source") or "").strip()
        title = (node.findtext("title") or "").strip()
        # 피드의 제목 끝에는 " - 매체 이름"이 붙어 있으므로 떼어 냅니다.
        if source and title.endswith(f" - {source}"):
            title = title[: -len(source) - 3].strip()
        hits.append({"title": title, "source": source, "url": (node.findtext("link") or "").strip(),
                     "published": published})
    return hits


def is_wanted(title: str) -> bool:
    """제목만 보고 실을 기사인지 가립니다."""
    # 테니스 기사가 아니면 뺍니다(본문에 한 번 스친 기사를 거르기 위해 제목으로 봅니다).
    if "테니스" not in title and not any(word in title for word in TENNIS_WORDS):
        return False
    # 기관 내부 친선 대회나 다른 종목이면 뺍니다.
    return not any(re.search(pattern, title) for pattern in EXCLUDE_PATTERNS)


def title_words(title: str) -> set[str]:
    """제목을 낱말 묶음으로 바꿉니다. 같은 보도자료를 받아 쓴 기사를 가려내는 데 씁니다."""
    return {word for word in re.split(r"[^0-9A-Za-z가-힣]+", title) if len(word) >= 2}


def is_repeat(title: str, taken: list[set[str]]) -> bool:
    """이미 적은 기사와 낱말이 절반 넘게 겹치면 같은 소식으로 봅니다."""
    words = title_words(title)
    if not words:
        return True
    return any(len(words & other) / len(words | other) > 0.5 for other in taken)


def item_lines(item: dict) -> list[str]:
    """기사 한 건을 항목의 줄 목록으로 만듭니다."""
    published: datetime = item["published"]
    return [
        f"### {item['title']}",
        f"- 분류: 최근 소식 · {published.year}년 · {published:%Y-%m-%d}",
        f"- 게시 시각: {published:%Y-%m-%d %H:%M}",
        f"- 매체: {item['source']}",
        f"- 원문 링크: {item['url']}",
        "",
    ]


def read_pinned(path: Path) -> list[str]:
    """이미 있는 파일에서 사람이 직접 넣은 구역을 그대로 꺼냅니다. 없으면 빈 목록입니다."""
    if not path.exists():
        return []
    lines = path.read_text(encoding="utf-8").splitlines()
    if PINNED_HEADING not in lines:
        return []
    start = lines.index(PINNED_HEADING)
    end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith("## ")), len(lines))
    block = lines[start:end]
    while block and not block[-1].strip():
        block.pop()
    return block + [""]


def collect(search_fn=None, today: date | None = None, news_dir: Path | None = None) -> Path:
    """최근 뉴스를 모아 오늘 날짜 폴더의 tennis_news.md 를 씁니다. 파일 경로를 돌려줍니다.

    search_fn: 시험할 때 가짜 검색 함수를 넣을 수 있습니다. 없으면 실제 검색을 씁니다.
    """
    search_fn = search_fn or search_news
    today = today or date.today()
    news_dir = news_dir or NEWS_DIR
    out_path = news_dir / today.isoformat() / NEWS_FILE
    out_path.parent.mkdir(parents=True, exist_ok=True)

    oldest = datetime.now().astimezone() - timedelta(days=RECENT_DAYS)
    items: list[dict] = []
    taken: list[set[str]] = []  # 이미 적은 기사 제목의 낱말 묶음(같은 소식을 두 번 적지 않기 위해)
    for query in QUERIES:
        for hit in search_fn(query):
            # 일주일보다 오래된 기사, 관심 밖 기사, 이미 적은 소식은 뺍니다.
            if hit["published"] < oldest or not hit["url"] or not is_wanted(hit["title"]):
                continue
            if is_repeat(hit["title"], taken):
                continue
            taken.append(title_words(hit["title"]))
            items.append(hit)

    # 최근 기사가 위로 오도록 게시 시각 순으로 늘어놓습니다.
    items.sort(key=lambda item: item["published"], reverse=True)

    # 같은 날 다시 돌릴 때 이어지는 파일(2, 3, ...)은 새로 쓰므로 먼저 지웁니다.
    for extra in out_path.parent.glob("tennis_news_*.md"):
        extra.unlink()

    stamp = f"> 수집 시각: {datetime.now():%Y-%m-%d %H:%M} · 최근 {RECENT_DAYS}일 동안의 뉴스 검색 결과입니다."
    pinned = read_pinned(out_path)

    # 기사를 200줄 단위의 쪽으로 나눕니다. 첫 쪽에는 직접 추가한 소식이 먼저 들어갑니다.
    pages: list[list[dict]] = [[]]
    used = 4 + len(pinned)   # 제목 4줄 + 직접 추가한 소식
    current_day = ""
    for item in items:
        day = f"{item['published']:%Y-%m-%d}"
        need = len(item_lines(item)) + (2 if day != current_day else 0)
        if used + need > MAX_LINES and pages[-1]:
            pages.append([])
            used, current_day = 4, ""
            need = len(item_lines(item)) + 2
        pages[-1].append(item)
        used += need
        current_day = day

    for number, page in enumerate(pages, start=1):
        if number == 1:
            title = f"# 테니스 최근 소식 {today.isoformat()}"
            path = out_path
        else:
            newest = page[0]["published"]
            title = f"# 테니스 최근 소식 {today.isoformat()} · {newest.month}월 {newest.day}일 이전 기사"
            path = out_path.with_name(f"tennis_news_{number}.md")
        lines = [title, "", stamp, ""] + (pinned if number == 1 else [])
        current_day = ""
        for item in page:
            day = f"{item['published']:%Y-%m-%d}"
            if day != current_day:
                lines += [f"## {day}", ""]
                current_day = day
            lines += item_lines(item)
        path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
        print(f"{path.relative_to(BASE_DIR).as_posix()}: 기사 {len(page)}건, {len(lines)}줄")

    print(f"최근 기사 모두 {len(items)}건, 파일 {len(pages)}개")
    return out_path


if __name__ == "__main__":
    # 윈도우 콘솔에서 한글이 깨지지 않도록 출력 인코딩을 맞춥니다.
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    collect()
