"""인증 API: 로그인, 로그아웃, 현재 사용자, 본인 비밀번호 변경 (ADM-01, ADM-02).

- 로그인 실패 메시지는 아이디 존재 여부·비활성 여부를 드러내지 않는 하나의 문구로 통일한다.
- 세션 토큰 원문은 쿠키로만 내려보내고 DB에는 SHA-256만 저장한다.
- 비밀번호·토큰·해시는 로그·응답·감사 로그 어디에도 남기지 않는다.
"""

from datetime import timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field, SecretStr
from sqlalchemy import func, insert, select, update
from sqlalchemy.orm import Session

from app import business_settings, login_guard
from app.audit import AuditContext, record_audit, user_snapshot
from app.auth_deps import (
    SESSION_COOKIE_NAME,
    CurrentUser,
    require_authenticated_allow_password_change,
)
from app.company import final_process_name, final_stage_label, profile_for, undecided_label
from app.company import terms as company_terms
from app.config import DataKind, Settings, get_settings
from app.db import get_db
from app.models import User, UserSession
from app.order_delivery import headers
from app.permissions import Level, actions_for, can_view_prices, permissions_for, role_names
from app.security import (
    RAW_PASSWORD_INPUT_MAX,
    PasswordPolicyError,
    generate_session_token,
    hash_password,
    hash_session_token,
    verify_dummy_password,
    verify_password,
)
from app.user_ops import revoke_sessions, set_password

router = APIRouter(prefix="/auth", tags=["auth"])

LOGIN_FAILED_DETAIL = "아이디 또는 비밀번호가 올바르지 않습니다."
CURRENT_PASSWORD_WRONG_DETAIL = "현재 비밀번호가 올바르지 않습니다."


class LoginRequest(BaseModel):
    login_id: str = Field(min_length=1, max_length=64)
    password: SecretStr = Field(min_length=1, max_length=RAW_PASSWORD_INPUT_MAX)


class PasswordChangeRequest(BaseModel):
    current_password: SecretStr = Field(min_length=1, max_length=RAW_PASSWORD_INPUT_MAX)
    new_password: SecretStr = Field(min_length=1, max_length=RAW_PASSWORD_INPUT_MAX)


class MeResponse(BaseModel):
    id: int
    login_id: str
    display_name: str
    role: str
    role_name: str
    must_change_password: bool
    # 상위 메뉴 코드 → read/write. 없는 메뉴는 권한 없음. 프런트 메뉴 숨김용(검사는 백엔드).
    permissions: dict[str, Level]
    # 메뉴 권한보다 좁은 동작 권한(예: inspection.write). 프런트 버튼 숨김용(검사는 백엔드).
    actions: list[str]
    # 데이터 종류(가상 / 실제)와 이 실행 환경의 회사 표시 이름(회사 프로필). 화면 상단 표시용.
    data_kind: DataKind
    company_name: str
    # 회사 폴더 이름(회사 프로필의 code). 프런트가 이 회사만 쓰는 화면(src/companies/<값>)을 고른다
    company_code: str
    # 회사별 말(app/company.py TERM_KEYS)과 마지막 공정 이름. 회사 프로필에 없으면 undecided_label.
    terms: dict[str, str]
    final_process_name: str
    # 화면에서 마지막 단계를 부르는 짧은 말(열 이름·꼬리표). 프로필에 없으면 마지막 공정 이름
    final_stage_label: str
    undecided_label: str
    # 추적 구조(회사 프로필): 수주 1건에 만드는 일이 여러 건인가, 한 건에 제품 LOT이 여러 개인가
    many_work_orders: bool
    many_lots: bool
    # 이 회사가 쓰는 양식 가져오기(HUB-01 탭). 없는 양식은 탭을 숨긴다(API도 404).
    import_forms: list[str]
    # 수주 엑셀 자리에서 함께 받는 납기·출하일 양식의 머리글(회사 프로필). 없으면 빈 목록
    delivery_form_headers: list[str]
    # 납기 비율을 숨긴 환경이면 False. 화면은 건마다의 납기와 늦은 날수도 함께 숨긴다(ADM-04)
    due_dates_visible: bool
    # 건의 이름 칸의 머리글. 실제 자료를 납기·출하일 양식으로 넣은 회사는 그 칸에 현장 이름이 있다
    product_label: str
    # 현장 단위 견적 구조(현장·현장 도면·부재 목록·중량 단가 견적)를 쓰는 회사인가
    site_quotes: bool
    # 견적 작성 화면(값의 상태: 확실·추정·없음)이 있는 회사인가, 이 사용자가 금액을 볼 수 있는가
    estimates: bool
    can_view_prices: bool
    # 바깥 상태 서버에서 라인 상태를 읽는 회사인가(회사 프로필에 상태 원본 모듈이 있다, DSH-03)
    ext_status: bool
    # 이 회사에서 닫아 둔 기능(요구사항 ID → 안내). 메뉴에서 숨기고 직접 열면 안내만 보인다
    closed_features: dict[str, str]
    # 출하 화면의 칸 순서와 머리글([칸, 머리글]의 목록, 회사 프로필). 비어 있으면 공통 기본 순서,
    # 출하 줄 쪽이 비어 있으면 출하 줄을 보여 주지 않는다
    shipment_columns: list[list[str]]
    shipment_line_columns: list[list[str]]
    # 왼쪽 메뉴에서 기능을 부르는 이 회사의 말(요구사항 ID → 이름). 없는 기능은 기능 목록의 이름
    feature_labels: dict[str, str]
    # 한 메뉴 줄로 합친 기능(합쳐진 요구사항 ID → 남는 요구사항 ID). 합쳐진 쪽은 메뉴에 없다
    merged_features: dict[str, str]
    # 맨 위에 요약을 보여 주는 목록 화면(app/list_summary.py SCREENS의 이름). 없으면 요약이 없다
    list_summaries: list[str]
    # 현장 화면(/pop)을 쓰는 회사인가(회사 프로필의 field_screens)
    field_screens: bool


