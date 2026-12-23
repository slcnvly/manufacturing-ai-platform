"""기초데이터 양식 구조로 만든 synthetic(가상) 파일 생성기 (HUB-01, KD-1).

- 시트 이름·헤더·필수 표시는 app/baseline_form.py 정의를 그대로 쓴다(업로드 검증과 같은 기준).
- 코드목록 선택지는 양식의 값이다(커밋 허용 범위).
- 데이터 행은 모두 가상 값이며 회사 실데이터가 아니다.
- 개인정보 열(담당자명·연락처·이메일)과 02 사용자 시트에는 명백한 가짜 값만 넣는다
  (업로드가 이 값을 저장하지 않는지 테스트한다).
"""

import io
from copy import deepcopy
from datetime import datetime
from typing import Any

from openpyxl import Workbook

from app.baseline_form import (
    BOM_LINES,
    BOM_TEMPLATES,
    CODE_LIST_HEADER_ROW,
    CODE_LIST_SHEET,
    DATA_START_ROW,
    DRAWINGS,
    HEADER_ROW,
    LOCATIONS,
    MATERIALS,
    MODELS,
    PARTNERS,
    PROCESSES,
    QUOTE_RATES,
    QUOTES,
    SHEETS,
)

Rows = dict[str, list[dict[str, Any]]]

# 양식 코드목록 시트의 선택지(이번 범위에서 쓰는 그룹)
CODE_LISTS: dict[str, list[str]] = {
    "거래처 구분": ["공급사", "고객사", "공급사+고객사", "외주 가공"],
    "거래처 유형": [
        "최종 고객",
        "엔지니어링사",
        "원자재 공급",
        "구매품 공급(모터·감속기 등)",
        "외주 가공",
        "해외 고객",
    ],
    "위치 유형": [
        "작업장",
        "자재창고",
        "반제품 적치장",
        "출하대기장",
        "검사장",
        "사무실(설계·견적)",
        "기타",
    ],
    "단위": ["EA", "SET", "장", "본", "kg", "t", "m", "m²", "h", "%"],
    "재질": [
        "SUS304",
        "SUS304L",
        "SUS316",
        "SUS316L",
        "SS400",
        "SM490",
        "Hastelloy",
        "Titanium",
        "기타",
    ],
    "자재 형태": [
        "판재",
        "파이프",
        "플랜지",
        "피팅",
        "봉재·형강",
        "구매품(모터·감속기 등)",
        "용접재료",
        "부자재",
        "기타",
    ],
    "제품군": ["반응기", "교반기", "건조기", "기타"],
    "운영 상태": ["생산", "단종예정", "단종"],
    "BOM 부위": [
        "동체(Shell)",
        "상부 경판",
        "하부 경판",
        "노즐",
        "플랜지",
        "자켓",
        "교반축",
        "임펠러",
        "구동부(모터·감속기)",
        "맨홀",
        "지지대(Leg·Lug)",
        "기타",
    ],
    "데이터 수집 방식": [
        "관리화면 입력",
        "스마트패드 입력",
        "바코드·QR 스캔",
        "PLC·IoT 센서",
        "용접 모니터링(전류·전압)",
        "카메라(Vision)",
        "수기(사후 입력)",
        "기타",
    ],
    "단가 유형": ["자재(재질·두께)", "임률(공정)", "외주 가공", "간접비율"],
    "도면 유형": ["조립도", "부품도", "전개도", "P&ID", "기타"],
    "파일 형식": ["DWG", "DXF", "PDF", "기타"],
    "Y/N": ["Y", "N"],
}


def _d(text: str) -> datetime:
    return datetime.fromisoformat(text)


