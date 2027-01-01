"""ORM 모델(ADM-01, ADM-02, MST-03, HUB-01, HUB-02).

스키마 변경은 반드시 Alembic migration으로 한다.

시각 컬럼의 값은 모두 DB의 now()로 채운다(앱 시계를 쓰지 않는다. docs/decisions.md).
"""

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    LargeBinary,
    MetaData,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import INET, JSONB
from sqlalchemy.dialects.postgresql.base import ischema_names
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.types import UserDefinedType

# 문서 검색(RAG) 임베딩 벡터의 차원. 열 형식에 들어가므로 바꾸려면 migration이 필요하다.
EMBEDDING_DIMENSIONS = 1536


class Vector(UserDefinedType[str]):
    """pgvector의 vector(n) 열. 값은 '[0.1,0.2,…]' 글자로 주고받는다(별도 라이브러리 없이)."""

    cache_ok = True

    def __init__(self, dimensions: int | str | None = None) -> None:
        self.dimensions = None if dimensions is None else int(dimensions)

    def get_col_spec(self, **_: Any) -> str:
        return "vector" if self.dimensions is None else f"vector({self.dimensions})"


# DB에서 열 형식을 읽을 때(모델과 migration 비교) vector를 아는 형식으로 다룬다.
ischema_names["vector"] = Vector


NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    login_id: Mapped[str] = mapped_column(String(64), unique=True)
    display_name: Mapped[str] = mapped_column(String(100))
    # argon2 해시. 로그·응답·감사 로그 어디에도 내보내지 않는다.
    password_hash: Mapped[str] = mapped_column(Text)
    # 역할 코드는 app/permissions.py에서 검증한다(임시 역할이라 DB CHECK 제약은 두지 않음).
    role: Mapped[str] = mapped_column(String(32))
    is_active: Mapped[bool] = mapped_column(Boolean, server_default="true")
    must_change_password: Mapped[bool] = mapped_column(Boolean, server_default="false")
    password_changed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    # CLI로 만든 사용자는 작성자가 없다(NULL).
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))
    updated_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))
    # 관리자가 로그인 잠금을 푼 시각. 이 시각까지의 실패는 잠금 판단에 세지 않는다.
    login_unlocked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class UserSession(Base):
    __tablename__ = "sessions"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    # 세션 토큰의 SHA-256(hex). 원문 토큰은 저장하지 않는다.
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    # created_at + 절대 만료 시간. 활동해도 연장하지 않는다.
    absolute_expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class LoginAttempt(Base):
    """로그인 시도 기록(잠금 판단용). 입력한 아이디·비밀번호는 저장하지 않는다.

    user_id는 있는 계정에 대한 시도일 때만 채운다(없는 아이디는 접속 주소로만 센다:
    아이디 칸에 비밀번호를 넣었을 수 있어 입력값을 남기지 않는다).
    """

    __tablename__ = "login_attempts"
    __table_args__ = (
        Index("ix_login_attempts_user_id_created_at", "user_id", "created_at"),
        Index("ix_login_attempts_client_ip_created_at", "client_ip", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    user_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))
    client_ip: Mapped[str | None] = mapped_column(INET)
    succeeded: Mapped[bool] = mapped_column(Boolean)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AuditLog(Base):
    """감사 로그(ADM-02). 추가 전용: 수정·삭제 API를 만들지 않는다."""

    __tablename__ = "audit_logs"
    __table_args__ = (
        Index("ix_audit_logs_occurred_at", "occurred_at"),
        Index("ix_audit_logs_actor_user_id", "actor_user_id"),
        Index("ix_audit_logs_action", "action"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    actor_user_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))
    action: Mapped[str] = mapped_column(String(64))
    target_type: Mapped[str] = mapped_column(String(64))
    target_id: Mapped[str | None] = mapped_column(String(64))
    before: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    after: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    client_ip: Mapped[str | None] = mapped_column(INET)
    # 서버가 생성한 요청 ID(CLI 작업은 실행마다 생성). 클라이언트가 보낸 값은 쓰지 않는다.
    request_id: Mapped[str] = mapped_column(String(64))


# 업무 데이터의 출처 등급(CLAUDE.md "데이터 출처"). 등급이 다른 데이터를 섞지 않는다.
DATA_SOURCE_CHECK = "data_source IN ('synthetic', 'real')"

# 업로드 배치 상태: 검증 중 → 미리보기 → 확정 또는 취소
IMPORT_STATUSES = ("validating", "preview", "confirmed", "cancelled")
# 같은 파일(SHA-256) 재업로드를 막는 상태. 취소된 배치의 파일은 다시 올릴 수 있다.
ACTIVE_IMPORT_STATUSES = ("validating", "preview", "confirmed")


class Item(Base):
    """품목 기준정보(MST-03 최소). 수주가 참조한다."""

    __tablename__ = "items"
    __table_args__ = (CheckConstraint(DATA_SOURCE_CHECK, name="data_source"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    item_code: Mapped[str] = mapped_column(String(50), unique=True)
    item_name: Mapped[str] = mapped_column(String(200))
    # 기본 단위 [가정]. 수주 단위가 비어 있으면 이 값을 쓴다(단위 환산 규칙은 미정).
    default_unit: Mapped[str] = mapped_column(String(20))
    # ---- 자재 속성(KD-1, 기초데이터 양식 05). 수주 업로드로 만든 품목은 비어 있다.
    material_grade: Mapped[str | None] = mapped_column(String(100))
    material_form: Mapped[str | None] = mapped_column(String(50))
    thickness_mm: Mapped[Decimal | None] = mapped_column(Numeric)
    spec: Mapped[str | None] = mapped_column(String(200))
    primary_supplier_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("customers.id"))
    heat_no_managed: Mapped[bool | None] = mapped_column(Boolean)
    safety_stock: Mapped[Decimal | None] = mapped_column(Numeric)
    default_location_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("locations.id", use_alter=True)
    )
    remarks: Mapped[str | None] = mapped_column(String(1000))
    is_active: Mapped[bool] = mapped_column(Boolean, server_default="true")
    data_source: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))
    updated_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))


class Customer(Base):
    """거래처 기준정보(MST-03 최소). 수주가 참조한다."""

    __tablename__ = "customers"
    __table_args__ = (CheckConstraint(DATA_SOURCE_CHECK, name="data_source"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    customer_code: Mapped[str] = mapped_column(String(50), unique=True)
    customer_name: Mapped[str] = mapped_column(String(200))
    # 거래처 구분(공급사·고객사 등)과 유형(최종 고객·원자재 공급 등). 양식 03, 코드목록 값 [가정].
    partner_type: Mapped[str | None] = mapped_column(String(50))
    partner_kind: Mapped[str | None] = mapped_column(String(50))
    is_active: Mapped[bool] = mapped_column(Boolean, server_default="true")
    data_source: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))
    updated_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))


class OrderImportBatch(Base):
    """수주 엑셀 업로드 이력(HUB-01). 파일 하나 = 배치 하나."""

    __tablename__ = "order_import_batches"
    __table_args__ = (
        CheckConstraint(DATA_SOURCE_CHECK, name="data_source"),
        CheckConstraint(
            "status IN ('validating', 'preview', 'confirmed', 'cancelled')", name="status"
        ),
        # 같은 파일의 재업로드 방지(취소된 배치는 제외). 동시 업로드도 DB에서 막는다.
        Index(
            "uq_order_import_batches_active_sha256",
            "file_sha256",
            unique=True,
            postgresql_where=text("status IN ('validating', 'preview', 'confirmed')"),
        ),
        Index("ix_order_import_batches_uploaded_at", "uploaded_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    file_name: Mapped[str] = mapped_column(String(255))
    file_size: Mapped[int] = mapped_column(BigInteger)
    file_sha256: Mapped[str] = mapped_column(String(64))
    sheet_name: Mapped[str] = mapped_column(String(100))
    data_source: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16))
    total_rows: Mapped[int] = mapped_column(Integer)
    valid_rows: Mapped[int] = mapped_column(Integer)
    error_rows: Mapped[int] = mapped_column(Integer)
    uploaded_by: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"))
    uploaded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    confirmed_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancelled_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class OrderImportFile(Base):
    """업로드 원본 파일(HUB-01). 목록 조회가 원본을 읽지 않도록 별도 테이블에 둔다."""

    __tablename__ = "order_import_files"

    batch_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("order_import_batches.id"), primary_key=True
    )
    content: Mapped[bytes] = mapped_column(LargeBinary)


class OrderImportRow(Base):
    """업로드 파일의 행별 값과 검증 결과(HUB-01 미리보기)."""

    __tablename__ = "order_import_rows"
    __table_args__ = (UniqueConstraint("batch_id", "row_number"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    batch_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("order_import_batches.id"))
    # 엑셀 시트의 행 번호(헤더가 1행)
    row_number: Mapped[int] = mapped_column(Integer)
    # 셀 값을 화면 표시용 문자열로(헤더 이름 → 값)
    raw_values: Mapped[dict[str, Any]] = mapped_column(JSONB)
    # 검증을 통과한 값(필드 이름 → JSON 값). 오류 행이면 NULL
    parsed: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    # [{"field": 헤더 이름 또는 null, "message": 문구}]
    errors: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    is_valid: Mapped[bool] = mapped_column(Boolean)


class SalesOrder(Base):
    """확정된 수주 라인(HUB-01 확정 결과, HUB-02 조회 대상). 업무 키 (order_no, line_no) [가정]."""

    __tablename__ = "sales_orders"
    __table_args__ = (
        CheckConstraint(DATA_SOURCE_CHECK, name="data_source"),
        CheckConstraint("line_no >= 1", name="line_no_positive"),
        CheckConstraint("quantity > 0", name="quantity_positive"),
        CheckConstraint("unit_price IS NULL OR unit_price >= 0", name="unit_price_non_negative"),
        UniqueConstraint("order_no", "line_no"),
        Index("ix_sales_orders_order_date", "order_date"),
        Index("ix_sales_orders_customer_id", "customer_id"),
        Index("ix_sales_orders_item_id", "item_id"),
        Index("ix_sales_orders_batch_id", "batch_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    order_no: Mapped[str] = mapped_column(String(50))
    line_no: Mapped[int] = mapped_column(Integer)
    order_date: Mapped[date] = mapped_column(Date)
    customer_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("customers.id"))
    item_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("items.id"))
    # 정밀도·반올림 규칙은 업무 요구사항 확정 후 결정한다(CLAUDE.md). 자릿수 제한 없는 NUMERIC.
    quantity: Mapped[Decimal] = mapped_column(Numeric)
    unit: Mapped[str] = mapped_column(String(20))
    unit_price: Mapped[Decimal | None] = mapped_column(Numeric)
    due_date: Mapped[date | None] = mapped_column(Date)
    drawing_no: Mapped[str | None] = mapped_column(String(50))
    quote_no: Mapped[str | None] = mapped_column(String(50))
    remarks: Mapped[str | None] = mapped_column(String(500))
    batch_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("order_import_batches.id"))
    source_row_number: Mapped[int] = mapped_column(Integer)
    # 이 수주가 어느 현장의 것인지(현장 단위 구조를 쓰는 회사만. 다른 회사는 NULL)
    site_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("sites.id"))
    data_source: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# ------------------------------------------------- DB 환경 표식, 기초데이터 양식 (KD-1, QTE 경로)


