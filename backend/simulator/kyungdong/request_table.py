"""가상 자료 요청 표(엑셀): 보낸 표와, 회사가 채워 돌려준 것처럼 가상 값으로 채운 표.

모두 지어낸 값이다(실제 회사의 견적·단가·원가가 아니다).
구조는 회사 폴더 request_form.py의 정의 그대로다.

  python -m simulator.request_table --out <폴더>
      → 가상_자료요청_표_보낸것.xlsx, 가상_자료요청_표_채운것.xlsx (6장짜리)
        가상_견적자료_요청_보낸것.xlsx, 가상_견적자료_요청_채운것.xlsx (줄인 3장짜리)
        (데이터통합관리의 "자료 요청 표 가져오기"에 둘을 함께 올려 본다)
  --drawing <도면 파일 이름> 을 주면(여러 번 가능) 견적 1·2번의 도면으로 그 이름을 적는다
        (시스템에 올라와 있는 가상 도면의 이름을 주면 "시스템 계산 vs 최종 견적"에 잡힌다).
"""

import argparse
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from app.companies.kyungdong.request_form import (
    ANSWERS,
    COSTS,
    OPTIONS,
    PAIRS,
    RATES,
    SHORT_PAIRS,
    SHORT_PARTS,
    SHORT_WORK,
    WORK,
    build_workbook,
)

Rows = dict[str, list[dict[str, Any]]]

# (견적 파일 이름, 견적 번호, 견적일, 품명, 견적 합계)
QUOTES: tuple[tuple[str, str | None, str, str, int], ...] = (
    ("가상 견적서 VQ-R-01.pdf", "VQ-R-01", "2026-03-02", "가상 반응기 1000L", 30_000_000),
    ("가상 견적서 VQ-R-02.pdf", "VQ-R-02", "2026-04-11", "가상 저장탱크 2000L", 42_000_000),
    ("가상 견적서 VQ-R-03.pdf", None, "2026-05-20", "가상 혼합탱크 500L", 18_500_000),
    ("가상 견적서 VQ-R-04.pdf", "VQ-R-04", "2026-06-05", "가상 반응기 3000L", 61_000_000),
)
DEFAULT_DRAWINGS = ("가상-조립도-01.dwg", "가상-조립도-02.dwg")


def sent_rows() -> Rows:
    """회사에 보내는 표: 미리 채운 칸만 있다."""
    return {
        PAIRS: [
            {
                "no": index,
                "quote_date": day,
                "quote_no": number,
                "product_name": product,
                "file_name": file_name,
                "version_count": 1,
                "folder": "(찾지 못함)",
            }
            for index, (file_name, number, day, product, _) in enumerate(QUOTES, start=1)
        ],
        RATES: [
            {"kind": "자재", "name": "가상 판재 6T", "count": 4, "read_price": 250_000},
            {"kind": "자재", "name": "가상 판재 8T", "count": 3},
            {"kind": "구매품", "name": "가상 맨홀", "count": 2},
        ],
        WORK: [
            {
                "quote_date": day,
                "quote_no": number,
                "product_name": product,
                "file_name": file_name,
                "fabrication_amount": 5_000_000,
            }
            for file_name, number, day, product, _ in QUOTES[:3]
        ],
        OPTIONS: [
            {
                "category": category,
                "name": name,
                "amount": amount,
                "quote_date": QUOTES[0][2],
                "product_name": QUOTES[0][3],
                "file_name": QUOTES[0][0],
            }
            for category, name, amount in (
                ("제어반", "가상 CONTROL PANEL", 1_500_000),
                ("추가 옵션", "가상 LOAD CELL 추가", 2_800_000),
                ("교반기·부속", "가상 교반기", 2_000_000),
            )
        ],
        COSTS: [
            {
                "quote_date": day,
                "quote_no": number,
                "product_name": product,
                "file_name": file_name,
                "quote_amount": amount,
            }
            for file_name, number, day, product, amount in QUOTES
        ],
        ANSWERS: [
            {
                "no": "S01",
                "drawing_file": "가상 폴더/가상 도면 01.dwg",
                "feature_label": label,
                "rule_value": rule,
                "vision_value": vision,
            }
            for label, rule, vision in (
                ("재질", "STS304", "STS316L"),
                ("내경", "1100", "1100"),
                ("두께", "6", "8"),
                ("높이", "(값을 찾지 못함)", "1400"),
            )
        ],
    }


