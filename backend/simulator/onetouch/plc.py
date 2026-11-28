"""가상 설비 구성(이 회사 전용): 회사 프로필의 설비 구성대로 가상 설비를 만든다. 가상 데이터다.

- 설비와 수집 주기(0.5초·1초), 신호는 회사 프로필(사업계획서 25·37~40쪽)에서 온다.
  주기적으로 수집하는 설비(PLC 3대, 상태 센서 4대)만 띄운다. 건별 수집인 비전 검사 설비와 저울은
  이 경로(OPC-UA)에 없다.
- 측정값의 범위는 지은 값이다 [가정]. 계획서에는 신호 이름만 있고 값의 범위가 없다.
  실제 설비의 값·단위와 무관하다.
"""

from app.company import load_profile
from simulator.plc import EquipmentSim, SignalSim

COMPANY = "onetouch"

# 신호 이름 → (가동 중 범위의 아래, 위, 가동 중이 아닐 때의 값) [가정: 지은 값, 단위 없음]
RANGES: dict[str, tuple[float, float, float]] = {
    "speed": (20.0, 60.0, 0.0),
    "pressure": (4.0, 8.0, 0.5),
    "temperature": (25.0, 70.0, 25.0),
    "current": (10.0, 45.0, 1.5),
    "vibration": (0.5, 4.0, 0.1),
    "rpm": (600.0, 1800.0, 0.0),
}
# 가동한 시간(초)의 누계를 내는 신호
COUNTERS = frozenset({"run_seconds"})


def build_equipment(seed: int) -> list[EquipmentSim]:
    """회사 프로필의 설비 구성 → 가상 설비 목록(설비마다 시드를 달리한다)."""
    equipment: list[EquipmentSim] = []
    for index, spec in enumerate(e for e in load_profile(COMPANY).equipment if e.collected):
        signals = tuple(
            SignalSim(key, 0.0, 0.0, counter=True)
            if key in COUNTERS
            else SignalSim(key, *RANGES[key])
            for key in spec.signal_keys
        )
        equipment.append(
            EquipmentSim(spec.code, seed + index, float(spec.period_seconds or 1), signals)
        )
    return equipment
