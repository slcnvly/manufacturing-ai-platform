"""알림 설정·알림 목록 테스트 (ADM-03, AGT-04). 데이터는 모두 synthetic(가상)이다."""

import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from app import notifications
from app.company import load_profile
from app.models import EquipmentTelemetry, Inspection
from app.notifications import RULES, Draft
from tests.helpers import CSRF, audit_rows, execute
from tests.order_helpers import admin_client, count, override_settings, role_client
from tests.test_eto_simulator import scenario_company
from tests.trace_helpers import make_order, scalar, seed_generated

MakeClient = Callable[[], TestClient]
NOW = datetime.now(UTC)


def _required_inspection() -> str:
    profile = load_profile(scenario_company())
    return next(t.code for t in profile.inspection_types if t.required_for_shipment)


def _today(engine: Engine) -> Any:
    return scalar(engine, "SELECT (now() AT TIME ZONE 'Asia/Seoul')::date")


@pytest.fixture
def admin(make_client: MakeClient, test_engine: Engine) -> Any:
    with override_settings(company=scenario_company()):
        yield admin_client(make_client, test_engine)


def _titles(client: TestClient) -> list[str]:
    return [n["title"] for n in client.get("/notifications").json()["items"]]


def test_adm03_rules_create_notifications_once(admin: TestClient, test_engine: Engine) -> None:
    """규칙 5개가 해당하는 일을 알리고, 같은 일은 다시 알리지 않는다 (ADM-03)."""
    empty = admin.get("/notifications").json()
    assert empty["items"] == [] and empty["unread_count"] == 0 and empty["total"] == 0

    today = _today(test_engine)
    # 납기 위험: 납기가 지난 미출하 건
    late = make_order(test_engine, "VSO-T-0001", due_date=today - timedelta(days=2))
    # 납기가 먼 건은 알리지 않는다
    make_order(test_engine, "VSO-T-0002", due_date=today + timedelta(days=60))
    # 검사 불합격(최근) / 오래된 불합격은 알리지 않는다
    with Session(test_engine) as db, db.begin():
        for days in (1, 90):
            db.add(
                Inspection(
                    inspection_type=_required_inspection(),
                    production_order_id=late,
                    result="fail",
                    inspected_at=NOW - timedelta(days=days),
                )
            )
        # 설비 수신 끊김: 마지막 수신이 오래됐다
        db.add(
            EquipmentTelemetry(
                message_id=str(uuid.uuid4()),
                equipment_code="VEQ-01",
                seq=1,
                equipment_time=NOW - timedelta(hours=2),
                state="RUN",
                produced_count=0,
                data_source="synthetic",
                received_at=NOW - timedelta(hours=2),
            )
        )
    # 출하가 막힌 건: 출하 예정이 내일인데 필수 검사 미합격(위에서 불합격)
    execute(
        test_engine,
        "INSERT INTO shipments (shipment_no, product_lot_no, production_order_id,"
        " planned_ship_date) VALUES ('VSH-T-1', 'VFG-T-1', :o, :d)",
        o=late,
        d=today + timedelta(days=1),
    )
    # 클레임: 출하 완료된 다른 건
    shipped = make_order(test_engine, "VSO-T-0003", due_date=today + timedelta(days=60))
    execute(
        test_engine,
        "INSERT INTO shipments (shipment_no, product_lot_no, production_order_id, shipped_at)"
        " VALUES ('VSH-T-2', 'VFG-T-2', :o, now())",
        o=shipped,
    )
    claim_type = next(iter(load_profile(scenario_company()).claim_types))
    execute(
        test_engine,
        "INSERT INTO claims (claim_no, shipment_id, received_on, claim_type, description,"
        " status) SELECT 'VCL-T-1', id, :d, :t, '가상 클레임', 'open'"
        " FROM shipments WHERE shipment_no = 'VSH-T-2'",
        d=today,
        t=claim_type,
    )

    page = admin.get("/notifications").json()
    by_rule: dict[str, list[dict[str, Any]]] = {}
    for item in page["items"]:
        by_rule.setdefault(item["rule_code"], []).append(item)
    assert set(by_rule) == {rule.code for rule in RULES}
    assert [n["target_ref"] for n in by_rule["delivery_risk"]] == ["VSO-T-0001"]
    assert "지났는데 출하하지 않았습니다" in by_rule["delivery_risk"][0]["body"]
    assert len(by_rule["inspection_fail"]) == 1  # 90일 전 불합격은 빠진다
    assert by_rule["equipment_stale"][0]["target_ref"] == "VEQ-01"
    assert by_rule["claim_created"][0]["target_ref"] == "VCL-T-1"
    assert by_rule["shipment_blocked"][0]["target_ref"] == "VSO-T-0001"
    assert "합격하지 않은 검사" in by_rule["shipment_blocked"][0]["body"]
    assert page["total"] == page["unread_count"] == 5
    assert all(n["read"] is False and n["rule_name"] for n in page["items"])
    # 알림 글에 금액이 없다
    assert "원" not in "".join(n["body"] for n in page["items"]).replace("원자재", "")

    # 다시 열어도 같은 일은 또 만들지 않는다
    assert admin.get("/notifications").json()["total"] == 5
    assert count(test_engine, "notifications") == 5


