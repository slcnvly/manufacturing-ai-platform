"""공정 대응표 테스트 (QTE-03, QTE-04 — 결정 7). 데이터는 모두 synthetic(가상)이다.

양식 공정코드를 이 회사의 표준 공정에 잇는 대응표와, 그 대응을 거친 원가 계산을 본다.
"""

import dataclasses
from typing import Any

import pytest
from sqlalchemy import Engine

from app.company import CompanyConfigError, load_profile, process_map, resolve_process
from app.config import Settings, get_settings
from app.qte_bom import outsourced_process_codes
from tests.companies.kyungdong.test_qte_bom import make_bom, quote, ready_drawing, setup_baseline
from tests.companies.kyungdong.test_qte_cad import MakeClient
from tests.conftest import TEST_COMPANY
from tests.order_helpers import admin_client, override_settings

B = "kyungdong"
# 공정 대응표는 "공정 공수" 구조의 임률·외주 계산에 쓰인다.
# 공정 대응을 보는 테스트는 그 구조로 고정한다(견적 구조는 test_qte_cost_structure.py).
PROCESS_HOURS: dict[str, Any] = {"qte_cost_structure": "process_hours"}


def _settings(**changes: Any) -> Settings:
    return get_settings().model_copy(update=changes)


def test_standard_processes_and_form_mapping() -> None:
    """QTE-03: 표준 공정이 있는 회사는 10개 공정·외주 2개, 양식 공정코드는 대응표로 잇는다."""
    profile = load_profile(B)
    assert [p.code for p in profile.standard_processes] == [f"{n:03d}" for n in range(1, 11)]
    assert [p.name for p in profile.standard_processes if p.outsourced] == ["소재 가공", "버핑"]
    settings = _settings(company=B)
    welded = resolve_process(settings, "P40")
    assert welded.status == "mapped" and welded.standard and welded.standard.name == "제관 및 용접"
    forming = resolve_process(settings, "P30")  # 임시 연결 [가정]
    assert forming.status == "mapped" and forming.assumed
    assert forming.standard and forming.standard.code == "004"
    assert not welded.assumed
    assert resolve_process(settings, "P10").status == "unmapped"  # 대응 없음(현업 확인)
    assert resolve_process(settings, "ZZ-UNKNOWN").status == "unmapped"  # 대응표에 없는 코드
    # 표준 공정 목록이 없는 회사는 대응을 하지 않는다(양식 공정코드 그대로)
    # (공정 목록이 없는 테스트 전용 회사로 확인한다)
    assert resolve_process(_settings(company=TEST_COMPANY), "P30").status == "passthrough"


def test_process_map_setting_overrides_profile_default() -> None:
    """QTE-03: 대응표는 설정값(COMPANY_PROCESS_MAP)으로 덮어쓴다. 형식이 틀리면 고정 문구 오류."""
    settings = _settings(company=B, company_process_map='{"P30": "004", "VP-QC": null}')
    assert process_map(settings)["P30"] == "004"
    assert resolve_process(settings, "P30").status == "mapped"
    # 설정값으로 적은 대응은 확정으로 본다(같은 값이어도 [가정]이 아니다)
    assert not resolve_process(settings, "P30").assumed
    assert resolve_process(settings, "VP-QC").status == "unmapped"
    assert resolve_process(settings, "P40").status == "mapped"  # 나머지는 프로필 기본값
    # 외주 표준 공정(003)에 대응시키면 그 양식 공정은 외주로 계산된다
    outsourced = _settings(company=B, company_process_map='{"VP-CUT": "003"}')
    assert outsourced_process_codes(outsourced) == frozenset({"VP-CUT"})
    assert outsourced_process_codes(settings) == frozenset()
    for bad in ("[1]", "{bad", '{"P30": 4}'):
        with pytest.raises(CompanyConfigError):
            process_map(_settings(company=B, company_process_map=bad))


