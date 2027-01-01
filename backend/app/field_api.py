"""현장 화면(/pop) API (PRC-01, SHP-03, SHP-01, INB-02).

회사 프로필에 field_screens가 없는 회사에서는 404다.

- 현장에서 넣은 값과 사무실 화면은 같은 표를 쓴다. 공정 시작·종료 = process_results, 투입 자재 =
  material_usages, 검사 판정 = inspections, 제품 LOT과 적재 위치 = shipments. 현장 전용 표에는
  사무실 표에 없는 것(사람별 시간, 확인 항목, 작업 수량, 도면 승인)만 둔다.
- 시각은 서버 시각이다. 화면이 보낸 시각은 받지 않는다.
- 같은 단추를 두 번 눌러도 기록이 두 번 생기지 않는다(이미 그 상태면 지금 상태를 돌려준다).
- 작업자는 로그인한 계정이다.
- 금액은 다루지 않는다.
권한: 조회는 PRC 읽기, 작업 기록은 PRC 쓰기, 검사는 inspection.write, 출하 확정은 shipment.write,
도면 승인은 drawing.approve [가정: 관리자와 견적 담당].
"""

import hashlib
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import PurePosixPath
from typing import Annotated, Any, Literal
from urllib.parse import quote

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
    status,
)
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import exists, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import field_work as work
from app.audit import AuditContext, record_audit
from app.auth_deps import CurrentUser
from app.company import CompanyProfile, FieldScreens, final_process_code, profile_for
from app.config import Settings, get_settings
from app.db import get_db
from app.models import (
    CadFile,
    Customer,
    FieldJob,
    FieldJobCheck,
    FieldJobMaterial,
    FieldWorkSegment,
    Inspection,
    InspectionFile,
    InspectionRequirement,
    Location,
    MaterialLot,
    MaterialUsage,
    Measurement,
    MemberList,
    MemberListLine,
    MemberSpec,
    OrderDrawing,
    ProcessResult,
    ProductionOrder,
    QualityStandard,
    Shipment,
    ShipmentLine,
    SiteDrawing,
    User,
    WorkOrderLine,
)
from app.numbering import bundle_number
from app.order_excel import safe_file_name
from app.permissions import has_action, has_permission, require_action, require_permission
from app.process_routes import NOT_IN_ROUTE, passes_through, processes_for_order
from app.shp_shipments import ShipmentCreate, ShipmentUpdate, add_shipment, update_shipment
from app.trace import (
    completed_shipments,
    inspection_decisions,
    inspection_gaps,
    linked_documents,
    local_date,
    shipment_checks,
)

LIST_LIMIT = 50
LOOKUP_LIMIT = 20
MULTIPART_OVERHEAD_BYTES = 64 * 1024
# 근거자료 하나의 상한 [가정]
EVIDENCE_MAX_BYTES = 10 * 1024 * 1024
# 확장자 → (형식, 파일 앞부분)
EVIDENCE_TYPES = {
    ".pdf": ("application/pdf", b"%PDF-"),
    ".jpg": ("image/jpeg", b"\xff\xd8\xff"),
    ".jpeg": ("image/jpeg", b"\xff\xd8\xff"),
    ".png": ("image/png", b"\x89PNG\r\n\x1a\n"),
}

ORDER_NOT_FOUND = "작업지시를 찾을 수 없습니다."
JOB_NOT_FOUND = "현장 작업을 찾을 수 없습니다."
UNKNOWN_PROCESS = "이 회사의 공정 목록에 없는 공정입니다."
OUTSOURCED = "외주 공정은 현장 작업으로 기록하지 않습니다. 공정실적관리에서 넣으세요."
LINE_BY_LINE = "이 공정은 줄마다 나누어 열었습니다. 줄을 골라 이어서 하세요."
ALL_LINES = "이 공정은 전체 줄을 한 번에 열었습니다. 전체 줄로 이어서 하세요."
LINE_NOT_FOUND = "이 작업지시의 줄이 아닙니다."
PART_NOT_USED = "부위를 나누어 적지 않는 회사입니다."
ALREADY_CLOSED = "이미 마감한 작업입니다."
CLOSED_NEEDS_REWORK = "이미 마감한 작업입니다. 다시 작업하는 것이면 재작업으로 여세요."
NO_REWORK = "마감한 작업이 있어야 재작업을 열 수 있습니다."
NOT_WORKING = "작업 중이 아닙니다. 먼저 작업을 시작하세요."
NOT_PAUSED = "중지한 작업이 아닙니다."
UNKNOWN_REASON = "중지 사유를 목록에서 고르세요."
UNKNOWN_ITEM = "이 작업의 확인 항목이 아닙니다."
NA_NOT_ALLOWED = "이 항목은 해당 없음으로 넘길 수 없습니다."
NA_REASON = "해당 없음이면 근거를 적어야 합니다."
LOT_NOT_FOUND = "원자재 LOT 번호를 찾을 수 없습니다."
LOT_FAILED = "입고검사에 불합격한 원자재 LOT입니다. 사용할 수 없습니다."
LOT_NOT_PICKED = "이 작업에 고른 자재가 아닙니다."
QUANTITY_NOT_USED = "수량을 적지 않는 회사입니다."
QUANTITY_PARTIAL = "총생산, 양품, 불량, 검사 대기를 모두 넣으세요."
UNKNOWN_CHOICE = "목록에 없는 값입니다."
UNKNOWN_LOCATION = "적재 위치를 목록에서 고르세요."
LOCATION_REQUIRED = "적재 위치를 고르세요."
INSPECTION_ONLY = "검사 공정의 작업에서만 할 수 있습니다."
UNKNOWN_INSPECTION = "이 회사의 출하 검사 종류가 아닙니다."
NOT_BY_ORDER = "건마다 적용 여부를 정하는 검사가 아닙니다."
DECIDE_FIRST = "먼저 이 검사의 적용 여부를 정하세요."
NOT_APPLICABLE = "이 제품에는 적용하지 않기로 한 검사입니다."
HAS_RESULT = "이미 검사 결과가 있어 해당 없음으로 바꿀 수 없습니다."
NO_INSPECTION_YET = "검사 결과를 먼저 저장한 뒤 근거자료를 붙이세요."
FILE_TYPE = "PDF, JPG, PNG 파일만 올릴 수 있습니다."
FILE_NOT_FOUND = "근거자료를 찾을 수 없습니다."
CAD_NOT_FOUND = "도면 파일을 찾을 수 없습니다."
ALREADY_SHIPPED = "이미 출하한 건입니다."
SEVERAL_LOTS = "제품 LOT이 여러 개입니다. 출하관리에서 LOT마다 확정하세요."
START_LEFT = "시작 전에 확인할 것이 남았습니다: "
CLOSE_LEFT = "마감 전에 할 것이 남았습니다: "
SHIP_LEFT = "출하 전에 확인할 것이 남았습니다: "


def require_field_screens(settings: Annotated[Settings, Depends(get_settings)]) -> None:
    """회사 프로필에 현장 화면 설정이 없으면 404(이 기능이 없는 회사)."""
    if profile_for(settings).field_screens is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not Found")


router = APIRouter(prefix="/field", tags=["field"], dependencies=[Depends(require_field_screens)])

Reader = Annotated[CurrentUser, Depends(require_permission("PRC", "read"))]
Writer = Annotated[CurrentUser, Depends(require_permission("PRC", "write"))]
Inspector = Annotated[CurrentUser, Depends(require_action("inspection.write"))]
Shipper = Annotated[CurrentUser, Depends(require_action("shipment.write"))]
Approver = Annotated[CurrentUser, Depends(require_action("drawing.approve"))]
Db = Annotated[Session, Depends(get_db)]
AppSettings = Annotated[Settings, Depends(get_settings)]

Text50 = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=50)]
Text100 = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Text500 = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
Count = Annotated[Decimal, Field(ge=0, max_digits=18, decimal_places=6)]
Measured = Annotated[Decimal, Field(max_digits=18, decimal_places=6)]


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ---- 응답 ---------------------------------------------------------------------------------


class CodeName(BaseModel):
    code: str
    name: str


class ProcessOption(CodeName):
    outsourced: bool


class LocationOut(BaseModel):
    id: int
    code: str
    name: str


class FieldSetup(BaseModel):
    processes: list[ProcessOption]
    default_process: str
    inspection_process: str
    lot_process: str
    pause_reasons: list[CodeName]
    work_types: list[CodeName]
    completed_scopes: list[str]
    uses_quantity: bool
    uses_parts: bool
    size_unit: str
    locations: list[LocationOut]
    can_write: bool
    can_inspect: bool
    can_ship: bool
    can_approve_drawing: bool


class OrderCard(BaseModel):
    """오늘 작업의 한 칸. job_id가 없으면 아직 고르지 않은 작업지시다."""

    job_id: int | None
    order_id: int
    order_no: str
    work_order_no: str | None
    # 현장 견적에서 만든 작업지시만 있다(없으면 이어진 현장을 찾지 않는다)
    site_id: int | None
    product_name: str
    customer_name: str
    due_date: date | None
    planned_quantity: Decimal | None
    process_code: str
    process_name: str
    part: str
    line_name: str | None
    rework_seq: int
    started: bool
    # 시작 전에 남은 확인 항목 이름(고른 작업만)
    remaining: list[str]
    closed_at: datetime | None


class Today(BaseModel):
    work_date: date
    process_code: str
    in_progress: list[OrderCard]
    waiting: list[OrderCard]
    waiting_total: int
    done: list[OrderCard]


