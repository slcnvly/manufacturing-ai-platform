"""시연 자료(이 회사 전용): 현장 → 부재 목록 → 견적 → 작업지시(QTE-01, QTE-03, PRC-01).

simulator/demo_reset.py가 업무 자료를 비운 뒤 부른다. 이름과 값은 모두 지은 것이다.
- 해 볼 현장 4곳: 도면에서 읽은 부재 목록이 초안이다. 목록 확정 → 견적 → 작업지시를 직접 해 본다.
- 지난 현장 3곳: 부재 목록과 견적까지 확정했다. 새 견적의 추천값은 여기서 나온다. 그 가운데 한 곳은
  작업지시까지 만들어 현장 화면에서 절단 길이와 지시 수량이 보인다.
- 주문 한 건을 도면부터 출하까지 눌러 보는 시연(demo_files.py)이 쓰는 수주 품목·단가·코일 입고 예정과,
  같은 길로 이미 출하까지 끝난 예시 한 건(HUB-01, INB-01, SHP-01).
- 현황 그래프(DSH-02, DSH-04, KPI-01, KPI-02): 출하마다 줄 하나(규격·길이·수량), 불합격 검사의
  불량 내용, 늦게 나간 수주의 납기, 아무도 정하지 않은 KPI의 기준값·목표값. 모두 시연용 예시다.
설비 상태 자료(REQ-IOT)는 건드리지 않는다.
"""

import time
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import Engine, exists, func, select
from sqlalchemy.orm import Session

from app.company import final_process_code, profile_for
from app.config import Settings
from app.models import (
    InboundPlan,
    Inspection,
    Item,
    Location,
    MaterialLot,
    MemberSpec,
    ProductionOrder,
    Shipment,
    ShipmentLine,
)
from app.trace import local_date, order_finished
from simulator import estimate_history
from simulator.flow_api import Caller, FlowError, process_queued_jobs
from simulator.onetouch import demo_files, site_cad, site_flow
from simulator.onetouch.estimate_history import VALUES
from simulator.orders import CUSTOMERS

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
_C, _THIN, _TUBE = site_cad.CHANNEL, site_cad.CHANNEL_THIN, site_cad.TUBE


def _members(*rows: tuple[str, site_cad.MemberSpecText, int, int]) -> Any:
    return tuple(site_cad.SiteMember(*row) for row in rows)


# (현장 이름, 거래처, 도면에 적힌 부재). 같은 도면을 두 번 올릴 수 없으므로 부재가 모두 다르다
DRAFT_SITES = (
    (site_flow.SITE_NAME, CUSTOMERS[0][0], site_cad.DEMO_MEMBERS),
    (
        "가온 냉동창고 B동",
        CUSTOMERS[1][0],
        _members(
            ("G1", _C, 4800, 18),
            ("G2", _C, 3600, 10),
            ("P1", _TUBE, 3100, 12),
            ("P2", _TUBE, 2500, 12),
            ("B1", _THIN, 1720, 30),
        ),
    ),
    (
        "미르 농산물 집하장",
        CUSTOMERS[2][0],
        _members(
            ("G1", _C, 5600, 14),
            ("G2", _THIN, 4300, 20),
            ("G3", _THIN, 2900, 20),
            ("P1", _TUBE, 3500, 10),
            ("B1", _THIN, 1600, 36),
            ("B2", _THIN, 1450, 18),
        ),
    ),
    (
        "새벽 부품공장 증축",
        CUSTOMERS[0][0],
        _members(
            ("G1", _C, 6000, 16),
            ("G2", _C, 4450, 8),
            ("P1", _TUBE, 4000, 8),
            ("P2", _TUBE, 2850, 8),
            ("B1", _THIN, 1900, 24),
        ),
    ),
)
# 견적까지 확정한 지난 현장 가운데 작은 두 곳(큰 한 곳은 site_flow.run_large): 이름, 거래처, 줄.
# 운반비는 같은 거래처의 지난 견적에서만 추천되므로 거래처마다 한 곳씩 둔다
WORKED_SITE = "누리 정비동 신축"
PAST_SITES = (
    (WORKED_SITE, CUSTOMERS[0][0], (("G1", 0, 5100, 20), ("G2", 0, 3900, 12), ("P1", 2, 3200, 12))),
    ("한결 자재창고", CUSTOMERS[2][0], (("G1", 1, 4600, 24), ("P1", 2, 3000, 16))),
)
WORK_DUE_DAYS = 6