def test_adm03_agt04_read_marks_are_per_user(admin: TestClient, test_engine: Engine) -> None:
    """읽음 표시는 사용자마다 따로다. 모두 읽음, 없는 알림 404 (ADM-03, AGT-04)."""
    today = _today(test_engine)
    for index in range(3):
        make_order(test_engine, f"VSO-T-000{index}", due_date=today - timedelta(days=index + 1))
    items = admin.get("/notifications").json()["items"]
    assert len(items) == 3
    assert admin.post(f"/notifications/{items[0]['id']}/read", headers=CSRF).status_code == 204
    # 두 번 눌러도 된다
    assert admin.post(f"/notifications/{items[0]['id']}/read", headers=CSRF).status_code == 204
    page = admin.get("/notifications").json()
    assert page["unread_count"] == 2
    assert [n["read"] for n in page["items"] if n["id"] == items[0]["id"]] == [True]
    assert admin.post("/notifications/999999/read", headers=CSRF).status_code == 404
    assert admin.post("/notifications/read-all", headers=CSRF).status_code == 204
    assert admin.get("/notifications").json()["unread_count"] == 0
    assert count(test_engine, "notification_reads") == 3
    assert admin.post(f"/notifications/{items[1]['id']}/read").status_code == 403  # CSRF 없음