class LineOut(BaseModel):
    id: int
    line_no: int
    name: str
    length_mm: Decimal
    quantity: Decimal
    is_produced: bool


class OrderChoices(BaseModel):
    """작업을 고를 때 필요한 것: 부위(BOM) 또는 작업지시 줄."""

    order: OrderCard
    parts: list[str]
    lines: list[LineOut]
    # 고를 것이 없다: 화면은 창을 보이지 않고 바로 연다
    no_choice: bool


class DrawingOut(BaseModel):
    cad_file_id: int | None
    drawing_no: str
    revision: str
    note: str | None
    approved_by: str
    approved_at: datetime


class DrawingFile(BaseModel):
    cad_file_id: int
    file_name: str


class BomPartOut(BaseModel):
    part: str
    item_name: str
    quantity: Decimal | None
    unit: str


class MaterialOut(BaseModel):
    lot_no: str
    material_grade: str
    spec: str
    heat_no: str | None
    mill_cert_no: str | None
    # 입고검사의 최근 결과(pass / fail). 기록이 없으면 null
    incoming_result: str | None


class SpecOut(BaseModel):
    spec_code: str
    height: Decimal
    width: Decimal
    thickness: Decimal
    unit_weight_kg_per_m: Decimal | None


class CheckOut(BaseModel):
    code: str
    label: str
    stage: str
    allow_not_applicable: bool
    result: str | None
    note: str | None
    checked_by: str | None


class PersonOut(BaseModel):
    user_id: int
    name: str
    is_me: bool
    state: str
    pause_reason: str | None
    first_started_at: datetime
    last_ended_at: datetime | None
    elapsed_seconds: int
    pause_seconds: int
    net_seconds: int


class MeasurementOut(BaseModel):
    item_name: str
    value: Decimal
    unit: str | None
    criterion: str | None
    lower_limit: Decimal | None
    upper_limit: Decimal | None


class StandardOut(BaseModel):
    item_name: str
    criterion: str
    method: str | None
    lower_limit: Decimal | None
    upper_limit: Decimal | None
    unit: str | None


class EvidenceOut(BaseModel):
    id: int
    file_name: str


class InspectionResultOut(BaseModel):
    result: str
    inspected_at: datetime
    inspector: str | None
    instrument: str | None
    details: str | None
    measurements: list[MeasurementOut]
    files: list[EvidenceOut]


class InspectionItem(BaseModel):
    code: str
    name: str
    # required = 늘 필요, applicable = 적용하기로 함, undecided = 아직 정하지 않음,
    # not_applicable = 적용하지 않기로 함
    applicability: str
    basis: str | None
    standards: list[StandardOut]
    latest: InspectionResultOut | None


class LotOut(BaseModel):
    shipment_no: str
    product_lot_no: str
    quantity: Decimal | None
    location_name: str | None
    shipped_at: datetime | None


class Remaining(BaseModel):
    code: str
    label: str


class JobDetail(BaseModel):
    id: int
    # 서버의 지금 시각(화면은 이 시각부터 시계를 돌린다)
    server_time: datetime
    card: OrderCard
    # 이 제품이 거치는 공정 코드(순서대로)
    process_codes: list[str]
    line: LineOut | None
    # 전체 줄을 한 번에 하는 작업이면 그 작업지시의 줄(줄을 골라 연 작업이면 빈 목록)
    order_lines: list[LineOut]
    # 작업 목표: 줄이 있으면 줄 수량, 없으면 작업지시의 계획 수량
    target_quantity: Decimal | None
    drawing: DrawingOut | None
    # 도면을 승인할 때의 초깃값과 고를 수 있는 파일(승인 권한이 있을 때만)
    suggested_drawing_no: str | None
    drawing_files: list[DrawingFile]
    bom: list[BomPartOut]
    spec: SpecOut | None
    # 타공 여부. 확정한 부재 목록에서만 온다(확인 전 값은 내지 않는다)
    is_punched: bool | None
    materials: list[MaterialOut]
    needs_material: bool
    checks: list[CheckOut]
    remaining_start: list[Remaining]
    remaining_close: list[Remaining]
    remaining_ship: list[Remaining]
    people: list[PersonOut]
    my_state: str
    total_net_seconds: int
    # 등록된 표준 공수(시간). 없으면 null이고 화면은 효율을 보이지 않는다
    standard_hours: Decimal | None
    product_family: str | None
    size_value: Decimal | None
    size_unit: str | None
    work_type: str | None
    completed_scope: str | None
    total_qty: Decimal | None
    good_qty: Decimal | None
    defect_qty: Decimal | None
    pending_qty: Decimal | None
    quantity_source: str | None
    issue_note: str | None
    first_article: list[MeasurementOut]
    inspections: list[InspectionItem]
    lot: LotOut | None
    process_done: bool


# ---- 요청 ---------------------------------------------------------------------------------


class JobOpen(Body):
    production_order_id: int
    process_code: Text50
    part: Annotated[str, StringConstraints(strip_whitespace=True, max_length=50)] = ""
    work_order_line_id: int | None = None
    rework: bool = False


class JobUpdate(Body):
    """보낸 항목만 바꾼다."""

    product_family: Text100 | None = None
    size_value: Annotated[Decimal, Field(gt=0, max_digits=18, decimal_places=6)] | None = None
    work_type: Text50 | None = None
    completed_scope: Text100 | None = None
    issue_note: Text500 | None = None


class QuantitySave(Body):
    total_qty: Count
    good_qty: Count
    defect_qty: Count
    pending_qty: Count
    # 설비 값을 보고 작업자가 확인하거나 고친 것이면 그 설비와 수집 시각
    equipment_code: Text50 | None = None
    equipment_collected_at: AwareDatetime | None = None


class CheckSave(Body):
    result: Literal["ok", "not_applicable"]
    note: Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)] | None = None


class MaterialPick(Body):
    lot_no: Text50


class PauseBody(Body):
    reason_code: Text50


class MeasurementIn(Body):
    item_name: Text100
    value: Measured
    unit: Annotated[str, StringConstraints(strip_whitespace=True, max_length=20)] | None = None


class CloseBody(Body):
    # 이 공정의 모든 부위(줄)가 끝났는가. 참이면 공정실적의 종료 시각을 넣는다
    process_done: bool
    location_id: int | None = None


class DrawingApprove(Body):
    drawing_no: Text100
    revision: Text50
    cad_file_id: int | None = None
    note: Text500 | None = None


class RequirementSave(Body):
    is_applicable: bool
    basis: Text500


class InspectionSave(Body):
    inspection_type: Text50
    result: Literal["pass", "fail"]
    instrument: Text100 | None = None
    details: Text500 | None = None
    measurements: Annotated[list[MeasurementIn], Field(max_length=30)] = []


# ---- 공통 ---------------------------------------------------------------------------------


def _screens(settings: Settings) -> tuple[CompanyProfile, FieldScreens]:
    profile = profile_for(settings)
    assert profile.field_screens is not None  # require_field_screens가 먼저 본다
    return profile, profile.field_screens


def _conflict(message: str) -> HTTPException:
    return HTTPException(status.HTTP_409_CONFLICT, message)


def _invalid(message: str) -> HTTPException:
    return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, message)


def _now(db: Session) -> datetime:
    return db.scalar(select(func.now()))  # type: ignore[return-value]


def _process_name(profile: CompanyProfile, code: str) -> str:
    return next((p.name for p in profile.standard_processes if p.code == code), code)


def _job(db: Session, job_id: int, *, change: bool = False) -> FieldJob:
    """작업 한 건. 바꿀 때는 잠그고, 이미 마감한 작업은 바꾸지 못한다."""
    query = select(FieldJob).where(FieldJob.id == job_id)
    job = db.scalars(query.with_for_update() if change else query).one_or_none()
    if job is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, JOB_NOT_FOUND)
    if change and job.closed_at is not None:
        raise _conflict(ALREADY_CLOSED)
    return job


def _audit(
    db: Session,
    request: Request,
    current: CurrentUser,
    action: str,
    target: tuple[str, int],
    after: dict[str, Any],
    before: dict[str, Any] | None = None,
) -> None:
    record_audit(
        db,
        AuditContext.from_request(request),
        action=action,
        target_type=target[0],
        target_id=target[1],
        actor_user_id=current.user.id,
        before=before,
        after=after,
    )


def _left_text(left: list[tuple[str, str]]) -> str:
    return ", ".join(label for _code, label in left)


def _card(
    profile: CompanyProfile,
    order: ProductionOrder,
    customer_name: str,
    process_code: str,
    job: FieldJob | None = None,
    line_name: str | None = None,
    started: bool = False,
    remaining: list[tuple[str, str]] | None = None,
) -> OrderCard:
    return OrderCard(
        job_id=job.id if job else None,
        order_id=order.id,
        order_no=order.order_no,
        work_order_no=order.work_order_no,
        site_id=order.site_id,
        product_name=order.product_name,
        customer_name=customer_name,
        due_date=order.due_date,
        planned_quantity=order.planned_quantity,
        process_code=process_code,
        process_name=_process_name(profile, process_code),
        part=job.part if job else "",
        line_name=line_name,
        rework_seq=job.rework_seq if job else 0,
        started=started,
        remaining=[label for _code, label in remaining or []],
        closed_at=job.closed_at if job else None,
    )


def _measurement_out(m: Measurement) -> MeasurementOut:
    return MeasurementOut(
        item_name=m.item_name,
        value=m.value,
        unit=m.unit,
        criterion=m.criterion,
        lower_limit=m.lower_limit,
        upper_limit=m.upper_limit,
    )