def filled_rows(drawings: Sequence[str] = ()) -> Rows:
    """회사가 ✎ 칸을 채워 돌려준 표(가상 값). 일부 줄은 답 없이 둔다."""
    names = list(drawings) or list(DEFAULT_DRAWINGS)
    rows = sent_rows()
    pairs = rows[PAIRS]
    pairs[0].update(drawings=f"{names[0]}\n가상-부품-01.dwg", is_final="예", is_ordered="예")
    pairs[1].update(drawings=names[-1], is_final="예", is_ordered="아니요", memo="가상 메모")
    pairs[2].update(is_final="아니요", is_ordered="아니요")
    rates = rows[RATES]
    rates[0].update(read_ok="예", price=260_000, unit="장", month="2026-08")
    rates[1].update(price="3,100", unit="kg", month="2026-08")
    work = rows[WORK]
    work[0].update(
        {
            "W-DESIGN:persons": 1,
            "W-DESIGN:days": 2,
            "W-WELD:persons": 2,
            "W-WELD:days": 4,
            "W-POLISH:persons": 1,
            "W-POLISH:days": 0.5,
            "memo": "가상: 연마는 반나절",
        }
    )
    work[1].update({"W-WELD:persons": 3, "W-WELD:days": 6})
    options = rows[OPTIONS]
    options[0].update(basis="가상 기준: 인버터 1대일 때", same_amount="예")
    options[1].update(basis="가상 기준: 다리 수만큼", same_amount="아니요")
    costs = rows[COSTS]
    costs[0].update(material=9_000_000, outsourcing=3_000_000, labor=11_000_000)
    costs[1].update(total=35_000_000, memo="가상: 내역은 모름")
    answers = rows[ANSWERS]
    answers[0].update(side="프로그램")
    answers[1].update(side="둘 다 맞음")
    answers[2].update(side="둘 다 틀림", correct_value="7")
    return rows


# ---- 줄인 표(3장). 같은 가상 견적을 쓰되 1번 견적은 두 판(파일 두 개)이다.
SHORT_QUOTES: tuple[tuple[str, str, str, str, int], ...] = (
    ("가상 견적서 VQ-S-01.pdf", "2026-03-02", "가상 반응기", "1,000L", 31_000_000),
    ("가상 견적서 VQ-S-01-수정.pdf", "2026-03-05", "가상 반응기", "1,000L", 30_000_000),
    ("가상 견적서 VQ-S-02.pdf", "2026-04-11", "가상 저장탱크", "2,000L", 42_000_000),
    ("가상 견적서 VQ-S-03.pdf", "2026-05-20", "가상 혼합탱크", "500L", 18_500_000),
)
SHORT_SIZES = ("500L 미만", "500L 이상 2,000L 미만", "2,000L 이상 10,000L 미만")


