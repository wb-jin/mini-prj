"""매일 아침 도는 테니스 뉴스 수집기.

- 하는 일: 검색어 여러 개로 최근 테니스 뉴스를 찾아, 기사가 게시된 날짜별 파일에 적습니다.
- 출처: 구글 뉴스 검색 피드(RSS). 기사마다 실제 게시 시각이 들어 있습니다.
- 일정: 매일 오전 9시 10분에 한 번 돕니다(윈도우 작업 스케줄러, run_collect.cmd).
- 저장 위치: data/news/게시 날짜/tennis_news.md
  예) 12월 10일에 게시된 기사는 data/news/2026-12-10/tennis_news.md 에만 들어갑니다.
  같은 기사가 여러 날짜 파일에 겹쳐 들어가지 않습니다.
- 매일 도는 방식: 최근 3일 기사를 찾아서, 아직 적지 않은 기사만 그 기사의 게시 날짜 파일에 보탭니다.
  아침 9시 10분에 돌기 때문에 그날 오후에 나온 기사는 다음 날 수집 때 그날 파일에 들어갑니다.
  하루를 건너뛰어도 3일 치를 보므로 빠진 날이 채워집니다.
- 초안이 아닙니다. 뉴스 검색 결과이므로 사람의 검토 없이 에이전트가 읽습니다(색인에 들어갑니다).
- 기관이나 지역 단체가 내부에서 연 친선 대회 기사는 관심 밖이라 뺍니다.
- 사람이 직접 넣은 소식은 "## 직접 추가한 소식" 구역에 두면 다시 돌려도 지워지지 않습니다.
- 파일 하나는 200줄을 넘기지 않습니다. 하루 기사가 많으면 같은 날짜 폴더 안에
  tennis_news_2.md, tennis_news_3.md 로 이어 적습니다.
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

# 한 번 돌 때 최근 며칠 치 기사를 찾아볼지. 하루를 건너뛰어도 빠진 날이 채워지도록 3일로 둡니다.
RECENT_DAYS = 3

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


def parse_news_file(path: Path) -> tuple[list[str], list[dict]]:
    """이미 있는 뉴스 파일을 읽어 (직접 추가한 구역의 줄들, 기사 목록)으로 돌려줍니다."""
    pinned: list[str] = []
    items: list[dict] = []
    in_pinned = False
    current: dict | None = None
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("## "):
            in_pinned = line.strip() == PINNED_HEADING
            current = None
            if in_pinned:
                pinned.append(line)
            continue
        if in_pinned:
            pinned.append(line)
            continue
        if line.startswith("### "):
            current = {"title": line[4:].strip(), "source": "", "url": "", "published": None}
            items.append(current)
        elif current is not None and line.startswith("- 게시 시각: "):
            try:
                current["published"] = datetime.strptime(line[len("- 게시 시각: "):].strip(), "%Y-%m-%d %H:%M").astimezone()
            except ValueError:
                pass
        elif current is not None and line.startswith("- 매체: "):
            current["source"] = line[len("- 매체: "):].strip()
        elif current is not None and line.startswith("- 원문 링크: "):
            current["url"] = line[len("- 원문 링크: "):].strip()
    while pinned and not pinned[-1].strip():
        pinned.pop()
    # 게시 시각을 읽지 못한 항목은 날짜를 정할 수 없으므로 뺍니다.
    return pinned, [item for item in items if item["published"] and item["url"]]


def load_existing(news_dir: Path) -> tuple[list[dict], dict[str, list[str]]]:
    """지금까지 적어 둔 기사 전부와, 폴더별 직접 추가한 구역을 읽습니다."""
    items: list[dict] = []
    taken: list[set[str]] = []
    pinned_by_folder: dict[str, list[str]] = {}
    if not news_dir.exists():
        return items, pinned_by_folder
    for path in sorted(news_dir.glob("*/tennis_news*.md")):
        pinned, file_items = parse_news_file(path)
        if pinned:
            pinned_by_folder.setdefault(path.parent.name, pinned)
        for item in file_items:
            # 여러 파일에 겹쳐 적힌 기사, 제목만 조금 다른 같은 소식은 한 번만 남깁니다.
            if not is_repeat(item["title"], taken):
                taken.append(title_words(item["title"]))
                items.append(item)
    return items, pinned_by_folder


def write_day(news_dir: Path, day: str, items: list[dict], pinned: list[str]) -> bool:
    """하루 치 기사를 그 날짜 폴더에 적습니다. 내용이 바뀌었으면 True 를 돌려줍니다.

    200줄을 넘으면 tennis_news_2.md, tennis_news_3.md 로 이어 적습니다.
    """
    folder = news_dir / day
    folder.mkdir(parents=True, exist_ok=True)
    items = sorted(items, key=lambda item: item["published"], reverse=True)  # 최근 기사가 위

    # 기사를 200줄 단위의 쪽으로 나눕니다. 첫 쪽에는 직접 추가한 소식이 먼저 들어갑니다.
    head = 6  # 제목 2줄 + 안내 2줄 + 날짜 구역 제목 2줄
    pages: list[list[dict]] = [[]]
    used = head + (len(pinned) + 1 if pinned else 0)
    for item in items:
        need = len(item_lines(item))
        if used + need > MAX_LINES and pages[-1]:
            pages.append([])
            used = head
        pages[-1].append(item)
        used += need

    changed = False
    names: set[str] = set()
    for number, page in enumerate(pages, start=1):
        name = NEWS_FILE if number == 1 else f"tennis_news_{number}.md"
        names.add(name)
        title = f"# 테니스 소식 {day}" + ("" if number == 1 else f" (이어서 {number})")
        lines = [title, "", f"> {day}에 게시된 테니스 뉴스입니다. 기사 제목과 게시 시각, 매체, 링크를 최근 것부터 적습니다.", ""]
        if number == 1 and pinned:
            lines += pinned + [""]
        if page:
            lines += [f"## {day}", ""]
            for item in page:
                lines += item_lines(item)
        text = "\n".join(lines).rstrip() + "\n"
        path = folder / name
        # 내용이 같으면 다시 쓰지 않습니다(파일이 날마다 괜히 바뀌지 않게).
        if not path.exists() or path.read_text(encoding="utf-8") != text:
            path.write_text(text, encoding="utf-8")
            changed = True
    # 예전에 더 많은 쪽으로 적혀 있던 남는 파일은 지웁니다.
    for extra in folder.glob("tennis_news*.md"):
        if extra.name not in names:
            extra.unlink()
            changed = True
    return changed


def collect(search_fn=None, now: datetime | None = None, news_dir: Path | None = None) -> list[str]:
    """최근 뉴스를 찾아 게시 날짜별 파일에 보탭니다. 내용이 바뀐 날짜 목록을 돌려줍니다.

    search_fn: 시험할 때 가짜 검색 함수를 넣을 수 있습니다. 없으면 실제 검색을 씁니다.
    """
    search_fn = search_fn or search_news
    now = now or datetime.now().astimezone()
    news_dir = news_dir or NEWS_DIR

    items, pinned_by_folder = load_existing(news_dir)
    taken = [title_words(item["title"]) for item in items]
    oldest = now - timedelta(days=RECENT_DAYS)

    added = 0
    for query in QUERIES:
        for hit in search_fn(query):
            # 너무 오래된 기사, 관심 밖 기사, 이미 적은 소식은 뺍니다.
            if hit["published"] < oldest or not hit["url"] or not is_wanted(hit["title"]):
                continue
            if is_repeat(hit["title"], taken):
                continue
            taken.append(title_words(hit["title"]))
            items.append(hit)
            added += 1

    # 기사를 게시 날짜별로 나눕니다.
    by_day: dict[str, list[dict]] = {}
    for item in items:
        by_day.setdefault(f"{item['published']:%Y-%m-%d}", []).append(item)

    changed_days: list[str] = []
    for day in sorted(set(by_day) | set(pinned_by_folder), reverse=True):
        if write_day(news_dir, day, by_day.get(day, []), pinned_by_folder.get(day, [])):
            changed_days.append(day)
        print(f"{day}: 기사 {len(by_day.get(day, []))}건")
    try:
        shown = news_dir.relative_to(BASE_DIR).as_posix()
    except ValueError:
        shown = news_dir.as_posix()  # 프로젝트 폴더 밖(시험용 임시 폴더 등)이면 경로를 그대로 보여 줍니다.
    print(f"새로 보탠 기사 {added}건 · 내용이 바뀐 날짜 {len(changed_days)}개 → {shown}/")
    return changed_days


def refresh_index(refresh_fn=None) -> bool:
    """방금 적은 기사를 색인에 넣습니다. 이것을 해야 그날 기사가 뉴스 도구로 찾아집니다.

    색인 갱신이 실패해도(자격 증명이 없거나 네트워크가 끊긴 경우) 수집은 실패로 치지 않습니다.
    기사 파일은 이미 적혀 있으므로 나중에 python -m src.retriever 로 색인을 다시 만들면 됩니다.

    Args:
        refresh_fn: 시험할 때 가짜 갱신 함수를 넣는 자리. () -> (넣은 수, 뺀 수)
    """
    try:
        if refresh_fn is None:
            from dotenv import find_dotenv, load_dotenv

            load_dotenv(find_dotenv(usecwd=True))  # 임베딩 모델을 부르려면 AWS 키가 필요합니다.
            from . import retriever

            refresh_fn = retriever.refresh_news_index
        added, removed = refresh_fn()
    except Exception as error:
        print(f"색인 갱신 실패 ({type(error).__name__}: {error}). 기사 파일은 적혔습니다. python -m src.retriever 로 색인을 다시 만들 수 있습니다.")
        return False
    print(f"색인 갱신: 뉴스 {added}건 넣음, {removed}건 뺌")
    return True


if __name__ == "__main__":
    # 윈도우 콘솔에서 한글이 깨지지 않도록 출력 인코딩을 맞춥니다.
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    collect()
    refresh_index()