def _inspection_items(
    db: Session, profile: CompanyProfile, order: ProductionOrder
) -> list[InspectionItem]:
    kinds = work.order_inspection_types(profile)
    codes = [k.code for k in kinds]
    decided = inspection_decisions(db, order.id)
    basis = dict(
        db.execute(
            select(InspectionRequirement.inspection_type, InspectionRequirement.basis).where(
                InspectionRequirement.production_order_id == order.id
            )
        ).all()
    )
    standards = work.standards_for(db, order, codes)
    latest = work.latest_inspections(db, order.id)
    items = []
    for kind in kinds:
        found = latest.get(kind.code)
        result = None
        if found is not None:
            result = InspectionResultOut(
                result=found.result,
                inspected_at=found.inspected_at,
                inspector=found.inspector,
                instrument=found.instrument,
                details=found.details,
                measurements=[
                    _measurement_out(m)
                    for m in db.scalars(
                        select(Measurement)
                        .where(Measurement.inspection_id == found.id)
                        .order_by(Measurement.id)
                    )
                ],
                files=[
                    EvidenceOut(id=file_id, file_name=name)
                    for file_id, name in db.execute(
                        select(InspectionFile.id, InspectionFile.file_name)
                        .where(InspectionFile.inspection_id == found.id)
                        .order_by(InspectionFile.id)
                    )
                ],
            )
        items.append(
            InspectionItem(
                code=kind.code,
                name=kind.name,
                applicability=work.applicability(kind, decided),
                basis=basis.get(kind.code),
                standards=[
                    StandardOut(
                        item_name=s.item_name,
                        criterion=s.criterion,
                        method=s.method,
                        lower_limit=s.lower_limit,
                        upper_limit=s.upper_limit,
                        unit=s.unit,
                    )
                    for s in standards.get(kind.code, [])
                ],
                latest=result,
            )
        )
    return items


def _punched(db: Session, order: ProductionOrder, line: WorkOrderLine | None) -> bool | None:
    """타공 여부: 담당자가 확정한 부재 목록에서 이름·길이가 같은 줄의 값(하나로 정해질 때만)."""
    if order.site_id is None or line is None:
        return None
    list_id = db.scalar(
        select(MemberList.id)
        .where(MemberList.site_id == order.site_id, MemberList.status == "confirmed")
        .order_by(MemberList.id.desc())
        .limit(1)
    )
    values = set(
        db.scalars(
            select(MemberListLine.is_punched).where(
                MemberListLine.list_id == list_id,
                MemberListLine.name == line.name,
                MemberListLine.length_mm == line.length_mm,
            )
        )
    )
    return values.pop() if len(values) == 1 else None


def _materials(db: Session, job_id: int) -> list[MaterialOut]:
    lots = db.scalars(
        select(MaterialLot)
        .join(MaterialUsage, MaterialUsage.material_lot_id == MaterialLot.id)
        .join(FieldJobMaterial, FieldJobMaterial.material_usage_id == MaterialUsage.id)
        .where(FieldJobMaterial.job_id == job_id)
        .order_by(FieldJobMaterial.id)
    ).all()
    return [_material_out(db, lot) for lot in lots]


def _material_out(db: Session, lot: MaterialLot) -> MaterialOut:
    result = db.scalar(
        select(Inspection.result)
        .where(Inspection.material_lot_id == lot.id)
        .order_by(Inspection.inspected_at.desc(), Inspection.id.desc())
        .limit(1)
    )
    return MaterialOut(
        lot_no=lot.lot_no,
        material_grade=lot.material_grade,
        spec=lot.spec,
        heat_no=lot.heat_no,
        mill_cert_no=lot.mill_cert_no,
        incoming_result=result,
    )


def _line_out(line: WorkOrderLine) -> LineOut:
    return LineOut(
        id=line.id,
        line_no=line.line_no,
        name=line.name,
        length_mm=line.length_mm,
        quantity=line.quantity,
        is_produced=line.is_produced,
    )


def _order_lines(db: Session, order_id: int) -> list[WorkOrderLine]:
    return list(
        db.scalars(
            select(WorkOrderLine)
            .where(WorkOrderLine.production_order_id == order_id)
            .order_by(WorkOrderLine.line_no)
        )
    )


def _lot(db: Session, job: FieldJob, inspection_job: bool) -> LotOut | None:
    """이 작업의 제품 LOT: 마감에서 만든 것, 검사 작업이면 그 건의 가장 최근 것."""
    condition = Shipment.id == job.shipment_id
    if job.shipment_id is None:
        if not inspection_job:
            return None
        condition = Shipment.production_order_id == job.production_order_id
    row = db.execute(
        select(Shipment, Location.location_name)
        .outerjoin(Location, Location.id == Shipment.location_id)
        .where(condition)
        .order_by(Shipment.id.desc())
        .limit(1)
    ).one_or_none()
    if row is None:
        return None
    shipment: Shipment = row.Shipment
    return LotOut(
        shipment_no=shipment.shipment_no,
        product_lot_no=shipment.product_lot_no,
        quantity=shipment.quantity,
        location_name=row.location_name,
        shipped_at=shipment.shipped_at,
    )


def _detail(db: Session, settings: Settings, job: FieldJob, current: CurrentUser) -> JobDetail:
    profile, screens = _screens(settings)
    order = db.get(ProductionOrder, job.production_order_id)
    assert order is not None
    now = _now(db)
    customer = db.scalar(select(Customer.customer_name).where(Customer.id == order.customer_id))
    line = (
        db.get(WorkOrderLine, job.work_order_line_id)
        if job.work_order_line_id is not None
        else None
    )
    people = work.people_times(db, job.id, now)
    mine = next((p for p in people if p.user_id == current.user.id), None)
    inspection_job = job.process_code == screens.inspection_process
    start_left = work.remaining(db, screens, job, "start")
    ship_left: list[tuple[str, str]] = []
    if inspection_job:
        ship_left = [
            (f"decide:{t.code}", f"{t.name} 적용 여부")
            for t in work.undecided_inspections(db, profile, order.id)
        ]
        ship_left += [
            (f"inspection:{t.code}", f"{t.name} 합격")
            for t in inspection_gaps(db, order.id, shipment_checks(profile))
        ]
        ship_left += work.remaining(db, screens, job, "ship")
    can_approve = has_action(current.user.role, "drawing.approve")
    drawing = work.current_drawing(db, order.id)
    drawing_out = None
    if drawing is not None:
        approver = db.scalar(select(User.display_name).where(User.id == drawing.approved_by))
        drawing_out = DrawingOut(
            cad_file_id=drawing.cad_file_id,
            drawing_no=drawing.drawing_no,
            revision=drawing.revision,
            note=drawing.note,
            approved_by=approver or "",
            approved_at=drawing.approved_at,
        )
    spec = db.get(MemberSpec, order.spec_id) if order.spec_id is not None else None
    checks = {
        row.FieldJobCheck.item_code: row
        for row in db.execute(
            select(FieldJobCheck, User.display_name)
            .join(User, User.id == FieldJobCheck.checked_by)
            .where(FieldJobCheck.job_id == job.id)
        )
    }
    check_rows = []
    for item in work.check_items(screens, job.process_code):
        row = checks.get(item.code)
        check_rows.append(
            CheckOut(
                code=item.code,
                label=item.label,
                stage=item.stage,
                allow_not_applicable=item.allow_not_applicable,
                result=row.FieldJobCheck.result if row else None,
                note=row.FieldJobCheck.note if row else None,
                checked_by=row.display_name if row else None,
            )
        )
    process_row = _process_row(db, order.id, job.process_code)
    return JobDetail(
        id=job.id,
        server_time=now,
        card=_card(
            profile,
            order,
            customer or "",
            job.process_code,
            job,
            line.name if line else None,
            bool(people),
            start_left,
        ),
        process_codes=[p.code for p in processes_for_order(db, profile, order)],
        line=_line_out(line) if line else None,
        order_lines=[] if line else [_line_out(row) for row in _order_lines(db, order.id)],
        target_quantity=line.quantity if line else order.planned_quantity,
        drawing=drawing_out,
        suggested_drawing_no=order.drawing_no,
        drawing_files=_drawing_files(db, order) if can_approve else [],
        bom=[
            BomPartOut(part=b.part, item_name=b.item_name, quantity=b.quantity, unit=b.unit)
            for b in (work.bom_parts(db, order) if screens.uses_parts else [])
        ],
        spec=(
            SpecOut(
                spec_code=spec.spec_code,
                height=spec.height,
                width=spec.width,
                thickness=spec.thickness,
                unit_weight_kg_per_m=spec.unit_weight_kg_per_m,
            )
            if spec
            else None
        ),
        is_punched=_punched(db, order, line),
        materials=_materials(db, job.id),
        needs_material=job.process_code in screens.material_processes,
        checks=check_rows,
        remaining_start=[Remaining(code=c, label=label) for c, label in start_left],
        remaining_close=[
            Remaining(code=c, label=label) for c, label in work.remaining(db, screens, job, "close")
        ],
        remaining_ship=[Remaining(code=c, label=label) for c, label in ship_left],
        people=[
            PersonOut(
                user_id=p.user_id,
                name=p.name,
                is_me=p.user_id == current.user.id,
                state=p.state,
                pause_reason=dict(screens.pause_reasons).get(p.pause_reason or ""),
                first_started_at=p.first_started_at,
                last_ended_at=p.last_ended_at,
                elapsed_seconds=p.elapsed_seconds,
                pause_seconds=p.pause_seconds,
                net_seconds=p.net_seconds,
            )
            for p in people
        ],
        my_state=mine.state if mine else "none",
        total_net_seconds=sum(p.net_seconds for p in people),
        standard_hours=work.standard_hours(db, settings, job.process_code),
        product_family=job.product_family,
        size_value=job.size_value,
        size_unit=job.size_unit,
        work_type=job.work_type,
        completed_scope=job.completed_scope,
        total_qty=job.total_qty,
        good_qty=job.good_qty,
        defect_qty=job.defect_qty,
        pending_qty=job.pending_qty,
        quantity_source=job.quantity_source,
        issue_note=job.issue_note,
        first_article=[
            _measurement_out(m)
            for m in db.scalars(
                select(Measurement)
                .where(Measurement.field_job_id == job.id)
                .order_by(Measurement.id)
            )
        ],
        inspections=_inspection_items(db, profile, order) if inspection_job else [],
        lot=_lot(db, job, inspection_job),
        process_done=process_row is not None and process_row.ended_at is not None,
    )


