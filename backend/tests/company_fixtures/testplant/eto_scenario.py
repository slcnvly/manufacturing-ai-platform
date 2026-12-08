"""테스트 전용 회사의 가상 생산 시나리오: 수주 → 입고 → 공정 → 검사 → 출하 → 클레임.

값은 모두 지어낸 것이다(어느 회사의 계획 값도 아니다). 수주 1건 = 제작 1건 = 제품 LOT 1개이고,
공정 10개 가운데 검사 3번(자재 검사, 기능 시험, 마지막 검사)이 있다. 생성기는 simulator/eto.py.
"""

from decimal import Decimal

from simulator.eto import Scenario, Stage

SCENARIO = Scenario(
    order_to_work_order_days=Decimal(4),
    stages=(
        Stage("001", Decimal("0.5")),
        Stage("002", Decimal(1), inspection="incoming"),
        Stage("003", Decimal(6)),
        Stage("004", Decimal(8)),
        Stage("005", Decimal(12)),
        Stage("006", Decimal(5)),
        Stage("007", Decimal(4)),
        Stage("008", Decimal(2), inspection="function"),
        Stage("009", Decimal(2), inspection="final"),
        Stage("010", Decimal(1)),
    ),
    # 고정 시드·수주 80건에서 제조 평균 1,034시간 / 수주출하 평균 1,129시간 / 납기 준수 약 60%가
    # 되게 고른 값이다(프로필의 기준값 1,040 / 1,135시간과 맞춘다).
    span_low=0.79,
    span_high=1.25,
    due_days=47,
    products=(
        ("TP-A", "시험 제품 가"),
        ("TP-B", "시험 제품 나"),
        ("TP-C", "시험 제품 다"),
        ("TP-D", "시험 제품 라"),
    ),
    materials=(
        ("TM-1", "시험 판재 6T"),
        ("TM-2", "시험 판재 8T"),
        ("TM-1", "시험 관재 50A"),
        ("TM-3", "시험 판재 12T"),
    ),
)