def _me(db: Session, user: User, settings: Settings) -> MeResponse:
    profile = profile_for(settings)
    names_are_sites = settings.data_kind == "real" and profile.delivery_form is not None
    return MeResponse(
        id=user.id,
        login_id=user.login_id,
        display_name=user.display_name,
        role=user.role,
        role_name=role_names(profile.role_labels).get(user.role, user.role),
        must_change_password=user.must_change_password,
        permissions=permissions_for(user.role),
        actions=actions_for(user.role),
        data_kind=settings.data_kind,
        company_name=profile.display_name,
        company_code=profile.code,
        terms=company_terms(profile),
        final_process_name=final_process_name(profile),
        final_stage_label=final_stage_label(profile),
        undecided_label=undecided_label(profile),
        many_work_orders=profile.work_orders_per_order == "many",
        many_lots=profile.lots_per_work_order == "many",
        import_forms=sorted(profile.import_forms),
        delivery_form_headers=[
            *(headers(profile.delivery_form) if profile.delivery_form is not None else ())
        ],
        due_dates_visible=business_settings.delivery_rate_visible(db, settings),
        product_label="현장" if names_are_sites else "제품",
        site_quotes=bool(profile.weight_quote_module),
        estimates=bool(profile.estimate_module),
        can_view_prices=can_view_prices(user.role),
        ext_status=bool(profile.ext_status_module),
        closed_features=dict(profile.closed_features),
        shipment_columns=[list(pair) for pair in profile.shipment_columns],
        shipment_line_columns=[list(pair) for pair in profile.shipment_line_columns],
        feature_labels=dict(profile.feature_labels),
        merged_features=dict(profile.merged_features),
        list_summaries=sorted(profile.list_summaries),
        field_screens=profile.field_screens is not None,
    )


def _set_session_cookie(response: Response, token: str, settings: Settings) -> None:
    response.set_cookie(
        SESSION_COOKIE_NAME,
        token,
        # 쿠키 수명 = 절대 만료 시간. 유휴 만료는 서버가 판단한다.
        max_age=settings.session_absolute_timeout_hours * 3600,
        path="/",
        httponly=True,
        samesite="lax",
        secure=settings.session_cookie_secure,
    )


def _delete_session_cookie(response: Response, settings: Settings) -> None:
    response.delete_cookie(
        SESSION_COOKIE_NAME,
        path="/",
        httponly=True,
        samesite="lax",
        secure=settings.session_cookie_secure,
    )