def normal_rows() -> Rows:
    """정상 가상 데이터(시트 → [헤더 → 값]). 헤더는 ★ 없는 이름.

    이름·비고는 화면에 나오므로 종류 표시를 넣지 않는다(2026-12-23 PM 결정). 거래처 이름은
    지어낸 것이고 실제 회사를 가리키지 않는다. 생성기 자료인지는 코드의 V 접두어와 행의
    data_source로 구분한다.
    """
    return {
        PARTNERS: [
            {
                "거래처 코드": "VC-001",
                "거래처명": "새솔화학(주)",
                "구분": "고객사",
                "유형": "최종 고객",
                "고객 업종": "화학",
                "담당자명": "구매팀 담당",
                "연락처": "02-0000-0000",
                "이메일": "fake@example.invalid",
            },
            {
                "거래처 코드": "VC-002",
                "거래처명": "두레철강(주)",
                "구분": "공급사",
                "유형": "원자재 공급",
            },
            {
                "거래처 코드": "VC-003",
                "거래처명": "늘품엔지니어링(주)",
                "구분": "고객사",
                "유형": "엔지니어링사",
            },
        ],
        LOCATIONS: [
            {
                "위치 코드": "VL-MAT",
                "위치명": "자재창고",
                "유형": "자재창고",
                "관련 공정": "VP-IN",
            },
            {
                "위치 코드": "VL-CUT",
                "위치명": "절단장",
                "유형": "작업장",
                "관련 공정": "VP-CUT",
            },
            {
                "위치 코드": "VL-WELD",
                "위치명": "용접장",
                "유형": "작업장",
                "관련 공정": "VP-WELD",
            },
        ],
        PROCESSES: [
            {
                "공정 코드": "VP-IN",
                "공정명": "입고",
                "공정 순서": 1,
                "작업장": "VL-MAT",
                "데이터 수집 방식": "바코드·QR 스캔",
                "스마트패드 작업지시": "N",
            },
            {
                "공정 코드": "VP-CUT",
                "공정명": "절단·포밍",
                "공정 순서": 2,
                "표준 공수(h)": 40,
                "작업장": "VL-CUT",
                "데이터 수집 방식": "PLC·IoT 센서",
            },
            {
                "공정 코드": "VP-WELD",
                "공정명": "용접",
                "공정 순서": 3,
                "표준 공수(h)": 120.5,
                "작업장": "VL-WELD",
                "데이터 수집 방식": "용접 모니터링(전류·전압)",
                "스마트패드 작업지시": "Y",
            },
            {
                "공정 코드": "VP-QC",
                "공정명": "검사",
                "공정 순서": 4,
                "데이터 수집 방식": "스마트패드 입력",
            },
        ],
        MATERIALS: [
            {
                "자재 코드": "SUS316L-PL-6T",
                "자재명": "STS316L 판재 6T",
                "재질": "SUS316L",
                "형태": "판재",
                "두께(mm)": 6,
                "규격": "1219×2438",
                "단위": "장",
                "주 공급 거래처": "VC-002",
                "Heat No. 관리": "Y",
                "안전재고": 10,
                "기본 보관위치": "VL-MAT",
            },
            {
                "자재 코드": "SUS304-PL-3T",
                "자재명": "STS304 판재 3T",
                "재질": "SUS304",
                "형태": "판재",
                "두께(mm)": 3,
                "단위": "장",
            },
            {
                "자재 코드": "SUS304-PI-50A",
                "자재명": "STS304 파이프 50A",
                "재질": "SUS304",
                "형태": "파이프",
                "규격": "50A SCH10",
                "단위": "m",
            },
            {
                "자재 코드": "VG-MOTOR-5K",
                "자재명": "감속모터 5.5kW",
                "재질": "기타",
                "형태": "구매품(모터·감속기 등)",
                "단위": "EA",
            },
        ],
        MODELS: [
            {
                "모델 코드": "VM-R1000",
                "모델명": "반응기 1,000L",
                "제품군": "반응기",
                "용량 범위": "800~1,200L",
                "설계 압력": "FV~3.5 kg/cm²G",
                "설계 온도": "-10~150℃",
                "주 재질": "SUS316L",
                "CAD 도면 분류명": "반응기_1000L",
                "운영 상태": "생산",
            },
            {
                "모델 코드": "VM-T500",
                "모델명": "저장탱크 500L",
                "제품군": "기타",
                "주 재질": "SUS304",
                "운영 상태": "생산",
            },
            {
                "모델 코드": "VM-A200",
                "모델명": "교반기 200L",
                "제품군": "교반기",
                "운영 상태": "생산",
            },
        ],
        BOM_TEMPLATES: [
            {
                "템플릿 코드": "VB-R1000",
                "모델 코드": "VM-R1000",
                "버전": 1,
                "유효 시작일": _d("2026-01-01"),
                "기준 용량": "1,000L",
            },
        ],
        BOM_LINES: [
            {
                "템플릿 코드": "VB-R1000",
                "버전": 1,
                "부위": "동체(Shell)",
                "자재 코드": "SUS316L-PL-6T",
                "기준 수량": 3,
                "단위": "장",
                "수량 산식": "π×D ÷ 판 폭",
                "주 공정": "VP-CUT",
                "객체인식 클래스": "shell",
            },
            {
                "템플릿 코드": "VB-R1000",
                "버전": 1,
                "부위": "상부 경판",
                "자재 코드": "SUS316L-PL-6T",
                "기준 수량": 1,
                "단위": "장",
                "주 공정": "VP-CUT",
                "객체인식 클래스": "head",
            },
            {
                "템플릿 코드": "VB-R1000",
                "버전": 1,
                "부위": "노즐",
                "자재 코드": "SUS304-PI-50A",
                "기준 수량": 2.5,
                "단위": "m",
                "주 공정": "VP-WELD",
                "객체인식 클래스": "nozzle",
            },
            {
                "템플릿 코드": "VB-R1000",
                "버전": 1,
                "부위": "구동부(모터·감속기)",
                "자재 코드": "VG-MOTOR-5K",
                "기준 수량": 1,
                "단위": "EA",
                "주 공정": "VP-WELD",
            },
        ],
        QUOTE_RATES: [
            {
                "단가 유형": "자재(재질·두께)",
                "대상 코드": "SUS316L-PL-6T",
                "대상명·설명": "판재 단가",
                "단가": 6500,
                "단가 단위": "원/kg",
                "유효 시작일": _d("2026-01-01"),
                "근거": "구매 단가표 기준",
            },
            {
                "단가 유형": "임률(공정)",
                "대상 코드": "VP-WELD",
                "단가": 300000,
                "단가 단위": "원/md",
                "유효 시작일": _d("2026-01-01"),
            },
            {
                "단가 유형": "자재(재질·두께)",
                "대상 코드": "SUS304-PI-50A",
                "대상명·설명": "파이프 단가",
                "단가": 45000,
                "단가 단위": "원/m",
                "유효 시작일": _d("2026-01-01"),
            },
            {
                "단가 유형": "자재(재질·두께)",
                "대상 코드": "VG-MOTOR-5K",
                "대상명·설명": "감속모터 단가",
                "단가": 2800000,
                "단가 단위": "원/EA",
                "유효 시작일": _d("2026-01-01"),
            },
            {
                "단가 유형": "임률(공정)",
                "대상 코드": "VP-CUT",
                "단가": 280000,
                "단가 단위": "원/md",
                "유효 시작일": _d("2026-01-01"),
            },
            {
                "단가 유형": "간접비율",
                "대상 코드": "일반관리비",
                "단가": 10,
                "단가 단위": "%",
                "유효 시작일": _d("2026-01-01"),
            },
        ],
        DRAWINGS: [
            {
                "도면번호": "VD-0001",
                "Rev": "rev.00",
                "수주번호": "SO-V-001",
                "모델 코드": "VM-R1000",
                "도면 유형": "조립도",
                "최신 Rev": "Y",
                "파일 형식": "DXF",
                "DWG 원본 보유": "Y",
                "파일명(도면함 기준)": "VD-0001_조립도.dxf",
            },
            {
                "도면번호": "VD-0002",
                "Rev": "rev.01",
                "모델 코드": "VM-T500",
                "도면 유형": "부품도",
                "최신 Rev": "Y",
                "파일 형식": "PDF",
                "DWG 원본 보유": "N",
            },
        ],
        QUOTES: [
            {
                "견적번호": "VQ-0001",
                "견적일": _d("2026-03-02"),
                "수주번호": "SO-V-001",
                "수주 여부": "Y",
                "고객 코드": "VC-001",
                "모델 코드": "VM-R1000",
                "도면번호": "VD-0001",
                "주 재질": "SUS316L",
                "총중량(kg)": 2350,
                "주요 치수": "Φ1,100×H1,400",
                "견적 금액(원)": 48000000,
                "실제 원가(원)": 41500000,
                "원본 파일명": "VQ-0001_견적서.xlsx",
                "비고": "원가 내역 메모",
            },
            {
                "견적번호": "VQ-0002",
                "견적일": _d("2026-05-10"),
                "고객 코드": "VC-003",
                "모델 코드": "VM-T500",
                "주 재질": "SUS304",
                "총중량(kg)": 800.5,
                "견적 금액(원)": 12000000,
            },
        ],
    }


