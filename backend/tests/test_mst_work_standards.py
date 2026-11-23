"""작업표준관리 API 테스트 (MST-02). 데이터는 모두 synthetic(가상)이다."""

from collections.abc import Callable
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from app.company import load_profile
from tests.helpers import CSRF, audit_rows
from tests.order_helpers import admin_client, count, override_settings, role_client
from tests.test_eto_simulator import scenario_company

MakeClient = Callable[[], TestClient]
URL = "/mst/work-standards"


def _processes() -> list[str]:
    """회사 프로필의 표준 공정 코드(회사 이름·코드를 테스트에 적지 않는다)."""
    return [p.code for p in load_profile(scenario_company()).standard_processes]


def _body(**changes: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "process_code": _processes()[1],
        "model_code": "VM-T100",
        "step_no": 1,
        "title": "가상 준비",
        "procedure": "가상 절차: 도면과 자재 LOT을 확인한다",
        "caution": "가상 주의: 보호구 착용",
    }
    base.update(changes)
    return {k: v for k, v in base.items() if v is not ...}


@pytest.fixture
def admin(make_client: MakeClient, test_engine: Engine) -> Any:
    with override_settings(company=scenario_company()):
        yield admin_client(make_client, test_engine)


def test_mst02_create_list_update_delete_with_audit(admin: TestClient, test_engine: Engine) -> None:
    """등록 → 조회 → 수정 → 삭제가 되고 단계마다 감사 로그가 남는다 (MST-02)."""
    empty = admin.get(URL).json()
    assert empty["items"] == [] and empty["total"] == 0 and empty["data_kind"] == "synthetic"
    assert [p["code"] for p in empty["processes"]] == _processes()

    first, second = _processes()[0], _processes()[1]
    created = admin.post(URL, json=_body(), headers=CSRF)
    assert created.status_code == 201, created.text
    row = created.json()
    assert row["process_known"] is True and row["process_name"] and row["step_no"] == 1
    assert row["data_source"] == "synthetic"
    # 뒤 단계를 먼저, 앞 공정을 나중에 넣어도 목록은 공정 순서 → 모델 → 단계 순이다
    admin.post(URL, json=_body(step_no=3, title="가상 마무리", caution=...), headers=CSRF)
    admin.post(URL, json=_body(step_no=2, title="가상 본작업"), headers=CSRF)
    common = admin.post(
        URL, json=_body(process_code=first, model_code=..., title="가상 공통"), headers=CSRF
    ).json()
    assert common["model_code"] == ""
    listed = admin.get(URL).json()
    assert [(x["process_code"], x["step_no"]) for x in listed["items"]] == [
        (first, 1),
        (second, 1),
        (second, 2),
        (second, 3),
    ]
    assert listed["total"] == 4 and listed["truncated"] is False
    counts = {p["code"]: p["step_count"] for p in listed["processes"]}
    assert counts[first] == 1 and counts[second] == 3
    assert len(admin.get(URL, params={"process_code": second}).json()["items"]) == 3
    # 모델로 거르면 그 모델의 절차와 공통 절차. 다른 모델이면 공통 절차만
    assert admin.get(URL, params={"model_code": "VM-T100"}).json()["total"] == 4
    assert [x["title"] for x in admin.get(URL, params={"model_code": "VM-X"}).json()["items"]] == [
        "가상 공통"
    ]
    assert [x["title"] for x in admin.get(URL, params={"q": "마무리"}).json()["items"]] == [
        "가상 마무리"
    ]

    patched = admin.patch(
        f"{URL}/{row['id']}", json={"procedure": "가상 절차 개정", "caution": ""}, headers=CSRF
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["procedure"] == "가상 절차 개정" and patched.json()["caution"] is None
    assert admin.patch(f"{URL}/{row['id']}", json={"step_no": 1}, headers=CSRF).status_code == 200
    (updated,) = audit_rows(test_engine, "work_standard.updated")  # 바뀐 것이 없으면 남기지 않는다
    assert updated["before"]["caution"] == "가상 주의: 보호구 착용"
    assert updated["after"]["caution"] is None
    assert len(audit_rows(test_engine, "work_standard.created")) == 4

    assert admin.delete(f"{URL}/{row['id']}", headers=CSRF).status_code == 204
    assert count(test_engine, "work_standards") == 3
    (deleted,) = audit_rows(test_engine, "work_standard.deleted")
    assert deleted["before"]["title"] == "가상 준비" and deleted["after"] is None
    assert admin.delete(f"{URL}/{row['id']}", headers=CSRF).status_code == 404
    assert admin.patch(f"{URL}/{row['id']}", json={"title": "x"}, headers=CSRF).status_code == 404


@pytest.mark.parametrize(
    "changes",
    [
        {"process_code": "no-such-process"},  # 회사 프로필에 없는 공정
        {"step_no": 0},
        {"step_no": 1000},
        {"step_no": "첫째"},
        {"title": "   "},
        {"procedure": ""},
        {"procedure": "가" * 1001},
        {"caution": "가" * 501},
        {"unknown_field": 1},
        {"process_code": ...},
    ],
)
def test_mst02_create_rejects_invalid_input(
    admin: TestClient, test_engine: Engine, changes: dict[str, Any]
) -> None:
    """잘못된 입력은 거부하고 아무것도 저장하지 않는다 (MST-02)."""
    response = admin.post(URL, json=_body(**changes), headers=CSRF)
    assert response.status_code == 422, response.text
    assert count(test_engine, "work_standards") == 0
    assert audit_rows(test_engine, "work_standard.created") == []


def test_mst02_duplicates_and_update_rules(admin: TestClient, test_engine: Engine) -> None:
    """같은 공정·모델의 같은 순서는 하나만. 수정으로도 중복·빈 필수값을 만들 수 없다 (MST-02)."""
    admin.post(URL, json=_body(), headers=CSRF)
    assert admin.post(URL, json=_body(title="다른 이름"), headers=CSRF).status_code == 409
    second = admin.post(URL, json=_body(step_no=2), headers=CSRF).json()
    # 모델이나 공정이 다르면 같은 순서를 쓸 수 있다
    assert admin.post(URL, json=_body(model_code="VM-T200"), headers=CSRF).status_code == 201
    assert (
        admin.post(URL, json=_body(process_code=_processes()[2]), headers=CSRF).status_code == 201
    )
    assert count(test_engine, "work_standards") == 4

    def patch(body: dict[str, Any]) -> int:
        return admin.patch(f"{URL}/{second['id']}", json=body, headers=CSRF).status_code

    assert patch({"step_no": 1}) == 409
    assert patch({"title": None}) == 422
    assert patch({"step_no": None}) == 422
    assert patch({"process_code": "no-such-process"}) == 422
    assert patch({"unknown_field": 1}) == 422
    assert audit_rows(test_engine, "work_standard.updated") == []
    assert patch({"step_no": 5}) == 200
    steps = admin.get(URL, params={"model_code": "VM-T100", "process_code": _processes()[1]})
    assert [x["step_no"] for x in steps.json()["items"]] == [1, 5]


def test_mst02_permissions(make_client: MakeClient, test_engine: Engine) -> None:
    """조회는 기준정보 읽기 역할, 등록·수정·삭제는 쓰기 역할만. 로그인·CSRF 필요 (MST-02)."""
    with override_settings(company=scenario_company()):
        assert make_client().get(URL).status_code == 401
        admin = admin_client(make_client, test_engine)
        created = admin.post(URL, json=_body(), headers=CSRF).json()
        assert admin.post(URL, json=_body(step_no=9)).status_code == 403
        for login, role in (("viewer1", "viewer"), ("prod1", "production"), ("logi1", "logistics")):
            client = role_client(make_client, test_engine, login, role)
            assert client.get(URL).status_code == 200, role
            assert client.post(URL, json=_body(step_no=7), headers=CSRF).status_code == 403
            assert (
                client.patch(
                    f"{URL}/{created['id']}", json={"title": "x"}, headers=CSRF
                ).status_code
                == 403
            )
            assert client.delete(f"{URL}/{created['id']}", headers=CSRF).status_code == 403
    assert count(test_engine, "work_standards") == 1
    assert audit_rows(test_engine, "work_standard.deleted") == []
