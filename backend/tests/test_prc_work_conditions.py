"""작업조건관리 API 테스트 (PRC-03). 데이터는 모두 synthetic(가상)이다."""

import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from app.company import load_profile
from app.models import EquipmentTelemetry, ProcessResult
from tests.helpers import CSRF, audit_rows
from tests.order_helpers import admin_client, count, override_settings, role_client
from tests.test_eto_simulator import scenario_company
from tests.trace_helpers import make_order

MakeClient = Callable[[], TestClient]
URL = "/prc/work-conditions"
NOW = datetime.now(UTC).replace(microsecond=0)
EQUIPMENT = "VEQ-01"


def _processes() -> list[str]:
    return [p.code for p in load_profile(scenario_company()).standard_processes]


def _body(**changes: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "process_code": _processes()[1],
        "item_name": "가상 표준 소요 시간",
        "basis": "process_hours",
        "standard_value": "10",
    }
    base.update(changes)
    return {k: v for k, v in base.items() if v is not ...}


def _result(engine: Engine, order_id: int, hours: float | None, process: str | None = None) -> None:
    """공정 실적 1줄. hours가 None이면 끝나지 않은 실적(종료 시각 없음)."""
    with Session(engine) as db, db.begin():
        db.add(
            ProcessResult(
                production_order_id=order_id,
                process_code=process or _processes()[1],
                started_at=NOW - timedelta(days=3),
                ended_at=None
                if hours is None
                else NOW - timedelta(days=3) + timedelta(hours=hours),
            )
        )


def _job(engine: Engine, job_no: str, seconds: int | None, produced: int) -> None:
    """설비 작업 1건(표본 2개). seconds가 None이면 끝나지 않은 작업."""
    started = NOW - timedelta(hours=5)
    ended = None if seconds is None else started + timedelta(seconds=seconds)
    with Session(engine) as db, db.begin():
        for seq, count_ in enumerate((0, produced)):
            db.add(
                EquipmentTelemetry(
                    message_id=str(uuid.uuid4()),
                    equipment_code=EQUIPMENT,
                    seq=seq + int(job_no[-3:]) * 10,
                    equipment_time=started + timedelta(seconds=seq),
                    state="RUN",
                    job_no=job_no,
                    job_started_at=started,
                    job_ended_at=ended if seq == 1 else None,
                    produced_count=count_,
                    data_source="synthetic",
                )
            )


@pytest.fixture
def admin(make_client: MakeClient, test_engine: Engine) -> Any:
    with override_settings(company=scenario_company()):
        yield admin_client(make_client, test_engine)


def _only(client: TestClient) -> dict[str, Any]:
    (item,) = client.get(URL).json()["items"]
    return dict(item)


