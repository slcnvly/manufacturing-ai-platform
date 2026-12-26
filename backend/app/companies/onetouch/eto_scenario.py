"""가상 데이터 시나리오(이 회사 전용): 수주 → 입고 → 공정 → 검사 → 출하 → 클레임.

값은 모두 가상이고 실제 실적이 아니다. 생성기는 simulator/eto.py.
[가정] 이 회사는 코일을 넣어 연속 공정으로 만든다(사업계획서 2·21쪽). 추적 구조는 양산형이다:
수주 1건 → 작업지시 여러 건 → 제품 LOT 여러 개(16쪽 "작업지시 및 공정 진행 데이터(Job/LOT 기반)",
사용자 결정 2026-11-29, docs/onetouch/decisions.md).

- 공정 순서와 코드는 회사 프로필의 표준 공정(계획서 21쪽, 2026-12-26 회신)이다.
- 공정별 일수는 계획서에 없어 지었다 [가정: 하루 안팎의 짧은 공정]. 납기 7일은 8쪽 성과지표
  표의 예시값(납기소요일수 7)에서 가져온 것이고 확정값이 아니다.
- 검사: 입고검사(코일 입고 때), 비전 검사(절단 뒤, 계획서 16·38쪽), 중량 검사(검사 공정, 38쪽).
- 제품은 계획서 15쪽의 제품군 이름을 그대로 쓴 가상 품목, 자재는 가상 코일 규격이다.
  이름에는 "가상"을 넣지 않는다(2026-12-23 PM 결정: 화면에 표시하지 않는다). 생성기 자료인지는
  품목 코드의 V 접두어와 행의 data_source로 구분한다.
"""

from decimal import Decimal

from simulator.eto import Scenario, Stage

SCENARIO = Scenario(
    order_to_work_order_days=Decimal(2),
    stages=(
        Stage("P10", Decimal("0.2"), inspection="incoming"),
        Stage("P20", Decimal("0.1")),
        Stage("P30", Decimal("0.4")),
        Stage("P40", Decimal("0.6")),
        Stage("P50", Decimal("0.6")),
        Stage("P60", Decimal("0.3"), inspection="vision"),
        Stage("P65", Decimal("0.2")),
        Stage("P70", Decimal("0.3"), inspection="weight"),
        Stage("P80", Decimal("0.5")),
    ),
    due_days=7,
    span_low=0.8,
    span_high=1.4,
    # 하루에 수주 2건 꼴 [가정]
    order_spacing_days=Decimal("0.5"),
    # 양산형 [가정]: 수주 1건에 작업지시 1~3건, 작업지시 1건에 제품 LOT 1~3개.
    # 수량(500~5,000, 100 단위)은 지은 값이고 단위는 정하지 않았다(계획서에 없음).
    # 제품 LOT이 여러 개인 건의 15%는 마지막 LOT이 아직 출하 전이다(부분 출하 사례).
    work_orders_max=3,
    lots_max=3,
    quantity_range=(500, 5000, 100),
    partial_ship_share=0.15,
    # 시연용(사용자 지시 2026-12-26): 넣는 날 기준으로 납기 지난 수주는 2건만 둔다.
    late_open_orders=2,
    # C형강에는 용접이 없다(2026-12-26 회신, 프로필의 PROCESS_ROUTES와 같다)
    skipped_stages=frozenset({("VP-CS", "P50")}),
    products=(
        ("VP-CH", "잔넬"),
        ("VP-TB", "T바"),
        ("VP-SQ", "각관"),
        ("VP-CS", "C형강"),
    ),
    materials=(
        ("SGCC", "COIL 1.2T x 120W"),
        ("SGCC", "COIL 1.6T x 150W"),
        ("SPCC", "COIL 1.0T x 100W"),
        ("SS400", "COIL 2.3T x 200W"),
    ),
)