def _confirmed_site(
    api: Caller,
    name: str,
    customer_code: str,
    first_seen: date,
    rows: tuple[tuple[str, int, int, int], ...],
) -> None:
    _, site = api.call(
        "POST",
        "/qte/sites",
        {"customer_code": customer_code, "name": name, "first_seen_on": first_seen.isoformat()},
    )
    lines = [
        {
            "zone": "본동",
            "name": mark,
            "spec_code": site_flow.SPECS[spec][0],
            "length_mm": str(length),
            "quantity": str(quantity),
        }
        for mark, spec, length, quantity in rows
    ]
    _, made = api.call("POST", f"/qte/sites/{site['id']}/member-lists", {"lines": lines})
    api.call("POST", f"/qte/member-lists/{made['id']}/confirm")


def _work_orders(api: Caller, now: datetime) -> int:
    """작은 지난 현장 한 곳의 견적으로 작업지시를 만든다."""
    _, listing = api.call("GET", "/qte/estimates?status=confirmed")
    estimate = next((e for e in listing["items"] if e["title"] == WORKED_SITE), None)
    if estimate is None:
        raise FlowError("작업지시를 만들 견적이 없습니다.")
    body = {
        "order_confirmed_at": (now - timedelta(days=1)).isoformat(),
        "due_date": (now.date() + timedelta(days=WORK_DUE_DAYS)).isoformat(),
    }
    _, chain = api.call("POST", f"/flow/estimates/{estimate['id']}/work-orders", body)
    return len(chain["work_orders"])


def _walk_masters(api: Caller, engine: Engine, today: date) -> None:
    """주문 한 건을 눌러 보는 시연(demo_files.py)의 수주 품목, 적재 위치, 3.0t 단가, 코일 입고 예정."""
    with Session(engine) as db, db.begin():
        for code, name, unit in demo_files.ITEMS:
            if db.scalar(select(Item.id).where(Item.item_code == code)) is None:
                db.add(
                    Item(item_code=code, item_name=name, default_unit=unit, data_source="synthetic")
                )
        for code, name in demo_files.LOCATIONS:
            if db.scalar(select(Location.id).where(Location.location_code == code)) is None:
                db.add(
                    Location(
                        location_code=code,
                        location_name=name,
                        location_type="완제품",
                        data_source="synthetic",
                    )
                )
        supplier = db.scalar(
            select(MaterialLot.supplier_id).order_by(MaterialLot.id.desc()).limit(1)
        )
        if supplier is None:
            raise FlowError("입고 예정을 넣을 공급처가 없습니다.")
        for demo in demo_files.SETS:
            db.add(
                InboundPlan(
                    plan_no=demo.coil_lot,
                    expected_on=today,
                    supplier_id=supplier,
                    material_grade=demo_files.COIL_GRADE,
                    spec=demo_files.COIL_SPEC,
                    weight_kg=demo_files.COIL_KG,
                    remarks=demo.site,
                    data_source="synthetic",
                )
            )
    channel = site_flow.SPECS[0][0]
    _, rates = api.call("GET", "/qte/weight-rates")
    if not any(r["spec_code"] == channel and r["customer_code"] is None for r in rates["items"]):
        rate = {
            "spec_code": channel,
            "valid_from": "2026-01-01",
            "material_cost_per_kg": "1000",
            "processing_cost_per_kg": "300",
        }
        api.call("POST", "/qte/weight-rates", rate)


