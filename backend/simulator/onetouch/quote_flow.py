"""가상 도면 → 항목 확정 → BOM → 규칙 원가 → 견적서 흐름(이 회사 전용). 모두 가상 데이터다.

  python -m simulator.quote_flow [--count N]     (scripts/dev.sh quote-flow)
  환경변수: FLOW_LOGIN_ID, E2E_PASSWORD, FLOW_BASE_URL

- 기준정보(가상 제품, 표준 BOM, 공정 표준 시간, 단가·임률)는 DB에 바로 넣는다. 이 회사의
  기준정보를 올리는 화면·양식이 아직 없기 때문이다 [가정]. 도면 올리기부터 견적서까지는 화면과 같은
  API를 부른다.
- 원가 구조는 사업계획서에 나온 것만 쓴다: 원자재 단가(23쪽 입력 데이터)와 공정별 원가(23·31쪽
  "공정별 원가 및 총 견적"). 자재 = 중량 × 단가, 공정 = 표준 시간 × 임률. 간접비·관리비·이윤 같은
  줄은 계획서에 없어 넣지 않는다.
- 숫자(단가, 임률, 표준 시간, 전개 폭 산식)는 모두 지은 값이다 [가정]. 실제 값이 아니다.
"""

import argparse
import os
import random
import sys
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from app.company import load_profile
from app.config import Settings
from simulator.flow_api import Api, Caller, FlowError, process_queued_jobs, wait_for_job
from simulator.onetouch.cad import SHAPES, ProfileSpec, profile_dxf_bytes

COMPANY = "onetouch"
SEED = 20261129
DEFAULT_COUNT = 6
VALID_FROM = date(2026, 1, 1)
COIL, TOOLING, PACK = "VCOIL", "VTOOL", "VPACK"
# 형상 코드 → 소재(코일)의 부피 산식 mm³ = 전개 폭 × 두께 × 길이 [가정: 지은 산식]
VOLUME_FORMULAS = {
    "CH": "(W + 2 * H) * t * L",
    "TB": "(W + 2 * H) * t * L",
    "SQ": "2 * (W + H) * t * L",
    "CS": "(W + 2 * H + 30) * t * L",
}
# 공정 코드 → 표준 시간(h) [가정]. 표준 BOM 줄이 가리키는 공정만 원가에 들어간다
PROCESS_HOURS = {"P30": Decimal("0.2"), "P40": Decimal("0.5"), "P80": Decimal("0.2")}
# (대상 코드, 이름, 단가, 단위) [가정]
MATERIAL_RATES = (
    (COIL, "가상 코일(소재)", Decimal(1400), "원/kg"),
    (TOOLING, "가상 타공 소모품", Decimal(20000), "원/EA"),
    (PACK, "가상 포장재", Decimal(3000), "원/EA"),
)
LABOR_RATE = (Decimal(35000), "원/h")
REQUIRED = ("material", "thickness_mm", "cut_length_mm", "section_width_mm", "section_height_mm")
CUSTOMERS = ("가상 고객사 1", "가상 고객사 2", "가상 고객사 3")


def model_code(shape: str) -> str:
    """가상 제품 코드(가상 추적 시나리오의 제품 코드와 같다)."""
    return f"VP-{shape}"


