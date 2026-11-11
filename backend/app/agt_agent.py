"""AI Agent 통합 AI질의(AGT-01)와 사용자 질문이력(AGT-05) API.

권한: 모두 AGT 읽기(viewer 포함, 승인 2026-11-10). 도구는 질문한 사용자의 현재 권한으로 실행한다.
이력: 일반 사용자는 본인 질문만, admin은 전체(타인 질문 열람 시 감사 로그).
Agent가 비활성(AGENT_ENABLED=false, 키·모델 없음, 허용되지 않은 데이터 환경)이면 질문 API는 503.
이력 조회와 다른 메뉴(HUB·MST 등)는 Agent 상태와 관계없이 동작한다.
"""

from collections.abc import Callable
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session

from app.agent_model import ModelClient, OpenAIModelClient
from app.agent_runner import QuestionRejected, QuestionRunner, availability, start_question
from app.agent_runner import stop_message as stop_message_for
from app.audit import AuditContext, record_audit
from app.auth_deps import CurrentUser
from app.config import Settings, get_settings
from app.db import get_db, get_engine
from app.models import AgentModelRequest, AgentQuestion, AgentToolCall, User
from app.permissions import ADMIN_ROLE, require_permission

router = APIRouter(prefix="/agt", tags=["agt"])

Reader = Annotated[CurrentUser, Depends(require_permission("AGT", "read"))]
Db = Annotated[Session, Depends(get_db)]

MAX_PAGE_SIZE = 100
DISABLED_DETAIL = "AI Agent가 비활성 상태입니다. 관리자에게 문의해 주세요."
QUESTION_NOT_FOUND_DETAIL = "질문을 찾을 수 없습니다."
EMPTY_QUESTION_DETAIL = "질문을 입력해 주세요."

ModelClientFactory = Callable[[Settings], ModelClient]


def _openai_client(settings: Settings) -> ModelClient:
    return OpenAIModelClient(settings.openai_api_key.get_secret_value())


def get_model_client_factory() -> ModelClientFactory:
    """FastAPI dependency. 테스트에서는 가짜 모델 클라이언트 팩토리로 교체한다."""
    return _openai_client


class AgentStatusOut(BaseModel):
    enabled: bool
    # disabled / no_key / no_model / environment (키 값·길이는 내보내지 않는다)
    reason: str | None
    model: str | None
    data_environment: str


class QuestionIn(BaseModel):
    question: str


class ToolCallOut(BaseModel):
    seq: int
    tool_name: str
    status: str
    arguments: dict[str, Any] | None
    error_fields: list[str]
    result_count: int | None
    total_count: int | None
    truncated: bool
    evidence: dict[str, Any] | None


class UsageOut(BaseModel):
    model_requests: int
    input_tokens: int
    cached_input_tokens: int
    output_tokens: int
    reasoning_tokens: int
    # 설정 단가 기준 서버 계산 비용(USD, Decimal 문자열). 단가가 없으면 null
    cost_usd: Decimal | None


class QuestionSummaryOut(BaseModel):
    id: int
    user_id: int
    user_login_id: str
    user_display_name: str
    asked_at: datetime
    finished_at: datetime | None
    question: str
    answer: str | None
    status: str
    abort_reason: str | None
    # 실패·중단 시 사용자 안내 문구(고정)
    message: str | None
    needs_evidence_check: bool
    unverified_numbers: list[str]
    model: str
    data_source: str
    duration_ms: int | None


class QuestionOut(QuestionSummaryOut):
    tool_calls: list[ToolCallOut]
    usage: UsageOut


class QuestionPage(BaseModel):
    items: list[QuestionSummaryOut]
    total: int
    page: int
    page_size: int


def _summary(question: AgentQuestion, user: User) -> QuestionSummaryOut:
    return QuestionSummaryOut(
        id=question.id,
        user_id=question.user_id,
        user_login_id=user.login_id,
        user_display_name=user.display_name,
        asked_at=question.asked_at,
        finished_at=question.finished_at,
        question=question.question,
        answer=question.answer,
        status=question.status,
        abort_reason=question.abort_reason,
        message=stop_message_for(question.abort_reason),
        needs_evidence_check=question.needs_evidence_check,
        unverified_numbers=list(question.unverified_numbers),
        model=question.model,
        data_source=question.data_source,
        duration_ms=question.duration_ms,
    )


def _detail(db: Session, question: AgentQuestion, user: User) -> QuestionOut:
    calls = db.scalars(
        select(AgentToolCall)
        .where(AgentToolCall.question_id == question.id)
        .order_by(AgentToolCall.seq, AgentToolCall.id)
    ).all()
    usage = db.execute(
        select(
            func.count(),
            func.coalesce(func.sum(AgentModelRequest.input_tokens), 0),
            func.coalesce(func.sum(AgentModelRequest.cached_input_tokens), 0),
            func.coalesce(func.sum(AgentModelRequest.output_tokens), 0),
            func.coalesce(func.sum(AgentModelRequest.reasoning_tokens), 0),
            func.sum(AgentModelRequest.cost_usd),
        ).where(AgentModelRequest.question_id == question.id)
    ).one()
    return QuestionOut(
        **_summary(question, user).model_dump(),
        tool_calls=[
            ToolCallOut(
                seq=c.seq,
                tool_name=c.tool_name,
                status=c.status,
                arguments=c.arguments,
                error_fields=list(c.error_fields),
                result_count=c.result_count,
                total_count=c.total_count,
                truncated=c.truncated,
                evidence=c.evidence,
            )
            for c in calls
        ],
        usage=UsageOut(
            model_requests=usage[0],
            input_tokens=usage[1],
            cached_input_tokens=usage[2],
            output_tokens=usage[3],
            reasoning_tokens=usage[4],
            cost_usd=usage[5],
        ),
    )


