"""추적 메뉴 테스트 공통 도우미 (SHP-01~04, PRC-01, KPI-01). 데이터는 모두 synthetic(가상)이다."""

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from app.models import Customer, Inspection, ProductionOrder
from simulator.eto import EtoData, load
from tests.test_eto_simulator import make_data

NOW = datetime.now(UTC)


def seed_generated(engine: Engine, count: int = 80) -> EtoData:
    """가상 데이터 생성기 결과를 테스트 DB에 넣는다."""
    data = make_data(count=count)
    with Session(engine) as db, db.begin():
        load(db, data, "synthetic")
    return data


def make_order(engine: Engine, order_no: str = "VSO-T-0001", **fields: Any) -> int:
    """제작 건 1건(고객사가 없으면 만든다). 돌려주는 값은 제작 건 id."""
    with Session(engine) as db, db.begin():
        customer = db.query(Customer).filter_by(customer_code="VC-T1").one_or_none()
        if customer is None:
            customer = Customer(
                customer_code="VC-T1", customer_name="가상 고객사 T1", data_source="synthetic"
            )
            db.add(customer)
            db.flush()
        values: dict[str, Any] = {
            "product_name": "가상 탱크",
            "order_confirmed_at": NOW - timedelta(days=70),
            "work_order_confirmed_at": NOW - timedelta(days=65),
            "due_date": (NOW - timedelta(days=5)).date(),
            "data_source": "synthetic",
        }
        values.update(fields)
        order = ProductionOrder(order_no=order_no, customer_id=customer.id, **values)
        db.add(order)
        db.flush()
        return order.id


def add_inspection(
    engine: Engine,
    order_id: int,
    inspection_type: str,
    result: str = "pass",
    at: datetime | None = None,
) -> None:
    with Session(engine) as db, db.begin():
        db.add(
            Inspection(
                inspection_type=inspection_type,
                production_order_id=order_id,
                result=result,
                inspected_at=at or NOW - timedelta(days=8),
            )
        )


def scalar(engine: Engine, sql: str, **params: Any) -> Any:
    with engine.connect() as connection:
        return connection.execute(text(sql), params).scalar_one()
