"""가상 데이터 생성기: 수주 → 입고 → 공정 → 검사 → 출하 → 클레임이 같은 번호로 이어진다.

주문 설계·제작(수주 1건 = 제작 1건)용이다. 값은 모두 가상(synthetic)이고 고정 시드로 같은 결과다.
회사별 값(공정별 일수, 제품, 자재)은 회사 폴더의 시나리오(app/companies/<회사>/eto_scenario.py),
공정·검사 종류·클레임 유형은 회사 프로필에서 받는다. 이 파일에는 회사별 값이 없다.

기준일(anchor)까지 일어난 일만 만든다: 기준일 뒤의 공정·출하는 만들지 않으므로 최근 수주는
"진행 중"으로 남는다. 일부 건은 시각을 일부러 비운다(리드타임 계산에서 빠지는 건).

개발 DB에 넣기(가상 데이터 환경에서만):
  docker compose exec backend python -m simulator.eto [--count 80]
"""

import argparse
import importlib
import random
import sys
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

SEED = 20261122
DEFAULT_COUNT = 80
ORDER_SPACING_DAYS = 3
KEY_PREFIX = "V"  # 가상 데이터의 번호 앞 글자

# 거래처 이름: 실제처럼 보이게 지어낸 이름이다.
# (2026-12-23 PM 결정 — 화면에 "가상"을 표시하지 않는다)
# 실제 회사를 가리키지 않는다. 받은 실제 자료의 거래처 이름과 겹치지 않는지 확인했다(결정 기록).
# 생성기 자료인지는 이름이 아니라 번호의 접두어(KEY_PREFIX)와 행의 data_source로 구분한다.
CUSTOMER_NAMES = (
    "해담산업",
    "누리온이엔지",
    "가온테크",
    "다솜엔지니어링",
    "미르산업개발",
    "새벽정공",
)
SUPPLIER_NAMES = ("보람스틸", "한결금속", "늘찬철강", "아람특수강")
VENDOR_NAMES = ("다온정밀", "예솔테크")
INSPECTOR_NAME = "품질관리팀"


@dataclass(frozen=True)
class Stage:
    process_code: str
    days: Decimal
    # 이 공정이 끝날 때 남기는 검사 종류(회사 프로필의 검사 코드). 없으면 None
    inspection: str | None = None


@dataclass(frozen=True)
class Scenario:
    order_to_work_order_days: Decimal
    stages: tuple[Stage, ...]
    due_days: int
    products: tuple[tuple[str, str], ...]
    materials: tuple[tuple[str, str], ...]
    # 공정 일수를 흩뜨리는 배율 범위(난수 배율이라 정확한 수량이 아니다)
    span_low: float = 0.85
    span_high: float = 1.2
    # 지연 건의 비율과, 지연 건에서 가장 긴 공정에 곱하는 배율 범위
    delay_share: float = 0.2
    delay_low: float = 1.3
    delay_high: float = 1.6
    # 수주 사이의 간격(일). 기본값은 ORDER_SPACING_DAYS
    order_spacing_days: Decimal = Decimal(ORDER_SPACING_DAYS)
    # 추적 구조(회사 프로필의 work_orders_per_order, lots_per_work_order와 맞춘다).
    # 수주 1건의 작업지시 수(1 ~ 이 값), 작업지시 1건의 제품 LOT 수(1 ~ 이 값). 기본은 1:1:1.
    work_orders_max: int = 1
    lots_max: int = 1
    # 작업지시 1건의 계획 수량 범위(최소, 최대, 간격). None이면 수량을 넣지 않는다.
    quantity_range: tuple[int, int, int] | None = None
    # 제품 LOT이 여러 개인 건 가운데 마지막 LOT이 아직 출하 전(예정만)인 비율
    partial_ship_share: float = 0.0
    # 넣는 날(기준일)에 "납기 지남"으로 보일 진행 중 수주의 수. 진행 중인 수주 가운데 납기가 가장
    # 이른 것부터 이만큼의 납기를 기준일 며칠 전(2일, 5일, 8일 …)으로 당긴다. 0이면 당기지 않는다.
    # 출하가 끝난 건은 건드리지 않으므로 납기 준수율·리드타임 집계는 달라지지 않는다.
    late_open_orders: int = 0
    # 거치지 않는 공정: (제품 코드, 공정 코드). 회사 프로필의 process_routes와 맞춘다.
    skipped_stages: frozenset[tuple[str, str]] = frozenset()


