"""데이터 유효성 지표 계산 (DQ-01~05, HUB-03 화면에 표시). 읽기 전용.

어떤 지표를 보는지와 목표값은 회사 프로필(data_quality_targets)에서 온다. 프로필에 없으면 아무것도
계산하지 않는다. 계산식은 모두 [가정]이다(회사와 정한 식이 아니다). 계산할 자료가 없으면 0%가 아니라
"값 없음"으로 두고 왜 없는지 적는다. 가상 데이터 환경의 값은 가상 데이터의 값이다.

- accuracy(정확성): 사람이 확정·수정한 도면 항목 가운데 규칙이 읽은 값과 같은 것의 비율.
  설비 수집값·검사값을 실측값과 견줄 자료는 아직 없다(그 부분은 계산에 넣지 않는다).
- consistency(정합성): 공정 실적이 있는 만드는 일 가운데 기록이 서로 어긋나지 않는 건의 비율.
  어긋남 = 공정 시작 순서가 표준 공정 순서와 다름 / 출하 완료인데 필수 검사에 합격하지 않음 /
  제품 LOT 수량의 합이 계획 수량보다 큼 / 출하 완료 시각이 마지막 공정 종료보다 앞섬.
- linkage(연계성): 출하 완료된 만드는 일마다 수주·도면·BOM·공정 실적·검사·원자재 LOT
  여섯 고리를 보고, 이어진 고리의 비율.
- time_sync(시계열 동기화율): 설비마다 가장 최근 수집 1시간의 표본 간격 가운데 그 설비의 수집 주기와
  맞는 간격(주기의 0.5~1.5배)의 비율.
- ai_fitness(AI 학습 적합성): 숫자 목표가 없는 판정 항목. 학습한 모델의 자료 분리와 검증 지표를
  보여 주기만 하고 판정하지 않는다.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import qte_ml
from app.company import CompanyProfile, collected_equipment, final_process_code
from app.config import Settings
from app.models import (
    CadFeature,
    EquipmentTelemetry,
    GeneratedBom,
    Inspection,
    MaterialUsage,
    ProcessResult,
    ProductionOrder,
    SalesOrder,
    Shipment,
)
from app.trace import completed_shipments, inspection_gaps

PERCENT = Decimal("0.1")
# 한 번에 보는 만드는 일의 수(가장 최근 것부터) [가정: 화면 응답 시간을 지키려는 상한]
ORDER_LIMIT = 2000
# 수집 주기와 맞는 간격으로 보는 범위(주기의 배수) [가정]
SYNC_LOW, SYNC_HIGH = Decimal("0.5"), Decimal("1.5")
SYNC_WINDOW = timedelta(hours=1)


@dataclass(frozen=True)
class QualityValue:
    """지표 하나의 현재 값. 계산할 자료가 없으면 percent는 None이고 note에 이유가 있다."""

    numerator: int | None = None
    denominator: int | None = None
    basis: str = ""
    note: str | None = None

    @property
    def percent(self) -> Decimal | None:
        if not self.denominator or self.numerator is None:
            return None
        return (Decimal(self.numerator) * 100 / Decimal(self.denominator)).quantize(
            PERCENT, ROUND_HALF_UP
        )


def accuracy(db: Session) -> QualityValue:
    basis = (
        "[가정] 사람이 확정·수정한 도면 항목 가운데 규칙이 읽은 값과 같은 항목 ÷ 확정·수정한 항목. "
        "설비 수집값·검사값의 실측 비교는 자료가 없어 넣지 않았다."
    )
    rows = db.execute(
        select(
            CadFeature.value_text,
            CadFeature.value_number,
            CadFeature.rule_value_text,
            CadFeature.rule_value_number,
        ).where(CadFeature.status.in_(("confirmed", "edited")))
    ).all()
    judged = [r for r in rows if r.rule_value_text is not None or r.rule_value_number is not None]
    if not judged:
        return QualityValue(
            basis=basis, note="사람이 확정한 도면 항목(규칙 값이 있는 것)이 없습니다."
        )
    same = sum(
        1
        for r in judged
        if (r.value_number is not None and r.value_number == r.rule_value_number)
        or (
            r.value_number is None
            and (r.value_text or "").strip().upper() == (r.rule_value_text or "").strip().upper()
        )
    )
    return QualityValue(same, len(judged), basis)


def _recent_orders(db: Session) -> list[ProductionOrder]:
    return list(
        db.scalars(select(ProductionOrder).order_by(ProductionOrder.id.desc()).limit(ORDER_LIMIT))
    )


def consistency(db: Session, profile: CompanyProfile) -> QualityValue:
    basis = (
        "[가정] 공정 실적이 있는 건 가운데 기록이 어긋나지 않은 건 ÷ 공정 실적이 있는 건. "
        "어긋남: 공정 시작 순서, 검사 합격 없이 출하 완료, LOT 수량 합 > 계획 수량, "
        "출하 완료가 마지막 공정 종료보다 앞섬. 도면 객체 ↔ BOM 교차 확인은 아직 넣지 않았다."
    )
    orders = _recent_orders(db)
    ids = [o.id for o in orders]
    if not ids:
        return QualityValue(basis=basis, note="만드는 일이 없습니다.")
    position = {p.code: i for i, p in enumerate(profile.standard_processes)}
    final = final_process_code(profile)
    required = [t for t in profile.inspection_types if t.required_for_shipment]
    processes: dict[int, list[ProcessResult]] = {}
    for row in db.scalars(select(ProcessResult).where(ProcessResult.production_order_id.in_(ids))):
        processes.setdefault(row.production_order_id, []).append(row)
    done = completed_shipments()
    shipped: dict[int, datetime] = {
        row.production_order_id: row.shipped_at
        for row in db.execute(select(done).where(done.c.production_order_id.in_(ids)))
    }
    lot_quantity: dict[int, Decimal] = {
        order_id: total
        for order_id, total in db.execute(
            select(Shipment.production_order_id, func.sum(Shipment.quantity))
            .where(Shipment.production_order_id.in_(ids), Shipment.quantity.is_not(None))
            .group_by(Shipment.production_order_id)
        )
        if total is not None
    }
    checked = ok = 0
    for order in orders:
        own = processes.get(order.id)
        if not own:
            continue
        checked += 1
        started = sorted(
            (r for r in own if r.started_at is not None and r.process_code in position),
            key=lambda r: position[r.process_code],
        )
        in_order = all(
            a.started_at <= b.started_at  # type: ignore[operator]
            for a, b in zip(started, started[1:], strict=False)
        )
        shipped_at = shipped.get(order.id)
        passed = shipped_at is None or not inspection_gaps(db, order.id, required)
        total = lot_quantity.get(order.id)
        within_plan = (
            total is None or order.planned_quantity is None or total <= order.planned_quantity
        )
        final_end = next((r.ended_at for r in own if r.process_code == final), None)
        after_final = shipped_at is None or final_end is None or shipped_at >= final_end
        if in_order and passed and within_plan and after_final:
            ok += 1
    if not checked:
        return QualityValue(basis=basis, note="공정 실적이 있는 건이 없습니다.")
    return QualityValue(ok, checked, basis)


def linkage(db: Session) -> QualityValue:
    basis = (
        "[가정] 출하 완료된 건마다 여섯 고리(수주, 도면, BOM, 공정 실적, 검사, 원자재 LOT)를 보고 "
        "이어진 고리 ÷ 본 고리. 수주 = 올린 수주에 같은 수주번호, 도면 = 도면번호가 같은 도면 "
        "파일, BOM = 그 도면으로 만든 BOM."
    )
    done = completed_shipments()
    orders = db.execute(
        select(ProductionOrder.id, ProductionOrder.order_no, ProductionOrder.drawing_no)
        .join(done, done.c.production_order_id == ProductionOrder.id)
        .order_by(ProductionOrder.id.desc())
        .limit(ORDER_LIMIT)
    ).all()
    if not orders:
        return QualityValue(basis=basis, note="출하 완료된 건이 없습니다.")
    ids = [o.id for o in orders]

    def linked(column: object) -> set[int]:
        return set(db.scalars(select(column).where(column.in_(ids)).distinct()))  # type: ignore[call-overload,attr-defined]

    order_nos = {o.order_no for o in orders}
    sales = set(
        db.scalars(select(SalesOrder.order_no).where(SalesOrder.order_no.in_(order_nos)).distinct())
    )
    drawing_nos = {o.drawing_no for o in orders if o.drawing_no}
    drawing_files: dict[str, int] = {}
    if drawing_nos:
        for value, file_id in db.execute(
            select(CadFeature.value_text, CadFeature.file_id).where(
                CadFeature.name == "drawing_no", CadFeature.value_text.in_(drawing_nos)
            )
        ):
            if value is not None:
                drawing_files.setdefault(value, file_id)
    with_bom = (
        set(
            db.scalars(
                select(GeneratedBom.file_id)
                .where(GeneratedBom.file_id.in_(set(drawing_files.values())))
                .distinct()
            )
        )
        if drawing_files
        else set()
    )
    has_process = linked(ProcessResult.production_order_id)
    has_inspection = linked(Inspection.production_order_id)
    has_lot = linked(MaterialUsage.production_order_id)
    links = 0
    for order in orders:
        drawing_file = drawing_files.get(order.drawing_no or "")
        links += sum(
            (
                order.order_no in sales,
                drawing_file is not None,
                drawing_file in with_bom,
                order.id in has_process,
                order.id in has_inspection,
                order.id in has_lot,
            )
        )
    return QualityValue(links, len(orders) * 6, basis)


def time_sync(db: Session, profile: CompanyProfile) -> QualityValue:
    basis = (
        "[가정] 설비마다 가장 최근 수집 1시간의 표본 간격 가운데 그 설비의 수집 주기와 맞는 간격"
        "(주기의 0.5~1.5배) ÷ 전체 간격. 설비와 주기는 회사 프로필의 설비 구성이다."
    )
    equipment = collected_equipment(profile)
    if not equipment:
        return QualityValue(basis=basis, note="회사 프로필에 주기 수집 설비가 없습니다.")
    normal = total = 0
    for item in equipment:
        latest = db.scalar(
            select(func.max(EquipmentTelemetry.equipment_time)).where(
                EquipmentTelemetry.equipment_code == item.code
            )
        )
        if latest is None:
            continue
        gap = func.extract("epoch", EquipmentTelemetry.equipment_time) - func.extract(
            "epoch",
            func.lag(EquipmentTelemetry.equipment_time).over(
                order_by=(EquipmentTelemetry.equipment_time, EquipmentTelemetry.seq)
            ),
        )
        gaps = (
            select(gap.label("gap"))
            .where(
                EquipmentTelemetry.equipment_code == item.code,
                EquipmentTelemetry.equipment_time >= latest - SYNC_WINDOW,
            )
            .subquery()
        )
        period = Decimal(str(item.poll_seconds))
        row = db.execute(
            select(
                func.count(gaps.c.gap),
                func.count(gaps.c.gap).filter(
                    gaps.c.gap.between(period * SYNC_LOW, period * SYNC_HIGH)
                ),
            )
        ).one()
        total += int(row[0])
        normal += int(row[1])
    if not total:
        return QualityValue(basis=basis, note="수집한 설비 자료가 없습니다.")
    return QualityValue(normal, total, basis)


def ai_fitness(settings: Settings) -> QualityValue:
    basis = (
        "숫자 목표가 없는 판정 항목이다. 학습한 모델의 자료 분리(학습·검증)와 검증 지표를 보여 "
        "주기만 하고 적합 여부는 판정하지 않는다(판정 기준이 정해지지 않았다)."
    )
    loaded, _reason = qte_ml.load(settings)
    if loaded is None:
        return QualityValue(basis=basis, note="학습한 모델이 없습니다(판정할 자료 없음).")
    meta = loaded.meta
    note = (
        f"판정 전. 학습 {meta.get('rows_train')}건 / 검증 {meta.get('rows_valid')}건으로 나눔, "
        f"검증 오차율(MAPE) {meta.get('mape_percent')}%"
    )
    return QualityValue(basis=basis, note=note)


@dataclass(frozen=True)
class QualityMetric:
    code: str
    name: str
    target_percent: Decimal | None
    reference: str
    value: QualityValue


def data_quality(db: Session, settings: Settings, profile: CompanyProfile) -> list[QualityMetric]:
    """회사 프로필의 데이터 유효성 목표마다 현재 값을 계산한다(프로필에 없으면 빈 목록)."""
    calculators = {
        "accuracy": lambda: accuracy(db),
        "consistency": lambda: consistency(db, profile),
        "linkage": lambda: linkage(db),
        "time_sync": lambda: time_sync(db, profile),
        "ai_fitness": lambda: ai_fitness(settings),
    }
    metrics = []
    for target in profile.data_quality_targets:
        calculate = calculators.get(target.code)
        value = (
            calculate()
            if calculate is not None
            else QualityValue(note="이 항목의 계산식이 없습니다.")
        )
        metrics.append(
            QualityMetric(target.code, target.name, target.target_percent, target.reference, value)
        )
    return metrics
