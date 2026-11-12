"""원터치 데이터 요청 템플릿 필드 정의 (CAD·수주·BOM·견적서).

- 수주: 헤더·필수 여부·시트 이름을 HUB-01 업로드 검증의 상수(app.order_excel.COLUMNS,
  PREFERRED_SHEET_NAME)에서 가져온다. 템플릿과 업로드 기능이 어긋나지 않게 하기 위함이다.
- CAD·BOM·견적서: 업로드 기능이 아직 없으므로 모든 헤더에 [가정]을 붙인다(업로드 기능 개발 시 확정).
- 예시 행은 모두 synthetic(가상)이며 실제 원터치 데이터가 아니다.
"""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any

from app.order_excel import COLUMNS, PREFERRED_SHEET_NAME
from simulator.orders import normal_rows

ASSUMED_MARK = "[가정]"


@dataclass(frozen=True)
class FieldSpec:
    header: str
    required: bool
    dtype: str
    unit: str
    # 식별자·연결 키 설명. 없으면 "-"
    key: str
    relation: str
    example: str
    # 누락 시 기능 영향
    impact: str
    # 원터치에 확인할 업무 규칙
    rule: str
    # [가정] 또는 [확인]
    mark: str
    # 텍스트 서식(@)을 지정할 코드 열인지
    is_code: bool = False


@dataclass(frozen=True)
class DatasetSpec:
    key: str
    title: str
    file_name: str
    input_sheet: str
    # 업로드 기능이 있어 헤더가 코드 상수와 일치해야 하는지(수주만 True)
    upload_ready: bool
    purpose: str
    fields: tuple[FieldSpec, ...]
    examples: tuple[tuple[Any, ...], ...]

    def headers(self) -> list[str]:
        """입력 시트 헤더. 업로드 기능이 없는 데이터는 모든 헤더에 [가정]을 붙인다."""
        if self.upload_ready:
            return [f.header for f in self.fields]
        return [f"{f.header} {ASSUMED_MARK}" for f in self.fields]


# ---------------------------------------------------------------- 수주 (HUB-01과 같은 헤더)

_KIND_TYPES = {
    "code": "텍스트(코드)",
    "text": "텍스트",
    "int": "정수",
    "decimal": "숫자(소수 가능)",
    "date": "날짜(엑셀 날짜 또는 YYYY-MM-DD)",
}

# 헤더 → (단위, 연결 키, 관계, 예시, 누락 시 영향, 확인할 업무 규칙, 표시)
ORDER_NOTES: dict[str, tuple[str, str, str, str, str, str, str]] = {
    "수주번호": (
        "-",
        "수주번호(업무 키 일부)",
        "견적서·출하의 수주번호와 연결",
        "SO-2610-00001",
        "수주를 식별할 수 없어 업로드 불가",
        "번호 체계, 수정 수주 시 번호 유지 여부",
        "[확인]",
    ),
    "행번호": (
        "-",
        "(수주번호, 행번호) = 업무 키",
        "한 수주의 품목 라인",
        "1",
        "라인 구분 불가, 업로드 불가",
        "한 수주에 여러 품목 라인이 있는지, 라인 번호가 따로 있는지",
        "[확인]",
    ),
    "수주일자": (
        "-",
        "-",
        "-",
        "2026-10-15",
        "기간 조회·납기 분석 불가",
        "수주일 기준(접수일/계약일)",
        "[확인]",
    ),
    "거래처코드": (
        "-",
        "거래처코드",
        "거래처 기준정보(MST-03)",
        "0071",
        "거래처별 조회·클레임 분석 불가",
        "코드 체계, 앞자리 0 사용 여부",
        "[확인]",
    ),
    "품목코드": (
        "-",
        "품목코드",
        "품목 기준정보(MST-03), BOM 부모 품목코드",
        "ITM-0003",
        "품목별 조회, BOM·견적 연결 불가",
        "코드 체계, 재질·규격이 코드에 포함되는지",
        "[확인]",
    ),
    "수량": (
        "단위 열",
        "-",
        "-",
        "1250.5",
        "업로드 불가",
        "소수 자릿수, 단위별 수량 의미(kg·EA 등)",
        "[확인]",
    ),
    "단위": (
        "-",
        "-",
        "품목 기본 단위와 같아야 함(V0.5)",
        "KG",
        "비어 있으면 품목 기본 단위 사용",
        "단위 체계, 단위 환산 규칙",
        "[가정]",
    ),
    "단가": (
        "원 [가정]",
        "-",
        "-",
        "1250",
        "매출·견적 정확도 비교(PERF-02) 불가",
        "통화, 부가세 포함 여부, 금액 열 유무, 할인·반올림",
        "[확인]",
    ),
    "납기일": (
        "-",
        "-",
        "-",
        "2026-11-05",
        "납기 예측(QTE-03, PERF-04) 학습 불가",
        "약속 납기와 실제 출하일 구분",
        "[확인]",
    ),
    "도면번호": (
        "-",
        "도면번호",
        "CAD 도면 목록의 도면번호",
        "DWG-0123",
        "수주와 도면 연결 불가 → 도면 기반 견적 학습 불가",
        "수주에 도면번호가 기록되는지",
        "[확인]",
    ),
    "견적번호": (
        "-",
        "견적번호",
        "견적서의 견적번호",
        "QT-00001",
        "견적 대비 수주 결과(수주 성공 여부·단가) 분석 불가",
        "수주와 견적서를 무엇으로 연결하는지",
        "[확인]",
    ),
    "비고": ("-", "-", "-", "가상 데이터", "영향 없음", "-", "[가정]"),
}


