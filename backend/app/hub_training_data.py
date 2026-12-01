"""AI학습 데이터관리 API (HUB-05). 학습 데이터의 현황과 내보내기(버전 기록).

"사람이 확정한 값이 쌓여 학습 데이터가 된다"를 보여 주는 화면이다. 학습 데이터 종류 [가정]:
- drawing_values  사람이 확정한 도면 값. 칸 1개 = 도면 × Feature.
                  상태가 확정(confirmed)·수정(edited)인 칸이 학습 데이터이고,
                  제안(suggested)·없음(missing)은 아직 사람이 보지 않은 칸이다.
                  수정 이력(처음 값 → 고친 값)이 함께 나간다.
- quote_cost_pairs 견적과 실제 원가의 짝(견적 이력). 실제 원가가 있어야 짝이 된다.
                  금액이므로 내보내기는 금액 열람 권한 역할만.
- drawing_answers 도면 확인표 정답. 자료 요청 표의 도면 확인 시트로 받는다(app/request_import.py).
                  칸 1개 = 도면 파일 × 항목. "모름"으로 답한 칸은 정답이 없는 칸이다.
빠진 칸 비율 = 값이 없는 칸 ÷ 전체 칸(종류마다 정의가 다르다, 화면에 적는다). 칸이 0이면 값 없음.
내보내기: 엑셀 1개(데이터 시트 + 안내 시트)를 만들고 종류별 버전 번호·행 수·파일 해시를 기록한다.
파일은 서버에 보관하지 않는다. 내보낸 사실은 감사 로그에도 남는다.
권한: 조회·내보내기 HUB 읽기(견적·원가 짝의 내보내기는 금액 열람 권한도 필요).
"""

import hashlib
import io
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from openpyxl import Workbook
from openpyxl.styles import Font
from pydantic import BaseModel
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.audit import AuditContext, record_audit
from app.auth_deps import CurrentUser
from app.company import CompanyProfile, profile_for
from app.config import DataKind, Settings, get_settings
from app.db import get_db
from app.models import (
    CadDrawingAnswer,
    CadFeature,
    CadFeatureEdit,
    CadFile,
    QuoteHistory,
    TrainingExport,
    User,
)
from app.permissions import can_view_prices, require_permission
from app.quality_stats import percent
from app.trace import TIME_ZONE

router = APIRouter(prefix="/hub", tags=["hub"])

Reader = Annotated[CurrentUser, Depends(require_permission("HUB", "read"))]
Db = Annotated[Session, Depends(get_db)]
AppSettings = Annotated[Settings, Depends(get_settings)]

XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
MAX_ROWS = 50_000
HISTORY_LIMIT = 30
HUMAN_STATUSES = ("confirmed", "edited")
STATUS_LABELS = {
    "confirmed": "확정",
    "edited": "수정",
    "suggested": "제안(방법만 고름)",
    "missing": "값 없음(방법만 고름)",
    "not_applicable": "해당 없음(방법만 고름)",
}
AGREEMENT_LABELS = {
    "agree": "같음",
    "differ": "다름",
    "rule_only": "규칙만 찾음",
    "vision_only": "Vision만 찾음",
    "none": "둘 다 없음",
}
METHOD_LABELS = {
    "rule": "규칙",
    "vision": "Vision",
    "both": "둘 다 맞음",
    "neither": "둘 다 틀림",
}
QUOTE_INPUT_FIELDS = ("drawing_no", "main_material", "total_weight_kg", "main_dimensions")
UNKNOWN_DETAIL = "없는 학습 데이터 종류입니다."
NOT_AVAILABLE_DETAIL = "이 종류는 아직 받을 표가 없어 내보낼 수 없습니다."
EMPTY_DETAIL = "내보낼 학습 데이터가 없습니다."
PRICE_DETAIL = "금액이 든 학습 데이터는 금액 열람 권한이 있는 역할만 내보낼 수 있습니다."
TOO_MANY_DETAIL = "행이 너무 많아 한 번에 내보낼 수 없습니다."
VERSION_FAILED_DETAIL = "버전 번호를 부여하지 못했습니다. 다시 시도해 주세요."


@dataclass(frozen=True)
class Stats:
    # 학습 데이터로 쓸 수 있는 건(사람이 확정했거나 짝이 맞는 건)과 아직 아닌 건
    ready_count: int
    pending_count: int
    # 빠진 칸 ÷ 전체 칸
    missing_cells: int
    cell_count: int
    # 사람이 고친 횟수(도면 값만)
    edit_count: int | None
    last_changed_at: datetime | None


