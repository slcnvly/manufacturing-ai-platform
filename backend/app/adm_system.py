"""시스템 설정 API (ADM-04). 현재 설정 조회와 업무 설정 일부 변경.

- 조회: 실행 환경(회사, 데이터 종류, 프로그램 버전, DB 구조 버전)과 각종 한도.
  보여 주는 항목은 아래 목록(LIMITS)에 적은 것뿐이다. **비밀값(API 키, DB 접속 정보, 비밀번호)은
  표시도 변경도 하지 않는다.** 목록에 없는 설정은 응답에 넣지 않는다.
- 변경: app/business_settings.py의 업무 설정(납기 임박 일수, 견적 유효 기간, 표준 대비 차이 기준)만.
  값을 비우면 기본값(환경변수)으로 돌아간다. 변경은 감사 로그에 남는다.
- 한도와 번호 접두어 같은 배포 설정은 화면에서 바꾸지 않는다(환경변수로만 정한다) [가정].
권한: 조회 ADM 읽기, 변경 ADM 쓰기(관리자).
"""

from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, StringConstraints
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app import business_settings
from app.audit import AuditContext, record_audit
from app.auth_deps import CurrentUser
from app.business_settings import SPEC_BY_KEY, SPECS, InvalidSetting, SettingSpec
from app.company import profile_for, with_cad_limits
from app.config import DataKind, Settings, get_settings
from app.db import get_db
from app.models import SystemSetting, User
from app.permissions import require_permission

router = APIRouter(prefix="/adm", tags=["adm"])

Reader = Annotated[CurrentUser, Depends(require_permission("ADM", "read"))]
Writer = Annotated[CurrentUser, Depends(require_permission("ADM", "write"))]
Db = Annotated[Session, Depends(get_db)]
AppSettings = Annotated[Settings, Depends(get_settings)]

APP_VERSION = "0.1.0"  # backend/pyproject.toml의 version과 같게 둔다(테스트가 확인한다)
UNKNOWN_KEY_DETAIL = "바꿀 수 없는 설정입니다."

# 화면에 보여 주는 한도(읽기 전용): (묶음, 이름, Settings 필드, 단위). 비밀값은 넣지 않는다.
LIMITS: tuple[tuple[str, str, str, str], ...] = (
    ("로그인", "유휴 만료", "session_idle_timeout_minutes", "분"),
    ("로그인", "절대 만료", "session_absolute_timeout_hours", "시간"),
    ("로그인", "비밀번호 최소 길이", "password_min_length", "자"),
    ("수주 업로드", "파일 크기 상한", "order_upload_max_file_bytes", "바이트"),
    ("수주 업로드", "행 수 상한", "order_upload_max_rows", "행"),
    ("도면", "파일 크기 상한", "cad_upload_max_file_bytes", "바이트"),
    ("도면", "변환 시간 상한", "cad_convert_timeout_seconds", "초"),
    ("도면", "추출 시간 상한", "cad_extract_timeout_seconds", "초"),
    ("AI Agent", "사용", "agent_enabled", ""),
    ("AI Agent", "모델", "openai_model", ""),
    ("AI Agent", "질문당 도구 호출 상한", "agent_max_tool_calls", "회"),
    ("AI Agent", "사용자당 시간당 질문 상한", "agent_hourly_questions_per_user", "건"),
    ("AI Agent", "하루 토큰 상한", "agent_daily_token_limit", "토큰"),
    ("AI Agent", "질문 시간 제한", "agent_question_timeout_seconds", "초"),
    ("설비 수집", "수신 끊김 판정", "iot_stale_after_seconds", "초"),
    ("번호 접두어", "원자재 LOT", "material_lot_prefix", ""),
    ("번호 접두어", "출하", "shipment_prefix", ""),
    ("번호 접두어", "제품 LOT", "product_lot_prefix", ""),
    ("번호 접두어", "작업지시", "work_order_prefix", ""),
    ("번호 접두어", "클레임", "claim_prefix", ""),
    ("번호 접두어", "견적", "qte_quote_no_prefix", ""),
)


class LimitOut(BaseModel):
    group: str
    name: str
    value: str
    unit: str


