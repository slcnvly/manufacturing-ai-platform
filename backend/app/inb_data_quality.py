"""입고 데이터관리 API (INB-03). 읽기 전용 정합성 점검과 표준화 후보.

입고 LOT(원자재)의 기록이 서로 맞는지 규칙으로 점검해 "확인할 LOT" 목록을 돌려준다.
고치는 일은 입고관리(INB-01)·검사결과관리에서 한다(이 화면은 찾아 주기만 한다).
점검 규칙 [가정, 현업 확인 필요]:
- no_inspection        입고검사 기록이 없는 LOT
- used_after_fail      가장 최근 입고검사가 불합격인데 제작 건에 사용한 LOT
- used_before_receipt  입고일보다 앞선 날짜에 사용했다고 적힌 LOT
- over_used            사용 중량 합이 입고 중량보다 큰 LOT(사용 중량이 적힌 것만 더한다)
- no_mill_cert         성적서 번호가 없는 LOT
- duplicate_suspect    공급처·재질·규격·입고일·중량이 모두 같은 LOT이 둘 이상(이중 등록 의심)
표준화 후보: 대소문자·빈칸·하이픈만 다른 재질 표기(예: "SUS 304" / "SUS304").
어느 표기가 맞는지는 정하지 않는다(표기별 LOT 수만 보여 준다).
ERP 자동 동기화는 없다(연계할 ERP가 정해지지 않았다, 확인 필요).
단가·금액은 다루지 않는다. 권한: INB 읽기.
"""

import re
from collections.abc import Callable, Mapping
from datetime import date
from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth_deps import CurrentUser
from app.company import fill_terms, profile_for, terms
from app.config import DataKind, Settings, get_settings
from app.db import get_db
from app.models import Customer, Inspection, MaterialLot, MaterialUsage
from app.permissions import require_permission

router = APIRouter(prefix="/inb", tags=["inb"])

Reader = Annotated[CurrentUser, Depends(require_permission("INB", "read"))]
Db = Annotated[Session, Depends(get_db)]
AppSettings = Annotated[Settings, Depends(get_settings)]

LOT_LIMIT = 50
Severity = Literal["error", "warning"]
_SEPARATORS = re.compile(r"[\s\-_]+")


class CheckLot(BaseModel):
    lot_id: int
    lot_no: str
    received_on: date
    supplier_name: str
    material_grade: str
    spec: str
    # 왜 걸렸는지(숫자·날짜). 금액은 넣지 않는다
    detail: str


class CheckResult(BaseModel):
    code: str
    name: str
    description: str
    # error = 기록이 서로 어긋난다, warning = 빠졌거나 확인이 필요하다
    severity: Severity
    count: int
    # 입고일 최근 먼저 최대 LOT_LIMIT개
    lots: list[CheckLot]
    truncated: bool


class GradeVariant(BaseModel):
    text: str
    lot_count: int


class GradeGroup(BaseModel):
    # 대소문자·빈칸·하이픈을 없앤 글자(묶는 기준)
    normalized: str
    variants: list[GradeVariant]


class DataQualityOut(BaseModel):
    data_kind: DataKind
    lot_count: int
    # 어느 점검에도 걸리지 않은 LOT 수
    clean_lot_count: int
    checks: list[CheckResult]
    grade_groups: list[GradeGroup]


def normalize_grade(text: str) -> str:
    return _SEPARATORS.sub("", text).upper()


CHECKS: tuple[tuple[str, str, str, Severity], ...] = (
    (
        "used_after_fail",
        "불합격 LOT 사용",
        "가장 최근 입고검사가 불합격인데 {production_order}에 사용한 LOT",
        "error",
    ),
    (
        "used_before_receipt",
        "입고 전 사용",
        "입고일보다 앞선 날짜에 사용했다고 적힌 LOT",
        "error",
    ),
    ("over_used", "입고량 초과 사용", "사용 중량의 합이 입고 중량보다 큰 LOT", "error"),
    (
        "duplicate_suspect",
        "이중 등록 의심",
        "공급처·재질·규격·입고일·중량이 모두 같은 LOT이 둘 이상",
        "warning",
    ),
    ("no_inspection", "입고검사 없음", "입고검사 기록이 없는 LOT", "warning"),
    ("no_mill_cert", "성적서 번호 없음", "성적서 번호가 비어 있는 LOT", "warning"),
)