@dataclass(frozen=True)
class Kind:
    key: str
    name: str
    description: str
    ready_label: str
    pending_label: str
    missing_definition: str
    has_price: bool
    stats: Callable[[Session], Stats] | None
    rows: Callable[[Session], tuple[Sequence[str], list[Sequence[Any]]]] | None
    # 이 종류를 받는 양식(회사 프로필의 import_forms). 그 양식이 없는 회사에는 이 종류가 없다
    requires_form: str = ""


def company_kinds(profile: CompanyProfile) -> list["Kind"]:
    """이 회사가 쓰는 학습 데이터 종류(다른 회사의 양식으로만 받는 종류는 뺀다)."""
    return [
        kind
        for kind in KINDS
        if not kind.requires_form or kind.requires_form in profile.import_forms
    ]


def _time(column: Any) -> Any:
    return func.to_char(func.timezone(TIME_ZONE, column), "YYYY-MM-DD HH24:MI")


def _drawing_stats(db: Session) -> Stats:
    by_status: dict[str, int] = {
        status_: n
        for status_, n in db.execute(
            select(CadFeature.status, func.count()).group_by(CadFeature.status)
        ).all()
    }
    # 도면 종류에서 읽지 않는 항목("해당 없음")은 칸으로 세지 않는다
    total = sum(n for status_, n in by_status.items() if status_ != "not_applicable")
    ready = sum(by_status.get(s, 0) for s in HUMAN_STATUSES)
    return Stats(
        ready_count=ready,
        pending_count=total - ready,
        missing_cells=by_status.get("missing", 0),
        cell_count=total,
        edit_count=db.scalar(select(func.count()).select_from(CadFeatureEdit)) or 0,
        last_changed_at=db.scalar(
            select(func.max(CadFeature.updated_at)).where(CadFeature.status.in_(HUMAN_STATUSES))
        ),
    )


def _text(value: Any) -> Any:
    if isinstance(value, Decimal):
        return f"{value.normalize():f}"
    return value


def _drawing_rows(db: Session) -> tuple[Sequence[str], list[Sequence[Any]]]:
    """사람이 확정·수정한 칸만. 수정한 칸은 처음 값(첫 수정 전의 값)을 함께 준다."""
    first_before: dict[int, dict[str, Any]] = {}
    edit_counts: dict[int, int] = {}
    for feature_id, before in db.execute(
        select(CadFeatureEdit.feature_id, CadFeatureEdit.before).order_by(
            CadFeatureEdit.edited_at, CadFeatureEdit.id
        )
    ):
        first_before.setdefault(feature_id, before)
        edit_counts[feature_id] = edit_counts.get(feature_id, 0) + 1
    rows: list[Sequence[Any]] = []
    for feature, file_name, updated in db.execute(
        select(CadFeature, CadFile.file_name, _time(CadFeature.updated_at))
        .join(CadFile, CadFile.id == CadFeature.file_id)
        .where(or_(CadFeature.status.in_(HUMAN_STATUSES), CadFeature.method_choice.is_not(None)))
        .order_by(CadFeature.file_id, CadFeature.name)
    ):
        before = first_before.get(feature.id, {})
        value = feature.value_text if feature.value_number is None else feature.value_number
        original = before.get("value_number")
        if original is None:
            original = before.get("value_text")
        rows.append(
            (
                feature.file_id,
                file_name,
                feature.name,
                _text(value),
                STATUS_LABELS.get(feature.status, feature.status),
                _text(original) if feature.id in first_before else None,
                edit_counts.get(feature.id, 0),
                feature.source,
                feature.confidence,
                updated,
                _text(
                    feature.rule_value_text
                    if feature.rule_value_number is None
                    else feature.rule_value_number
                ),
                _text(
                    feature.vision_value_text
                    if feature.vision_value_number is None
                    else feature.vision_value_number
                ),
                AGREEMENT_LABELS.get(feature.agreement or ""),
                METHOD_LABELS.get(feature.method_choice or ""),
            )
        )
    headers = (
        "도면 ID",
        "도면 파일",
        "Feature",
        "확정한 값",
        "상태",
        "처음 추출한 값(고친 칸만)",
        "수정 횟수",
        "출처",
        "추출 신뢰도",
        "확정·수정 시각",
        "규칙이 읽은 값",
        "Vision이 읽은 값",
        "두 값 대조",
        "사람이 고른 맞은 방법",
    )
    return headers, rows