def _field_job(api: Caller, order_id: int, process: str, quantity: str, lot_no: str) -> None:
    """현장 화면의 작업 하나를 고르기부터 마감까지 한다(작업지시 전체 줄을 한 번에)."""
    body = {"production_order_id": order_id, "process_code": process}
    _, job = api.call("POST", "/field/jobs", body)
    url = f"/field/jobs/{job['id']}"
    if not job["materials"]:
        api.call("POST", f"{url}/materials", {"lot_no": lot_no})
    for check in job["checks"]:
        api.call("PUT", f"{url}/checks/{check['code']}", {"result": "ok"})
    api.call("POST", f"{url}/start")
    amounts = {"total_qty": quantity, "good_qty": quantity, "defect_qty": "0", "pending_qty": "0"}
    api.call("PUT", f"{url}/quantity", amounts)
    api.call("POST", f"{url}/stop")
    _, setup = api.call("GET", "/field/setup")
    places = setup["locations"] if process == setup["lot_process"] else []
    done = {"process_done": True, "location_id": places[0]["id"] if places else None}
    api.call("POST", f"{url}/close", done)


def finished_example(api: Caller, engine: Engine, settings: Settings, now: datetime) -> str:
    """도면부터 출하까지 끝난 주문 한 건. 발표 중에 막히면 이 건을 열어 이어서 설명한다."""
    demo = demo_files.EXAMPLE
    day = now.date() - timedelta(days=9)
    site_body = {
        "customer_code": demo_files.CUSTOMER_CODE,
        "name": demo.site,
        "first_seen_on": day.isoformat(),
    }
    _, site = api.call("POST", "/qte/sites", site_body)
    drawing = (demo.drawing_file, demo_files.drawing_bytes(demo), "application/octet-stream")
    api.call(
        "POST",
        f"/qte/sites/{site['id']}/drawings",
        files={"file": drawing},
        fields={"kind": "original"},
    )
    for _ in range(site_flow.WAIT_TRIES):
        process_queued_jobs(engine, settings)
        _, lists = api.call("GET", f"/qte/sites/{site['id']}/member-lists")
        if lists["items"]:
            break
        time.sleep(site_flow.WAIT_SECONDS)
    if not lists["items"] or lists["items"][0]["line_count"] != len(demo.members):
        raise FlowError("출하까지 끝난 예시의 도면을 읽지 못했습니다.")
    list_id = lists["items"][0]["id"]
    api.call("POST", f"/qte/member-lists/{list_id}/confirm")
    source = {"source_type": "member_list", "source_id": list_id, "quote_date": day.isoformat()}
    _, estimate = api.call("POST", "/qte/estimates", source)
    url = f"/qte/estimates/{estimate['id']}"
    api.call("PATCH", url, {"validity": demo_files.VALIDITY})
    api.call("POST", f"{url}/accept-estimated")
    api.call("POST", f"{url}/confirm")
    due = now.date() + timedelta(days=2)
    _, batch = api.call(
        "POST",
        "/hub/order-imports",
        files={"file": (demo.order_file, demo_files.order_bytes(demo, day, due), XLSX)},
        fields={"data_source": settings.data_kind},
    )
    api.call("POST", f"/hub/order-imports/{batch['id']}/confirm")
    work = {
        "order_confirmed_at": (now - timedelta(days=9)).isoformat(),
        "due_date": due.isoformat(),
        "planned_ship_date": now.date().isoformat(),
        "sales_order_no": demo.order_no,
    }
    _, chain = api.call("POST", f"/flow/estimates/{estimate['id']}/work-orders", work)
    _, suppliers = api.call("GET", "/inb/suppliers")
    lot = {
        "lot_no": demo.coil_lot,
        "received_on": now.date().isoformat(),
        "supplier_id": suppliers[0]["id"],
        "material_grade": demo_files.COIL_GRADE,
        "spec": demo_files.COIL_SPEC,
        "weight_kg": demo_files.COIL_KG,
    }
    api.call("POST", "/inb/material-lots", lot)

    def inspect(kind: str, target: str) -> None:
        body = {
            "inspection_type": kind,
            "target_no": target,
            "result": "pass",
            "inspected_at": datetime.now(UTC).isoformat(),
        }
        api.call("POST", "/shp/inspections", body)

    types = profile_for(settings).inspection_types
    for kind in types:
        if kind.target == "material_lot":
            inspect(kind.code, demo.coil_lot)
    screens = profile_for(settings).field_screens
    assert screens is not None
    for order in chain["work_orders"]:
        drawing_body = {"drawing_no": demo.drawing_no, "revision": demo_files.REVISION}
        api.call("POST", f"/field/orders/{order['id']}/drawing", drawing_body)
        for process in (screens.default_process, screens.lot_process):
            _field_job(api, order["id"], process, order["planned_quantity"], demo.coil_lot)
        for kind in types:
            if kind.target == "production_order" and kind.required_for_shipment:
                inspect(kind.code, order["work_order_no"])
    _, chain = api.call("GET", f"/flow/estimates/{estimate['id']}/chain")
    for shipment in chain["shipments"]:
        shipped = {
            "planned_ship_date": shipment["planned_ship_date"],
            "shipped_at": datetime.now(UTC).isoformat(),
            "remarks": None,
        }
        api.call("PATCH", f"/shp/shipments/{shipment['id']}", shipped)
    return f"출하까지 끝난 예시 {demo.order_no}({demo.site}) 출하 {len(chain['shipments'])}건"


