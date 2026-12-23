"""데이터 다운로드 API (HUB-04): 화면에서 조회하는 자료를 엑셀(.xlsx)로 내려받는다.

- 자료마다 그 화면의 메뉴 읽기 권한이 있어야 한다(데이터허브 읽기 권한 + 자료의 메뉴 읽기 권한).
- 금액 열(단가, 금액)은 permissions.can_view_prices 역할에게만 넣는다. 권한이 없으면 열 자체가 없다
  (빈 열이나 0으로 채우지 않는다).
- 시각은 업무 시간대(한국 시간)의 "YYYY-MM-DD HH:MM" 글자로 쓴다. 없는 값은 빈 칸이다.
- 한 번에 max_rows 행까지. 넘으면 잘라서 주지 않고 거부한다(일부만 받은 줄 모르게 되지 않도록).
- 파일의 "안내" 시트에 데이터 종류(가상 / 실제), 내려받은 시각, 행 수, 금액 열 포함 여부를 적는다.
- 내려받을 때마다 감사 로그를 남긴다(누가, 어떤 자료를, 몇 행, 금액 열 포함 여부).
권한: HUB 읽기 + 자료의 메뉴 읽기.
"""

import io
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from openpyxl import Workbook
from openpyxl.styles import Font
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session, aliased

from app.audit import AuditContext, record_audit
from app.auth_deps import CurrentUser
from app.company import (
    CompanyProfile,
    final_process_code,
    final_stage_label,
    profile_for,
    worded,
)
from app.config import DataKind, Settings, get_settings
from app.db import get_db
from app.models import (
    Claim,
    Customer,
    Inspection,
    Item,
    MaterialLot,
    ProcessResult,
    ProductionOrder,
    SalesOrder,
    Shipment,
)
from app.permissions import MENUS, can_view_prices, has_permission, require_permission
from app.trace import TIME_ZONE, completed_shipments

router = APIRouter(prefix="/hub", tags=["hub"])

Reader = Annotated[CurrentUser, Depends(require_permission("HUB", "read"))]
Db = Annotated[Session, Depends(get_db)]
AppSettings = Annotated[Settings, Depends(get_settings)]

MAX_ROWS = 50_000
XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
RESULT_TEXT = {"pass": "합격", "fail": "불합격"}
STATUS_TEXT = {"open": "처리 중", "closed": "종결"}

UNKNOWN_DETAIL = "내려받을 수 없는 자료입니다."
TOO_MANY_DETAIL = "행이 너무 많아 한 번에 내려받을 수 없습니다."


def _time(column: Any) -> Any:
    """시각 열 → 업무 시간대의 'YYYY-MM-DD HH:MM' 글자(없으면 NULL)."""
    return func.to_char(func.timezone(TIME_ZONE, column), "YYYY-MM-DD HH24:MI")


@dataclass(frozen=True)
class Column:
    header: str
    # 금액 열이면 can_view_prices 역할에게만 넣는다
    price: bool = False
    # 내부 구분 열(행의 출처 등급): 내려받는 파일에는 넣지 않는다(2026-12-23 PM 결정 — 화면·파일에
    # 표시하지 않고 DB의 표식만 유지한다)
    internal: bool = False


Builder = Callable[[Session, CompanyProfile], tuple[Sequence[Column], list[Sequence[Any]]]]


def _material_lots(db: Session, _: CompanyProfile) -> tuple[Sequence[Column], list[Sequence[Any]]]:
    columns = [
        Column("입고일"), Column("원자재 LOT번호"), Column("공급처코드"), Column("공급처"),
        Column("재질"), Column("규격"), Column("중량(kg)"), Column("단가(원/kg)", price=True),
        Column("재질 성적서 번호"), Column("비고"), Column("출처", internal=True),
    ]  # fmt: skip
    rows = db.execute(
        select(
            MaterialLot.received_on,
            MaterialLot.lot_no,
            Customer.customer_code,
            Customer.customer_name,
            MaterialLot.material_grade,
            MaterialLot.spec,
            MaterialLot.weight_kg,
            MaterialLot.unit_price,
            MaterialLot.mill_cert_no,
            MaterialLot.remarks,
            MaterialLot.data_source,
        )  # fmt: skip
        .join(Customer, Customer.id == MaterialLot.supplier_id)
        .order_by(MaterialLot.received_on, MaterialLot.id)
    ).all()
    return columns, [tuple(r) for r in rows]


