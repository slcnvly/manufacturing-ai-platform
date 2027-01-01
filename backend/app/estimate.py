"""견적 작성의 공통 틀 (QTE-03): 값의 상태, 줄·칸, 합계, 확인 필요 사항, 확정 조건.

방침(PM 미팅 2026-12-05, 사용자 전달 2026-12-08): 값이 없어도 합계를 낸다.
  확실(sure)      자료에서 그대로 읽었거나 사람이 넣거나 확인한 값. 표시 없음.
  추정(estimated) 지난 자료로 추천한 값, 근거가 약하게 읽힌 값. 계산에 넣는다(노란 알림).
  없음(missing)   추천할 근거도 없는 값. 0으로 계산에 넣는다(빨간 알림).
합계 옆에는 늘 "추정 n건, 없음 n건 포함"을 보여 준다. 추정은 아직 확인하지 않은 것만 센다.

회사마다 다른 것(줄과 칸, 계산식, 문구, 출처)은 회사 폴더의 견적 도구(EstimateKit)가 정한다.
이 파일에는 회사 이름·회사별 값이 없다. 금액은 모두 원 단위 정수이고 반올림은 5 이상 올림이다.
"""

import importlib
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from dataclasses import field as default
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import TYPE_CHECKING, Any, Literal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.company import profile_for
from app.models import Estimate, EstimateValue

if TYPE_CHECKING:
    from app.config import Settings
    from app.estimate_recommend import Recommender

State = Literal["sure", "estimated", "missing"]
Origin = Literal[
    "read", "weak_read", "recommended", "default", "human", "zero_ok", "standard", "none"
]
ValueKind = Literal["number", "money", "text", "choice"]

STATE_LABELS: dict[str, str] = {"sure": "확실", "estimated": "추정", "missing": "없음"}
ORIGIN_LABELS: dict[str, str] = {
    "read": "자료에서 읽음",
    "weak_read": "근거가 약하게 읽힘",
    "recommended": "지난 견적으로 추천",
    "default": "기본값",
    "human": "사람이 넣음",
    "zero_ok": "해당 없음(확인함)",
    "standard": "회사 기준",
    "none": "근거 없음",
}

# 견적서 머리 칸: (칸 이름, 화면에 보이는 말). 회사 견적 도구가 순서와 말을 바꿀 수 있다.
HEAD_FIELDS: tuple[tuple[str, str], ...] = (
    ("customer_name", "받는 곳"),
    ("title", "건명"),
    ("quote_date", "견적일"),
    ("validity", "유효기간"),
    ("delivery", "납기"),
    ("delivery_place", "인도 장소"),
    ("estimate_no", "견적 번호"),
)

WON = Decimal(1)


def won(amount: Decimal) -> Decimal:
    """원 단위 정수로 반올림(5 이상 올림)."""
    return amount.quantize(WON, rounding=ROUND_HALF_UP)


def money_text(amount: Decimal) -> str:
    """세 자리 쉼표를 넣은 원 단위 글자."""
    return f"{won(amount):,}"


@dataclass(frozen=True)
class Column:
    """줄의 칸 하나. derived = 계산해서 보여 주는 칸(고칠 수 없다)."""

    field: str
    label: str
    kind: ValueKind = "number"
    unit: str = ""
    derived: bool = False
    # 고를 수 있는 값(kind == "choice"): 값 → 화면에 보이는 말
    choices: Mapping[str, str] = default(default_factory=dict)
    allow_negative: bool = False
    # 이 화면에서는 고칠 수 없는 값(출처 화면에서 고친다). 추정이면 확인만 할 수 있다.
    readonly: bool = False
    # 화면 칸 너비(픽셀). 0이면 값의 종류에 따른 기본 너비를 쓴다
    width: int = 0
    # 회사 안에서만 보는 칸(네고 이유 등). 인쇄와 견적서 엑셀에는 나오지 않는다
    internal: bool = False
    # 그 줄을 마지막으로 고친 사람의 이름을 보이는 칸(derived와 함께 쓴다)
    writer: bool = False


@dataclass(frozen=True)
class Section:
    """견적서의 한 묶음(그 회사 견적서 양식의 순서와 말). addable = 줄을 더하고 뺄 수 있다."""

    key: str
    label: str
    columns: tuple[Column, ...]
    addable: bool = False
    hint: str = ""
    # 이 칸의 값이 같은 줄끼리 묶어 소계를 낸다(예: 구역). 빈 값이면 묶지 않는다
    group_by: str = ""
    # 확인 묶음의 이름에 쓸 칸(예: 규격). 같은 이유의 추정을 묶을 때 무엇의 묶음인지 알려 준다
    group_label: str = ""

    def column(self, name: str) -> Column | None:
        return next((c for c in self.columns if c.field == name), None)