class SystemEnvironment(Base):
    """DB 표식(1행): 회사와 데이터 종류. 설정(COMPANY, DATA_KIND)과 다르면 기동을 거부한다."""

    __tablename__ = "system_environment"
    __table_args__ = (
        CheckConstraint("id = 1", name="single_row"),
        CheckConstraint("data_kind IN ('synthetic', 'real')", name="data_kind"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    data_kind: Mapped[str] = mapped_column(String(16))
    # 이 DB의 회사. 비어 있으면(이전 가상 DB) `claim-company`로 한 번 명시해야 기동된다.
    company: Mapped[str | None] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# 양식 업로드 배치 상태: 미리보기(시트별 확정 중) → 완료(남은 미리보기 시트 없음) 또는 취소
BASELINE_BATCH_STATUSES = ("preview", "completed", "cancelled")
BASELINE_SHEET_STATUSES = ("preview", "confirmed", "cancelled")


class BaselineImportBatch(Base):
    """기초데이터 양식(여러 시트) 업로드 1건(HUB-01, KD-1).

    원본 파일은 개인정보(휴대전화·이메일 등)가 들어 있을 수 있어 저장하지 않는다(SHA-256만).
    """

    __tablename__ = "baseline_import_batches"
    __table_args__ = (
        CheckConstraint(DATA_SOURCE_CHECK, name="data_source"),
        CheckConstraint("status IN ('preview', 'completed', 'cancelled')", name="status"),
        CheckConstraint("form_kind IN ('baseline', 'request')", name="form_kind"),
        Index(
            "uq_baseline_import_batches_active_sha256",
            "file_sha256",
            unique=True,
            postgresql_where=text("status IN ('preview', 'completed')"),
        ),
        Index("ix_baseline_import_batches_uploaded_at", "uploaded_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    file_name: Mapped[str] = mapped_column(String(255))
    file_size: Mapped[int] = mapped_column(BigInteger)
    file_sha256: Mapped[str] = mapped_column(String(64))
    data_source: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16))
    # 양식 종류: baseline = 기초데이터 양식, request = 자료 요청 표(회사 폴더의 양식)
    form_kind: Mapped[str] = mapped_column(String(16), server_default="baseline")
    # 자료 요청 표를 올릴 때 함께 올린 "보낸 표"의 SHA-256(대조하지 않았으면 NULL)
    sent_file_sha256: Mapped[str | None] = mapped_column(String(64))
    # 가져오지 않은 시트 [{"sheet": 이름, "reason": 문구}]
    skipped_sheets: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    uploaded_by: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"))
    uploaded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    cancelled_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class BaselineImportSheet(Base):
    """배치 안의 시트별 검증·확정 상태. 시트 단위로 확정한다."""

    __tablename__ = "baseline_import_sheets"
    __table_args__ = (
        CheckConstraint("status IN ('preview', 'confirmed', 'cancelled')", name="status"),
        UniqueConstraint("batch_id", "sheet_name"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    batch_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("baseline_import_batches.id"))
    sheet_name: Mapped[str] = mapped_column(String(50))
    status: Mapped[str] = mapped_column(String(16))
    total_rows: Mapped[int] = mapped_column(Integer)
    error_rows: Mapped[int] = mapped_column(Integer)
    warning_rows: Mapped[int] = mapped_column(Integer)
    # 미리보기 시점 예상(확정 후에는 실제 결과): 신규·변경·동일·제외 행 수
    insert_rows: Mapped[int] = mapped_column(Integer)
    update_rows: Mapped[int] = mapped_column(Integer)
    unchanged_rows: Mapped[int] = mapped_column(Integer)
    excluded_rows: Mapped[int] = mapped_column(Integer, server_default="0")
    confirmed_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class BaselineImportRow(Base):
    """시트 행별 값·오류·경고와 변경 이력(변경 전후). 코드목록 시트는 그룹(열) 하나가 1행이다."""

    __tablename__ = "baseline_import_rows"
    __table_args__ = (
        CheckConstraint(
            "action IS NULL OR action IN ('insert', 'update', 'unchanged')", name="action"
        ),
        UniqueConstraint("batch_id", "sheet_name", "row_number"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    batch_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("baseline_import_batches.id"))
    sheet_name: Mapped[str] = mapped_column(String(50))
    # 엑셀 행 번호(데이터는 7행부터). 코드목록 시트는 열 번호.
    row_number: Mapped[int] = mapped_column(Integer)
    # 화면 표시용 문자열(헤더 → 값). 저장하지 않는 열(개인정보 등)은 넣지 않는다.
    raw_values: Mapped[dict[str, Any]] = mapped_column(JSONB)
    # 형식 검증을 통과한 값(필드 → JSON 값). 오류 행이면 NULL
    parsed: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    errors: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    warnings: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    is_valid: Mapped[bool] = mapped_column(Boolean)
    action: Mapped[str | None] = mapped_column(String(16))
    # {헤더: {"before": 문자열, "after": 문자열}} (변경 행만)
    changes: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    # 오류 행 제외 확정으로 제외된 행(사유는 errors)
    excluded: Mapped[bool] = mapped_column(Boolean, server_default="false")


class CodeValue(Base):
    """코드목록(드롭다운 선택지). 그룹 이름은 양식 코드목록 시트의 열 이름이다(MST-03)."""

    __tablename__ = "code_values"
    __table_args__ = (
        CheckConstraint(DATA_SOURCE_CHECK, name="data_source"),
        UniqueConstraint("group_name", "value"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    group_name: Mapped[str] = mapped_column(String(50))
    value: Mapped[str] = mapped_column(String(100))
    sort_order: Mapped[int] = mapped_column(Integer)
    is_active: Mapped[bool] = mapped_column(Boolean, server_default="true")
    data_source: Mapped[str] = mapped_column(String(16))
    source_batch_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("baseline_import_batches.id")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Location(Base):
    """작업장·보관위치(양식 04, MST-03 창고). 관련 공정은 공정 확정 후 연결한다(두 단계)."""

    __tablename__ = "locations"
    __table_args__ = (CheckConstraint(DATA_SOURCE_CHECK, name="data_source"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    location_code: Mapped[str] = mapped_column(String(50), unique=True)
    location_name: Mapped[str] = mapped_column(String(200))
    location_type: Mapped[str | None] = mapped_column(String(50))
    # 양식에 적힌 공정 코드. 공정이 확정되면 related_process_id를 채운다.
    related_process_code: Mapped[str | None] = mapped_column(String(50))
    related_process_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("processes.id", use_alter=True)
    )
    building_area: Mapped[str | None] = mapped_column(String(200))
    remarks: Mapped[str | None] = mapped_column(String(1000))
    data_source: Mapped[str] = mapped_column(String(16))
    source_batch_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("baseline_import_batches.id")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Process(Base):
    """공정(양식 08, MST-03 공정)."""

    __tablename__ = "processes"
    __table_args__ = (
        CheckConstraint(DATA_SOURCE_CHECK, name="data_source"),
        CheckConstraint("sequence >= 1", name="sequence_positive"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    process_code: Mapped[str] = mapped_column(String(50), unique=True)
    process_name: Mapped[str] = mapped_column(String(100))
    sequence: Mapped[int] = mapped_column(Integer)
    standard_hours: Mapped[Decimal | None] = mapped_column(Numeric)
    work_center_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("locations.id"))
    collection_method: Mapped[str | None] = mapped_column(String(50))
    collected_items: Mapped[str | None] = mapped_column(String(500))
    work_standard_no: Mapped[str | None] = mapped_column(String(100))
    smartpad_order: Mapped[bool | None] = mapped_column(Boolean)
    remarks: Mapped[str | None] = mapped_column(String(1000))
    data_source: Mapped[str] = mapped_column(String(16))
    source_batch_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("baseline_import_batches.id")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ProductModel(Base):
    """제품군·모델(양식 06). 견적·통계·표준 BOM의 집계 단위(QTE)."""

    __tablename__ = "product_models"
    __table_args__ = (CheckConstraint(DATA_SOURCE_CHECK, name="data_source"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    model_code: Mapped[str] = mapped_column(String(50), unique=True)
    model_name: Mapped[str] = mapped_column(String(200))
    product_family: Mapped[str | None] = mapped_column(String(50))
    capacity_range: Mapped[str | None] = mapped_column(String(100))
    design_pressure: Mapped[str | None] = mapped_column(String(100))
    design_temperature: Mapped[str | None] = mapped_column(String(100))
    main_material: Mapped[str | None] = mapped_column(String(100))
    cad_category: Mapped[str | None] = mapped_column(String(200))
    operating_status: Mapped[str | None] = mapped_column(String(20))
    remarks: Mapped[str | None] = mapped_column(String(1000))
    data_source: Mapped[str] = mapped_column(String(16))
    source_batch_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("baseline_import_batches.id")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class BomTemplate(Base):
    """표준 BOM 템플릿 헤더(양식 07-1, QTE-04). 업무 키 (template_code, version)."""

    __tablename__ = "bom_templates"
    __table_args__ = (
        CheckConstraint(DATA_SOURCE_CHECK, name="data_source"),
        CheckConstraint("version >= 1", name="version_positive"),
        UniqueConstraint("template_code", "version"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    template_code: Mapped[str] = mapped_column(String(50))
    version: Mapped[int] = mapped_column(Integer)
    model_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("product_models.id"))
    valid_from: Mapped[date] = mapped_column(Date)
    base_capacity: Mapped[str | None] = mapped_column(String(100))
    source_order_nos: Mapped[str | None] = mapped_column(String(500))
    remarks: Mapped[str | None] = mapped_column(String(1000))
    data_source: Mapped[str] = mapped_column(String(16))
    source_batch_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("baseline_import_batches.id")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class BomTemplateLine(Base):
    """표준 BOM 상세(양식 07-2). 부위 × 자재 1줄. 업무 키 (template_id, part, item_id)."""

    __tablename__ = "bom_template_lines"
    __table_args__ = (
        CheckConstraint(DATA_SOURCE_CHECK, name="data_source"),
        CheckConstraint("base_quantity >= 0", name="base_quantity_non_negative"),
        UniqueConstraint("template_id", "part", "item_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    template_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("bom_templates.id"))
    part: Mapped[str] = mapped_column(String(50))
    item_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("items.id"))
    base_quantity: Mapped[Decimal] = mapped_column(Numeric)
    unit: Mapped[str] = mapped_column(String(20))
    # 양식 원문 산식(참고 메모, 계산에 쓰지 않음)
    quantity_formula: Mapped[str | None] = mapped_column(String(500))
    # 시스템용 산식(QTE-04, app/qte_formula.py 허용 목록). 비면 기준 수량을 쓴다.
    # 수량 산식 결과 단위 = 이 줄의 unit. 부피 산식 결과 단위 = mm³(중량 = 부피 × 재질별 밀도).
    system_quantity_formula: Mapped[str | None] = mapped_column(String(500))
    system_volume_formula: Mapped[str | None] = mapped_column(String(500))
    main_process_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("processes.id"))
    detection_class: Mapped[str | None] = mapped_column(String(100))
    remarks: Mapped[str | None] = mapped_column(String(1000))
    data_source: Mapped[str] = mapped_column(String(16))
    source_batch_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("baseline_import_batches.id")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class QuoteRate(Base):
    """견적 단가 기준(양식 17, QTE-03). 단가 변경은 새 행(유효 시작일)으로 쌓는다.

    열람은 permissions.can_view_prices 역할만.
    """

    __tablename__ = "quote_rates"
    __table_args__ = (
        CheckConstraint(DATA_SOURCE_CHECK, name="data_source"),
        CheckConstraint("unit_price >= 0", name="unit_price_non_negative"),
        CheckConstraint("valid_to IS NULL OR valid_to >= valid_from", name="valid_range"),
        UniqueConstraint("rate_type", "target_code", "valid_from"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    rate_type: Mapped[str] = mapped_column(String(50))
    target_code: Mapped[str] = mapped_column(String(100))
    target_name: Mapped[str | None] = mapped_column(String(200))
    unit_price: Mapped[Decimal] = mapped_column(Numeric)
    price_unit: Mapped[str] = mapped_column(String(50))
    valid_from: Mapped[date] = mapped_column(Date)
    valid_to: Mapped[date | None] = mapped_column(Date)
    basis: Mapped[str | None] = mapped_column(String(500))
    remarks: Mapped[str | None] = mapped_column(String(1000))
    data_source: Mapped[str] = mapped_column(String(16))
    source_batch_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("baseline_import_batches.id")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Drawing(Base):
    """도면(양식 20, QTE-01). 도면번호 하나에 Rev 여러 개."""

    __tablename__ = "drawings"
    __table_args__ = (CheckConstraint(DATA_SOURCE_CHECK, name="data_source"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    drawing_no: Mapped[str] = mapped_column(String(100), unique=True)
    data_source: Mapped[str] = mapped_column(String(16))
    source_batch_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("baseline_import_batches.id")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class DrawingRevision(Base):
    """도면 Rev. Rev 표기가 제각각이라 정렬로 최신을 정하지 않고 양식의 "최신 Rev" 값을 쓴다."""

    __tablename__ = "drawing_revisions"
    __table_args__ = (
        CheckConstraint(DATA_SOURCE_CHECK, name="data_source"),
        UniqueConstraint("drawing_id", "revision"),
        # 도면당 최신 Rev는 하나
        Index(
            "uq_drawing_revisions_latest",
            "drawing_id",
            unique=True,
            postgresql_where=text("is_latest"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    drawing_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("drawings.id"))
    revision: Mapped[str] = mapped_column(String(50))
    manufacturing_no: Mapped[str | None] = mapped_column(String(100))
    model_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("product_models.id"))
    drawing_type: Mapped[str] = mapped_column(String(50))
    is_latest: Mapped[bool] = mapped_column(Boolean, server_default="false")
    file_format: Mapped[str] = mapped_column(String(20))
    has_dwg_original: Mapped[bool | None] = mapped_column(Boolean)
    file_name: Mapped[str | None] = mapped_column(String(500))
    remarks: Mapped[str | None] = mapped_column(String(1000))
    data_source: Mapped[str] = mapped_column(String(16))
    source_batch_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("baseline_import_batches.id")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class DrawingOrderLink(Base):
    """도면 Rev ↔ 수주번호. 과거 수주는 수주 테이블에 없을 수 있어 수주번호를 텍스트로 둔다."""

    __tablename__ = "drawing_order_links"
    __table_args__ = (
        CheckConstraint(DATA_SOURCE_CHECK, name="data_source"),
        UniqueConstraint("revision_id", "order_no"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    revision_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("drawing_revisions.id"))
    order_no: Mapped[str] = mapped_column(String(100))
    data_source: Mapped[str] = mapped_column(String(16))
    source_batch_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("baseline_import_batches.id")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class QuoteHistory(Base):
    """과거 견적 이력(양식 21, QTE-03·QTE-05, PERF-02).

    금액·실제 원가는 permissions.can_view_prices 역할만 열람. 비고는 저장하되 Agent에 보내지 않는다.
    """

    __tablename__ = "quote_history"
    __table_args__ = (
        CheckConstraint(DATA_SOURCE_CHECK, name="data_source"),
        CheckConstraint("quote_amount >= 0", name="quote_amount_non_negative"),
        CheckConstraint("actual_cost IS NULL OR actual_cost >= 0", name="actual_cost_non_negative"),
        CheckConstraint(
            "actual_material_cost IS NULL OR actual_material_cost >= 0",
            name="actual_material_cost_non_negative",
        ),
        CheckConstraint(
            "actual_outsourcing_cost IS NULL OR actual_outsourcing_cost >= 0",
            name="actual_outsourcing_cost_non_negative",
        ),
        CheckConstraint(
            "actual_labor_cost IS NULL OR actual_labor_cost >= 0",
            name="actual_labor_cost_non_negative",
        ),
        Index("ix_quote_history_quote_date", "quote_date"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    quote_no: Mapped[str] = mapped_column(String(100), unique=True)
    quote_date: Mapped[date] = mapped_column(Date)
    order_no: Mapped[str | None] = mapped_column(String(100))
    is_ordered: Mapped[bool | None] = mapped_column(Boolean)
    # 같은 건의 여러 판 가운데 마지막(최종) 판인가. 모르면 NULL
    is_final: Mapped[bool | None] = mapped_column(Boolean)
    customer_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("customers.id"))
    model_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("product_models.id"))
    drawing_no: Mapped[str | None] = mapped_column(String(100))
    main_material: Mapped[str | None] = mapped_column(String(100))
    total_weight_kg: Mapped[Decimal | None] = mapped_column(Numeric)
    main_dimensions: Mapped[str | None] = mapped_column(String(200))
    quote_amount: Mapped[Decimal] = mapped_column(Numeric)
    # 실제 원가의 합계. 내역 세 칸이 모두 있으면 그 합이다
    actual_cost: Mapped[Decimal | None] = mapped_column(Numeric)
    actual_material_cost: Mapped[Decimal | None] = mapped_column(Numeric)
    actual_outsourcing_cost: Mapped[Decimal | None] = mapped_column(Numeric)
    actual_labor_cost: Mapped[Decimal | None] = mapped_column(Numeric)
    source_file_name: Mapped[str | None] = mapped_column(String(500))
    remarks: Mapped[str | None] = mapped_column(Text)
    data_source: Mapped[str] = mapped_column(String(16))
    source_batch_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("baseline_import_batches.id")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class QuoteHistoryDrawing(Base):
    """견적 이력 1건에 이어진 도면 파일(QTE-05). 한 견적에 여러 개.

    file_name은 회사가 적어 준 이름 그대로다. 같은 이름의 도면이 시스템에 올라와 있으면
    cad_file_id로 잇는다(없으면 NULL — 이름만 남는다).
    """

    __tablename__ = "quote_history_drawings"
    __table_args__ = (UniqueConstraint("quote_history_id", "file_name"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    quote_history_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("quote_history.id"))
    file_name: Mapped[str] = mapped_column(String(500))
    cad_file_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("cad_files.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# ------------------------------------------------------- CAD 도면 분석 (QTE-01, QTE-02)

CAD_JOB_STATUSES = ("queued", "running", "succeeded", "failed")
CAD_FEATURE_SOURCES = ("dxf_attrib", "dimension", "text_rule", "filename", "mapping", "manual")
CAD_FEATURE_STATUSES = ("suggested", "missing", "edited", "confirmed")


class CadFile(Base):
    """업로드한 도면 파일(QTE-01). 원본은 cad_file_contents, 변환 DXF는 저장하지 않는다."""

    __tablename__ = "cad_files"
    __table_args__ = (
        CheckConstraint(DATA_SOURCE_CHECK, name="data_source"),
        CheckConstraint("file_format IN ('dwg', 'dxf', 'pdf')", name="file_format"),
        Index("ix_cad_files_uploaded_at", "uploaded_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    file_name: Mapped[str] = mapped_column(String(255))
    file_size: Mapped[int] = mapped_column(BigInteger)
    file_sha256: Mapped[str] = mapped_column(String(64), unique=True)
    file_format: Mapped[str] = mapped_column(String(8))
    # DWG 머리 6바이트(예: AC1021). DXF는 NULL
    dwg_version: Mapped[str | None] = mapped_column(String(16))
    data_source: Mapped[str] = mapped_column(String(16))
    uploaded_by: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"))
    uploaded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class CadFileContent(Base):
    """도면 원본(bytea). 목록 조회가 원본을 읽지 않도록 분리한다."""

    __tablename__ = "cad_file_contents"

    file_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("cad_files.id"), primary_key=True)
    content: Mapped[bytes] = mapped_column(LargeBinary)


class CadJob(Base):
    """도면 처리 작업(변환 → 추출). 파일당 1행, 재시도는 같은 행을 다시 대기로 돌린다."""

    __tablename__ = "cad_jobs"
    __table_args__ = (
        CheckConstraint("status IN ('queued', 'running', 'succeeded', 'failed')", name="status"),
        Index("ix_cad_jobs_status", "status"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    file_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("cad_files.id"), unique=True)
    status: Mapped[str] = mapped_column(String(16))
    attempts: Mapped[int] = mapped_column(Integer, server_default="0")
    # 실패 코드와 고정 문구(예외 원문은 저장하지 않는다)
    error_code: Mapped[str | None] = mapped_column(String(32))
    error_message: Mapped[str | None] = mapped_column(String(200))
    worker_id: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # 단계별 소요 시간과 최대 메모리(자식 프로세스 RSS, KB). 메모리 상한 조정 근거
    convert_ms: Mapped[int | None] = mapped_column(Integer)
    convert_peak_rss_kb: Mapped[int | None] = mapped_column(Integer)
    extract_ms: Mapped[int | None] = mapped_column(Integer)
    extract_peak_rss_kb: Mapped[int | None] = mapped_column(Integer)
    # Vision 호출은 도면당 1회: 올릴 때와 "다시 처리"를 누를 때만 true가 되고,
    # Vision을 시도한 뒤에는 false로 돌린다.
    vision_requested: Mapped[bool] = mapped_column(Boolean, server_default="true")


class CadExtraction(Base):
    """DXF 구조 요약(엔터티 수, 텍스트·치수 수, 범위 등)과 미리보기 SVG."""

    __tablename__ = "cad_extractions"

    file_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("cad_files.id"), primary_key=True)
    dxf_version: Mapped[str | None] = mapped_column(String(16))
    insunits: Mapped[int | None] = mapped_column(Integer)
    entity_counts: Mapped[dict[str, Any]] = mapped_column(JSONB)
    text_count: Mapped[int] = mapped_column(Integer)
    dimension_count: Mapped[int] = mapped_column(Integer)
    layer_count: Mapped[int] = mapped_column(Integer)
    extents: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    warnings: Mapped[list[Any]] = mapped_column(JSONB)
    # SVG 미리보기. 상한을 넘으면 NULL이고 preview_note에 사유
    preview_svg: Mapped[str | None] = mapped_column(Text)
    preview_bytes: Mapped[int | None] = mapped_column(Integer)
    preview_note: Mapped[str | None] = mapped_column(String(200))
    # PDF 도면의 미리보기(첫 쪽 PNG). DWG·DXF는 SVG를 쓰므로 NULL
    preview_png: Mapped[bytes | None] = mapped_column(LargeBinary)
    # Vision이 고른 도면 종류 코드(설정 cad_drawing_kinds). Vision을 부르지 못했으면 NULL
    drawing_kind: Mapped[str | None] = mapped_column(String(24))
    # 규칙이 뽑은 부재 줄(도면에 적힌 규격 그대로)과 규칙 버전. 부재 줄 규칙이 없는 회사는 NULL
    member_lines: Mapped[list[Any] | None] = mapped_column(JSONB)
    member_rule_version: Mapped[str | None] = mapped_column(String(20))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class CadFeature(Base):
    """도면 Feature(재질, 치수 등 회사 도면 정의의 항목). 추출 제안값과 사람 확정값(QTE-02)."""

    __tablename__ = "cad_features"
    __table_args__ = (
        CheckConstraint(
            "source IN ('dxf_attrib', 'table_cell', 'dimension', 'text_rule', 'filename', "
            "'mapping', 'manual', 'vision')",
            name="source",
        ),
        CheckConstraint(
            "status IN ('suggested', 'missing', 'edited', 'confirmed', 'not_applicable')",
            name="status",
        ),
        CheckConstraint(
            "agreement IN ('agree', 'differ', 'rule_only', 'vision_only', 'none')",
            name="agreement",
        ),
        CheckConstraint(
            "method_choice IN ('rule', 'vision', 'both', 'neither')", name="method_choice"
        ),
        CheckConstraint("confidence IN ('high', 'medium', 'low', 'none')", name="confidence"),
        UniqueConstraint("file_id", "name"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    file_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("cad_files.id"))
    name: Mapped[str] = mapped_column(String(50))
    value_text: Mapped[str | None] = mapped_column(String(500))
    # 숫자 Feature의 값(정밀도 미정, 자릿수 제한 없는 NUMERIC)
    value_number: Mapped[Decimal | None] = mapped_column(Numeric)
    source: Mapped[str] = mapped_column(String(20))
    confidence: Mapped[str] = mapped_column(String(10))
    # 근거 [{"text", "handle", "x", "y", "layer"}] — 도면 텍스트이므로 저장소·로그에 내보내지 않는다
    evidence: Mapped[list[Any]] = mapped_column(JSONB)
    # 다른 후보 [{"value", "count"}]
    candidates: Mapped[list[Any]] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(String(16))
    updated_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    # 두 가지 방법이 읽은 값을 나란히 둔다. 규칙 = 도면 파일 속 글자·표를 프로그램으로 읽은 값,
    # Vision = 도면을 그림으로 바꿔 모델이 읽은 값. 사람이 확정·수정해도 이 칸들은 그대로 남는다.
    rule_value_text: Mapped[str | None] = mapped_column(String(500))
    rule_value_number: Mapped[Decimal | None] = mapped_column(Numeric)
    rule_confidence: Mapped[str | None] = mapped_column(String(10))
    vision_value_text: Mapped[str | None] = mapped_column(String(500))
    vision_value_number: Mapped[Decimal | None] = mapped_column(Numeric)
    # Vision이 값을 읽었다고 적은 곳(예: 표제란, 설계 데이터 표)
    vision_where: Mapped[str | None] = mapped_column(String(200))
    # 두 값의 대조: agree 같음 / differ 다름(확인 필요) / rule_only / vision_only / none 둘 다 없음.
    # Vision 결과가 없으면 NULL
    agreement: Mapped[str | None] = mapped_column(String(16))
    # 검토자가 고른 "맞은 방법"(학습 데이터, HUB-05): rule / vision / both / neither
    method_choice: Mapped[str | None] = mapped_column(String(8))


class CadVisionRun(Base):
    """도면 Vision 호출 기록. 토큰·비용·결과 종류만 남긴다(그림과 응답 원문은 저장하지 않는다)."""

    __tablename__ = "cad_vision_runs"
    __table_args__ = (
        CheckConstraint("status IN ('ok', 'error', 'skipped')", name="status"),
        Index("ix_cad_vision_runs_file_id", "file_id"),
        Index("ix_cad_vision_runs_created_at", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    file_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("cad_files.id"))
    # ok = 값을 받음 / error = 호출·그림 그리기 실패 / skipped = 부르지 않음(꺼짐·한도 등)
    status: Mapped[str] = mapped_column(String(8))
    # 실패·건너뜀 사유 코드만(오류 메시지 원문은 저장하지 않는다)
    reason: Mapped[str | None] = mapped_column(String(64))
    model: Mapped[str | None] = mapped_column(String(64))
    image_count: Mapped[int] = mapped_column(Integer, server_default="0")
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    cached_input_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    # 설정 단가 × 토큰 / 1,000,000 (USD). 반올림하지 않는다. 단가가 없으면 NULL.
    cost_usd: Mapped[Decimal | None] = mapped_column(Numeric)
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class CadAutodeskRun(Base):
    """Autodesk로 DWG를 한 번 읽은 기록과 그 값(QTE-01·02). 지금 방식의 값과 섞지 않는다."""

    __tablename__ = "cad_autodesk_runs"
    __table_args__ = (
        CheckConstraint("status IN ('queued', 'running', 'ok', 'error', 'skipped')", name="status"),
        Index("ix_cad_autodesk_runs_file_id", "file_id"),
        Index("ix_cad_autodesk_runs_started_at", "started_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    file_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("cad_files.id"))
    status: Mapped[str] = mapped_column(String(8))
    # 실패·건너뜀 사유 코드만(응답 원문은 저장하지 않는다)
    reason: Mapped[str | None] = mapped_column(String(64))
    # {항목: {"value_text", "value_number"}}. 성공했을 때만 있다
    features: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    # 부재 줄을 뽑는 회사만: 지금 방식(cad_extractions.member_lines)과 같은 모양, 같은 규칙
    member_lines: Mapped[list[Any] | None] = mapped_column(JSONB)
    member_rule_version: Mapped[str | None] = mapped_column(String(20))
    # Autodesk 처리 시간(초, 무료 한도를 쓰는 단위). 도는 동안과 시간을 모를 때는 상한값
    processing_seconds: Mapped[Decimal | None] = mapped_column(Numeric)
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    # Autodesk 저장소에 올린 도면과 결과를 지웠는가
    uploads_deleted: Mapped[bool] = mapped_column(Boolean, server_default="false", default=False)
    requested_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class CadFeatureEdit(Base):
    """Feature 수정 이력(QTE-02). 사람이 고친 값은 골든 데이터 후보다."""

    __tablename__ = "cad_feature_edits"
    __table_args__ = (Index("ix_cad_feature_edits_feature_id", "feature_id"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    feature_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("cad_features.id"))
    edited_by: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"))
    edited_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    # {"value_text", "value_number", "status", "source"}
    before: Mapped[dict[str, Any]] = mapped_column(JSONB)
    after: Mapped[dict[str, Any]] = mapped_column(JSONB)
    comment: Mapped[str | None] = mapped_column(String(500))


# ------------------------------------------------- 생성 BOM·규칙 원가 (QTE-04, QTE-03)


class GeneratedBom(Base):
    """도면 1개로 만든 BOM(QTE-04). 만들 때마다 새 행(이력). 최신 = id가 가장 큰 행."""

    __tablename__ = "generated_boms"
    __table_args__ = (
        CheckConstraint(DATA_SOURCE_CHECK, name="data_source"),
        CheckConstraint("status IN ('complete', 'incomplete', 'no_template')", name="status"),
        Index("ix_generated_boms_file_id", "file_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    file_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("cad_files.id"))
    template_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("bom_templates.id"))
    status: Mapped[str] = mapped_column(String(16))
    # 계산에 쓴 변수 {"D": "1100", ...}(문자열 Decimal, 값 없음은 null)과 사유 문구
    variables: Mapped[dict[str, Any]] = mapped_column(JSONB)
    notes: Mapped[list[Any]] = mapped_column(JSONB)
    data_source: Mapped[str] = mapped_column(String(16))
    created_by: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class GeneratedBomLine(Base):
    """생성 BOM 상세(QTE-04). 템플릿 상세 1줄 → 1줄. 수량을 못 구하면 quantity NULL + missing."""

    __tablename__ = "generated_bom_lines"
    __table_args__ = (
        CheckConstraint(
            "quantity_source IN ('formula', 'base', 'missing')", name="quantity_source"
        ),
        UniqueConstraint("bom_id", "line_no"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    bom_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("generated_boms.id"))
    line_no: Mapped[int] = mapped_column(Integer)
    template_line_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("bom_template_lines.id"))
    part: Mapped[str] = mapped_column(String(50))
    item_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("items.id"))
    unit: Mapped[str] = mapped_column(String(20))
    quantity: Mapped[Decimal | None] = mapped_column(Numeric)
    quantity_source: Mapped[str] = mapped_column(String(16))
    quantity_formula: Mapped[str | None] = mapped_column(String(500))
    volume_mm3: Mapped[Decimal | None] = mapped_column(Numeric)
    density_g_cm3: Mapped[Decimal | None] = mapped_column(Numeric)
    weight_kg: Mapped[Decimal | None] = mapped_column(Numeric)
    main_process_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("processes.id"))
    # 빠진 입력값·사유 문구 목록
    missing: Mapped[list[Any]] = mapped_column(JSONB)
    note: Mapped[str | None] = mapped_column(String(200))


class RuleQuote(Base):
    """생성 BOM의 규칙 원가(QTE-03). 열람은 permissions.can_view_prices 역할만.

    빠진 입력값이 하나라도 있으면 status = incomplete, total_amount = NULL(0으로 계산하지 않는다).
    """

    __tablename__ = "rule_quotes"
    __table_args__ = (
        CheckConstraint("status IN ('complete', 'incomplete')", name="status"),
        CheckConstraint("structure IN ('process_hours', 'quote_structure')", name="structure"),
        Index("ix_rule_quotes_bom_id", "bom_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    # 입력을 바꿔 다시 계산하면 새 행을 쌓는다(앞 계산을 지우지 않는다). 최신 = id가 가장 큰 행.
    bom_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("generated_boms.id"))
    status: Mapped[str] = mapped_column(String(16))
    # 계산 구조와 그때의 견적 입력(운반·설치 금액, 관리비·이윤 비율·바탕·끝자리 등)
    structure: Mapped[str] = mapped_column(String(20), server_default="process_hours")
    inputs: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default="{}")
    price_date: Mapped[date] = mapped_column(Date)
    subtotal_amount: Mapped[Decimal | None] = mapped_column(Numeric)
    total_amount: Mapped[Decimal | None] = mapped_column(Numeric)
    # 계산에 쓴 설정값(반올림 단위·방식, 하루 공수 등) 스냅샷
    settings_snapshot: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class RuleQuoteLine(Base):
    """규칙 원가 상세. 금액을 못 구하면 amount NULL + missing.

    공정 공수 구조: 자재·임률·외주·간접비.
    견적 구조: 자재·구매품·제작·control_panel·운반설치·관리비·이윤·옵션(이름은 회사 모듈이 정한다).
    옵션 줄은 합계에 넣지 않는다(in_total = false).
    """

    __tablename__ = "rule_quote_lines"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('material', 'labor', 'outsource', 'indirect', 'purchase', 'fabrication', "
            "'control_panel', 'transport', 'admin', 'profit', 'option')",
            name="kind",
        ),
        UniqueConstraint("quote_id", "line_no"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    quote_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("rule_quotes.id"))
    line_no: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(16))
    target_code: Mapped[str] = mapped_column(String(100))
    description: Mapped[str] = mapped_column(String(200))
    basis_quantity: Mapped[Decimal | None] = mapped_column(Numeric)
    basis_unit: Mapped[str | None] = mapped_column(String(50))
    rate_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("quote_rates.id"))
    unit_price: Mapped[Decimal | None] = mapped_column(Numeric)
    price_unit: Mapped[str | None] = mapped_column(String(50))
    amount: Mapped[Decimal | None] = mapped_column(Numeric)
    in_total: Mapped[bool] = mapped_column(Boolean, server_default="true")
    missing: Mapped[list[Any]] = mapped_column(JSONB)
    # 계산은 했지만 확인이 필요한 사항(예: 외주 공정 지정 없음)
    notes: Mapped[list[Any]] = mapped_column(JSONB)


QUOTE_OPTION_CATEGORIES = ("control_panel", "body_part", "option")
QUOTE_OPTION_PRICINGS = ("fixed", "per_unit", "percent_of_body")


class QuoteOptionPrice(Base):
    """옵션 가격 기준(QTE-03, 견적 구조). 열람·등록은 permissions.can_view_prices 역할만.

    category: control_panel, body_part = 본체에 더하는 것(화면의 이름은 회사 모듈이 정한다),
      option = 추가 옵션(합계에 넣지 않고 따로 보여 준다).
    pricing: fixed = 정액(amount 원), per_unit = 수량 × 단가(amount 원/unit),
      percent_of_body = 본체의 amount %.
    지우지 않는다. 쓰지 않는 줄은 is_active = false.
    """

    __tablename__ = "quote_option_prices"
    __table_args__ = (
        CheckConstraint(DATA_SOURCE_CHECK, name="data_source"),
        CheckConstraint("category IN ('control_panel', 'body_part', 'option')", name="category"),
        CheckConstraint("pricing IN ('fixed', 'per_unit', 'percent_of_body')", name="pricing"),
        CheckConstraint("amount >= 0", name="amount_non_negative"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    code: Mapped[str] = mapped_column(String(50), unique=True)
    name: Mapped[str] = mapped_column(String(200))
    category: Mapped[str] = mapped_column(String(20))
    pricing: Mapped[str] = mapped_column(String(20))
    amount: Mapped[Decimal] = mapped_column(Numeric)
    unit: Mapped[str | None] = mapped_column(String(20))
    # 가격을 정하는 기준(사람이 읽는 한 줄)
    condition: Mapped[str | None] = mapped_column(String(500))
    is_active: Mapped[bool] = mapped_column(Boolean, server_default="true")
    data_source: Mapped[str] = mapped_column(String(16))
    created_by: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"))
    updated_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class QuoteWorkStandard(Base):
    """제작 작업량 기준(QTE-03, 견적 구조): 작업 종류 × 제품 종류 × 크기 구간 → 인원·일수(제안값).

    제작비 = Σ 작업 종류별 인원 × 일수 × 1인 1일 단가(단가 기준의 임률, 대상 코드 = rate_code).
    기준은 제안값이고 견적 담당이 견적마다 고친다.
    product_family가 비면 모든 제품, 크기(용량 L) 구간은 size_min 이상 size_max 미만(비면 열림).
    지우지 않는다. 쓰지 않는 줄은 is_active = false.
    pricing: md = 인원 × 일수 × 하루 단가, lot = 금액만 정해진 작업(인원 1 × 일수 1 × 그 금액).
    lot 금액은 회사가 대표값만 준 것이라 견적에서는 늘 추정(확인 필요)으로 보인다.
    memo: 회사가 적은 비고(값의 범위·출처). 견적 확인 목록에 이유로 보인다.
    """

    __tablename__ = "quote_work_standards"
    __table_args__ = (
        CheckConstraint(DATA_SOURCE_CHECK, name="data_source"),
        CheckConstraint("persons >= 0 AND days >= 0", name="quantity_non_negative"),
        CheckConstraint(
            "size_min IS NULL OR size_max IS NULL OR size_max > size_min", name="size_range"
        ),
        CheckConstraint("pricing IN ('md', 'lot')", name="pricing"),
        Index("ix_quote_work_standards_work_type_code", "work_type_code"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    work_type_code: Mapped[str] = mapped_column(String(50))
    work_type_name: Mapped[str] = mapped_column(String(100))
    product_family: Mapped[str | None] = mapped_column(String(50))
    size_min: Mapped[Decimal | None] = mapped_column(Numeric)
    size_max: Mapped[Decimal | None] = mapped_column(Numeric)
    persons: Mapped[Decimal] = mapped_column(Numeric)
    days: Mapped[Decimal] = mapped_column(Numeric)
    rate_code: Mapped[str] = mapped_column(String(100))
    # 자료 요청 표에서 온 건별 작업량이면 그 견적(기준 후보: is_active = false로 들어온다)
    source_quote_history_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("quote_history.id")
    )
    sort_order: Mapped[int] = mapped_column(Integer, server_default="0")
    is_active: Mapped[bool] = mapped_column(Boolean, server_default="true")
    pricing: Mapped[str] = mapped_column(String(8), server_default="md")
    memo: Mapped[str | None] = mapped_column(String(1000))
    data_source: Mapped[str] = mapped_column(String(16))
    created_by: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"))
    updated_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class QuotePartPrice(Base):
    """구매품·부속의 회사 단가표(QTE-03): 품목 이름 + 도면에 적힌 규격 글자들 → 대표 단가.

    도면 BOM의 구매품 줄 이름에 match_texts 가운데 하나가 들어 있으면 그 단가를 추천한다.
    대표 단가는 규격에 따라 다를 수 있어(비고에 규격별 단가) 견적에서는 늘 추정으로 보인다.
    unit_price가 비면 회사도 단가를 모르는 품목이다: 견적에서 없음(빨간 칸)으로 남긴다.
    같은 이름은 한 줄(값이 바뀌면 고친다). 지우지 않는다. 쓰지 않는 줄은 is_active = false.
    열람은 permissions.can_view_prices 역할만(단가).
    """

    __tablename__ = "quote_part_prices"
    __table_args__ = (
        CheckConstraint(DATA_SOURCE_CHECK, name="data_source"),
        CheckConstraint("unit_price IS NULL OR unit_price >= 0", name="unit_price_non_negative"),
        UniqueConstraint("name", "data_source"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    # 도면에 적힌 글자(규격) 목록. 견적의 구매품 줄 이름과 견준다
    match_texts: Mapped[list[str]] = mapped_column(JSONB, server_default="[]")
    unit_price: Mapped[Decimal | None] = mapped_column(Numeric)
    price_unit: Mapped[str] = mapped_column(String(50), server_default="원/개")
    vendor: Mapped[str | None] = mapped_column(String(200))
    memo: Mapped[str | None] = mapped_column(String(1000))
    is_active: Mapped[bool] = mapped_column(Boolean, server_default="true")
    data_source: Mapped[str] = mapped_column(String(16))
    source_batch_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("baseline_import_batches.id")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


CAD_ANSWER_SIDES = ("rule", "vision", "both", "neither", "unknown")


class CadDrawingAnswer(Base):
    """도면 확인표 정답(HUB-05, QTE-02).

    회사가 "프로그램이 읽은 값 / AI가 읽은 값" 가운데 맞는 쪽을 골라 준 것이다.
    칸 1개 = 도면 파일 × 항목. correct_side: rule = 프로그램, vision = AI, both = 둘 다 맞음,
    neither = 둘 다 틀림(맞는 값은 correct_value), unknown = 모름.
    """

    __tablename__ = "cad_drawing_answers"
    __table_args__ = (
        CheckConstraint(DATA_SOURCE_CHECK, name="data_source"),
        CheckConstraint(
            "correct_side IN ('rule', 'vision', 'both', 'neither', 'unknown')", name="correct_side"
        ),
        UniqueConstraint("drawing_file", "feature_label"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    drawing_file: Mapped[str] = mapped_column(String(500))
    cad_file_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("cad_files.id"))
    feature_label: Mapped[str] = mapped_column(String(100))
    rule_value: Mapped[str | None] = mapped_column(String(500))
    vision_value: Mapped[str | None] = mapped_column(String(500))
    correct_side: Mapped[str] = mapped_column(String(16))
    correct_value: Mapped[str | None] = mapped_column(String(500))
    memo: Mapped[str | None] = mapped_column(String(1000))
    data_source: Mapped[str] = mapped_column(String(16))
    source_batch_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("baseline_import_batches.id")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class QuoteDocument(Base):
    """규칙 원가로 만든 견적서(QTE-03). 열람·작성은 permissions.can_view_prices 역할만.

    원가가 불완전하면 단가·금액은 NULL이고 cost_status = incomplete.
    원가 줄 메모(확인 필요)가 있으면 needs_review = true.
    만들 때의 원가·메모를 그대로 남긴다(원가가 나중에 바뀌어도 견적서는 그대로).
    """

    __tablename__ = "quote_documents"
    __table_args__ = (
        CheckConstraint(DATA_SOURCE_CHECK, name="data_source"),
        CheckConstraint("quantity >= 1", name="quantity_positive"),
        CheckConstraint("cost_status IN ('complete', 'incomplete')", name="cost_status"),
        Index("ix_quote_documents_bom_id", "bom_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    quote_no: Mapped[str] = mapped_column(String(40), unique=True)
    bom_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("generated_boms.id"))
    rule_quote_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("rule_quotes.id"))
    file_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("cad_files.id"))
    customer_name: Mapped[str | None] = mapped_column(String(200))
    quantity: Mapped[int] = mapped_column(Integer)
    unit_price: Mapped[Decimal | None] = mapped_column(Numeric)
    total_amount: Mapped[Decimal | None] = mapped_column(Numeric)
    cost_status: Mapped[str] = mapped_column(String(16))
    needs_review: Mapped[bool] = mapped_column(Boolean)
    # 견적서에 함께 보이는 사유(빠진 입력값 요약, 확인 필요 메모)
    notes: Mapped[list[Any]] = mapped_column(JSONB)
    # 견적 구조의 금액 구성(1대 기준): 본체와 그 안의 항목, 운반·설치, 관리비, 이윤, 합계 밖 옵션.
    # 공정 공수 구조의 견적서는 빈 값이다.
    breakdown: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default="{}")
    valid_until: Mapped[date] = mapped_column(Date)
    remarks: Mapped[str | None] = mapped_column(String(500))
    data_source: Mapped[str] = mapped_column(String(16))
    created_by: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# ---------------------------------------------------------------- AI Agent (AGT-01, AGT-05)

AGENT_QUESTION_STATUSES = ("running", "completed", "failed", "aborted")


class AgentQuestion(Base):
    """Agent 질문 이력(AGT-05). 질문 하나 = 행 하나. 실패·중단한 질문도 상태와 함께 남긴다.

    API 키·세션 쿠키·비밀번호·모델 입력 항목(도구 결과 전체)은 저장하지 않는다.
    """

    __tablename__ = "agent_questions"
    __table_args__ = (
        CheckConstraint(DATA_SOURCE_CHECK, name="data_source"),
        CheckConstraint("status IN ('running', 'completed', 'failed', 'aborted')", name="status"),
        Index("ix_agent_questions_user_id_asked_at", "user_id", "asked_at"),
        Index("ix_agent_questions_asked_at", "asked_at"),
        # 사용자당 동시 진행 질문 1건(동시 요청도 DB에서 막는다)
        Index(
            "uq_agent_questions_running_user_id",
            "user_id",
            unique=True,
            postgresql_where=text("status = 'running'"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"))
    asked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    question: Mapped[str] = mapped_column(String(1000))
    # 모델의 최종 답변 원문. 실패·중단이면 NULL(사용자 안내 문구는 abort_reason으로 만든다).
    answer: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16))
    # 실패·중단 사유 코드(app/agent_runner.py의 STOP_MESSAGES)
    abort_reason: Mapped[str | None] = mapped_column(String(32))
    needs_evidence_check: Mapped[bool] = mapped_column(Boolean, server_default="false")
    # 답변에 있으나 이번 질문의 도구 결과·질문에 없는 숫자 목록
    unverified_numbers: Mapped[list[str]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    # 문서 검색으로 찾은 부분 [{doc_no, revision, title, section, chunk_seq, numbers}].
    # numbers = 답변의 숫자 가운데 그 부분에 적혀 있는 것(어느 문서의 어느 부분에서 온 숫자인지)
    document_sources: Mapped[list[Any]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    model: Mapped[str] = mapped_column(String(64))
    data_source: Mapped[str] = mapped_column(String(16))
    duration_ms: Mapped[int | None] = mapped_column(Integer)


class AgentModelRequest(Base):
    """질문 하나에서 보낸 모델 요청(재시도 포함). 토큰·소요 시간·오류 종류만 기록한다."""

    __tablename__ = "agent_model_requests"
    __table_args__ = (
        Index("ix_agent_model_requests_question_id", "question_id"),
        Index("ix_agent_model_requests_created_at", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    question_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("agent_questions.id"))
    # 질문 안에서의 순번(1부터, 재시도도 하나로 센다)
    seq: Mapped[int] = mapped_column(Integer)
    # 1 = 첫 시도, 2 = 재시도
    attempt: Mapped[int] = mapped_column(Integer)
    model: Mapped[str] = mapped_column(String(64))
    # completed / incomplete / failed(응답 status) / error(호출 예외)
    status: Mapped[str] = mapped_column(String(16))
    incomplete_reason: Mapped[str | None] = mapped_column(String(32))
    # 오류 종류 코드만(예: rate_limited, http_503, network). 오류 메시지 원문은 저장하지 않는다.
    error_kind: Mapped[str | None] = mapped_column(String(64))
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    cached_input_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    reasoning_tokens: Mapped[int | None] = mapped_column(Integer)
    # 설정 단가 × 토큰 / 1,000,000 (USD). 반올림하지 않는다. 단가가 없으면 NULL.
    cost_usd: Mapped[Decimal | None] = mapped_column(Numeric)
    duration_ms: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AgentToolCall(Base):
    """모델이 요청한 도구 호출. 검증을 통과한 인자와 결과 요약(건수, 근거 ID 20개)만 저장한다."""

    __tablename__ = "agent_tool_calls"
    __table_args__ = (Index("ix_agent_tool_calls_question_id", "question_id"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    question_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("agent_questions.id"))
    model_request_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("agent_model_requests.id"))
    seq: Mapped[int] = mapped_column(Integer)
    # 모델이 요청한 이름(목록에 없을 수 있음, 64자로 자름)
    tool_name: Mapped[str] = mapped_column(String(64))
    # 검증을 통과한 인자만. 검증 실패면 NULL
    arguments: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    # ok / unknown_tool / invalid_arguments / forbidden / limit_exceeded / error
    status: Mapped[str] = mapped_column(String(32))
    # 검증 실패한 인자 이름 목록(값은 저장하지 않는다)
    error_fields: Mapped[list[str]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    result_count: Mapped[int | None] = mapped_column(Integer)
    total_count: Mapped[int | None] = mapped_column(Integer)
    truncated: Mapped[bool] = mapped_column(Boolean, server_default="false")
    # {"kind": "sales_order" 등, "ids": [최대 20개]}
    evidence: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    duration_ms: Mapped[int] = mapped_column(Integer)


# ---------------------------------------------------------------- 설비 수집 (KD-IOT-01)


class EquipmentTelemetry(Base):
    """설비에서 온 메시지 하나 = 행 하나(DSH-03, PRC-02).

    message_id가 고유 키다. 같은 메시지가 다시 와도 한 번만 저장한다.
    equipment_time은 설비 시각(UTC), received_at은 수집 서비스가 받은 시각(DB now()).
    도착 순서와 설비 시각 순서가 다를 수 있으므로 집계는 equipment_time·seq 순서로 한다.
    """

    __tablename__ = "equipment_telemetry"
    __table_args__ = (
        CheckConstraint(DATA_SOURCE_CHECK, name="data_source"),
        CheckConstraint("state IN ('RUN', 'IDLE', 'STOP', 'ALARM')", name="state"),
        CheckConstraint("produced_count >= 0", name="produced_count_nonnegative"),
        CheckConstraint("seq >= 0", name="seq_nonnegative"),
        Index(
            "ix_equipment_telemetry_equipment_code_equipment_time",
            "equipment_code",
            "equipment_time",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    message_id: Mapped[str] = mapped_column(String(36), unique=True)
    equipment_code: Mapped[str] = mapped_column(String(64))
    seq: Mapped[int] = mapped_column(BigInteger)
    equipment_time: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    state: Mapped[str] = mapped_column(String(8))
    job_no: Mapped[str | None] = mapped_column(String(64))
    job_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    job_ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    produced_count: Mapped[int] = mapped_column(Integer)
    # 측정값 묶음 {신호 이름: 숫자}. 측정값을 읽지 않는 설비는 NULL(회사의 설비 구성이 정한다)
    # none_as_null: 값이 없으면 JSON null이 아니라 SQL NULL로 둔다(IS NULL로 가려낼 수 있게)
    signals: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    data_source: Mapped[str] = mapped_column(String(16))
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class IotRejectedMessage(Base):
    """형식이 틀려 저장하지 못한 설비 메시지. 버리지 않고 사유와 함께 남긴다(KD-IOT-01).

    payload는 받은 본문의 앞부분만 보관한다(길이 상한은 설정 iot_rejected_payload_max_chars).
    """

    __tablename__ = "iot_rejected_messages"
    __table_args__ = (Index("ix_iot_rejected_messages_received_at", "received_at"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    topic: Mapped[str] = mapped_column(String(255))
    # 고정 사유 코드(app/iot/ingest.py REASONS)
    reason: Mapped[str] = mapped_column(String(32))
    payload: Mapped[str] = mapped_column(Text)
    payload_bytes: Mapped[int] = mapped_column(Integer)
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


# ------------------------------------------- 바깥 상태 서버에서 당겨 읽기 (REQ-IOT, DSH-03, PRC-02)
# 회사의 바깥 상태 서버를 주기적으로 읽어 쌓는다(app/iot/ext_status/). 응답의 모양은 회사 폴더의
# 상태 원본 모듈이 맡고, 아래 표에는 정규화된 값과 받은 줄 원본만 둔다.


class ExtStatusSnapshot(Base):
    """바깥 상태 서버의 스냅샷 하나 = 행 하나. 받은 값 그대로 둔다(원본).

    (line_code, snapshot_id)가 고유 키다. 같은 스냅샷을 다시 받아도 한 번만 저장한다.
    line_state는 받은 값 그대로다(상태 행 equipment_telemetry에는 우리 상태로 바꿔 넣는다).
    stale = 원본이 "수집지연"이라고 한 값. 보관 기간이 지나면 지운다(상태가 바뀐 스냅샷은 남긴다).
    """

    __tablename__ = "ext_status_snapshots"
    __table_args__ = (
        CheckConstraint(DATA_SOURCE_CHECK, name="data_source"),
        UniqueConstraint("line_code", "snapshot_id"),
        Index("ix_ext_status_snapshots_line_code_collected_at", "line_code", "collected_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    line_code: Mapped[str] = mapped_column(String(64))
    snapshot_id: Mapped[int] = mapped_column(BigInteger)
    collected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    elapsed_seconds: Mapped[int | None] = mapped_column(Integer)
    stale: Mapped[bool] = mapped_column(Boolean)
    line_state: Mapped[str] = mapped_column(String(16))
    last_alarm_code: Mapped[str | None] = mapped_column(String(64))
    # 64비트 상태 값(부호 없는 값이 BIGINT 범위를 넘을 수 있어 NUMERIC으로 둔다)
    status_word: Mapped[Decimal | None] = mapped_column(Numeric(20, 0))
    # 워드 이름 → 16진 문자열
    words: Mapped[dict[str, Any]] = mapped_column(JSONB)
    job_no: Mapped[str | None] = mapped_column(String(64))
    coil_code: Mapped[str | None] = mapped_column(String(64))
    # 원본의 줄 목록 그대로(키는 회사마다 다르다. 화면에 쓰는 키는 원본 모듈의 DISPLAY_FIELDS)
    items: Mapped[list[Any]] = mapped_column(JSONB)
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    data_source: Mapped[str] = mapped_column(String(16))


class ExtStatusMinute(Base):
    """설비 상태의 분 단위 요약: 라인 하나의 1분 = 행 하나. 계속 남긴다.

    보관 기간이 지난 원본을 지우기 전에 만든다(app/iot/ext_status/retention.py).
    first/last_snapshot_id = 요약에 들어간 스냅샷 번호의 범위.
    state_counts = {받은 상태 글자: 스냅샷 수}(수집지연은 빼고 stale_count로 센다).
    signals = {신호 이름: {min, max, sum, count}}(평균은 sum ÷ count. 반올림해 두지 않는다).
    """

    __tablename__ = "ext_status_minutes"
    __table_args__ = (
        CheckConstraint(DATA_SOURCE_CHECK, name="data_source"),
        UniqueConstraint("line_code", "minute_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    line_code: Mapped[str] = mapped_column(String(64))
    minute_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    first_snapshot_id: Mapped[int] = mapped_column(BigInteger)
    last_snapshot_id: Mapped[int] = mapped_column(BigInteger)
    sample_count: Mapped[int] = mapped_column(Integer)
    stale_count: Mapped[int] = mapped_column(Integer)
    state_counts: Mapped[dict[str, Any]] = mapped_column(JSONB)
    produced_min: Mapped[int | None] = mapped_column(Integer)
    produced_max: Mapped[int | None] = mapped_column(Integer)
    signals: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    # 그 1분의 마지막 작업지시 번호·코일 코드
    job_no: Mapped[str | None] = mapped_column(String(64))
    coil_code: Mapped[str | None] = mapped_column(String(64))
    data_source: Mapped[str] = mapped_column(String(16))


class ExtStatusCursor(Base):
    """라인마다 어디까지 받았는가와 수집기의 상태. 라인 하나에 행 하나.

    last_snapshot_id가 비어 있으면 아직 받은 것이 없는 라인이다(첫 수집 범위만큼 과거부터 받는다).
    halted = 인증 문제로 멈춘 상태. 사람이 `python -m app.cli ext-status resume`으로만 푼다.
    halt_reason과 last_error_code에는 고정 문구·고정 낱말만 넣는다(예외 원문을 넣지 않는다).
    current_* = 가장 최근 "지금 상태" 조회 결과(이력이 비어 있어도 통신 끊김을 알 수 있게).
    """

    __tablename__ = "ext_status_cursors"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    line_code: Mapped[str] = mapped_column(String(64), unique=True)
    last_snapshot_id: Mapped[int | None] = mapped_column(BigInteger)
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error_code: Mapped[str | None] = mapped_column(String(32))
    last_error_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    halted: Mapped[bool] = mapped_column(Boolean, server_default="false")
    halt_reason: Mapped[str | None] = mapped_column(String(200))
    current_state: Mapped[str | None] = mapped_column(String(16))
    current_stale: Mapped[bool | None] = mapped_column(Boolean)
    current_collected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    current_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    line_name: Mapped[str | None] = mapped_column(String(100))


class EquipmentStatusBit(Base):
    """상태 워드의 비트 뜻(기준정보). `python -m app.cli import-status-bits`로 넣는다.

    mask = 1 << bit. is_alarm인 비트만 알람 구간(ext_status_alarm_events)을 기록한다.
    같은 비트의 뜻이 바뀌면 effective_from(적용 시작일)이 다른 행을 더한다.
    """

    __tablename__ = "equipment_status_bits"
    __table_args__ = (
        CheckConstraint("bit >= 0 AND bit <= 15", name="bit_range"),
        UniqueConstraint("line_code", "word", "bit", "effective_from"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    line_code: Mapped[str] = mapped_column(String(64))
    word: Mapped[str] = mapped_column(String(8))
    bit: Mapped[int] = mapped_column(SmallInteger)
    mask: Mapped[int] = mapped_column(Integer)
    code_name: Mapped[str] = mapped_column(String(64))
    description: Mapped[str] = mapped_column(String(200))
    is_alarm: Mapped[bool] = mapped_column(Boolean)
    effective_from: Mapped[date] = mapped_column(Date)


class ExtStatusAlarmEvent(Base):
    """알람 비트가 켜져 있던 구간 하나. 끝나지 않은 구간(ended_at NULL)은 비트마다 하나뿐이다."""

    __tablename__ = "ext_status_alarm_events"
    __table_args__ = (
        Index(
            "uq_ext_status_alarm_events_open",
            "line_code",
            "word",
            "bit",
            unique=True,
            postgresql_where=text("ended_at IS NULL"),
        ),
        Index("ix_ext_status_alarm_events_line_code_started_at", "line_code", "started_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    line_code: Mapped[str] = mapped_column(String(64))
    word: Mapped[str] = mapped_column(String(8))
    bit: Mapped[int] = mapped_column(SmallInteger)
    started_snapshot_id: Mapped[int] = mapped_column(BigInteger)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ended_snapshot_id: Mapped[int | None] = mapped_column(BigInteger)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


# ------------------------------------------- 수주 → 입고 → 공정 → 검사 → 출하 → 클레임 (추적)
# 주문 설계·제작: 수주 1건 = 제작 1건. 아래 표가 수주번호·LOT 번호로 이어진다.
# 검사 종류·공정 목록·KPI 기준값은 회사 프로필에서 받는다(표에는 코드만 저장한다).


class ProductionOrder(Base):
    """만드는 일 한 건(줄 하나 = 작업지시 하나). 추적의 중심 (PRC-01, SHP-01, KPI-01).

    order_no는 수주번호다. 엑셀로 올린 수주(sales_orders)와는 order_no로 이어진다(강제하지 않음).
    수주 1건에 줄이 여러 개일 수 있다(work_order_seq = 그 수주 안의 순번, 1부터). 수주 1건에 1건만
    만드는 회사는 늘 순번 1만 쓴다(회사 프로필의 work_orders_per_order).
    order_confirmed_at = 수주 확정 시각, work_order_confirmed_at = 작업지시 확정 시각.
    시각이 비어 있으면 리드타임 계산에서 빠진다(0으로 계산하지 않는다).
    planned_quantity = 이 작업지시로 만들 수량(없으면 NULL, 단위는 아직 정하지 않았다).
    """

    __tablename__ = "production_orders"
    __table_args__ = (
        CheckConstraint(DATA_SOURCE_CHECK, name="data_source"),
        CheckConstraint("work_order_seq >= 1", name="work_order_seq_positive"),
        CheckConstraint("revision >= 1", name="revision_positive"),
        CheckConstraint(
            "planned_quantity IS NULL OR planned_quantity > 0", name="planned_quantity_positive"
        ),
        UniqueConstraint("order_no", "work_order_seq"),
        Index("ix_production_orders_customer_id", "customer_id"),
        Index("ix_production_orders_site_id", "site_id"),
        Index("ix_production_orders_estimate_id", "estimate_id"),
    )

    # 견적 작성 화면에서 확정한 견적으로 만든 건이면 그 견적(다른 길로 만든 건은 NULL)
    estimate_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("estimates.id"))

    # 현장 단위 구조를 쓰는 회사: 작업지시 한 건 = 현장의 구역 × 규격(다른 회사는 모두 NULL)
    site_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("sites.id"))
    zone: Mapped[str | None] = mapped_column(String(50))
    spec_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("member_specs.id"))
    planned_ship_date: Mapped[date | None] = mapped_column(Date)

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    order_no: Mapped[str] = mapped_column(String(50))
    work_order_seq: Mapped[int] = mapped_column(Integer, server_default="1")
    # 정밀도·단위·반올림 규칙은 업무 요구사항 확정 후 결정한다(CLAUDE.md). 자릿수 제한 없는 NUMERIC.
    planned_quantity: Mapped[Decimal | None] = mapped_column(Numeric)
    customer_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("customers.id"))
    model_code: Mapped[str | None] = mapped_column(String(50))
    product_name: Mapped[str] = mapped_column(String(200))
    drawing_no: Mapped[str | None] = mapped_column(String(50))
    quote_no: Mapped[str | None] = mapped_column(String(50))
    order_confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    due_date: Mapped[date | None] = mapped_column(Date)
    work_order_no: Mapped[str | None] = mapped_column(String(50), unique=True)
    # 작업지시서의 판. 견적이 바뀌어 줄을 바꾸면 오른다(앞 판은 work_order_revisions)
    revision: Mapped[int] = mapped_column(Integer, server_default="1")
    work_order_confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    remarks: Mapped[str | None] = mapped_column(String(500))
    data_source: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class MaterialLot(Base):
    """원자재 입고 1건 = 원자재 LOT 1개 (INB-01, INB-02). 단가는 can_view_prices 역할만 본다."""

    __tablename__ = "material_lots"
    __table_args__ = (
        CheckConstraint(DATA_SOURCE_CHECK, name="data_source"),
        CheckConstraint("weight_kg > 0", name="weight_positive"),
        CheckConstraint("unit_price IS NULL OR unit_price >= 0", name="unit_price_non_negative"),
        Index("ix_material_lots_received_on", "received_on"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    lot_no: Mapped[str] = mapped_column(String(50), unique=True)
    received_on: Mapped[date] = mapped_column(Date)
    supplier_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("customers.id"))
    material_grade: Mapped[str] = mapped_column(String(100))
    spec: Mapped[str] = mapped_column(String(200))
    # 정밀도·반올림 규칙은 업무 요구사항 확정 후 결정한다(CLAUDE.md). 자릿수 제한 없는 NUMERIC.
    weight_kg: Mapped[Decimal] = mapped_column(Numeric)
    unit_price: Mapped[Decimal | None] = mapped_column(Numeric)
    mill_cert_no: Mapped[str | None] = mapped_column(String(100))
    # 용해 번호(Heat No.). 잔재를 쓸 때도 원래 LOT의 이 번호까지 따라간다. 모르면 NULL
    heat_no: Mapped[str | None] = mapped_column(String(100))
    remarks: Mapped[str | None] = mapped_column(String(500))
    data_source: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))
    updated_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))


class InboundPlan(Base):
    """입고 예정 1줄 = 발주한 자재가 언제 들어오기로 했는가 (INB-01).

    [가정] 발주 한 줄에 원자재 LOT 하나가 들어온다(나눠 들어오는 경우는 실제 발주 자료를
    받은 뒤 정한다).
    입고를 등록하면 material_lot_id가 채워지고 "들어올 것"에서 빠진다. 단가는 두지 않는다.
    """

    __tablename__ = "inbound_plans"
    __table_args__ = (
        CheckConstraint(DATA_SOURCE_CHECK, name="data_source"),
        CheckConstraint("weight_kg > 0", name="weight_positive"),
        Index("ix_inbound_plans_expected_on", "expected_on"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    plan_no: Mapped[str] = mapped_column(String(50), unique=True)
    expected_on: Mapped[date] = mapped_column(Date)
    supplier_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("customers.id"))
    material_grade: Mapped[str] = mapped_column(String(100))
    spec: Mapped[str] = mapped_column(String(200))
    weight_kg: Mapped[Decimal] = mapped_column(Numeric)
    remarks: Mapped[str | None] = mapped_column(String(500))
    # 이 예정으로 들어온 원자재 LOT. 비어 있으면 아직 들어오지 않았다
    material_lot_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("material_lots.id"), unique=True
    )
    data_source: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class MaterialUsage(Base):
    """원자재 LOT을 어느 제작 건에 썼는가 (INB-02, SHP-02)."""

    __tablename__ = "material_usages"
    __table_args__ = (
        UniqueConstraint("material_lot_id", "production_order_id"),
        CheckConstraint(
            "used_weight_kg IS NULL OR used_weight_kg > 0", name="used_weight_positive"
        ),
        Index("ix_material_usages_production_order_id", "production_order_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    material_lot_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("material_lots.id"))
    production_order_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("production_orders.id"))
    used_weight_kg: Mapped[Decimal | None] = mapped_column(Numeric)
    used_on: Mapped[date | None] = mapped_column(Date)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ProcessResult(Base):
    """제작 건의 공정별 시작·종료 시각 (PRC-01). 리드타임 계산의 원천. 공정 코드는 회사 공정."""

    __tablename__ = "process_results"
    __table_args__ = (
        UniqueConstraint("production_order_id", "process_code"),
        CheckConstraint(
            "started_at IS NULL OR ended_at IS NULL OR ended_at >= started_at", name="time_order"
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    production_order_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("production_orders.id"))
    process_code: Mapped[str] = mapped_column(String(50))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    is_outsourced: Mapped[bool] = mapped_column(Boolean, server_default="false")
    vendor_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("customers.id"))
    remarks: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))


class Inspection(Base):
    """검사 결과 1건 (SHP-03). 대상은 원자재 LOT 또는 제작 건 중 하나. 종류 코드는 회사 프로필."""

    __tablename__ = "inspections"
    __table_args__ = (
        CheckConstraint("result IN ('pass', 'fail')", name="result"),
        CheckConstraint(
            "(material_lot_id IS NULL) <> (production_order_id IS NULL)", name="one_target"
        ),
        Index("ix_inspections_material_lot_id", "material_lot_id"),
        Index("ix_inspections_production_order_id", "production_order_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    inspection_type: Mapped[str] = mapped_column(String(32))
    material_lot_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("material_lots.id"))
    production_order_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("production_orders.id")
    )
    result: Mapped[str] = mapped_column(String(8))
    inspected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    inspector: Mapped[str | None] = mapped_column(String(100))
    details: Mapped[str | None] = mapped_column(String(500))
    # 측정기 이름·번호(현장 화면에서 넣는다)
    instrument: Mapped[str | None] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))


class Shipment(Base):
    """출하 1건 = 제품 LOT 1개 (SHP-01, SHP-02). shipped_at = 출하 완료 시각(비면 출하 전).

    만드는 일 한 건에 출하(제품 LOT)가 여러 개일 수 있다(회사 프로필의 lots_per_work_order).
    quantity = 이 LOT의 수량(없으면 NULL, 단위는 아직 정하지 않았다).
    """

    __tablename__ = "shipments"
    __table_args__ = (
        CheckConstraint("quantity IS NULL OR quantity > 0", name="quantity_positive"),
        Index("ix_shipments_production_order_id", "production_order_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    shipment_no: Mapped[str] = mapped_column(String(50), unique=True)
    product_lot_no: Mapped[str] = mapped_column(String(50), unique=True)
    production_order_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("production_orders.id"))
    quantity: Mapped[Decimal | None] = mapped_column(Numeric)
    planned_ship_date: Mapped[date | None] = mapped_column(Date)
    shipped_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # 만든 것을 쌓아 둔 곳(현장 화면의 마감에서 고른다). 모르면 NULL
    location_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("locations.id"))
    remarks: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))


class OrderDrawing(Base):
    """제작 건이 따를 도면·개정과 승인 (현장 화면). 고치지 않고 줄을 더한다(마지막이 지금 도면)."""

    __tablename__ = "order_drawings"
    __table_args__ = (Index("ix_order_drawings_production_order_id", "production_order_id"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    production_order_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("production_orders.id"))
    # 올려 둔 도면 파일. 종이 도면만 있으면 NULL
    cad_file_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("cad_files.id"))
    drawing_no: Mapped[str] = mapped_column(String(100))
    revision: Mapped[str] = mapped_column(String(50))
    note: Mapped[str | None] = mapped_column(String(500))
    approved_by: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"))
    approved_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class FieldJob(Base):
    """현장 작업 1건 = 제작 건 × 공정 × 부위(또는 작업지시 줄) × 재작업 순번 (PRC-01).

    공정의 시작·종료 시각은 process_results가 주인이라 여기에 두지 않는다. 사람별 시간은
    field_work_segments에 있고, 경과·중지·순작업 시간과 투입 공수는 저장하지 않고 계산한다.
    """

    __tablename__ = "field_jobs"
    __table_args__ = (
        # 줄 번호가 없는 작업도 하나만 있어야 한다(NULL을 같은 값으로 본다)
        UniqueConstraint(
            "production_order_id",
            "process_code",
            "part",
            "work_order_line_id",
            "rework_seq",
            name="uq_field_jobs_target",
            postgresql_nulls_not_distinct=True,
        ),
        CheckConstraint("rework_seq >= 0", name="rework_seq_non_negative"),
        CheckConstraint(
            "(total_qty IS NULL AND good_qty IS NULL AND defect_qty IS NULL"
            " AND pending_qty IS NULL) OR (good_qty >= 0 AND defect_qty >= 0"
            " AND pending_qty >= 0 AND total_qty = good_qty + defect_qty + pending_qty)",
            name="quantity_sum",
        ),
        CheckConstraint(
            "quantity_source IN ('manual', 'equipment_confirmed')", name="quantity_source"
        ),
        Index("ix_field_jobs_process_code_closed_at", "process_code", "closed_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    production_order_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("production_orders.id"))
    process_code: Mapped[str] = mapped_column(String(50))
    # 부위(BOM의 부위 이름). 나누지 않으면 빈 글자
    part: Mapped[str] = mapped_column(String(50), server_default="", default="")
    work_order_line_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("work_order_lines.id")
    )
    # 0 = 처음 작업, 1부터 = 재작업
    rework_seq: Mapped[int] = mapped_column(Integer, server_default="0", default=0)
    # 이 작업이 따른 도면(시작할 때의 승인 도면)
    order_drawing_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("order_drawings.id")
    )
    # 나중에 제작 인건비 기준으로 쓸 분류(그때의 값을 남긴다). 견적 계산에는 아직 쓰지 않는다
    product_family: Mapped[str | None] = mapped_column(String(100))
    size_value: Mapped[Decimal | None] = mapped_column(Numeric)
    size_unit: Mapped[str | None] = mapped_column(String(20))
    work_type: Mapped[str | None] = mapped_column(String(50))
    completed_scope: Mapped[str | None] = mapped_column(String(100))
    # 수량: 총생산 = 양품 + 불량 + 검사 대기. 넷 다 있거나 넷 다 없다
    total_qty: Mapped[Decimal | None] = mapped_column(Numeric)
    good_qty: Mapped[Decimal | None] = mapped_column(Numeric)
    defect_qty: Mapped[Decimal | None] = mapped_column(Numeric)
    pending_qty: Mapped[Decimal | None] = mapped_column(Numeric)
    # manual = 손으로 넣음, equipment_confirmed = 설비 값을 작업자가 확인하거나 고쳐서 저장
    quantity_source: Mapped[str | None] = mapped_column(String(20))
    equipment_code: Mapped[str | None] = mapped_column(String(50))
    equipment_collected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    issue_note: Mapped[str | None] = mapped_column(String(500))
    # 마감에서 만든 출하(제품 LOT). 마감할 때 만들지 않는 회사·공정은 NULL
    shipment_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("shipments.id"))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    closed_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    created_by: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class FieldJobCheck(Base):
    """현장 작업의 확인 항목 하나(준비·마감). 항목 목록은 회사 프로필에 있다."""

    __tablename__ = "field_job_checks"
    __table_args__ = (
        UniqueConstraint("job_id", "item_code"),
        CheckConstraint("result IN ('ok', 'not_applicable')", name="result"),
        # 해당 없음은 근거와 함께 남긴다
        CheckConstraint("result = 'ok' OR note IS NOT NULL", name="reason_required"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    job_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("field_jobs.id"))
    item_code: Mapped[str] = mapped_column(String(50))
    result: Mapped[str] = mapped_column(String(16))
    note: Mapped[str | None] = mapped_column(String(500))
    checked_by: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"))
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class FieldWorkSegment(Base):
    """한 사람이 한 작업에 쓴 시간 한 토막: 작업(work) 또는 중지(pause)."""

    __tablename__ = "field_work_segments"
    __table_args__ = (
        CheckConstraint("kind IN ('work', 'pause')", name="kind"),
        CheckConstraint("ended_at IS NULL OR ended_at >= started_at", name="time_order"),
        CheckConstraint("kind = 'work' OR reason_code IS NOT NULL", name="pause_reason"),
        # 한 사람이 동시에 두 작업을 할 수 없다
        Index(
            "uq_field_work_segments_open_work",
            "user_id",
            unique=True,
            postgresql_where=text("ended_at IS NULL AND kind = 'work'"),
        ),
        # 한 작업에서 한 사람의 열린 토막은 하나다
        Index(
            "uq_field_work_segments_open_job",
            "job_id",
            "user_id",
            unique=True,
            postgresql_where=text("ended_at IS NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    job_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("field_jobs.id"))
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"))
    kind: Mapped[str] = mapped_column(String(8))
    reason_code: Mapped[str | None] = mapped_column(String(50))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class FieldJobMaterial(Base):
    """현장 작업에 넣은 원자재 LOT. 투입 기록(material_usages)을 가리키기만 한다."""

    __tablename__ = "field_job_materials"
    __table_args__ = (UniqueConstraint("job_id", "material_usage_id"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    job_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("field_jobs.id"))
    material_usage_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("material_usages.id"))
    # 이 현장 화면이 투입 기록을 만들었는가(고른 것을 빼면 그 기록도 지운다)
    created_usage: Mapped[bool] = mapped_column(Boolean)
    created_by: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Measurement(Base):
    """실측값 하나. 검사(inspections) 또는 현장 작업의 초품 확인 가운데 하나에 붙는다.

    기준·하한·상한은 잴 때의 등록된 기준을 그대로 남긴 것이다. 등록된 기준이 없으면 NULL이다.
    """

    __tablename__ = "measurements"
    __table_args__ = (
        CheckConstraint("(inspection_id IS NULL) <> (field_job_id IS NULL)", name="one_target"),
        Index("ix_measurements_inspection_id", "inspection_id"),
        Index("ix_measurements_field_job_id", "field_job_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    inspection_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("inspections.id"))
    field_job_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("field_jobs.id"))
    item_name: Mapped[str] = mapped_column(String(100))
    value: Mapped[Decimal] = mapped_column(Numeric)
    unit: Mapped[str | None] = mapped_column(String(20))
    criterion: Mapped[str | None] = mapped_column(String(500))
    lower_limit: Mapped[Decimal | None] = mapped_column(Numeric)
    upper_limit: Mapped[Decimal | None] = mapped_column(Numeric)
    measured_by: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"))
    measured_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class InspectionRequirement(Base):
    """이 제작 건에 그 검사를 적용하는가와 근거(건마다 정하는 검사 종류만)."""

    __tablename__ = "inspection_requirements"
    __table_args__ = (UniqueConstraint("production_order_id", "inspection_type"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    production_order_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("production_orders.id"))
    inspection_type: Mapped[str] = mapped_column(String(32))
    is_applicable: Mapped[bool] = mapped_column(Boolean)
    basis: Mapped[str] = mapped_column(String(500))
    decided_by: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"))
    decided_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class InspectionFile(Base):
    """검사 근거자료(사진·성적서) 원본. 검사 결과 한 건에 붙는다."""

    __tablename__ = "inspection_files"
    __table_args__ = (Index("ix_inspection_files_inspection_id", "inspection_id"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    inspection_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("inspections.id"))
    file_name: Mapped[str] = mapped_column(String(255))
    content_type: Mapped[str] = mapped_column(String(50))
    file_size: Mapped[int] = mapped_column(Integer)
    sha256: Mapped[str] = mapped_column(String(64))
    content: Mapped[bytes] = mapped_column(LargeBinary)
    uploaded_by: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"))
    uploaded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class Claim(Base):
    """클레임 1건 (SHP-04). 출하(제품 LOT)에 이어지고, 거기서 공정·검사·원자재 이력을 따라간다."""

    __tablename__ = "claims"
    __table_args__ = (
        CheckConstraint("status IN ('open', 'closed')", name="status"),
        Index("ix_claims_shipment_id", "shipment_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    claim_no: Mapped[str] = mapped_column(String(50), unique=True)
    shipment_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("shipments.id"))
    received_on: Mapped[date] = mapped_column(Date)
    claim_type: Mapped[str] = mapped_column(String(32))
    description: Mapped[str] = mapped_column(String(1000))
    cause_process_code: Mapped[str | None] = mapped_column(String(50))
    status: Mapped[str] = mapped_column(String(8), server_default="open")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))


class KpiTarget(Base):
    """KPI 기준값·목표값 설정 이력 (KPI-03). 줄을 더하기만 한다(수정·삭제 없음).

    KPI 코드마다 가장 최근 줄이 지금 값이다. 줄이 없으면 회사 프로필의 기본값을 쓴다.
    값이 비어 있으면 "정하지 않음"이다(0으로 보지 않는다). 단위는 KPI 목록이 정한다(시간 / %).
    """

    __tablename__ = "kpi_targets"
    __table_args__ = (
        CheckConstraint(
            "baseline_value IS NULL OR baseline_value >= 0", name="baseline_non_negative"
        ),
        CheckConstraint("target_value IS NULL OR target_value >= 0", name="target_non_negative"),
        Index("ix_kpi_targets_kpi_code", "kpi_code"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    kpi_code: Mapped[str] = mapped_column(String(80))
    baseline_value: Mapped[Decimal | None] = mapped_column(Numeric)
    target_value: Mapped[Decimal | None] = mapped_column(Numeric)
    note: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))


class QualityStandard(Base):
    """품질·검사 기준 1줄 (MST-01). 검사 종류 × 제품 모델 × 검사 항목마다 하나.

    검사 종류 코드는 회사 프로필의 것이다. model_code가 빈 문자열이면 모든 제품에 공통인 기준이다.
    하한·상한은 숫자로 판정하는 항목에만 넣는다(둘 다 비면 기준 문구로만 판정한다).
    """

    __tablename__ = "quality_standards"
    __table_args__ = (
        UniqueConstraint("inspection_type", "model_code", "item_name"),
        CheckConstraint(DATA_SOURCE_CHECK, name="data_source"),
        CheckConstraint(
            "lower_limit IS NULL OR upper_limit IS NULL OR lower_limit <= upper_limit",
            name="limit_order",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    inspection_type: Mapped[str] = mapped_column(String(32))
    model_code: Mapped[str] = mapped_column(String(50), server_default="")
    item_name: Mapped[str] = mapped_column(String(100))
    criterion: Mapped[str] = mapped_column(String(500))
    method: Mapped[str | None] = mapped_column(String(200))
    lower_limit: Mapped[Decimal | None] = mapped_column(Numeric)
    upper_limit: Mapped[Decimal | None] = mapped_column(Numeric)
    unit: Mapped[str | None] = mapped_column(String(20))
    data_source: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))
    updated_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))


class WorkStandard(Base):
    """작업 표준 1단계 (MST-02). 공정 × 제품 모델 × 순서마다 하나.

    공정 코드는 회사 프로필의 표준 공정이다. model_code가 빈 문자열이면 모든 제품에 공통인 절차다.
    숫자로 관리하는 작업 조건(온도·압력 등)은 여기에 두지 않는다(작업조건관리 PRC-03의 몫).
    """

    __tablename__ = "work_standards"
    __table_args__ = (
        UniqueConstraint("process_code", "model_code", "step_no"),
        CheckConstraint(DATA_SOURCE_CHECK, name="data_source"),
        CheckConstraint("step_no > 0", name="step_positive"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    process_code: Mapped[str] = mapped_column(String(32))
    model_code: Mapped[str] = mapped_column(String(50), server_default="")
    step_no: Mapped[int] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(String(100))
    procedure: Mapped[str] = mapped_column(String(1000))
    caution: Mapped[str | None] = mapped_column(String(500))
    data_source: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))
    updated_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))


class SystemSetting(Base):
    """화면에서 바꾼 업무 설정값 (ADM-04). 줄이 없으면 환경변수의 기본값을 쓴다.

    바꿀 수 있는 키와 범위는 app/business_settings.py의 목록이 정한다. 비밀값은 여기에 두지 않는다.
    """

    __tablename__ = "system_settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(String(200))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))


class TrainingExport(Base):
    """학습 데이터 내보내기 기록 (HUB-05). 종류마다 버전 번호가 1씩 늘어난다.

    파일은 보관하지 않는다(행 수와 파일 해시만 남긴다).
    """

    __tablename__ = "training_exports"
    __table_args__ = (
        UniqueConstraint("dataset", "version_no"),
        CheckConstraint(DATA_SOURCE_CHECK, name="data_source"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    dataset: Mapped[str] = mapped_column(String(32))
    version_no: Mapped[int] = mapped_column(Integer)
    row_count: Mapped[int] = mapped_column(Integer)
    # 내보낸 파일의 SHA-256(같은 파일인지 확인용)
    content_sha256: Mapped[str] = mapped_column(String(64))
    data_source: Mapped[str] = mapped_column(String(16))
    exported_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    exported_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))


# ---------------------------------------------------------------- 문서 검색 (INB-05, SHP-05)


class RagDocument(Base):
    """Agent가 찾아보는 문서(기준서·표준서 등)의 한 개정. 문서와 벡터는 이 회사 DB 안에만 있다.

    같은 문서번호의 가장 최근 개정(is_current)만 검색된다. 지우지 않는다.
    """

    __tablename__ = "rag_documents"
    __table_args__ = (
        UniqueConstraint("doc_no", "revision"),
        CheckConstraint(DATA_SOURCE_CHECK, name="data_source"),
        Index("ix_rag_documents_doc_no", "doc_no"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    doc_no: Mapped[str] = mapped_column(String(50))
    # 문서 종류 코드(회사 프로필의 document_types)
    doc_type: Mapped[str] = mapped_column(String(32))
    title: Mapped[str] = mapped_column(String(200))
    revision: Mapped[str] = mapped_column(String(20))
    is_current: Mapped[bool] = mapped_column(Boolean, server_default="true")
    file_name: Mapped[str] = mapped_column(String(255))
    content_sha256: Mapped[str] = mapped_column(String(64))
    char_count: Mapped[int] = mapped_column(Integer)
    data_source: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))


class RagChunk(Base):
    """문서 본문을 나눈 한 부분과 그 임베딩. embedding이 NULL이면 색인 대기(검색되지 않는다)."""

    __tablename__ = "rag_chunks"
    __table_args__ = (UniqueConstraint("document_id", "seq"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    document_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("rag_documents.id"))
    seq: Mapped[int] = mapped_column(Integer)
    # 이 부분이 속한 절 제목(제목 줄이 없으면 빈 문자열)
    section: Mapped[str] = mapped_column(String(300))
    content: Mapped[str] = mapped_column(Text)
    embedding: Mapped[str | None] = mapped_column(Vector(EMBEDDING_DIMENSIONS))
    embedding_model: Mapped[str | None] = mapped_column(String(64))


class RagEmbeddingRequest(Base):
    """임베딩 호출 기록(색인·검색). 토큰과 비용만 남긴다(본문·질문 글은 저장하지 않는다)."""

    __tablename__ = "rag_embedding_requests"
    __table_args__ = (
        CheckConstraint("purpose IN ('index', 'query')", name="purpose"),
        Index("ix_rag_embedding_requests_created_at", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    purpose: Mapped[str] = mapped_column(String(8))
    model: Mapped[str] = mapped_column(String(64))
    # ok / error
    status: Mapped[str] = mapped_column(String(8))
    # 오류 종류 코드만(메시지 원문은 저장하지 않는다)
    error_kind: Mapped[str | None] = mapped_column(String(64))
    input_count: Mapped[int] = mapped_column(Integer)
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    # 설정 단가 × 토큰 / 1,000,000 (USD). 반올림하지 않는다. 단가가 없으면 NULL.
    cost_usd: Mapped[Decimal | None] = mapped_column(Numeric)
    document_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("rag_documents.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class NotificationRule(Base):
    """알림 규칙 설정 (ADM-03). 줄이 없으면 규칙의 기본값(켜짐, 기본 역할)을 쓴다."""

    __tablename__ = "notification_rules"

    code: Mapped[str] = mapped_column(String(32), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean)
    # 받는 역할 코드 목록
    roles: Mapped[list[Any]] = mapped_column(JSONB)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))


class Notification(Base):
    """화면 안 알림 1건 (ADM-03). 같은 일(dedupe_key)은 한 번만 만든다. 금액은 넣지 않는다."""

    __tablename__ = "notifications"
    __table_args__ = (Index("ix_notifications_created_at", "created_at"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    rule_code: Mapped[str] = mapped_column(String(32))
    dedupe_key: Mapped[str] = mapped_column(String(200), unique=True)
    title: Mapped[str] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(String(500))
    # 관련 화면 경로(예: /dsh-04)와 그 화면에서 찾을 번호
    link_path: Mapped[str | None] = mapped_column(String(100))
    target_ref: Mapped[str | None] = mapped_column(String(100))
    # 만들 때의 받는 역할(나중에 규칙의 역할을 바꿔도 이미 만든 알림은 그대로다)
    roles: Mapped[list[Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class NotificationRead(Base):
    """사용자별 읽음 표시 (ADM-03)."""

    __tablename__ = "notification_reads"

    notification_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("notifications.id"), primary_key=True
    )
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"), primary_key=True)
    read_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class WorkCondition(Base):
    """공정별 표준 작업 조건 1줄 (PRC-03). 공정 × 제품 모델 × 조건 이름마다 하나.

    basis = 실제 값을 어디서 가져와 표준과 견주는가:
      process_hours  공정 실적의 소요 시간(시간)
      job_seconds    설비 수집의 작업 시간(초, equipment_code 필수)
      job_count      설비 수집의 작업당 생산 수량(개, equipment_code 필수)
      none           견줄 실제 값이 없다(출력·속도 같은 가공 조건 칸. 표준만 적어 둔다)
    """

    __tablename__ = "work_conditions"
    __table_args__ = (
        UniqueConstraint("process_code", "model_code", "item_name"),
        CheckConstraint(DATA_SOURCE_CHECK, name="data_source"),
        CheckConstraint(
            "basis IN ('process_hours', 'job_seconds', 'job_count', 'none')", name="basis"
        ),
        CheckConstraint("standard_value > 0", name="standard_positive"),
        CheckConstraint(
            "basis NOT IN ('job_seconds', 'job_count') OR equipment_code IS NOT NULL",
            name="equipment_required",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    process_code: Mapped[str] = mapped_column(String(32))
    model_code: Mapped[str] = mapped_column(String(50), server_default="")
    item_name: Mapped[str] = mapped_column(String(100))
    basis: Mapped[str] = mapped_column(String(20))
    equipment_code: Mapped[str | None] = mapped_column(String(64))
    standard_value: Mapped[Decimal] = mapped_column(Numeric)
    unit: Mapped[str | None] = mapped_column(String(20))
    note: Mapped[str | None] = mapped_column(String(200))
    data_source: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))
    updated_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))


# ---------------------------------------------------------------- 현장 단위 견적의 기준정보
# 현장 한 곳의 도면에서 부재를 세어 중량 × kg당 단가로 견적하는 회사가 쓴다(회사 프로필의
# weight_quote_module). 쓰지 않는 회사의 DB에는 빈 표로만 있다. 금액·단가 열은
# permissions.can_view_prices 역할에만 보인다.


class WorkOrderLine(Base):
    """작업지시의 부재 줄: 이름(기호), 길이, 수량, 다발 번호, 만들었는지.

    작업지시 한 건(production_orders)은 현장의 구역 × 규격이고, 그 안의 줄이 여기에 있다.
    확정한 부재 목록의 줄에서 만들어진다.
    """

    __tablename__ = "work_order_lines"
    __table_args__ = (
        UniqueConstraint("production_order_id", "line_no"),
        CheckConstraint("length_mm > 0 AND quantity > 0", name="positive"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    production_order_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("production_orders.id"))
    line_no: Mapped[int] = mapped_column(Integer)
    name: Mapped[str] = mapped_column(String(100))
    length_mm: Mapped[Decimal] = mapped_column(Numeric)
    quantity: Mapped[Decimal] = mapped_column(Numeric)
    bundle_no: Mapped[str | None] = mapped_column(String(50))
    is_produced: Mapped[bool] = mapped_column(Boolean, server_default="false")


class ShipmentLine(Base):
    """출하(송장)의 줄: 이름, 규격, 길이, 수량, 다발 번호."""

    __tablename__ = "shipment_lines"
    __table_args__ = (
        UniqueConstraint("shipment_id", "line_no"),
        CheckConstraint("length_mm > 0 AND quantity > 0", name="positive"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    shipment_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("shipments.id"))
    line_no: Mapped[int] = mapped_column(Integer)
    name: Mapped[str] = mapped_column(String(100))
    spec_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("member_specs.id"))
    length_mm: Mapped[Decimal] = mapped_column(Numeric)
    quantity: Mapped[Decimal] = mapped_column(Numeric)
    bundle_no: Mapped[str | None] = mapped_column(String(50))
    # 출하할 때 다발번호를 찍어 확인한 때와 사람
    checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    checked_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))


class WorkOrderRevision(Base):
    """바뀌기 전의 작업지시서 한 판. 고치거나 지우지 않는다.

    status: changed = 다음 판으로 바뀜, dropped = 새 판에서 없어짐(아직 만들지 않은 것만.
    이때 production_orders의 줄은 없어지고 번호와 내용은 여기에만 남는다).
    lines: [{name, length_mm, quantity}] — 숫자는 글자로 둔다.
    """

    __tablename__ = "work_order_revisions"
    __table_args__ = (
        CheckConstraint("status IN ('changed', 'dropped')", name="status"),
        CheckConstraint(
            "(status = 'dropped') = (production_order_id IS NULL)", name="dropped_has_no_order"
        ),
        Index("ix_work_order_revisions_site_id", "site_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    site_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("sites.id"))
    production_order_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("production_orders.id")
    )
    status: Mapped[str] = mapped_column(String(16))
    order_no: Mapped[str] = mapped_column(String(50))
    work_order_seq: Mapped[int] = mapped_column(Integer)
    work_order_no: Mapped[str | None] = mapped_column(String(50))
    revision: Mapped[int] = mapped_column(Integer)
    quote_no: Mapped[str | None] = mapped_column(String(50))
    product_name: Mapped[str] = mapped_column(String(200))
    planned_quantity: Mapped[Decimal | None] = mapped_column(Numeric)
    lines: Mapped[list[dict[str, str]]] = mapped_column(JSONB)
    replaced_by: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"))
    replaced_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class Site(Base):
    """현장: 거래처의 현장 한 곳. 견적·도면·발주·작업지시·출하가 현장 번호로 이어진다.

    site_no는 우리가 만든다(받은 서류에 현장·수주 번호가 없다).
    """

    __tablename__ = "sites"
    __table_args__ = (CheckConstraint(DATA_SOURCE_CHECK, name="data_source"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    site_no: Mapped[str] = mapped_column(String(50), unique=True)
    customer_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("customers.id"))
    name: Mapped[str] = mapped_column(String(200))
    first_seen_on: Mapped[date] = mapped_column(Date)
    # 도면에 길이나 수량이 적혀 있지 않다고 사람이 표시한 현장(인식 방식 비교에서 따로 묶는다)
    drawing_lacks_values: Mapped[bool] = mapped_column(
        Boolean, server_default="false", default=False
    )
    data_source: Mapped[str] = mapped_column(String(16))
    created_by: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class SiteDrawing(Base):
    """현장에 붙은 도면 파일. kind: original = 고객 원본, work_copy = 회사가 다시 그린 작업본."""

    __tablename__ = "site_drawings"
    __table_args__ = (
        UniqueConstraint("site_id", "cad_file_id"),
        CheckConstraint("kind IN ('original', 'work_copy')", name="kind"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    site_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("sites.id"))
    cad_file_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("cad_files.id"))
    kind: Mapped[str] = mapped_column(String(16))
    # 파일 이름에 적힌 날짜(같은 현장의 도면이 여럿일 때 늦은 것을 쓴다). 없으면 NULL
    file_date: Mapped[date | None] = mapped_column(Date)
    created_by: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class MemberSpec(Base):
    """부재 규격(단면): 종류·높이·폭·두께와 단중(kg/m). 단중이 비면 견적에서 빠진 입력값이다."""

    __tablename__ = "member_specs"
    __table_args__ = (
        CheckConstraint(DATA_SOURCE_CHECK, name="data_source"),
        CheckConstraint("shape IN ('square_tube', 'c_channel')", name="shape"),
        CheckConstraint("height > 0 AND width > 0 AND thickness > 0", name="size_positive"),
        CheckConstraint(
            "unit_weight_kg_per_m IS NULL OR unit_weight_kg_per_m > 0", name="unit_weight_positive"
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    spec_code: Mapped[str] = mapped_column(String(50), unique=True)
    shape: Mapped[str] = mapped_column(String(16))
    height: Mapped[Decimal] = mapped_column(Numeric)
    width: Mapped[Decimal] = mapped_column(Numeric)
    thickness: Mapped[Decimal] = mapped_column(Numeric)
    unit_weight_kg_per_m: Mapped[Decimal | None] = mapped_column(Numeric)
    is_active: Mapped[bool] = mapped_column(Boolean, server_default="true")
    data_source: Mapped[str] = mapped_column(String(16))
    created_by: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"))
    updated_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class SpecMapping(Base):
    """도면 규격 → 견적 규격 대응표(거래처별).

    도면에 적힌 규격과 견적에 쓰는 규격이 다른 회사가 있다(두께를 바꿔 견적한다).
    그 거래처의 줄만 쓴다(거래처마다 규칙이 다르다). customer_id가 NULL인 옛 줄은 쓰지 않고
    새로 만들 수도 없다. is_assumed = 샘플에서 뽑은 가정 값.
    """

    __tablename__ = "spec_mappings"
    __table_args__ = (
        UniqueConstraint("customer_id", "drawing_spec_id", postgresql_nulls_not_distinct=True),
        CheckConstraint(DATA_SOURCE_CHECK, name="data_source"),
        CheckConstraint("drawing_spec_id <> quote_spec_id", name="different_specs"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    customer_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("customers.id"))
    drawing_spec_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("member_specs.id"))
    quote_spec_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("member_specs.id"))
    is_assumed: Mapped[bool] = mapped_column(Boolean, server_default="true")
    note: Mapped[str | None] = mapped_column(String(200))
    data_source: Mapped[str] = mapped_column(String(16))
    created_by: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"))
    updated_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class WeightRate(Base):
    """kg당 단가: 규격 × (거래처) × 적용 기간. customer_id가 NULL이면 일반 단가다.

    견적일자에 맞는 거래처 단가를 먼저 찾고, 없으면 일반 단가를 쓰며 "협의 단가 없음"으로 표시한다.
    """

    __tablename__ = "weight_rates"
    __table_args__ = (
        UniqueConstraint(
            "spec_id", "customer_id", "valid_from", postgresql_nulls_not_distinct=True
        ),
        CheckConstraint(DATA_SOURCE_CHECK, name="data_source"),
        CheckConstraint(
            "material_cost_per_kg >= 0 AND processing_cost_per_kg >= 0", name="cost_non_negative"
        ),
        CheckConstraint("valid_to IS NULL OR valid_to >= valid_from", name="valid_range"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    spec_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("member_specs.id"))
    customer_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("customers.id"))
    valid_from: Mapped[date] = mapped_column(Date)
    valid_to: Mapped[date | None] = mapped_column(Date)
    material_cost_per_kg: Mapped[Decimal] = mapped_column(Numeric)
    processing_cost_per_kg: Mapped[Decimal] = mapped_column(Numeric)
    # 거래처와 정한 판매 단가를 맞추는 조정(음수일 수 있다)
    adjustment_per_kg: Mapped[Decimal] = mapped_column(Numeric, server_default="0")
    data_source: Mapped[str] = mapped_column(String(16))
    created_by: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"))
    updated_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class MemberList(Base):
    """부재 목록: 현장의 도면에서 뽑은(또는 사람이 넣은) 부재 줄의 한 판.

    status: draft = 고치는 중, confirmed = 확정(견적에 쓴다. 확정 뒤에는 새 판을 만든다).
    source: manual = 사람이 넣음, rule = 추출 규칙(rule_version), ai = AI 읽기.
    """

    __tablename__ = "member_lists"
    __table_args__ = (
        CheckConstraint(DATA_SOURCE_CHECK, name="data_source"),
        CheckConstraint("status IN ('draft', 'confirmed')", name="status"),
        CheckConstraint("source IN ('manual', 'rule', 'ai')", name="source"),
        Index("ix_member_lists_site_id", "site_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    site_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("sites.id"))
    source: Mapped[str] = mapped_column(String(16))
    rule_version: Mapped[str | None] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(16), server_default="draft")
    confirmed_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # 초안을 만들 때의 알림(쓴 도면, 뺀 줄 수 등)
    notes: Mapped[list[Any]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    # 사람이 줄을 마지막으로 고친 때. NULL이면 만든 그대로다(규칙 초안은 다시 만들 때 덮어쓴다)
    edited_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    data_source: Mapped[str] = mapped_column(String(16))
    created_by: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class MemberListLine(Base):
    """부재 줄: 구역, 이름(기호), 도면 규격, 길이(mm), 수량. 견적·작업지시의 줄이 여기서 나온다."""

    __tablename__ = "member_list_lines"
    __table_args__ = (
        UniqueConstraint("list_id", "line_no"),
        CheckConstraint("length_mm > 0 AND quantity > 0", name="positive"),
        CheckConstraint(
            "origin IN ('table', 'text', 'dimension', 'manual', 'paste')", name="origin"
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    list_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("member_lists.id"))
    line_no: Mapped[int] = mapped_column(Integer)
    zone: Mapped[str | None] = mapped_column(String(50))
    name: Mapped[str] = mapped_column(String(100))
    spec_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("member_specs.id"))
    length_mm: Mapped[Decimal] = mapped_column(Numeric)
    quantity: Mapped[Decimal] = mapped_column(Numeric)
    # 타공 여부. 도면에서 알 수 없으면 NULL
    is_punched: Mapped[bool | None] = mapped_column(Boolean)
    # 근거(도면 파일·규칙·위치). 사람이 넣은 줄은 NULL
    basis: Mapped[str | None] = mapped_column(String(200))
    # 출처: table = 도면의 표, text = 글자, dimension = 치수(이 셋이 자동), manual = 사람이 넣음,
    # paste = 사람이 표에서 복사해 붙여 넣음
    origin: Mapped[str] = mapped_column(String(16), server_default="manual")
    # 초안에서 나온 줄을 사람이 고쳤는가(사람이 넣은 줄은 false)
    is_edited: Mapped[bool] = mapped_column(Boolean, server_default="false")
    cad_file_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("cad_files.id"))
    # 견적에 쓰는 규격. 비면 거래처 대응표의 값(없으면 도면 규격). 사람이 고르면 그 값이 남고,
    # 목록을 확정할 때 빈 줄은 그때의 기본값으로 채운다
    quote_spec_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("member_specs.id"))


class SiteQuote(Base):
    """현장 견적의 한 판. 저장할 때의 계산 결과(줄·합계)를 남긴다(단가표가 바뀌어도 그대로다).

    total이 NULL이면 빠진 입력값이 있는 견적이다(is_complete = false).
    같은 현장에서 is_final은 하나뿐이다(애플리케이션이 지킨다).
    """

    __tablename__ = "site_quotes"
    __table_args__ = (
        UniqueConstraint("site_id", "revision"),
        CheckConstraint(DATA_SOURCE_CHECK, name="data_source"),
        CheckConstraint("revision > 0", name="revision_positive"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    site_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("sites.id"))
    revision: Mapped[int] = mapped_column(Integer)
    quote_date: Mapped[date] = mapped_column(Date)
    member_list_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("member_lists.id"))
    total_weight_kg: Mapped[Decimal | None] = mapped_column(Numeric)
    total: Mapped[Decimal | None] = mapped_column(Numeric)
    is_complete: Mapped[bool] = mapped_column(Boolean)
    is_final: Mapped[bool] = mapped_column(Boolean, server_default="false")
    # 빠진 입력값과 안내(금액은 들어가지 않는다)
    missing_inputs: Mapped[list[str]] = mapped_column(JSONB, server_default="[]")
    notes: Mapped[list[str]] = mapped_column(JSONB, server_default="[]")
    data_source: Mapped[str] = mapped_column(String(16))
    created_by: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class SiteQuoteLine(Base):
    """현장 견적의 줄. kind: member 중량 줄, unit 개수 줄, transport 운반비, deduction 차감."""

    __tablename__ = "site_quote_lines"
    __table_args__ = (
        UniqueConstraint("quote_id", "line_no"),
        CheckConstraint("kind IN ('member', 'unit', 'transport', 'deduction')", name="kind"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    quote_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("site_quotes.id"))
    line_no: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(16))
    name: Mapped[str] = mapped_column(String(100))
    drawing_spec_code: Mapped[str | None] = mapped_column(String(50))
    quote_spec_code: Mapped[str | None] = mapped_column(String(50))
    rate_source: Mapped[str | None] = mapped_column(String(16))
    length_mm: Mapped[Decimal | None] = mapped_column(Numeric)
    quantity: Mapped[Decimal | None] = mapped_column(Numeric)
    weight_kg: Mapped[Decimal | None] = mapped_column(Numeric)
    unit_price: Mapped[Decimal | None] = mapped_column(Numeric)
    amount: Mapped[Decimal | None] = mapped_column(Numeric)


class UnitPrice(Base):
    """개수 단가: 볼트 세트·플레이트 같은 부속의 개(세트)당 단가. 적용 시작일별로 둔다."""

    __tablename__ = "unit_prices"
    __table_args__ = (
        UniqueConstraint("item_code", "valid_from"),
        CheckConstraint(DATA_SOURCE_CHECK, name="data_source"),
        CheckConstraint(
            "material_cost_each >= 0 AND processing_cost_each >= 0", name="cost_non_negative"
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    item_code: Mapped[str] = mapped_column(String(50))
    item_name: Mapped[str] = mapped_column(String(100))
    valid_from: Mapped[date] = mapped_column(Date)
    material_cost_each: Mapped[Decimal] = mapped_column(Numeric)
    processing_cost_each: Mapped[Decimal] = mapped_column(Numeric)
    adjustment_each: Mapped[Decimal] = mapped_column(Numeric, server_default="0")
    is_active: Mapped[bool] = mapped_column(Boolean, server_default="true")
    data_source: Mapped[str] = mapped_column(String(16))
    created_by: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"))
    updated_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class GradeRate(Base):
    """kg당 판매 단가: (등급 또는 거래처) × 단면 종류 × 타공 여부 × 적용 시작일.

    grade가 있으면 그 등급의 단가, customer_id가 있으면 그 거래처만의 단가다(둘 중 하나).
    견적일에 맞는 가장 늦은 시작일의 값을 쓴다. 확정한 견적의 금액은 바뀌지 않는다.
    """

    __tablename__ = "grade_rates"
    __table_args__ = (
        UniqueConstraint(
            "grade",
            "customer_id",
            "shape",
            "is_punched",
            "valid_from",
            name="uq_grade_rates_owner_kind_from",
            postgresql_nulls_not_distinct=True,
        ),
        CheckConstraint(DATA_SOURCE_CHECK, name="data_source"),
        CheckConstraint("(grade IS NULL) <> (customer_id IS NULL)", name="one_owner"),
        CheckConstraint("shape IN ('square_tube', 'c_channel')", name="shape"),
        CheckConstraint("price_per_kg > 0", name="price_positive"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    grade: Mapped[str | None] = mapped_column(String(20))
    customer_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("customers.id"))
    shape: Mapped[str] = mapped_column(String(16))
    is_punched: Mapped[bool] = mapped_column(Boolean)
    valid_from: Mapped[date] = mapped_column(Date)
    price_per_kg: Mapped[Decimal] = mapped_column(Numeric)
    data_source: Mapped[str] = mapped_column(String(16))
    created_by: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"))
    updated_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class CustomerPriceTerm(Base):
    """거래처의 단가를 정하는 방식(적용 시작일별).

    method: grade = 등급 단가, own = 그 거래처만의 단가(grade_rates의 customer_id 줄),
    negotiate = 견적할 때마다 협의(추천하지 않고 사람이 넣는다).
    줄이 없는 거래처는 전처럼 kg 단가표를 쓴다.
    """

    __tablename__ = "customer_price_terms"
    __table_args__ = (
        UniqueConstraint("customer_id", "valid_from"),
        CheckConstraint(DATA_SOURCE_CHECK, name="data_source"),
        CheckConstraint("method IN ('grade', 'own', 'negotiate')", name="method"),
        CheckConstraint("(method = 'grade') = (grade IS NOT NULL)", name="grade"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    customer_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("customers.id"))
    valid_from: Mapped[date] = mapped_column(Date)
    method: Mapped[str] = mapped_column(String(16))
    grade: Mapped[str | None] = mapped_column(String(20))
    data_source: Mapped[str] = mapped_column(String(16))
    created_by: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"))
    updated_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ThicknessRule(Base):
    """도면 두께 → 견적 두께. customer_id가 NULL이면 모든 거래처에 쓰는 기본 규칙이다.

    거래처의 줄이 기본 규칙보다 먼저다. 그대로 쓰는 거래처는 같은 두께로 적는다(예: 2.3 → 2.3).
    """

    __tablename__ = "thickness_rules"
    __table_args__ = (
        UniqueConstraint("customer_id", "drawing_thickness", postgresql_nulls_not_distinct=True),
        CheckConstraint(DATA_SOURCE_CHECK, name="data_source"),
        CheckConstraint("drawing_thickness > 0 AND quote_thickness > 0", name="positive"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    customer_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("customers.id"))
    drawing_thickness: Mapped[Decimal] = mapped_column(Numeric)
    quote_thickness: Mapped[Decimal] = mapped_column(Numeric)
    is_active: Mapped[bool] = mapped_column(Boolean, server_default="true")
    data_source: Mapped[str] = mapped_column(String(16))
    created_by: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"))
    updated_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class TransportRate(Base):
    """운반비 기준표: 차종 × 지역 × 적용 시작일 → 금액(한 번 가는 값)."""

    __tablename__ = "transport_rates"
    __table_args__ = (
        UniqueConstraint("vehicle", "region", "valid_from"),
        CheckConstraint(DATA_SOURCE_CHECK, name="data_source"),
        CheckConstraint("amount >= 0", name="amount_non_negative"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    vehicle: Mapped[str] = mapped_column(String(50))
    region: Mapped[str] = mapped_column(String(50))
    valid_from: Mapped[date] = mapped_column(Date)
    amount: Mapped[Decimal] = mapped_column(Numeric)
    is_active: Mapped[bool] = mapped_column(Boolean, server_default="true")
    data_source: Mapped[str] = mapped_column(String(16))
    created_by: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"))
    updated_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# ---------------------------------------------------------------- 견적 작성(QTE-03, 값의 상태)

# 값의 상태: sure = 확실, estimated = 추정(노란 알림), missing = 없음(빨간 알림, 0으로 계산)
ESTIMATE_STATES = ("sure", "estimated", "missing")
# 값이 온 곳: read = 자료에서 그대로 읽음, weak_read = 근거가 약하게 읽음, recommended = 지난 자료로
# 추천, default = 회사 기본값, human = 사람이 넣거나 확인함, none = 근거 없음
ESTIMATE_ORIGINS = ("read", "weak_read", "recommended", "default", "human", "none")
ESTIMATE_VALUE_KINDS = ("number", "money", "text", "choice")


class Estimate(Base):
    """작성 중이거나 확정한 견적 한 판(QTE-03). 열람·작성은 permissions.can_view_prices 역할만.

    값이 없어도 합계를 낸다(없는 값은 0). total_amount와 건수는 값을 고칠 때마다 다시 계산해 둔다.
    같은 견적번호의 판은 revision으로 쌓는다. 같은 견적번호에서 is_final은 하나다.
    """

    __tablename__ = "estimates"
    __table_args__ = (
        UniqueConstraint("estimate_no", "revision"),
        CheckConstraint(DATA_SOURCE_CHECK, name="data_source"),
        CheckConstraint("status IN ('draft', 'confirmed')", name="status"),
        CheckConstraint("revision > 0", name="revision_positive"),
        Index("ix_estimates_source_type_source_id", "source_type", "source_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    estimate_no: Mapped[str] = mapped_column(String(40))
    revision: Mapped[int] = mapped_column(Integer, server_default="1")
    # 출처: 회사 견적 도구가 정한 종류(도면 파일, 현장 등)와 그 id, 화면에 보이는 이름
    source_type: Mapped[str] = mapped_column(String(20))
    source_id: Mapped[int | None] = mapped_column(BigInteger)
    source_label: Mapped[str | None] = mapped_column(String(300))
    title: Mapped[str] = mapped_column(String(200))
    customer_name: Mapped[str | None] = mapped_column(String(200))
    quote_date: Mapped[date] = mapped_column(Date)
    # 견적서 머리 칸(회사 견적서 첫 쪽의 말 그대로 적는 글자)
    validity: Mapped[str | None] = mapped_column(String(100))
    delivery: Mapped[str | None] = mapped_column(String(100))
    delivery_place: Mapped[str | None] = mapped_column(String(100))
    status: Mapped[str] = mapped_column(String(16), server_default="draft")
    is_final: Mapped[bool] = mapped_column(Boolean, server_default="false")
    total_amount: Mapped[Decimal] = mapped_column(Numeric, server_default="0")
    estimated_count: Mapped[int] = mapped_column(Integer, server_default="0")
    missing_count: Mapped[int] = mapped_column(Integer, server_default="0")
    # 만들 때의 안내(쓴 자료, 읽지 못한 것 등). 금액은 들어가지 않는다
    notes: Mapped[list[str]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    data_source: Mapped[str] = mapped_column(String(16))
    created_by: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"))
    updated_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))
    confirmed_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # 확정할 때의 계산 결과(줄 금액·계산 칸·합계 표·합계). 확정한 견적은 다시 계산하지 않고
    # 이 값을 그대로 보여 준다(계산 규칙이 나중에 바뀌어도 확정한 금액은 바뀌지 않는다).
    # 이 칸이 생기기 전에 확정한 견적은 비어 있다(그때는 전처럼 계산해서 보여 준다).
    confirmed_amounts: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class EstimateValue(Base):
    """견적에 들어가는 값 하나(줄 × 칸)와 그 상태.

    줄(line_key)과 칸(field)의 뜻은 회사 견적 도구가 정한다.
    줄 금액은 저장하지 않고 값에서 계산한다.
    accepted = 추정값을 "추천값 그대로 씀"으로 확인했는가(확정 조건).
    rec_key·rec_feature = 이 값이 다음 추천의 자료가 될 때의 묶음 이름과 크기 값
    (확정한 견적의 값만 추천에 쓴다).
    """

    __tablename__ = "estimate_values"
    __table_args__ = (
        UniqueConstraint("estimate_id", "line_key", "field"),
        CheckConstraint("state IN ('sure', 'estimated', 'missing')", name="state"),
        CheckConstraint(
            "origin IN ('read', 'weak_read', 'recommended', 'default', 'human', 'zero_ok', "
            "'standard', 'none')",
            name="origin",
        ),
        CheckConstraint("kind IN ('number', 'money', 'text', 'choice')", name="kind"),
        Index("ix_estimate_values_rec_key", "rec_key"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    estimate_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("estimates.id"))
    section: Mapped[str] = mapped_column(String(30))
    line_key: Mapped[str] = mapped_column(String(80))
    line_sort: Mapped[int] = mapped_column(Integer)
    field: Mapped[str] = mapped_column(String(40))
    kind: Mapped[str] = mapped_column(String(10))
    value: Mapped[Decimal | None] = mapped_column(Numeric)
    text_value: Mapped[str | None] = mapped_column(String(300))
    state: Mapped[str] = mapped_column(String(16))
    origin: Mapped[str] = mapped_column(String(16))
    # 왜 확실하지 않은가(사람이 읽는 한 줄)
    reason: Mapped[str | None] = mapped_column(String(300))
    # 추천 근거: 방법, 지난 견적 건수, 값의 범위, 견적번호 목록
    basis: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    accepted: Mapped[bool] = mapped_column(Boolean, server_default="false")
    rec_key: Mapped[str | None] = mapped_column(String(200))
    rec_feature: Mapped[Decimal | None] = mapped_column(Numeric)
    updated_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class EstimateValueEdit(Base):
    """값을 고친 기록: 누가 언제 무엇을 얼마에서 얼마로. 지우지 않는다.

    action: edit = 값을 넣거나 고침, zero_ok = "0이 맞음" 확인, accept = 추천값 그대로 씀,
    add_line·remove_line = 줄을 더하거나 뺌.
    """

    __tablename__ = "estimate_value_edits"
    __table_args__ = (
        CheckConstraint(
            "action IN ('edit', 'zero_ok', 'accept', 'add_line', 'remove_line')", name="action"
        ),
        Index("ix_estimate_value_edits_estimate_id", "estimate_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    estimate_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("estimates.id"))
    line_key: Mapped[str] = mapped_column(String(80))
    field: Mapped[str] = mapped_column(String(40))
    action: Mapped[str] = mapped_column(String(16))
    old_value: Mapped[Decimal | None] = mapped_column(Numeric)
    new_value: Mapped[Decimal | None] = mapped_column(Numeric)
    old_text: Mapped[str | None] = mapped_column(String(300))
    new_text: Mapped[str | None] = mapped_column(String(300))
    old_state: Mapped[str | None] = mapped_column(String(16))
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
