"""데이터 유효성 지표 (DQ-01~05, HUB-03). 데이터는 모두 가상이고 기대값은 손으로 계산했다.

지표와 목표는 회사 프로필에서 온다. 테스트 전용 회사 프로필에 목표·설비·공정을 붙여서 본다.
"""

import dataclasses
import importlib
from collections.abc import Callable, Iterator
from datetime import timedelta
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from app.company import DataQualityTarget, EquipmentSpec, StandardProcess
from app.models import (
    CadFeature,
    CadFile,
    Customer,
    EquipmentTelemetry,
    MaterialLot,
    MaterialUsage,
    ProcessResult,
    Shipment,
)
from tests.conftest import TEST_COMPANY
from tests.helpers import create_user, login_ok
from tests.trace_helpers import NOW, add_inspection, make_order, scalar

MakeClient = Callable[[], TestClient]
TARGETS = (
    DataQualityTarget("accuracy", "시험 정확성", Decimal(95), "방법", "1쪽"),
    DataQualityTarget("consistency", "시험 정합성", Decimal(95), "방법", "1쪽"),
    DataQualityTarget("linkage", "시험 연계성", Decimal(20), "방법", "1쪽"),
    DataQualityTarget("time_sync", "시험 동기화율", Decimal(95), "방법", "1쪽"),
    DataQualityTarget("ai_fitness", "시험 적합성", None, "방법", "1쪽"),
    DataQualityTarget("not_implemented", "식이 없는 항목", Decimal(50), "방법", "1쪽"),
)
EQUIPMENT = (
    EquipmentSpec(
        "EQ-01", "시험 설비", "plc", ("속도",), "OPC-UA", Decimal("0.5"), "1쪽", ("speed",)
    ),
)
PROCESSES = (StandardProcess("A1", "첫 공정"), StandardProcess("A2", "끝 공정"))


@pytest.fixture
def quality_profile() -> Iterator[None]:
    """테스트 전용 회사 프로필에 데이터 유효성 목표·설비 구성·표준 공정을 붙인다."""
    module: Any = importlib.import_module(f"app.companies.{TEST_COMPANY}.profile")
    original = module.PROFILE
    module.PROFILE = dataclasses.replace(
        original,
        data_quality_targets=TARGETS,
        equipment=EQUIPMENT,
        standard_processes=PROCESSES,
        inspection_types=(),
        lots_per_work_order="many",
    )
    try:
        yield
    finally:
        module.PROFILE = original


def metrics(make_client: MakeClient, engine: Engine) -> dict[str, dict[str, Any]]:
    if scalar(engine, "SELECT count(*) FROM users WHERE login_id = 'dq-admin'") == 0:
        create_user(engine, "dq-admin", role="admin")
    client = make_client()
    login_ok(client, "dq-admin")
    body = client.get("/hub/dashboard").json()
    return {m["code"]: m for m in body["data_quality"]}