def seed_masters(db: Session, settings: Settings) -> bool:
    """가상 제품·표준 BOM·공정 표준 시간·단가를 넣는다. 이미 있으면 아무것도 하지 않는다."""
    from app.models import BomTemplate, BomTemplateLine, Item, Process, ProductModel, QuoteRate

    source = settings.data_kind
    if source != "synthetic":
        raise FlowError("가상 데이터 환경에서만 넣습니다.")
    if db.scalar(select(ProductModel.id).where(ProductModel.model_code == model_code("CH"))):
        return False
    processes: dict[str, int] = {}
    for sequence, standard in enumerate(load_profile(COMPANY).standard_processes, start=1):
        row = db.scalars(select(Process).where(Process.process_code == standard.code)).one_or_none()
        if row is None:
            row = Process(
                process_code=standard.code,
                process_name=standard.name,
                sequence=sequence * 10,
                standard_hours=PROCESS_HOURS.get(standard.code),
                data_source=source,
            )
            db.add(row)
            db.flush()
        processes[standard.code] = row.id
    items: dict[str, int] = {}
    for code, name, price, unit in MATERIAL_RATES:
        item = Item(
            item_code=code, item_name=name, default_unit=unit.split("/")[1], data_source=source
        )
        db.add(item)
        db.flush()
        items[code] = item.id
        db.add(
            QuoteRate(
                rate_type=settings.qte_rate_type_material,
                target_code=code,
                target_name=name,
                unit_price=price,
                price_unit=unit,
                valid_from=VALID_FROM,
                basis="가상 값(생성기)",
                data_source=source,
            )
        )
    for code in PROCESS_HOURS:
        db.add(
            QuoteRate(
                rate_type=settings.qte_rate_type_labor,
                target_code=code,
                unit_price=LABOR_RATE[0],
                price_unit=LABOR_RATE[1],
                valid_from=VALID_FROM,
                basis="가상 값(생성기)",
                data_source=source,
            )
        )
    for shape, (family, _english) in SHAPES.items():
        model = ProductModel(
            model_code=model_code(shape),
            model_name=f"가상 {family}",
            product_family=family,
            data_source=source,
        )
        db.add(model)
        db.flush()
        template = BomTemplate(
            template_code=f"VB-{shape}",
            version=1,
            model_id=model.id,
            valid_from=VALID_FROM,
            remarks="가상 표준 BOM(생성기)",
            data_source=source,
        )
        db.add(template)
        db.flush()
        lines: tuple[tuple[str, str, str, str | None, str | None, str], ...] = (
            # (부위, 품목, 단위, 수량 산식, 부피 산식, 주 공정)
            ("소재(코일)", COIL, "kg", None, VOLUME_FORMULAS[shape], "P40"),
            ("타공 소모품", TOOLING, "EA", "(holes + slots) * 0.01", None, "P30"),
            ("포장재", PACK, "EA", None, None, "P80"),
        )
        for part, item_code, unit, quantity_formula, volume_formula, process in lines:
            db.add(
                BomTemplateLine(
                    template_id=template.id,
                    part=part,
                    item_id=items[item_code],
                    base_quantity=Decimal(1),
                    unit=unit,
                    system_quantity_formula=quantity_formula,
                    system_volume_formula=volume_formula,
                    main_process_id=processes[process],
                    data_source=source,
                )
            )
    db.flush()
    return True


def spec_for(rng: random.Random, drawing_no: str) -> ProfileSpec:
    shape = rng.choice(sorted(SHAPES))
    width, height = rng.choice([(41, 41), (41, 21), (50, 50), (75, 45)])
    return ProfileSpec(
        shape=shape,
        length_mm=rng.choice([2400, 3000, 4500, 6000]),
        thickness_mm=rng.choice(["1.2", "1.6", "2", "2.3"]),
        width_mm=width,
        height_mm=height,
        holes=rng.randrange(4, 25),
        slots=rng.randrange(0, 7),
        material=rng.choice(["SS400", "SUS304"]),
        drawing_no=drawing_no,
    )


