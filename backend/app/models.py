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
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import INET, JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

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
DATA_SOURCE_CHECK = "data_source IN ('synthetic', 'reference', 'onetouch')"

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
    data_source: Mapped[str] = mapped_column(String(16))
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