def test_prc03_process_hours_compared_with_results(admin: TestClient, test_engine: Engine) -> None:
    """표준 소요 시간을 공정 실적과 견준다. 시각이 빠진 실적은 평균에 넣지 않는다 (PRC-03)."""
    empty = admin.get(URL).json()
    assert empty["items"] == [] and Decimal(empty["threshold_percent"]) == Decimal("20")
    assert [p["code"] for p in empty["processes"]] == _processes()
    assert {o["value"] for o in empty["basis_options"]} == {
        "process_hours",
        "job_seconds",
        "job_count",
        "none",
    }

    created = admin.post(URL, json=_body(), headers=CSRF)
    assert created.status_code == 201, created.text
    # 실적이 없으면 평균·차이는 값 없음(0이 아니다)
    comparison = created.json()["comparison"]
    assert comparison["count"] == 0 and comparison["average"] is None
    assert comparison["deviation_percent"] is None and comparison["over_threshold"] is None
    assert created.json()["unit"] == "시간"

    for index, hours in enumerate((10, 11, 15, None)):
        order_id = make_order(test_engine, f"VSO-T-{index:04d}")
        _result(test_engine, order_id, hours)
    # 다른 공정의 실적은 넣지 않는다
    _result(test_engine, make_order(test_engine, "VSO-T-0009"), 99, _processes()[2])
    item = _only(admin)
    result = item["comparison"]
    assert result["count"] == 3 and result["excluded_count"] == 1
    assert Decimal(result["average"]) == Decimal("12.0")  # (10 + 11 + 15) / 3
    assert Decimal(result["deviation_percent"]) == Decimal("20.0")
    assert result["over_threshold"] is False  # 기준 20%를 "넘어야" 표시한다
    # 건마다: 15시간(+50%)만 기준을 넘는다
    assert result["outlier_count"] == 1
    (outlier,) = result["outliers"]
    assert outlier["reference"] == "VSO-T-0002"
    assert Decimal(outlier["actual"]) == Decimal("15.0")
    assert Decimal(outlier["deviation_percent"]) == Decimal("50.0")
    assert admin.get(URL).json()["over_threshold_count"] == 0

    # 기준 비율을 시스템 설정에서 낮추면 평균의 차이도 표시된다
    changed = admin.patch(
        "/adm/system-settings/work_deviation_percent", json={"value": "5"}, headers=CSRF
    )
    assert changed.status_code == 200
    page = admin.get(URL).json()
    assert Decimal(page["threshold_percent"]) == Decimal("5") and page["over_threshold_count"] == 1
    assert page["items"][0]["comparison"]["over_threshold"] is True
    assert page["items"][0]["comparison"]["outlier_count"] == 2  # 11시간(+10%), 15시간(+50%)


def test_prc03_model_filter_and_equipment_jobs(admin: TestClient, test_engine: Engine) -> None:
    """제품 모델을 적으면 그 모델의 제작 건만. 설비 수집의 작업 시간·수량과도 견준다 (PRC-03)."""
    _result(test_engine, make_order(test_engine, "VSO-T-0001", model_code="VM-A"), 8)
    _result(test_engine, make_order(test_engine, "VSO-T-0002", model_code="VM-B"), 20)
    admin.post(URL, json=_body(model_code="VM-A", standard_value="8"), headers=CSRF)
    only_a = _only(admin)["comparison"]
    assert only_a["count"] == 1 and Decimal(only_a["average"]) == Decimal("8.0")
    assert Decimal(only_a["deviation_percent"]) == Decimal("0.0") and only_a["outlier_count"] == 0

    _job(test_engine, "VJOB-001", 100, 10)
    _job(test_engine, "VJOB-002", 140, 12)
    _job(test_engine, "VJOB-003", None, 3)  # 끝나지 않은 작업
    seconds = admin.post(
        URL,
        json=_body(
            item_name="가상 작업 시간",
            basis="job_seconds",
            equipment_code=EQUIPMENT,
            standard_value="100",
        ),
        headers=CSRF,
    ).json()
    assert seconds["unit"] == "초" and seconds["comparison"]["count"] == 2
    assert seconds["comparison"]["excluded_count"] == 1
    assert Decimal(seconds["comparison"]["average"]) == Decimal("120.0")
    assert Decimal(seconds["comparison"]["deviation_percent"]) == Decimal("20.0")
    assert [o["reference"] for o in seconds["comparison"]["outliers"]] == ["VJOB-002"]
    quantity = admin.post(
        URL,
        json=_body(
            item_name="가상 작업당 수량",
            basis="job_count",
            equipment_code=EQUIPMENT,
            standard_value="20",
        ),
        headers=CSRF,
    ).json()
    assert quantity["unit"] == "개" and Decimal(quantity["comparison"]["average"]) == Decimal(
        "11.0"
    )
    assert Decimal(quantity["comparison"]["deviation_percent"]) == Decimal("-45.0")
    assert quantity["comparison"]["over_threshold"] is True
    # 가공 조건 칸(출력·속도): 표준만 적고 견주지 않는다
    manual = admin.post(
        URL,
        json=_body(item_name="가상 출력", basis="none", standard_value="3.5", unit="kW"),
        headers=CSRF,
    ).json()
    assert manual["comparison"] is None and manual["unit"] == "kW"
    assert admin.get(URL).json()["over_threshold_count"] == 1
    assert len(admin.get(URL, params={"process_code": _processes()[0]}).json()["items"]) == 0