def make_quote(
    api: Caller, db: Session, settings: Settings, rng: random.Random, number: int, now: datetime
) -> str:
    """가상 도면 한 장으로 견적서까지 만든다. 돌려주는 값: 결과 한 줄."""
    from app.models import CadFile

    drawing_no = f"VPD-{now:%y}-{number:04d}"
    spec = spec_for(rng, drawing_no)
    file_name = f"{drawing_no}_profile.dxf"
    # 같은 이름의 가상 도면이 이미 있으면 다시 올리지 않고 이어 간다(다시 돌려도 건수가 늘지 않게).
    # 도면 파일은 만들 때마다 바이트가 달라(만든 시각) 내용으로는 같은 도면인지 알 수 없다.
    db.rollback()
    file_id = db.scalar(select(CadFile.id).where(CadFile.file_name == file_name))
    if file_id is None:
        _, uploaded = api.call(
            "POST",
            "/qte/cad-files",
            files={"file": (file_name, profile_dxf_bytes(spec), "application/dxf")},
            fields={"data_source": "synthetic"},
        )
        file_id = uploaded["id"]
    engine = db.get_bind()
    assert isinstance(engine, Engine)
    process_queued_jobs(engine, settings)
    detail = wait_for_job(api, file_id)
    if detail["job_status"] != "succeeded":
        raise FlowError(f"도면 처리가 끝나지 않았습니다({detail['job_status']}).")
    features = {f["name"]: f for f in detail["features"]}
    if features.get("model_code", {}).get("status") != "confirmed":
        api.call(
            "PATCH",
            f"/qte/cad-files/{file_id}/features/model_code",
            {"value": model_code(spec.shape), "set_value": True, "confirm": True},
        )
    for name in REQUIRED:
        if features.get(name, {}).get("status") != "confirmed":
            api.call("PATCH", f"/qte/cad-files/{file_id}/features/{name}", {"confirm": True})
    _, existing = api.call("GET", f"/qte/cad-files/{file_id}/bom", allow=(404,))
    if existing is None:
        _, bom = api.call("POST", f"/qte/cad-files/{file_id}/bom")
    else:
        bom = existing
    _, documents = api.call("GET", f"/qte/boms/{bom['id']}/quote-documents")
    if documents:
        document = documents[0]
    else:
        _, document = api.call(
            "POST",
            f"/qte/boms/{bom['id']}/quote-documents",
            {
                "quantity": 1,
                "customer_name": rng.choice(CUSTOMERS),
                "remarks": "가상 데이터(생성기)",
            },
        )
    return f"{drawing_no}: {document['quote_no']} · 견적서"


def run(
    api: Caller,
    db: Session,
    count: int,
    now: datetime,
    seed: int = SEED,
    settings: Settings | None = None,
) -> list[str]:
    """가상 도면 count장으로 견적서까지 만든다(같은 시드면 같은 도면 값).

    settings를 주지 않으면 이 실행 환경의 설정을 쓴다.
    """
    from app.config import get_settings

    settings = settings or get_settings()
    lines: list[str] = []
    if seed_masters(db, settings):
        db.commit()
        lines.append("가상 제품·표준 BOM·단가를 넣었습니다.")
    rng = random.Random(seed)  # noqa: S311 (가상 데이터, 보안 용도 아님)
    for number in range(1, count + 1):
        lines.append(make_quote(api, db, settings, rng, number, now))
    return lines


def main(argv: list[str] | None = None) -> int:
    from app.config import get_settings
    from app.db import get_engine

    parser = argparse.ArgumentParser(prog="python -m simulator.quote_flow")
    parser.add_argument("--count", type=int, default=DEFAULT_COUNT)
    args = parser.parse_args(argv)
    settings = get_settings()
    if settings.data_kind != "synthetic":
        print("가상 데이터 환경(DATA_KIND=synthetic)에서만 실행합니다.", file=sys.stderr)
        return 2
    login_id = os.environ.get("FLOW_LOGIN_ID", "")
    password = os.environ.get("E2E_PASSWORD", "")
    if not login_id or not password:
        print("FLOW_LOGIN_ID, E2E_PASSWORD 환경변수가 필요합니다.", file=sys.stderr)
        return 2
    api: Any = Api(os.environ.get("FLOW_BASE_URL", "http://127.0.0.1:8000"))
    try:
        api.call("POST", "/auth/login", {"login_id": login_id, "password": password})
        with Session(get_engine()) as db:
            for line in run(api, db, args.count, datetime.now(UTC)):
                print(line)
    except FlowError as exc:
        print(f"오류: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
