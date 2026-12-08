"""이 회사의 설비 구성 (REQ-IOT). 값은 모두 가상(synthetic)이다."""

from tests.test_iot_equipment_config import companies_with_equipment

COMPANY = "onetouch"


def test_company_has_collected_equipment() -> None:
    """설비 구성과 가상 설비 구성이 있다(설비 수집 테스트가 빈 목록으로 지나가지 않게)."""
    assert COMPANY in companies_with_equipment()
