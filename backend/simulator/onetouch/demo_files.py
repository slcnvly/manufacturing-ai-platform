"""주문 한 건을 도면부터 출하까지 눌러 보는 시연 파일 세 벌(이 회사 전용, QTE-01, HUB-01).

  python -m simulator.onetouch.demo_files --out <폴더>

세 벌(연습1, 연습2, 발표용)은 구성이 같고 현장 이름, 수주번호, 부재 길이와 수량이 서로 다르다.
한 벌에 파일이 세 개다. 앞의 번호가 쓰는 순서다.
- 01: 거래처 도면(DXF, 부재표 6줄: C형강 3줄, 각관 3줄)
- 02: 수주 엑셀(품목 2줄: C형강, 각관). 비고 칸의 현장 이름으로 그 현장의 견적과 이어진다
- 03: 화면에 손으로 넣을 값(글자 파일). 복사해서 붙인다
이름, 번호, 치수, 수량은 모두 지은 것이다. 읽기, 계산, 저장은 실제 기능이 한다
(답을 넣어 두지 않는다).
"""

import argparse
import io
import sys
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path

from simulator.onetouch import site_cad
from simulator.onetouch.site_cad import SiteMember
from simulator.orders import CUSTOMERS, workbook_bytes

# 도면 규격을 바꿔 쓰는 대응표가 없는 거래처(도면 규격 = 견적 규격이라 중량을 견주기 쉽다)
CUSTOMER_CODE, CUSTOMER_NAME = CUSTOMERS[1]
# C형강과 각관 모두 3.0T라 코일 하나로 두 품목을 만든다
CHANNEL, TUBE = site_cad.CHANNEL, site_cad.TUBE
# 수주 엑셀의 품목(기준정보): 코드, 이름, 단위. 시연 자료를 다시 넣을 때 등록한다
CHANNEL_ITEM = ("PF-C", "C형강", "EA")
TUBE_ITEM = ("PF-SQ", "각관", "EA")
ITEMS = (CHANNEL_ITEM, TUBE_ITEM)
# 포장한 제품을 두는 곳(기준정보): 코드, 이름. 현장 화면의 마감에서 고른다
LOCATIONS = (("YARD-A", "완제품 A구역"), ("YARD-B", "완제품 B구역"))
ORDER_DAY = date(2026, 12, 26)
DUE_DAY = date(2027, 1, 8)
# 도면에 적힌 규격 → 단중(kg/m). 기준정보(site_flow.SPECS)와 같은 값이다
UNIT_WEIGHT = {CHANNEL: Decimal("6.1"), TUBE: Decimal("7.0")}


@dataclass(frozen=True)
class DemoSet:
    name: str  # 폴더 이름
    site: str
    order_no: str
    drawing_no: str
    coil_lot: str
    members: tuple[SiteMember, ...]

    @property
    def drawing_file(self) -> str:
        return f"01_거래처도면_{self.name}.dxf"

    @property
    def order_file(self) -> str:
        return f"02_수주_{self.name}.xlsx"

    @property
    def values_file(self) -> str:
        return f"03_넣을값_{self.name}.txt"

    def lines(self, spec: site_cad.MemberSpecText) -> tuple[SiteMember, ...]:
        return tuple(m for m in self.members if m.spec == spec)

    def quantity(self, spec: site_cad.MemberSpecText) -> int:
        return sum(m.quantity for m in self.lines(spec))

    def weight_kg(self, spec: site_cad.MemberSpecText) -> Decimal:
        """단중 × 길이 × 수량(소수 둘째 자리까지). 대조표에만 쓴다."""
        meters = sum((Decimal(m.length_mm * m.quantity) for m in self.lines(spec)), Decimal(0))
        return (meters / 1000 * UNIT_WEIGHT[spec]).quantize(Decimal("0.01"))


def _members(*rows: tuple[int, int]) -> tuple[SiteMember, ...]:
    """(길이, 수량) 여섯 줄 → C형강 G1~G3, 각관 P1~P3."""
    marks = ("G1", "G2", "G3", "P1", "P2", "P3")
    return tuple(
        SiteMember(mark, CHANNEL if mark[0] == "G" else TUBE, *row)
        for mark, row in zip(marks, rows, strict=True)
    )


