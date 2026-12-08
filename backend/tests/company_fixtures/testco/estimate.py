"""자동 테스트 전용 회사의 견적 도구(실제 회사의 견적 구조가 아니다).

공통 틀(app/estimate.py, estimate_api.py, estimate_recommend.py)을 회사 값 없이 시험한다.
  품목 줄: 이름, 수량(읽은 값), 단가(지난 견적의 가운데 값으로 추천, 없으면 없음)
          → 금액 = 수량 × 단가
  운반 줄: 금액(지난 견적의 가장 최근 값으로 추천, 없으면 없음)
  끝자리: none 또는 floor_1000(천 원 아래 버림) — 기본값(추정)
  합계 = 품목 금액의 합 + 운반
출처 "sample"의 source_id가 수량이 된다(시험에서 값을 바꾸기 쉽게).
"""

from collections.abc import Sequence
from decimal import ROUND_FLOOR, Decimal

from sqlalchemy.orm import Session

from app.config import Settings
from app.estimate import (
    BuildContext,
    BuildError,
    Built,
    Cells,
    Column,
    Computed,
    EstimateKit,
    Section,
    SourceOption,
    SummaryRow,
    ValueDraft,
    won,
)

ROUNDINGS = {"none": "그대로", "floor_1000": "천 원 아래 버림"}

SECTIONS = (
    Section(
        "items",
        "시험 품목",
        (
            Column("name", "품목", "text"),
            Column("quantity", "수량", "number", "개"),
            Column("unit_price", "단가", "money", "원"),
            Column("amount", "금액", "money", "원", derived=True),
        ),
        addable=True,
    ),
    Section(
        "transport", "시험 운반", (Column("name", "내용", "text"), Column("fee", "금액", "money"))
    ),
    Section(
        "rule",
        "시험 끝자리",
        (Column("name", "내용", "text"), Column("rounding", "끝자리", "choice", choices=ROUNDINGS)),
    ),
)


def _price(context: BuildContext, line_key: str, sort: int, item: str) -> ValueDraft:
    found = context.recommender.suggest([f"price|{item}", "price|*"], "median")
    draft = ValueDraft("items", line_key, sort, "unit_price", "money", rec_key=f"price|{item}")
    if found is None:
        draft.state, draft.origin = "missing", "none"
        draft.reason = "추천할 지난 견적이 없습니다."
    else:
        draft.value, draft.state, draft.origin = found.value, "estimated", "recommended"
        draft.reason, draft.basis = found.reason(), found.basis()
    return draft


def build(context: BuildContext) -> Built:
    if context.source_type != "sample" or context.source_id is None or context.source_id <= 0:
        raise BuildError("시험 출처가 아닙니다.")
    values = [
        ValueDraft("items", "item:1", 1, "name", "text", text_value="시험품"),
        ValueDraft("items", "item:1", 1, "quantity", value=Decimal(context.source_id)),
        _price(context, "item:1", 1, "시험품"),
        ValueDraft("transport", "transport", 50, "name", "text", text_value="시험 운반"),
    ]
    fee = context.recommender.suggest(["fee"], "latest")
    transport = ValueDraft("transport", "transport", 50, "fee", "money", rec_key="fee")
    if fee is None:
        transport.state, transport.origin = "missing", "none"
        transport.reason = "추천할 지난 견적이 없습니다."
    else:
        transport.value, transport.state, transport.origin = fee.value, "estimated", "recommended"
        transport.reason, transport.basis = fee.reason(), fee.basis()
    values.append(transport)
    values.append(ValueDraft("rule", "rule", 90, "name", "text", text_value="합계 끝자리"))
    values.append(
        ValueDraft(
            "rule",
            "rule",
            90,
            "rounding",
            "choice",
            text_value="none",
            state="estimated",
            origin="default",
            reason="회사 기본값입니다.",
        )
    )
    return Built(title="시험 견적", values=values, source_label=f"시험 출처 {context.source_id}")


def compute(cells: Cells) -> Computed:
    amounts: dict[str, Decimal] = {}
    for key in cells.lines("items"):
        amounts[key] = won(cells.number(key, "quantity") * cells.number(key, "unit_price"))
    items = sum(amounts.values(), Decimal(0))
    fee = won(cells.number("transport", "fee"))
    amounts["transport"] = fee
    total = items + fee
    if cells.text("rule", "rounding") == "floor_1000":
        total = (total / 1000).to_integral_value(rounding=ROUND_FLOOR) * 1000
    return Computed(
        amounts=amounts,
        summary=(
            SummaryRow("items", "시험 품목 합", items),
            SummaryRow("transport", "시험 운반", fee),
            SummaryRow("total", "합계", total, strong=True),
        ),
        total=total,
    )


def new_line(section: str, number: int) -> list[ValueDraft]:
    key = f"item:new{number}"
    return [
        ValueDraft(
            "items", key, 10, "name", "text", text_value=f"새 품목 {number}", origin="human"
        ),
        ValueDraft("items", key, 10, "quantity", state="missing", origin="none"),
        ValueDraft("items", key, 10, "unit_price", "money", state="missing", origin="none"),
    ]


def sources(db: Session, settings: Settings, source_type: str) -> Sequence[SourceOption]:
    return [SourceOption(1, "시험 출처 1"), SourceOption(2, "시험 출처 2", "수량 2")]


KIT = EstimateKit(
    source_types={"sample": "시험 출처"},
    sections=SECTIONS,
    build=build,
    compute=compute,
    new_line=new_line,
    sources=sources,
    methods={"단가": "median", "운반": "latest"},
    document_title="시험 견적서",
)
