"""가상 현장 흐름(이 회사 전용): 기준정보 → 현장 → 현장 도면 → 부재 목록 초안.

화면과 같은 API를 부른다.

  python -m simulator.site_flow        (FLOW_LOGIN_ID, E2E_PASSWORD 환경변수가 필요하다)

가상 데이터 환경에서만 돈다. 규격·단중·단가·대응표·현장 이름은 모두 지은 값이다(실제 값이 아니다).
- 기준정보: 가상 규격(도면용 3개 + 견적용 1개)과 단중, 대응표 1줄(도면 3.0t → 견적 2.8t),
  일반 kg 단가, 첫 거래처의 협의 단가 1줄, 볼트 단가.
- 현장 1곳에 고객 원본 도면 2장(부재표 방식 1장, 단품도 방식 1장)을 올리고 바로 처리한다.
  부재 목록은 초안 상태로 둔다(검토·확정·견적은 화면에서 한다).
이미 같은 이름의 가상 현장이 있으면 아무것도 하지 않는다(여러 번 돌려도 한 벌만 있다).
- 현장을 처음 만든 DB에는 끝에 설비 상태 화면의 "라인 상태" 묶음에 보일 흉내 자료도 넣는다
  (REQ-IOT, simulator/onetouch/status_server.py의 seed).
"""

import os
import sys
import time
from datetime import date, timedelta
from typing import Any

from simulator.flow_api import Api, Caller, FlowError, process_queued_jobs
from simulator.onetouch import site_cad, status_server
from simulator.orders import CUSTOMERS

# 현장·규격·품목 이름은 지어낸 것이고 실제 현장·회사를 가리키지 않는다. 이름에 "가상"을 넣지 않는다
# (2026-12-23 PM 결정: 화면에 표시하지 않는다). 생성기 자료인지는 행의 data_source로 구분한다.
SITE_NAME = "해담 물류센터 A동"
FIRST_SEEN = date(2026, 4, 7)
QUOTE_SPEC = "C-120x60x2.8"
# (규격 코드, 가상 규격, 단중 kg/m) — 단중은 지은 값이다
SPECS: tuple[tuple[str, site_cad.MemberSpecText, str], ...] = (
    ("C-120x60x3.0", site_cad.CHANNEL, "6.1"),
    ("C-120x60x2.6", site_cad.CHANNEL_THIN, "5.3"),
    ("SQ-80x80x3.0", site_cad.TUBE, "7.0"),
)
UNIT_ITEM = ("볼트세트", "볼트 세트")
ALREADY_THERE = "가상 현장이 이미 있습니다. 아무것도 하지 않았습니다."
WAIT_TRIES = 30
WAIT_SECONDS = 2


def _spec_body(code: str, spec: site_cad.MemberSpecText, thickness: str, weight: str) -> Any:
    return {
        "spec_code": code,
        "shape": spec.shape,
        "height": str(spec.height),
        "width": str(spec.width),
        "thickness": thickness,
        "unit_weight_kg_per_m": weight,
    }


def seed_masters(api: Caller) -> None:
    for code, spec, weight in SPECS:
        api.call("POST", "/qte/member-specs", _spec_body(code, spec, spec.thickness, weight))
    api.call("POST", "/qte/member-specs", _spec_body(QUOTE_SPEC, site_cad.CHANNEL, "2.8", "5.7"))
    # 대응표는 거래처별이다: 첫 거래처에만 둔다
    mapping = {
        "customer_code": CUSTOMERS[0][0],
        "drawing_spec_code": SPECS[0][0],
        "quote_spec_code": QUOTE_SPEC,
        "note": "3.0t 도면은 2.8t로 견적",
    }
    api.call("POST", "/qte/spec-mappings", mapping)
    for code in (QUOTE_SPEC, SPECS[1][0], SPECS[2][0]):
        rate = {
            "spec_code": code,
            "valid_from": "2026-01-01",
            "material_cost_per_kg": "1000",
            "processing_cost_per_kg": "300",
        }
        api.call("POST", "/qte/weight-rates", rate)
    negotiated = {
        "spec_code": QUOTE_SPEC,
        "customer_code": CUSTOMERS[0][0],
        "valid_from": "2026-03-01",
        "material_cost_per_kg": "950",
        "processing_cost_per_kg": "300",
    }
    api.call("POST", "/qte/weight-rates", negotiated)
    unit = {
        "item_code": UNIT_ITEM[0],
        "item_name": UNIT_ITEM[1],
        "valid_from": "2026-01-01",
        "material_cost_each": "250",
        "processing_cost_each": "50",
    }
    api.call("POST", "/qte/unit-prices", unit)


def rate_workbook_bytes() -> bytes:
    """가상 kg 단가표 엑셀(단가표 올리기 화면 확인용).

    가상 현장 흐름의 규격에 새 적용일의 단가를 넣는다.
    """
    import io

    from openpyxl import Workbook

    from app.qte_rate_import_api import HEADERS

    workbook = Workbook()
    sheet = workbook.active
    assert sheet is not None
    sheet.append(list(HEADERS))
    for code in (QUOTE_SPEC, SPECS[1][0], SPECS[2][0]):
        sheet.append([code, None, date(2026, 7, 1), None, 1050, 310, None])
    sheet.append([QUOTE_SPEC, CUSTOMERS[1][0], date(2026, 7, 1), date(2026, 12, 31), 990, 310, -20])
    stream = io.BytesIO()
    workbook.save(stream)
    return stream.getvalue()