def _order_fields() -> tuple[FieldSpec, ...]:
    fields = []
    for column in COLUMNS:
        unit, key, relation, example, impact, rule, mark = ORDER_NOTES[column.header]
        fields.append(
            FieldSpec(
                header=column.header,
                required=column.required,
                dtype=_KIND_TYPES[column.kind]
                + (f", 최대 {column.max_length}자" if column.max_length else ""),
                unit=unit,
                key=key,
                relation=relation,
                example=example,
                impact=impact,
                rule=rule,
                mark=mark,
                is_code=column.kind == "code",
            )
        )
    return tuple(fields)


ORDERS = DatasetSpec(
    key="orders",
    title="수주",
    file_name="원터치_데이터요청_수주.xlsx",
    input_sheet=PREFERRED_SHEET_NAME,
    upload_ready=True,
    purpose="HUB-01 수주 업로드, HUB-02 조회, 견적 정확도·납기 예측의 정답 데이터",
    fields=_order_fields(),
    examples=tuple(tuple(row) for row in normal_rows(3)),
)


# ---------------------------------------------------------------- BOM


def _f(
    header: str,
    required: bool,
    dtype: str,
    unit: str,
    key: str,
    relation: str,
    example: str,
    impact: str,
    rule: str,
    *,
    code: bool = False,
    mark: str = ASSUMED_MARK,
) -> FieldSpec:
    return FieldSpec(
        header, required, dtype, unit, key, relation, example, impact, rule, mark, code
    )


