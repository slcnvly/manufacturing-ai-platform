"""가상 데이터 시나리오(이 회사 전용): 수주 → 입고 → 공정 → 검사 → 출하 → 클레임.

값은 모두 가상이다. 공정별 일수는 사업계획서 11쪽의 "기존" 단계별 일수를 중심으로 흩뜨린다
(제조 약 55일, 수주출하 약 60일 근처). 생성기는 simulator/eto.py.
"""

from decimal import Decimal

from simulator.eto import Scenario, Stage

SCENARIO = Scenario(
    # 수주 확정 → 작업지시 확정(생산 계획 2일 + 자재 입고 대기 3일, 계획서 12쪽)
    order_to_work_order_days=Decimal(5),
    stages=(
        Stage("001", Decimal("0.2")),
        Stage("002", Decimal("0.5"), inspection="incoming"),
        Stage("003", Decimal("9.5")),
        Stage("004", Decimal(10)),
        Stage("005", Decimal(20)),
        Stage("006", Decimal(7)),
        Stage("007", Decimal(3)),
        Stage("008", Decimal(2), inspection="hydro"),
        Stage("009", Decimal(3), inspection="outgoing"),
        Stage("010", Decimal(1)),
    ),
    due_days=62,
    products=(
        ("VT-MIX", "가상 믹싱 탱크"),
        ("VT-STO", "가상 저장 탱크"),
        ("VT-RX", "가상 반응기"),
        ("VT-FIL", "가상 여과기"),
    ),
    materials=(
        ("STS304", "PLATE 6T x 1524 x 3048"),
        ("STS316L", "PLATE 8T x 1524 x 6096"),
        ("STS304", "PIPE 50A SCH10S"),
        ("SS400", "PLATE 12T x 2438 x 6096"),
    ),
)
