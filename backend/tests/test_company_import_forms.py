"""회사 전용 양식 가져오기의 회사 조건과 회사별 말 테스트 (HUB-01, ADM-01, ADM-03, KPI-01).

- 양식 가져오기 API는 그 회사 프로필(import_forms)에 있을 때만 열린다. 없으면 404.
- /auth/me는 회사별 말·양식 목록을 회사 프로필에서 준다. 프로필에 없는 말은 "미정" 문구다
  (다른 회사의 말을 대신 주지 않는다).
회사 이름은 테스트에 적지 않는다(설치된 회사 프로필에서 고른다).
"""

import dataclasses
import importlib
from collections.abc import Callable
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from app.company import (
    NOTIFICATION_RULE_CODES,
    TERM_KEYS,
    CompanyProfile,
    final_process_name,
    final_stage_label,
    installed_companies,
    load_profile,
    term,
    undecided_label,
)
from app.permissions import ROLES, role_names
from tests.conftest import TEST_COMPANY
from tests.helpers import CSRF
from tests.order_helpers import admin_client, override_settings

MakeClient = Callable[[], TestClient]

# 공통 자리에 있는 양식만. 회사 폴더에 있는 양식의 경로는 그 회사 테스트 폴더에서 본다
FORM_PATHS = {
    "baseline": "/hub/baseline-imports",
}


def _company(*, with_form: str | None = None, without_form: str | None = None) -> str:
    for code in installed_companies():
        forms = load_profile(code).import_forms
        if with_form is not None and with_form in forms:
            return code
        if without_form is not None and without_form not in forms:
            return code
    raise AssertionError("조건에 맞는 회사 프로필이 없습니다.")


@pytest.mark.parametrize("form", sorted(FORM_PATHS))
def test_import_form_api_is_404_for_company_without_the_form(
    make_client: MakeClient, test_engine: Engine, real_import_form_guard: None, form: str
) -> None:
    """HUB-01: 이 회사의 양식이 아니면 목록·올리기·상세·확정·취소가 모두 404다."""
    client = admin_client(make_client, test_engine)
    path = FORM_PATHS[form]
    with override_settings(company=_company(without_form=form)):
        assert client.get(path).status_code == 404
        assert client.get(f"{path}/1").status_code == 404
        assert client.get(f"{path}/1/rows").status_code == 404
        upload = client.post(
            path,
            headers=CSRF,
            data={"data_source": "synthetic"},
            files={"file": ("a.xlsx", b"x", "application/octet-stream")},
        )
        assert upload.status_code == 404
        assert client.post(f"{path}/1/confirm", headers=CSRF).status_code == 404
        assert client.post(f"{path}/1/cancel", headers=CSRF).status_code == 404


@pytest.mark.parametrize("form", sorted(FORM_PATHS))
def test_import_form_api_is_open_for_company_with_the_form(
    make_client: MakeClient,
    test_engine: Engine,
    real_import_form_guard: None,
    monkeypatch: pytest.MonkeyPatch,
    form: str,
) -> None:
    """HUB-01: 그 양식을 쓰는 회사에서는 목록이 열린다.

    테스트 전용 회사 프로필에 그 양식을 붙여 본다(실제 회사의 양식 목록은 그 회사 테스트 폴더에서).
    """
    profile_module: Any = importlib.import_module(f"app.companies.{TEST_COMPANY}.profile")
    monkeypatch.setattr(
        profile_module,
        "PROFILE",
        dataclasses.replace(profile_module.PROFILE, import_forms=frozenset({form})),
    )
    client = admin_client(make_client, test_engine)
    response = client.get(FORM_PATHS[form])
    assert response.status_code == 200
    # 붙이지 않은 다른 양식은 그대로 닫혀 있다
    for other in sorted(set(FORM_PATHS) - {form}):
        assert client.get(FORM_PATHS[other]).status_code == 404


def test_import_form_guard_runs_for_logged_out_caller_too(
    make_client: MakeClient, real_import_form_guard: None
) -> None:
    """HUB-01: 로그인하지 않아도 다른 회사의 양식 경로는 있는지조차 알려 주지 않는다(404)."""
    with override_settings(company=_company(without_form="baseline")):
        assert make_client().get("/hub/baseline-imports").status_code == 404


@pytest.mark.parametrize("code", installed_companies())
def test_me_gives_company_words_from_the_profile(
    make_client: MakeClient, test_engine: Engine, code: str
) -> None:
    """ADM-01: /auth/me의 회사별 말·양식 목록은 그 회사 프로필 값이다."""
    profile = load_profile(code)
    client = admin_client(make_client, test_engine)
    with override_settings(company=code):
        me = client.get("/auth/me").json()
    assert me["company_name"] == profile.display_name
    assert me["import_forms"] == sorted(profile.import_forms)
    # HUB-01: 납기·출하일 양식이 있는 회사에만 그 머리글이 간다
    assert bool(me["delivery_form_headers"]) == (profile.delivery_form is not None)
    assert set(me["terms"]) == set(TERM_KEYS)
    for key in TERM_KEYS:
        assert me["terms"][key] == term(profile, key)
    assert me["undecided_label"] == undecided_label(profile)
    # 마지막 단계를 부르는 말: 프로필에 있으면 그 말, 없으면 마지막 공정 이름(DSH-01)
    assert me["final_stage_label"] == (profile.final_stage_label or final_process_name(profile))
    assert me["final_stage_label"] == final_stage_label(profile)