SETS = (
    DemoSet(
        "연습1",
        "솔빛 물류센터 신축",
        "DM-2612-01",
        "SB-101",
        "DMC-2612-01",
        _members((4200, 12), (3600, 8), (1800, 20), (3000, 10), (2400, 8), (1500, 12)),
    ),
    DemoSet(
        "연습2",
        "윤슬 냉장창고 증축",
        "DM-2612-02",
        "YS-201",
        "DMC-2612-02",
        _members((4500, 10), (3300, 10), (1700, 20), (3200, 8), (2600, 10), (1400, 12)),
    ),
    DemoSet(
        "발표용",
        "늘봄 부품공장 신축",
        "DM-2612-03",
        "NB-301",
        "DMC-2612-03",
        _members((4800, 10), (3500, 12), (1900, 18), (3400, 8), (2500, 10), (1600, 12)),
    ),
)


# 이미 출하까지 끝난 건(파일로 내보내지 않는다). 시연 자료를 다시 넣을 때 같은 길로 끝까지 만든다
EXAMPLE = DemoSet(
    "예시",
    "한여울 조립공장 신축",
    "DM-2612-00",
    "HY-001",
    "DMC-2612-00",
    _members((4000, 12), (3000, 10), (2000, 16), (3300, 8), (2700, 8), (1300, 12)),
)
COIL_GRADE, COIL_SPEC, COIL_KG = "SGHC", "COIL 3.0T x 320W", "2000"
VALIDITY = "견적일로부터 30일"
REVISION = "A"


def drawing_bytes(demo: DemoSet) -> bytes:
    """부재표 도면 한 장. 읽는 규칙이 보는 글자는 표의 줄뿐이고, 테두리와 머리글은 보기용이다."""
    doc = site_cad.table_document(demo.members, title=f"{demo.site}   DWG NO. {demo.drawing_no}")
    space = doc.modelspace()
    bottom = -300 * len(demo.members) - 150
    for y in (750, 300, bottom + 300, bottom):
        space.add_line((-200, y), (6800, y))
    for x in (-200, 6800):
        space.add_line((x, 750), (x, bottom))
    stream = io.StringIO()
    doc.write(stream)
    return stream.getvalue().encode("utf-8")


def order_bytes(demo: DemoSet, order_day: date = ORDER_DAY, due_day: date = DUE_DAY) -> bytes:
    rows = [
        [
            demo.order_no,
            line_no,
            order_day,
            CUSTOMER_CODE,
            item[0],
            demo.quantity(spec),
            item[2],
            None,
            due_day,
            demo.drawing_no,
            None,
            demo.site,
        ]
        for line_no, (item, spec) in enumerate(
            ((CHANNEL_ITEM, CHANNEL), (TUBE_ITEM, TUBE)), start=1
        )
    ]
    return workbook_bytes(rows)


def values_text(demo: DemoSet) -> str:
    rows = (
        ("거래처 코드", CUSTOMER_CODE),
        ("현장 이름", demo.site),
        ("견적 유효기간", VALIDITY),
        ("입고 예정 번호(이 줄의 입고 등록을 누름)", demo.coil_lot),
        ("도면 개정", REVISION),
        ("초품 길이(mm)", str(demo.lines(CHANNEL)[0].length_mm)),
    )
    lines = [f"[{demo.name}] 화면에 넣을 값", ""]
    lines += [f"{name}: {value}" for name, value in rows]
    return "\r\n".join(lines) + "\r\n"


def write(out: Path) -> list[Path]:
    made = []
    for demo in SETS:
        folder = out / demo.name
        folder.mkdir(parents=True, exist_ok=True)
        for name, content in (
            (demo.drawing_file, drawing_bytes(demo)),
            (demo.order_file, order_bytes(demo)),
            # 메모장에서 한글이 깨지지 않게 BOM을 붙인다
            (demo.values_file, values_text(demo).encode("utf-8-sig")),
        ):
            (folder / name).write_bytes(content)
            made.append(folder / name)
    return made


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m simulator.onetouch.demo_files")
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv)
    made = write(Path(args.out))
    print(f"시연 파일 {len(made)}개를 만들었습니다: {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
