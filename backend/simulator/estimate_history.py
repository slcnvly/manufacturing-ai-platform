"""가상 견적 이력(QTE-03): 확정한 가상 견적을 몇 건 만들어 다음 견적에 추천값이 나오게 한다.

화면과 같은 API로 만든다: 견적 만들기 → 없음(빨강) 칸에 가상 값 넣기 → 추정 한꺼번에 확인 → 확정.
넣을 가상 값(묶음·칸별)은 회사 폴더(simulator/<회사>/estimate_history.py)에 있다.

실행: python -m simulator.estimate_history
견적 작성 도구가 없는 회사에는 이 생성기가 없다(종료 코드 3, 아무것도 만들지 않는다).
"""

import os
import sys
from collections.abc import Mapping
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from simulator.company_modules import run as run_company
from simulator.eto import business_today
from simulator.flow_api import Api, Caller, FlowError

DEFAULT_COUNT = 4
# 확정에 필요한 머리 칸이 비어 있을 때 넣는 가상 값(칸 이름 → 글)
HEAD_TEXT = {"customer_name": "해담산업", "validity": "견적일로부터 30일"}
# 지난 견적 사이의 간격(일). 추천 기간(설정값) 안에 들어가게 짧게 둔다
STEP_DAYS = 45
# 건마다 값을 조금씩 다르게 한다(추천 근거의 최소~최대가 보이게)
STEP_PERCENT = Decimal("4")
TEXT_VALUE = "별도 협의"

Values = Mapping[tuple[str, str], Decimal]


def _fill(api: Caller, estimate: dict[str, Any], values: Values, factor: Decimal) -> None:
    """없음 칸에 가상 값을 넣는다. 넣을 값이 없는 칸은 "0이 맞음"으로 확인한다."""
    base = f"/qte/estimates/{estimate['id']}/values"
    for section in estimate["sections"]:
        for line in section["lines"]:
            for cell in line["cells"]:
                if cell["state"] != "missing":
                    continue
                if cell["kind"] == "text":
                    body: dict[str, Any] | None = {"text_value": TEXT_VALUE}
                else:
                    value = values.get((section["key"], cell["field"]))
                    body = None if value is None else {"value": str(round(value * factor))}
                code = 422
                if body is not None:
                    code, _ = api.call("PATCH", f"{base}/{cell['id']}", body, allow=(422,))
                if code == 422:
                    api.call("POST", f"{base}/{cell['id']}/zero-ok")


def run(api: Caller, values: Values, today: date, count: int = DEFAULT_COUNT) -> list[str]:
    _, done = api.call("GET", "/qte/estimates?status=confirmed")
    if done["items"]:
        return ["확정한 견적이 이미 있습니다. 아무것도 하지 않았습니다."]
    _, kit = api.call("GET", "/qte/estimate-kit")
    made = 0
    for source_type in kit["source_types"]:
        _, sources = api.call("GET", f"/qte/estimate-sources?source_type={source_type}")
        # 먼저 끝낼 일이 남은 자료로는 확정 견적을 만들지 않는다(작업지시로 이어지지 않는다)
        items = [i for i in sources["items"] if not i.get("first_step")] or sources["items"]
        if not items:
            continue
        for index in range(count):
            body = {
                "source_type": source_type,
                "source_id": items[index % len(items)]["source_id"],
                "quote_date": (today - timedelta(days=STEP_DAYS * (count - index))).isoformat(),
                # 자료가 적으면 같은 자료로 여러 건을 만든다
                "again": True,
            }
            _, estimate = api.call("POST", "/qte/estimates", body)
            _fill(api, estimate, values, 1 + STEP_PERCENT * index / 100)
            _, now = api.call("POST", f"/qte/estimates/{estimate['id']}/accept-estimated")
            # 확정에 필요한 머리 칸(받는 곳, 유효기간 등)이 비어 있으면 가상 값으로 채운다
            head = {
                missing["key"]: HEAD_TEXT.get(missing["key"], TEXT_VALUE)
                for missing in now.get("head_missing") or []
            }
            if head:
                api.call("PATCH", f"/qte/estimates/{estimate['id']}", head)
            code, _ = api.call("POST", f"/qte/estimates/{estimate['id']}/confirm", allow=(409, 422))
            if code != 200:
                raise FlowError("가상 견적을 확정하지 못했습니다(확인이 남은 칸이 있습니다).")
            made += 1
    if made == 0:
        return ["견적을 시작할 자료가 없습니다. 가상 도면 흐름을 먼저 만드세요."]
    return [f"확정한 가상 견적 {made}건"]


def main_with(values: Values, argv: list[str] | None = None) -> int:
    """회사 폴더의 생성기가 부른다: 가상 환경인지 보고, 로그인해서 run()을 돌린다."""
    from app.config import get_settings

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
        # 기준일은 화면이 "오늘"로 보는 날(업무 시간대)이다. 컨테이너 시계(UTC)의 날짜가 아니다
        for line in run(api, values, business_today()):
            print(line)
    except FlowError as exc:
        print(f"오류: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(run_company("estimate_history"))