def test_final_stage_label_falls_back_to_final_process_name() -> None:
    """DSH-01: 화면의 "… 완료/… 전" 말은 회사 프로필 값이고, 없으면 마지막 공정 이름이다."""
    from app.company import StandardProcess

    processes = (StandardProcess("A1", "첫 공정"), StandardProcess("A2", "끝 공정"))
    plain = CompanyProfile(code="zz", display_name="시험회사", standard_processes=processes)
    assert final_stage_label(plain) == "끝 공정"
    named = CompanyProfile(
        code="zz", display_name="시험회사", standard_processes=processes, final_stage_label="끝"
    )
    assert final_stage_label(named) == "끝"
    # 실패 경로: 공정도 말도 없으면 미정 문구(다른 회사의 말을 빌리지 않는다)
    empty = CompanyProfile(code="zz", display_name="시험회사")
    assert final_stage_label(empty) == "시험회사 계획서 기준 미정"


@pytest.mark.parametrize("code", installed_companies())
def test_server_messages_use_the_company_word(
    make_client: MakeClient, test_engine: Engine, code: str
) -> None:
    """PRC-01·SHP-01·HUB-04: 서버가 만드는 문구의 "만드는 일의 단위"는 그 회사 프로필의 말이다."""
    from app.agent_tools import tool_definitions
    from app.company import terms

    profile = load_profile(code)
    unit = term(profile, "production_order")
    client = admin_client(make_client, test_engine)
    with override_settings(company=code):
        missing = client.get("/prc/orders/999999")
        assert missing.status_code == 404 and missing.json()["detail"].startswith(unit)
        refused = client.post("/shp/shipments", json={"production_order_id": 999999}, headers=CSRF)
        assert refused.status_code == 422 and unit in refused.json()["detail"]
        exports = client.get("/hub/exports").json()["items"]
        lead_times = next(e for e in exports if e["key"] == "lead_times")
        assert unit in lead_times["name"]
    for text in (missing.json()["detail"], refused.json()["detail"], lead_times["name"]):
        assert "{" not in text  # 자리 표시가 그대로 나가지 않는다
    descriptions = " ".join(t["description"] for t in tool_definitions(terms(profile)))
    assert unit in descriptions and "{production_order}" not in descriptions
    # 다른 회사의 말이 섞이지 않는다
    for other in installed_companies():
        other_unit = term(load_profile(other), "production_order")
        if other_unit != unit:
            assert other_unit not in descriptions, other


@pytest.mark.parametrize("code", installed_companies())
def test_hub05_training_data_kinds_follow_company_forms(
    make_client: MakeClient, test_engine: Engine, code: str
) -> None:
    """HUB-05: 다른 회사의 양식으로만 받는 학습 데이터 종류는 그 양식이 없는 회사에 없다(404)."""
    profile = load_profile(code)
    client = admin_client(make_client, test_engine)
    with override_settings(company=code):
        kinds = [k["key"] for k in client.get("/hub/training-data").json()["kinds"]]
        export = client.get("/hub/training-data/drawing_answers/export")
    assert "drawing_values" in kinds
    if "request_table" in profile.import_forms:
        assert "drawing_answers" in kinds and export.status_code != 404
    else:
        assert "drawing_answers" not in kinds and export.status_code == 404


def test_missing_term_is_shown_as_undecided_not_borrowed() -> None:
    """프로필에 없는 말은 "<회사> 계획서 기준 미정"이다. 다른 회사의 값을 빌리지 않는다."""
    empty = CompanyProfile(code="zz", display_name="시험회사")
    for key in TERM_KEYS:
        assert term(empty, key) == "시험회사 계획서 기준 미정"
    # 공통 기본값이 없어야 한다: KPI 정의, 알림 규칙, 양식
    assert empty.lead_time_kpis == ()
    assert empty.notification_rules == ()
    assert empty.import_forms == frozenset()


@pytest.mark.parametrize("code", installed_companies())
def test_profile_values_are_known_codes(code: str) -> None:
    """회사 프로필의 알림 규칙·말·역할 이름은 공통 코드가 아는 키만 쓴다."""
    profile = load_profile(code)
    assert set(profile.notification_rules) <= set(NOTIFICATION_RULE_CODES)
    assert set(profile.terms) <= set(TERM_KEYS)
    assert set(profile.role_labels) <= set(ROLES)
    assert profile.import_forms <= {"baseline", "request_table"}


def test_role_names_can_be_relabelled_by_profile_only() -> None:
    """ADM-01: 역할 구조는 공통이고 표시 이름만 회사 프로필이 바꾼다."""
    assert role_names({}) == ROLES
    renamed = role_names({"viewer": "열람"})
    assert renamed["viewer"] == "열람"
    assert set(renamed) == set(ROLES)
    assert renamed["admin"] == ROLES["admin"]


@pytest.mark.parametrize("code", installed_companies())
def test_notification_rules_follow_the_profile(
    make_client: MakeClient, test_engine: Engine, code: str
) -> None:
    """ADM-03: 알림 규칙 목록은 회사 프로필의 규칙만, 설명의 말은 그 회사의 말로 나온다."""
    profile = load_profile(code)
    client = admin_client(make_client, test_engine)
    with override_settings(company=code):
        body = client.get("/adm/notification-rules").json()
        unknown = client.patch(
            "/adm/notification-rules/no_such_rule", json={"enabled": False}, headers=CSRF
        )
    assert [rule["code"] for rule in body["rules"]] == [
        c for c in NOTIFICATION_RULE_CODES if c in profile.notification_rules
    ]
    assert unknown.status_code == 404
    for rule in body["rules"]:
        assert "{" not in rule["description"]
        if rule["code"] == "delivery_risk":
            assert term(profile, "production_order") in rule["description"]