def _drawing_files(db: Session, order: ProductionOrder) -> list[DrawingFile]:
    """도면을 승인할 때 고를 수 있는 파일: 번호로 이어진 도면과 현장에 붙은 도면."""
    ids: list[int] = []
    linked = linked_documents(db, order).drawing_file_id
    if linked is not None:
        ids.append(linked)
    if order.site_id is not None:
        ids += db.scalars(
            select(SiteDrawing.cad_file_id)
            .where(SiteDrawing.site_id == order.site_id)
            .order_by(SiteDrawing.kind.desc(), SiteDrawing.id.desc())
            .limit(LOOKUP_LIMIT)
        ).all()
    names = dict(db.execute(select(CadFile.id, CadFile.file_name).where(CadFile.id.in_(ids))).all())
    return [
        DrawingFile(cad_file_id=file_id, file_name=names[file_id])
        for file_id in dict.fromkeys(ids)
        if file_id in names
    ]


# ---- 조회 ---------------------------------------------------------------------------------


@router.get("/setup")
def get_setup(current: Reader, db: Db, settings: AppSettings) -> FieldSetup:
    profile, screens = _screens(settings)
    role = current.user.role
    locations = db.execute(
        select(Location.id, Location.location_code, Location.location_name).order_by(
            Location.location_code
        )
    ).all()
    return FieldSetup(
        processes=[
            ProcessOption(code=p.code, name=p.name, outsourced=p.outsourced)
            for p in profile.standard_processes
        ],
        default_process=screens.default_process,
        inspection_process=screens.inspection_process,
        lot_process=screens.lot_process,
        pause_reasons=[CodeName(code=c, name=n) for c, n in screens.pause_reasons],
        work_types=[CodeName(code=c, name=n) for c, n in screens.work_types],
        completed_scopes=list(screens.completed_scopes),
        uses_quantity=screens.uses_quantity,
        uses_parts=screens.uses_parts,
        size_unit=screens.size_unit,
        locations=[LocationOut(id=r.id, code=r[1], name=r[2]) for r in locations],
        can_write=has_permission(role, "PRC", "write"),
        can_inspect=has_action(role, "inspection.write"),
        can_ship=has_action(role, "shipment.write"),
        can_approve_drawing=has_action(role, "drawing.approve"),
    )


@router.get("/today")
def get_today(
    _: Reader,
    db: Db,
    settings: AppSettings,
    process_code: Annotated[str, Query(min_length=1, max_length=50)],
) -> Today:
    """이 공정의 진행 중·대기·오늘 완료.

    대기 = 고르고 아직 시작하지 않은 작업 + 작업지시를 확정했고 이 공정의 실적이 없는 건
    (이미 출하했거나 마지막 공정이 끝난 건은 뺀다). 납기가 이른 순서다.
    """
    profile, screens = _screens(settings)
    if process_code not in {p.code for p in profile.standard_processes}:
        raise _invalid(UNKNOWN_PROCESS)
    today: date = db.scalar(select(local_date(func.now())))  # type: ignore[assignment]
    started = exists().where(FieldWorkSegment.job_id == FieldJob.id)
    rows = db.execute(
        select(
            FieldJob,
            ProductionOrder,
            Customer.customer_name,
            WorkOrderLine.name.label("line_name"),
            started.label("started"),
        )
        .join(ProductionOrder, ProductionOrder.id == FieldJob.production_order_id)
        .join(Customer, Customer.id == ProductionOrder.customer_id)
        .outerjoin(WorkOrderLine, WorkOrderLine.id == FieldJob.work_order_line_id)
        .where(
            FieldJob.process_code == process_code,
            FieldJob.closed_at.is_(None) | (local_date(FieldJob.closed_at) == today),
        )
        .order_by(FieldJob.updated_at.desc(), FieldJob.id.desc())
    ).all()
    in_progress: list[OrderCard] = []
    opened: list[OrderCard] = []
    done: list[OrderCard] = []
    for row in rows:
        job: FieldJob = row.FieldJob
        closed = job.closed_at is not None
        card = _card(
            profile,
            row.ProductionOrder,
            row.customer_name,
            process_code,
            job,
            row.line_name,
            row.started,
            [] if closed else work.remaining(db, screens, job, "start"),
        )
        # 검사 공정은 시간 기록이 없으므로 고르면 진행 중이다
        running = row.started or process_code == screens.inspection_process
        (done if closed else in_progress if running else opened).append(card)

    shipped = select(completed_shipments().c.production_order_id)
    conditions = [
        ProductionOrder.work_order_confirmed_at.is_not(None),
        passes_through(profile, process_code),
        ProductionOrder.id.not_in(shipped),
        ProductionOrder.id.not_in(
            select(FieldJob.production_order_id).where(FieldJob.process_code == process_code)
        ),
        ~exists().where(
            ProcessResult.production_order_id == ProductionOrder.id,
            ProcessResult.process_code == process_code,
        ),
        ~exists().where(
            ProcessResult.production_order_id == ProductionOrder.id,
            ProcessResult.process_code == final_process_code(profile),
            ProcessResult.ended_at.is_not(None),
        ),
    ]
    total = db.scalar(select(func.count()).select_from(ProductionOrder).where(*conditions)) or 0
    waiting = db.execute(
        select(ProductionOrder, Customer.customer_name)
        .join(Customer, Customer.id == ProductionOrder.customer_id)
        .where(*conditions)
        .order_by(ProductionOrder.due_date.asc().nulls_last(), ProductionOrder.id)
        .limit(LIST_LIMIT)
    ).all()
    return Today(
        work_date=today,
        process_code=process_code,
        in_progress=in_progress,
        waiting=opened + [_card(profile, order, name, process_code) for order, name in waiting],
        waiting_total=len(opened) + total,
        done=done,
    )


@router.get("/lookup")
def lookup(
    _: Reader,
    db: Db,
    settings: AppSettings,
    no: Annotated[str, Query(min_length=1, max_length=50)],
    process_code: Annotated[str, Query(min_length=1, max_length=50)],
) -> list[OrderCard]:
    """번호로 작업지시를 찾는다(작업지시·수주·제품 LOT·원자재 LOT 번호).

    똑같은 번호가 있으면 그것만, 없으면 번호나 제품 이름의 일부가 같은 것을 준다.
    이 공정에서 이미 열어 둔 작업이 있으면 그 작업(job_id)을 준다. 부위나 줄로 나누어 연 것이면
    나머지를 고를 수 있게 작업지시도 함께 준다.
    """
    profile, screens = _screens(settings)
    text = no.strip()
    if not text:
        return []
    exact, partial = work.number_conditions(text)
    lowered = text.lower()
    by_lot = ProductionOrder.id.in_(
        select(Shipment.production_order_id).where(func.lower(Shipment.product_lot_no) == lowered)
    ) | ProductionOrder.id.in_(
        select(MaterialUsage.production_order_id)
        .join(MaterialLot, MaterialLot.id == MaterialUsage.material_lot_id)
        .where(func.lower(MaterialLot.lot_no) == lowered)
    )
    base = (
        select(ProductionOrder, Customer.customer_name)
        .join(Customer, Customer.id == ProductionOrder.customer_id)
        .order_by(ProductionOrder.id.desc())
        .limit(LOOKUP_LIMIT)
    )
    rows = db.execute(base.where(exact | by_lot)).all()  # type: ignore[operator]
    if not rows:
        rows = db.execute(base.where(partial)).all()  # type: ignore[arg-type]
    opened: dict[int, list[Any]] = {}
    for row in db.execute(
        select(
            FieldJob,
            WorkOrderLine.name.label("line_name"),
            exists().where(FieldWorkSegment.job_id == FieldJob.id).label("started"),
        )
        .outerjoin(WorkOrderLine, WorkOrderLine.id == FieldJob.work_order_line_id)
        .where(
            FieldJob.production_order_id.in_([order.id for order, _name in rows]),
            FieldJob.process_code == process_code,
            FieldJob.closed_at.is_(None),
        )
        .order_by(FieldJob.updated_at.desc(), FieldJob.id.desc())
    ):
        opened.setdefault(row.FieldJob.production_order_id, []).append(row)
    cards: list[OrderCard] = []
    for order, name in rows:
        jobs = opened.get(order.id, [])
        cards += [
            _card(
                profile,
                order,
                name,
                process_code,
                row.FieldJob,
                row.line_name,
                row.started,
                work.remaining(db, screens, row.FieldJob, "start"),
            )
            for row in jobs
        ]
        whole = any(not r.FieldJob.part and r.FieldJob.work_order_line_id is None for r in jobs)
        if not whole:
            cards.append(_card(profile, order, name, process_code))
    return cards