def _write_sheet(workbook: Workbook, name: str, rows: list[dict[str, Any]], **options: Any) -> None:
    spec = next(s for s in SHEETS if s.name == name)
    ws = workbook.create_sheet(name)
    ws.cell(1, 1, spec.title)
    ws.cell(2, 1, "• 작성 전에 0_작성안내 시트를 먼저 읽어 주세요.")
    ws.cell(3, 1, "범례: ★ 필수 · 회색 자동계산(입력 금지) · 6행 작성 예시")
    renamed: dict[str, str] = options.get("rename_headers", {})
    headers = [renamed.get(c.header, c.header) for c in spec.columns]
    extra: list[str] = options.get("extra_headers", [])
    for index, (column, header) in enumerate(zip(spec.columns, headers, strict=True), start=1):
        ws.cell(HEADER_ROW, index, f"★ {header}" if column.starred else header)
        ws.cell(HEADER_ROW + 1, index, "입력 안내")
        # 6행 작성 예시(읽지 않음): 값이 형식에 맞지 않아도 오류가 나면 안 된다.
        ws.cell(HEADER_ROW + 2, index, f"예시-{index}")
    for offset, header in enumerate(extra, start=len(headers) + 1):
        ws.cell(HEADER_ROW, offset, header)
    positions = {c.header: i for i, c in enumerate(spec.columns, start=1)}
    for row_offset, row in enumerate(rows):
        row_number = DATA_START_ROW + row_offset
        for column in spec.columns:
            # 자동계산 열에는 수식을 넣는다(업로드는 읽지 않는다).
            if column.field is None and "(자동)" in column.header:
                ws.cell(row_number, positions[column.header], '=IF(A1="","","자동")')
        for header, value in row.items():
            ws.cell(row_number, positions[header], value)
    # 수식만 있는 빈 행(양식은 300행까지 수식이 미리 들어 있다)
    for column in spec.columns:
        if column.field is None and "(자동)" in column.header:
            ws.cell(DATA_START_ROW + len(rows) + 1, positions[column.header], '=IF(A1="","","")')


