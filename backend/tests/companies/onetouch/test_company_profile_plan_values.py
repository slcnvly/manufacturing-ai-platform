"""회사 프로필의 계획서 값 테스트 (PRC-01, SHP-03, DSH-01, MST-02, DQ-01~05, REQ-IOT).

표준 공정이 없는 테스트 전용 회사와 달리, 표준 공정·검사 종류·설비 구성·데이터 유효성 목표를
계획서에서 채운 회사 프로필이 공통 코드에서 그대로 쓰이는지 본다.
회사 이름은 적지 않는다(설비 구성이 있는 회사 프로필을 고른다).
"""

from collections.abc import Callable
from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy import Engine

from app.company import (
    CompanyProfile,
    final_process_code,
    final_process_name,
    installed_companies,
    load_profile,
    resolve_process,
    undecided_label,
)
from app.config import get_settings
from tests.order_helpers import admin_client, override_settings

MakeClient = Callable[[], TestClient]


def _planned_profile() -> CompanyProfile:
    """설비 구성과 데이터 유효성 목표가 있는 회사 프로필."""
    for code in installed_companies():
        profile = load_profile(code)
        if profile.equipment and profile.data_quality_targets:
            return profile
    raise AssertionError("설비 구성과 데이터 유효성 목표가 있는 회사 프로필이 없습니다.")


def test_profile_has_process_flow_and_final_process() -> None:
    """PRC-01: 계획서 8단계에 묶음·포장(회신)을 더한 9단계이고, 묶음·포장에서 끝난다."""
    profile = _planned_profile()
    codes = [process.code for process in profile.standard_processes]
    assert len(codes) == 9 and len(set(codes)) == 9
    assert final_process_code(profile) in codes
    assert final_process_name(profile) == "묶음·포장"
    assert final_process_name(profile) != undecided_label(profile)
    # 외주 공정은 계획서에 없어 두지 않았다
    assert not [process for process in profile.standard_processes if process.outsourced]


def test_standard_process_codes_resolve_and_unknown_code_is_unmapped() -> None:
    """PRC-01: 표준 공정 코드는 그대로 대응되고, 목록에 없는 코드는 "대응 없음"이다."""
    profile = _planned_profile()
    settings = get_settings().model_copy(update={"company": profile.code})
    for process in profile.standard_processes:
        resolution = resolve_process(settings, process.code)
        assert resolution.status == "mapped"
        assert resolution.standard == process
        assert resolution.assumed is False
    assert resolve_process(settings, "NO-SUCH-PROCESS").status == "unmapped"


def test_inspection_types_have_shipment_gate() -> None:
    """SHP-03: 원자재 검사와, 출하 조건이 되는 제품 검사가 있다."""
    profile = _planned_profile()
    targets = {t.target for t in profile.inspection_types}
    assert targets == {"material_lot", "production_order"}
    assert [t for t in profile.inspection_types if t.required_for_shipment]
    assert len({t.code for t in profile.inspection_types}) == len(profile.inspection_types)


def test_data_quality_targets_are_five_with_references() -> None:
    """DQ-01~05: 데이터 유효성 목표 5종. 숫자 목표 4개는 95%, 1개는 판정 항목이다."""
    targets = _planned_profile().data_quality_targets
    assert len(targets) == 5
    assert len({t.code for t in targets}) == 5
    assert [t.target_percent for t in targets if t.target_percent is not None] == [Decimal(95)] * 4
    assert len([t for t in targets if t.target_percent is None]) == 1
    assert all(t.reference and t.method for t in targets)


def test_equipment_spec_periods_and_unique_codes() -> None:
    """REQ-IOT: 설비 구성. 공정 값은 0.5초, 상태 센서는 1초, 검사 장비는 건별 수집이다."""
    equipment = _planned_profile().equipment
    assert len({spec.code for spec in equipment}) == len(equipment)
    periods = {spec.source: spec.period_seconds for spec in equipment}
    assert periods["plc"] == Decimal("0.5")
    assert periods["sensor"] == Decimal(1)
    assert periods["vision"] is None and periods["scale"] is None
    assert all(spec.signals and spec.reference for spec in equipment)


def test_process_rows_appear_on_production_status(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """DSH-01: 공정 목록이 있는 회사는 자료가 0건이어도 생산현황에 공정별 줄이 나온다."""
    profile = _planned_profile()
    client = admin_client(make_client, test_engine)
    with override_settings(company=profile.code):
        with_processes = client.get("/dsh/production")
    without = client.get("/dsh/production")
    assert with_processes.status_code == 200 and without.status_code == 200
    assert _process_names(with_processes.json()) == [p.name for p in profile.standard_processes]
    assert _process_names(without.json()) == []


def _process_names(body: dict[str, object]) -> list[str]:
    rows = body["processes"]
    assert isinstance(rows, list)
    return [row["process_name"] for row in rows]