# 불합격 검사에 적을 내용(검사 종류 → 앞에서부터 돌려 쓴다). 앞의 말이 불량 유형이 된다
DEFECTS: dict[str, tuple[str, ...]] = {
    "incoming": ("표면 녹: 코일 바깥쪽", "두께 벗어남: 코일 끝부분"),
    "vision": (
        "치수 벗어남: 길이",
        "타공 위치 어긋남: 첫 구멍",
        "치수 벗어남: 폭",
        "표면 흠집: 옆면",
        "치수 벗어남: 길이",
        "타공 위치 어긋남: 끝 구멍",
        "휨: 가운데",
    ),
    "weight": ("중량 미달", "중량 초과", "중량 미달"),
}
# 늦게 나간 수주가 납기를 며칠 넘겼나(앞에서부터 돌려 쓴다).
# 수주일보다 앞선 납기가 되지 않게 짧게 둔다
LATE_DAYS = (1, 2, 4, 1, 3)
# 품목 코드 → 출하 줄의 규격. 각관만 각관 규격이고 나머지는 얇은 C형강 규격이다
_TUBE_ITEM = "각관"
# KPI 묶음·방향 → (기준값, 목표값). 시연용 예시이고 정해진 값이 아니다
EXAMPLE_TARGETS = {
    ("lead_time", "lower"): ("240", "168"),
    ("delivery", "higher"): ("80", "95"),
    ("quality", "lower"): ("8", "3"),
    ("quality", "higher"): ("90", "97"),
}


def _spread_due_dates(db: Session, final: str | None, today: date) -> None:
    """납기를 고르게 흩는다(DSH-04의 납기 차이 분포).

    - 다 나간 수주 여섯 건에 하나는 납기를 며칠 앞당겨 늦게 나간 것으로 둔다.
    - 다 만들어 출하만 남은 건은 지난 납기를 앞으로 옮긴다. 만드는 중인 건은 건드리지 않는다
      (첫 화면의 "납기 지난 수주"는 그대로 남는다).
    """
    pending = exists().where(
        Shipment.production_order_id == ProductionOrder.id, Shipment.shipped_at.is_(None)
    )
    waiting = db.scalars(
        select(ProductionOrder)
        .where(ProductionOrder.due_date < today, order_finished(final), pending)
        .order_by(ProductionOrder.order_no, ProductionOrder.id)
    )
    for index, order in enumerate(waiting):
        order.due_date = today + timedelta(days=1 + index % 5)
    shipped: dict[str, list[ProductionOrder]] = {}
    last: dict[str, date] = {}
    rows = db.execute(
        select(ProductionOrder, func.max(local_date(Shipment.shipped_at)))
        .join(Shipment, Shipment.production_order_id == ProductionOrder.id)
        .group_by(ProductionOrder.id)
        .having(func.count() == func.count(Shipment.shipped_at))
        .order_by(ProductionOrder.order_no, ProductionOrder.id)
    )
    for order, shipped_on in rows:
        shipped.setdefault(order.order_no, []).append(order)
        last[order.order_no] = max(last.get(order.order_no, shipped_on), shipped_on)
    for index, order_no in enumerate(list(shipped)[::6]):
        for order in shipped[order_no]:
            order.due_date = last[order_no] - timedelta(days=LATE_DAYS[index % len(LATE_DAYS)])