def test_company_without_targets_has_no_quality_section(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """HUB-03: 회사 프로필에 데이터 유효성 목표가 없으면 지표가 없다(화면에 구역이 없다)."""
    assert metrics(make_client, test_engine) == {}


def test_no_data_is_no_value_not_zero(
    make_client: MakeClient, test_engine: Engine, quality_profile: None
) -> None:
    """DQ-01~05 실패 경로: 계산할 자료가 없으면 0%가 아니라 값 없음이고 이유가 적힌다."""
    result = metrics(make_client, test_engine)
    assert list(result) == [t.code for t in TARGETS]
    for code, metric in result.items():
        assert metric["value_percent"] is None and metric["met"] is None, code
        assert metric["note"], code
        assert metric["reference"] == "1쪽"
    assert result["ai_fitness"]["target_percent"] is None
    assert "계산식이 없습니다" in result["not_implemented"]["note"]
    assert "[가정]" in result["linkage"]["basis"]


def test_dq04_time_sync_counts_gaps_matching_the_period(
    make_client: MakeClient, test_engine: Engine, quality_profile: None
) -> None:
    """DQ-04: 수집 주기(0.5초)와 맞는 간격 ÷ 전체 간격. 간격 5개 가운데 2초 하나가 어긋난다."""
    start = NOW - timedelta(minutes=5)
    offsets = [0.0, 0.5, 1.0, 1.5, 3.5, 4.0]  # 간격: 0.5 0.5 0.5 2.0 0.5
    with Session(test_engine) as db, db.begin():
        for seq, offset in enumerate(offsets, start=1):
            for code in ("EQ-01", "OTHER-99"):  # 프로필에 없는 설비는 보지 않는다
                stretch = 1 if code == "EQ-01" else 9
                db.add(
                    EquipmentTelemetry(
                        message_id=f"00000000-0000-4000-8000-{code[-2:]}{seq:010d}",
                        equipment_code=code,
                        seq=seq,
                        equipment_time=start + timedelta(seconds=offset * stretch),
                        state="RUN",
                        produced_count=0,
                        data_source="synthetic",
                    )
                )
    metric = metrics(make_client, test_engine)["time_sync"]
    assert (metric["numerator"], metric["denominator"]) == (4, 5)
    assert Decimal(metric["value_percent"]) == Decimal("80.0") and metric["met"] is False


def _ship(engine: Engine, order_id: int, number: str, quantity: int | None = None) -> None:
    with Session(engine) as db, db.begin():
        db.add(
            Shipment(
                shipment_no=f"VSH-{number}",
                product_lot_no=f"VFG-{number}",
                production_order_id=order_id,
                quantity=quantity,
                shipped_at=NOW - timedelta(days=1),
            )
        )


def _process(engine: Engine, order_id: int, code: str, days_ago: float) -> None:
    with Session(engine) as db, db.begin():
        started = NOW - timedelta(days=days_ago)
        db.add(
            ProcessResult(
                production_order_id=order_id,
                process_code=code,
                started_at=started,
                ended_at=started + timedelta(hours=2),
            )
        )


def test_dq03_linkage_counts_connected_links_of_shipped_orders(
    make_client: MakeClient, test_engine: Engine, quality_profile: None
) -> None:
    """DQ-03: 출하 완료된 건의 여섯 고리 가운데 이어진 고리. 3 ÷ 12 = 25.0%(목표 20% 이상)."""
    linked = make_order(test_engine, "VSO-Q-0001")
    bare = make_order(test_engine, "VSO-Q-0002")
    make_order(test_engine, "VSO-Q-0003")  # 출하 전: 대상이 아니다
    _ship(test_engine, linked, "Q1")
    _ship(test_engine, bare, "Q2")
    _process(test_engine, linked, "A1", 5)
    add_inspection(test_engine, linked, "any")
    with Session(test_engine) as db, db.begin():
        supplier = db.query(Customer).filter_by(customer_code="VC-T1").one()
        lot = MaterialLot(
            lot_no="VRM-Q-1",
            received_on=(NOW - timedelta(days=9)).date(),
            supplier_id=supplier.id,
            material_grade="VG",
            spec="가상 규격",
            weight_kg=10,
            data_source="synthetic",
        )
        db.add(lot)
        db.flush()
        db.add(MaterialUsage(material_lot_id=lot.id, production_order_id=linked))
    metric = metrics(make_client, test_engine)["linkage"]
    assert (metric["numerator"], metric["denominator"]) == (3, 12)
    assert Decimal(metric["value_percent"]) == Decimal("25.0") and metric["met"] is True


def test_dq02_consistency_counts_orders_without_contradictions(
    make_client: MakeClient, test_engine: Engine, quality_profile: None
) -> None:
    """DQ-02: 공정 실적이 있는 건 가운데 어긋남이 없는 건. 3건 가운데 1건만 맞다 → 33.3%."""
    good = make_order(test_engine, "VSO-C-0001", planned_quantity=Decimal(100))
    _process(test_engine, good, "A1", 6)
    _process(test_engine, good, "A2", 5)
    _ship(test_engine, good, "C1", 60)
    _ship(test_engine, good, "C1b", 40)
    reversed_order = make_order(test_engine, "VSO-C-0002")
    _process(test_engine, reversed_order, "A1", 3)
    _process(test_engine, reversed_order, "A2", 4)  # 끝 공정이 첫 공정보다 먼저 시작
    over = make_order(test_engine, "VSO-C-0003", planned_quantity=Decimal(100))
    _process(test_engine, over, "A1", 6)
    _ship(test_engine, over, "C3", 70)
    _ship(test_engine, over, "C3b", 50)  # LOT 수량 합 120 > 계획 100
    make_order(test_engine, "VSO-C-0004")  # 공정 실적 없음: 대상이 아니다
    metric = metrics(make_client, test_engine)["consistency"]
    assert (metric["numerator"], metric["denominator"]) == (1, 3)
    assert Decimal(metric["value_percent"]) == Decimal("33.3") and metric["met"] is False


def test_dq01_accuracy_compares_confirmed_values_with_rule_values(
    make_client: MakeClient, test_engine: Engine, quality_profile: None
) -> None:
    """DQ-01: 사람이 확정·수정한 도면 항목 가운데 규칙 값과 같은 것. 2건 가운데 1건 → 50.0%."""
    create_user(test_engine, "dq-admin", role="admin")
    user_id = scalar(test_engine, "SELECT id FROM users WHERE login_id = 'dq-admin'")
    with Session(test_engine) as db, db.begin():
        file = CadFile(
            file_name="v1.dxf",
            file_size=10,
            file_sha256="a" * 64,
            file_format="dxf",
            data_source="synthetic",
            uploaded_by=user_id,
        )
        db.add(file)
        db.flush()
        rows: list[tuple[str, str, Decimal | None, Decimal | None, str | None, str | None]] = [
            # (이름, 상태, 값, 규칙 값, 글자 값, 규칙 글자 값)
            ("panel_width_mm", "confirmed", Decimal(300), Decimal(300), None, None),  # 같음
            ("panel_length_mm", "edited", Decimal(1200), Decimal(1250), None, None),  # 다름
            ("material", "confirmed", None, None, "Q-1", None),  # 규칙 값 없음: 빼고 센다
            ("has_cover", "suggested", None, None, "Y", "Y"),  # 사람이 보지 않음: 빼고 센다
        ]
        for name, status, value, rule, text_value, rule_text in rows:
            db.add(
                CadFeature(
                    file_id=file.id,
                    name=name,
                    source="manual",
                    confidence="medium",
                    evidence=[],
                    candidates=[],
                    status=status,
                    value_number=value,
                    rule_value_number=rule,
                    value_text=text_value,
                    rule_value_text=rule_text,
                )
            )
    metric = metrics(make_client, test_engine)["accuracy"]
    assert (metric["numerator"], metric["denominator"]) == (1, 2)
    assert Decimal(metric["value_percent"]) == Decimal("50.0") and metric["met"] is False