LATE_FIRST_DAYS = 2
LATE_STEP_DAYS = 3
# "납기 지남"으로 고르지 않은 진행 중 수주의 납기는 적어도 기준일에서 이만큼 뒤로 둔다.
# 전날 밤에 넣은 자료를 다음 날이나 그다음 날 보여 줘도 납기 지난 건이 늘지 않게 한다.
OPEN_DUE_MARGIN_DAYS = 3


def _pull_due_dates(
    orders: "list[GenOrder]", anchor: date, count: int, final_process: str | None
) -> None:
    """진행 중인(시작했고 아직 출하 전인) 수주 가운데 count건만 "납기 지남"으로 만든다.

    진행 중인 작업지시가 적은 수주, 그 안에서 납기가 이른 수주부터 고른다(수주 1건 = 작업지시 1건인
    회사에서는 납기 순서 그대로다). 고르지 않은 진행 중 수주의 납기가 이미 지났거나 며칠 안이면
    기준일 뒤로 미룬다.
    난수를 쓰지 않는다(다른 값의 난수 순서가 달라지지 않는다). 같은 수주의 작업지시는 납기가 같다.
    """
    if count <= 0:
        return
    open_nos: dict[str, date] = {}
    open_works: dict[str, int] = {}
    partly_open: set[str] = set()
    for order in orders:
        # 화면이 끝난 건으로 보는 것(app.trace.order_finished)은 진행 중이 아니다
        if order.shipped_at is not None or any(
            p.process_code == final_process and p.ended_at for p in order.processes
        ):
            continue
        partly_open.add(order.order_no)
        if order.processes:
            open_nos.setdefault(order.order_no, order.due_date)
            open_works[order.order_no] = open_works.get(order.order_no, 0) + 1
    shipped_nos = {o.order_no for o in orders if o.shipped_at is not None}
    picked = sorted(
        (open_works[no], due, no) for no, due in open_nos.items() if no not in shipped_nos
    )[:count]
    dues = {
        order_no: anchor - timedelta(days=LATE_FIRST_DAYS + LATE_STEP_DAYS * index)
        for index, (_, _, order_no) in enumerate(picked)
    }
    earliest = anchor + timedelta(days=OPEN_DUE_MARGIN_DAYS)
    pushed = sorted(
        {o.order_no for o in orders if o.order_no in partly_open and o.due_date < earliest}
        - set(dues)
    )
    for index, order_no in enumerate(pushed):
        dues[order_no] = earliest + timedelta(days=index % LATE_STEP_DAYS)
    for order in orders:
        order.due_date = dues.get(order.order_no, order.due_date)


# 나눠 내는 출하의 남은 몫 가운데 예정일이 지난 것을 다시 잡을 때, 하루에 몇 건씩 두는가
PENDING_PER_DAY = 3


