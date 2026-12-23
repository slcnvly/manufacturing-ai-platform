"""가상 도면·견적 흐름 생성기: 도면 → Feature 확정 → BOM → 원가 → 견적서 → 수주 → 제작 건 → 출하.

같은 번호로 끝까지 이어진 가상 건을 만든다
(QTE-01~04, HUB-01, PRC-01, SHP-01~04가 서로 이어지는지 보는 용도).
- 직접 DB에 쓰지 않고 **화면과 같은 API**를 로그인한 사용자로 부른다.
  그래서 검증·권한·감사 로그가 그대로 적용된다.
  (처음 한 번의 "가상 표준 BOM에 시스템용 산식 채우기"만 simulator.qte의 함수를 쓴다.
  화면에는 한 줄씩 고치는 기능만 있다.)
- 가상 데이터 환경(DATA_KIND=synthetic)에서만 돈다. 값은 모두 가상이고 고정 시드로 같은 결과다.
- 이미 만든 건(같은 수주번호의 제작 건이 있음)은 건너뛴다. 지우지 않는다.
- 로그인 정보는 환경변수로 받는다(FLOW_LOGIN_ID, E2E_PASSWORD). 파일·로그에 남기지 않는다.
  실행은 `scripts/dev.sh quote-flow`가 한다(테스트 관리자 계정을 켜고, 끝나면 끈다).

흐름(건마다):
  가상 제작도 DXF 업로드 → 처리(대기 작업을 이 프로세스가 바로 처리)
  → 모델·재질·내경·높이·두께 확정 → BOM 생성 → 견적서 발행(견적번호는 서버가 부여)
  → 그 도면번호·견적번호를 적은 가상 수주 업로드·확정
  → 수주에서 제작 건 등록 → 작업지시 확정 → 공정 실적 → 검사 → 출하 → (첫 건만) 클레임.
  건 번호에 따라 어디까지 진행할지가 정해져 있다(끝까지 / 검사 전 / 공정 중).
"""

import argparse
import json
import os
import random
import ssl
import sys
import time
import urllib.error
import urllib.request
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from http.cookiejar import CookieJar
from typing import Any, Protocol

from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from simulator.kyungdong.cad import VesselSpec, vessel_dxf_bytes
from simulator.kyungdong.qte import SYNTHETIC_AGITATOR, SYNTHETIC_LOADCELL, SYNTHETIC_PANEL
from simulator.kyungdong.qte_ml import SYNTHETIC_TRANSPORT

SEED = 20261123
DEFAULT_COUNT = 6
MODEL_CODE = "VM-R1000"  # 가상 기초데이터 양식(simulator/baseline.py)의 모델·표준 BOM
TEMPLATE_CODE = "VB-R1000"
REQUIRED_FEATURES = ("material", "shell_inner_diameter_mm", "shell_height_mm", "shell_thickness_mm")
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
# 건 번호(1부터) → 어디까지 진행하나. 목록보다 많으면 마지막 값을 쓴다.
PROGRESS = ("claimed", "shipped", "shipped", "in_progress", "in_progress", "inspected")
# 화면·인쇄물에 나오는 글. 2026-12-23 PM 결정으로 "가상"·"생성기" 표시를 넣지 않는다.
# 생성기 자료인지는 번호의 접두어(VQO-, VQD-)와 행의 data_source로 구분한다.
QUOTE_REMARKS = "도면 승인 후 제작 착수"
ORDER_REMARKS = "도면 승인 후 제작"
INSPECTOR_NAME = "품질관리팀"
CLAIM_DESCRIPTION = "고객 접수 내용 확인 중"


class FlowError(Exception):
    """사용자에게 보여 줄 고정 문구(응답 본문·비밀번호를 넣지 않는다)."""


# 도면 처리기가 떠 있으면(배포 구성) 방금 올린 도면을 그쪽이 먼저 가져간다. 그때 기다리는 시간
JOB_WAIT_SECONDS = 120.0
JOB_POLL_SECONDS = 1.0