@dataclass
class ValueDraft:
    """회사 견적 도구가 만든 값 하나(저장 전)."""

    section: str
    line_key: str
    line_sort: int
    field: str
    kind: ValueKind = "number"
    value: Decimal | None = None
    text_value: str | None = None
    state: State = "sure"
    origin: Origin = "read"
    reason: str | None = None
    basis: dict[str, Any] | None = None
    rec_key: str | None = None
    rec_feature: Decimal | None = None


@dataclass(frozen=True)
class Cell:
    section: str
    line_key: str
    line_sort: int
    field: str
    value: Decimal | None
    text_value: str | None
    state: str


class Cells:
    """한 견적의 값 묶음. 없는 숫자는 0으로 읽는다(없음 = 0으로 계산)."""

    def __init__(self, cells: Iterable[Cell]) -> None:
        self._cells = {(c.line_key, c.field): c for c in cells}
        lines: dict[str, list[tuple[int, str]]] = {}
        for c in self._cells.values():
            rows = lines.setdefault(c.section, [])
            if (c.line_sort, c.line_key) not in rows:
                rows.append((c.line_sort, c.line_key))
        self._lines = {key: [k for _, k in sorted(rows)] for key, rows in lines.items()}

    def number(self, line_key: str, name: str) -> Decimal:
        cell = self._cells.get((line_key, name))
        return Decimal(0) if cell is None or cell.value is None else cell.value

    def text(self, line_key: str, name: str) -> str | None:
        cell = self._cells.get((line_key, name))
        return None if cell is None else cell.text_value

    def lines(self, section: str) -> list[str]:
        return list(self._lines.get(section, []))


@dataclass(frozen=True)
class SummaryRow:
    """합계 표의 한 줄(본체, 운반·설치, 합계 등). strong = 굵게."""

    key: str
    label: str
    amount: Decimal
    strong: bool = False


@dataclass(frozen=True)
class Computed:
    """계산 결과. amounts = 줄 금액(원), derived = 줄의 계산 칸(중량 등), total = 합계(원)."""

    amounts: Mapping[str, Decimal]
    summary: tuple[SummaryRow, ...]
    total: Decimal
    derived: Mapping[str, Mapping[str, Decimal]] = default(default_factory=dict)


def freeze(computed: Computed) -> dict[str, Any]:
    """계산 결과 → 저장할 모양(JSON). 숫자는 글자로 둔다(자릿수를 잃지 않는다)."""
    return {
        "amounts": {key: str(amount) for key, amount in computed.amounts.items()},
        "summary": [
            {"key": s.key, "label": s.label, "amount": str(s.amount), "strong": s.strong}
            for s in computed.summary
        ],
        "total": str(computed.total),
        "derived": {
            key: {name: str(value) for name, value in cells.items()}
            for key, cells in computed.derived.items()
        },
    }


def thaw(saved: Mapping[str, Any]) -> Computed:
    """저장해 둔 확정 금액 → 계산 결과. freeze의 반대다."""
    return Computed(
        amounts={key: Decimal(amount) for key, amount in saved["amounts"].items()},
        summary=tuple(
            SummaryRow(s["key"], s["label"], Decimal(s["amount"]), bool(s["strong"]))
            for s in saved["summary"]
        ),
        total=Decimal(saved["total"]),
        derived={
            key: {name: Decimal(value) for name, value in cells.items()}
            for key, cells in saved.get("derived", {}).items()
        },
    )


@dataclass(frozen=True)
class BuildContext:
    db: Session
    settings: "Settings"
    source_type: str
    source_id: int | None
    quote_date: date
    recommender: "Recommender"


@dataclass
class Built:
    """출처 자료에서 만든 견적의 첫 모습."""

    title: str
    values: list[ValueDraft]
    customer_name: str | None = None
    source_label: str | None = None
    notes: list[str] = default(default_factory=list)
    # 머리 칸의 처음 값(없으면 빈칸)
    validity: str | None = None
    delivery: str | None = None
    delivery_place: str | None = None


class BuildError(ValueError):
    """출처 자료로 견적을 만들 수 없다(고정 문구만 담는다)."""


@dataclass(frozen=True)
class FirstStep:
    """이 견적(자료)보다 먼저 끝내야 하는 일: 알리는 말, 그 화면의 주소, 단추의 말."""

    message: str
    link: str
    action: str


