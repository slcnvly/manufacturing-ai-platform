"""메뉴별 Agent 화면의 도구 묶음과 예시 질문 (INB-05, SHP-05, AGT-02).

통합 AI질의(AGT-01)와 같은 엔진(app.agent_runner)을 쓰되, 화면마다 쓸 수 있는 도구를 좁힌다.
- 묶음에 없는 도구는 모델에 알려 주지도, 실행하지도 않는다.
- 도구마다의 메뉴 권한 검사와 금액 권한은 그대로다(묶음은 권한을 넓히지 않는다).
- 예시 질문의 번호는 지금 DB에 있는 것에서 고른다(회사별 값을 이 파일에 적지 않는다).
  고를 자료가 없으면 그 예시는 빼고 돌려준다.
- 문서(기준서·매뉴얼) 검색은 아직 없다. 기준을 묻는 질문에는 "조회할 수 없다"고 답한다.
"""

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    Claim,
    MaterialLot,
    MaterialUsage,
    ProductionOrder,
    RagDocument,
    Shipment,
)


@dataclass(frozen=True)
class Scope:
    feature_id: str
    # 이 화면에서 질문하려면 읽기 권한이 필요한 메뉴(AGT 읽기는 공통으로 필요하다)
    menu: str
    title: str
    description: str
    tools: tuple[str, ...]


# 화면에 보여 주는, 도구가 찾아보는 것의 한 줄 설명. 도구 정의의 description은 모델이 읽는 글이라
# (인자 이름·기본값이 섞여 있다) 화면에는 이 글을 쓴다. {낱말}은 회사 프로필의 말로 바뀐다.
TOOL_LABELS: dict[str, str] = {
    "trace_material_lot": (
        "원자재 LOT 하나의 입고·입고검사와, 그 LOT을 쓴 {production_order}·출하·클레임"
    ),
    "lookup_master": "품목·거래처 기준정보(코드나 이름의 일부로 찾기)",
    "search_documents": (
        "등록된 사내 문서의 내용(기준·절차·허용값). 답에 문서번호와 절 제목을 적는다"
    ),
    "trace_lot": "제품 LOT·출하번호·수주번호 하나의 출하, 공정 실적, 검사, 쓴 원자재 LOT, 클레임",
    "search_claims": "클레임 목록(고객사, 제품 LOT, 유형, 원인 공정, 상태)",
    "summarize_claims": "클레임 집계(고객사·유형·원인 공정·월별 건수와 클레임률)",
    "list_delivery_risks": "납기가 지났거나 가까운데 아직 출하하지 않은 {production_order}",
    "get_lead_time_kpis": "리드타임과 납기 준수율",
}

SCOPES: dict[str, Scope] = {
    "INB-05": Scope(
        "INB-05",
        "INB",
        "입고 AI Agent",
        "원자재 LOT의 입고·입고검사와, 그 LOT을 쓴 {production_order}·출하·클레임(영향 범위)을 "
        "조회해 답합니다. 입고 검사 기준 같은 문서 내용은 등록된 문서에서 찾아 "
        "근거와 함께 답합니다.",
        ("trace_material_lot", "lookup_master", "search_documents"),
    ),
    "SHP-05": Scope(
        "SHP-05",
        "SHP",
        "출하 AI Agent",
        "제품 LOT·출하번호·수주번호 추적, 클레임 이력, 납기 위험이 있는 미출하 건을 "
        "조회해 답합니다. {shipping_document_examples} 같은 문서 내용은 "
        "등록된 문서에서 찾아 근거와 함께 답합니다.",
        (
            "trace_lot",
            "search_claims",
            "summarize_claims",
            "list_delivery_risks",
            "search_documents",
        ),
    ),
    "AGT-02": Scope(
        "AGT-02",
        "AGT",
        "생산/품질 분석",
        "클레임 집계(고객사·유형·원인 공정·월), 리드타임과 납기 준수율, 납기 위험 건을 "
        "조회해 답합니다.",
        ("summarize_claims", "search_claims", "get_lead_time_kpis", "list_delivery_risks"),
    ),
}


def _document_example(db: Session, doc_types: tuple[str, ...]) -> list[str]:
    """등록된 문서(최근 개정)가 있으면 그 제목으로 만든 예시 질문 하나. 없으면 빈 목록."""
    title = db.scalar(
        select(RagDocument.title)
        .where(RagDocument.is_current, RagDocument.doc_type.in_(doc_types))
        .order_by(RagDocument.doc_no)
        .limit(1)
    )
    return [] if title is None else [f"{title}에 적힌 주요 기준을 알려줘"]


def examples(
    db: Session, scope: Scope, words: dict[str, str], *, delivery_rate_visible: bool = True
) -> list[str]:
    """예시 질문. 번호가 필요한 예시는 DB에서 번호를 골라 넣는다(없으면 뺀다).

    words = 회사별 말(app.company.terms). 회사 프로필의 말로 질문을 만든다.
    """
    if scope.feature_id == "INB-05":
        lot_no = db.scalar(
            select(MaterialLot.lot_no)
            .join(MaterialUsage, MaterialUsage.material_lot_id == MaterialLot.id)
            .order_by(MaterialLot.received_on.desc(), MaterialLot.lot_no.desc())
            .limit(1)
        ) or db.scalar(select(MaterialLot.lot_no).order_by(MaterialLot.lot_no.desc()).limit(1))
        document = _document_example(db, ("inspection_standard",))
        if lot_no is None:
            return document
        return [
            f"원자재 LOT {lot_no}의 입고검사 결과와 공급처를 알려줘",
            f"원자재 LOT {lot_no}을 쓴 {words['production_order']}은 몇 건이고 "
            "그 건들에 접수된 클레임은 몇 건이야?",
            *document,
        ]
    if scope.feature_id == "SHP-05":
        questions = ["납기 위험이 있는 미출하 건이 있어?", "최근 클레임이 들어온 업체는 어디야?"]
        lot_no = db.scalar(
            select(Shipment.product_lot_no)
            .join(Claim, Claim.shipment_id == Shipment.id)
            .order_by(Claim.received_on.desc(), Claim.id.desc())
            .limit(1)
        ) or db.scalar(
            select(Shipment.product_lot_no)
            .where(Shipment.shipped_at.is_not(None))
            .order_by(Shipment.shipped_at.desc(), Shipment.id.desc())
            .limit(1)
        )
        if lot_no is not None:
            questions.insert(0, f"제품 LOT {lot_no}의 공정·검사·클레임 이력을 알려줘")
        order_no = db.scalar(
            select(ProductionOrder.order_no).order_by(ProductionOrder.id.desc()).limit(1)
        )
        if order_no is not None:
            questions.append(f"수주 {order_no}는 지금 어느 공정이고 출하됐어?")
        return questions + _document_example(db, ("shipping_standard", "claim_procedure"))
    return [
        "클레임을 원인 공정별로 나누면 각각 몇 건이야?",
        "클레임이 가장 많은 고객사는 어디고 몇 건이야?",
        "리드타임 평균과 목표를 알려줘",
        *(["납기 준수율은 몇 %야?"] if delivery_rate_visible else []),
        f"납기가 지났는데 아직 출하하지 못한 {words['production_order']}은 몇 건이야?",
    ]