def wait_for_job(
    api: "Caller",
    file_id: int,
    *,
    timeout: float = JOB_WAIT_SECONDS,
    poll: float = JOB_POLL_SECONDS,
    sleep: Callable[[float], None] = time.sleep,
) -> Any:
    """도면 처리가 끝난 상태(성공·실패)가 될 때까지 기다렸다가 도면 상세를 돌려준다.

    이 프로세스가 대기 작업을 직접 처리했으면 바로 끝나 있다. 도면 처리기가 먼저 가져가
    "처리 중"이면 끝날 때까지 기다린다(시간이 다 되면 그때의 상태를 그대로 돌려준다).
    """
    waited = 0.0
    while True:
        _, detail = api.call("GET", f"/qte/cad-files/{file_id}")
        if detail["job_status"] not in ("queued", "running") or waited >= timeout:
            return detail
        sleep(poll)
        waited += poll


class Caller(Protocol):
    """API를 부르는 것(실행 때는 Api, 테스트에서는 TestClient를 감싼 것)."""

    def call(
        self,
        method: str,
        path: str,
        body: Any = None,
        *,
        files: dict[str, tuple[str, bytes, str]] | None = None,
        fields: dict[str, str] | None = None,
        allow: tuple[int, ...] = (),
    ) -> tuple[int, Any]: ...


class Api:
    """쿠키 세션으로 백엔드 API를 부르는 작은 클라이언트(표준 라이브러리만 쓴다)."""

    def __init__(self, base_url: str) -> None:
        self.base_url = base_url.rstrip("/")
        handlers: list[urllib.request.BaseHandler] = [
            urllib.request.HTTPCookieProcessor(CookieJar())
        ]
        # 배포용 구성에서는 세션 쿠키가 HTTPS 전용이라 https 주소로 불러야 한다.
        # 로컬 확인용 자체 서명 인증서는 그 인증 기관 파일(FLOW_CA_FILE)을 믿게 한다
        # (검증을 끄지 않는다).
        ca_file = os.environ.get("FLOW_CA_FILE", "")
        if ca_file:
            context = ssl.create_default_context(cafile=ca_file)
            handlers.append(urllib.request.HTTPSHandler(context=context))
        self.opener = urllib.request.build_opener(*handlers)

    def call(
        self,
        method: str,
        path: str,
        body: Any = None,
        *,
        files: dict[str, tuple[str, bytes, str]] | None = None,
        fields: dict[str, str] | None = None,
        allow: tuple[int, ...] = (),
    ) -> tuple[int, Any]:
        headers = {"Accept": "application/json", "X-CSRF-Protection": "1"}
        data: bytes | None = None
        if files is not None:
            boundary = uuid.uuid4().hex
            parts: list[bytes] = []
            for name, value in (fields or {}).items():
                parts.append(
                    f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n'
                    f"{value}\r\n".encode()
                )
            for name, (file_name, content, mime) in files.items():
                parts.append(
                    f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"; '
                    f'filename="{file_name}"\r\nContent-Type: {mime}\r\n\r\n'.encode()
                    + content
                    + b"\r\n"
                )
            parts.append(f"--{boundary}--\r\n".encode())
            data = b"".join(parts)
            headers["Content-Type"] = f"multipart/form-data; boundary={boundary}"
        elif body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(  # noqa: S310 (주소는 설정값의 http(s) 백엔드)
            self.base_url + path, data=data, headers=headers, method=method
        )
        try:
            with self.opener.open(request, timeout=120) as response:
                raw = response.read()
                return response.status, json.loads(raw) if raw else None
        except urllib.error.HTTPError as exc:
            if exc.code in allow:
                return exc.code, None
            raise FlowError(f"{method} {path} 가 {exc.code}로 실패했습니다.") from None