@dataclass(frozen=True)
class SourceOption:
    """견적을 시작할 수 있는 출처 한 건(도면 파일, 현장 등)."""

    source_id: int
    label: str
    detail: str = ""
    # 이 자료를 먼저 확정해야 하면 그 안내(없으면 바로 시작해도 된다)
    first_step: FirstStep | None = None


@dataclass(frozen=True)
class WorkRequest:
    """확정한 견적으로 작업지시를 만들어 달라는 요청. estimate = 견적 행(models.Estimate)."""

    db: Session
    settings: "Settings"
    estimate: Any
    order_confirmed_at: Any
    due_date: date | None
    planned_ship_date: date | None
    # 이 건의 수주번호(현장 단위 회사가 엑셀로 올린 수주). 고르지 않았으면 None
    sales_order_no: str | None = None


class WorkError(ValueError):
    """이 견적으로 작업지시를 만들 수 없다(고정 문구만 담는다). 화면에는 409로 간다."""


@dataclass(frozen=True)
class Preset:
    """기준표에서 고르는 줄 하나(예: 차종 × 지역의 운반비). 금액을 모르면 None."""

    key: str
    label: str
    amount: Decimal | None = None


@dataclass(frozen=True)
class EstimateKit:
    """회사 견적 도구. 회사 폴더의 모듈이 KIT 이름으로 내놓는다."""

    # 출처 종류 → 화면에 보이는 말(예: 도면 파일). "manual"은 출처 없이 빈 견적.
    source_types: Mapping[str, str]
    sections: tuple[Section, ...]
    build: Callable[[BuildContext], Built]
    compute: Callable[[Cells], Computed]
    # 더할 수 있는 묶음에 새 줄을 만든다(묶음 key, 줄 번호) → 값 목록
    new_line: Callable[[str, int], list[ValueDraft]] | None = None
    # 시작할 수 있는 출처 목록(출처 종류) → 최근 것부터
    sources: Callable[[Session, "Settings", str], Sequence[SourceOption]] | None = None
    # 그 출처의 도면 파일(미리보기용): (출처 종류, 출처 id) → source_id가 도면 파일 id
    drawings: Callable[[Session, str, int | None], Sequence[SourceOption]] | None = None
    # 항목 → 추천 방법 이름(문서·화면 안내용)
    methods: Mapping[str, str] = default(default_factory=dict)
    # 견적서 내려받기의 머리글(회사 서류의 말)
    document_title: str = "견적서"
    # 합계 표를 명세(묶음) 앞에 보여 주는가(회사 견적서 양식의 순서)
    summary_first: bool = False
    # 견적서 머리 칸의 순서와 말(회사 견적서 첫 쪽)
    head: tuple[tuple[str, str], ...] = HEAD_FIELDS
    # 확정하려면 비어 있으면 안 되는 머리 칸(칸 이름).
    # 비어 있으면 확인 목록에 빨강 "없음"으로 나온다
    confirm_requires: tuple[str, ...] = ("customer_name", "validity")
    # 확정한 견적 → 작업지시. 만든 제작 건(app.models.ProductionOrder, flush한 것) 목록을 돌려준다.
    # 없으면 공통 방식(견적 한 건 = 작업지시 한 건)으로 만든다
    to_work: Callable[[WorkRequest], Sequence[Any]] | None = None
    # 이 견적의 일이 다른 길로 이미 작업지시가 됐는가(할 일 목록에서 빼려고 묻는다)
    work_made: Callable[[Session, Any], bool] | None = None
    # 이 견적으로 작업지시를 만들기 전에 먼저 끝내야 하는 일(없으면 None). to_work가 막는 조건과
    # 같아야 한다: 화면이 막히기 전에 미리 알려 주는 데 쓴다
    first_step: Callable[[Session, Any], FirstStep | None] | None = None
    # 현장 단위 회사: 이 출처 종류의 출처 id가 현장 부재 목록의 id다(현장과 견적을 잇는 데 쓴다)
    site_source: str = ""
    # 묶음(key) → 기준표에서 고를 수 있는 줄 목록(견적일 기준). 없으면 고르는 단추가 없다
    preset_sections: tuple[str, ...] = ()
    presets: Callable[[Session, "Settings", str, date], Sequence[Preset]] | None = None
    # 고른 줄의 값: (새 줄의 값 목록, 고른 것) → 값을 채운 목록
    fill_preset: Callable[[list[ValueDraft], Preset], list[ValueDraft]] | None = None
    # 값은 다 있지만 확정하면 안 되는 까닭(예: 깎아 준 이유가 없음)
    line_blockers: Callable[[Cells], list[str]] | None = None
    # 작업지시서 새 판을 만들기 전에 사람이 볼 것(예: 견적에서 직접 고친 수량이 부재 목록과 다름)
    work_warnings: Callable[[Session, Any], list[str]] | None = None

    def section(self, key: str) -> Section | None:
        return next((s for s in self.sections if s.key == key), None)