def _no_choice(
    db: Session, screens: FieldScreens, order_id: int, process_code: str, parts: int, lines: int
) -> bool:
    """고를 것이 없어 창을 보이지 않고 바로 열어도 되는 작업인가.

    부위가 없고, 줄이 하나 이하이거나 이 작업지시를 다른 공정에서 이미 전체 줄로 했을 때다.
    이 공정에서 연 적이 있으면(마감했으면 재작업인지 물어야 한다) 바로 열지 않는다.
    """
    if parts:
        return False
    jobs = db.execute(
        select(FieldJob.process_code, FieldJob.work_order_line_id).where(
            FieldJob.production_order_id == order_id
        )
    ).all()
    if any(job.process_code == process_code for job in jobs):
        return False
    made = [job for job in jobs if job.process_code != screens.inspection_process]
    return (
        lines <= 1
        or process_code == screens.inspection_process
        or (bool(made) and all(job.work_order_line_id is None for job in made))
    )


def _order(db: Session, order_id: int) -> ProductionOrder:
    order = db.get(ProductionOrder, order_id)
    if order is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, ORDER_NOT_FOUND)
    return order


@router.get("/orders/{order_id}")
def get_order_choices(
    order_id: int,
    _: Reader,
    db: Db,
    settings: AppSettings,
    process_code: Annotated[str, Query(min_length=1, max_length=50)],
) -> OrderChoices:
    """작업을 고르는 창에 보일 것. 부위는 BOM의 부위이고, 줄은 작업지시의 줄이다."""
    profile, screens = _screens(settings)
    order = _order(db, order_id)
    customer = db.scalar(select(Customer.customer_name).where(Customer.id == order.customer_id))
    use_parts = screens.uses_parts and process_code != screens.inspection_process
    lines = _order_lines(db, order.id)
    parts = (
        list(dict.fromkeys(b.part for b in work.bom_parts(db, order) if b.part))
        if use_parts
        else []
    )
    return OrderChoices(
        order=_card(profile, order, customer or "", process_code),
        parts=parts,
        lines=[_line_out(line) for line in lines],
        no_choice=_no_choice(db, screens, order.id, process_code, len(parts), len(lines)),
    )


@router.get("/jobs/{job_id}")
def get_job(job_id: int, current: Reader, db: Db, settings: AppSettings) -> JobDetail:
    return _detail(db, settings, _job(db, job_id), current)


# ---- 고르기와 확인 ------------------------------------------------------------------------


@router.post("/jobs")
def open_job(
    body: JobOpen, request: Request, current: Writer, db: Db, settings: AppSettings
) -> JobDetail:
    """작업을 고른다. 같은 작업이 열려 있으면 그것을 돌려준다(두 사람이 함께 일할 수 있다)."""
    profile, screens = _screens(settings)
    process = next((p for p in profile.standard_processes if p.code == body.process_code), None)
    if process is None:
        raise _invalid(UNKNOWN_PROCESS)
    if process.outsourced:
        raise _conflict(OUTSOURCED)
    order = db.scalars(
        select(ProductionOrder)
        .where(ProductionOrder.id == body.production_order_id)
        .with_for_update()
    ).one_or_none()
    if order is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, ORDER_NOT_FOUND)
    if process not in processes_for_order(db, profile, order):
        raise _conflict(NOT_IN_ROUTE)
    if body.part and not screens.uses_parts:
        raise _invalid(PART_NOT_USED)
    lines = set(
        db.scalars(select(WorkOrderLine.id).where(WorkOrderLine.production_order_id == order.id))
    )
    if body.work_order_line_id is not None and body.work_order_line_id not in lines:
        raise _invalid(LINE_NOT_FOUND)
    if lines:
        # 줄을 비우면 작업지시의 줄 전체를 한 번에 하는 작업이다. 한 공정에서 두 방식을 섞으면
        # 수량이 두 번 세어지므로 먼저 연 방식을 따른다
        other = db.scalar(
            select(FieldJob.id)
            .where(
                FieldJob.production_order_id == order.id,
                FieldJob.process_code == body.process_code,
                (
                    FieldJob.work_order_line_id.is_not(None)
                    if body.work_order_line_id is None
                    else FieldJob.work_order_line_id.is_(None)
                ),
            )
            .limit(1)
        )
        if other is not None:
            raise _conflict(LINE_BY_LINE if body.work_order_line_id is None else ALL_LINES)
    same = [
        FieldJob.production_order_id == order.id,
        FieldJob.process_code == body.process_code,
        FieldJob.part == body.part,
        (
            FieldJob.work_order_line_id.is_(None)
            if body.work_order_line_id is None
            else FieldJob.work_order_line_id == body.work_order_line_id
        ),
    ]
    latest = db.scalars(
        select(FieldJob).where(*same).order_by(FieldJob.rework_seq.desc()).limit(1)
    ).one_or_none()
    if latest is not None and latest.closed_at is None:
        return _detail(db, settings, latest, current)
    if latest is not None and not body.rework:
        raise _conflict(CLOSED_NEEDS_REWORK)
    if latest is None and body.rework:
        raise _conflict(NO_REWORK)
    size = work.checked_size(db, order, screens)
    job = FieldJob(
        production_order_id=order.id,
        process_code=body.process_code,
        part=body.part,
        work_order_line_id=body.work_order_line_id,
        rework_seq=0 if latest is None else latest.rework_seq + 1,
        product_family=work.product_family(db, order),
        size_value=size,
        size_unit=screens.size_unit or None,
        created_by=current.user.id,
    )
    db.add(job)
    db.flush()
    _audit(
        db,
        request,
        current,
        "field_job.opened",
        ("field_job", job.id),
        {
            "production_order_id": order.id,
            "process_code": job.process_code,
            "part": job.part,
            "work_order_line_id": job.work_order_line_id,
            "rework_seq": job.rework_seq,
        },
    )
    db.commit()
    return _detail(db, settings, job, current)


@router.patch("/jobs/{job_id}")
def update_job(
    job_id: int,
    body: JobUpdate,
    request: Request,
    current: Writer,
    db: Db,
    settings: AppSettings,
) -> JobDetail:
    _profile, screens = _screens(settings)
    job = _job(db, job_id, change=True)
    changes = body.model_dump(exclude_unset=True)
    if changes.get("work_type") and changes["work_type"] not in dict(screens.work_types):
        raise _invalid(UNKNOWN_CHOICE)
    scope = changes.get("completed_scope")
    if scope and scope not in screens.completed_scopes:
        raise _invalid(UNKNOWN_CHOICE)
    before = {name: _plain(getattr(job, name)) for name in changes}
    for name, value in changes.items():
        setattr(job, name, value)
    after = {name: _plain(getattr(job, name)) for name in changes}
    if before != after:
        job.updated_at = func.now()
        _audit(db, request, current, "field_job.updated", ("field_job", job.id), after, before)
        db.commit()
    return _detail(db, settings, job, current)


def _plain(value: Any) -> Any:
    """감사 로그에 넣을 값(숫자·시각은 글자로)."""
    if isinstance(value, Decimal):
        return str(value)
    return value.isoformat() if isinstance(value, datetime) else value


@router.put("/jobs/{job_id}/checks/{item_code}")
def save_check(
    job_id: int,
    item_code: str,
    body: CheckSave,
    request: Request,
    current: Writer,
    db: Db,
    settings: AppSettings,
) -> JobDetail:
    _profile, screens = _screens(settings)
    job = _job(db, job_id, change=True)
    item = next(
        (c for c in work.check_items(screens, job.process_code) if c.code == item_code), None
    )
    if item is None:
        raise _invalid(UNKNOWN_ITEM)
    if body.result == "not_applicable":
        if not item.allow_not_applicable:
            raise _invalid(NA_NOT_ALLOWED)
        if not body.note:
            raise _invalid(NA_REASON)
    row = db.scalars(
        select(FieldJobCheck).where(
            FieldJobCheck.job_id == job.id, FieldJobCheck.item_code == item_code
        )
    ).one_or_none()
    before = None if row is None else {"result": row.result, "note": row.note}
    after = {"result": body.result, "note": body.note or None}
    if before == after:
        return _detail(db, settings, job, current)
    if row is None:
        row = FieldJobCheck(job_id=job.id, item_code=item_code)
        db.add(row)
    row.result = body.result
    row.note = body.note or None
    row.checked_by = current.user.id
    row.checked_at = func.now()
    db.flush()
    _audit(
        db,
        request,
        current,
        "field_check.saved",
        ("field_job", job.id),
        {"item_code": item_code, **after},
        before,
    )
    db.commit()
    return _detail(db, settings, job, current)


@router.get("/lots")
def search_lots(
    _: Reader, db: Db, q: Annotated[str, Query(max_length=50)] = ""
) -> list[MaterialOut]:
    """자재 고르기: 번호·재질·규격·Heat No.로 찾는다(최근 입고 먼저)."""
    query = select(MaterialLot).order_by(MaterialLot.received_on.desc(), MaterialLot.id.desc())
    if q.strip():
        like = f"%{q.strip()}%"
        query = query.where(
            MaterialLot.lot_no.ilike(like)
            | MaterialLot.material_grade.ilike(like)
            | MaterialLot.spec.ilike(like)
            | MaterialLot.heat_no.ilike(like)
        )
    return [_material_out(db, lot) for lot in db.scalars(query.limit(LOOKUP_LIMIT))]


