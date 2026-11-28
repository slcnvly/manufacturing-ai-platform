"""가상 설비(KD-IOT-01): 고정 시드 가동 이력 + OPC-UA 서버 시뮬레이터. 가상 데이터다.

  python -m simulator.plc
  환경변수: PLC_SIM_SEED, PLC_SIM_TICK_SECONDS, PLC_SIM_PORT, PLC_SIM_EQUIPMENT, PLC_SIM_COMPANY

- 설비 한 대(가동 상태만) 또는 회사의 설비 구성대로 여러 대(설비마다 틱 간격과 측정값).
  여러 대의 구성은 회사 폴더(simulator/<회사>/plc.py)가 준다.

- timeline(seed): 같은 시드면 같은 순서의 (상태, 작업 번호, 작업 시작·종료 틱, 생산 수량)을 낸다.
- 서버는 틱마다 다음 값을 노드에 쓴다. 시각은 실제 UTC 시각이다(재현되는 것은 값의 순서).
- 실제 설비는 노드 이름·자료형이 다를 수 있다. 수집기의 노드 대응은 설정이다
  (app/iot/edge_collector.py).

노드(네임스페이스 NAMESPACE_URI, Objects/<설비코드>/…):
  State(String) JobNo(String) JobStartedAt(String, ISO UTC 또는 "") JobEndedAt(String)
  ProducedCount(UInt32) EquipmentTime(String, ISO UTC) Tick(UInt32)
"""

import asyncio
import logging
import os
import random
import signal
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime

from asyncua import ua
from asyncua.common.node import Node
from asyncua.server.server import Server

from app.iot.contract import check_level, iso_utc
from app.iot.edge_collector import signal_node_name
from simulator.company_modules import company_module

logger = logging.getLogger(__name__)

NAMESPACE_URI = "urn:manufacturing-ai-platform:plc-simulator"
NODE_NAMES = (
    "State",
    "JobNo",
    "JobStartedAt",
    "JobEndedAt",
    "ProducedCount",
    "EquipmentTime",
    "Tick",
)

# 가상 가동 규칙 [synthetic 가정]: 틱 수 범위와 확률
IDLE_TICKS = (1, 3)
RUN_TICKS = (6, 14)
TICKS_PER_PIECE = (2, 3)
ALARM_PROBABILITY = 0.12
ALARM_TICKS = (1, 3)
STOP_PROBABILITY = 0.05
STOP_TICKS = (2, 5)


@dataclass(frozen=True)
class Tick:
    index: int
    state: str
    job_no: str | None
    job_started_tick: int | None
    job_ended_tick: int | None
    produced_count: int


def timeline(seed: int) -> Iterator[Tick]:
    """끝없이 이어지는 가동 이력. 같은 시드면 같은 순서다."""
    rng = random.Random(seed)
    index = 0
    job = 0
    last: tuple[str | None, int | None, int | None, int] = (None, None, None, 0)

    def emit(state: str) -> Tick:
        nonlocal index
        tick = Tick(index, state, *last)
        index += 1
        return tick

    while True:
        for _ in range(rng.randint(*IDLE_TICKS)):
            yield emit("IDLE")
        job += 1
        job_no = f"SIM-{seed}-{job:05d}"
        started = index
        per_piece = rng.randint(*TICKS_PER_PIECE)
        length = rng.randint(*RUN_TICKS)
        alarm_at = rng.randrange(length) if rng.random() < ALARM_PROBABILITY else None
        produced = 0
        for step in range(length):
            if step == alarm_at:
                for _ in range(rng.randint(*ALARM_TICKS)):
                    last = (job_no, started, None, produced)
                    yield emit("ALARM")
            if step and step % per_piece == 0:
                produced += 1
            last = (job_no, started, None, produced)
            yield emit("RUN")
        produced += 1
        last = (job_no, started, index, produced)
        yield emit("IDLE")
        if rng.random() < STOP_PROBABILITY:
            for _ in range(rng.randint(*STOP_TICKS)):
                yield emit("STOP")


