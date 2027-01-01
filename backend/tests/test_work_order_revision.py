"""작업지시서 새 판과 다발번호 테스트 (PRC-01, QTE-03, SHP-01). 값은 모두 지어낸 값이다.

- 정상 경로: 견적이 바뀌면 아직 만들지 않은 작업지시는 줄이 바뀌고 판이 오르며 앞 판이 남는다,
  만들기 시작한 작업지시는 그대로 두고 늘어난 물량만 새 작업지시가 된다, 빠진 번호는 다시 쓰지
  않는다, 다발번호를 확인한다.
- 실패 경로: 바뀐 것이 없으면 409, 미리 본 뒤 견적이 또 바뀌면 409, 부재 목록이 확정 전이면 409,
  다른 출하의 다발·없는 다발, 출하한 뒤의 확인 409, 권한 없는 역할 403, 이 구조가 아닌 회사 404.
"""

import dataclasses
from collections.abc import Callable, Iterator
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select, update
from sqlalchemy.orm import Session

from app import qte_site_api
from app.company import profile_for
from app.config import Settings
from app.models import (
    Customer,
    MemberList,
    MemberListLine,
    MemberSpec,
    ProductionOrder,
    Shipment,
    ShipmentLine,
    Site,
    SiteQuote,
    User,
    WorkOrderLine,
    WorkOrderRevision,
)
from app.numbering import bundle_number
from tests.helpers import CSRF, audit_rows
from tests.order_helpers import admin_client, override_settings, role_client

MakeClient = Callable[[], TestClient]
D = Decimal
KIND = "synthetic"
# (구역, 이름, 규격, 길이, 수량)
Line = tuple[str | None, str, str, int, int]


