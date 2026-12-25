"""현장 화면의 계산과 조회 (PRC-01, SHP-03). 라우터는 app/field_api.py.

시간 계산: 한 사람의 경과 시간 = 그 사람의 작업·중지 토막 길이의 합, 순작업 시간 = 경과 - 중지,
투입 공수 = 사람별 순작업 시간의 합. 종료한 뒤 다시 시작할 때까지의 빈 시간은 어디에도 넣지 않는다.
계산한 값은 저장하지 않는다(토막만 저장한다).
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Literal

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.company import (
    CompanyProfile,
    FieldCheckItem,
    FieldScreens,
    InspectionType,
    process_map,
)
from app.config import Settings
from app.models import (
    BomTemplate,
    BomTemplateLine,
    CadFeature,
    FieldJob,
    FieldJobCheck,
    FieldJobMaterial,
    FieldWorkSegment,
    GeneratedBom,
    GeneratedBomLine,
    Inspection,
    Item,
    OrderDrawing,
    Process,
    ProductionOrder,
    ProductModel,
    QualityStandard,
    User,
)
from app.trace import inspection_decisions, linked_documents

# 담당자가 확인한 도면 값(자동으로 읽기만 한 값은 현장에 보이지 않는다)
CHECKED_STATUSES = ("confirmed", "edited")

NO_DRAWING = ("drawing", "승인 도면")
NO_MATERIAL = ("material", "투입 자재")
QUANTITY = ("quantity", "생산 · 불량 수량")
NOT_STARTED = ("not_started", "작업 시작 기록")
STILL_WORKING = ("still_working", "끝내지 않은 사람의 종료 기록")

Applicability = Literal["required", "applicable", "undecided", "not_applicable"]


@dataclass(frozen=True)
class PersonTime:
    user_id: int
    name: str
    state: Literal["work", "pause", "stopped"]
    pause_reason: str | None
    first_started_at: datetime
    last_ended_at: datetime | None
    elapsed_seconds: int
    pause_seconds: int
    net_seconds: int


@dataclass(frozen=True)
class BomPart:
    part: str
    item_name: str
    quantity: Decimal | None
    unit: str


def people_times(db: Session, job_id: int, now: datetime) -> list[PersonTime]:
    """이 작업을 한 사람별 시간(먼저 시작한 사람부터)."""
    rows = db.execute(
        select(FieldWorkSegment, User.display_name)
        .join(User, User.id == FieldWorkSegment.user_id)
        .where(FieldWorkSegment.job_id == job_id)
        .order_by(FieldWorkSegment.started_at, FieldWorkSegment.id)
    ).all()
    by_user: dict[int, list[FieldWorkSegment]] = {}
    names: dict[int, str] = {}
    for segment, name in rows:
        by_user.setdefault(segment.user_id, []).append(segment)
        names[segment.user_id] = name
    people = []
    for user_id, segments in by_user.items():
        seconds = {"work": 0, "pause": 0}
        for segment in segments:
            length = (segment.ended_at or now) - segment.started_at
            seconds[segment.kind] += max(int(length.total_seconds()), 0)
        still_open = next((s for s in segments if s.ended_at is None), None)
        state: Literal["work", "pause", "stopped"] = "stopped"
        if still_open is not None:
            state = "work" if still_open.kind == "work" else "pause"
        people.append(
            PersonTime(
                user_id=user_id,
                name=names[user_id],
                state=state,
                pause_reason=still_open.reason_code if still_open is not None else None,
                first_started_at=segments[0].started_at,
                last_ended_at=None if still_open is not None else segments[-1].ended_at,
                elapsed_seconds=seconds["work"] + seconds["pause"],
                pause_seconds=seconds["pause"],
                net_seconds=seconds["work"],
            )
        )
    return people


def current_drawing(db: Session, order_id: int) -> OrderDrawing | None:
    """지금 따를 도면(마지막으로 승인한 줄)."""
    return db.scalars(
        select(OrderDrawing)
        .where(OrderDrawing.production_order_id == order_id)
        .order_by(OrderDrawing.id.desc())
        .limit(1)
    ).one_or_none()


def drawing_file_id(db: Session, order: ProductionOrder) -> int | None:
    """승인한 도면의 파일. 승인 전이면 번호로 이어진 도면 파일(BOM·용량을 찾을 때만 쓴다)."""
    approved = current_drawing(db, order.id)
    if approved is not None and approved.cad_file_id is not None:
        return approved.cad_file_id
    return linked_documents(db, order).drawing_file_id


def bom_parts(db: Session, order: ProductionOrder) -> list[BomPart]:
    """이 제작 건의 부위별 BOM: 도면으로 만든 BOM, 없으면 제품 모델의 표준 BOM."""
    file_id = drawing_file_id(db, order)
    if file_id is not None:
        bom_id = db.scalar(
            select(GeneratedBom.id)
            .where(GeneratedBom.file_id == file_id)
            .order_by(GeneratedBom.id.desc())
            .limit(1)
        )
        rows = db.execute(
            select(
                GeneratedBomLine.part,
                Item.item_name,
                GeneratedBomLine.quantity,
                GeneratedBomLine.unit,
            )
            .join(Item, Item.id == GeneratedBomLine.item_id)
            .where(GeneratedBomLine.bom_id == bom_id)
            .order_by(GeneratedBomLine.line_no)
        ).all()
        if rows:
            return [BomPart(*row) for row in rows]
    if not order.model_code:
        return []
    template_id = db.scalar(
        select(BomTemplate.id)
        .join(ProductModel, ProductModel.id == BomTemplate.model_id)
        .where(ProductModel.model_code == order.model_code)
        .order_by(BomTemplate.id.desc())
        .limit(1)
    )
    rows = db.execute(
        select(
            BomTemplateLine.part,
            Item.item_name,
            BomTemplateLine.base_quantity,
            BomTemplateLine.unit,
        )
        .join(Item, Item.id == BomTemplateLine.item_id)
        .where(BomTemplateLine.template_id == template_id)
        .order_by(BomTemplateLine.id)
    ).all()
    return [BomPart(*row) for row in rows]


def product_family(db: Session, order: ProductionOrder) -> str | None:
    if not order.model_code:
        return None
    return db.scalar(
        select(ProductModel.product_family).where(ProductModel.model_code == order.model_code)
    )


def checked_size(db: Session, order: ProductionOrder, screens: FieldScreens) -> Decimal | None:
    """도면에서 읽은 용량. 담당자가 확인하거나 고친 값만 쓴다."""
    file_id = drawing_file_id(db, order) if screens.size_feature else None
    if file_id is None:
        return None
    return db.scalar(
        select(CadFeature.value_number).where(
            CadFeature.file_id == file_id,
            CadFeature.name == screens.size_feature,
            CadFeature.status.in_(CHECKED_STATUSES),
        )
    )


def standard_hours(db: Session, settings: Settings, process_code: str) -> Decimal | None:
    """이 공정의 등록된 표준 공수(시간). 하나로 정해지지 않으면 None(효율을 보이지 않는다)."""
    mapping = process_map(settings)
    hours = [
        value
        for code, value in db.execute(
            select(Process.process_code, Process.standard_hours).where(
                Process.standard_hours.is_not(None), Process.standard_hours > 0
            )
        )
        if mapping.get(code, code) == process_code
    ]
    return hours[0] if len(hours) == 1 else None


def check_items(screens: FieldScreens, process_code: str) -> list[FieldCheckItem]:
    return [c for c in screens.checks if not c.processes or process_code in c.processes]


def remaining(
    db: Session, screens: FieldScreens, job: FieldJob, stage: str
) -> list[tuple[str, str]]:
    """그 단계 전에 남은 확인 항목 (코드, 이름)."""
    left: list[tuple[str, str]] = []
    if stage == "start":
        if current_drawing(db, job.production_order_id) is None:
            left.append(NO_DRAWING)
        if job.process_code in screens.material_processes and not db.scalar(
            select(func.count())
            .select_from(FieldJobMaterial)
            .where(FieldJobMaterial.job_id == job.id)
        ):
            left.append(NO_MATERIAL)
    if stage == "close":
        opened = db.scalars(
            select(FieldWorkSegment.ended_at).where(FieldWorkSegment.job_id == job.id)
        ).all()
        if not opened:
            left.append(NOT_STARTED)
        elif any(ended is None for ended in opened):
            left.append(STILL_WORKING)
        if screens.uses_quantity and job.total_qty is None:
            left.append(QUANTITY)
    done = set(db.scalars(select(FieldJobCheck.item_code).where(FieldJobCheck.job_id == job.id)))
    left += [
        (c.code, c.label)
        for c in check_items(screens, job.process_code)
        if c.stage == stage and c.code not in done
    ]
    return left


def order_inspection_types(profile: CompanyProfile) -> list[InspectionType]:
    """제작 건에 하는 검사 가운데 출하와 관계있는 것."""
    return [
        t
        for t in profile.inspection_types
        if t.target == "production_order" and (t.required_for_shipment or t.applies_by_order)
    ]


def applicability(kind: InspectionType, decided: dict[str, bool]) -> Applicability:
    if not kind.applies_by_order:
        return "required"
    if kind.code not in decided:
        return "undecided"
    return "applicable" if decided[kind.code] else "not_applicable"


def undecided_inspections(
    db: Session, profile: CompanyProfile, order_id: int
) -> list[InspectionType]:
    decided = inspection_decisions(db, order_id)
    return [t for t in order_inspection_types(profile) if applicability(t, decided) == "undecided"]


def standards_for(
    db: Session, order: ProductionOrder, kinds: Sequence[str]
) -> dict[str, list[QualityStandard]]:
    """검사 종류별 등록된 기준. 같은 항목이 공통과 모델에 다 있으면 모델 것을 쓴다."""
    models = [""] + ([order.model_code] if order.model_code else [])
    chosen: dict[tuple[str, str], QualityStandard] = {}
    for row in db.scalars(
        select(QualityStandard)
        .where(QualityStandard.inspection_type.in_(kinds), QualityStandard.model_code.in_(models))
        # 빈 글자(공통)가 먼저 오고 모델 것이 덮어쓴다
        .order_by(QualityStandard.model_code, QualityStandard.id)
    ):
        chosen[(row.inspection_type, row.item_name)] = row
    grouped: dict[str, list[QualityStandard]] = {}
    for (kind, _name), row in chosen.items():
        grouped.setdefault(kind, []).append(row)
    return grouped


def latest_inspections(db: Session, order_id: int) -> dict[str, Inspection]:
    latest: dict[str, Inspection] = {}
    for row in db.scalars(
        select(Inspection)
        .where(Inspection.production_order_id == order_id)
        .order_by(Inspection.inspected_at, Inspection.id)
    ):
        latest[row.inspection_type] = row
    return latest


def number_conditions(no: str) -> tuple[object, object]:
    """번호로 찾는 조건(똑같은 것, 일부가 같은 것). 대소문자는 가리지 않는다."""
    exact = func.lower(no)
    like = f"%{no}%"
    return (
        or_(
            func.lower(ProductionOrder.work_order_no) == exact,
            func.lower(ProductionOrder.order_no) == exact,
        ),
        or_(
            ProductionOrder.work_order_no.ilike(like),
            ProductionOrder.order_no.ilike(like),
            ProductionOrder.product_name.ilike(like),
        ),
    )
