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
    # 조정(사용자 지시 2026-11-22): 제조 리드타임 평균이 기준값 1,320시간, 수주출하 리드타임 평균이
    # 1,440시간 근처, 납기 준수율이 약 60%(계획서 4쪽)가 되게 흩뜨림 범위와 납기 일수를 골랐다.
    # 고정 시드·수주 80건에서 1,321시간 / 1,434시간 / 61건 중 37건(60.7%).
    span_low=0.82,
    span_high=1.08,
    due_days=59,
    # 시연용(사용자 지시 2026-12-14): 넣는 날 기준으로 진행 중인 수주 1건이 "납기 지남"(2일)으로
    # 보이게 한다. 고정 시드·수주 80건에서 납기 지남 1건, 납기 임박(7일 안) 1건, 진행 중 16건,
    # 시작 전 1건이다. 출하가 끝난 건은 그대로라 위의 리드타임·납기 준수율 조정값은 달라지지 않는다.
    late_open_orders=1,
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
