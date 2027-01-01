"""시연 자료 다시 넣기: 업무 자료를 비우고 오늘 날짜 기준으로 다시 채운다(ADM-04, PRC-01).

사람은 `scripts/demo_reset.sh <회사>`로 돌린다. 그 스크립트가 회사 이름을 직접 입력받고, DB를
백업하고, 여기의 명령을 부르고, 실패하면 백업으로 되돌린다. 이 모듈만 따로 부르지 않는다.

  python -m simulator.demo_reset preview --company <회사>   지울 자료의 수(바꾸지 않는다)
  python -m simulator.demo_reset fill --company <회사>      비우고 다시 채운다
  python -m simulator.demo_reset accounts --company <회사>  계정이 그대로인지 견줄 값 한 줄

- 가상 데이터 환경에서만 돈다. 설정, DB 표식, 행의 출처를 모두 보고 하나라도 실제 자료면 거부한다.
- 남기는 것: 로그인 계정과 비밀번호, 감사 기록, 기준정보(거래처·품목·단가·표준 BOM), 문서 색인,
  Agent 기록, 알림 규칙, 설비 자료. 설비 상태 전용 DB에는 접속하지 않는다.
- 채우는 것: 수주·입고·공정·검사·출하·클레임(simulator.eto), 회사별 도면·견적 흐름
  (simulator/<회사>/demo.py), 현장 화면의 오늘 작업(simulator.field_today).
"""

import argparse
import hashlib
import importlib
import os
import sys
from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import Engine, func, literal_column, select, text
from sqlalchemy.orm import Session

from app.company import final_process_code, profile_for
from app.config import Settings, get_settings
from app.data_environment import DataEnvironmentMismatch, precheck
from app.db import get_engine
from app.models import Base, ProductionOrder, SystemEnvironment, User
from app.trace import TIME_ZONE, local_date, order_finished
from simulator import eto, field_today
from simulator.company_modules import company_module
from simulator.flow_api import Api, Caller, FlowError
from simulator.orders import seed_master

# 비우는 표: 이 명령이 다시 채우거나, 그 자료에 딸린 표
CLEARED = frozenset(
    {
        "order_import_batches",
        "order_import_files",
        "order_import_rows",
        "sales_orders",
        "quote_history_drawings",
        "cad_files",
        "cad_file_contents",
        "cad_jobs",
        "cad_extractions",
        "cad_features",
        "cad_feature_edits",
        "cad_vision_runs",
        "cad_autodesk_runs",
        "cad_drawing_answers",
        "generated_boms",
        "generated_bom_lines",
        "rule_quotes",
        "rule_quote_lines",
        "quote_documents",
        "production_orders",
        "work_order_lines",
        "work_order_revisions",
        "material_lots",
        "material_usages",
        "inbound_plans",
        "process_results",
        "inspections",
        "inspection_requirements",
        "inspection_files",
        "measurements",
        "shipments",
        "shipment_lines",
        "claims",
        "order_drawings",
        "field_jobs",
        "field_job_checks",
        "field_job_materials",
        "field_work_segments",
        "sites",
        "site_drawings",
        "member_lists",
        "member_list_lines",
        "site_quotes",
        "site_quote_lines",
        "estimates",
        "estimate_values",
        "estimate_value_edits",
        "notifications",
        "notification_reads",
    }
)
# 남기는 표. 새 표가 생기면 둘 가운데 한 곳에 적는다(적지 않으면 실행을 거부하고 테스트가 깨진다)
KEPT = frozenset(
    {
        "users",
        "sessions",
        "login_attempts",
        "audit_logs",
        "system_environment",
        "system_settings",
        "items",
        "customers",
        "baseline_import_batches",
        "baseline_import_sheets",
        "baseline_import_rows",
        "code_values",
        "locations",
        "processes",
        "product_models",
        "bom_templates",
        "bom_template_lines",
        "quote_rates",
        "quote_option_prices",
        "quote_work_standards",
        "quote_part_prices",
        "drawings",
        "drawing_revisions",
        "drawing_order_links",
        "quote_history",
        "member_specs",
        "spec_mappings",
        "weight_rates",
        "unit_prices",
        "grade_rates",
        "customer_price_terms",
        "thickness_rules",
        "transport_rates",
        "work_conditions",
        "work_standards",
        "quality_standards",
        "kpi_targets",
        "training_exports",
        "notification_rules",
        "rag_documents",
        "rag_chunks",
        "rag_embedding_requests",
        "agent_questions",
        "agent_model_requests",
        "agent_tool_calls",
        "equipment_telemetry",
        "iot_rejected_messages",
        "equipment_status_bits",
        "ext_status_snapshots",
        "ext_status_minutes",
        "ext_status_cursors",
        "ext_status_alarm_events",
    }
)
# 결과로 보여 줄 표(두 번 돌렸을 때 같은지 견준다)
SHOWN = (
    ("production_orders", "작업지시"),
    ("material_lots", "원자재 LOT"),
    ("process_results", "공정 실적"),
    ("inspections", "검사"),
    ("shipments", "출하"),
    ("claims", "클레임"),
    ("cad_files", "도면"),
    ("sites", "현장"),
    ("member_lists", "부재 목록"),
    ("estimates", "견적"),
    ("field_jobs", "현장 작업"),
)
TOOL_LOGIN = "e2e_admin"  # 자료를 넣을 때만 켜는 점검용 계정