def kit_for(settings: "Settings") -> EstimateKit | None:
    """이 실행 환경(회사)의 견적 도구. 회사 프로필에 없으면 None(그 API는 404)."""
    path = profile_for(settings).estimate_module
    if not path:
        return None
    kit = importlib.import_module(path).KIT
    assert isinstance(kit, EstimateKit)
    return kit


@dataclass(frozen=True)
class Counts:
    estimated: int
    missing: int
    # 확정을 막는 것: 값을 넣거나 "0이 맞음"을 확인하지 않은 없음, 확인하지 않은 추정
    open_missing: int
    open_estimated: int

    @property
    def open_total(self) -> int:
        return self.open_missing + self.open_estimated


def count_states(states: Iterable[tuple[str, bool]]) -> Counts:
    """(상태, 확인함) 목록 → 건수."""
    estimated = missing = open_estimated = 0
    for state, accepted in states:
        if state == "missing":
            missing += 1
        elif state == "estimated":
            estimated += 1
            if not accepted:
                open_estimated += 1
    return Counts(estimated, missing, missing, open_estimated)


def open_estimated_count() -> Any:
    """아직 사람이 확인하지 않은 추정 칸 수(Estimate 한 줄에 거는 값).

    Estimate.estimated_count에는 처음에 추정이었던 칸 수(확인한 것 포함)가 그대로 남는다.
    """
    return (
        select(func.count())
        .select_from(EstimateValue)
        .where(
            EstimateValue.estimate_id == Estimate.id,
            EstimateValue.state == "estimated",
            EstimateValue.accepted.is_(False),
        )
        .correlate(Estimate)
        .scalar_subquery()
    )


def summary_text(counts: Counts) -> str:
    """합계 옆에 늘 보이는 문구. 추정은 아직 확인하지 않은 것만 센다(확인할 때마다 준다)."""
    return f"추정 {counts.open_estimated}건, 없음 {counts.missing}건 포함"


CONFIRM_BLOCKED_MISSING = '없음(빨강) 항목은 값을 넣거나 "0이 맞음"을 하나씩 확인해야 확정됩니다.'
CONFIRM_BLOCKED_ESTIMATED = '추정(노랑) 항목은 "추천값 그대로 씀"을 확인해야 확정됩니다.'


def head_missing(kit: EstimateKit, row: Any) -> list[tuple[str, str]]:
    """확정하려면 있어야 하는데 비어 있는 머리 칸: (칸 이름, 화면에 보이는 말)."""
    labels = dict(kit.head)
    return [(name, labels[name]) for name in _empty_heads(kit.confirm_requires, row)]


def _empty_heads(required: Sequence[str], row: Any) -> list[str]:
    return [name for name in required if not (getattr(row, name, None) or "").strip()]


def shown_missing(required: Sequence[str], row: Any) -> int:
    """화면·목록·내려받기에 보이는 "없음" 건수. 어디서나 이 숫자 하나를 쓴다.

    값의 없음(row.missing_count)에, 작성 중이면 비어 있는 확정 필수 머리 칸(받는 곳·유효기간 등)을
    더한다. 확정한 견적은 머리 칸이 다 차 있으므로 값의 없음뿐이다.
    required = 회사 견적 도구의 confirm_requires.
    """
    head = len(_empty_heads(required, row)) if row.status == "draft" else 0
    return int(row.missing_count) + head


def confirm_blockers(counts: Counts, missing_head: Sequence[tuple[str, str]] = ()) -> list[str]:
    blockers: list[str] = []
    if missing_head:
        names = ", ".join(label for _, label in missing_head)
        blockers.append(f"{names} 칸이 비어 있습니다. 적어야 확정됩니다.")
    if counts.open_missing:
        blockers.append(f"{CONFIRM_BLOCKED_MISSING} (남은 것 {counts.open_missing}건)")
    if counts.open_estimated:
        blockers.append(f"{CONFIRM_BLOCKED_ESTIMATED} (남은 것 {counts.open_estimated}건)")
    return blockers