def data_quality(db: Session, data_kind: DataKind, words: Mapping[str, str]) -> DataQualityOut:
    """words = 회사별 말(app.company.terms). 점검 설명의 {production_order} 자리를 채운다."""
    lots = db.execute(
        select(MaterialLot, Customer.customer_name)
        .join(Customer, Customer.id == MaterialLot.supplier_id)
        .order_by(MaterialLot.received_on.desc(), MaterialLot.lot_no.desc())
    ).all()
    latest: dict[int, str] = {}
    for lot_id, result in db.execute(
        select(Inspection.material_lot_id, Inspection.result)
        .where(Inspection.material_lot_id.is_not(None))
        .order_by(Inspection.inspected_at, Inspection.id)
    ):
        if lot_id is not None:
            latest[lot_id] = result
    usages: dict[int, list[Any]] = {}
    for usage in db.execute(
        select(MaterialUsage.material_lot_id, MaterialUsage.used_weight_kg, MaterialUsage.used_on)
    ):
        usages.setdefault(usage.material_lot_id, []).append(usage)
    twins: dict[tuple[Any, ...], int] = {}
    for lot, _name in lots:
        key = (lot.supplier_id, lot.material_grade, lot.spec, lot.received_on, lot.weight_kg)
        twins[key] = twins.get(key, 0) + 1

    def used_after_fail(lot: MaterialLot) -> str | None:
        count = len(usages.get(lot.id, []))
        if latest.get(lot.id) == "fail" and count:
            return f"최근 입고검사 불합격, {words['production_order']} {count}건에 사용"
        return None

    def used_before_receipt(lot: MaterialLot) -> str | None:
        days = [u.used_on for u in usages.get(lot.id, []) if u.used_on is not None]
        early = [d for d in days if d < lot.received_on]
        if early:
            return (
                f"입고일 {lot.received_on.isoformat()}, 가장 이른 사용일 {min(early).isoformat()}"
            )
        return None

    def over_used(lot: MaterialLot) -> str | None:
        weights = [u.used_weight_kg for u in usages.get(lot.id, []) if u.used_weight_kg is not None]
        used = sum(weights, Decimal(0))
        if weights and used > lot.weight_kg:
            return f"입고 {_kg(lot.weight_kg)} kg, 사용 합계 {_kg(used)} kg"
        return None

    def duplicate_suspect(lot: MaterialLot) -> str | None:
        same = twins[
            (lot.supplier_id, lot.material_grade, lot.spec, lot.received_on, lot.weight_kg)
        ]
        return f"같은 내용의 LOT {same}개" if same > 1 else None

    def no_inspection(lot: MaterialLot) -> str | None:
        return None if lot.id in latest else "입고검사 기록 없음"

    def no_mill_cert(lot: MaterialLot) -> str | None:
        return None if (lot.mill_cert_no or "").strip() else "성적서 번호 없음"

    rules: dict[str, Callable[[MaterialLot], str | None]] = {
        "used_after_fail": used_after_fail,
        "used_before_receipt": used_before_receipt,
        "over_used": over_used,
        "duplicate_suspect": duplicate_suspect,
        "no_inspection": no_inspection,
        "no_mill_cert": no_mill_cert,
    }
    flagged: set[int] = set()
    checks: list[CheckResult] = []
    for code, name, description, severity in CHECKS:
        hits: list[CheckLot] = []
        for lot, supplier_name in lots:
            detail = rules[code](lot)
            if detail is None:
                continue
            flagged.add(lot.id)
            hits.append(
                CheckLot(
                    lot_id=lot.id,
                    lot_no=lot.lot_no,
                    received_on=lot.received_on,
                    supplier_name=supplier_name,
                    material_grade=lot.material_grade,
                    spec=lot.spec,
                    detail=detail,
                )
            )
        checks.append(
            CheckResult(
                code=code,
                name=name,
                description=fill_terms(description, words),
                severity=severity,
                count=len(hits),
                lots=hits[:LOT_LIMIT],
                truncated=len(hits) > LOT_LIMIT,
            )
        )

    spellings: dict[str, dict[str, int]] = {}
    for lot, _name in lots:
        group = spellings.setdefault(normalize_grade(lot.material_grade), {})
        group[lot.material_grade] = group.get(lot.material_grade, 0) + 1
    grade_groups = [
        GradeGroup(
            normalized=normalized,
            variants=[
                GradeVariant(text=text, lot_count=count)
                for text, count in sorted(group.items(), key=lambda item: (-item[1], item[0]))
            ],
        )
        for normalized, group in sorted(spellings.items())
        if len(group) > 1
    ]
    return DataQualityOut(
        data_kind=data_kind,
        lot_count=len(lots),
        clean_lot_count=len(lots) - len(flagged),
        checks=checks,
        grade_groups=grade_groups,
    )


def _kg(value: Decimal) -> str:
    return f"{value.normalize():f}"


@router.get("/data-quality")
def get_data_quality(_: Reader, db: Db, settings: AppSettings) -> DataQualityOut:
    """입고 LOT 정합성 점검 결과와 재질 표기 표준화 후보."""
    return data_quality(db, settings.data_kind, terms(profile_for(settings)))
