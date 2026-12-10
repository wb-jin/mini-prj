"""가격표로 비용을 계산하는 모듈입니다.

"테니스를 처음 시작하면 얼마나 드나요?" 같은 질문은 글을 찾아 읽는 것만으로는 답하기 어렵습니다.
여러 업체의 가격을 모아 평균을 내야 하기 때문입니다. 모델에게 암산을 시키면 틀리기 쉬우므로
계산은 이 모듈의 코드가 하고, 모델은 결과를 전달만 합니다.

가격표는 data/prices 폴더의 CSV 파일입니다.
- lesson_prices.csv : 레슨 수강료 (업체, 1:1/2:1, 수업 분, 횟수, 금액)
- racket_prices.csv : 라켓 가격 (브랜드, 모델, 입문용/중급용/상급용, 정가, 할인가)
- shoe_prices.csv   : 테니스화 가격
"""

from __future__ import annotations

import csv
import statistics
from pathlib import Path

PRICE_DIR = Path(__file__).resolve().parent.parent / "data" / "prices"


def _read(name: str, price_dir: Path | None = None) -> list[dict]:
    path = (price_dir or PRICE_DIR) / name
    if not path.exists():
        return []
    with path.open(encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _selling_price(row: dict) -> int | None:
    """할인가가 있으면 할인가, 없으면 정가를 씁니다."""
    value = row.get("sale_price") or row.get("list_price")
    return int(value) if value else None


def _summary(values: list[float]) -> dict | None:
    if not values:
        return None
    return {
        "count": len(values),
        "mean": round(statistics.mean(values)),
        "median": round(statistics.median(values)),
        "min": round(min(values)),
        "max": round(max(values)),
    }


def lesson_cost(lesson_format: str = "1:1", minutes: int | None = None, price_dir: Path | None = None) -> dict | None:
    """사설 아카데미 레슨의 1회당 수강료를 요약합니다.

    Args:
        lesson_format: "1:1" 또는 "2:1"(2:1은 한 사람당 금액)
        minutes: 수업 시간(20 또는 30)으로 좁힐 때 적습니다. None이면 전체.
    """
    rows = [
        r
        for r in _read("lesson_prices.csv", price_dir)
        if r["type"] == "사설" and r["format"] == lesson_format and (minutes is None or int(r["lesson_minutes"]) == minutes)
    ]
    per_session = [int(r["price"]) / int(r["sessions"]) for r in rows]
    summary = _summary(per_session)
    if summary:
        summary["places"] = len({r["place"] for r in rows})
    return summary


def racket_cost(level: str = "입문용", price_dir: Path | None = None) -> dict | None:
    rows = [r for r in _read("racket_prices.csv", price_dir) if not level or r["level"] == level]
    return _summary([p for p in (_selling_price(r) for r in rows) if p])


def shoe_cost(price_dir: Path | None = None) -> dict | None:
    rows = _read("shoe_prices.csv", price_dir)
    return _summary([p for p in (_selling_price(r) for r in rows) if p])


def estimate_start_cost(
    lesson_format: str = "1:1",
    lessons_per_week: int = 1,
    months: int = 1,
    price_dir: Path | None = None,
) -> dict:
    """테니스를 시작할 때 드는 비용을 항목별로 계산합니다.

    레슨은 한 달을 4주로 봅니다. 라켓은 입문용, 테니스화는 전체 가격표 기준입니다.
    """
    lessons_per_week = max(1, min(int(lessons_per_week), 5))
    months = max(1, min(int(months), 12))
    sessions = 4 * lessons_per_week * months

    lesson = lesson_cost(lesson_format, price_dir=price_dir)
    racket = racket_cost("입문용", price_dir)
    shoes = shoe_cost(price_dir)

    parts: list[dict] = []
    if lesson:
        # 2:1 레슨의 가격표 금액은 두 사람 합계가 아니라 한 사람이 내는 금액입니다. 답에서 빠지지 않게 항목 이름에 적습니다.
        format_text = f"{lesson_format}, 한 사람당 금액" if lesson_format == "2:1" else lesson_format
        parts.append(
            {
                "item": f"레슨 ({format_text}, 주 {lessons_per_week}회, {months}개월, 모두 {sessions}회)",
                "mean": lesson["mean"] * sessions,
                "min": lesson["min"] * sessions,
                "max": lesson["max"] * sessions,
                "basis": f"사설 아카데미 {lesson['places']}곳의 가격 {lesson['count']}건, 1회 평균 {lesson['mean']:,}원",
            }
        )
    if racket:
        parts.append(
            {
                "item": "라켓 (입문용)",
                "mean": racket["mean"],
                "min": racket["min"],
                "max": racket["max"],
                "basis": f"입문용으로 표시된 라켓 {racket['count']}종",
            }
        )
    if shoes:
        parts.append(
            {
                "item": "테니스화",
                "mean": shoes["mean"],
                "min": shoes["min"],
                "max": shoes["max"],
                "basis": f"테니스화 {shoes['count']}종",
            }
        )
    return {
        "parts": parts,
        "total_mean": sum(p["mean"] for p in parts),
        "total_min": sum(p["min"] for p in parts),
        "total_max": sum(p["max"] for p in parts),
        "note": "레슨은 한 달을 4주로 계산. 코트 대여료, 공, 가방, 의류는 포함하지 않음. 가격은 2026년 12월에 모은 가격표 기준.",
    }


def format_estimate(result: dict) -> str:
    """계산 결과를 모델이 그대로 옮길 수 있는 글로 바꿉니다."""
    if not result["parts"]:
        return "[비용 계산] 가격표가 없어 계산하지 못했습니다."
    lines = ["[비용 계산 결과] 아래 숫자를 그대로 옮긴다. 다시 계산하지 않는다."]
    for p in result["parts"]:
        lines.append(f"- {p['item']}: 평균 {p['mean']:,}원 (범위 {p['min']:,}~{p['max']:,}원). 근거: {p['basis']}")
    lines.append(f"- 합계: 평균 {result['total_mean']:,}원 (범위 {result['total_min']:,}~{result['total_max']:,}원)")
    lines.append(f"- 참고: {result['note']}")
    return "\n".join(lines)