class Refused(Exception):
    """실행을 거부하는 이유(고정 문구)."""


def check(engine: Engine, settings: Settings, company: str) -> None:
    """가상 자료를 다시 넣어도 되는 곳인지 본다. 하나라도 아니면 Refused."""
    if settings.data_kind != "synthetic":
        raise Refused("실제 자료 환경입니다(DATA_KIND). 실행하지 않습니다.")
    if company != settings.company:
        raise Refused("입력한 회사 이름이 이 서버의 회사와 다릅니다. 실행하지 않습니다.")
    try:
        precheck(engine, settings.company, settings.data_kind)
    except DataEnvironmentMismatch:
        raise Refused("DB의 표식이 이 서버의 설정과 다릅니다. 실행하지 않습니다.") from None
    names = set(Base.metadata.tables)
    if names != CLEARED | KEPT:
        raise Refused("비울지 남길지 정하지 않은 표가 있습니다. 실행하지 않습니다.")
    with Session(engine) as db:
        marker = db.execute(select(SystemEnvironment.company, SystemEnvironment.data_kind)).first()
        if marker is None or tuple(marker) != (company, "synthetic"):
            raise Refused("DB에 이 회사의 표식이 없습니다. 실행하지 않습니다.")
        for table in Base.metadata.sorted_tables:
            column = table.c.get("data_source")
            if column is not None and db.scalar(
                select(literal_column("1")).select_from(table).where(column == "real").limit(1)
            ):
                raise Refused("실제 자료로 표시된 행이 있습니다. 실행하지 않습니다.")


def _counts(engine: Engine, names: list[str]) -> dict[str, int]:
    with Session(engine) as db:
        return {
            name: db.scalar(select(func.count()).select_from(Base.metadata.tables[name])) or 0
            for name in names
        }


def clear(engine: Engine) -> None:
    """업무 자료를 한 번에 비운다. 남길 표가 비울 표를 가리키면 DB가 거부한다(CASCADE 없음)."""
    with engine.begin() as connection:
        connection.execute(text(f"TRUNCATE {', '.join(sorted(CLEARED))}"))