@pytest.fixture(autouse=True)
def site_company(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """테스트 회사에 현장 단위 견적 구조가 있는 것처럼 연다(이 파일 안에서만)."""

    def with_sites(settings: Settings) -> Any:
        return dataclasses.replace(
            profile_for(settings), weight_quote_module="tests.company_fixtures.testco.estimate"
        )

    monkeypatch.setattr(qte_site_api, "profile_for", with_sites)
    with override_settings(company="testco"):
        yield


def _site(engine: Engine) -> int:
    with Session(engine) as db, db.begin():
        user = db.scalar(select(User.id).limit(1))
        assert user is not None
        customer = Customer(customer_code="C-1", customer_name="시험 거래처", data_source=KIND)
        db.add(customer)
        for code in ("S1", "S2", "S3"):
            db.add(
                MemberSpec(
                    spec_code=code,
                    shape="square_tube",
                    height=D(100),
                    width=D(50),
                    thickness=D(code[1]),
                    data_source=KIND,
                    created_by=user,
                )
            )
        db.flush()
        site = Site(
            site_no="C-1-001",
            customer_id=customer.id,
            name="시험 현장",
            first_seen_on=date(2026, 12, 1),
            data_source=KIND,
            created_by=user,
        )
        db.add(site)
        db.flush()
        return site.id


def _quote(
    engine: Engine, site_id: int, revision: int, lines: list[Line], state: str = "confirmed"
) -> int:
    """부재 목록과 그것을 쓰는 최종 견적 한 판."""
    with Session(engine) as db, db.begin():
        user = db.scalar(select(User.id).limit(1))
        assert user is not None
        specs = {s.spec_code: s.id for s in db.scalars(select(MemberSpec))}
        members = MemberList(
            site_id=site_id, source="manual", status=state, data_source=KIND, created_by=user
        )
        db.add(members)
        db.flush()
        for number, (zone, name, spec, length, quantity) in enumerate(lines, start=1):
            db.add(
                MemberListLine(
                    list_id=members.id,
                    line_no=number,
                    zone=zone,
                    name=name,
                    spec_id=specs[spec],
                    length_mm=D(length),
                    quantity=D(quantity),
                )
            )
        db.execute(update(SiteQuote).where(SiteQuote.site_id == site_id).values(is_final=False))
        quote = SiteQuote(
            site_id=site_id,
            revision=revision,
            quote_date=date(2026, 12, 2),
            member_list_id=members.id,
            is_complete=True,
            is_final=True,
            data_source=KIND,
            created_by=user,
        )
        db.add(quote)
        db.flush()
        return quote.id


def _make(client: TestClient, quote_id: int) -> dict[str, Any]:
    response = client.post(
        f"/prc/site-quotes/{quote_id}/work-orders",
        json={"order_confirmed_at": datetime(2026, 12, 3, tzinfo=UTC).isoformat()},
        headers=CSRF,
    )
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


def _preview(client: TestClient, site_id: int) -> dict[str, Any]:
    response = client.get(f"/prc/sites/{site_id}/work-orders/revision")
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def _apply(client: TestClient, site_id: int, final: str) -> Any:
    return client.post(
        f"/prc/sites/{site_id}/work-orders/revision", json={"final": final}, headers=CSRF
    )


def _shape(body: dict[str, Any]) -> list[tuple[Any, ...]]:
    return [
        (
            o["zone"],
            o["spec_code"],
            o["revision"],
            [(x["name"], D(x["quantity"])) for x in o["lines"]],
        )
        for o in body["items"]
    ]


FIRST: list[Line] = [
    ("1층", "A", "S1", 2000, 10),
    ("1층", "B", "S1", 3000, 5),
    ("2층", "A", "S2", 2000, 4),
]


def test_prc01_waiting_orders_get_new_revision(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """PRC-01: 만들기 전이면 줄을 바꾸고 판을 올린다. 빠진 작업지시는 기록으로만 남는다."""
    admin = admin_client(make_client, test_engine)
    site = _site(test_engine)
    made = _make(admin, _quote(test_engine, site, 1, FIRST))
    numbers = [o["work_order_no"] for o in made["items"]]
    assert not made["quote_revised"] and not _preview(admin, site)["needed"]
    assert _apply(admin, site, "C-1-001-1판").status_code == 409

    # 2판: 1층의 B가 늘고, 2층이 없어지고, 3층이 생겼다
    _quote(
        test_engine,
        site,
        2,
        [("1층", "A", "S1", 2000, 10), ("1층", "B", "S1", 3000, 8), ("3층", "C", "S3", 1000, 2)],
    )
    listed = admin.get(f"/prc/sites/{site}/work-orders").json()
    assert listed["quote_revised"]
    assert (listed["made_from_revision"], listed["final_revision"]) == (1, 2)
    plan = _preview(admin, site)
    assert plan["needed"] and (plan["made_from"], plan["final"]) == ("C-1-001-1판", "C-1-001-2판")
    assert [(s["kind"], s["zone"]) for s in plan["steps"]] == [
        ("changed", "1층"),
        ("dropped", "2층"),
        ("new", "3층"),
    ]
    assert plan["warnings"] == []
    # 미리 보기는 아무것도 바꾸지 않는다
    assert _shape(admin.get(f"/prc/sites/{site}/work-orders").json()) == _shape(made)

    response = _apply(admin, site, plan["final"])
    assert response.status_code == 200, response.text
    after = response.json()
    assert _shape(after) == [
        ("1층", "S1", 2, [("A", D(10)), ("B", D(8))]),
        ("3층", "S3", 1, [("C", D(2))]),
    ]
    assert not after["quote_revised"] and D(after["items"][0]["planned_quantity"]) == 18
    # 번호는 그대로이고, 빠진 작업지시의 번호와 순번은 다시 쓰지 않는다
    assert after["items"][0]["work_order_no"] == numbers[0]
    assert after["items"][1]["work_order_no"] not in numbers
    assert after["items"][1]["work_order_seq"] == 3

    history = admin.get(f"/prc/sites/{site}/work-orders/history").json()["items"]
    assert [(h["work_order_no"], h["status"], h["revision"]) for h in history] == [
        (numbers[1], "dropped", 1),
        (numbers[0], "changed", 1),
    ]
    with Session(test_engine) as db:
        kept = db.scalars(
            select(WorkOrderRevision).where(WorkOrderRevision.status == "changed")
        ).one()
        assert [(x["name"], D(x["quantity"])) for x in kept.lines] == [("A", D(10)), ("B", D(5))]
    logged = audit_rows(test_engine, "site_work_orders.revised")
    assert len(logged) == 1
    assert _apply(admin, site, plan["final"]).status_code == 409


def test_prc01_started_orders_stay_and_only_extra_is_added(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """PRC-01: 만들기 시작한 건은 손대지 않는다. 늘어난 만큼만 따로 만들고 줄어든 것은 알린다."""
    admin = admin_client(make_client, test_engine)
    site = _site(test_engine)
    made = _make(admin, _quote(test_engine, site, 1, FIRST))
    first, second = made["items"]
    # 1층은 출하 기록으로, 2층은 줄의 "만들었음"으로 시작한 것을 안다
    with Session(test_engine) as db, db.begin():
        db.add(Shipment(shipment_no="S-1", product_lot_no="L-1", production_order_id=first["id"]))
        db.execute(
            update(WorkOrderLine)
            .where(WorkOrderLine.production_order_id == second["id"])
            .values(is_produced=True)
        )
    _quote(
        test_engine,
        site,
        2,
        [("1층", "A", "S1", 2000, 12), ("1층", "B", "S1", 3000, 5), ("2층", "A", "S2", 2000, 1)],
    )
    plan = _preview(admin, site)
    assert [(s["kind"], s["zone"], s["after_quantity"]) for s in plan["steps"]] == [
        ("started", "1층", "15"),
        ("extra", "1층", "2"),
        ("short", "2층", "1"),
    ]
    after = _apply(admin, site, plan["final"]).json()
    assert _shape(after) == [
        ("1층", "S1", 1, [("A", D(10)), ("B", D(5))]),
        ("2층", "S2", 1, [("A", D(4))]),
        ("1층", "S1", 1, [("A", D(2))]),
    ]
    assert not after["quote_revised"]

    # 다시 바뀌어도 이미 더 만든 물량을 또 만들지 않는다: 아직 시작하지 않은 추가분만 바뀐다
    _quote(
        test_engine,
        site,
        3,
        [("1층", "A", "S1", 2000, 13), ("1층", "B", "S1", 3000, 5), ("2층", "A", "S2", 2000, 4)],
    )
    plan = _preview(admin, site)
    kinds = [(s["kind"], s["zone"]) for s in plan["steps"]]
    assert kinds == [("started", "1층"), ("changed", "1층"), ("started", "2층")]
    after = _apply(admin, site, plan["final"]).json()
    assert _shape(after)[2] == ("1층", "S1", 2, [("A", D(3))])


def test_prc01_revision_is_refused_when_unsafe(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """PRC-01: 미리 본 견적이 바뀌었거나 부재 목록이 확정 전이면 바꾸지 않는다."""
    admin = admin_client(make_client, test_engine)
    site = _site(test_engine)
    assert _preview(admin, site)["blocked"] == "이 현장에는 바꿀 작업지시가 없습니다."
    made = _make(admin, _quote(test_engine, site, 1, FIRST))
    _quote(test_engine, site, 2, FIRST[:1])
    seen = _preview(admin, site)["final"]
    _quote(test_engine, site, 3, FIRST[:2], state="draft")
    plan = _preview(admin, site)
    assert plan["needed"] and "확정" in plan["blocked"] and plan["steps"] == []
    assert _apply(admin, site, "C-1-001-3판").status_code == 409
    _quote(test_engine, site, 4, FIRST[:2])
    late = _apply(admin, site, seen)
    assert late.status_code == 409 and "그 사이에" in late.json()["detail"]
    assert _shape(admin.get(f"/prc/sites/{site}/work-orders").json()) == _shape(made)
    # 따로 낸 견적이면 앞 물량이 빠질 수 있다고 알린다
    with Session(test_engine) as db, db.begin():
        db.execute(update(ProductionOrder).values(quote_no="QT-9-1판"))
    assert "추가 물량" in _preview(admin, site)["warnings"][0]

    viewer = role_client(make_client, test_engine, "viewer1", "viewer")
    assert _apply(viewer, site, "C-1-001-4판").status_code == 403


def test_prc01_revision_needs_site_company(
    make_client: MakeClient, test_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PRC-01: 현장 단위 견적 구조를 쓰지 않는 회사에는 없는 기능이다."""
    admin = admin_client(make_client, test_engine)
    site = _site(test_engine)
    monkeypatch.setattr(qte_site_api, "profile_for", profile_for)
    assert admin.get(f"/prc/sites/{site}/work-orders/revision").status_code == 404
    assert _apply(admin, site, "x").status_code == 404


def test_shp01_bundle_number_and_check(make_client: MakeClient, test_engine: Engine) -> None:
    """SHP-01: 다발번호는 작업지시번호를 따르고, 실을 때 그 출하의 것인지 확인한다."""
    admin = admin_client(make_client, test_engine)
    site = _site(test_engine)
    first, second = _make(admin, _quote(test_engine, site, 1, FIRST))["items"]
    ids = []
    with Session(test_engine) as db, db.begin():
        for number, item in enumerate((first, second), start=1):
            order = db.get_one(ProductionOrder, item["id"])
            shipment = Shipment(
                shipment_no=f"S-{number}",
                product_lot_no=f"L-{number}",
                production_order_id=order.id,
            )
            db.add(shipment)
            db.flush()
            ids.append(shipment.id)
            # 사람이 적은 번호는 한 번만 쓰고, 그다음은 이어서 매긴다
            for line_no, wanted in enumerate(
                (None, f"손으로-{number}", f"손으로-{number}"), start=1
            ):
                db.add(
                    ShipmentLine(
                        shipment_id=shipment.id,
                        line_no=line_no,
                        name="A",
                        length_mm=D(2000),
                        quantity=D(1),
                        bundle_no=bundle_number(db, order, wanted),
                    )
                )
    head = first["work_order_no"]
    labels = admin.get(f"/shp/shipments/{ids[0]}/labels").json()
    assert [x["bundle_no"] for x in labels["lines"]] == [f"{head}-01", "손으로-1", f"{head}-02"]
    assert labels["site_name"] == "시험 현장" and labels["work_order_no"] == head

    def check(number: str, shipment: int = ids[0]) -> Any:
        return admin.post(
            f"/shp/shipments/{shipment}/check-bundle", json={"bundle_no": number}, headers=CSRF
        )

    assert check(f" {head}-01 ").json()["result"] == "ok"
    assert check(f"{head}-01").json()["result"] == "again"
    other = check("손으로-2").json()
    assert other["result"] == "other" and second["work_order_no"] in other["message"]
    assert check("없는번호").json()["result"] == "unknown"
    assert check("  ").status_code == 422
    row = next(s for s in admin.get("/shp/shipments").json()["items"] if s["id"] == ids[0])
    assert (row["bundle_count"], row["checked_bundle_count"]) == (3, 1)
    assert len(audit_rows(test_engine, "shipment_bundle.checked")) == 1

    with Session(test_engine) as db, db.begin():
        db.execute(
            update(Shipment).where(Shipment.id == ids[0]).values(shipped_at=datetime.now(UTC))
        )
    assert check(f"{head}-02").status_code == 409
    viewer = role_client(make_client, test_engine, "viewer1", "viewer")
    refused = viewer.post(
        f"/shp/shipments/{ids[1]}/check-bundle", json={"bundle_no": "x"}, headers=CSRF
    )
    assert refused.status_code == 403