def _quote_stats(db: Session) -> Stats:
    total = db.scalar(select(func.count()).select_from(QuoteHistory)) or 0
    paired = (
        db.scalar(
            select(func.count())
            .select_from(QuoteHistory)
            .where(QuoteHistory.actual_cost.is_not(None))
        )
        or 0
    )
    missing = 0
    for field in QUOTE_INPUT_FIELDS:
        missing += (
            db.scalar(
                select(func.count())
                .select_from(QuoteHistory)
                .where(getattr(QuoteHistory, field).is_(None))
            )
            or 0
        )
    return Stats(
        ready_count=paired,
        pending_count=total - paired,
        missing_cells=missing + (total - paired),
        cell_count=total * (len(QUOTE_INPUT_FIELDS) + 1),
        edit_count=None,
        last_changed_at=db.scalar(select(func.max(QuoteHistory.updated_at))),
    )


def _quote_rows(db: Session) -> tuple[Sequence[str], list[Sequence[Any]]]:
    """실제 원가가 있는 견적만(짝이 맞는 것)."""
    rows: list[Sequence[Any]] = [
        (
            q.quote_no,
            q.quote_date.isoformat(),
            q.drawing_no,
            q.main_material,
            _text(q.total_weight_kg),
            q.main_dimensions,
            _text(q.quote_amount),
            _text(q.actual_cost),
        )
        for q in db.scalars(
            select(QuoteHistory)
            .where(QuoteHistory.actual_cost.is_not(None))
            .order_by(QuoteHistory.quote_date, QuoteHistory.quote_no)
        )
    ]
    headers = (
        "견적번호",
        "견적일",
        "도면번호",
        "주요 재질",
        "총중량(kg)",
        "주요 치수",
        "견적 금액",
        "실제 원가",
    )
    return headers, rows


ANSWER_SIDE_LABELS = {
    "rule": "프로그램",
    "vision": "AI",
    "both": "둘 다 맞음",
    "neither": "둘 다 틀림",
    "unknown": "모름",
}


def _answer_stats(db: Session) -> Stats:
    """도면 확인표 정답. "모름"은 정답이 없는 칸, "둘 다 틀림"인데 맞는 값이 없으면 빠진 칸이다."""
    by_side: dict[str, int] = {
        side: n
        for side, n in db.execute(
            select(CadDrawingAnswer.correct_side, func.count()).group_by(
                CadDrawingAnswer.correct_side
            )
        ).all()
    }
    total = sum(by_side.values())
    unknown = by_side.get("unknown", 0)
    no_value = (
        db.scalar(
            select(func.count())
            .select_from(CadDrawingAnswer)
            .where(
                CadDrawingAnswer.correct_side == "neither",
                CadDrawingAnswer.correct_value.is_(None),
            )
        )
        or 0
    )
    return Stats(
        ready_count=total - unknown,
        pending_count=unknown,
        missing_cells=unknown + no_value,
        cell_count=total,
        edit_count=None,
        last_changed_at=db.scalar(select(func.max(CadDrawingAnswer.updated_at))),
    )


def _answer_rows(db: Session) -> tuple[Sequence[str], list[Sequence[Any]]]:
    rows: list[Sequence[Any]] = [
        (
            a.drawing_file,
            a.feature_label,
            a.rule_value,
            a.vision_value,
            ANSWER_SIDE_LABELS[a.correct_side],
            a.correct_value,
            a.memo,
        )
        for a in db.scalars(
            select(CadDrawingAnswer).order_by(CadDrawingAnswer.drawing_file, CadDrawingAnswer.id)
        )
    ]
    headers = (
        "도면 파일",
        "항목",
        "프로그램이 읽은 값",
        "AI가 읽은 값",
        "맞는 쪽",
        "둘 다 틀렸을 때의 맞는 값",
        "메모",
    )
    return headers, rows