@router.post("/jobs/{job_id}/materials")
def pick_material(
    job_id: int,
    body: MaterialPick,
    request: Request,
    current: Writer,
    db: Db,
    settings: AppSettings,
) -> JobDetail:
    """이 작업에 넣은 원자재 LOT. 투입 기록(이력조회·LOT 추적이 보는 표)에 함께 남는다."""
    job = _job(db, job_id, change=True)
    lot = db.scalars(
        select(MaterialLot).where(func.lower(MaterialLot.lot_no) == body.lot_no.lower())
    ).one_or_none()
    if lot is None:
        raise _invalid(LOT_NOT_FOUND)
    if _material_out(db, lot).incoming_result == "fail":
        raise _conflict(LOT_FAILED)
    usage = db.scalars(
        select(MaterialUsage).where(
            MaterialUsage.material_lot_id == lot.id,
            MaterialUsage.production_order_id == job.production_order_id,
        )
    ).one_or_none()
    created = usage is None
    if usage is None:
        usage = MaterialUsage(
            material_lot_id=lot.id,
            production_order_id=job.production_order_id,
            used_on=db.scalar(select(local_date(func.now()))),
        )
        db.add(usage)
        db.flush()
    linked = db.scalar(
        select(FieldJobMaterial.id).where(
            FieldJobMaterial.job_id == job.id, FieldJobMaterial.material_usage_id == usage.id
        )
    )
    if linked is None:
        db.add(
            FieldJobMaterial(
                job_id=job.id,
                material_usage_id=usage.id,
                created_usage=created,
                created_by=current.user.id,
            )
        )
        _audit(
            db,
            request,
            current,
            "field_material.added",
            ("field_job", job.id),
            {"lot_no": lot.lot_no},
        )
        db.commit()
    return _detail(db, settings, job, current)


@router.delete("/jobs/{job_id}/materials/{lot_no}")
def drop_material(
    job_id: int, lot_no: str, request: Request, current: Writer, db: Db, settings: AppSettings
) -> JobDetail:
    """잘못 고른 자재를 뺀다. 이 화면이 만든 투입 기록이고 다른 작업이 쓰지 않으면 함께 지운다."""
    job = _job(db, job_id, change=True)
    row = db.execute(
        select(FieldJobMaterial, MaterialUsage)
        .join(MaterialUsage, MaterialUsage.id == FieldJobMaterial.material_usage_id)
        .join(MaterialLot, MaterialLot.id == MaterialUsage.material_lot_id)
        .where(FieldJobMaterial.job_id == job.id, MaterialLot.lot_no == lot_no)
    ).one_or_none()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, LOT_NOT_PICKED)
    link, usage = row
    created = link.created_usage
    db.delete(link)
    db.flush()
    others = db.scalars(
        select(FieldJobMaterial).where(FieldJobMaterial.material_usage_id == usage.id)
    ).all()
    if created and not others:
        db.delete(usage)
    elif created:
        # 투입 기록을 만든 표시를 남은 작업으로 넘긴다
        others[0].created_usage = True
    _audit(
        db, request, current, "field_material.removed", ("field_job", job.id), {"lot_no": lot_no}
    )
    db.commit()
    return _detail(db, settings, job, current)


@router.post("/orders/{order_id}/drawing")
def approve_drawing(
    order_id: int,
    body: DrawingApprove,
    request: Request,
    current: Approver,
    db: Db,
) -> DrawingOut:
    """이 작업지시가 따를 도면과 개정을 승인한다. 고치지 않고 새 줄을 더한다(이력이 남는다)."""
    order = _order(db, order_id)
    if body.cad_file_id is not None and db.get(CadFile, body.cad_file_id) is None:
        raise _invalid(CAD_NOT_FOUND)
    row = OrderDrawing(
        production_order_id=order.id,
        cad_file_id=body.cad_file_id,
        drawing_no=body.drawing_no,
        revision=body.revision,
        note=body.note,
        approved_by=current.user.id,
    )
    db.add(row)
    db.flush()
    db.refresh(row)
    _audit(
        db,
        request,
        current,
        "order_drawing.approved",
        ("production_order", order.id),
        {
            "drawing_no": row.drawing_no,
            "revision": row.revision,
            "cad_file_id": row.cad_file_id,
        },
    )
    db.commit()
    return DrawingOut(
        cad_file_id=row.cad_file_id,
        drawing_no=row.drawing_no,
        revision=row.revision,
        note=row.note,
        approved_by=current.user.display_name,
        approved_at=row.approved_at,
    )


# ---- 시간 기록 ----------------------------------------------------------------------------


def _open_segment(db: Session, job_id: int, user_id: int) -> FieldWorkSegment | None:
    return db.scalars(
        select(FieldWorkSegment).where(
            FieldWorkSegment.job_id == job_id,
            FieldWorkSegment.user_id == user_id,
            FieldWorkSegment.ended_at.is_(None),
        )
    ).one_or_none()


def _process_row(db: Session, order_id: int, process_code: str) -> ProcessResult | None:
    return db.scalars(
        select(ProcessResult).where(
            ProcessResult.production_order_id == order_id,
            ProcessResult.process_code == process_code,
        )
    ).one_or_none()


def _touch_process(
    db: Session,
    request: Request,
    current: CurrentUser,
    job: FieldJob,
    *,
    start: datetime | None = None,
    end: datetime | None = None,
) -> None:
    """공정실적(사무실 화면이 보는 표)의 시작·종료를 채운다. 이미 있는 시각은 바꾸지 않는다."""
    row = _process_row(db, job.production_order_id, job.process_code)
    before = None
    if row is None:
        row = ProcessResult(
            production_order_id=job.production_order_id, process_code=job.process_code
        )
        db.add(row)
    else:
        before = {"started_at": _plain(row.started_at), "ended_at": _plain(row.ended_at)}
    row.started_at = row.started_at or start or end
    row.ended_at = row.ended_at or end
    after = {"started_at": _plain(row.started_at), "ended_at": _plain(row.ended_at)}
    if before == after:
        return
    row.updated_by = current.user.id
    row.updated_at = func.now()
    db.flush()
    _audit(
        db,
        request,
        current,
        "process_result.saved",
        ("process_result", row.id),
        {
            "production_order_id": job.production_order_id,
            "process_code": job.process_code,
            **after,
        },
        before,
    )


def _begin_work(db: Session, job: FieldJob, user_id: int, now: datetime, profile: Any) -> None:
    """작업 토막을 연다. 다른 작업을 하고 있으면 막는다(같은 시간이 두 작업에 겹치지 않게)."""
    # 같은 사람이 두 기기에서 함께 눌러도 한 번에 하나씩 본다
    db.execute(select(User.id).where(User.id == user_id).with_for_update())
    busy = db.execute(
        select(FieldJob.process_code, ProductionOrder.product_name, ProductionOrder.work_order_no)
        .join(FieldWorkSegment, FieldWorkSegment.job_id == FieldJob.id)
        .join(ProductionOrder, ProductionOrder.id == FieldJob.production_order_id)
        .where(
            FieldWorkSegment.user_id == user_id,
            FieldWorkSegment.kind == "work",
            FieldWorkSegment.ended_at.is_(None),
            FieldJob.id != job.id,
        )
    ).first()
    if busy is not None:
        where = f"{busy.product_name} · {_process_name(profile, busy.process_code)}"
        number = f"({busy.work_order_no})" if busy.work_order_no else ""
        raise _conflict(
            f"지금 다른 작업을 하고 있습니다: {where}{number}. 그 작업을 중지하거나 종료하세요."
        )
    db.add(FieldWorkSegment(job_id=job.id, user_id=user_id, kind="work", started_at=now))
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise _conflict("이미 작업 중으로 기록되어 있습니다. 화면을 새로 고치세요.") from None


@router.post("/jobs/{job_id}/start")
def start_work(
    job_id: int, request: Request, current: Writer, db: Db, settings: AppSettings
) -> JobDetail:
    """내 작업을 시작한다. 확인 항목이 남았으면 막는다. 두 번 눌러도 한 번만 기록된다."""
    profile, screens = _screens(settings)
    job = _job(db, job_id, change=True)
    if job.process_code == screens.inspection_process:
        raise _conflict("검사 공정은 시간을 기록하지 않습니다.")
    current_segment = _open_segment(db, job.id, current.user.id)
    if current_segment is not None and current_segment.kind == "work":
        return _detail(db, settings, job, current)
    left = work.remaining(db, screens, job, "start")
    if left:
        raise _conflict(START_LEFT + _left_text(left))
    now = _now(db)
    if current_segment is not None:
        current_segment.ended_at = now
        db.flush()
    _begin_work(db, job, current.user.id, now, profile)
    drawing = work.current_drawing(db, job.production_order_id)
    if job.order_drawing_id is None and drawing is not None:
        job.order_drawing_id = drawing.id
    job.updated_at = now
    _touch_process(db, request, current, job, start=now)
    _audit(db, request, current, "field_work.started", ("field_job", job.id), {})
    db.commit()
    return _detail(db, settings, job, current)