def test_adm03_rule_settings_control_who_gets_what(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """규칙을 끄면 만들지 않고, 받는 역할이 아닌 사용자에게는 보이지 않는다 (ADM-03)."""
    with override_settings(company=scenario_company()):
        admin = admin_client(make_client, test_engine)
        viewer = role_client(make_client, test_engine, "viewer1", "viewer")
        logistics = role_client(make_client, test_engine, "logi1", "logistics")
        today = _today(test_engine)
        make_order(test_engine, "VSO-T-0001", due_date=today - timedelta(days=2))

        rules = admin.get("/adm/notification-rules").json()
        assert [r["code"] for r in rules["rules"]] == [rule.code for rule in RULES]
        assert all(r["enabled"] and not r["customized"] for r in rules["rules"])
        assert rules["external_channel_count"] == 0
        assert {o["value"] for o in rules["role_options"]} >= {"admin", "viewer"}

        # 기본 역할: 조회 역할은 납기 위험을 받지 않고, 입고·출하 역할은 받는다
        assert _titles(logistics) == ["납기 위험: VSO-T-0001"]
        assert _titles(viewer) == []
        # 받지 않는 알림은 읽음 처리도 할 수 없다(있는지조차 알려 주지 않는다)
        notification_id = logistics.get("/notifications").json()["items"][0]["id"]
        assert (
            viewer.post(f"/notifications/{notification_id}/read", headers=CSRF).status_code == 404
        )

        off = admin.patch(
            "/adm/notification-rules/delivery_risk", json={"enabled": False}, headers=CSRF
        )
        assert off.status_code == 200 and off.json()["enabled"] is False
        assert off.json()["customized"] is True
        make_order(test_engine, "VSO-T-0002", due_date=today - timedelta(days=3))
        assert len(_titles(admin)) == 1  # 꺼진 동안에는 새로 만들지 않는다(이미 만든 것은 남는다)

        on = admin.patch(
            "/adm/notification-rules/delivery_risk",
            json={"enabled": True, "roles": ["viewer", "admin"]},
            headers=CSRF,
        )
        assert on.json()["roles"] == ["admin", "viewer"]  # 역할 표의 순서로 저장한다
        assert _titles(viewer) == ["납기 위험: VSO-T-0002"]
        # 이미 만든 알림의 받는 역할은 바뀌지 않는다
        assert _titles(logistics) == ["납기 위험: VSO-T-0001"]
        logs = audit_rows(test_engine, "notification_rule.updated")
        assert len(logs) == 2 and logs[0]["after"]["enabled"] is False
        # 바뀐 것이 없으면 기록하지 않는다
        admin.patch("/adm/notification-rules/delivery_risk", json={"enabled": True}, headers=CSRF)
        assert len(audit_rows(test_engine, "notification_rule.updated")) == 2

        def patch(code: str, body: dict[str, Any]) -> int:
            return admin.patch(
                f"/adm/notification-rules/{code}", json=body, headers=CSRF
            ).status_code

        assert patch("no_such_rule", {"enabled": False}) == 404
        assert patch("claim_created", {"roles": ["nobody"]}) == 422
        assert patch("claim_created", {"unknown": 1}) == 422
        assert patch("claim_created", {"enabled": "yes?"}) == 422
        # 받는 역할을 비우면 아무에게도 가지 않는다(만들지 않는다)
        assert patch("claim_created", {"roles": []}) == 200


def test_adm03_agt04_permissions(make_client: MakeClient, test_engine: Engine) -> None:
    """규칙 설정은 관리자만. 알림 목록은 로그인한 모든 역할 (ADM-03, AGT-04)."""
    with override_settings(company=scenario_company()):
        assert make_client().get("/notifications").status_code == 401
        assert make_client().get("/adm/notification-rules").status_code == 401
        admin_client(make_client, test_engine)
        for login, role in (("viewer1", "viewer"), ("prod1", "production")):
            client = role_client(make_client, test_engine, login, role)
            assert client.get("/notifications").status_code == 200, role
            assert client.get("/adm/notification-rules").status_code == 403
            assert (
                client.patch(
                    "/adm/notification-rules/claim_created", json={"enabled": False}, headers=CSRF
                ).status_code
                == 403
            )
    assert count(test_engine, "notification_rules") == 0


def test_adm03_external_channel_is_a_single_branch_point(
    admin: TestClient, test_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """화면 밖 통로는 한 지점에서만 갈라진다: 새 알림마다 한 번, 이미 있는 알림은 다시 안 보낸다."""
    sent: list[tuple[str, list[str]]] = []
    monkeypatch.setattr(
        notifications,
        "EXTERNAL_CHANNELS",
        (lambda draft, roles: sent.append((draft.dedupe_key, roles)),),
    )
    make_order(test_engine, "VSO-T-0001", due_date=_today(test_engine) - timedelta(days=2))
    admin.get("/notifications")
    admin.get("/notifications")
    assert sent == [("delivery_risk:VSO-T-0001:overdue", ["admin", "production", "logistics"])]
    with Session(test_engine) as db, db.begin():
        again = notifications.deliver(
            db, Draft("delivery_risk", sent[0][0], "t", "b", None, None), ["admin"]
        )
    assert again is False and len(sent) == 1


def test_adm03_generated_data_scan_matches_shipping_screen(
    admin: TestClient, test_engine: Engine
) -> None:
    """가상 데이터: 납기 위험 알림 수가 출하현황 화면의 위험 건수와 같다 (ADM-03, DSH-04)."""
    seed_generated(test_engine)
    shipping = admin.get("/dsh/shipping").json()
    risky = [p for p in shipping["pending"] if p["days_to_due"] < 0 or not p["packed"]]
    assert shipping["overdue_count"] + shipping["due_soon_count"] <= 15  # 화면 목록 상한 안
    admin.get("/notifications")
    assert scalar(
        test_engine, "SELECT count(*) FROM notifications WHERE rule_code = 'delivery_risk'"
    ) == len(risky)
    assert scalar(
        test_engine, "SELECT count(*) FROM notifications WHERE rule_code = 'claim_created'"
    ) == scalar(
        test_engine,
        "SELECT count(*) FROM claims WHERE received_on >="
        " (now() AT TIME ZONE 'Asia/Seoul')::date - 30",
    )