@router.post("/login")
def login(
    body: LoginRequest,
    request: Request,
    response: Response,
    db: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> MeResponse:
    ctx = AuditContext.from_request(request)
    login_id = body.login_id.strip().lower()
    password = body.password.get_secret_value()

    user = db.scalars(select(User).where(User.login_id == login_id)).one_or_none()
    user_id = None if user is None else user.id
    # 잠겨 있으면 비밀번호를 맞춰 보지 않는다. 응답은 틀렸을 때와 같다(잠금 여부를 알리지 않는다).
    lock = login_guard.locked_by(db, settings, user_id, ctx.client_ip)
    if lock is not None:
        verify_dummy_password()  # 응답 시간으로 잠금 여부가 드러나지 않게 같은 일을 한다
        record_audit(
            db,
            ctx,
            action="auth.login_locked",
            target_type="user",
            target_id=user_id,
            after={"reason": lock},
        )
        db.commit()
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=LOGIN_FAILED_DETAIL)
    reason: str | None
    if user is None:
        verify_dummy_password()
        reason = "unknown_login_id"
    elif not verify_password(password, user.password_hash, settings):
        reason = "invalid_password"
    elif not user.is_active:
        reason = "inactive_user"
    else:
        reason = None

    if reason is not None or user is None:
        # 존재하지 않는 아이디는 입력값을 저장하지 않는다(아이디 칸에 비밀번호를 넣었을 수 있음).
        record_audit(
            db,
            ctx,
            action="auth.login_failed",
            target_type="user",
            target_id=user.id if user is not None else None,
            after={"reason": reason},
        )
        login_guard.record(db, user_id, ctx.client_ip, succeeded=False)
        db.commit()
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=LOGIN_FAILED_DETAIL)

    login_guard.record(db, user.id, ctx.client_ip, succeeded=True)
    # 요청에 딸려 온 기존 세션은 폐기하고 항상 새 토큰을 발급한다(세션 고정 방지).
    previous_token = request.cookies.get(SESSION_COOKIE_NAME)
    if previous_token:
        db.execute(
            update(UserSession)
            .where(
                UserSession.token_hash == hash_session_token(previous_token),
                UserSession.revoked_at.is_(None),
            )
            .values(revoked_at=func.now())
        )
    token = generate_session_token()
    db.execute(
        insert(UserSession).values(
            token_hash=hash_session_token(token),
            user_id=user.id,
            absolute_expires_at=func.now()
            + timedelta(hours=settings.session_absolute_timeout_hours),
        )
    )
    record_audit(
        db,
        ctx,
        action="auth.login_succeeded",
        target_type="user",
        target_id=user.id,
        actor_user_id=user.id,
    )
    db.commit()
    _set_session_cookie(response, token, settings)
    return _me(db, user, settings)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(
    request: Request,
    current: Annotated[CurrentUser, Depends(require_authenticated_allow_password_change)],
    db: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> Response:
    db.execute(
        update(UserSession)
        .where(UserSession.id == current.session_id)
        .values(revoked_at=func.now())
    )
    record_audit(
        db,
        AuditContext.from_request(request),
        action="auth.logout",
        target_type="user",
        target_id=current.user.id,
        actor_user_id=current.user.id,
    )
    db.commit()
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    _delete_session_cookie(response, settings)
    return response


class EnvironmentResponse(BaseModel):
    # 이 서버가 어느 회사·어떤 데이터 종류인지(로그인 화면 표시용). 계정은 환경(DB)마다 따로다.
    company_name: str
    data_kind: DataKind


@router.get("/environment")
def environment(settings: Annotated[Settings, Depends(get_settings)]) -> EnvironmentResponse:
    """로그인 전에도 볼 수 있다(공개 경로). 회사 표시 이름과 데이터 종류만 돌려준다."""
    return EnvironmentResponse(
        company_name=profile_for(settings).display_name, data_kind=settings.data_kind
    )


@router.get("/me")
def me(
    current: Annotated[CurrentUser, Depends(require_authenticated_allow_password_change)],
    settings: Annotated[Settings, Depends(get_settings)],
    db: Annotated[Session, Depends(get_db)],
) -> MeResponse:
    return _me(db, current.user, settings)


@router.post("/password", status_code=status.HTTP_204_NO_CONTENT)
def change_password(
    body: PasswordChangeRequest,
    request: Request,
    current: Annotated[CurrentUser, Depends(require_authenticated_allow_password_change)],
    db: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> None:
    """본인 비밀번호 변경. 성공 시 현재 세션을 제외한 모든 세션을 무효화한다."""
    user = current.user
    if not verify_password(body.current_password.get_secret_value(), user.password_hash, settings):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=CURRENT_PASSWORD_WRONG_DETAIL
        )
    try:
        new_hash = hash_password(body.new_password.get_secret_value(), settings)
    except PasswordPolicyError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from None

    before = user_snapshot(user)
    set_password(
        db,
        user_id=user.id,
        password_hash=new_hash,
        must_change_password=False,
        updated_by=user.id,
    )
    after = user_snapshot(user)
    revoke_sessions(db, user_id=user.id, except_session_id=current.session_id)
    record_audit(
        db,
        AuditContext.from_request(request),
        action="auth.password_changed",
        target_type="user",
        target_id=user.id,
        actor_user_id=user.id,
        before=before,
        after=after,
    )
    db.commit()
