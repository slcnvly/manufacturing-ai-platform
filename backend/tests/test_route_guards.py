"""권한 검사 강제 테스트 (ADM-01).

앱에 등록된 모든 경로를 나열해, 공개 허용 목록 외의 모든 경로에 권한 검사 dependency가
붙어 있는지 확인한다. 새 API를 만들고 권한 검사를 빠뜨리면 이 테스트가 실패한다.

FastAPI 0.162부터 include_router로 붙인 경로는 app.routes에 바로 펼쳐지지 않으므로
공개 API fastapi.routing.iter_route_contexts로 실제 경로(prefix 포함)를 나열한다.
"""

from collections.abc import Callable, Iterator
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.dependencies.models import Dependant
from fastapi.routing import APIRoute, RouteContext, iter_route_contexts
from fastapi.testclient import TestClient

from app.config import Settings, get_settings
from app.main import create_app, public_paths

# 공개 허용 목록(테스트에 고정). API 문서 경로는 설정이 켜져 있을 때만 허용된다.
EXPECTED_PUBLIC = {"/health", "/auth/login", "/auth/environment"}
DOCS_PATHS = {"/docs", "/redoc", "/openapi.json"}
# 비밀번호 변경 필요 상태에서도 통과시키는 dependency를 쓸 수 있는 경로
PASSWORD_CHANGE_ALLOWED = {"/auth/me", "/auth/password", "/auth/logout"}


def route_contexts(app: FastAPI) -> list[RouteContext]:
    return list(iter_route_contexts(app.routes))


def _calls(dependant: Dependant) -> Iterator[Callable[..., Any]]:
    for sub in dependant.dependencies:
        if sub.call is not None:
            yield sub.call
        yield from _calls(sub)


def _has_marker(ctx: RouteContext, marker: str) -> bool:
    return any(getattr(c, marker, False) for c in _calls(ctx.dependant))


def _settings(docs: bool) -> Settings:
    return get_settings().model_copy(update={"api_docs_enabled": docs})


def _unguarded_routes(app: FastAPI, allowed_public: set[str]) -> list[str]:
    problems = []
    for ctx in route_contexts(app):
        path = ctx.path or ""
        if path in allowed_public:
            continue
        if not isinstance(ctx.original_route, APIRoute):
            problems.append(f"{path}: 권한 검사를 붙일 수 없는 경로")
            continue
        if _has_marker(ctx, "__permission_check__"):
            continue
        if path in PASSWORD_CHANGE_ALLOWED and _has_marker(ctx, "__password_change_allowed__"):
            continue
        problems.append(f"{sorted(ctx.methods or ())} {path}: 권한 검사 없음")
    return problems


def test_route_enumeration_finds_included_routers() -> None:
    """나열 방식이 include_router 경로를 실제로 찾는지 먼저 확인한다(빈 목록으로 통과 방지)."""
    paths = {ctx.path for ctx in route_contexts(create_app(_settings(False)))}
    assert {"/auth/login", "/auth/me", "/admin/users", "/admin/audit-logs"} <= paths


@pytest.mark.parametrize("docs", [False, True])
def test_every_non_public_route_has_permission_check(docs: bool) -> None:
    settings = _settings(docs)
    allowed = EXPECTED_PUBLIC | (DOCS_PATHS if docs else set())
    assert public_paths(settings) == allowed

    assert _unguarded_routes(create_app(settings), allowed) == []


@pytest.mark.parametrize("docs", [False, True])
def test_public_routes_exist_as_declared(docs: bool) -> None:
    paths = {ctx.path for ctx in route_contexts(create_app(_settings(docs)))}

    assert EXPECTED_PUBLIC <= paths
    assert DOCS_PATHS & paths == (DOCS_PATHS if docs else set())


def test_password_change_allowed_dependency_only_on_three_paths() -> None:
    for ctx in route_contexts(create_app(_settings(True))):
        if not isinstance(ctx.original_route, APIRoute):
            continue
        if _has_marker(ctx, "__password_change_allowed__") and not _has_marker(
            ctx, "__permission_check__"
        ):
            assert ctx.path in PASSWORD_CHANGE_ALLOWED, ctx.path


def test_detector_flags_unguarded_route() -> None:
    """실패 경로: 권한 검사가 없는 경로를 추가하면 검출된다."""
    app = create_app(_settings(False))

    @app.get("/unguarded")
    def unguarded() -> dict[str, str]:
        return {}

    assert _unguarded_routes(app, EXPECTED_PUBLIC) == ["['GET'] /unguarded: 권한 검사 없음"]


@pytest.mark.parametrize("docs", [False, True])
def test_docs_endpoints_follow_setting(docs: bool) -> None:
    with TestClient(create_app(_settings(docs))) as client:
        for path in DOCS_PATHS:
            assert client.get(path).status_code == (200 if docs else 404), path
