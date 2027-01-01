"""현장의 부재 목록을 두 방식(지금 / Autodesk)으로 읽어 견주기 (QTE-01, QTE-02).

현장 단위 견적 구조를 쓰는 회사에서만 열린다(없으면 404). 비교만 한다: 부재 목록·견적은 그대로다.

두 방식에서 다른 것은 "도면을 누가 읽어 글자·표·치수를 꺼내는가"뿐이다. 그 뒤는 모두 같다.
- 부재를 해석하는 규칙: 같은 회사 규칙 모듈(규칙 버전이 다르면 견주지 않는다)
- 쓰는 도면: 고객 원본이 있으면 원본만, 없으면 작업본. 도면을 합치는 법도 같다(merge_lines)
- 정답: 그 현장의 최종 견적서의 부재 줄. 규격(두께까지)·길이(±1mm)·수량이 모두 같아야 맞은 것이다

도면을 읽지 못한 방식은 "부재 줄 없음"으로 세고 분모에 넣는다. 쓰는 도면을 두 방식이 모두 읽어 보기
전의 현장은 어느 쪽에도 넣지 않는다. 도면에 길이나 수량이 적혀 있지 않다고 사람이 표시한 현장이
있어서, 요약은 전체와 그 현장을 뺀 것 두 벌을 낸다.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import cad_autodesk
from app.audit import AuditContext, record_audit
from app.config import Settings
from app.models import (
    CadAutodeskRun,
    CadExtraction,
    CadFile,
    CadFileContent,
    CadJob,
    MemberSpec,
    Site,
    SiteDrawing,
    SiteQuote,
    SiteQuoteLine,
)
from app.qte_autodesk_api import (
    ALREADY_WAITING,
    CAD_ONLY,
    DEMO_ONLY,
    NOT_CONNECTED,
    QUOTA_REACHED,
    RunOut,
    _latest_runs,
)
from app.qte_site_api import _engine
from app.qte_site_draft import merge_lines, spec_code
from app.qte_site_drawing_api import AppSettings, Db, ReadUser, WriteUser, _site

router = APIRouter(prefix="/qte", tags=["QTE-02"])

# 길이는 반올림 차이만 받아들인다(mm)
LENGTH_TOLERANCE = Decimal(1)

# (종류, 높이, 폭, 두께, 길이)
Key = tuple[Any, ...]
State = Literal[
    # 견줄 수 있다
    "ready",
    "no_quote",
    "no_drawing",
    # DWG·DXF가 아닌 도면이 있어 Autodesk로 읽을 수 없다
    "not_dwg",
    # 지금 방식의 처리가 끝나지 않았다
    "processing",
    # Autodesk로 아직 읽지 않은 도면이 있다
    "not_read",
    # 두 방식의 부재 규칙 버전이 다르다(도면을 다시 처리하거나 Autodesk로 다시 읽어야 한다)
    "rule_version",
]


@dataclass(frozen=True)
class Truth:
    name: str
    quantity: Decimal
    # 이 묶음에 든 견적서 줄 수(같은 규격·길이가 여러 줄로 나뉜 견적이 있다)
    lines: int


@dataclass
class Method:
    """한 방식이 한 현장에서 뽑은 것."""

    lines: dict[Key, dict[str, Any]]
    # 종류(각관·형강)를 알 수 없어 뺀 줄
    unknown: int = 0


def pair(
    truth: Mapping[Key, Truth], found: Mapping[Key, dict[str, Any]], *, any_thickness: bool = False
) -> dict[Key, Key]:
    """정답 묶음마다 규격이 같고 길이가 가장 가까운(±1mm) 추출 묶음 하나. 한 묶음은 한 번만 쓴다."""
    pairs: dict[Key, Key] = {}
    used: set[Key] = set()
    for wanted, right in truth.items():
        best: tuple[Any, ...] | None = None
        for key, line in found.items():
            same = key[:3] == wanted[:3] if any_thickness else key[:4] == wanted[:4]
            gap = abs(key[4] - wanted[4])
            if key in used or not same or gap > LENGTH_TOLERANCE:
                continue
            rank = (gap, line["quantity"] != right.quantity, key[3] != wanted[3], key)
            if best is None or rank < best:
                best = rank
        if best is not None:
            pairs[wanted] = best[-1]
            used.add(best[-1])
    return pairs


def matched_lines(
    truth: Mapping[Key, Truth], found: Mapping[Key, dict[str, Any]], *, any_thickness: bool = False
) -> int:
    """규격·길이·수량이 모두 맞은 견적서 줄 수."""
    pairs = pair(truth, found, any_thickness=any_thickness)
    return sum(
        truth[t].lines for t, f in pairs.items() if found[f]["quantity"] == truth[t].quantity
    )


class MethodScore(BaseModel):
    # 맞은 견적서 줄 수(규격·길이·수량이 모두 같다)와 두께를 빼고 봤을 때
    matched: int = 0
    matched_any_thickness: int = 0
    # 뽑은 묶음 수와, 견적서에 짝이 없는 묶음 수(많이 뽑아 맞히는 것을 드러낸다)
    found_groups: int = 0
    extra_groups: int = 0
    unknown_lines: int = 0
    # 읽지 못한 도면 수
    failed_drawings: int = 0


class Side(BaseModel):
    name: str
    quantity: Decimal


class SideFound(Side):
    # 견적서의 묶음과 규격·길이·수량이 모두 같은가. 견적서가 없거나 짝이 없으면 None
    matches: bool | None


class MemberRow(BaseModel):
    # 규격 코드(부재 목록 초안이 만드는 코드와 같은 모양)
    spec: str
    length_mm: Decimal
    quote: Side | None
    current: SideFound | None
    autodesk: SideFound | None


class DrawingOut(BaseModel):
    cad_file_id: int
    file_name: str
    readable: bool
    job_status: str
    run: RunOut | None


class SiteCompare(BaseModel):
    site_id: int
    lacks_values: bool
    state: State
    # 견적서의 부재 줄 수(최종 견적이 없으면 0)
    quote_lines: int
    drawings: list[DrawingOut]
    # 견줄 수 있을 때만
    current: MethodScore | None
    autodesk: MethodScore | None
    rows: list[MemberRow]


class SiteSummaryRow(BaseModel):
    site_id: int
    site_no: str
    name: str
    lacks_values: bool
    state: State
    quote_lines: int
    current_matched: int | None
    autodesk_matched: int | None


class SummaryGroup(BaseModel):
    sites: int
    quote_lines: int
    current: MethodScore
    autodesk: MethodScore


class SitesSummary(BaseModel):
    # 전체(견줄 수 있는 현장 모두)와, 도면에 길이나 수량이 적혀 있지 않은 현장을 뺀 것
    all: SummaryGroup
    without_lacking: SummaryGroup
    sites: list[SiteSummaryRow]


class LacksValuesIn(BaseModel):
    lacks_values: bool


@dataclass
class _Loaded:
    inputs: list[tuple[SiteDrawing, CadFile]]
    jobs: dict[int, str]
    extractions: dict[int, CadExtraction]
    # 값을 견줄 실행(성공이 있으면 가장 최근 성공)과 화면에 보일 가장 최근 실행
    runs: dict[int, CadAutodeskRun]
    last_runs: dict[int, CadAutodeskRun]


def _input_drawings(db: Session, site: Site) -> list[tuple[SiteDrawing, CadFile]]:
    """이 현장에서 쓰는 도면. 읽기에 실패했는지와 상관없이 정한다(두 방식이 같은 도면)."""
    rows = [
        (drawing, cad_file)
        for drawing, cad_file in db.execute(
            select(SiteDrawing, CadFile)
            .join(CadFile, CadFile.id == SiteDrawing.cad_file_id)
            .where(SiteDrawing.site_id == site.id)
            .order_by(SiteDrawing.id)
        )
    ]
    return [r for r in rows if r[0].kind == "original"] or rows


def _load(db: Session, site: Site) -> _Loaded:
    inputs = _input_drawings(db, site)
    ids = [cad_file.id for _, cad_file in inputs]
    jobs = {
        job.file_id: job.status
        for job in db.scalars(select(CadJob).where(CadJob.file_id.in_(ids)).order_by(CadJob.id))
    }
    last_runs = {
        run.file_id: run
        for run in db.scalars(
            select(CadAutodeskRun)
            .where(CadAutodeskRun.file_id.in_(ids))
            .order_by(CadAutodeskRun.id)
        )
    }
    extractions = {
        e.file_id: e
        for e in db.scalars(select(CadExtraction).where(CadExtraction.file_id.in_(ids)))
    }
    return _Loaded(inputs, jobs, extractions, _latest_runs(db, ids), last_runs)


def _truth(db: Session, settings: Settings, site: Site) -> dict[Key, Truth]:
    """최종 견적서의 부재 줄. 규격·길이가 같은 줄은 합친다."""
    rows = db.execute(
        select(SiteQuoteLine, MemberSpec)
        .join(SiteQuote, SiteQuote.id == SiteQuoteLine.quote_id)
        .join(MemberSpec, MemberSpec.spec_code == SiteQuoteLine.quote_spec_code)
        .where(
            SiteQuote.site_id == site.id,
            SiteQuote.is_final.is_(True),
            SiteQuoteLine.kind == "member",
            SiteQuoteLine.length_mm.is_not(None),
            SiteQuoteLine.quantity.is_not(None),
            MemberSpec.data_source == settings.data_kind,
        )
        .order_by(SiteQuoteLine.line_no)
    )
    truth: dict[Key, Truth] = {}
    for line, spec in rows:
        key = (spec.shape, spec.height, spec.width, spec.thickness, line.length_mm)
        quantity = line.quantity or Decimal(0)
        before = truth.get(key)
        truth[key] = (
            Truth(line.name, quantity, 1)
            if before is None
            else Truth(before.name, before.quantity + quantity, before.lines + 1)
        )
    return truth


def _state(truth: Mapping[Key, Truth], loaded: _Loaded) -> State:
    files = [cad_file for _, cad_file in loaded.inputs]
    if not files:
        return "no_drawing"
    if any(f.file_format not in cad_autodesk.ACTIVITIES for f in files):
        return "not_dwg"
    if any(loaded.jobs.get(f.id) not in ("succeeded", "failed") for f in files):
        return "processing"
    if any(f.id not in loaded.runs for f in files):
        return "not_read"
    current = {e.member_rule_version for e in loaded.extractions.values()}
    autodesk = {r.member_rule_version for r in loaded.runs.values() if r.status == "ok"}
    if len(current | autodesk) > 1:
        return "rule_version"
    return "ready" if truth else "no_quote"


def _methods(loaded: _Loaded) -> tuple[Method, Method]:
    """두 방식의 줄을 같은 방법으로 합친다. 읽지 못한 도면은 줄이 없는 것으로 본다."""
    current = merge_lines(
        [
            (d, f, loaded.extractions[f.id].member_lines if f.id in loaded.extractions else None)
            for d, f in loaded.inputs
        ]
    )
    autodesk = merge_lines(
        [
            (d, f, loaded.runs[f.id].member_lines if f.id in loaded.runs else None)
            for d, f in loaded.inputs
        ]
    )
    return Method(*current), Method(*autodesk)


def _score(truth: Mapping[Key, Truth], method: Method, failed: int) -> MethodScore:
    return MethodScore(
        matched=matched_lines(truth, method.lines),
        matched_any_thickness=matched_lines(truth, method.lines, any_thickness=True),
        found_groups=len(method.lines),
        extra_groups=len(method.lines) - len(pair(truth, method.lines)),
        unknown_lines=method.unknown,
        failed_drawings=failed,
    )


def _rows(truth: Mapping[Key, Truth], current: Method, autodesk: Method) -> list[MemberRow]:
    """견적서 줄마다 두 방식의 짝을 나란히 놓고, 그 뒤에 견적서에 짝이 없는 줄을 붙인다."""

    def side(method: Method, key: Key | None, right: Truth | None) -> SideFound | None:
        if key is None or key not in method.lines:
            return None
        line = method.lines[key]
        return SideFound(
            name=line["mark"],
            quantity=line["quantity"],
            matches=None if right is None else line["quantity"] == right.quantity,
        )

    first, second = pair(truth, current.lines), pair(truth, autodesk.lines)
    placed: list[tuple[Key, Truth | None, Key | None, Key | None]] = [
        (key, right, first.get(key), second.get(key)) for key, right in truth.items()
    ]
    left = (set(current.lines) - set(first.values())) | (set(autodesk.lines) - set(second.values()))
    for key in sorted(left):
        placed.append(
            (
                key,
                None,
                key if key not in first.values() else None,
                key if key not in second.values() else None,
            )
        )
    return [
        MemberRow(
            spec=spec_code(*key[:4]),
            length_mm=key[4],
            quote=None if right is None else Side(name=right.name, quantity=right.quantity),
            current=side(current, one, right),
            autodesk=side(autodesk, two, right),
        )
        for key, right, one, two in placed
    ]


def _compare(db: Session, settings: Settings, site: Site) -> SiteCompare:
    loaded = _load(db, site)
    truth = _truth(db, settings, site)
    state = _state(truth, loaded)
    current, autodesk = _methods(loaded)
    files = [cad_file for _, cad_file in loaded.inputs]
    scores: tuple[MethodScore, MethodScore] | None = None
    if state == "ready":
        scores = (
            _score(truth, current, sum(f.id not in loaded.extractions for f in files)),
            _score(truth, autodesk, sum(loaded.runs[f.id].status != "ok" for f in files)),
        )
    return SiteCompare(
        site_id=site.id,
        lacks_values=site.drawing_lacks_values,
        state=state,
        quote_lines=sum(t.lines for t in truth.values()),
        drawings=[
            DrawingOut(
                cad_file_id=f.id,
                file_name=f.file_name,
                readable=f.file_format in cad_autodesk.ACTIVITIES,
                job_status=loaded.jobs.get(f.id, "queued"),
                run=None
                if f.id not in loaded.last_runs
                else RunOut.model_validate(loaded.last_runs[f.id], from_attributes=True),
            )
            for f in files
        ],
        current=scores[0] if scores else None,
        autodesk=scores[1] if scores else None,
        rows=_rows(truth, current, autodesk),
    )


def _total(scores: list[MethodScore]) -> MethodScore:
    return MethodScore(
        **{name: sum(getattr(s, name) for s in scores) for name in MethodScore.model_fields}
    )


def _group(items: list[SiteCompare]) -> SummaryGroup:
    return SummaryGroup(
        sites=len(items),
        quote_lines=sum(i.quote_lines for i in items),
        current=_total([i.current for i in items if i.current]),
        autodesk=_total([i.autodesk for i in items if i.autodesk]),
    )


@router.get("/site-autodesk/summary")
def sites_autodesk_summary(_: ReadUser, db: Db, settings: AppSettings) -> SitesSummary:
    """Autodesk로 한 번이라도 읽어 본 현장들의 요약."""
    _engine(settings)
    sites = list(
        db.scalars(
            select(Site)
            .where(
                Site.data_source == settings.data_kind,
                Site.id.in_(
                    select(SiteDrawing.site_id).join(
                        CadAutodeskRun, CadAutodeskRun.file_id == SiteDrawing.cad_file_id
                    )
                ),
            )
            .order_by(Site.site_no)
        )
    )
    compared = [(site, _compare(db, settings, site)) for site in sites]
    ready = [c for _, c in compared if c.state == "ready"]
    return SitesSummary(
        all=_group(ready),
        without_lacking=_group([c for c in ready if not c.lacks_values]),
        sites=[
            SiteSummaryRow(
                site_id=site.id,
                site_no=site.site_no,
                name=site.name,
                lacks_values=c.lacks_values,
                state=c.state,
                quote_lines=c.quote_lines,
                current_matched=c.current.matched if c.current else None,
                autodesk_matched=c.autodesk.matched if c.autodesk else None,
            )
            for site, c in compared
        ],
    )


@router.get("/sites/{site_id}/autodesk")
def site_autodesk(site_id: int, _: ReadUser, db: Db, settings: AppSettings) -> SiteCompare:
    return _compare(db, settings, _site(db, settings, site_id))


@router.post("/sites/{site_id}/autodesk", status_code=status.HTTP_202_ACCEPTED)
def request_site_autodesk(
    site_id: int, request: Request, current: WriteUser, db: Db, settings: AppSettings
) -> SiteCompare:
    """이 현장에서 쓰는 DWG·DXF 도면을 모두 Autodesk로 읽는 대기열에 넣는다."""
    site = _site(db, settings, site_id)
    files = [f for _, f in _input_drawings(db, site) if f.file_format in cad_autodesk.ACTIVITIES]
    if not files:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=CAD_ONLY)
    if cad_autodesk.availability(settings) is not None:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=NOT_CONNECTED)
    if not cad_autodesk.quota_left(db, settings, datetime.now(UTC)):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=QUOTA_REACHED)
    for cad_file in files:
        content = db.scalar(
            select(CadFileContent.content).where(CadFileContent.file_id == cad_file.id)
        )
        if cad_autodesk.blocked_drawing(settings, content or b"") is not None:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=DEMO_ONLY)
    queued = []
    # 같은 도면을 두 번 넣지 않게 도면 행을 잠그고 확인한다(번호 순서로 잠가 서로 기다리지 않게)
    for cad_file in sorted(files, key=lambda f: f.id):
        db.get(CadFile, cad_file.id, with_for_update=True)
        run = cad_autodesk.enqueue(db, cad_file.id, current.user.id)
        if run is not None:
            queued.append(cad_file.id)
    if not queued:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=ALREADY_WAITING)
    record_audit(
        db,
        AuditContext.from_request(request),
        action="site.autodesk_requested",
        target_type="site",
        target_id=site.id,
        actor_user_id=current.user.id,
        after={"site_no": site.site_no, "cad_file_ids": queued},
    )
    db.commit()
    return _compare(db, settings, site)


@router.put("/sites/{site_id}/drawing-values")
def set_drawing_lacks_values(
    site_id: int,
    body: LacksValuesIn,
    request: Request,
    current: WriteUser,
    db: Db,
    settings: AppSettings,
) -> SiteCompare:
    """도면에 길이나 수량이 적혀 있지 않은 현장으로 표시하거나 표시를 지운다."""
    site = _site(db, settings, site_id)
    if site.drawing_lacks_values != body.lacks_values:
        record_audit(
            db,
            AuditContext.from_request(request),
            action="site.drawing_values_marked",
            target_type="site",
            target_id=site.id,
            actor_user_id=current.user.id,
            before={"drawing_lacks_values": site.drawing_lacks_values},
            after={"drawing_lacks_values": body.lacks_values},
        )
        site.drawing_lacks_values = body.lacks_values
        db.commit()
    return _compare(db, settings, site)