@dataclass(frozen=True)
class SignalSim:
    """가상 측정값 하나. 가동 중에는 low~high의 가운데 근처에서 흔들린다.

    idle = 가동 중이 아닐 때의 값(멈추면 0이 되는 속도·회전수는 0). counter면 값이 아니라 가동한
    시간(초)의 누계를 낸다(가동 중일 때만 틱 간격만큼 늘어난다).
    """

    key: str
    low: float
    high: float
    idle: float = 0.0
    counter: bool = False


@dataclass(frozen=True)
class EquipmentSim:
    """가상 설비 하나: 설비 코드, 가동 이력의 시드, 틱 간격(초), 측정값."""

    code: str
    seed: int
    tick_seconds: float = 1.0
    signals: tuple[SignalSim, ...] = ()


class _Unit:
    """서버 안의 설비 하나(노드와 가동 이력)."""

    def __init__(self, spec: EquipmentSim) -> None:
        self.spec = spec
        self.ticks = timeline(spec.seed)
        self.times: dict[int, datetime] = {}
        self.nodes: dict[str, Node] = {}
        self.rng = random.Random(spec.seed + 1)  # noqa: S311 (가상 데이터)
        self.counters: dict[str, float] = {s.key: 0.0 for s in spec.signals if s.counter}

    def signal_value(self, signal: SignalSim, state: str) -> float:
        running = state in ("RUN", "ALARM")
        if signal.counter:
            if running:
                self.counters[signal.key] += self.spec.tick_seconds
            return round(self.counters[signal.key], 1)
        if not running:
            return signal.idle
        span = signal.high - signal.low
        return round(signal.low + span * self.rng.uniform(0.45, 0.75), 2)


class PlcPlant:
    """OPC-UA 서버 하나에 가상 설비 여러 대. step(설비코드)마다 그 설비의 다음 틱을 쓴다."""

    def __init__(
        self, equipment: list[EquipmentSim], *, host: str = "0.0.0.0", port: int = 4840
    ) -> None:
        if not equipment:
            raise ValueError("가상 설비가 하나도 없습니다.")
        self.endpoint = f"opc.tcp://{host}:{port}/plc/"
        self._units = {check_level(e.code, "설비 코드"): _Unit(e) for e in equipment}
        if len(self._units) != len(equipment):
            raise ValueError("설비 코드가 겹칩니다.")
        self._server = Server()

    @property
    def equipment(self) -> list[EquipmentSim]:
        return [unit.spec for unit in self._units.values()]

    async def start(self) -> None:
        await self._server.init()
        self._server.set_endpoint(self.endpoint)
        self._server.set_server_name("PLC simulator (synthetic)")
        namespace = await self._server.register_namespace(NAMESPACE_URI)
        for code, unit in self._units.items():
            equipment = await self._server.nodes.objects.add_object(namespace, code)
            for name in NODE_NAMES:
                if name in ("ProducedCount", "Tick"):
                    node = await equipment.add_variable(namespace, name, 0, ua.VariantType.UInt32)
                else:
                    node = await equipment.add_variable(namespace, name, "", ua.VariantType.String)
                unit.nodes[name] = node
            for signal_spec in unit.spec.signals:
                name = signal_node_name(signal_spec.key)
                unit.nodes[name] = await equipment.add_variable(
                    namespace, name, 0.0, ua.VariantType.Double
                )
        await self._server.start()
        for code in self._units:
            await self.step(code)

    async def step(self, code: str, now: datetime | None = None) -> Tick:
        unit = self._units[code]
        tick = next(unit.ticks)
        now = now or datetime.now(UTC)
        unit.times[tick.index] = now
        # 지난 틱의 시각은 진행 중인 작업의 시작 틱만 남긴다(메모리가 늘지 않게).
        keep = {tick.index, tick.job_started_tick, tick.job_ended_tick}
        unit.times = {k: v for k, v in unit.times.items() if k in keep}

        def at(index: int | None) -> str:
            return iso_utc(unit.times[index]) if index in unit.times else ""

        values: dict[str, tuple[object, ua.VariantType]] = {
            "State": (tick.state, ua.VariantType.String),
            "JobNo": (tick.job_no or "", ua.VariantType.String),
            "JobStartedAt": (at(tick.job_started_tick), ua.VariantType.String),
            "JobEndedAt": (at(tick.job_ended_tick), ua.VariantType.String),
            "ProducedCount": (tick.produced_count, ua.VariantType.UInt32),
            "EquipmentTime": (iso_utc(now), ua.VariantType.String),
            "Tick": (tick.index, ua.VariantType.UInt32),
        }
        for signal_spec in unit.spec.signals:
            values[signal_node_name(signal_spec.key)] = (
                unit.signal_value(signal_spec, tick.state),
                ua.VariantType.Double,
            )
        for name, (value, variant) in values.items():
            await unit.nodes[name].write_value(ua.Variant(value, variant))
        return tick

    async def stop(self) -> None:
        await self._server.stop()