@router.post("/jobs/{job_id}/pause")
def pause_work(
    job_id: int,
    body: PauseBody,
    request: Request,
    current: Writer,
    db: Db,
    settings: AppSettings,
) -> JobDetail:
    _profile, screens = _screens(settings)
    job = _job(db, job_id, change=True)
    if body.reason_code not in dict(screens.pause_reasons):
        raise _invalid(UNKNOWN_REASON)
    segment = _open_segment(db, job.id, current.user.id)
    if segment is None:
        raise _conflict(NOT_WORKING)
    if segment.kind == "pause":
        return _detail(db, settings, job, current)
    now = _now(db)
    segment.ended_at = now
    db.flush()
    db.add(
        FieldWorkSegment(
            job_id=job.id,
            user_id=current.user.id,
            kind="pause",
            reason_code=body.reason_code,
            started_at=now,
        )
    )
    job.updated_at = now
    _audit(
        db,
        request,
        current,
        "field_work.paused",
        ("field_job", job.id),
        {"reason_code": body.reason_code},
    )
    db.commit()
    return _detail(db, settings, job, current)


@router.post("/jobs/{job_id}/resume")
def resume_work(
    job_id: int, request: Request, current: Writer, db: Db, settings: AppSettings
) -> JobDetail:
    profile, _screens_ = _screens(settings)
    job = _job(db, job_id, change=True)
    segment = _open_segment(db, job.id, current.user.id)
    if segment is None:
        raise _conflict(NOT_PAUSED)
    if segment.kind == "work":
        return _detail(db, settings, job, current)
    now = _now(db)
    segment.ended_at = now
    db.flush()
    _begin_work(db, job, current.user.id, now, profile)
    job.updated_at = now
    _audit(db, request, current, "field_work.resumed", ("field_job", job.id), {})
    db.commit()
    return _detail(db, settings, job, current)


@router.post("/jobs/{job_id}/stop")
def stop_work(
    job_id: int, request: Request, current: Writer, db: Db, settings: AppSettings
) -> JobDetail:
    """내 작업을 종료한다(작업 자체의 마감은 따로 한다)."""
    job = _job(db, job_id, change=True)
    segment = _open_segment(db, job.id, current.user.id)
    if segment is not None:
        now = _now(db)
        segment.ended_at = now
        job.updated_at = now
        _audit(db, request, current, "field_work.stopped", ("field_job", job.id), {})
        db.commit()
    return _detail(db, settings, job, current)


# ---- 실적과 마감 --------------------------------------------------------------------------


def _shown(value: Decimal) -> str:
    return f"{value.normalize():f}"


@router.put("/jobs/{job_id}/quantity")
def save_quantity(
    job_id: int,
    body: QuantitySave,
    request: Request,
    current: Writer,
    db: Db,
    settings: AppSettings,
) -> JobDetail:
    """작업 수량. 총생산 = 양품 + 불량 + 검사 대기가 아니면 저장하지 않고 차이를 알린다."""
    _profile, screens = _screens(settings)
    if not screens.uses_quantity:
        raise _invalid(QUANTITY_NOT_USED)
    job = _job(db, job_id, change=True)
    parts = body.good_qty + body.defect_qty + body.pending_qty
    if body.total_qty != parts:
        gap = body.total_qty - parts
        raise _invalid(
            f"총생산 {_shown(body.total_qty)}과 양품 + 불량 + 검사 대기 {_shown(parts)}이 "
            f"{_shown(abs(gap))}만큼 {'모자랍니다' if gap > 0 else '넘칩니다'}."
        )
    names = ("total_qty", "good_qty", "defect_qty", "pending_qty")
    before = {name: _plain(getattr(job, name)) for name in names}
    for name in names:
        setattr(job, name, getattr(body, name))
    job.quantity_source = "equipment_confirmed" if body.equipment_code else "manual"
    job.equipment_code = body.equipment_code
    job.equipment_collected_at = body.equipment_collected_at if body.equipment_code else None
    job.updated_at = func.now()
    after = {name: _plain(getattr(job, name)) for name in names}
    _audit(
        db,
        request,
        current,
        "field_quantity.saved",
        ("field_job", job.id),
        {**after, "quantity_source": job.quantity_source},
        before,
    )
    db.commit()
    return _detail(db, settings, job, current)


@router.post("/jobs/{job_id}/first-article")
def save_first_article(
    job_id: int,
    body: MeasurementIn,
    request: Request,
    current: Writer,
    db: Db,
    settings: AppSettings,
) -> JobDetail:
    """초품 실측값. 등록된 허용공차가 없으므로 판정하지 않고 값만 남긴다."""
    job = _job(db, job_id, change=True)
    db.add(
        Measurement(
            field_job_id=job.id,
            item_name=body.item_name,
            value=body.value,
            unit=body.unit or None,
            measured_by=current.user.id,
        )
    )
    _audit(
        db,
        request,
        current,
        "field_first_article.saved",
        ("field_job", job.id),
        {"item_name": body.item_name, "value": str(body.value), "unit": body.unit},
    )
    db.commit()
    return _detail(db, settings, job, current)


@router.post("/jobs/{job_id}/close")
def close_job(
    job_id: int,
    body: CloseBody,
    request: Request,
    current: Writer,
    db: Db,
    settings: AppSettings,
) -> JobDetail:
    """작업을 마감한다. 제품 LOT을 만드는 공정이면 양품 수량으로 출하 전 LOT을 만든다."""
    profile, screens = _screens(settings)
    job = _job(db, job_id, change=True)
    if job.process_code == screens.inspection_process:
        raise _conflict("검사 공정은 출하 확정으로 마감합니다.")
    left = work.remaining(db, screens, job, "close")
    if left:
        raise _conflict(CLOSE_LEFT + _left_text(left))
    order = _order(db, job.production_order_id)
    line = (
        db.get(WorkOrderLine, job.work_order_line_id)
        if job.work_order_line_id is not None
        else None
    )
    if job.process_code == screens.lot_process and job.good_qty:
        # 등록된 적재 위치가 하나도 없으면 고를 것이 없다: 위치 없이 마감한다
        if body.location_id is None:
            if db.scalar(select(Location.id).limit(1)) is not None:
                raise _invalid(LOCATION_REQUIRED)
        elif db.get(Location, body.location_id) is None:
            raise _invalid(UNKNOWN_LOCATION)
        if profile.lots_per_work_order != "many" and db.scalar(
            select(Shipment.id).where(Shipment.production_order_id == order.id).limit(1)
        ):
            raise _conflict("이 작업지시에는 이미 제품 LOT이 있습니다. 출하관리에서 확인하세요.")
        shipment = add_shipment(
            db,
            settings,
            ShipmentCreate(
                production_order_id=order.id,
                quantity=job.good_qty,
                planned_ship_date=order.planned_ship_date,
            ),
            request,
            current,
            location_id=body.location_id,
        )
        job.shipment_id = shipment.id
        if line is not None:
            bundle_no = bundle_number(db, order, line.bundle_no)
            # 작업지시서에도 같은 번호가 보이게 한다. 이미 적힌 번호는 바꾸지 않는다
            line.bundle_no = line.bundle_no or bundle_no
            db.add(
                ShipmentLine(
                    shipment_id=shipment.id,
                    line_no=1,
                    name=line.name,
                    spec_id=order.spec_id,
                    length_mm=line.length_mm,
                    quantity=job.good_qty,
                    bundle_no=bundle_no,
                )
            )
            # 지시한 수량을 양품으로 다 채웠을 때만 "만들었음"으로 본다
            if _good_total(db, job) >= line.quantity:
                line.is_produced = True
        else:
            # 전체 줄을 한 번에 한 작업: 양품이 지시 수량과 같을 때만 줄마다 몇 개인지 알 수 있다.
            # 다르면 출하 줄을 만들지 않는다(출하관리에서 사람이 넣는다)
            rows = _order_lines(db, order.id)
            if rows and job.good_qty == sum((r.quantity for r in rows), Decimal(0)):
                for number, row in enumerate(rows, start=1):
                    bundle_no = bundle_number(db, order, row.bundle_no)
                    row.bundle_no = row.bundle_no or bundle_no
                    db.add(
                        ShipmentLine(
                            shipment_id=shipment.id,
                            line_no=number,
                            name=row.name,
                            spec_id=order.spec_id,
                            length_mm=row.length_mm,
                            quantity=row.quantity,
                            bundle_no=bundle_no,
                        )
                    )
                    row.is_produced = True
    now = _now(db)
    job.closed_at = now
    job.closed_by = current.user.id
    job.updated_at = now
    if body.process_done:
        _touch_process(db, request, current, job, end=now)
    _audit(
        db,
        request,
        current,
        "field_job.closed",
        ("field_job", job.id),
        {"process_done": body.process_done, "shipment_id": job.shipment_id},
    )
    db.commit()
    return _detail(db, settings, job, current)


def _good_total(db: Session, job: FieldJob) -> Decimal:
    """이 줄에서 지금까지 마감한 양품(재작업 포함)과 이번 양품의 합."""
    earlier = db.scalar(
        select(func.sum(FieldJob.good_qty)).where(
            FieldJob.work_order_line_id == job.work_order_line_id,
            FieldJob.process_code == job.process_code,
            FieldJob.closed_at.is_not(None),
            FieldJob.id != job.id,
        )
    )
    return (earlier or Decimal(0)) + (job.good_qty or Decimal(0))


# ---- 검사와 출하 --------------------------------------------------------------------------


def _inspection_job(db: Session, settings: Settings, job_id: int) -> FieldJob:
    _profile, screens = _screens(settings)
    job = _job(db, job_id, change=True)
    if job.process_code != screens.inspection_process:
        raise _conflict(INSPECTION_ONLY)
    return job