def fill(api: Caller, engine: Engine, settings: Settings, now: datetime) -> list[str]:
    """오늘 날짜 기준으로 채운다. now는 업무 시간대의 지금."""
    profile = profile_for(settings)
    final = final_process_code(profile)
    today = now.date()
    lines: list[str] = []
    try:
        scenario = importlib.import_module(f"app.companies.{settings.company}.eto_scenario")
    except ModuleNotFoundError:
        raise Refused("이 회사에는 가상 데이터 시나리오가 없습니다.") from None
    data = eto.generate(
        scenario.SCENARIO,
        outsourced=frozenset(p.code for p in profile.standard_processes if p.outsourced),
        claim_types=tuple(profile.claim_types),
        anchor=today,
        until=eto.last_cutoff(now),
        final_process=final,
    )
    with Session(engine) as db, db.begin():
        eto.load(db, data, settings.data_kind)
        eto.load_plans(db, data, settings.data_kind)
    seed_master()
    module = company_module(settings.company, "demo")
    if module is not None:
        lines += module.fill(api, engine, settings, now)
    if profile.field_screens is not None:
        lines += field_today.run(api, engine, now, final or "")
    return lines


def report(engine: Engine, settings: Settings) -> list[str]:
    counts = _counts(engine, [name for name, _ in SHOWN])
    shown = " · ".join(f"{label} {counts[name]:,}" for name, label in SHOWN if counts[name])
    final = final_process_code(profile_for(settings))
    with Session(engine) as db:
        late = db.scalar(
            select(func.count(ProductionOrder.order_no.distinct())).where(
                ProductionOrder.due_date < select(local_date(func.now())).scalar_subquery(),
                ~order_finished(final),
            )
        )
    return [f"넣은 자료: {shown}", f"납기 지난 수주: {late}건"]


def account_line(engine: Engine) -> str:
    """점검용 계정을 뺀 모든 계정의 수와 지문(아이디·비밀번호 해시·역할·사용 여부를 섞은 값)."""
    digest = hashlib.sha256()
    with Session(engine) as db:
        rows = db.execute(
            select(User.login_id, User.password_hash, User.role, User.is_active, User.display_name)
            .where(User.login_id != TOOL_LOGIN)
            .order_by(User.login_id)
        ).all()
    for row in rows:
        digest.update(repr(tuple(row)).encode())
    return f"계정 {len(rows)}개 {digest.hexdigest()[:16]}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m simulator.demo_reset")
    parser.add_argument("action", choices=("preview", "fill", "accounts"))
    parser.add_argument("--company", required=True)
    args = parser.parse_args(argv)
    settings, engine = get_settings(), get_engine()
    try:
        check(engine, settings, args.company)
        if args.action == "accounts":
            print(account_line(engine))
            return 0
        if args.action == "preview":
            counts = _counts(engine, sorted(CLEARED))
            print(f"비우고 다시 넣을 자료: {sum(counts.values()):,}줄")
            print("  " + " · ".join(f"{label} {counts[n]:,}" for n, label in SHOWN if counts[n]))
            print("화면에서 직접 넣은 도면·견적·실적도 함께 지워집니다(백업에는 남습니다).")
            print("그대로 두는 것: 로그인 계정, 감사 기록, 기준정보, 문서, 설비 자료")
            return 0
        login_id = os.environ.get("FLOW_LOGIN_ID", "")
        password = os.environ.get("E2E_PASSWORD", "")
        if not login_id or not password:
            raise Refused("FLOW_LOGIN_ID, E2E_PASSWORD 환경변수가 필요합니다.")
        # 비우기 전에 로그인부터 해 본다(로그인이 안 되면 아무것도 지우지 않는다)
        api: Any = Api(os.environ.get("FLOW_BASE_URL", "http://127.0.0.1:8000"))
        api.call("POST", "/auth/login", {"login_id": login_id, "password": password})
        api.call("GET", "/auth/me")
        clear(engine)
        for line in fill(api, engine, settings, datetime.now(UTC).astimezone(ZoneInfo(TIME_ZONE))):
            print(line)
        for line in report(engine, settings):
            print(line)
    except (Refused, FlowError) as exc:
        print(f"오류: {exc}", file=sys.stderr)
        return 2 if isinstance(exc, Refused) else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