def _iso(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat()


def business_now(now: datetime | None = None) -> datetime:
    """지금을 업무 시간대의 시각으로. 이 시각의 날짜(.date())가 화면의 "오늘"이다.

    UTC 시각을 그대로 쓰면 업무 시간대의 새벽에는 날짜가 하루 전이 된다
    (수주일, 클레임 접수일, 번호의 연도).
    """
    from zoneinfo import ZoneInfo

    from app.trace import TIME_ZONE

    return (now or datetime.now(UTC)).astimezone(ZoneInfo(TIME_ZONE))


def ensure_baseline(api: Caller, db: Session) -> bool:
    """가상 표준 BOM·단가가 없으면 가상 기초데이터 양식을 올려 확정하고 산식을 채운다."""
    from app.config import get_settings
    from app.models import BomTemplate
    from simulator.kyungdong.baseline import workbook_bytes
    from simulator.kyungdong.qte import seed_formulas

    exists = db.scalar(select(BomTemplate.id).where(BomTemplate.template_code == TEMPLATE_CODE))
    if exists is not None:
        return False
    _, batch = api.call(
        "POST",
        "/hub/baseline-imports",
        # 파일 이름은 올리기 목록에 보인다. 종류 표시를 넣지 않는다(2026-12-23 PM 결정)
        files={"file": ("baseline-form.xlsx", workbook_bytes(), XLSX)},
        fields={"data_source": "synthetic"},
    )
    sheets = [s["sheet_name"] for s in batch["sheets"]]
    api.call(
        "POST",
        f"/hub/baseline-imports/{batch['id']}/confirm",
        {"sheets": sheets, "exclude_error_rows": False},
    )
    db.rollback()
    seed_formulas(db, get_settings())
    db.commit()
    return True


def ensure_options(api: Caller) -> dict[str, int]:
    """가상 옵션·제어반 가격 기준이 없으면 넣는다.

    코드 → id를 돌려준다(견적 구조가 아니면 빈 값).
    """
    from simulator.kyungdong.qte import SYNTHETIC_OPTIONS, SYNTHETIC_WORK_STANDARDS

    _, listing = api.call("GET", "/qte/option-prices")
    if not listing["enabled"]:
        return {}
    # 가상 제작 작업량 기준도 함께 넣는다(없는 작업 종류의 줄만)
    _, standards = api.call("GET", "/qte/work-standards")
    present = {item["work_type_code"] for item in standards["items"]}
    for standard in SYNTHETIC_WORK_STANDARDS:
        if standard["work_type_code"] not in present:
            api.call("POST", "/qte/work-standards", standard)
    ids = {item["code"]: item["id"] for item in listing["items"]}
    for option in SYNTHETIC_OPTIONS:
        if option["code"] not in ids:
            _, created = api.call("POST", "/qte/option-prices", option)
            ids[option["code"]] = created["id"]
    return ids


def process_queued_jobs(engine: Engine) -> None:
    """대기 중인 도면 처리 작업을 이 프로세스에서 바로 처리한다(worker가 먼저 집으면 그쪽이)."""
    from app.cad_processing import process_job
    from app.cad_worker import claim_next_job
    from app.config import get_settings

    while (job_id := claim_next_job(engine, "quote-flow")) is not None:
        process_job(engine, get_settings(), job_id)


def spec_for(rng: random.Random, drawing_no: str) -> VesselSpec:
    diameter, height, thickness, capacity = rng.choice(
        [(1100, 1400, 6, 1000), (1200, 1500, 6, 1500), (1400, 1600, 8, 2000), (1000, 1300, 5, 800)]
    )
    return VesselSpec(
        inner_diameter_mm=diameter,
        height_mm=height + rng.randrange(0, 5) * 10,
        thickness_mm=thickness,
        material=rng.choice(["SUS316L", "SUS304"]),
        capacity_l=capacity,
        drawing_no=drawing_no,
        nozzles=rng.randrange(3, 7),
        agitator=rng.random() < 0.5,
    )


def order_workbook(row: list[Any]) -> bytes:
    from simulator.orders import workbook_bytes

    return workbook_bytes([row])


def make_chain(
    api: Caller,
    db: Session,
    rng: random.Random,
    number: int,
    now: datetime,
    options: dict[str, int] | None = None,
) -> str:
    """한 건을 만든다. 돌려주는 값: 만든 단계(문구). options = 가상 가격 기준의 코드 → id."""
    from app.models import CadFile, ProductionOrder
    from simulator.orders import CUSTOMERS, ITEMS

    year = now.strftime("%y")
    order_no = f"VQO-{year}-{number:04d}"
    drawing_no = f"VQD-{year}-{number:04d}"
    spec = spec_for(rng, drawing_no)
    customer_code, customer_name = rng.choice(CUSTOMERS)
    item_code = next(code for code, _name, unit in ITEMS if unit == "EA")
    if db.scalar(select(ProductionOrder.id).where(ProductionOrder.order_no == order_no)):
        return "이미 있음(건너뜀)"

    # 1. 도면 업로드 → 처리 → Feature 확정
    file_name = f"{drawing_no}_vessel.dxf"
    status, uploaded = api.call(
        "POST",
        "/qte/cad-files",
        files={"file": (file_name, vessel_dxf_bytes(spec), "application/dxf")},
        fields={"data_source": "synthetic"},
        allow=(409,),
    )
    if status == 409:  # 앞선 실행이 도면까지만 만들고 끊긴 경우: 같은 파일을 찾아 이어 간다
        db.rollback()
        file_id = db.scalar(select(CadFile.id).where(CadFile.file_name == file_name))
        if file_id is None:
            raise FlowError("같은 도면이 이미 있지만 찾지 못했습니다.")
    else:
        file_id = uploaded["id"]
    engine = db.get_bind()
    assert isinstance(engine, Engine)
    process_queued_jobs(engine)
    detail = wait_for_job(api, file_id)
    if detail["job_status"] != "succeeded":
        raise FlowError(f"도면 처리가 끝나지 않았습니다({detail['job_status']}).")
    features = {f["name"]: f for f in detail["features"]}
    if features.get("model_code", {}).get("status") != "confirmed":
        api.call(
            "PATCH",
            f"/qte/cad-files/{file_id}/features/model_code",
            {"value": MODEL_CODE, "set_value": True, "confirm": True},
        )
    for name in REQUIRED_FEATURES:
        if features.get(name, {}).get("status") != "confirmed":
            api.call("PATCH", f"/qte/cad-files/{file_id}/features/{name}", {"confirm": True})

    # 2. BOM → 견적서(견적번호는 서버가 부여)
    _, bom = api.call("POST", f"/qte/cad-files/{file_id}/bom")
    # 견적 구조면 견적별 입력(가상 운반·설치 금액, 회사 기본 관리비·이윤)을 넣어 다시 계산한다
    _, cost = api.call("GET", f"/qte/boms/{bom['id']}/quote")
    if cost["structure"] == "quote_structure":
        ids = options or {}
        chosen = [SYNTHETIC_PANEL] + ([SYNTHETIC_AGITATOR] if spec.agitator else [])
        selections: list[dict[str, Any]] = [
            {"option_id": ids[code]} for code in chosen if code in ids
        ]
        if number % 2 == 0 and SYNTHETIC_LOADCELL in ids:  # 짝수 건에는 합계 밖 옵션도 하나
            selections.append({"option_id": ids[SYNTHETIC_LOADCELL], "quantity": "4"})
        api.call(
            "PUT",
            f"/qte/boms/{bom['id']}/quote",
            {
                **cost["inputs"],
                "transport_amount": str(SYNTHETIC_TRANSPORT),
                "selections": selections,
            },
        )
    _, document = api.call(
        "POST",
        f"/qte/boms/{bom['id']}/quote-documents",
        {"quantity": 1, "customer_name": customer_name, "remarks": QUOTE_REMARKS},
    )
    quote_no = document["quote_no"]

    # 3. 그 도면번호·견적번호를 적은 가상 수주 → 확정
    ordered = now - timedelta(days=75 - number * 4)
    unit_price = Decimal(document["unit_price"]) if document.get("unit_price") else None
    row = [
        order_no, 1, ordered.date(), customer_code, item_code, 1, None, unit_price,
        (ordered + timedelta(days=59)).date(), drawing_no, quote_no, ORDER_REMARKS,
    ]  # fmt: skip
    _, batch = api.call(
        "POST",
        "/hub/order-imports",
        files={"file": (f"{order_no}.xlsx", order_workbook(row), XLSX)},
        fields={"data_source": "synthetic"},
    )
    api.call("POST", f"/hub/order-imports/{batch['id']}/confirm")

    # 4. 제작 건 → 작업지시 → 공정 → 검사 → 출하 → 클레임
    _, order = api.call(
        "POST",
        "/prc/orders",
        {
            "order_no": order_no,
            "order_confirmed_at": _iso(ordered),
            "product_name": f"반응기 {spec.capacity_l:,}L",
        },
    )
    work_order_at = ordered + timedelta(days=5)
    api.call("POST", f"/prc/orders/{order['id']}/work-order", {"confirmed_at": _iso(work_order_at)})
    progress = PROGRESS[min(number, len(PROGRESS)) - 1]
    _, processes = api.call("GET", f"/prc/orders/{order['id']}")
    codes = [p["process_code"] for p in processes["processes"]]
    done = len(codes) if progress != "in_progress" else max(1, len(codes) // 2)
    cursor = work_order_at
    step = timedelta(days=4)
    for index, code in enumerate(codes[:done]):
        started = cursor + timedelta(hours=2)
        ended = started + step
        last_open = progress == "in_progress" and index == done - 1
        if started > now:
            break
        api.call(
            "PUT",
            f"/prc/orders/{order['id']}/processes/{code}",
            {
                "started_at": _iso(started),
                "ended_at": None if last_open or ended > now else _iso(ended),
            },
        )
        cursor = ended
    if progress == "in_progress" or cursor > now:
        return f"{quote_no} · 공정 중"
    _, listing = api.call("GET", "/shp/inspections?page_size=1")
    for kind in listing["types"]:
        if kind["required_for_shipment"]:
            api.call(
                "POST",
                "/shp/inspections",
                {
                    "inspection_type": kind["code"],
                    "target_no": order_no,
                    "result": "pass",
                    "inspected_at": _iso(min(cursor + timedelta(hours=3), now)),
                    "inspector": INSPECTOR_NAME,
                },
            )
    if progress == "inspected":
        return f"{quote_no} · 검사 합격(출하 전)"
    _, shipment = api.call(
        "POST",
        "/shp/shipments",
        {
            "production_order_id": order["id"],
            "shipped_at": _iso(min(cursor + timedelta(days=1), now)),
        },
    )
    if progress == "claimed":
        _, claims = api.call("GET", "/shp/claims?page_size=1")
        api.call(
            "POST",
            "/shp/claims",
            {
                "product_lot_no": shipment["product_lot_no"],
                "received_on": now.date().isoformat(),
                "claim_type": claims["types"][0]["code"],
                "description": CLAIM_DESCRIPTION,
            },
        )
        return f"{quote_no} · 출하 · 클레임"
    return f"{quote_no} · 출하"


def run(api: Caller, db: Session, count: int, now: datetime, seed: int = SEED) -> list[str]:
    """건마다 "수주번호: 만든 단계" 한 줄. 같은 (seed, count)이면 같은 도면·같은 번호다."""
    rng = random.Random(seed)  # noqa: S311 (가상 데이터, 보안 용도 아님)
    lines = []
    if ensure_baseline(api, db):
        lines.append("표준 BOM·단가를 넣고 산식을 채웠습니다.")
    options = ensure_options(api)
    for number in range(1, count + 1):
        db.rollback()
        made = make_chain(api, db, rng, number, now, options)
        lines.append(f"VQO-{now:%y}-{number:04d}: {made}")
    return lines


def main(argv: list[str] | None = None) -> int:
    from app.config import get_settings
    from app.db import get_engine
    from simulator.orders import seed_master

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
    api = Api(os.environ.get("FLOW_BASE_URL", "http://127.0.0.1:8000"))
    try:
        api.call("POST", "/auth/login", {"login_id": login_id, "password": password})
        seed_master()
        with Session(get_engine()) as db:
            for line in run(api, db, args.count, business_now()):
                print(line)
    except FlowError as exc:
        print(f"오류: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