def _plan_pending_shipments(orders: "list[GenOrder]", anchor: date, count: int) -> None:
    """남은 몫(둘째 이후 LOT)의 출하 예정이 지난 것은 count건만 둔다.

    나머지는 오늘부터 차례로 잡는다.

    첫 몫이 이미 나간 건이라 "납기 지남"에는 세지 않지만, 첫 화면의 "오늘 나갈 것"에 지난 예정으로
    쌓인다. 납기는 바꾸지 않고 그 출하의 예정일만 정한다.
    """
    if count <= 0:
        return
    late = [
        (order.due_date, more.shipment_no, more)
        for order in orders
        for more in order.more_shipments
        if more.shipped_at is None and order.shipped_at is not None and order.due_date < anchor
    ]
    for index, (_, _, more) in enumerate(sorted(late, key=lambda row: row[:2])):
        if index < count:
            more.planned_on = anchor - timedelta(days=index + 1)
        else:
            more.planned_on = anchor + timedelta(days=(index - count) // PENDING_PER_DAY)


@dataclass
class GenLot:
    lot_no: str
    received_on: date
    supplier_code: str
    material_grade: str
    spec: str
    weight_kg: Decimal
    unit_price: Decimal
    mill_cert_no: str
    inspection: str | None  # 검사 종류 코드
    result: str | None
    inspected_at: datetime | None


@dataclass
class GenPlan:
    """입고 예정 한 줄(발주한 자재가 들어오기로 한 날). 아직 들어오지 않은 것만 만든다."""

    plan_no: str
    expected_on: date
    supplier_code: str
    material_grade: str
    spec: str
    weight_kg: Decimal


@dataclass
class GenProcess:
    process_code: str
    started_at: datetime | None
    ended_at: datetime | None
    is_outsourced: bool
    vendor_code: str | None


@dataclass
class GenInspection:
    inspection_type: str
    result: str
    inspected_at: datetime


@dataclass
class GenShipment:
    """작업지시 1건의 둘째 이후 제품 LOT(첫 LOT은 GenOrder의 shipment_no·product_lot_no)."""

    shipment_no: str
    product_lot_no: str
    shipped_at: datetime | None
    quantity: Decimal | None
    # 출하 예정일. 비어 있으면 그 작업지시의 납기
    planned_on: date | None = None


@dataclass
class GenOrder:
    """만드는 일 한 건(작업지시 하나). 수주 1건에 여러 건이면 order_no가 같고 순번이 다르다."""

    order_no: str
    customer_code: str
    model_code: str
    product_name: str
    drawing_no: str
    quote_no: str
    order_confirmed_at: datetime | None
    due_date: date
    work_order_no: str | None
    work_order_confirmed_at: datetime | None
    lot_nos: list[str] = field(default_factory=list)
    processes: list[GenProcess] = field(default_factory=list)
    inspections: list[GenInspection] = field(default_factory=list)
    shipment_no: str | None = None
    product_lot_no: str | None = None
    shipped_at: datetime | None = None
    claim_no: str | None = None
    claim_received_on: date | None = None
    claim_type: str | None = None
    claim_cause_process: str | None = None
    # 양산형: 수주 안의 순번, 계획 수량, 첫 제품 LOT의 수량, 둘째 이후 제품 LOT
    work_order_seq: int = 1
    planned_quantity: Decimal | None = None
    quantity: Decimal | None = None
    more_shipments: list[GenShipment] = field(default_factory=list)


@dataclass
class EtoData:
    # (코드, 이름, 구분)
    partners: list[tuple[str, str, str]]
    lots: list[GenLot]
    orders: list[GenOrder]
    plans: list[GenPlan] = field(default_factory=list)


# 입고 예정을 만드는 날(기준일에서 며칠 뒤). 음수는 지났는데 아직 들어오지 않은 것. 0은 오늘.
PLAN_DAY_OFFSETS = (-1, 0, 0, 0, 1, 2, 3)


def business_today(now: datetime | None = None) -> date:
    """화면이 "오늘"로 보는 날(업무 시간대의 날짜). 가상 자료의 기준일로 쓴다.

    UTC 날짜를 쓰면 업무 시간대의 새벽에 돌렸을 때 기준일이 하루 전이 되어, "오늘" 예정이
    화면에서는 모두 지난 예정으로 보인다.
    """
    from zoneinfo import ZoneInfo

    from app.trace import TIME_ZONE

    return (now or datetime.now(UTC)).astimezone(ZoneInfo(TIME_ZONE)).date()


def generate_plans(scenario: Scenario, *, anchor: date, seed: int = SEED) -> list[GenPlan]:
    """기준일 앞뒤의 입고 예정. 같은 (scenario, anchor, seed)이면 같은 결과.

    번호에 날짜가 들어가므로 날이 바뀌어 다시 돌리면 그날의 예정이 더해진다. 수주·입고를 만드는
    난수와는 따로 뽑는다(입고 예정을 더해도 있던 가상 자료의 값이 바뀌지 않는다).
    """
    rng = random.Random(seed + anchor.toordinal())  # noqa: S311 (가상 데이터, 보안 용도 아님)
    plans: list[GenPlan] = []
    counts: dict[date, int] = {}
    for offset in PLAN_DAY_OFFSETS:
        day = anchor + timedelta(days=offset)
        counts[day] = counts.get(day, 0) + 1
        grade, spec = rng.choice(scenario.materials)
        plans.append(
            GenPlan(
                plan_no=f"{KEY_PREFIX}PO-{day:%y%m%d}-{counts[day]:02d}",
                expected_on=day,
                supplier_code=f"{KEY_PREFIX}S-{rng.randrange(1, 5):02d}",
                material_grade=grade,
                spec=spec,
                weight_kg=Decimal(rng.randrange(120, 2400)),
            )
        )
    return plans


CUTOFF_TIME = time(9)  # UTC(업무 시간대로는 저녁 6시)


def last_cutoff(now: datetime) -> datetime:
    """이미 지난 가장 가까운 CUTOFF_TIME. 낮에 넣어도 앞날의 시각이 적힌 실적이 생기지 않게 한다."""
    cutoff = datetime.combine(now.astimezone(UTC).date(), CUTOFF_TIME, tzinfo=UTC)
    return cutoff if cutoff <= now else cutoff - timedelta(days=1)


def _span(rng: random.Random, days: Decimal, low: float, high: float) -> timedelta:
    return timedelta(minutes=int(float(days) * 24 * 60 * rng.uniform(low, high)))


def generate(
    scenario: Scenario,
    *,
    outsourced: frozenset[str],
    claim_types: tuple[str, ...],
    anchor: date,
    seed: int = SEED,
    count: int = DEFAULT_COUNT,
    until: datetime | None = None,
    final_process: str | None = None,
) -> EtoData:
    """같은 (scenario, anchor, seed, count, until)이면 같은 결과.

    until까지 일어난 일만 만든다. 주지 않으면 기준일의 CUTOFF_TIME까지다.
    final_process는 회사 프로필의 마지막 공정이다(이것이 끝난 건은 "납기 지남"으로 고르지 않는다).
    """
    rng = random.Random(seed)  # noqa: S311 (가상 데이터, 보안 용도 아님)
    now = until or datetime.combine(anchor, CUTOFF_TIME, tzinfo=UTC)
    year = anchor.strftime("%y")
    partners = (
        [(f"{KEY_PREFIX}C-{n:02d}", name, "고객사") for n, name in enumerate(CUSTOMER_NAMES, 1)]
        + [(f"{KEY_PREFIX}S-{n:02d}", name, "공급처") for n, name in enumerate(SUPPLIER_NAMES, 1)]
        + [(f"{KEY_PREFIX}O-{n:02d}", name, "외주처") for n, name in enumerate(VENDOR_NAMES, 1)]
    )
    longest = max(scenario.stages, key=lambda s: s.days).process_code
    incoming = next((s.inspection for s in scenario.stages if s.inspection), None)
    lots: list[GenLot] = []
    orders: list[GenOrder] = []

    def new_lot(received: datetime, result: str) -> GenLot:
        grade, spec = rng.choice(scenario.materials)
        lot = GenLot(
            lot_no=f"{KEY_PREFIX}RM-{received:%y%m%d}-{len(lots) + 1:03d}",
            received_on=received.date(),
            supplier_code=f"{KEY_PREFIX}S-{rng.randrange(1, 5):02d}",
            material_grade=grade,
            spec=spec,
            weight_kg=Decimal(rng.randrange(120, 2400)),
            unit_price=Decimal(rng.randrange(3200, 9800)),
            mill_cert_no=f"{KEY_PREFIX}MC-{rng.randrange(10000, 99999)}",
            inspection=incoming,
            result=result if incoming else None,
            inspected_at=received + timedelta(hours=4) if incoming else None,
        )
        lots.append(lot)
        return lot

    def work_orders() -> Iterator[tuple[int, str, GenOrder]]:
        """(수주 순번, 번호 꼬리, 만드는 일 한 건). 수주 1건에 작업지시가 1 ~ work_orders_max건.

        수주의 값(확정 시각·제품·고객)은 그 수주의 첫 건을 내놓을 때 뽑는다(난수 순서 고정).
        work_orders_max가 1이면 건수를 뽑지 않으므로 난수 순서가 1:1 때와 같다.
        """
        for index in range(count):
            number = index + 1
            confirmed = now - timedelta(
                days=(count - index) * float(scenario.order_spacing_days), hours=rng.randrange(8)
            )
            model_code, product_name = rng.choice(scenario.products)
            customer_code = f"{KEY_PREFIX}C-{rng.randrange(1, 7):02d}"
            total = 1
            if scenario.work_orders_max > 1:
                total = rng.randint(1, scenario.work_orders_max)
            for seq in range(1, total + 1):
                yield (
                    number,
                    "" if seq == 1 else f"-{seq}",
                    GenOrder(
                        order_no=f"{KEY_PREFIX}SO-{year}-{number:04d}",
                        customer_code=customer_code,
                        model_code=model_code,
                        product_name=product_name,
                        drawing_no=f"{KEY_PREFIX}DW-{year}-{number:04d}",
                        quote_no=f"{KEY_PREFIX}QT-{year}-{number:04d}",
                        order_confirmed_at=confirmed,
                        due_date=(confirmed + timedelta(days=scenario.due_days)).date(),
                        work_order_no=None,
                        work_order_confirmed_at=None,
                        work_order_seq=seq,
                    ),
                )

    for number, tail, order in work_orders():
        confirmed = order.order_confirmed_at
        assert confirmed is not None
        orders.append(order)
        if scenario.quantity_range is not None:
            low, high, step = scenario.quantity_range
            order.planned_quantity = Decimal(rng.randrange(low, high + 1, step))
        work_order_at = confirmed + _span(
            rng, scenario.order_to_work_order_days, scenario.span_low, scenario.span_high
        )
        if work_order_at > now:
            continue
        order.work_order_no = f"{KEY_PREFIX}WO-{year}-{number:04d}{tail}"
        order.work_order_confirmed_at = work_order_at

        # 원자재: 건마다 1~3 LOT. 넷 중 하나는 앞 건의 LOT을 함께 쓴다(영향 범위 추적용).
        received = work_order_at - timedelta(days=rng.randrange(1, 4))
        order.lot_nos = [new_lot(received, "pass").lot_no for _ in range(rng.randrange(1, 4))]
        previous = [o for o in orders[:-1] if o.lot_nos]
        if previous and rng.random() < 0.25:
            order.lot_nos.append(previous[-1].lot_nos[0])
        if number % 15 == 0:
            new_lot(received, "fail")  # 입고검사 불합격 LOT(쓰지 않는다)

        delayed = rng.random() < scenario.delay_share
        cursor = work_order_at
        finished = True
        for stage in scenario.stages:
            if (order.model_code, stage.process_code) in scenario.skipped_stages:
                continue
            if cursor > now:
                finished = False
                break
            span = _span(rng, stage.days, scenario.span_low, scenario.span_high)
            if delayed and stage.process_code == longest:
                span = _span(rng, stage.days, scenario.delay_low, scenario.delay_high)
            started, ended = cursor, cursor + span
            is_out = stage.process_code in outsourced
            process = GenProcess(
                stage.process_code,
                started,
                ended if ended <= now else None,
                is_out,
                f"{KEY_PREFIX}O-{rng.randrange(1, 3):02d}" if is_out else None,
            )
            order.processes.append(process)
            if process.ended_at is None:
                finished = False
                break
            if stage.inspection and stage.inspection != incoming:
                if rng.random() < 0.06:  # 불합격 뒤 하루 뒤 재검사 합격
                    order.inspections.append(GenInspection(stage.inspection, "fail", ended))
                    ended += timedelta(days=1)
                    process.ended_at = ended if ended <= now else None
                    if process.ended_at is None:
                        finished = False
                        break
                order.inspections.append(GenInspection(stage.inspection, "pass", ended))
            cursor = ended
        if not finished:
            continue
        order.shipment_no = f"{KEY_PREFIX}SH-{year}-{number:04d}{tail}"
        order.product_lot_no = f"{KEY_PREFIX}FG-{year}-{number:04d}{tail}"
        order.shipped_at = cursor
        order.quantity = order.planned_quantity
        if scenario.lots_max > 1:
            # 제품 LOT 여러 개: 계획 수량을 LOT 수로 나눈다(나머지는 마지막 LOT에).
            # 둘째 LOT부터는 몇 시간씩 뒤에 출하한다. 일부 건은 마지막 LOT이 아직 출하 전이다.
            lot_total = rng.randint(1, scenario.lots_max)
            pending_last = lot_total > 1 and rng.random() < scenario.partial_ship_share
            share = None
            if order.planned_quantity is not None:
                share = order.planned_quantity // lot_total
                order.quantity = share
            for lot_index in range(2, lot_total + 1):
                last = lot_index == lot_total
                shipped: datetime | None = cursor + timedelta(hours=3 * (lot_index - 1))
                if (last and pending_last) or (shipped is not None and shipped > now):
                    shipped = None
                quantity = share
                if share is not None and last and order.planned_quantity is not None:
                    quantity = order.planned_quantity - share * (lot_total - 1)
                order.more_shipments.append(
                    GenShipment(
                        shipment_no=f"{order.shipment_no}-L{lot_index}",
                        product_lot_no=f"{order.product_lot_no}-L{lot_index}",
                        shipped_at=shipped,
                        quantity=quantity,
                    )
                )
        if claim_types and rng.random() < 0.1:
            received_on = (cursor + timedelta(days=rng.randrange(10, 40))).date()
            if received_on <= anchor:
                order.claim_no = f"{KEY_PREFIX}CL-{year}-{number:04d}{tail}"
                order.claim_received_on = received_on
                order.claim_type = rng.choice(claim_types)
                order.claim_cause_process = rng.choice(
                    [None, *[s.process_code for s in scenario.stages]]
                )
        # 시각 누락 사례(리드타임 계산에서 빠지는 건)
        if number % 23 == 5:
            order.processes[-1].ended_at = None  # 마지막 공정 종료 시각 누락
        if number % 29 == 7:
            order.work_order_confirmed_at = None  # 작업지시 확정 시각 누락
        if number % 31 == 9:
            order.order_confirmed_at = None  # 수주 확정 시각 누락
    _pull_due_dates(orders, anchor, scenario.late_open_orders, final_process)
    _plan_pending_shipments(orders, anchor, scenario.late_open_orders)
    return EtoData(
        partners=partners,
        lots=lots,
        orders=orders,
        plans=generate_plans(scenario, anchor=anchor, seed=seed),
    )


def load_plans(db: Session, data: EtoData, data_source: str) -> int:
    """입고 예정을 넣고 넣은 줄 수를 돌려준다. 같은 번호가 이미 있으면 건너뛴다(덮어쓰지 않음)."""
    from app.models import Customer, InboundPlan

    names = {code: (name, kind) for code, name, kind in data.partners}
    existing = set(
        db.scalars(
            select(InboundPlan.plan_no).where(
                InboundPlan.plan_no.in_([p.plan_no for p in data.plans])
            )
        )
    )
    added = 0
    for plan in data.plans:
        if plan.plan_no in existing:
            continue
        supplier = db.scalars(
            select(Customer).where(Customer.customer_code == plan.supplier_code)
        ).one_or_none()
        if supplier is None:
            name, kind = names[plan.supplier_code]
            supplier = Customer(
                customer_code=plan.supplier_code,
                customer_name=name,
                partner_type=kind,
                data_source=data_source,
            )
            db.add(supplier)
            db.flush()
        db.add(
            InboundPlan(
                plan_no=plan.plan_no,
                expected_on=plan.expected_on,
                supplier_id=supplier.id,
                material_grade=plan.material_grade,
                spec=plan.spec,
                weight_kg=plan.weight_kg,
                data_source=data_source,
            )
        )
        added += 1
    db.flush()
    return added


def load(db: Session, data: EtoData, data_source: str) -> dict[str, int]:
    """생성 결과를 DB에 넣는다. 같은 수주번호가 이미 있으면 아무것도 하지 않는다(덮어쓰지 않음)."""
    from app.models import (
        Claim,
        Customer,
        Inspection,
        MaterialLot,
        MaterialUsage,
        ProcessResult,
        ProductionOrder,
        Shipment,
    )

    numbers = [o.order_no for o in data.orders]
    existing = db.scalars(
        select(ProductionOrder.order_no).where(ProductionOrder.order_no.in_(numbers))
    ).first()
    if existing is not None:
        return {"skipped": 1}
    partner_ids: dict[str, int] = {}
    for code, name, kind in data.partners:
        partner = db.scalars(select(Customer).where(Customer.customer_code == code)).one_or_none()
        if partner is None:
            partner = Customer(
                customer_code=code, customer_name=name, partner_type=kind, data_source=data_source
            )
            db.add(partner)
            db.flush()
        partner_ids[code] = partner.id
    lot_ids: dict[str, int] = {}
    counts = {"lots": 0, "orders": 0, "processes": 0, "inspections": 0, "shipments": 0, "claims": 0}
    for lot in data.lots:
        row = MaterialLot(
            lot_no=lot.lot_no,
            received_on=lot.received_on,
            supplier_id=partner_ids[lot.supplier_code],
            material_grade=lot.material_grade,
            spec=lot.spec,
            weight_kg=lot.weight_kg,
            unit_price=lot.unit_price,
            mill_cert_no=lot.mill_cert_no,
            data_source=data_source,
        )
        db.add(row)
        db.flush()
        lot_ids[lot.lot_no] = row.id
        counts["lots"] += 1
        if lot.inspection and lot.result and lot.inspected_at:
            db.add(
                Inspection(
                    inspection_type=lot.inspection,
                    material_lot_id=row.id,
                    result=lot.result,
                    inspected_at=lot.inspected_at,
                    inspector=INSPECTOR_NAME,
                )
            )
            counts["inspections"] += 1
    for order in data.orders:
        row_order = ProductionOrder(
            order_no=order.order_no,
            work_order_seq=order.work_order_seq,
            planned_quantity=order.planned_quantity,
            customer_id=partner_ids[order.customer_code],
            model_code=order.model_code,
            product_name=order.product_name,
            drawing_no=order.drawing_no,
            quote_no=order.quote_no,
            order_confirmed_at=order.order_confirmed_at,
            due_date=order.due_date,
            work_order_no=order.work_order_no,
            work_order_confirmed_at=order.work_order_confirmed_at,
            data_source=data_source,
        )
        db.add(row_order)
        db.flush()
        counts["orders"] += 1
        for lot_no in order.lot_nos:
            db.add(MaterialUsage(material_lot_id=lot_ids[lot_no], production_order_id=row_order.id))
        for process in order.processes:
            db.add(
                ProcessResult(
                    production_order_id=row_order.id,
                    process_code=process.process_code,
                    started_at=process.started_at,
                    ended_at=process.ended_at,
                    is_outsourced=process.is_outsourced,
                    vendor_id=partner_ids[process.vendor_code] if process.vendor_code else None,
                )
            )
            counts["processes"] += 1
        for inspection in order.inspections:
            db.add(
                Inspection(
                    inspection_type=inspection.inspection_type,
                    production_order_id=row_order.id,
                    result=inspection.result,
                    inspected_at=inspection.inspected_at,
                    inspector=INSPECTOR_NAME,
                )
            )
            counts["inspections"] += 1
        if order.shipment_no and order.product_lot_no:
            shipment = Shipment(
                shipment_no=order.shipment_no,
                product_lot_no=order.product_lot_no,
                production_order_id=row_order.id,
                quantity=order.quantity,
                planned_ship_date=order.due_date,
                shipped_at=order.shipped_at,
            )
            db.add(shipment)
            db.flush()
            counts["shipments"] += 1
            for more in order.more_shipments:
                db.add(
                    Shipment(
                        shipment_no=more.shipment_no,
                        product_lot_no=more.product_lot_no,
                        production_order_id=row_order.id,
                        quantity=more.quantity,
                        planned_ship_date=more.planned_on or order.due_date,
                        shipped_at=more.shipped_at,
                    )
                )
                counts["shipments"] += 1
            if order.claim_no and order.claim_received_on and order.claim_type:
                db.add(
                    Claim(
                        claim_no=order.claim_no,
                        shipment_id=shipment.id,
                        received_on=order.claim_received_on,
                        claim_type=order.claim_type,
                        description="고객 접수 내용 확인 중",
                        cause_process_code=order.claim_cause_process,
                    )
                )
                counts["claims"] += 1
    db.flush()
    return counts


def clear_generated(db: Session) -> dict[str, int]:
    """이 생성기가 넣은 건(번호가 가상 접두어로 시작)과 그에 이어진 행만 지운다.

    시나리오 값을 바꾼 뒤 다시 넣을 때 쓴다. 화면에서 등록한 원자재 LOT(다른 접두어)은 남는다.
    가상 제작 건에 화면에서 붙인 출하·검사·클레임은 그 제작 건과 함께 지워진다.
    """
    from sqlalchemy import delete, or_

    from app.models import (
        Claim,
        InboundPlan,
        Inspection,
        MaterialLot,
        MaterialUsage,
        ProcessResult,
        ProductionOrder,
        Shipment,
    )

    orders = select(ProductionOrder.id).where(ProductionOrder.order_no.like(f"{KEY_PREFIX}SO-%"))
    lots = select(MaterialLot.id).where(MaterialLot.lot_no.like(f"{KEY_PREFIX}RM-%"))
    shipments = select(Shipment.id).where(Shipment.production_order_id.in_(orders))
    steps = (
        ("plans", delete(InboundPlan).where(InboundPlan.plan_no.like(f"{KEY_PREFIX}PO-%"))),
        ("claims", delete(Claim).where(Claim.shipment_id.in_(shipments))),
        ("shipments", delete(Shipment).where(Shipment.production_order_id.in_(orders))),
        (
            "inspections",
            delete(Inspection).where(
                or_(
                    Inspection.production_order_id.in_(orders),
                    Inspection.material_lot_id.in_(lots),
                )
            ),
        ),
        ("processes", delete(ProcessResult).where(ProcessResult.production_order_id.in_(orders))),
        (
            "usages",
            delete(MaterialUsage).where(
                or_(
                    MaterialUsage.production_order_id.in_(orders),
                    MaterialUsage.material_lot_id.in_(lots),
                )
            ),
        ),
        ("lots", delete(MaterialLot).where(MaterialLot.id.in_(lots))),
        ("orders", delete(ProductionOrder).where(ProductionOrder.id.in_(orders))),
    )
    return {name: db.execute(statement).rowcount for name, statement in steps}  # type: ignore[attr-defined]


def main() -> int:
    from app.company import final_process_code, profile_for
    from app.config import get_settings
    from app.data_environment import DataEnvironmentMismatch, check_or_claim
    from app.db import get_engine

    parser = argparse.ArgumentParser()
    parser.add_argument("--count", type=int, default=DEFAULT_COUNT)
    parser.add_argument(
        "--replace",
        action="store_true",
        help="이 생성기가 전에 넣은 가상 건을 지우고 다시 넣는다(시나리오 값을 바꾼 뒤)",
    )
    args = parser.parse_args()
    settings = get_settings()
    if settings.data_kind != "synthetic":
        print("가상 데이터 환경(DATA_KIND=synthetic)에서만 실행합니다.", file=sys.stderr)
        return 2
    try:
        module = importlib.import_module(f"app.companies.{settings.company}.eto_scenario")
    except ModuleNotFoundError:
        print("이 회사에는 가상 데이터 시나리오가 없습니다.", file=sys.stderr)
        return 2
    profile = profile_for(settings)
    engine = get_engine()
    try:
        check_or_claim(engine, settings.company, settings.data_kind)
    except DataEnvironmentMismatch:
        print("DB 표식이 설정과 다릅니다. 넣지 않았습니다.", file=sys.stderr)
        return 2
    data = generate(
        module.SCENARIO,
        outsourced=frozenset(p.code for p in profile.standard_processes if p.outsourced),
        claim_types=tuple(profile.claim_types),
        anchor=business_today(),
        count=args.count,
        final_process=final_process_code(profile),
    )
    with Session(engine) as db, db.begin():
        if args.replace:
            print({"removed": clear_generated(db)})
        print(load(db, data, settings.data_kind))
        # 입고 예정은 날마다 더한다(수주가 이미 있어 위에서 건너뛴 날에도)
        print({"plans": load_plans(db, data, settings.data_kind)})
    return 0


if __name__ == "__main__":
    sys.exit(main())
