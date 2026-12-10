"""마크다운 자료를 항목 단위로 쪼개는 모듈입니다.

자료 파일은 "분야 > 구역(##) > 항목(###)" 구조로 쓰여 있습니다.
검색 단위는 항목 하나입니다. 항목 하나가 테니스장 한 곳, 선수 한 명, 대회 하나에 해당하기 때문에
항목을 통째로 가져와야 "운영 시간"이나 "수강료" 같은 세부 정보가 잘리지 않습니다.

항목 안의 "- 분류: ..." 줄은 꼬리표(메타데이터)로 따로 읽어 둡니다.
도구가 "실내", "2026년" 같은 조건으로 걸러 낼 때 이 꼬리표를 씁니다.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

# 파일 이름 -> (분야 키, 사람이 읽는 분야 이름, 항목이 시작되는 제목 단계)
# 선수 파일 두 개는 선수가 "## 이름"이고 그 아래 "### 최근 소식" 같은 소제목이 붙어 있어서
# 항목 단계를 2로 둡니다. 나머지는 "### 항목"이 한 건입니다.
FILE_RULES: dict[str, tuple[str, str, int]] = {
    "pro_matches.md": ("pro_matches", "테니스 프로 > 경기", 3),
    "grand_slam_australian_open.md": ("pro_matches", "테니스 프로 > 경기", 3),
    "grand_slam_wimbledon.md": ("pro_matches", "테니스 프로 > 경기", 3),
    "grand_slam_us_open.md": ("pro_matches", "테니스 프로 > 경기", 3),
    "grand_slam_french_open.md": ("pro_matches", "테니스 프로 > 경기", 3),
    "pro_players.md": ("pro_players", "테니스 프로 > 선수 > 국내 남자", 2),
    "pro_players_kr_women.md": ("pro_players", "테니스 프로 > 선수 > 국내 여자", 2),
    "pro_players_intl_daviscup.md": ("pro_players", "테니스 프로 > 선수 > 해외", 3),
    "pro_players_intl_events_2026.md": ("pro_players", "테니스 프로 > 선수 > 해외", 3),
    "pro_players_intl_events_2026_koreaopen.md": ("pro_players", "테니스 프로 > 선수 > 해외", 3),
    "pro_players_intl_events_2025.md": ("pro_players", "테니스 프로 > 선수 > 해외", 3),
    "beginner_tournaments.md": ("beginner_tournaments", "테린이 대회", 3),
    "courts.md": ("courts", "테니스장", 3),
    "courts_guri_hanam.md": ("courts", "테니스장", 3),
    # 서울의 테니스장을 구별로 모은 파일. 구역(##)이 구 이름입니다.
    "courts_seoul_gu_1.md": ("courts", "테니스장 > 서울", 3),
    "courts_seoul_gu_2.md": ("courts", "테니스장 > 서울", 3),
    "courts_seoul_gu_3.md": ("courts", "테니스장 > 서울", 3),
    "courts_seoul_gu_4.md": ("courts", "테니스장 > 서울", 3),
    "courts_seoul_gu_5.md": ("courts", "테니스장 > 서울", 3),
    "courts_seoul_gu_6.md": ("courts", "테니스장 > 서울", 3),
    "court_surfaces.md": ("courts", "테니스장 > 코트 종류", 3),
    "court_rental.md": ("courts", "테니스장 > 대관 요금", 3),
    "lessons.md": ("lessons", "테니스 레슨", 3),
    "lessons_namyangju.md": ("lessons", "테니스 레슨", 3),
    "gear.md": ("gear", "테니스 장비 > 구매처", 3),
    "new_rackets.md": ("gear", "테니스 장비 > 신제품 라켓", 3),
    "gear_events.md": ("gear", "테니스 장비 > 할인·이벤트", 3),
    "tennis_shoes.md": ("gear", "테니스 장비 > 테니스화", 3),
    "videos_youtube.md": ("videos", "테니스 영상 > 유튜브", 3),
    "videos_instagram.md": ("videos", "테니스 영상 > 인스타그램", 3),
    "pro_players_intl.md": ("pro_players", "테니스 프로 > 선수 > 해외", 3),
    # 매일 수집한 최근 뉴스 (data/news/날짜/ 아래). 경기 소식과 선수 소식이 섞여 있습니다.
    "tennis_news.md": ("news", "테니스 최근 뉴스", 3),
}

CATEGORY_NAMES: dict[str, str] = {
    "pro_matches": "테니스 프로 > 경기",
    "pro_players": "테니스 프로 > 선수",
    "beginner_tournaments": "테린이 대회",
    "courts": "테니스장",
    "lessons": "테니스 레슨",
    "gear": "테니스 장비",
    "videos": "테니스 영상",
    "news": "테니스 최근 뉴스",
}


@dataclass
class Item:
    """검색 단위 한 건(항목 하나)입니다."""

    doc_id: str          # 예: "lessons.md#넛지테니스아카데미 (NUDGE TENNIS)"
    category: str        # 분야 키. 도구 하나가 분야 하나를 맡습니다.
    category_name: str   # 사람이 읽는 분야 이름
    group: str           # 구역 제목(## 줄). 없으면 빈 문자열
    title: str           # 항목 제목
    tags: str            # "- 분류:" 줄의 내용. 조건으로 걸러 낼 때 씁니다.
    text: str            # 검색과 답변에 쓰는 본문(분야, 구역, 제목 포함)
    links: list[str] = field(default_factory=list)  # 원문 링크


def _clean_heading(line: str) -> str:
    return line.lstrip("#").strip()


def parse_file(path: Path, rule_name: str | None = None) -> list[Item]:
    """마크다운 파일 하나를 항목 목록으로 바꿉니다.

    rule_name: 파일 이름 대신 쓸 규칙 이름. 뉴스처럼 여러 파일로 이어지는 자료에 씁니다.
    """
    rule = FILE_RULES.get(rule_name or path.name)
    if rule is None:
        return []  # 규칙에 없는 파일(지도 html 등)은 읽지 않습니다.
    category, category_name, item_level = rule
    item_prefix = "#" * item_level + " "
    group_prefix = "#" * (item_level - 1) + " " if item_level > 2 else None

    items: list[Item] = []
    seen: dict[str, int] = {}
    group = ""
    title: str | None = None
    body: list[str] = []

    def flush() -> None:
        nonlocal title, body
        if title is None:
            return
        content = "\n".join(body).strip()
        if content:
            tag_match = re.search(r"^- 분류:\s*(.+)$", content, flags=re.M)
            links = re.findall(r"^- 원문 링크:\s*(\S+)", content, flags=re.M)
            # 같은 제목(예: "대회 안내")이 여러 구역에 있을 수 있어 구역 이름을 함께 넣고,
            # 그래도 겹치면 번호를 붙입니다.
            doc_id = "#".join(p for p in (path.name, group, title) if p)
            if doc_id in seen:
                seen[doc_id] += 1
                doc_id = f"{doc_id}#{seen[doc_id]}"
            else:
                seen[doc_id] = 1
            # 선수 파일 안에 있어도 "대회 안내"는 대회 정보이므로 경기 분야에서 찾히게 합니다.
            # (슈퍼매치처럼 "누가 나왔고 누가 이겼나"를 물으면 에이전트는 경기 도구를 먼저 부릅니다.)
            item_category, item_category_name = category, category_name
            if category == "pro_players" and title.startswith("대회 안내"):
                item_category, item_category_name = "pro_matches", "테니스 프로 > 경기"
            head = " > ".join(p for p in (item_category_name, group, title) if p)
            items.append(
                Item(
                    doc_id=doc_id,
                    category=item_category,
                    category_name=item_category_name,
                    group=group,
                    title=title,
                    tags=tag_match.group(1).strip() if tag_match else "",
                    text=f"[{head}]\n{content}",
                    links=links,
                )
            )
        title, body = None, []

    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith(item_prefix):
            flush()
            title = _clean_heading(line)
        elif group_prefix and line.startswith(group_prefix):
            flush()
            group = _clean_heading(line)
        elif line.startswith("# ") or line.startswith("> ") or line.strip() == "---":
            continue  # 파일 제목, 안내 인용문, 구분선은 본문에 넣지 않습니다.
        elif title is not None:
            body.append(line)
    flush()
    return items


def load_items(data_dir: str | Path) -> list[Item]:
    """폴더 안의 자료 파일을 모두 읽어 항목 목록으로 돌려줍니다."""
    data_path = Path(data_dir)
    items: list[Item] = []
    for path in sorted(data_path.glob("*.md")):
        items.extend(parse_file(path))
    # 매일 수집한 최근 뉴스는 자료 폴더 옆의 news 폴더에 날짜별로 쌓입니다.
    # 뉴스 검색 결과이므로 사람의 검토 없이 함께 읽습니다.
    news_path = data_path.parent / "news"
    # 뉴스가 길면 tennis_news_2.md, tennis_news_3.md 로 이어지므로 모두 같은 규칙으로 읽습니다.
    for path in sorted(news_path.glob("*/tennis_news*.md")):
        for item in parse_file(path, rule_name="tennis_news.md"):
            # 날짜가 달라도 번호가 겹치지 않도록 날짜 폴더 이름을 앞에 붙입니다.
            item.doc_id = f"news/{path.parent.name}/{item.doc_id}"
            items.append(item)
    return items