def workbook_bytes(
    rows: Rows | None = None,
    *,
    code_lists: dict[str, list[str]] | None = CODE_LISTS,
    with_out_of_scope_sheets: bool = True,
    sheet_options: dict[str, dict[str, Any]] | None = None,
) -> bytes:
    """가상 양식 파일(.xlsx 바이트). rows에 없는 시트는 만들지 않는다(시트 일부 업로드)."""
    data = normal_rows() if rows is None else rows
    workbook = Workbook()
    assert workbook.active is not None
    workbook.remove(workbook.active)
    if with_out_of_scope_sheets:
        guide = workbook.create_sheet("0_작성안내")
        guide.cell(2, 2, "기초데이터 양식 — 작성 안내")
        users = workbook.create_sheet("02_사용자")
        users.cell(HEADER_ROW, 1, "★ 로그인 ID")
        users.cell(HEADER_ROW, 2, "휴대전화")
        users.cell(DATA_START_ROW, 1, "fake.user")
        users.cell(DATA_START_ROW, 2, "010-0000-0000")
    for spec in SHEETS:
        if spec.name in data:
            _write_sheet(
                workbook, spec.name, data[spec.name], **(sheet_options or {}).get(spec.name, {})
            )
    if code_lists is not None:
        ws = workbook.create_sheet(CODE_LIST_SHEET)
        ws.cell(1, 1, "드롭다운 원본 목록")
        for column, (group, values) in enumerate(code_lists.items(), start=1):
            ws.cell(CODE_LIST_HEADER_ROW, column, group)
            for offset, value in enumerate(values, start=1):
                ws.cell(CODE_LIST_HEADER_ROW + offset, column, value)
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def rows_with(changes: dict[str, list[dict[str, Any]]]) -> Rows:
    """정상 데이터에서 일부 시트만 바꾼 사본."""
    data = deepcopy(normal_rows())
    data.update(changes)
    return data


def main(argv: list[str] | None = None) -> int:
    """python -m simulator.baseline write --out <파일.xlsx>: 가상 기초데이터 양식 파일."""
    import argparse
    from pathlib import Path

    parser = argparse.ArgumentParser(prog="python -m simulator.baseline")
    sub = parser.add_subparsers(dest="command", required=True)
    write = sub.add_parser("write", help="가상 양식 파일(.xlsx) 생성")
    write.add_argument("--out", required=True)
    args = parser.parse_args(argv)
    path = Path(args.out)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(workbook_bytes())
    print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
