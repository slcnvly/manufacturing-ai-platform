"""가상 데이터 시나리오(이 회사 전용): 수주 → 입고 → 공정 → 검사 → 출하 → 클레임.

값은 모두 가상이고 실제 실적이 아니다. 생성기는 simulator/eto.py(수주 1건 = 만드는 일 1건).
[가정] 이 회사는 코일을 넣어 연속 공정으로 만든다(사업계획서 2·21쪽). 한 수주에 여러 LOT·수량을
다루는 구조는 아직 없어, 지금은 수주 1건을 작업지시 1건으로 단순하게 만든다
(docs/onetouch/decisions.md).

- 공정 순서와 코드는 회사 프로필의 표준 공정(계획서 21쪽)이다.
- 공정별 일수는 계획서에 없어 지었다 [가정: 하루 안팎의 짧은 공정]. 납기 7일은 8쪽 성과지표
  표의 예시값(납기소요일수 7)에서 가져온 것이고 확정값이 아니다.
- 검사: 입고검사(코일 입고 때), 비전 검사(절단 뒤, 계획서 16·38쪽), 중량 검사(검사 공정, 38쪽).
- 제품은 계획서 15쪽의 제품군 이름을 붙인 가상 품목, 자재는 가상 코일 규격이다.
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
        Stage("P70", Decimal("0.3"), inspection="weight"),
        Stage("P80", Decimal("0.5")),
    ),
    due_days=7,
    span_low=0.8,
    span_high=1.4,
    # 하루에 수주 2건 꼴 [가정]
    order_spacing_days=Decimal("0.5"),
    products=(
        ("VP-CH", "가상 잔넬"),
        ("VP-TB", "가상 T바"),
        ("VP-SQ", "가상 각관"),
        ("VP-CS", "가상 C형강"),
    ),
    materials=(
        ("SGCC", "COIL 1.2T x 120W"),
        ("SGCC", "COIL 1.6T x 150W"),
        ("SPCC", "COIL 1.0T x 100W"),
        ("SS400", "COIL 2.3T x 200W"),
    ),
)
