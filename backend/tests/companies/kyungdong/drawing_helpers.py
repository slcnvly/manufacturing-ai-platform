"""도면 테스트 도우미: 도면 정의와 가상 도면 생성기가 있는 회사를 찾는다(회사 이름을 적지 않는다).

- 공통 엔진 테스트는 테스트 전용 회사의 도면 정의(tests/company_fixtures/testco/drawing.py)로 돈다.
- 한 회사의 도면 규칙·가상 도면에 대한 테스트는 fixture `company_drawing`으로 그 회사의 도면 정의를
  테스트 전용 회사 프로필에 붙여서 돈다(공정·검사·양식 같은 나머지 값은 테스트 전용 회사 그대로).
"""

import importlib
from types import ModuleType
from typing import Any

from app.cad_features import DrawingSpec
from app.company import installed_companies, load_profile
from simulator.company_modules import company_module
from tests.conftest import TEST_COMPANY


def drawing_company() -> str:
    """도면 정의와 가상 도면 생성기(simulator/<회사>/cad.py)가 모두 있는 실제 회사."""
    for code in installed_companies():
        if code == TEST_COMPANY:
            continue
        if load_profile(code).drawing.features and company_module(code, "cad") is not None:
            return code
    raise AssertionError("도면 정의와 가상 도면 생성기가 있는 회사가 없습니다.")


def company_drawing_spec() -> DrawingSpec:
    return load_profile(drawing_company()).drawing


def generator(name: str) -> Any:
    """그 회사의 가상 데이터 생성기 모듈(simulator/<회사>/<이름>.py)."""
    module = company_module(drawing_company(), name)
    assert isinstance(module, ModuleType), name
    return module


def rules() -> Any:
    """그 회사의 도면 글자 규칙 모듈."""
    return importlib.import_module(company_drawing_spec().rules_module)