BOM = DatasetSpec(
    key="bom",
    title="BOM",
    file_name="원터치_데이터요청_BOM.xlsx",
    input_sheet="BOM",
    upload_ready=False,
    purpose="QTE-04 BOM 자동생성 규칙과 정확도 측정(PERF-03), 견적 재료비 계산의 근거",
    fields=(
        _f(
            "부모품목코드",
            True,
            "텍스트(코드)",
            "-",
            "품목코드",
            "수주·견적의 품목코드",
            "ITM-0005",
            "BOM 구성 불가",
            "완제품·반제품 코드 체계",
            code=True,
        ),
        _f(
            "BOM버전",
            False,
            "텍스트",
            "-",
            "(부모품목코드, BOM버전)",
            "도면 리비전",
            "A",
            "설계 변경 이력 구분 불가",
            "BOM 버전·유효일자 관리 방식",
        ),
        _f(
            "순번",
            True,
            "정수",
            "-",
            "(부모품목코드, BOM버전, 순번)",
            "-",
            "10",
            "자식 품목 순서·중복 구분 불가",
            "순번 체계",
        ),
        _f(
            "자식품목코드",
            True,
            "텍스트(코드)",
            "-",
            "품목코드",
            "원자재·부품 품목",
            "ITM-0001",
            "BOM 구성 불가",
            "원자재(코일)도 품목코드로 관리하는지",
            code=True,
        ),
        _f(
            "소요량",
            True,
            "숫자(소수 가능)",
            "단위 열",
            "-",
            "-",
            "12.5",
            "재료비 계산·BOM 정확도 측정 불가",
            "부모 1단위당 소요량인지, 소수 자릿수",
        ),
        _f(
            "단위",
            True,
            "텍스트",
            "-",
            "-",
            "자식 품목 기본 단위",
            "KG",
            "소요량 해석 불가",
            "단위 체계, 환산 규칙",
        ),
        _f(
            "스크랩률",
            False,
            "숫자(%)",
            "%",
            "-",
            "-",
            "3",
            "재료비 과소 추정",
            "손실률을 BOM에 두는지, 공정에 두는지",
        ),
        _f(
            "재질",
            False,
            "텍스트",
            "-",
            "-",
            "-",
            "SPCC",
            "재질별 단가·규칙 적용 불가",
            "재질 코드 체계",
        ),
        _f(
            "두께",
            False,
            "숫자",
            "mm",
            "-",
            "-",
            "1.2",
            "판금 규칙(두께별 공정) 적용 불가",
            "규격 표기 방식(두께×폭×길이)",
        ),
        _f(
            "규격",
            False,
            "텍스트",
            "-",
            "-",
            "-",
            "1.2T×1219×2438",
            "자재 규격 확인 불가",
            "규격 표기 방식",
        ),
        _f(
            "도면번호",
            False,
            "텍스트(코드)",
            "-",
            "도면번호",
            "CAD 도면 목록",
            "DWG-0123",
            "도면→BOM 자동생성 정확도(PERF-03) 측정 불가",
            "BOM이 도면 단위로 관리되는지",
            code=True,
        ),
        _f("비고", False, "텍스트", "-", "-", "-", "가상 데이터", "영향 없음", "-"),
    ),
    examples=(
        (
            "ITM-0005",
            "A",
            10,
            "ITM-0001",
            Decimal("12.5"),
            "KG",
            Decimal("3"),
            "SPCC",
            Decimal("1.2"),
            "1.2T×1219×2438",
            "DWG-0123",
            "가상 데이터",
        ),
        (
            "ITM-0005",
            "A",
            20,
            "ITM-0003",
            Decimal("4"),
            "EA",
            None,
            None,
            None,
            None,
            "DWG-0123",
            "가상 데이터",
        ),
    ),
)


# ---------------------------------------------------------------- 견적서