class PlcSimulator(PlcPlant):
    """가상 설비 한 대(측정값 없음). start() 뒤 step()을 부를 때마다 다음 틱 값을 노드에 쓴다."""

    def __init__(self, *, seed: int, equipment_code: str, host: str = "0.0.0.0", port: int = 4840):
        super().__init__([EquipmentSim(equipment_code, seed)], host=host, port=port)
        self.equipment_code = equipment_code

    async def step(self, code: str | datetime | None = None, now: datetime | None = None) -> Tick:
        """다음 틱. 설비가 하나뿐이라 step(시각)처럼 시각만 줘도 된다."""
        if isinstance(code, datetime):
            code, now = None, code
        return await super().step(code or self.equipment_code, now)


async def run() -> None:
    # 가상 설비 데이터가 실제 데이터 환경에 섞이지 않게 한다.
    if os.environ.get("PLC_SIM_DATA_KIND", "synthetic") != "synthetic":
        raise SystemExit("가상 PLC는 가상 데이터 환경(DATA_KIND=synthetic)에서만 실행합니다.")
    seed = int(os.environ.get("PLC_SIM_SEED", "20261122"))
    plant = PlcPlant(
        equipment_from_env(os.environ, seed), port=int(os.environ.get("PLC_SIM_PORT", "4840"))
    )
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    await plant.start()
    logger.info("가상 PLC 시작: 설비 %s (가상 데이터)", ", ".join(e.code for e in plant.equipment))

    async def tick(spec: EquipmentSim) -> None:
        # 설비마다 자기 틱 간격으로 돈다(수집 주기가 설비마다 다르다)
        while not stop.is_set():
            try:
                await asyncio.wait_for(stop.wait(), timeout=spec.tick_seconds)
            except TimeoutError:
                await plant.step(spec.code)

    try:
        await asyncio.gather(*(tick(spec) for spec in plant.equipment))
    finally:
        await plant.stop()


def equipment_from_env(env: Mapping[str, str], seed: int) -> list[EquipmentSim]:
    """띄울 가상 설비. 설비 구성은 회사별 값이다(공통 기본값 없음).

    1) PLC_SIM_COMPANY의 회사 폴더에 가상 설비 구성(simulator/<회사>/plc.py)이 있으면 그 구성.
    2) 없으면 PLC_SIM_EQUIPMENT(설비 코드 하나, 회사별 deploy 값)로 한 대(측정값 없음).
    """
    company = env.get("PLC_SIM_COMPANY", "").strip()
    module = company_module(company, "plc") if company else None
    if module is not None:
        equipment: list[EquipmentSim] = module.build_equipment(seed)
        return equipment
    equipment_code = env.get("PLC_SIM_EQUIPMENT", "").strip()
    if not equipment_code:
        raise SystemExit(
            "PLC_SIM_EQUIPMENT(가상 설비 코드)가 없습니다. 회사별 deploy 값에 넣습니다."
        )
    return [EquipmentSim(equipment_code, seed, float(env.get("PLC_SIM_TICK_SECONDS", "1")))]


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("asyncua").setLevel(logging.WARNING)
    asyncio.run(run())
