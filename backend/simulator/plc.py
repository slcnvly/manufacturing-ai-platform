"""가상 레이저 커팅기(KD-IOT-01): 고정 시드 가동 이력 + OPC-UA 서버 시뮬레이터. 가상 데이터다.

  python -m simulator.plc
  환경변수: PLC_SIM_SEED, PLC_SIM_TICK_SECONDS, PLC_SIM_PORT, PLC_SIM_EQUIPMENT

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
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime

from asyncua import ua
from asyncua.common.node import Node
from asyncua.server.server import Server

from app.iot.contract import check_level, iso_utc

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


class PlcSimulator:
    """OPC-UA 서버. start() 뒤 step()을 부를 때마다 다음 틱 값을 노드에 쓴다."""

    def __init__(self, *, seed: int, equipment_code: str, host: str = "0.0.0.0", port: int = 4840):
        self.equipment_code = check_level(equipment_code, "설비 코드")
        self.endpoint = f"opc.tcp://{host}:{port}/plc/"
        self._ticks = timeline(seed)
        self._times: dict[int, datetime] = {}
        self._server = Server()
        self._nodes: dict[str, Node] = {}

    async def start(self) -> None:
        await self._server.init()
        self._server.set_endpoint(self.endpoint)
        self._server.set_server_name("PLC simulator (synthetic)")
        namespace = await self._server.register_namespace(NAMESPACE_URI)
        equipment = await self._server.nodes.objects.add_object(namespace, self.equipment_code)
        for name in NODE_NAMES:
            if name in ("ProducedCount", "Tick"):
                node = await equipment.add_variable(namespace, name, 0, ua.VariantType.UInt32)
            else:
                node = await equipment.add_variable(namespace, name, "", ua.VariantType.String)
            self._nodes[name] = node
        await self._server.start()
        await self.step()

    async def step(self, now: datetime | None = None) -> Tick:
        tick = next(self._ticks)
        now = now or datetime.now(UTC)
        self._times[tick.index] = now
        # 지난 틱의 시각은 진행 중인 작업의 시작 틱만 남긴다(메모리가 늘지 않게).
        keep = {tick.index, tick.job_started_tick, tick.job_ended_tick}
        self._times = {k: v for k, v in self._times.items() if k in keep}

        def at(index: int | None) -> str:
            return iso_utc(self._times[index]) if index in self._times else ""

        values: dict[str, tuple[object, ua.VariantType]] = {
            "State": (tick.state, ua.VariantType.String),
            "JobNo": (tick.job_no or "", ua.VariantType.String),
            "JobStartedAt": (at(tick.job_started_tick), ua.VariantType.String),
            "JobEndedAt": (at(tick.job_ended_tick), ua.VariantType.String),
            "ProducedCount": (tick.produced_count, ua.VariantType.UInt32),
            "EquipmentTime": (iso_utc(now), ua.VariantType.String),
            "Tick": (tick.index, ua.VariantType.UInt32),
        }
        for name, (value, variant) in values.items():
            await self._nodes[name].write_value(ua.Variant(value, variant))
        return tick

    async def stop(self) -> None:
        await self._server.stop()


async def run() -> None:
    # 가상 설비 데이터가 실제 데이터 환경에 섞이지 않게 한다.
    if os.environ.get("PLC_SIM_DATA_KIND", "synthetic") != "synthetic":
        raise SystemExit("가상 PLC는 가상 데이터 환경(DATA_KIND=synthetic)에서만 실행합니다.")
    # 설비 코드는 회사별 값이다(deploy/<회사>/synthetic.env의 IOT_EQUIPMENT_CODES).
    # 공통 기본값은 없다.
    equipment_code = os.environ.get("PLC_SIM_EQUIPMENT", "").strip()
    if not equipment_code:
        raise SystemExit(
            "PLC_SIM_EQUIPMENT(가상 설비 코드)가 없습니다. 회사별 deploy 값에 넣습니다."
        )
    simulator = PlcSimulator(
        seed=int(os.environ.get("PLC_SIM_SEED", "20261122")),
        equipment_code=equipment_code,
        port=int(os.environ.get("PLC_SIM_PORT", "4840")),
    )
    interval = float(os.environ.get("PLC_SIM_TICK_SECONDS", "1"))
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    await simulator.start()
    logger.info("가상 PLC 시작: 설비 %s (가상 데이터)", simulator.equipment_code)
    try:
        while not stop.is_set():
            try:
                await asyncio.wait_for(stop.wait(), timeout=interval)
            except TimeoutError:
                await simulator.step()
    finally:
        await simulator.stop()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("asyncua").setLevel(logging.WARNING)
    asyncio.run(run())