def _chart_material(api: Caller, engine: Engine, final: str | None, today: date) -> None:
    """현황 그래프가 쓰는 자료. 번호 순서로 골라 몇 번 넣어도 같다."""
    with Session(engine) as db, db.begin():
        specs = {
            code: db.scalars(select(MemberSpec.id).where(MemberSpec.spec_code == code)).one()
            for code in (site_flow.SPECS[1][0], site_flow.SPECS[2][0])
        }
        thin, tube = specs[site_flow.SPECS[1][0]], specs[site_flow.SPECS[2][0]]
        found = db.execute(
            select(Shipment, ProductionOrder.product_name)
            .join(ProductionOrder, ProductionOrder.id == Shipment.production_order_id)
            .where(
                Shipment.quantity.is_not(None),
                ~exists().where(ShipmentLine.shipment_id == Shipment.id),
            )
            .order_by(Shipment.shipment_no)
        )
        for index, (shipment, product) in enumerate(found.all()):
            db.add(
                ShipmentLine(
                    shipment_id=shipment.id,
                    line_no=1,
                    name=product,
                    spec_id=tube if _TUBE_ITEM in product else thin,
                    length_mm=400 + 100 * (index * 7 % 9),
                    quantity=shipment.quantity,
                )
            )
        _spread_due_dates(db, final, today)
        for kind, texts in DEFECTS.items():
            fails = db.scalars(
                select(Inspection)
                .where(
                    Inspection.inspection_type == kind,
                    Inspection.result == "fail",
                    Inspection.details.is_(None),
                )
                .order_by(Inspection.inspected_at, Inspection.id)
            )
            for index, inspection in enumerate(fails):
                inspection.details = texts[index % len(texts)]
    # 사람이 정한 값이 있는 KPI는 건드리지 않는다
    for item in api.call("GET", "/kpi/targets")[1]["items"]:
        values = EXAMPLE_TARGETS.get((item["group"], item["direction"]))
        if values and item["baseline"] is None and item["target"] is None:
            body = {"baseline": values[0], "target": values[1], "note": "시연용 예시"}
            api.call("PUT", f"/kpi/targets/{item['code']}", body)


def fill(api: Caller, engine: Engine, settings: Settings, now: datetime) -> list[str]:
    today = now.date()
    _, specs = api.call("GET", "/qte/member-specs")
    if not any(spec["spec_code"] == site_flow.QUOTE_SPEC for spec in specs["items"]):
        site_flow.seed_masters(api)
    _chart_material(api, engine, final_process_code(profile_for(settings)), today)
    past = today - timedelta(days=120)
    for name, customer_code, rows in PAST_SITES:
        _confirmed_site(api, name, customer_code, past, rows)
    site_flow.run_large(api, past)
    lines = estimate_history.run(api, VALUES, today, count=len(PAST_SITES) + 1)
    lines.append(f"작업지시 {_work_orders(api, now)}건({WORKED_SITE})")
    _walk_masters(api, engine, today)
    lines.append(finished_example(api, engine, settings, now))
    for index, (name, customer_code, members) in enumerate(DRAFT_SITES):
        seen = today - timedelta(days=9 - 2 * index)
        lines.append(
            site_flow.draft_site(
                api,
                lambda: process_queued_jobs(engine, settings),
                name,
                customer_code,
                seen,
                members,
            )
        )
    return lines