QUOTES = DatasetSpec(
    key="quotes",
    title="견적서",
    file_name="원터치_데이터요청_견적서.xlsx",
    input_sheet="견적",
    upload_ready=False,
    purpose="QTE-03 견적자동산출 기준선·QTE-05 ML 학습·QTE-06 영향요인 분석·PERF-02 견적 정확도",
    fields=(
        _f(
            "견적번호",
            True,
            "텍스트(코드)",
            "-",
            "(견적번호, 행번호)",
            "수주의 견적번호",
            "QT-00001",
            "견적 식별 불가",
            "견적번호 체계, 재견적 시 번호",
            code=True,
        ),
        _f(
            "행번호",
            True,
            "정수",
            "-",
            "(견적번호, 행번호)",
            "-",
            "1",
            "라인 구분 불가",
            "견적서에 품목 라인이 여러 개인지",
        ),
        _f(
            "견적일자",
            True,
            "날짜",
            "-",
            "-",
            "-",
            "2026-10-01",
            "시점별 단가 변동 분석 불가",
            "견적일 기준",
        ),
        _f(
            "리비전",
            False,
            "텍스트",
            "-",
            "-",
            "같은 견적번호의 재견적",
            "0",
            "최종 견적 구분 불가",
            "재견적 관리 방식",
        ),
        _f(
            "거래처코드",
            True,
            "텍스트(코드)",
            "-",
            "거래처코드",
            "거래처 기준정보",
            "0071",
            "거래처별 단가 분석 불가",
            "코드 체계",
            code=True,
        ),
        _f(
            "품목코드",
            False,
            "텍스트(코드)",
            "-",
            "품목코드",
            "수주·BOM 품목코드",
            "ITM-0005",
            "BOM·수주와 연결 불가",
            "신규 품목은 견적 시점에 코드가 있는지",
            code=True,
        ),
        _f(
            "도면번호",
            True,
            "텍스트(코드)",
            "-",
            "도면번호",
            "CAD 도면 목록",
            "DWG-0123",
            "도면 특징 → 견적 학습(QTE-05) 불가(핵심 연결 키)",
            "견적서에 도면번호가 기록되는지",
            code=True,
        ),
        _f(
            "수량",
            True,
            "숫자(소수 가능)",
            "단위 열",
            "-",
            "-",
            "100",
            "수량별 단가(규모의 경제) 분석 불가",
            "견적 수량 의미",
        ),
        _f("단위", True, "텍스트", "-", "-", "-", "EA", "수량 해석 불가", "단위 체계"),
        _f(
            "재료비",
            False,
            "숫자",
            "원",
            "-",
            "-",
            "4500",
            "원가 구성 학습·설명(QTE-06) 불가",
            "원가 항목 구성(재료비·가공비·관리비·이윤)",
        ),
        _f(
            "가공비",
            False,
            "숫자",
            "원",
            "-",
            "-",
            "3200",
            "원가 구성 학습·설명(QTE-06) 불가",
            "공정별 가공비 산정 방식",
        ),
        _f(
            "기타비용",
            False,
            "숫자",
            "원",
            "-",
            "-",
            "800",
            "원가 구성 학습 불완전",
            "운송·포장·금형비 포함 여부",
        ),
        _f(
            "견적단가",
            True,
            "숫자",
            "원",
            "-",
            "-",
            "8500",
            "견적 학습·정확도 측정 불가(정답 값)",
            "통화, 부가세 포함 여부, 반올림",
        ),
        _f(
            "견적납기일수",
            False,
            "정수",
            "일",
            "-",
            "-",
            "21",
            "납기 예측(QTE-03) 학습 불가",
            "영업일/달력일 기준",
        ),
        _f(
            "수주번호",
            False,
            "텍스트(코드)",
            "-",
            "수주번호",
            "수주 데이터",
            "SO-2610-00001",
            "견적→수주 성공 여부·최종 단가 비교 불가",
            "수주된 견적을 어떻게 표시하는지",
            code=True,
        ),
        _f("비고", False, "텍스트", "-", "-", "-", "가상 데이터", "영향 없음", "-"),
    ),
    examples=(
        (
            "QT-00001",
            1,
            date(2026, 10, 1),
            "0",
            "0071",
            "ITM-0005",
            "DWG-0123",
            Decimal("100"),
            "EA",
            Decimal("4500"),
            Decimal("3200"),
            Decimal("800"),
            Decimal("8500"),
            21,
            "SO-2610-00001",
            "가상 데이터",
        ),
    ),
)


# ---------------------------------------------------------------- CAD 도면 목록

CAD = DatasetSpec(
    key="cad",
    title="CAD 도면",
    file_name="원터치_데이터요청_CAD도면목록.xlsx",
    input_sheet="도면목록",
    upload_ready=False,
    purpose=(
        "QTE-01 CAD 도면 분석·QTE-02 객체 인식 검토·PERF-01 인식률, 견적 학습의 입력(도면 특징)"
    ),
    fields=(
        _f(
            "도면번호",
            True,
            "텍스트(코드)",
            "-",
            "도면번호",
            "견적서·수주·BOM의 도면번호",
            "DWG-0123",
            "도면과 견적·수주를 연결할 수 없음(견적 학습 불가)",
            "도면번호 체계",
            code=True,
        ),
        _f(
            "리비전",
            False,
            "텍스트",
            "-",
            "(도면번호, 리비전)",
            "-",
            "B",
            "어느 도면 버전으로 견적했는지 불명",
            "리비전 표기 방식",
        ),
        _f(
            "파일명",
            True,
            "텍스트",
            "-",
            "-",
            "함께 보내는 도면 파일",
            "DWG-0123_B.dwg",
            "목록과 파일을 맞출 수 없음",
            "파일명 규칙(도면번호_리비전.확장자 권장)",
            code=True,
        ),
        _f(
            "파일형식",
            True,
            "텍스트(DWG/DXF/PDF)",
            "-",
            "-",
            "-",
            "DWG",
            "변환 경로 선택 불가",
            "주로 쓰는 형식, PDF만 있는 도면 비율",
        ),
        _f(
            "AutoCAD저장버전",
            False,
            "텍스트",
            "-",
            "-",
            "-",
            "AutoCAD 2018",
            "2013 이후 형식 변환 검증 불가(T1 미검증 범위)",
            "저장 버전(예: 2013, 2018)",
        ),
        _f(
            "도면단위",
            True,
            "텍스트(mm/inch)",
            "-",
            "-",
            "-",
            "mm",
            "치수 해석 오류(T1 자료 83.5%가 파일 단위 미설정)",
            "도면 단위가 항상 mm인지",
        ),
        _f(
            "품목코드",
            False,
            "텍스트(코드)",
            "-",
            "품목코드",
            "수주·BOM 품목코드",
            "ITM-0005",
            "도면→품목·BOM 연결 불가",
            "도면과 품목이 1:1인지",
            code=True,
        ),
        _f(
            "견적번호",
            False,
            "텍스트(코드)",
            "-",
            "견적번호",
            "견적서",
            "QT-00001",
            "도면별 견적 정답 연결 불가",
            "도면 1장에 견적이 여러 건인지",
            code=True,
        ),
        _f(
            "수주번호",
            False,
            "텍스트(코드)",
            "-",
            "수주번호",
            "수주 데이터",
            "SO-2610-00001",
            "수주된 도면 구분 불가",
            "-",
            code=True,
        ),
        _f("작성일", False, "날짜", "-", "-", "-", "2026-09-20", "시점 분석 불가", "-"),
        _f("비고", False, "텍스트", "-", "-", "-", "가상 데이터", "영향 없음", "-"),
    ),
    examples=(
        (
            "DWG-0123",
            "B",
            "DWG-0123_B.dwg",
            "DWG",
            "AutoCAD 2018",
            "mm",
            "ITM-0005",
            "QT-00001",
            "SO-2610-00001",
            date(2026, 9, 20),
            "가상 데이터",
        ),
    ),
)


