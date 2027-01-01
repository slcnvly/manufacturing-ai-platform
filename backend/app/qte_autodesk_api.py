"""Autodesk 비교 API (QTE-01, QTE-02): 연결 상태, 도면별 두 값, 전체 요약, 읽기 요청.

읽기 전용 비교다. 여기서는 도면 값을 고치지 않는다. Autodesk는 cad-worker만 부르고, API는 대기열에
넣기만 한다(이 프로세스에는 비밀값이 없고 "들어 있는지"만 안다: compose의 APS_CLIENT_SECRET).
"""

from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import cad_autodesk
from app.audit import AuditContext, record_audit
from app.cad_features import DrawingSpec
from app.cad_vision import Reading, same_value
from app.config import Settings, get_settings
from app.models import CadAutodeskRun, CadFeature, CadFile, CadFileContent
from app.qte_cad import Db, Reader, Spec, Writer, _side_value

router = APIRouter(prefix="/qte", tags=["QTE-02"])

NOT_CONNECTED = "Autodesk가 아직 연결되지 않았습니다."
CAD_ONLY = "DWG·DXF 도면만 Autodesk로 읽을 수 있습니다."
DEMO_ONLY = "이 환경에서는 시연용 도면만 Autodesk로 보낼 수 있습니다."
ALREADY_WAITING = "이미 기다리는 중이거나 읽고 있는 도면입니다."
QUOTA_REACHED = "이번 달에 쓸 수 있는 무료 처리 시간을 다 썼습니다. 다음 달에 읽을 수 있습니다."

Env = Annotated[Settings, Depends(get_settings)]
Match = Literal["agree", "differ", "current_only", "autodesk_only", "none"]


class AutodeskStatus(BaseModel):
    connected: bool
    # 연결되지 않은 사유 코드: not_offered(이 회사는 쓰지 않는다. 화면에 탭을 두지 않는다) /
    # disabled / no_key / environment / no_definition
    reason: str | None
    used_seconds: Decimal
    # 스스로 멈추는 선과 무료 한도(초)
    stop_seconds: Decimal
    free_seconds: Decimal


class RunOut(BaseModel):
    id: int
    status: str
    reason: str | None
    processing_seconds: Decimal | None
    uploads_deleted: bool
    created_at: datetime
    finished_at: datetime | None


class CompareRow(BaseModel):
    name: str
    label: str
    unit: str | None
    current_value: str | None
    autodesk_value: str | None
    # 값을 받은 실행이 없으면 None
    match: Match | None


class FileCompare(BaseModel):
    file_id: int
    # DWG와 DXF만 읽을 수 있다
    readable: bool
    run: RunOut | None
    rows: list[CompareRow]


class SummaryRow(BaseModel):
    name: str
    label: str
    current_found: int
    autodesk_found: int
    both_found: int
    agree: int


class SummaryOut(BaseModel):
    # Autodesk로 읽어 본 도면 수(성공 + 실패)와 그중 성공한 수
    files: int
    succeeded: int
    rows: list[SummaryRow]


def _reading(run: CadAutodeskRun | None, name: str) -> Reading:
    data: dict[str, Any] = ((run.features if run else None) or {}).get(name) or {}
    number = data.get("value_number")
    return Reading(data.get("value_text"), None if number is None else Decimal(str(number)), None)


def _match(spec: DrawingSpec, name: str, feature: CadFeature | None, other: Reading) -> Match:
    current = feature is not None and (
        feature.rule_value_text is not None or feature.rule_value_number is not None
    )
    if feature is not None and current and other.found:
        return "agree" if same_value(name, feature, other, spec) else "differ"
    if current:
        return "current_only"
    return "autodesk_only" if other.found else "none"


def _latest_runs(db: Session, file_ids: list[int] | None = None) -> dict[int, CadAutodeskRun]:
    """도면마다 견줄 실행 하나: 성공한 것이 있으면 가장 최근 성공, 없으면 가장 최근 실패."""
    query = select(CadAutodeskRun).where(CadAutodeskRun.status.in_(("ok", "error")))
    if file_ids is not None:
        query = query.where(CadAutodeskRun.file_id.in_(file_ids))
    chosen: dict[int, CadAutodeskRun] = {}
    for run in db.scalars(query.order_by(CadAutodeskRun.id)):
        before = chosen.get(run.file_id)
        if before is None or run.status == "ok" or before.status != "ok":
            chosen[run.file_id] = run
    return chosen