def _load(db: Session, question_id: int) -> tuple[AgentQuestion, User] | None:
    row = db.execute(
        select(AgentQuestion, User)
        .join(User, User.id == AgentQuestion.user_id)
        .where(AgentQuestion.id == question_id)
    ).one_or_none()
    return None if row is None else (row[0], row[1])


@router.get("/status")
def agent_status(_: Reader, settings: Annotated[Settings, Depends(get_settings)]) -> AgentStatusOut:
    reason = availability(settings)
    return AgentStatusOut(
        enabled=reason is None,
        reason=reason,
        model=settings.openai_model.strip() or None,
        data_environment=settings.data_environment,
    )


@router.post("/questions", responses={503: {}, 429: {}, 409: {}})
def ask_question(
    body: QuestionIn,
    request: Request,
    current: Reader,
    db: Db,
    engine: Annotated[Engine, Depends(get_engine)],
    settings: Annotated[Settings, Depends(get_settings)],
    factory: Annotated[ModelClientFactory, Depends(get_model_client_factory)],
) -> Any:
    """질문 하나를 처리하고(동기, 최대 질문 시간 제한) 결과를 돌려준다(AGT-01)."""
    reason = availability(settings)
    if reason is not None:
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={"detail": DISABLED_DETAIL, "code": "agent_disabled", "reason": reason},
        )
    question_text = body.question.strip()
    if not question_text:
        raise HTTPException(status_code=422, detail=EMPTY_QUESTION_DETAIL)
    if len(question_text) > settings.agent_question_max_chars:
        raise HTTPException(
            status_code=422,
            detail=f"질문은 {settings.agent_question_max_chars}자 이하로 입력해 주세요.",
        )
    ctx = AuditContext.from_request(request)
    try:
        question = start_question(db, current.user.id, question_text, settings, ctx)
    except QuestionRejected as exc:
        return JSONResponse(
            status_code=exc.status_code, content={"detail": exc.detail, "code": exc.code}
        )
    QuestionRunner(db, engine, factory(settings), settings, ctx).run(question)
    db.expire_all()
    loaded = _load(db, question.id)
    assert loaded is not None
    return _detail(db, *loaded)


@router.get("/questions")
def list_questions(
    request: Request,
    current: Reader,
    db: Db,
    scope: Literal["mine", "all"] = "mine",
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = 20,
) -> QuestionPage:
    """질문 이력(AGT-05). scope=all(전체 사용자)은 admin만, 열람은 감사 로그에 남긴다."""
    conditions: list[Any] = []
    if scope == "all":
        if current.user.role != ADMIN_ROLE:
            raise HTTPException(status_code=403, detail="전체 질문 이력은 관리자만 볼 수 있습니다.")
        record_audit(
            db,
            AuditContext.from_request(request),
            action="agent.history_view_other",
            target_type="agent_question_list",
            actor_user_id=current.user.id,
            after={"scope": "all", "page": page},
        )
        db.commit()
    else:
        conditions.append(AgentQuestion.user_id == current.user.id)
    total = db.scalar(select(func.count()).select_from(AgentQuestion).where(*conditions)) or 0
    rows = db.execute(
        select(AgentQuestion, User)
        .join(User, User.id == AgentQuestion.user_id)
        .where(*conditions)
        .order_by(AgentQuestion.asked_at.desc(), AgentQuestion.id.desc())
        .limit(page_size)
        .offset((page - 1) * page_size)
    ).all()
    return QuestionPage(
        items=[_summary(q, u) for q, u in rows], total=total, page=page, page_size=page_size
    )


@router.get("/questions/{question_id}")
def get_question(question_id: int, request: Request, current: Reader, db: Db) -> QuestionOut:
    """질문 상세와 근거(호출한 도구, 적용 조건, 건수, 근거 ID). 남의 질문은 admin만(감사 로그)."""
    loaded = _load(db, question_id)
    if loaded is None:
        raise HTTPException(status_code=404, detail=QUESTION_NOT_FOUND_DETAIL)
    question, user = loaded
    if question.user_id != current.user.id:
        if current.user.role != ADMIN_ROLE:
            # 다른 사용자의 질문이 있는지도 알 수 없게 404로 답한다.
            raise HTTPException(status_code=404, detail=QUESTION_NOT_FOUND_DETAIL)
        record_audit(
            db,
            AuditContext.from_request(request),
            action="agent.history_view_other",
            target_type="agent_question",
            target_id=question.id,
            actor_user_id=current.user.id,
            after={"owner_user_id": question.user_id},
        )
        db.commit()
    return _detail(db, question, user)