def _shipments(db: Session, _: CompanyProfile) -> tuple[Sequence[Column], list[Sequence[Any]]]:
    columns = [
        Column("출하번호"), Column("제품 LOT번호"), Column("수주번호"), Column("제품"),
        Column("고객사"), Column("약속 납기일"), Column("출하 예정일"), Column("출하일시"),
        Column("비고"), Column("출처", internal=True),
    ]  # fmt: skip
    rows = db.execute(
        select(
            Shipment.shipment_no,
            Shipment.product_lot_no,
            ProductionOrder.order_no,
            ProductionOrder.product_name,
            Customer.customer_name,
            ProductionOrder.due_date,
            Shipment.planned_ship_date,
            _time(Shipment.shipped_at),
            Shipment.remarks,
            ProductionOrder.data_source,
        )  # fmt: skip
        .join(ProductionOrder, ProductionOrder.id == Shipment.production_order_id)
        .join(Customer, Customer.id == ProductionOrder.customer_id)
        .order_by(Shipment.id)
    ).all()
    return columns, [tuple(r) for r in rows]


def _process_results(
    db: Session, profile: CompanyProfile
) -> tuple[Sequence[Column], list[Sequence[Any]]]:
    columns = [
        Column("수주번호"), Column("작업지시번호"), Column("공정코드"), Column("공정"),
        Column("외주 여부"), Column("시작 시각"), Column("종료 시각"), Column("외주처"),
        Column("비고"), Column("출처", internal=True),
    ]  # fmt: skip
    names = {p.code: p.name for p in profile.standard_processes}
    vendor = aliased(Customer)
    rows = db.execute(
        select(
            ProductionOrder.order_no,
            ProductionOrder.work_order_no,
            ProcessResult.process_code,
            ProcessResult.is_outsourced,
            _time(ProcessResult.started_at),
            _time(ProcessResult.ended_at),
            vendor.customer_name,
            ProcessResult.remarks,
            ProductionOrder.data_source,
        )  # fmt: skip
        .join(ProductionOrder, ProductionOrder.id == ProcessResult.production_order_id)
        .outerjoin(vendor, vendor.id == ProcessResult.vendor_id)
        .order_by(ProductionOrder.order_no, ProcessResult.process_code)
    ).all()
    return columns, [
        (r[0], r[1], r[2], names.get(r[2], r[2]), "외주" if r[3] else "사내", *r[4:]) for r in rows
    ]


def _inspections(
    db: Session, profile: CompanyProfile
) -> tuple[Sequence[Column], list[Sequence[Any]]]:
    columns = [
        Column("검사일시"), Column("검사종류"), Column("대상 번호"), Column("판정"),
        Column("검사자"), Column("내용"), Column("출처", internal=True),
    ]  # fmt: skip
    names = {t.code: t.name for t in profile.inspection_types}
    rows = db.execute(
        select(
            _time(Inspection.inspected_at),
            Inspection.inspection_type,
            func.coalesce(MaterialLot.lot_no, ProductionOrder.order_no),
            Inspection.result,
            Inspection.inspector,
            Inspection.details,
            func.coalesce(MaterialLot.data_source, ProductionOrder.data_source),
        )  # fmt: skip
        .outerjoin(MaterialLot, MaterialLot.id == Inspection.material_lot_id)
        .outerjoin(ProductionOrder, ProductionOrder.id == Inspection.production_order_id)
        .order_by(Inspection.inspected_at, Inspection.id)
    ).all()
    return columns, [
        (r[0], names.get(r[1], r[1]), r[2], RESULT_TEXT.get(r[3], r[3]), r[4], r[5], r[6])
        for r in rows
    ]