def short_sent_rows() -> Rows:
    """회사에 보내는 줄인 표: 미리 채운 칸(회색)만 있다."""
    work: list[dict[str, Any]] = [
        {
            "family": "가상 반응기",
            "size": SHORT_SIZES[1],
            "work_name": "가상 WELDING",
            "quote_persons": "가상 기술자 1, 보조 2",
            "quote_days": 10,
            "quote_rate": 480_000,
            "source_file": SHORT_QUOTES[1][0],
            "source_date": SHORT_QUOTES[1][1],
        },
        {
            "family": "가상 반응기",
            "size": SHORT_SIZES[1],
            "work_name": "가상 ASSEMBLING",
            "quote_persons": "가상 기술자 1, 보조 1",
            "quote_days": 5,
            "quote_rate": 400_000,
            "source_file": SHORT_QUOTES[1][0],
            "source_date": SHORT_QUOTES[1][1],
        },
        # 견적서에 금액만 있던 작업: 이름만 미리 채워져 있다
        {"family": "가상 반응기", "size": SHORT_SIZES[1], "work_name": "가상 DESIGN"},
        # 견적서에 없는 크기 구간: 빈 줄
        {"family": "가상 반응기", "size": SHORT_SIZES[0], "work_name": "가상 WELDING"},
        {"family": "가상 반응기", "size": SHORT_SIZES[2], "work_name": "가상 WELDING"},
    ]
    return {
        SHORT_PAIRS: [
            {
                "file_name": file_name,
                "quote_date": day,
                "product_name": product,
                "capacity": capacity,
                "quote_amount": amount,
            }
            for file_name, day, product, capacity, amount in SHORT_QUOTES
        ],
        SHORT_WORK: work,
        SHORT_PARTS: [
            {"name": "가상 사이트 글라스", "spec": "가상 SIGHT GLASS Ø150", "count": 12},
            {"name": "가상 제어반", "spec": "가상 제어반(35KW)", "count": 3},
            {"name": "가상 바텀 밸브", "spec": "가상 25A", "count": 7},
        ],
    }


def short_filled_rows(drawings: Sequence[str] = ()) -> Rows:
    """회사가 노란 칸을 채워 돌려준 줄인 표(가상 값). 일부 줄은 답 없이 둔다."""
    names = list(drawings) or list(DEFAULT_DRAWINGS)
    rows = short_sent_rows()
    pairs = rows[SHORT_PAIRS]
    pairs[0].update(is_final="아니오", is_ordered="아니오")
    pairs[1].update(drawings=f"{names[0]}, 가상-부품-01.dwg", is_final="예", is_ordered="예")
    pairs[2].update(drawings=names[-1], is_final="예", is_ordered="모름")
    work = rows[SHORT_WORK]
    work[0].update(persons=3, days=4, memo="가상: 보통은 4일")  # 견적서와 다른 보통 값
    work[2].update(persons=1, days=2, rate=300_000)  # 빈칸 채우기
    work[3].update(persons=2, days=2.5)  # 견적서에 없던 크기 구간
    parts = rows[SHORT_PARTS]
    parts[0].update(price=180_000, vendor="가상 상사")
    parts[1].update(price="1,500,000", memo="가상: 인버터 1대 기준")
    return rows


def short_sent_workbook() -> bytes:
    return build_workbook(short_sent_rows())


def short_filled_workbook(drawings: Sequence[str] = ()) -> bytes:
    return build_workbook(short_filled_rows(drawings))


def sent_workbook() -> bytes:
    return build_workbook(sent_rows())


def filled_workbook(drawings: Sequence[str] = ()) -> bytes:
    return build_workbook(filled_rows(drawings))


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m simulator.request_table")
    parser.add_argument("--out", required=True, help="엑셀 두 개를 쓸 폴더")
    parser.add_argument(
        "--drawing", action="append", default=[], help="견적 1·2번에 적을 도면 이름"
    )
    args = parser.parse_args(argv)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "가상_자료요청_표_보낸것.xlsx").write_bytes(sent_workbook())
    (out / "가상_자료요청_표_채운것.xlsx").write_bytes(filled_workbook(args.drawing))
    (out / "가상_견적자료_요청_보낸것.xlsx").write_bytes(short_sent_workbook())
    (out / "가상_견적자료_요청_채운것.xlsx").write_bytes(short_filled_workbook(args.drawing))
    print(f"가상 자료 요청 표 4개(6장짜리 2개, 줄인 3장짜리 2개)를 만들었습니다: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