# ---------------------------------------------------------------- 공정 (QTE-03 임률·외주 가공)

PROCESSES = DatasetSpec(
    key="processes",
    title="공정",
    file_name="원터치_데이터요청_공정.xlsx",
    input_sheet="공정",
    upload_ready=False,
    purpose=(
        "QTE-03 규칙 원가의 임률 × 공수와 외주 가공비 구분. "
        "외주 여부를 공정코드와 같은 행에서 받는다"
    ),
    fields=(
        _f(
            "공정코드",
            True,
            "텍스트(코드)",
            "-",
            "공정코드",
            "BOM·견적 단가 기준의 공정",
            "P-WELD",
            "공정별 임률·외주 단가를 연결할 수 없음",
            "공정코드 체계",
            code=True,
        ),
        _f("공정명", True, "텍스트", "-", "-", "-", "용접", "화면 표시 불가", "공정 이름"),
        _f(
            "공정순서",
            False,
            "정수",
            "-",
            "-",
            "-",
            "3",
            "원가·공정 표시 순서 불명",
            "공정 순서 관리 여부",
        ),
        _f(
            "표준공수",
            False,
            "숫자(소수 가능)",
            "h",
            "-",
            "-",
            "120.5",
            "임률 × 공수 원가 계산 불가(빠진 입력값)",
            "제품 크기와 관계없는 고정 공수인지",
        ),
        _f(
            "외주 여부",
            True,
            "Y/N",
            "-",
            "-",
            "Y면 외주 가공 단가로 계산",
            "N",
            "외주 공정 원가가 경고 없이 빠지거나 임률로 잘못 계산됨",
            "같은 공정이 제품에 따라 외주·자체로 바뀌는지",
        ),
        _f(
            "외주처코드",
            False,
            "텍스트(코드)",
            "-",
            "거래처코드",
            "거래처(외주 가공처)",
            "C-0105",
            "외주처별 단가 구분 불가",
            "외주처가 공정마다 정해져 있는지",
            code=True,
        ),
        _f("비고", False, "텍스트", "-", "-", "-", "가상 데이터", "영향 없음", "-"),
    ),
    examples=(
        ("P-CUT", "절단", 1, Decimal("40"), "N", None, "가상 데이터"),
        ("P-WELD", "용접", 2, Decimal("120.5"), "N", None, "가상 데이터"),
        ("P-PAINT", "도장", 3, None, "Y", "C-0105", "가상 데이터"),
    ),
)


DATASETS: tuple[DatasetSpec, ...] = (CAD, ORDERS, BOM, QUOTES, PROCESSES)