def _claims(db: Session, profile: CompanyProfile) -> tuple[Sequence[Column], list[Sequence[Any]]]:
    columns = [
        Column("클레임번호"), Column("접수일"), Column("고객사"), Column("제품 LOT번호"),
        Column("수주번호"), Column("클레임 유형"), Column("내용"), Column("원인 공정"),
        Column("상태"), Column("출처", internal=True),
    ]  # fmt: skip
    processes = {p.code: p.name for p in profile.standard_processes}
    rows = db.execute(
        select(
            Claim.claim_no,
            Claim.received_on,
            Customer.customer_name,
            Shipment.product_lot_no,
            ProductionOrder.order_no,
            Claim.claim_type,
            Claim.description,
            Claim.cause_process_code,
            Claim.status,
            ProductionOrder.data_source,
        )  # fmt: skip
        .join(Shipment, Shipment.id == Claim.shipment_id)
        .join(ProductionOrder, ProductionOrder.id == Shipment.production_order_id)
        .join(Customer, Customer.id == ProductionOrder.customer_id)
        .order_by(Claim.received_on, Claim.id)
    ).all()
    return columns, [
        (
            *r[:5],
            profile.claim_types.get(r[5], r[5]),
            r[6],
            processes.get(r[7], r[7]) if r[7] else None,
            STATUS_TEXT.get(r[8], r[8]),
            r[9],
        )  # fmt: skip
        for r in rows
    ]


def _lead_times(
    db: Session, profile: CompanyProfile
) -> tuple[Sequence[Column], list[Sequence[Any]]]:
    columns = [
        Column("수주번호"), Column("제품"), Column("고객사"), Column("약속 납기일"),
        Column("수주 확정 시각"), Column("작업지시번호"), Column("작업지시 확정 시각"),
        # 마지막 단계를 부르는 말은 회사 프로필에서 온다("… 완료 시각")
        Column(f"{final_stage_label(profile)} 완료 시각"), Column("출하 완료 시각"),
        Column("출처", internal=True),
    ]  # fmt: skip
    packing = (
        select(ProcessResult.production_order_id, ProcessResult.ended_at)
        .where(ProcessResult.process_code == final_process_code(profile))
        .subquery()
    )
    shipped = completed_shipments()
    rows = db.execute(
        select(
            ProductionOrder.order_no,
            ProductionOrder.product_name,
            Customer.customer_name,
            ProductionOrder.due_date,
            _time(ProductionOrder.order_confirmed_at),
            ProductionOrder.work_order_no,
            _time(ProductionOrder.work_order_confirmed_at),
            _time(packing.c.ended_at),
            _time(shipped.c.shipped_at),
            ProductionOrder.data_source,
        )  # fmt: skip
        .join(Customer, Customer.id == ProductionOrder.customer_id)
        .outerjoin(packing, packing.c.production_order_id == ProductionOrder.id)
        .outerjoin(shipped, shipped.c.production_order_id == ProductionOrder.id)
        .order_by(ProductionOrder.order_no)
    ).all()
    return columns, [tuple(r) for r in rows]


def _sales_orders(db: Session, _: CompanyProfile) -> tuple[Sequence[Column], list[Sequence[Any]]]:
    columns = [
        Column("수주번호"), Column("라인"), Column("수주일자"), Column("거래처코드"),
        Column("거래처"), Column("품목코드"), Column("품목"), Column("수량"), Column("단위"),
        Column("단가", price=True), Column("금액(수량 × 단가)", price=True), Column("납기일"),
        Column("도면번호"), Column("견적번호"), Column("비고"), Column("출처", internal=True),
    ]  # fmt: skip
    rows = db.execute(
        select(
            SalesOrder.order_no,
            SalesOrder.line_no,
            SalesOrder.order_date,
            Customer.customer_code,
            Customer.customer_name,
            Item.item_code,
            Item.item_name,
            SalesOrder.quantity,
            SalesOrder.unit,
            SalesOrder.unit_price,
            SalesOrder.quantity * SalesOrder.unit_price,
            SalesOrder.due_date,
            SalesOrder.drawing_no,
            SalesOrder.quote_no,
            SalesOrder.remarks,
            SalesOrder.data_source,
        )  # fmt: skip
        .join(Customer, Customer.id == SalesOrder.customer_id)
        .join(Item, Item.id == SalesOrder.item_id)
        .order_by(SalesOrder.order_no, SalesOrder.line_no)
    ).all()
    return columns, [tuple(r) for r in rows]


@dataclass(frozen=True)
class Dataset:
    key: str
    name: str
    # 이 자료를 보는 화면의 메뉴 코드(읽기 권한이 있어야 내려받는다)
    menu: str
    source_table: Any
    build: Builder
    has_price: bool = False