def run(api: Caller, process: Any) -> list[str]:
    """process(): 대기 중인 도면 처리 작업을 돌리는 함수(실행 때는 이 프로세스에서 바로)."""
    _, sites = api.call("GET", "/qte/sites")
    if any(site["name"] == SITE_NAME for site in sites["items"]):
        return [ALREADY_THERE]
    seed_masters(api)
    return [draft_site(api, process, SITE_NAME, CUSTOMERS[0][0], FIRST_SEEN, site_cad.DEMO_MEMBERS)]


def draft_site(
    api: Caller,
    process: Any,
    site_name: str,
    customer_code: str,
    first_seen: date,
    members: tuple[site_cad.SiteMember, ...],
) -> str:
    """현장 1곳: 도면 2장(부재표에 앞 4줄, 단품도에 나머지)을 올려 부재 목록 초안까지 만든다."""
    body = {
        "customer_code": customer_code,
        "name": site_name,
        "first_seen_on": first_seen.isoformat(),
    }
    _, site = api.call("POST", "/qte/sites", body)
    table_day, piece_day = first_seen - timedelta(days=6), first_seen - timedelta(days=4)
    drawings = (
        (site_cad.TABLE_FILE_NAME, site_cad.table_dxf_bytes(members[:4]), table_day.isoformat()),
        (site_cad.PIECE_FILE_NAME, site_cad.piece_dxf_bytes(members[4:]), piece_day.isoformat()),
    )
    for name, content, day in drawings:
        api.call(
            "POST",
            f"/qte/sites/{site['id']}/drawings",
            files={"file": (name, content, "application/octet-stream")},
            fields={"kind": "original", "file_date": day},
        )
    process()
    # 도면 처리기가 따로 도는 환경에서는 처리가 조금 뒤에 끝난다. 초안이 나올 때까지 잠깐 기다린다
    for _ in range(WAIT_TRIES):
        _, lists = api.call("GET", f"/qte/sites/{site['id']}/member-lists")
        if lists["items"] and lists["items"][0]["line_count"] == len(members):
            break
        time.sleep(WAIT_SECONDS)
        process()
    if len(lists["items"]) != 1 or lists["items"][0]["line_count"] != len(members):
        raise FlowError("가상 현장 도면에서 부재 목록 초안이 기대한 줄 수로 만들어지지 않았습니다.")
    return (
        f"현장 {site['site_no']} · 도면 {len(drawings)}장 · "
        f"부재 목록 초안 {lists['items'][0]['line_count']}줄"
    )


LARGE_SITE_NAME = "다솜 물류창고 신축 현장"
LARGE_ZONES = ("가동", "나동", "다동", "라동")
LARGE_LINES = 100


def run_large(api: Caller, first_seen: date = FIRST_SEEN) -> list[str]:
    """부재 100줄(구역 4곳)짜리 가상 현장: 긴 견적 화면을 확인하는 자료다(지은 값).

    협의 단가가 없는 두 번째 거래처의 현장이라 kg 단가가 일반 단가(추정)로 나온다.
    부재 목록은 확정해 둔다. 이미 있으면 아무것도 하지 않는다.
    """
    _, sites = api.call("GET", "/qte/sites")
    if any(site["name"] == LARGE_SITE_NAME for site in sites["items"]):
        return ["가상 대형 현장이 이미 있습니다. 아무것도 하지 않았습니다."]
    body = {
        "customer_code": CUSTOMERS[1][0],
        "name": LARGE_SITE_NAME,
        "first_seen_on": first_seen.isoformat(),
    }
    _, site = api.call("POST", "/qte/sites", body)
    marks = ("G", "P", "B")
    lines = [
        {
            "zone": LARGE_ZONES[index * len(LARGE_ZONES) // LARGE_LINES],
            "name": f"{marks[index % 3]}{index + 1}",
            "spec_code": SPECS[index % 3][0],
            "length_mm": str(1500 + 37 * index),
            "quantity": str(4 + index % 9),
        }
        for index in range(LARGE_LINES)
    ]
    _, made = api.call("POST", f"/qte/sites/{site['id']}/member-lists", {"lines": lines})
    api.call("POST", f"/qte/member-lists/{made['id']}/confirm")
    return [f"현장 {site['site_no']} · 부재 목록 {LARGE_LINES}줄(구역 {len(LARGE_ZONES)}곳, 확정)"]


def main(argv: list[str] | None = None) -> int:
    from app.config import get_settings
    from app.db import get_engine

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
        made = run(api, lambda: process_queued_jobs(get_engine(), settings))
        for line in made:
            print(line)
        for line in run_large(api):
            print(line)
    except FlowError as exc:
        print(f"오류: {exc}", file=sys.stderr)
        return 1
    # 설비 상태 화면(DSH-03)의 "라인 상태" 묶음에 보일 흉내 자료도 여기서 넣는다(REQ-IOT).
    # 화면 자동 테스트의 준비(scripts/dev.sh e2e)가 회사 생성기 가운데 이 흐름을 부르기 때문이다.
    # - 현장을 이번에 처음 만든 DB(새 DB)에만 넣는다. 이미 쓰고 있는 가상 DB에 라인 자료가 갑자기
    #   생기지 않게 한다(수집기가 돌지 않으면 설비 화면에 "수신 끊김"으로 보인다). 쓰고 있는 DB에
    #   넣으려면 `python -m simulator.onetouch.status_server seed`를 직접 돌린다.
    # - 수집기가 이미 돌고 있으면(종료 코드 2) 수집기가 채우므로 건너뛴다. 수집 실패(1)만 오류다.
    if made != [ALREADY_THERE]:
        if status_server.seed(get_engine(), settings, status_server.SEED_MINUTES) == 1:
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