@pytest.mark.parametrize(
    "changes",
    [
        {"process_code": "no-such-process"},
        {"basis": "weekly"},
        {"basis": "job_seconds"},  # 설비 코드 없음
        {"basis": "job_count", "equipment_code": "bad code!"},
        {"standard_value": "0"},
        {"standard_value": "-1"},
        {"standard_value": "abc"},
        {"item_name": "  "},
        {"unknown_field": 1},
        {"process_code": ...},
    ],
)
def test_prc03_create_rejects_invalid_input(
    admin: TestClient, test_engine: Engine, changes: dict[str, Any]
) -> None:
    """잘못된 입력은 거부하고 아무것도 저장하지 않는다 (PRC-03)."""
    response = admin.post(URL, json=_body(**changes), headers=CSRF)
    assert response.status_code == 422, response.text
    assert count(test_engine, "work_conditions") == 0


def test_prc03_update_delete_duplicates_and_audit(admin: TestClient, test_engine: Engine) -> None:
    """수정·삭제·중복 거부와 감사 로그 (PRC-03)."""
    first = admin.post(URL, json=_body(), headers=CSRF).json()
    assert admin.post(URL, json=_body(standard_value="5"), headers=CSRF).status_code == 409
    second = admin.post(URL, json=_body(item_name="가상 조건 2"), headers=CSRF).json()

    def patch(body: dict[str, Any]) -> int:
        return admin.patch(f"{URL}/{second['id']}", json=body, headers=CSRF).status_code

    assert patch({"item_name": "가상 표준 소요 시간"}) == 409
    assert patch({"basis": "job_seconds"}) == 422  # 설비 코드가 없다
    assert patch({"standard_value": None}) == 422
    assert patch({"standard_value": "0"}) == 422
    assert audit_rows(test_engine, "work_condition.updated") == []
    assert patch({"basis": "job_seconds", "equipment_code": EQUIPMENT}) == 200
    assert patch({"standard_value": "12.5", "note": "가상 메모"}) == 200
    assert patch({"note": "가상 메모"}) == 200  # 바뀐 것 없음
    updates = audit_rows(test_engine, "work_condition.updated")
    assert len(updates) == 2 and updates[1]["after"]["standard_value"] == "12.5"
    assert admin.delete(f"{URL}/{first['id']}", headers=CSRF).status_code == 204
    assert admin.delete(f"{URL}/{first['id']}", headers=CSRF).status_code == 404
    (deleted,) = audit_rows(test_engine, "work_condition.deleted")
    assert deleted["before"]["item_name"] == "가상 표준 소요 시간"
    assert count(test_engine, "work_conditions") == 1


def test_prc03_permissions(make_client: MakeClient, test_engine: Engine) -> None:
    """조회는 공정관리 읽기, 등록·수정·삭제는 쓰기 역할(관리자·생산)만 (PRC-03)."""
    with override_settings(company=scenario_company()):
        assert make_client().get(URL).status_code == 401
        admin = admin_client(make_client, test_engine)
        created = admin.post(URL, json=_body(), headers=CSRF).json()
        assert admin.post(URL, json=_body(item_name="x")).status_code == 403  # CSRF 없음
        production = role_client(make_client, test_engine, "prod1", "production")
        assert (
            production.post(URL, json=_body(item_name="가상 생산"), headers=CSRF).status_code == 201
        )
        for login, role in (("viewer1", "viewer"), ("logi1", "logistics")):
            client = role_client(make_client, test_engine, login, role)
            assert client.get(URL).status_code == 200, role
            assert client.post(URL, json=_body(item_name=role), headers=CSRF).status_code == 403
            assert (
                client.patch(f"{URL}/{created['id']}", json={"note": "x"}, headers=CSRF).status_code
                == 403
            )
            assert client.delete(f"{URL}/{created['id']}", headers=CSRF).status_code == 403
    assert count(test_engine, "work_conditions") == 2