DATASETS: tuple[Dataset, ...] = (
    Dataset("sales_orders", "수주(확정 수주 라인)", "HUB", SalesOrder, _sales_orders, True),
    Dataset("material_lots", "입고(원자재 LOT)", "INB", MaterialLot, _material_lots, True),
    Dataset("process_results", "공정 실적", "PRC", ProcessResult, _process_results),
    Dataset("inspections", "검사 결과", "SHP", Inspection, _inspections),
    Dataset("shipments", "출하", "SHP", Shipment, _shipments),
    Dataset("claims", "클레임", "SHP", Claim, _claims),
    # {production_order}는 회사별 말로 채운다(app.company.worded)
    Dataset(
        "lead_times",
        "리드타임 기준 시각({production_order}별)",
        "KPI",
        ProductionOrder,
        _lead_times,
    ),
)
BY_KEY = {d.key: d for d in DATASETS}


class ExportInfo(BaseModel):
    key: str
    name: str
    menu_name: str
    row_count: int
    # 이 자료에 금액 열이 있는가, 그리고 이 사용자의 파일에 들어가는가
    has_price_columns: bool
    price_included: bool
    # 이 자료의 메뉴 읽기 권한이 있는가(없으면 내려받을 수 없다)
    allowed: bool


class ExportList(BaseModel):
    data_kind: DataKind
    max_rows: int
    items: list[ExportInfo]


def _count(db: Session, dataset: Dataset) -> int:
    return db.scalar(select(func.count()).select_from(dataset.source_table)) or 0


@router.get("/exports")
def list_exports(current: Reader, db: Db, settings: AppSettings) -> ExportList:
    """내려받을 수 있는 자료 목록과 행 수."""
    role = current.user.role
    visible = can_view_prices(role)
    return ExportList(
        data_kind=settings.data_kind,
        max_rows=MAX_ROWS,
        items=[
            ExportInfo(
                key=d.key,
                name=worded(settings, d.name),
                menu_name=MENUS[d.menu],
                row_count=_count(db, d) if has_permission(role, d.menu, "read") else 0,
                has_price_columns=d.has_price,
                price_included=d.has_price and visible,
                allowed=has_permission(role, d.menu, "read"),
            )
            for d in DATASETS
        ],
    )


@router.get("/exports/{key}")
def download_export(
    key: str, request: Request, current: Reader, db: Db, settings: AppSettings
) -> Response:
    dataset = BY_KEY.get(key)
    if dataset is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, UNKNOWN_DETAIL)
    role = current.user.role
    if not has_permission(role, dataset.menu, "read"):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "이 자료를 볼 권한이 없습니다.")
    if _count(db, dataset) > MAX_ROWS:
        raise HTTPException(status.HTTP_409_CONFLICT, TOO_MANY_DETAIL)
    columns, rows = dataset.build(db, profile_for(settings))
    visible = can_view_prices(role)
    keep = [i for i, c in enumerate(columns) if not c.internal and (visible or not c.price)]
    downloaded_at = db.scalar(select(_time(func.now())))

    book = Workbook()
    sheet = book.active
    assert sheet is not None
    sheet.title = "데이터"
    sheet.append([columns[i].header for i in keep])
    for cell in sheet[1]:
        cell.font = Font(bold=True)
    for row in rows:
        sheet.append([row[i] for i in keep])
    sheet.freeze_panes = "A2"
    note = book.create_sheet("안내")
    for line in (
        ("자료", worded(settings, dataset.name)),
        ("내려받은 시각(한국 시간)", downloaded_at),
        ("행 수", len(rows)),
        ("금액 열", "포함" if dataset.has_price and visible else "없음"),
        ("참고", "빈 칸은 값이 없다는 뜻입니다(0이 아닙니다)."),
    ):
        note.append(line)
    buffer = io.BytesIO()
    book.save(buffer)

    record_audit(
        db,
        AuditContext.from_request(request),
        action="data.exported",
        target_type="export",
        target_id=None,
        actor_user_id=current.user.id,
        after={
            "dataset": dataset.key,
            "rows": len(rows),
            "price_included": dataset.has_price and visible,
        },
    )
    db.commit()
    # 파일 이름에도 데이터 종류를 넣지 않는다(2026-12-23 PM 결정)
    file_name = f"data_{dataset.key}.xlsx"
    return Response(
        content=buffer.getvalue(),
        media_type=XLSX_MIME,
        headers={"Content-Disposition": f'attachment; filename="{file_name}"'},
    )