@router.put("/jobs/{job_id}/requirements/{inspection_type}")
def save_requirement(
    job_id: int,
    inspection_type: str,
    body: RequirementSave,
    request: Request,
    current: Inspector,
    db: Db,
    settings: AppSettings,
) -> JobDetail:
    """이 제품에 그 검사를 적용하는지와 근거를 정한다."""
    profile, _screens_ = _screens(settings)
    job = _inspection_job(db, settings, job_id)
    kind = next((t for t in profile.inspection_types if t.code == inspection_type), None)
    if kind is None or not kind.applies_by_order:
        raise _invalid(NOT_BY_ORDER)
    if not body.is_applicable and kind.code in work.latest_inspections(db, job.production_order_id):
        raise _conflict(HAS_RESULT)
    row = db.scalars(
        select(InspectionRequirement).where(
            InspectionRequirement.production_order_id == job.production_order_id,
            InspectionRequirement.inspection_type == kind.code,
        )
    ).one_or_none()
    before = None if row is None else {"is_applicable": row.is_applicable, "basis": row.basis}
    if row is None:
        row = InspectionRequirement(
            production_order_id=job.production_order_id, inspection_type=kind.code
        )
        db.add(row)
    row.is_applicable = body.is_applicable
    row.basis = body.basis
    row.decided_by = current.user.id
    row.decided_at = func.now()
    db.flush()
    _audit(
        db,
        request,
        current,
        "inspection_requirement.saved",
        ("production_order", job.production_order_id),
        {"inspection_type": kind.code, "is_applicable": body.is_applicable, "basis": body.basis},
        before,
    )
    db.commit()
    return _detail(db, settings, job, current)


def _judged(
    body: InspectionSave, standards: list[QualityStandard], user_id: int
) -> list[Measurement]:
    """실측값에 등록된 기준을 붙인다. 합격인데 기준을 벗어났거나 잴 값이 빠졌으면 막는다."""
    by_name = {s.item_name: s for s in standards}
    given = {m.item_name for m in body.measurements}
    if body.result == "pass":
        limited = [
            s.item_name
            for s in standards
            if (s.lower_limit is not None or s.upper_limit is not None) and s.item_name not in given
        ]
        if limited:
            raise _invalid("합격으로 저장하려면 실측값이 필요합니다: " + ", ".join(limited))
    rows, outside = [], []
    for m in body.measurements:
        standard = by_name.get(m.item_name)
        low = standard.lower_limit if standard else None
        high = standard.upper_limit if standard else None
        if (low is not None and m.value < low) or (high is not None and m.value > high):
            outside.append(m.item_name)
        rows.append(
            Measurement(
                item_name=m.item_name,
                value=m.value,
                unit=(standard.unit if standard else None) or m.unit or None,
                criterion=standard.criterion if standard else None,
                lower_limit=low,
                upper_limit=high,
                measured_by=user_id,
            )
        )
    if outside and body.result == "pass":
        raise _invalid("기준을 벗어난 값이 있어 합격으로 저장할 수 없습니다: " + ", ".join(outside))
    return rows


@router.post("/jobs/{job_id}/inspections")
def save_inspection(
    job_id: int,
    body: InspectionSave,
    request: Request,
    current: Inspector,
    db: Db,
    settings: AppSettings,
) -> JobDetail:
    """검사 결과 한 건(검사결과관리와 같은 표). 다시 저장하면 재검으로 한 줄이 더 생긴다."""
    profile, _screens_ = _screens(settings)
    job = _inspection_job(db, settings, job_id)
    order = _order(db, job.production_order_id)
    kind = next(
        (t for t in work.order_inspection_types(profile) if t.code == body.inspection_type), None
    )
    if kind is None:
        raise _invalid(UNKNOWN_INSPECTION)
    state = work.applicability(kind, inspection_decisions(db, order.id))
    if state == "undecided":
        raise _conflict(DECIDE_FIRST)
    if state == "not_applicable":
        raise _conflict(NOT_APPLICABLE)
    standards = work.standards_for(db, order, [kind.code]).get(kind.code, [])
    measurements = _judged(body, standards, current.user.id)
    inspection = Inspection(
        inspection_type=kind.code,
        production_order_id=order.id,
        result=body.result,
        inspected_at=_now(db),
        inspector=current.user.display_name,
        instrument=body.instrument,
        details=body.details,
        created_by=current.user.id,
    )
    db.add(inspection)
    db.flush()
    for row in measurements:
        row.inspection_id = inspection.id
        db.add(row)
    job.updated_at = func.now()
    _audit(
        db,
        request,
        current,
        "inspection.created",
        ("inspection", inspection.id),
        {
            "id": inspection.id,
            "inspection_type": kind.code,
            "target": kind.target,
            "target_no": order.work_order_no or order.order_no,
            "result": body.result,
            "instrument": body.instrument,
            "measurements": [
                {"item_name": m.item_name, "value": str(m.value), "unit": m.unit}
                for m in measurements
            ],
        },
    )
    db.commit()
    return _detail(db, settings, job, current)


@router.post("/jobs/{job_id}/evidence")
def add_evidence(
    job_id: int,
    request: Request,
    current: Inspector,
    db: Db,
    settings: AppSettings,
    file: Annotated[UploadFile, File()],
    inspection_type: Annotated[str, Form(max_length=32)],
) -> JobDetail:
    """가장 최근 검사 결과에 근거자료(사진·성적서)를 붙인다."""
    too_large = HTTPException(
        status.HTTP_413_CONTENT_TOO_LARGE,
        f"파일 크기가 상한({EVIDENCE_MAX_BYTES // 1024 // 1024}MB)을 넘습니다.",
    )
    declared = request.headers.get("content-length")
    if declared is not None and declared.isdecimal():
        if int(declared) > EVIDENCE_MAX_BYTES + MULTIPART_OVERHEAD_BYTES:
            raise too_large
    job = _inspection_job(db, settings, job_id)
    name = safe_file_name(file.filename)
    kind = EVIDENCE_TYPES.get(PurePosixPath(name).suffix.lower())
    content = file.file.read(EVIDENCE_MAX_BYTES + 1)
    if len(content) > EVIDENCE_MAX_BYTES:
        raise too_large
    if kind is None or not content.startswith(kind[1]):
        raise _invalid(FILE_TYPE)
    inspection = work.latest_inspections(db, job.production_order_id).get(inspection_type)
    if inspection is None:
        raise _conflict(NO_INSPECTION_YET)
    row = InspectionFile(
        inspection_id=inspection.id,
        file_name=name,
        content_type=kind[0],
        file_size=len(content),
        sha256=hashlib.sha256(content).hexdigest(),
        content=content,
        uploaded_by=current.user.id,
    )
    db.add(row)
    db.flush()
    _audit(
        db,
        request,
        current,
        "inspection_file.added",
        ("inspection", inspection.id),
        {"file_id": row.id, "file_name": name, "file_size": len(content)},
    )
    db.commit()
    return _detail(db, settings, job, current)


@router.get("/evidence/{file_id}")
def get_evidence(file_id: int, _: Reader, db: Db) -> Response:
    row = db.get(InspectionFile, file_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, FILE_NOT_FOUND)
    return Response(
        row.content,
        media_type=row.content_type,
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(row.file_name)}",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.post("/jobs/{job_id}/ship")
def confirm_shipment(
    job_id: int, request: Request, current: Shipper, db: Db, settings: AppSettings
) -> JobDetail:
    """출하 확정: 적용 여부, 필수 검사, 출하 전 확인이 모두 끝나야 한다."""
    profile, screens = _screens(settings)
    job = _inspection_job(db, settings, job_id)
    order = db.scalars(
        select(ProductionOrder)
        .where(ProductionOrder.id == job.production_order_id)
        .with_for_update()
    ).one()
    left = [f"{t.name} 적용 여부" for t in work.undecided_inspections(db, profile, order.id)]
    left += [f"{t.name} 합격" for t in inspection_gaps(db, order.id, shipment_checks(profile))]
    left += [label for _code, label in work.remaining(db, screens, job, "ship")]
    if left:
        raise _conflict(SHIP_LEFT + ", ".join(left))
    shipments = db.scalars(
        select(Shipment).where(Shipment.production_order_id == order.id).order_by(Shipment.id)
    ).all()
    waiting = [s for s in shipments if s.shipped_at is None]
    if len(waiting) > 1:
        raise _conflict(SEVERAL_LOTS)
    if shipments and not waiting:
        raise _conflict(ALREADY_SHIPPED)
    now = _now(db)
    job.closed_at = now
    job.closed_by = current.user.id
    job.updated_at = now
    _touch_process(db, request, current, job, start=job.created_at, end=now)
    _audit(db, request, current, "field_job.closed", ("field_job", job.id), {"shipped": True})
    # 출하 완료 시각은 앱 시계와 비교된다. 두 시계의 차이로 "지금보다 뒤"가 되지 않게 한다
    shipped_at = min(now, datetime.now(UTC)) - timedelta(milliseconds=1)
    if waiting:
        job.shipment_id = waiting[0].id
        update_shipment(
            waiting[0].id, ShipmentUpdate(shipped_at=shipped_at), request, current, db, settings
        )
    else:
        job.shipment_id = add_shipment(
            db,
            settings,
            ShipmentCreate(production_order_id=order.id, shipped_at=shipped_at),
            request,
            current,
        ).id
    db.commit()
    return _detail(db, settings, _job(db, job_id), current)