KINDS: tuple[Kind, ...] = (
    Kind(
        "drawing_values",
        "사람이 확정한 도면 값",
        "도면에서 추출한 값을 사람이 확정하거나 고친 칸(도면 × Feature). "
        "고친 칸은 처음 값도 함께 남는다",
        "확정·수정한 칸",
        "아직 확인하지 않은 칸",
        "빠진 칸 = 값을 찾지 못한 칸 ÷ 전체 칸",
        False,
        _drawing_stats,
        _drawing_rows,
    ),
    Kind(
        "quote_cost_pairs",
        "견적과 실제 원가의 짝",
        "견적 이력 가운데 실제 원가가 들어 있는 건. 견적 금액 예측(ML분석)의 학습 데이터가 된다",
        "실제 원가가 있는 견적",
        "실제 원가가 없는 견적",
        "빠진 칸 = 비어 있는 입력 칸(도면번호·재질·중량·치수·실제 원가) ÷ 전체 칸",
        True,
        _quote_stats,
        _quote_rows,
    ),
    Kind(
        "drawing_answers",
        "도면 확인표 정답",
        "현업이 도면을 보고 적어 준 정답(프로그램이 읽은 값과 AI가 읽은 값 가운데 맞는 쪽). "
        "추출 정확도를 재는 기준이 된다. 자료 요청 표의 도면 확인 시트로 받는다",
        "정답이 있는 칸",
        "모름으로 답한 칸",
        "빠진 칸 = 모름으로 답한 칸 + 둘 다 틀림인데 맞는 값이 없는 칸 ÷ 받은 칸",
        False,
        _answer_stats,
        _answer_rows,
        requires_form="request_table",
    ),
)
KIND_BY_KEY = {kind.key: kind for kind in KINDS}


class LastExport(BaseModel):
    version_no: int
    exported_at: datetime
    exported_by: str | None
    row_count: int


class KindOut(BaseModel):
    key: str
    name: str
    description: str
    # 받을 표가 있는가. 없으면 숫자는 모두 0이고 내보낼 수 없다
    available: bool
    ready_label: str
    pending_label: str
    ready_count: int
    pending_count: int
    missing_cells: int
    cell_count: int
    # 빠진 칸 비율(%). 칸이 0이면 null
    missing_percent: Decimal | None
    missing_definition: str
    edit_count: int | None
    last_changed_at: datetime | None
    has_price: bool
    # 이 사용자가 지금 내보낼 수 있는가와, 없으면 이유
    exportable: bool
    blocked_reason: str | None
    last_export: LastExport | None


class ExportRecord(BaseModel):
    id: int
    dataset: str
    dataset_name: str
    version_no: int
    row_count: int
    content_sha256: str
    exported_at: datetime
    exported_by: str | None


class TrainingDataOut(BaseModel):
    data_kind: DataKind
    kinds: list[KindOut]
    exports: list[ExportRecord]


def _blocked(kind: Kind, stats: Stats | None, role: str) -> str | None:
    if kind.rows is None or stats is None:
        return NOT_AVAILABLE_DETAIL
    if kind.has_price and not can_view_prices(role):
        return PRICE_DETAIL
    if stats.ready_count == 0:
        return EMPTY_DETAIL
    return None


@router.get("/training-data")
def get_training_data(current: Reader, db: Db, settings: AppSettings) -> TrainingDataOut:
    names: dict[int | None, str] = {
        user_id: name for user_id, name in db.execute(select(User.id, User.display_name)).all()
    }
    records = db.scalars(
        select(TrainingExport).order_by(TrainingExport.exported_at.desc(), TrainingExport.id.desc())
    ).all()
    latest: dict[str, TrainingExport] = {}
    for record in records:
        latest.setdefault(record.dataset, record)
    kinds = []
    for kind in company_kinds(profile_for(settings)):
        stats = kind.stats(db) if kind.stats else None
        reason = _blocked(kind, stats, current.user.role)
        last = latest.get(kind.key)
        kinds.append(
            KindOut(
                key=kind.key,
                name=kind.name,
                description=kind.description,
                available=stats is not None,
                ready_label=kind.ready_label,
                pending_label=kind.pending_label,
                ready_count=stats.ready_count if stats else 0,
                pending_count=stats.pending_count if stats else 0,
                missing_cells=stats.missing_cells if stats else 0,
                cell_count=stats.cell_count if stats else 0,
                missing_percent=percent(stats.missing_cells, stats.cell_count) if stats else None,
                missing_definition=kind.missing_definition,
                edit_count=stats.edit_count if stats else None,
                last_changed_at=stats.last_changed_at if stats else None,
                has_price=kind.has_price,
                exportable=reason is None,
                blocked_reason=reason,
                last_export=(
                    None
                    if last is None
                    else LastExport(
                        version_no=last.version_no,
                        exported_at=last.exported_at,
                        exported_by=names.get(last.exported_by),
                        row_count=last.row_count,
                    )
                ),
            )
        )
    return TrainingDataOut(
        data_kind=settings.data_kind,
        kinds=kinds,
        exports=[
            ExportRecord(
                id=r.id,
                dataset=r.dataset,
                dataset_name=KIND_BY_KEY[r.dataset].name if r.dataset in KIND_BY_KEY else r.dataset,
                version_no=r.version_no,
                row_count=r.row_count,
                content_sha256=r.content_sha256,
                exported_at=r.exported_at,
                exported_by=names.get(r.exported_by),
            )
            for r in records[:HISTORY_LIMIT]
        ],
    )


