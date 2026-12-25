"""현장 도면에서 뽑은 부재 줄 → 부재 목록 초안 (QTE-01, QTE-02).

도면 하나의 부재 줄은 추출 단계가 cad_extractions.member_lines 에 남긴다(회사 규칙 모듈이 뽑는다).
여기서는 한 현장의 도면들을 모아 초안 한 판을 만든다.

- 쓰는 도면: 고객 원본(original)이 있으면 원본만, 없으면 작업본(work_copy).
- 한 도면 안에서 규격·길이가 같은 줄은 수량을 더한다. 도면이 여럿이고 규격·길이가 같으면
  파일 날짜가 늦은 도면의 줄을 쓴다(개정 도면이 앞의 것을 대신한다).
- 줄의 규격은 도면에 적힌 그대로다. 견적 규격으로 바꾸는 것(대응표)은 견적과 화면이 한다.
- 기준정보에 없는 규격은 단중 없이 더한다(견적에서 "빠진 입력값"으로 드러난다).
- 사람이 손대지 않은 규칙 초안이 있으면 그 줄을 바꾸고, 손댔거나 확정했으면 새 판을 만든다.
"""

from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit import AuditContext, record_audit
from app.config import Settings
from app.models import (
    CadExtraction,
    CadFile,
    MemberList,
    MemberListLine,
    MemberSpec,
    Site,
    SiteDrawing,
)

SHAPE_PREFIX = {"square_tube": "SQ", "c_channel": "C"}
MAX_DRAFT_LINES = 500


def _spec_code(shape: str, height: Decimal, width: Decimal, thickness: Decimal) -> str:
    return f"{SHAPE_PREFIX[shape]}-{height.normalize():f}x{width.normalize():f}x{thickness:f}"


def _spec_id(
    db: Session, kind: str, key: tuple[str, Decimal, Decimal, Decimal], actor: int, added: list[str]
) -> int:
    shape, height, width, thickness = key
    found = db.scalar(
        select(MemberSpec.id)
        .where(
            MemberSpec.data_source == kind,
            MemberSpec.shape == shape,
            MemberSpec.height == height,
            MemberSpec.width == width,
            MemberSpec.thickness == thickness,
        )
        .order_by(MemberSpec.is_active.desc(), MemberSpec.id)
        .limit(1)
    )
    if found is not None:
        return found
    code = _spec_code(shape, height, width, thickness)
    if db.scalar(select(MemberSpec.id).where(MemberSpec.spec_code == code)) is not None:
        code = f"{code}-도면"
    row = MemberSpec(
        spec_code=code,
        shape=shape,
        height=height,
        width=width,
        thickness=thickness,
        data_source=kind,
        created_by=actor,
    )
    db.add(row)
    db.flush()
    added.append(code)
    return row.id


def merge_lines(
    drawings: list[tuple[SiteDrawing, CadFile, list[Any] | None]],
) -> tuple[dict[tuple[Any, ...], dict[str, Any]], int]:
    """(종류, 높이, 폭, 두께, 길이) → 줄. 종류를 알 수 없는 줄 수를 함께 돌려준다.

    인식 방식 비교(app.qte_site_autodesk_api)도 두 방식의 줄을 이 함수로 똑같이 합친다.
    """
    merged: dict[tuple[Any, ...], dict[str, Any]] = {}
    unknown = 0
    ordered = sorted(drawings, key=lambda d: (d[0].file_date or date.min, d[0].id))
    for _, cad_file, lines in ordered:
        per: dict[tuple[Any, ...], dict[str, Any]] = {}
        for raw in lines or []:
            if raw["shape"] not in SHAPE_PREFIX:
                unknown += 1
                continue
            key = (
                raw["shape"],
                Decimal(str(raw["height"])),
                Decimal(str(raw["width"])),
                Decimal(str(raw["thickness"])),
                Decimal(str(raw["length_mm"])),
            )
            line = per.get(key)
            if line is None:
                per[key] = {
                    "quantity": Decimal(str(raw["quantity"])),
                    "origin": raw["origin"],
                    "rule": raw["rule"],
                    "mark": raw.get("mark") or "",
                    "cad_file_id": cad_file.id,
                    "file_name": cad_file.file_name,
                }
            else:
                line["quantity"] += Decimal(str(raw["quantity"]))
        merged.update(per)
    return merged, unknown