def test_existing_form_data_works_through_process_mapping(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """QTE-04·QTE-03: 양식 공정코드를 쓰는 표준 BOM·임률·원가가 대응표를 거쳐 그대로 계산된다."""
    client = admin_client(make_client, test_engine)
    setup_baseline(client, test_engine)
    file_id = ready_drawing(client, test_engine)
    plain = quote(client, make_bom(client, file_id)["id"])  # 대응표 없는 회사(그대로)
    assert plain["status"] == "complete"
    with override_settings(company=B, **PROCESS_HOURS):
        bom = make_bom(client, file_id)
        mapped = quote(client, bom["id"])
    assert mapped["status"] == "complete"
    assert mapped["total_amount"] == plain["total_amount"]
    assert [line["amount"] for line in mapped["lines"]] == [
        line["amount"] for line in plain["lines"]
    ]
    labor = {line["target_code"]: line for line in mapped["lines"] if line["kind"] == "labor"}
    assert labor["VP-CUT"]["description"] == "임률 · 절단·포밍 → 가공(004)"
    assert labor["VP-WELD"]["description"] == "임률 · 용접 → 제관 및 용접(005)"
    assert all(line["missing"] == [] for line in labor.values())
    assert mapped["needs_review"] is False  # 임시 연결이 아닌 대응은 "확인 필요"가 아니다


def test_assumed_process_mapping_is_calculated_with_review_note(
    make_client: MakeClient, test_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """QTE-03: 임시 연결 [가정]로 이은 공정은 계산하되 줄과 합계에 "확인 필요"가 붙는다.

    설정값으로 같은 대응을 적으면 확정이므로 메모가 없다(실패 경로 대신 경계 확인).
    """
    import app.companies.kyungdong.profile as profile_module

    monkeypatch.setattr(
        profile_module,
        "PROFILE",
        dataclasses.replace(profile_module.PROFILE, assumed_process_codes=frozenset({"VP-CUT"})),
    )
    client = admin_client(make_client, test_engine)
    setup_baseline(client, test_engine)
    file_id = ready_drawing(client, test_engine)
    with override_settings(company=B, **PROCESS_HOURS):
        assumed = quote(client, make_bom(client, file_id)["id"])
    assert assumed["status"] == "complete" and assumed["total_amount"] is not None
    assert assumed["needs_review"] is True
    lines = {line["target_code"]: line for line in assumed["lines"]}
    assert lines["VP-CUT"]["amount"] is not None and lines["VP-CUT"]["missing"] == []
    assert lines["VP-CUT"]["notes"] == [
        "[가정] 절단·포밍(VP-CUT) → 가공(004) 임시 연결로 계산했습니다(확인 필요)."
    ]
    assert assumed["review_notes"] == lines["VP-CUT"]["notes"]
    assert lines["VP-WELD"]["notes"] == []
    with override_settings(company=B, **PROCESS_HOURS, company_process_map='{"VP-CUT": "004"}'):
        confirmed = quote(client, make_bom(client, file_id)["id"])
    assert confirmed["needs_review"] is False


def test_unmapped_process_is_missing_input_not_zero(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """QTE-03 실패 경로: 대응이 안 되는 공정은 0원으로 빼지 않고 "빠진 입력값", 합계는 불완전."""
    client = admin_client(make_client, test_engine)
    setup_baseline(client, test_engine)
    file_id = ready_drawing(client, test_engine)
    with override_settings(company=B, **PROCESS_HOURS, company_process_map='{"VP-CUT": null}'):
        result = quote(client, make_bom(client, file_id)["id"])
    assert result["status"] == "incomplete"
    assert result["total_amount"] is None and result["subtotal_amount"] is None
    lines = {line["target_code"]: line for line in result["lines"]}
    cut = lines["VP-CUT"]
    assert cut["amount"] is None
    assert cut["description"] == "공정 · 절단·포밍 (표준 공정 대응 없음)"
    assert len(cut["missing"]) == 1
    assert cut["missing"][0].startswith("빠진 입력값: 공정 대응 없음(VP-CUT 절단·포밍)")
    # 대응되는 공정과 자재 줄은 그대로 계산된다
    assert lines["VP-WELD"]["amount"] is not None
    assert lines["일반관리비"]["missing"] == ["소계가 불완전해 계산하지 않았습니다."]


def test_process_mapped_to_outsourced_standard_uses_outsource_rate(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """QTE-03: 외주 표준 공정에 대응된 공정은 임률 대신 외주 가공 단가(없으면 빠진 입력값)."""
    client = admin_client(make_client, test_engine)
    setup_baseline(client, test_engine)
    file_id = ready_drawing(client, test_engine)
    with override_settings(company=B, **PROCESS_HOURS, company_process_map='{"VP-CUT": "003"}'):
        result = quote(client, make_bom(client, file_id)["id"])
    rows = [line for line in result["lines"] if line["target_code"] == "VP-CUT"]
    assert [r["kind"] for r in rows] == ["outsource"]
    assert rows[0]["description"] == "외주 가공 · 절단·포밍 → 소재 가공(003)"
    assert rows[0]["missing"] == ["빠진 입력값: 외주 가공 단가(17, VP-CUT)"]
    assert result["status"] == "incomplete"
