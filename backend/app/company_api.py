"""회사 폴더에 있는 API(한 회사만 쓰는 기능)를 앱에 붙이는 자리.

회사 전용 기능의 모듈은 회사 폴더(app/companies/<회사>/)에 있고, 회사 프로필의 api_modules에
모듈 경로를 적는다. 그 모듈은 `router`(APIRouter)를 내놓는다.
- 앱은 설정된 회사의 프로필에 적힌 모듈만 읽어 붙인다(app/main.py). 다른 회사의 실행 환경에는
  그 주소가 없다(404).
- 각 모듈의 router는 require_company_api(__name__)를 의존성으로 건다. 회사 프로필에 그 모듈이
  없으면 404다(자동 테스트처럼 한 앱에 여러 회사의 경로가 붙어 있을 때도 다른 회사에는 열지 않는다).
"""

import importlib
from collections.abc import Callable
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status

from app.company import profile_for
from app.config import Settings, get_settings

NOT_FOUND_DETAIL = "Not Found"

# 모듈 경로 → 그 모듈의 회사 조건 검사(모듈마다 하나)
COMPANY_API_GUARDS: dict[str, Callable[[Settings], None]] = {}


def require_company_api(module: str) -> Callable[[Settings], None]:
    """설정된 회사의 프로필(api_modules)에 이 모듈이 없으면 404."""
    if module not in COMPANY_API_GUARDS:

        def check(settings: Annotated[Settings, Depends(get_settings)]) -> None:
            if module not in profile_for(settings).api_modules:
                raise HTTPException(status.HTTP_404_NOT_FOUND, NOT_FOUND_DETAIL)

        COMPANY_API_GUARDS[module] = check
    return COMPANY_API_GUARDS[module]


def company_routers(modules: tuple[str, ...]) -> list[APIRouter]:
    """회사 프로필의 api_modules에 적힌 모듈의 router 목록(적힌 순서)."""
    routers: list[APIRouter] = []
    for path in modules:
        router = importlib.import_module(path).router
        assert isinstance(router, APIRouter)
        routers.append(router)
    return routers