@router.get("/autodesk/status")
def autodesk_status(_: Reader, db: Db, settings: Env) -> AutodeskStatus:
    reason = cad_autodesk.availability(settings)
    return AutodeskStatus(
        connected=reason is None,
        reason=reason,
        used_seconds=cad_autodesk.used_seconds(db, datetime.now(UTC)),
        stop_seconds=cad_autodesk.stop_seconds(settings),
        free_seconds=settings.aps_free_hours_per_month * 3600,
    )


@router.get("/autodesk/summary")
def autodesk_summary(_: Reader, db: Db, spec: Spec) -> SummaryOut:
    runs = _latest_runs(db)
    features: dict[tuple[int, str], CadFeature] = {
        (f.file_id, f.name): f
        for f in db.scalars(select(CadFeature).where(CadFeature.file_id.in_(list(runs))))
    }
    rows = []
    for definition in spec.features:
        matches = [
            _match(
                spec,
                definition.name,
                features.get((file_id, definition.name)),
                _reading(run, definition.name),
            )
            for file_id, run in runs.items()
        ]
        both = [m for m in matches if m in ("agree", "differ")]
        rows.append(
            SummaryRow(
                name=definition.name,
                label=definition.label,
                current_found=len(both) + matches.count("current_only"),
                autodesk_found=len(both) + matches.count("autodesk_only"),
                both_found=len(both),
                agree=matches.count("agree"),
            )
        )
    return SummaryOut(
        files=len(runs), succeeded=sum(r.status == "ok" for r in runs.values()), rows=rows
    )


def _compare(db: Session, spec: DrawingSpec, file_id: int) -> FileCompare:
    file_format = db.scalar(select(CadFile.file_format).where(CadFile.id == file_id))
    if file_format is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="도면을 찾을 수 없습니다."
        )
    last = db.scalar(
        select(CadAutodeskRun)
        .where(CadAutodeskRun.file_id == file_id)
        .order_by(CadAutodeskRun.id.desc())
        .limit(1)
    )
    values = _latest_runs(db, [file_id]).get(file_id)
    has_values = values is not None and values.status == "ok"
    features = {
        f.name: f for f in db.scalars(select(CadFeature).where(CadFeature.file_id == file_id))
    }
    rows = []
    for definition in spec.features:
        feature, other = features.get(definition.name), _reading(values, definition.name)
        rows.append(
            CompareRow(
                name=definition.name,
                label=definition.label,
                unit=definition.unit,
                current_value=None
                if feature is None
                else _side_value(feature.rule_value_text, feature.rule_value_number),
                autodesk_value=_side_value(other.value_text, other.value_number),
                match=_match(spec, definition.name, feature, other) if has_values else None,
            )
        )
    return FileCompare(
        file_id=file_id,
        readable=file_format in cad_autodesk.ACTIVITIES,
        run=None if last is None else RunOut.model_validate(last, from_attributes=True),
        rows=rows,
    )


@router.get("/cad-files/{file_id}/autodesk")
def autodesk_compare(file_id: int, _: Reader, db: Db, spec: Spec) -> FileCompare:
    return _compare(db, spec, file_id)


@router.post("/cad-files/{file_id}/autodesk", status_code=status.HTTP_202_ACCEPTED)
def request_autodesk(
    file_id: int, request: Request, current: Writer, db: Db, spec: Spec, settings: Env
) -> FileCompare:
    """이 도면을 Autodesk로 읽는 대기열에 넣는다."""
    if not _compare(db, spec, file_id).readable:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=CAD_ONLY)
    if cad_autodesk.availability(settings) is not None:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=NOT_CONNECTED)
    if not cad_autodesk.quota_left(db, settings, datetime.now(UTC)):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=QUOTA_REACHED)
    content = db.scalar(select(CadFileContent.content).where(CadFileContent.file_id == file_id))
    if cad_autodesk.blocked_drawing(settings, content or b"") is not None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=DEMO_ONLY)
    # 같은 도면을 두 번 넣지 않게 도면 행을 잠그고 확인한다
    db.get(CadFile, file_id, with_for_update=True)
    run = cad_autodesk.enqueue(db, file_id, current.user.id)
    if run is None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=ALREADY_WAITING)
    record_audit(
        db,
        AuditContext.from_request(request),
        action="cad_file.autodesk_requested",
        target_type="cad_file",
        target_id=file_id,
        actor_user_id=current.user.id,
        after={"run_id": run.id},
    )
    db.commit()
    return _compare(db, spec, file_id)