@router.get("/training-data/{key}/export")
def export_training_data(
    key: str, request: Request, current: Reader, db: Db, settings: AppSettings
) -> Response:
    """학습 데이터를 엑셀로 내보내고 버전을 기록한다(종류마다 1부터 늘어난다)."""
    kind = KIND_BY_KEY.get(key)
    if kind is None or kind not in company_kinds(profile_for(settings)):
        raise HTTPException(status.HTTP_404_NOT_FOUND, UNKNOWN_DETAIL)
    if kind.rows is None or kind.stats is None:
        raise HTTPException(status.HTTP_409_CONFLICT, NOT_AVAILABLE_DETAIL)
    if kind.has_price and not can_view_prices(current.user.role):
        raise HTTPException(status.HTTP_403_FORBIDDEN, PRICE_DETAIL)
    headers, rows = kind.rows(db)
    if not rows:
        raise HTTPException(status.HTTP_409_CONFLICT, EMPTY_DETAIL)
    if len(rows) > MAX_ROWS:
        raise HTTPException(status.HTTP_409_CONFLICT, TOO_MANY_DETAIL)
    version = (
        db.scalar(
            select(func.max(TrainingExport.version_no)).where(TrainingExport.dataset == kind.key)
        )
        or 0
    ) + 1
    exported_at = db.scalar(select(_time(func.now())))
    date_text = str(exported_at)[:10].replace("-", "")
    kind_text = "가상 데이터" if settings.data_kind == "synthetic" else "실제 데이터"

    book = Workbook()
    sheet = book.active
    assert sheet is not None
    sheet.title = "학습데이터"
    sheet.append(list(headers))
    for cell in sheet[1]:
        cell.font = Font(bold=True)
    for row in rows:
        sheet.append(list(row))
    sheet.freeze_panes = "A2"
    note = book.create_sheet("안내")
    for line in (
        ("학습 데이터 종류", kind.name),
        ("버전", version),
        ("내보낸 시각(한국 시간)", exported_at),
        ("데이터 종류", kind_text),
        ("행 수", len(rows)),
        ("참고", "빈 칸은 값이 없다는 뜻입니다(0이 아닙니다)."),
        (
            "주의",
            "가상 데이터로 만든 학습 데이터입니다. 실제 성능을 뜻하지 않습니다."
            if settings.data_kind == "synthetic"
            else "실제 회사 데이터입니다. 회사 밖으로 보내지 마세요.",
        ),
    ):
        note.append(line)
    buffer = io.BytesIO()
    book.save(buffer)
    content = buffer.getvalue()

    record = TrainingExport(
        dataset=kind.key,
        version_no=version,
        row_count=len(rows),
        content_sha256=hashlib.sha256(content).hexdigest(),
        data_source=settings.data_kind,
        exported_by=current.user.id,
    )
    db.add(record)
    try:
        db.flush()
    except IntegrityError:  # 같은 버전 번호를 동시에 받은 경우
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, VERSION_FAILED_DETAIL) from None
    record_audit(
        db,
        AuditContext.from_request(request),
        action="training_data.exported",
        target_type="training_export",
        target_id=record.id,
        actor_user_id=current.user.id,
        after={"dataset": kind.key, "version_no": version, "rows": len(rows)},
    )
    db.commit()
    file_name = f"training_{kind.key}_v{version}_{date_text}.xlsx"
    return Response(
        content=content,
        media_type=XLSX_MIME,
        headers={"Content-Disposition": f'attachment; filename="{file_name}"'},
    )