class EditableOut(BaseModel):
    key: str
    label: str
    description: str
    kind: str
    minimum: str
    maximum: str
    unit: str
    used_by: str
    # 지금 적용되는 값과 기본값(환경변수). overridden = 화면에서 바꾼 값이 적용 중
    value: str
    default: str
    overridden: bool
    updated_at: datetime | None
    updated_by: str | None


class SystemSettingsOut(BaseModel):
    company_name: str
    data_kind: DataKind
    app_version: str
    # DB 구조 버전(가장 최근에 적용된 migration)
    db_revision: str | None
    limits: list[LimitOut]
    editable: list[EditableOut]


class SettingUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # null이나 빈 문자열이면 기본값으로 되돌린다
    value: Annotated[str, StringConstraints(strip_whitespace=True, max_length=40)] | None


def _text(value: Any) -> str:
    if isinstance(value, bool):
        return "켜짐" if value else "꺼짐"
    return "" if value is None else str(value)


def _editable(db: Session, settings: Settings, spec: SettingSpec) -> EditableOut:
    row = db.get(SystemSetting, spec.key)
    current = business_settings.value(db, settings, spec.key)
    default = business_settings.default_of(settings, spec)
    updated_by = None
    if row is not None and row.updated_by is not None:
        updated_by = db.scalar(select(User.display_name).where(User.id == row.updated_by))
    return EditableOut(
        key=spec.key,
        label=spec.label,
        description=spec.description,
        kind=spec.kind,
        minimum=f"{spec.minimum.normalize():f}",
        maximum=f"{spec.maximum.normalize():f}",
        unit=spec.unit,
        used_by=spec.used_by,
        value=str(current),
        default=str(default),
        overridden=row is not None,
        updated_at=row.updated_at if row is not None else None,
        updated_by=updated_by,
    )


@router.get("/system-settings")
def get_system_settings(_: Reader, db: Db, settings: AppSettings) -> SystemSettingsOut:
    revision = db.execute(text("SELECT version_num FROM alembic_version")).scalar_one_or_none()
    # 도면 상한은 회사 기본값을 입힌 값(실제로 적용되는 값)을 보여 준다
    settings = with_cad_limits(settings)
    return SystemSettingsOut(
        company_name=profile_for(settings).display_name,
        data_kind=settings.data_kind,
        app_version=APP_VERSION,
        db_revision=revision,
        limits=[
            LimitOut(group=group, name=name, value=_text(getattr(settings, field)), unit=unit)
            for group, name, field, unit in LIMITS
        ],
        editable=[_editable(db, settings, spec) for spec in SPECS],
    )


@router.patch("/system-settings/{key}")
def update_system_setting(
    key: str, body: SettingUpdate, request: Request, current: Writer, db: Db, settings: AppSettings
) -> EditableOut:
    spec = SPEC_BY_KEY.get(key)
    if spec is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, UNKNOWN_KEY_DETAIL)
    row = db.scalars(
        select(SystemSetting).where(SystemSetting.key == key).with_for_update()
    ).one_or_none()
    before = {
        "value": str(business_settings.value(db, settings, key)),
        "overridden": row is not None,
    }
    if body.value is None or body.value == "":
        if row is None:
            return _editable(db, settings, spec)
        db.delete(row)
    else:
        try:
            parsed = business_settings.parse(spec, body.value)
        except InvalidSetting as exc:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None
        if row is not None and row.value == str(parsed):
            return _editable(db, settings, spec)
        if row is None:
            row = SystemSetting(key=key, value=str(parsed), updated_by=current.user.id)
            db.add(row)
        else:
            row.value = str(parsed)
            row.updated_by = current.user.id
            row.updated_at = datetime.now().astimezone()
    db.flush()
    after_row = db.get(SystemSetting, key)
    record_audit(
        db,
        AuditContext.from_request(request),
        action="system_setting.updated",
        target_type="system_setting",
        target_id=key,
        actor_user_id=current.user.id,
        before=before,
        after={
            "value": str(business_settings.value(db, settings, key)),
            "overridden": after_row is not None,
        },
    )
    db.commit()
    return _editable(db, settings, spec)
