"""회사별 가상 데이터 생성기 찾기.

회사마다 다른 생성기(가상 도면, 가상 양식, 가상 견적 흐름, 가상 설비)는 회사 폴더
simulator/<회사>/ 에 있다. 공통 이름(python -m simulator.cad 등)은 지금 실행 환경의 회사
(설정 COMPANY)의 생성기로 넘긴다. 그 회사에 해당 생성기가 없으면 실행하지 않는다
(다른 회사의 가상 데이터를 대신 만들지 않는다).
"""

import importlib
import sys
from collections.abc import Sequence
from types import ModuleType

NOT_AVAILABLE = 3  # 이 회사에는 해당 생성기가 없다


def company_module(company: str, name: str) -> ModuleType | None:
    """simulator.<회사>.<이름> 모듈. 없으면 None."""
    target = f"simulator.{company}.{name}"
    try:
        return importlib.import_module(target)
    except ModuleNotFoundError as exc:
        if exc.name in (target, f"simulator.{company}"):
            return None
        raise


def run(name: str, argv: Sequence[str] | None = None) -> int:
    """지금 회사의 생성기 main()을 실행한다. 없으면 안내를 내고 NOT_AVAILABLE."""
    from app.config import get_settings

    module = company_module(get_settings().company, name)
    if module is None:
        print(f"이 회사에는 가상 데이터 생성기 '{name}'이(가) 없습니다.", file=sys.stderr)
        return NOT_AVAILABLE
    return int(module.main(argv))
