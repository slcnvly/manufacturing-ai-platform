"""역할과 상위 메뉴별 권한표. 권한 정의는 이 파일 한 곳에만 둔다.

역할과 권한표는 실제 조직 확인 전 임시값이다(회사별 요구사항 문서의 확인 필요 목록).
권한 검사는 백엔드에서 한다. 프런트엔드의 메뉴 숨김은 /auth/me의 permissions를 쓰는 편의 기능이다.
"""

from collections.abc import Callable, Mapping
from typing import Annotated, Literal

from fastapi import Depends, HTTPException, status

from app.auth_deps import CurrentUser, require_authenticated

Level = Literal["read", "write"]

ADMIN_ROLE = "admin"

# 역할 코드 → 화면 표시 이름
ROLES: dict[str, str] = {
    "admin": "관리자",
    "estimator": "영업·견적",
    "production": "생산·품질",
    "logistics": "입고·출하",
    "viewer": "조회",
}


def role_names(labels: Mapping[str, str]) -> dict[str, str]:
    """역할 코드 → 표시 이름. labels(회사 프로필의 role_labels)에 있는 역할만 그 이름으로 바꾼다.

    역할 코드와 권한표는 두 회사 공통이다(회사가 바꿀 수 있는 것은 표시 이름뿐).
    """
    return {code: labels.get(code) or name for code, name in ROLES.items()}


# 상위 메뉴 코드(요구사항 ID 앞부분) → 메뉴 이름. 순서는 화면 메뉴 순서와 같다.
MENUS: dict[str, str] = {
    "DSH": "AI 대시보드",
    "INB": "입고재고관리",
    "QTE": "수주견적AI관리",
    "SHP": "출하물류관리",
    "PRC": "공정관리",
    "ADM": "사용자/시스템관리",
    "MST": "기준정보관리",
    "HUB": "데이터허브관리",
    "AGT": "AI Agent 통합관리",
    "KPI": "KPI관리",
}

# 역할 × 상위 메뉴 권한. 없는 메뉴는 접근 불가. write는 read를 포함한다.
_W: Level = "write"
_R: Level = "read"
PERMISSIONS: dict[str, dict[str, Level]] = {
    "admin": {m: _W for m in MENUS},
    "estimator": {
        "DSH": _R,
        "INB": _R,
        "QTE": _W,
        "SHP": _R,
        "PRC": _R,
        "MST": _R,
        "HUB": _R,
        "AGT": _W,
        "KPI": _R,
    },
    "production": {
        "DSH": _R,
        "INB": _R,
        "QTE": _R,
        "SHP": _R,
        "PRC": _W,
        "MST": _R,
        "HUB": _R,
        "AGT": _W,
        "KPI": _R,
    },
    "logistics": {
        "DSH": _R,
        "INB": _W,
        "SHP": _W,
        "PRC": _R,
        "MST": _R,
        "HUB": _R,
        "AGT": _W,
        "KPI": _R,
    },
    "viewer": {
        "DSH": _R,
        "INB": _R,
        "QTE": _R,
        "SHP": _R,
        "PRC": _R,
        "MST": _R,
        "HUB": _R,
        "AGT": _R,
        "KPI": _R,
    },
}

FORBIDDEN_DETAIL = "이 기능을 사용할 권한이 없습니다."

# 메뉴 권한보다 좁은 동작 권한(사용자 결정 2026-11-22): 같은 메뉴 안에서 동작마다 역할이 다르다.
# 검사 결과 등록은 생산·품질, 출하 등록은 입고·출하. 품질 전용 역할은 없다(역할 체계 확인 항목).
ACTIONS: dict[str, frozenset[str]] = {
    "inspection.write": frozenset({"admin", "production"}),
    "shipment.write": frozenset({"admin", "logistics"}),
    # 수주 엑셀 올리기·확정·취소: 관리자와 견적 담당 [가정] (사용자 결정 2026-12-08).
    # 데이터허브의 다른 쓰기(문서, 기초데이터)는 그대로 관리자만이다.
    "order_import.write": frozenset({"admin", "estimator"}),
    # 작업지시가 따를 도면·개정의 승인(현장 화면) [가정: 관리자와 견적 담당]
    "drawing.approve": frozenset({"admin", "estimator"}),
}


def has_action(role: str, action: str) -> bool:
    return role in ACTIONS.get(action, frozenset())


def actions_for(role: str) -> list[str]:
    return sorted(action for action, roles in ACTIONS.items() if role in roles)


def has_permission(role: str, menu: str, level: Level) -> bool:
    granted = PERMISSIONS.get(role, {}).get(menu)
    if granted is None:
        return False
    return level == "read" or granted == "write"


# 단가·견적 금액·실제 원가를 볼 수 있는 역할(사용자 승인 2026-11-11).
# estimator = 양식의 "견적 담당", production = "생산·품질 관리자"에 대응한다.
# 역할 6종 교체는 미팅 후. 회사가 더 좁게 정할 수 있다(회사 프로필의 price_view_roles).
PRICE_VIEW_ROLES = frozenset({"admin", "production", "estimator"})
PRICE_HIDDEN_TEXT = "(권한 없음)"


def can_view_prices(role: str) -> bool:
    """단가·금액·원가 열람 판단. 화면 API와 Agent 도구가 모두 이 함수를 쓴다."""
    from app.company import profile_for
    from app.config import get_settings

    return role in (profile_for(get_settings()).price_view_roles or PRICE_VIEW_ROLES)


def permissions_for(role: str) -> dict[str, Level]:
    return dict(PERMISSIONS.get(role, {}))


def _mark_permission_check[F: Callable[..., object]](func: F) -> F:
    # 권한 검사 강제 테스트(tests/test_route_guards.py)가 이 표식으로 검사 여부를 확인한다.
    setattr(func, "__permission_check__", True)  # noqa: B010
    return func


def require_permission(menu: str, level: Level) -> Callable[[CurrentUser], CurrentUser]:
    """업무 API용 dependency: 상위 메뉴 권한이 없으면 403."""
    if menu not in MENUS:
        raise ValueError(f"unknown menu code: {menu}")

    @_mark_permission_check
    def dependency(
        current: Annotated[CurrentUser, Depends(require_authenticated)],
    ) -> CurrentUser:
        if not has_permission(current.user.role, menu, level):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=FORBIDDEN_DETAIL)
        return current

    return dependency


def require_action(action: str) -> Callable[[CurrentUser], CurrentUser]:
    """동작 권한 dependency: ACTIONS에 적힌 역할이 아니면 403."""
    if action not in ACTIONS:
        raise ValueError(f"unknown action: {action}")

    @_mark_permission_check
    def dependency(
        current: Annotated[CurrentUser, Depends(require_authenticated)],
    ) -> CurrentUser:
        if not has_action(current.user.role, action):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=FORBIDDEN_DETAIL)
        return current

    return dependency


@_mark_permission_check
def require_admin(
    current: Annotated[CurrentUser, Depends(require_authenticated)],
) -> CurrentUser:
    """관리 API(ADM-01, ADM-02)용 dependency: admin 역할만 허용."""
    if current.user.role != ADMIN_ROLE:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=FORBIDDEN_DETAIL)
    return current
