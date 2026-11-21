"""경동글로벌텍 프로필.

공정 기본값은 사업계획서 2쪽 공정도의 10개 공정이다(docs/kyungdong/decisions-for-pm.md 7번).
외주 공정은 소재 가공(003)과 버핑(006).

대응표: 기초데이터 양식 08의 공정코드 → 표준 공정. 양식 공정 행은 지우지 않는다.
대응이 없는 공정(None)은 원가 계산에서 0원으로 넘기지 않고 "빠진 입력값"으로 표시되며,
현업 확인 항목이다. 대응표는 설정값 COMPANY_PROCESS_MAP(JSON)으로 덮어쓸 수 있다.
"""

from app.company import CompanyProfile, StandardProcess

STANDARD_PROCESSES = (
    StandardProcess("001", "소재입고"),
    StandardProcess("002", "입고검사"),
    StandardProcess("003", "소재 가공", outsourced=True),
    StandardProcess("004", "가공"),
    StandardProcess("005", "제관 및 용접"),
    StandardProcess("006", "버핑", outsourced=True),
    StandardProcess("007", "조립"),
    StandardProcess("008", "수압 Test"),
    StandardProcess("009", "출하검사"),
    StandardProcess("010", "포장 및 출하"),
)

FORM_PROCESS_MAP: dict[str, str | None] = {
    # 기초데이터 양식 08의 공정코드 [가정: 이름으로 맞춘 대응, 현업 확인 필요]
    "P10": None,  # 수주·견적 — 공정도 10개에 없음(관리 업무)
    "P20": "002",  # 입고·보관 → 입고검사(소재입고 001과 한 줄로 관리되는지 확인 필요)
    "P30": None,  # 포밍 — 공정도에 없음. 경동 공정이 맞는지 확인 필요
    "P40": "005",  # 용접 → 제관 및 용접
    "P45": "008",  # 검사(치수·비파괴·수압) → 수압 Test(출하검사 009와 나뉘는지 확인 필요)
    "P50": "010",  # 포장 → 포장 및 출하
    "P60": "010",  # 보관·출하 → 포장 및 출하
    # 가상(synthetic) 양식의 공정코드(simulator/baseline.py)
    "VP-IN": "002",
    "VP-CUT": "004",
    "VP-WELD": "005",
    "VP-QC": "009",
}

PROFILE = CompanyProfile(
    code="kyungdong",
    display_name="경동글로벌텍",
    standard_processes=STANDARD_PROCESSES,
    form_process_map=FORM_PROCESS_MAP,
    legacy_real_environment="reference",
)