def rebuild_draft(db: Session, settings: Settings, site: Site, actor: int) -> MemberList | None:
    """현장의 규칙 초안을 다시 만든다. 뽑힌 부재 줄이 하나도 없으면 None(목록을 만들지 않는다).

    commit은 부르는 쪽이 한다.
    """
    kind = settings.data_kind
    rows = db.execute(
        select(SiteDrawing, CadFile, CadExtraction)
        .join(CadFile, CadFile.id == SiteDrawing.cad_file_id)
        .join(CadExtraction, CadExtraction.file_id == CadFile.id)
        .where(SiteDrawing.site_id == site.id, CadExtraction.member_lines.is_not(None))
    ).all()
    drawings = [(d, f, e) for d, f, e in rows]
    originals = [d for d in drawings if d[0].kind == "original"]
    inputs = originals or drawings
    merged, unknown = merge_lines([(d, f, e.member_lines) for d, f, e in inputs])
    if not merged:
        return None
    notes: list[str] = []
    if originals:
        notes.append(f"고객 원본 도면 {len(originals)}개로 만들었습니다.")
        if len(drawings) > len(originals):
            notes.append(f"작업본 {len(drawings) - len(originals)}개는 쓰지 않았습니다.")
    else:
        notes.append(f"고객 원본이 없어 작업본 {len(drawings)}개로 만들었습니다.")
    if unknown:
        notes.append(f"종류(각관·형강)를 알 수 없는 규격의 줄 {unknown}개를 뺐습니다.")
    keys = sorted(merged, key=lambda k: (merged[k]["file_name"], k[0], k[1], k[2], k[3], -k[4]))
    if len(keys) > MAX_DRAFT_LINES:
        notes.append(f"줄이 많아 앞의 {MAX_DRAFT_LINES}개만 담았습니다(전체 {len(keys)}개).")
        keys = keys[:MAX_DRAFT_LINES]
    added: list[str] = []
    spec_ids = {k[:4]: _spec_id(db, kind, k[:4], actor, added) for k in keys}
    if added:
        notes.append(
            f"기준정보에 없던 규격 {len(added)}개를 단중 없이 더했습니다: " + ", ".join(added[:10])
        )
    versions = {e.member_rule_version for _, _, e in inputs if e.member_rule_version}

    # 사람이 손대지 않은(edited_at 없음) 가장 최근의 규칙 초안만 다시 쓴다
    target = db.scalar(
        select(MemberList)
        .where(
            MemberList.site_id == site.id,
            MemberList.source == "rule",
            MemberList.status == "draft",
            MemberList.edited_at.is_(None),
        )
        .order_by(MemberList.id.desc())
        .limit(1)
        .with_for_update()
    )
    if target is None:
        target = MemberList(site_id=site.id, source="rule", data_source=kind, created_by=actor)
        db.add(target)
        db.flush()
    else:
        for old in db.scalars(select(MemberListLine).where(MemberListLine.list_id == target.id)):
            db.delete(old)
        db.flush()
    target.rule_version = ",".join(sorted(versions)) or None
    target.notes = notes
    for number, key in enumerate(keys, start=1):
        line = merged[key]
        db.add(
            MemberListLine(
                list_id=target.id,
                line_no=number,
                name=line["mark"] or f"부재 {number}",
                spec_id=spec_ids[key[:4]],
                length_mm=key[4],
                quantity=line["quantity"],
                basis=f"{line['file_name'][:150]} · 규칙 {line['rule']}",
                origin=line["origin"],
                cad_file_id=line["cad_file_id"],
            )
        )
    db.flush()
    record_audit(
        db,
        AuditContext.for_cli(),
        action="member_list.drafted",
        target_type="member_list",
        target_id=target.id,
        actor_user_id=actor,
        after={
            "site_no": site.site_no,
            "rule_version": target.rule_version,
            "line_count": len(keys),
            "drawing_count": len(inputs),
            "specs_added": len(added),
        },
    )
    return target


def refresh_for_file(db: Session, settings: Settings, file_id: int) -> None:
    """도면 처리가 끝났을 때: 그 도면이 붙은 현장마다 초안을 다시 만든다."""
    for drawing in db.scalars(select(SiteDrawing).where(SiteDrawing.cad_file_id == file_id)):
        site = db.get(Site, drawing.site_id)
        assert site is not None
        rebuild_draft(db, settings, site, drawing.created_by)
