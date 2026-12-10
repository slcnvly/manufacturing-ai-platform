"""BOM 생성(QTE-04)·규칙 원가(QTE-03) 테스트.

모두 가상(synthetic) 데이터다: 가상 양식(simulator/baseline.py) + 가상 도면(simulator/cad.py) +
가상 산식(simulator/qte.py). 금액·수량은 Decimal로 정확히 비교한다.
"""

from decimal import ROUND_HALF_UP, Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from app.config import get_settings
from app.qte_bom import ConfigError, kg_from_volume, material_key, parse_pairs, round_amount
from app.qte_formula import PI
from tests.baseline_helpers import confirm_all
from tests.baseline_helpers import upload_ok as baseline_upload_ok
from tests.companies.kyungdong.company_generators import (
    VesselSpec,
    seed_formulas,
    vessel_dxf_bytes,
    workbook_bytes,
)
from tests.companies.kyungdong.test_qte_cad import MakeClient, detail, patch, run_worker, upload_ok
from tests.helpers import CSRF, audit_rows, execute, holds_number
from tests.order_helpers import admin_client, override_settings, role_client

REQUIRED = ("material", "shell_inner_diameter_mm", "shell_height_mm", "shell_thickness_mm")


def setup_baseline(client: TestClient, engine: Engine, *, formulas: bool = True) -> None:
    assert confirm_all(client, baseline_upload_ok(client, workbook_bytes())).status_code == 200
    if formulas:
        with Session(engine) as db:
            assert seed_formulas(db, get_settings()) == 3
            db.commit()


def ready_drawing(
    client: TestClient, engine: Engine, spec: Any = None, model: str | None = None
) -> int:
    """가상 도면 업로드 → 처리 → BOM 필수 Feature 확정."""
    file_id: int = upload_ok(
        client, vessel_dxf_bytes(spec), f"{(spec or VesselSpec()).drawing_no}.dxf"
    )["id"]
    run_worker(engine)
    if model is None:
        assert patch(client, file_id, "model_code", confirm=True).status_code == 200
    else:
        response = patch(client, file_id, "model_code", value=model, set_value=True, confirm=True)
        assert response.status_code == 200
    for name in REQUIRED:
        assert patch(client, file_id, name, confirm=True).status_code == 200
    assert detail(client, file_id)["bom_ready"] is True
    return file_id


def make_bom(client: TestClient, file_id: int) -> dict[str, Any]:
    response = client.post(f"/qte/cad-files/{file_id}/bom", headers=CSRF)
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


def quote(client: TestClient, bom_id: int) -> dict[str, Any]:
    response = client.get(f"/qte/boms/{bom_id}/quote")
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def by_part(bom: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {line["part"]: line for line in bom["lines"]}


def won(value: Decimal) -> Decimal:
    return value.quantize(Decimal("1"), rounding=ROUND_HALF_UP)


# ---------------------------------------------------------------- 단위 계산


def test_qte03_weight_unit_conversion_hand_example() -> None:
    """QTE-03: 중량 = 부피(mm³) × 밀도(g/cm³) → kg. 손 계산 예시.

    1,000,000 mm³ = 1,000 cm³, × 7.93 g/cm³ = 7,930 g = 7.93 kg.
    D=1000, H=1000, t=10 동체: π × 1000 × 1000 × 10 = 31,415,926.54 mm³ = 31,415.93 cm³
    × 7.98 g/cm³ = 250,699.09 g = 250.699 kg.
    """
    assert kg_from_volume(Decimal("1000000"), Decimal("7.93")) == Decimal("7.93")
    shell = kg_from_volume(PI * 1000 * 1000 * 10, Decimal("7.98"))
    assert shell.quantize(Decimal("0.001")) == Decimal("250.699")


def test_qte03_amount_rounding_setting() -> None:
    """QTE-03: 금액 반올림 단위·방식은 설정값이다."""
    settings = get_settings()
    assert round_amount(settings, Decimal("1234.5")) == Decimal("1235")  # 기본 ROUND_HALF_UP, 1원
    down = settings.model_copy(update={"qte_amount_rounding": "ROUND_DOWN"})
    assert round_amount(down, Decimal("1234.5")) == Decimal("1234")
    tens = settings.model_copy(update={"qte_amount_quantum": Decimal("1E+1")})
    assert round_amount(tens, Decimal("1235")) == Decimal("1.24E+3")


def test_qte03_settings_pairs_and_material_key() -> None:
    """QTE-03: 밀도·상수 설정 형식 검사, 재질 이름 비교(STS = SUS)."""
    assert parse_pairs("SUS304=7.93, SS400 = 7.85", "X") == {
        "SUS304": Decimal("7.93"),
        "SS400": Decimal("7.85"),
    }
    for bad in ("SUS304", "SUS304=abc", "=1", "SUS304=-1", "SUS304=NaN"):
        with pytest.raises(ConfigError):
            parse_pairs(bad, "X")
    assert material_key("STS 316L") == material_key("SUS-316L") == "SUS316L"


# ---------------------------------------------------------------- 정상 경로(synthetic 전체 흐름)


def expected_quote(d: int, h: int, t: int) -> dict[str, Decimal]:
    """가상 단가(simulator/baseline.py)와 가상 산식(simulator/qte.py)으로 손 계산한 원가."""
    shell_kg = PI * d * h * t / 1000 * Decimal("7.98") / 1000
    head_kg = PI * (Decimal(d) / 2 + 50) * (Decimal(d) / 2 + 50) * t / 1000 * Decimal("7.98") / 1000
    lines = {
        "shell": won(shell_kg * 6500),
        "head": won(head_kg * 6500),
        "nozzle": won(Decimal("2.0") * 45000),  # 노즐 4개 × 0.5 m
        "motor": Decimal("2800000"),  # 기준 수량 1 EA
        "cut": won(Decimal(40) / 8 * 280000),  # 40 h ÷ 8 h/md
        "weld": won(Decimal("120.5") / 8 * 300000),
        "outsource": Decimal(0),  # 외주 공정 없음 → 0원 정상 계산
    }
    subtotal = sum(lines.values(), Decimal(0))
    lines["subtotal"] = subtotal
    lines["indirect"] = won(subtotal * 10 / 100)
    lines["total"] = subtotal + lines["indirect"]
    return lines


def test_qte04_qte03_full_flow(make_client: MakeClient, test_engine: Engine) -> None:
    """QTE-04·QTE-03 정상 경로: 도면 Feature → 산식 BOM → 중량 → 규칙 원가(완전)."""
    client = admin_client(make_client, test_engine)
    setup_baseline(client, test_engine)
    file_id = ready_drawing(client, test_engine)
    bom = make_bom(client, file_id)
    assert bom["status"] == "complete"
    assert bom["template_code"] == "VB-R1000"
    assert bom["data_source"] == "synthetic"
    assert bom["variables"]["D"] == "1100" and bom["variables"]["plate_width"] == "1219"
    parts = by_part(bom)
    shell = parts["동체(Shell)"]
    # π × 1100 × 1400 ÷ (1219 × 2438) = 1.628 → 올림 2장
    assert (shell["quantity"], shell["quantity_source"]) == ("2", "formula")
    assert shell["reference_formula"] == "π×D ÷ 판 폭"  # 경동식 원문 산식은 참고 메모
    assert Decimal(shell["weight_kg"]) == PI * 1100 * 1400 * 6 / 1000 * Decimal("7.98") / 1000
    head = parts["상부 경판"]
    assert (head["quantity"], head["quantity_source"], head["note"]) == (
        "1",
        "base",
        "산식 없음, 기준 수량 사용",
    )
    assert parts["노즐"]["quantity"] == "2"
    assert parts["구동부(모터·감속기)"]["note"] == "산식 없음, 기준 수량 사용"
    assert all(line["missing"] == [] for line in bom["lines"])
    # BOM 응답에는 단가·금액이 없다
    assert "amount" not in client.get(f"/qte/cad-files/{file_id}/bom").text
    assert bom["prices_visible"] is True and bom["quote_status"] == "complete"

    result = quote(client, bom["id"])
    expected = expected_quote(1100, 1400, 6)
    assert result["status"] == "complete"
    assert Decimal(result["subtotal_amount"]) == expected["subtotal"]
    assert Decimal(result["total_amount"]) == expected["total"]
    amounts = [Decimal(line["amount"]) for line in result["lines"]]
    assert amounts == [
        expected[k]
        for k in ("shell", "head", "nozzle", "motor", "cut", "weld", "outsource", "indirect")
    ]
    assert [line["kind"] for line in result["lines"]] == ["material"] * 4 + ["labor"] * 2 + [
        "outsource",
        "indirect",
    ]
    outsource = result["lines"][6]
    assert outsource["description"] == "외주 가공 · 외주 공정 없음"
    assert outsource["amount"] == "0" and outsource["missing"] == [] and outsource["notes"] == []
    assert result["settings_snapshot"]["amount_rounding"] == "ROUND_HALF_UP"
    assert result["needs_review"] is False and result["review_notes"] == []
    # DB에 저장된 값(Decimal)과 응답이 같다
    with test_engine.connect() as connection:
        total = connection.execute(
            text("SELECT total_amount FROM rule_quotes WHERE bom_id = :id"), {"id": bom["id"]}
        ).scalar_one()
    assert total == expected["total"]
    audits = audit_rows(test_engine, "qte_bom.generated")
    assert len(audits) == 1 and audits[0]["after"]["line_count"] == 4
    assert "amount" not in str(audits[0]["after"])


def test_qte04_drawing_dimension_changes_bom_and_cost(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """QTE-04·QTE-03: 도면 치수(D·H·t)가 바뀌면 BOM 수량과 원가가 바뀐다."""
    client = admin_client(make_client, test_engine)
    setup_baseline(client, test_engine)
    small = make_bom(client, ready_drawing(client, test_engine))
    big_spec = VesselSpec(
        inner_diameter_mm=1400, height_mm=1600, thickness_mm=8, drawing_no="VD-0009"
    )
    big = make_bom(client, ready_drawing(client, test_engine, big_spec, model="VM-R1000"))
    # π × 1400 × 1600 ÷ (1219 × 2438) = 2.368 → 3장
    assert by_part(small)["동체(Shell)"]["quantity"] == "2"
    assert by_part(big)["동체(Shell)"]["quantity"] == "3"
    small_total = Decimal(quote(client, small["id"])["total_amount"])
    big_total = Decimal(quote(client, big["id"])["total_amount"])
    assert small_total == expected_quote(1100, 1400, 6)["total"]
    assert big_total == expected_quote(1400, 1600, 8)["total"]
    assert big_total > small_total


def test_qte04_regenerate_keeps_history(make_client: MakeClient, test_engine: Engine) -> None:
    """QTE-04: Feature를 고쳐 다시 만들면 새 BOM이 생기고 최신이 조회된다(이전 BOM 유지)."""
    client = admin_client(make_client, test_engine)
    setup_baseline(client, test_engine)
    file_id = ready_drawing(client, test_engine)
    first = make_bom(client, file_id)
    response = patch(client, file_id, "shell_height_mm", value="3000", set_value=True, confirm=True)
    assert response.status_code == 200
    second = make_bom(client, file_id)
    assert second["id"] != first["id"]
    latest = client.get(f"/qte/cad-files/{file_id}/bom").json()
    assert latest["id"] == second["id"] and latest["variables"]["H"] == "3000"
    assert by_part(latest)["동체(Shell)"]["quantity"] == "4"  # π×1100×3000÷2971922 = 3.49 → 4
    assert quote(client, first["id"])["status"] == "complete"


# ---------------------------------------------------------------- 빠진 입력값·템플릿 없음


def test_qte03_missing_inputs_are_not_zero(make_client: MakeClient, test_engine: Engine) -> None:
    """QTE-03 실패 경로: 단가·공수가 빠진 줄은 0이 아니라 "빠진 입력값", 합계는 불완전."""
    client = admin_client(make_client, test_engine)
    setup_baseline(client, test_engine)
    execute(test_engine, "DELETE FROM quote_rates WHERE target_code = 'VG-MOTOR-5K'")
    execute(test_engine, "UPDATE processes SET standard_hours = NULL WHERE process_code = 'VP-CUT'")
    bom = make_bom(client, ready_drawing(client, test_engine))
    assert bom["status"] == "complete"  # BOM 수량은 모두 있음
    result = quote(client, bom["id"])
    assert result["status"] == "incomplete"
    assert result["total_amount"] is None and result["subtotal_amount"] is None
    lines = {line["target_code"]: line for line in result["lines"]}
    assert lines["VG-MOTOR-5K"]["amount"] is None
    assert lines["VG-MOTOR-5K"]["missing"] == ["빠진 입력값: 자재 단가(17, VG-MOTOR-5K)"]
    assert lines["VP-CUT"]["amount"] is None
    assert lines["VP-CUT"]["missing"] == ["빠진 입력값: 표준 공수(08, VP-CUT)"]
    assert lines["일반관리비"]["missing"] == ["소계가 불완전해 계산하지 않았습니다."]
    # 다른 줄은 정상 계산
    assert lines["SUS304-PI-50A"]["amount"] == "90000"


def test_qte04_missing_variable_and_density(make_client: MakeClient, test_engine: Engine) -> None:
    """QTE-04 실패 경로: 산식 변수(노즐 수) 없음, 재질 밀도 없음은 그 줄의 빠진 입력값."""
    client = admin_client(make_client, test_engine)
    setup_baseline(client, test_engine)
    file_id = ready_drawing(client, test_engine)
    execute(
        test_engine,
        "UPDATE cad_features SET value_number = NULL WHERE file_id = :id AND name = 'nozzle_count'",
        id=file_id,
    )
    with override_settings(qte_material_densities="SUS304=7.93"):
        bom = make_bom(client, file_id)
    assert bom["status"] == "incomplete"
    parts = by_part(bom)
    assert parts["노즐"]["quantity"] is None
    assert parts["노즐"]["quantity_source"] == "missing"
    assert parts["노즐"]["missing"] == ["빠진 입력값: nozzle_count(수량 산식)"]
    assert parts["동체(Shell)"]["weight_kg"] is None
    assert parts["동체(Shell)"]["missing"] == ["빠진 입력값: 밀도(재질 SUS316L)"]
    result = quote(client, bom["id"])
    assert result["status"] == "incomplete"
    shell = result["lines"][0]
    assert shell["missing"] == ["빠진 입력값: 중량(부피 산식·밀도)"] and shell["amount"] is None


def test_qte04_without_formulas_uses_base_quantity(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """QTE-04: 시스템용 산식이 비면 기준 수량 + "산식 없음, 기준 수량 사용".

    원문 산식(경동 양식)은 계산하지 않는다.
    """
    client = admin_client(make_client, test_engine)
    setup_baseline(client, test_engine, formulas=False)
    bom = make_bom(client, ready_drawing(client, test_engine))
    assert all(line["quantity_source"] == "base" for line in bom["lines"])
    assert all(line["note"] == "산식 없음, 기준 수량 사용" for line in bom["lines"])
    assert by_part(bom)["동체(Shell)"]["quantity"] == "3"  # 양식의 기준 수량
    # 부피 산식이 없으므로 원/kg 자재는 중량이 빠진 입력값
    first = quote(client, bom["id"])["lines"][0]
    assert first["missing"] == ["빠진 입력값: 중량(부피 산식·밀도)"]


def test_qte04_no_template(make_client: MakeClient, test_engine: Engine) -> None:
    """QTE-04: 모델에 표준 BOM이 없으면 "템플릿 없음", 원가는 불완전(줄 없음)."""
    client = admin_client(make_client, test_engine)
    setup_baseline(client, test_engine)
    bom = make_bom(client, ready_drawing(client, test_engine, model="VM-T500"))
    assert bom["status"] == "no_template"
    assert bom["lines"] == [] and bom["template_code"] is None
    assert bom["notes"][0].startswith("템플릿 없음")
    result = quote(client, bom["id"])
    assert (result["status"], result["total_amount"], result["lines"]) == ("incomplete", None, [])


# ---------------------------------------------------------------- 거부·권한


def test_qte04_generate_rejections(make_client: MakeClient, test_engine: Engine) -> None:
    """QTE-04 실패 경로: Feature 미확정 409, 없는 도면 404, 쓰기 권한 403, 로그인 401, CSRF 403."""
    client = admin_client(make_client, test_engine)
    setup_baseline(client, test_engine)
    file_id = upload_ok(client, vessel_dxf_bytes())["id"]
    run_worker(test_engine)
    response = client.post(f"/qte/cad-files/{file_id}/bom", headers=CSRF)
    assert response.status_code == 409
    assert "모델 코드" in response.json()["detail"]
    assert client.post("/qte/cad-files/999999/bom", headers=CSRF).status_code == 404
    assert client.get(f"/qte/cad-files/{file_id}/bom").status_code == 404
    assert client.post(f"/qte/cad-files/{file_id}/bom").status_code == 403  # CSRF 헤더 없음

    ready = ready_drawing(client, test_engine, VesselSpec(drawing_no="VD-0003"), "VM-R1000")
    viewer = role_client(make_client, test_engine, "viewer1", "viewer")
    assert viewer.post(f"/qte/cad-files/{ready}/bom", headers=CSRF).status_code == 403
    production = role_client(make_client, test_engine, "prod1", "production")
    assert production.post(f"/qte/cad-files/{ready}/bom", headers=CSRF).status_code == 403
    assert make_client().post(f"/qte/cad-files/{ready}/bom", headers=CSRF).status_code == 401
    with test_engine.connect() as connection:
        assert connection.execute(text("SELECT count(*) FROM generated_boms")).scalar_one() == 0
    estimator = role_client(make_client, test_engine, "est1", "estimator")
    assert estimator.post(f"/qte/cad-files/{ready}/bom", headers=CSRF).status_code == 201


def _keys_and_values(body: object) -> tuple[set[str], set[Decimal]]:
    """JSON 응답의 모든 칸 이름과, 숫자로 읽히는 칸 값(시각·날짜 글자는 숫자로 읽히지 않는다)."""
    keys: set[str] = set()
    values: set[Decimal] = set()

    def walk(node: object) -> None:
        if isinstance(node, dict):
            for key, value in node.items():
                keys.add(str(key))
                walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)
        elif isinstance(node, int | float | str) and not isinstance(node, bool):
            try:
                values.add(Decimal(str(node)))
            except ArithmeticError:
                pass

    walk(body)
    return keys, values


def test_qte03_prices_only_for_price_roles(make_client: MakeClient, test_engine: Engine) -> None:
    """QTE-03: 원가 API는 can_view_prices(admin·production·estimator)만.

    다른 역할은 API를 직접 불러도 금액이 나오지 않는다.
    """
    client = admin_client(make_client, test_engine)
    setup_baseline(client, test_engine)
    file_id = ready_drawing(client, test_engine)
    bom_id = make_bom(client, file_id)["id"]

    viewer = role_client(make_client, test_engine, "viewer1", "viewer")
    bom = viewer.get(f"/qte/cad-files/{file_id}/bom")
    assert bom.status_code == 200
    assert bom.json()["prices_visible"] is False
    # 응답 전체 글자가 아니라 칸 이름과 칸 값으로 본다(시각·번호에 같은 숫자가 우연히 들어간다)
    keys, values = _keys_and_values(bom.json())
    assert not [k for k in keys if "amount" in k or "unit_price" in k or "cost" in k]
    assert not values & {Decimal("6500"), Decimal("2800000")}
    denied = viewer.get(f"/qte/boms/{bom_id}/quote")
    assert denied.status_code == 403
    assert "amount" not in denied.text and not holds_number(denied.json(), "2800000")
    # 없는 BOM 번호도 403(존재 여부를 알려주지 않음)
    assert viewer.get("/qte/boms/999999/quote").status_code == 403
    logistics = role_client(make_client, test_engine, "log1", "logistics")
    assert logistics.get(f"/qte/boms/{bom_id}/quote").status_code == 403
    assert logistics.get(f"/qte/cad-files/{file_id}/bom").status_code == 403
    assert make_client().get(f"/qte/boms/{bom_id}/quote").status_code == 401
    for login_id, role in (("prod1", "production"), ("est1", "estimator")):
        allowed = role_client(make_client, test_engine, login_id, role)
        assert allowed.get(f"/qte/boms/{bom_id}/quote").json()["status"] == "complete"
    assert client.get("/qte/boms/999999/quote").status_code == 404


# ---------------------------------------------------------------- 시스템용 산식 저장


def template_line_id(engine: Engine, part: str) -> int:
    with engine.connect() as connection:
        value = connection.execute(
            text("SELECT id FROM bom_template_lines WHERE part = :part"), {"part": part}
        ).scalar_one()
    assert isinstance(value, int)
    return value


def test_qte04_formula_update_api(make_client: MakeClient, test_engine: Engine) -> None:
    """QTE-04: 시스템용 산식 저장(허용 목록 검사·감사 로그), 거부된 산식은 저장하지 않는다."""
    client = admin_client(make_client, test_engine)
    setup_baseline(client, test_engine, formulas=False)
    line_id = template_line_id(test_engine, "노즐")
    url = f"/qte/bom-template-lines/{line_id}/formulas"
    ok = client.patch(url, json={"system_quantity_formula": " nozzle_count * 0.5 "}, headers=CSRF)
    assert ok.status_code == 200, ok.text
    assert ok.json()["system_quantity_formula"] == "nozzle_count * 0.5"
    assert ok.json()["reference_formula"] is None
    for bad, word in (
        ("D ** 2", "거듭제곱"),
        ("__import__('os').system('x')", "ceil·round·min·max만"),
        ("price * 2", "쓸 수 없는 이름"),
        ("D / 0 +", "형식"),
        ("1 + " * 60 + "1", "너무 깁니다"),
    ):
        response = client.patch(url, json={"system_quantity_formula": bad}, headers=CSRF)
        assert response.status_code == 422, bad
        assert word in response.json()["detail"]
    too_long = client.patch(url, json={"system_quantity_formula": "1" * 501}, headers=CSRF)
    assert too_long.status_code == 422
    lines = client.get(f"/qte/bom-templates/{_template_id(test_engine)}/lines")
    saved = {line["part"]: line for line in lines.json()}
    assert saved["노즐"]["system_quantity_formula"] == "nozzle_count * 0.5"
    audits = audit_rows(test_engine, "bom_template_line.formulas_updated")
    assert len(audits) == 1
    assert audits[0]["before"]["system_quantity_formula"] is None
    # 빈 값 = 산식 없음
    cleared = client.patch(url, json={"system_quantity_formula": "  "}, headers=CSRF)
    assert cleared.json()["system_quantity_formula"] is None

    viewer = role_client(make_client, test_engine, "viewer1", "viewer")
    assert viewer.patch(url, json={"system_quantity_formula": "1"}, headers=CSRF).status_code == 403
    assert client.patch(url, json={"system_quantity_formula": "1"}).status_code == 403
    missing = client.patch("/qte/bom-template-lines/999999/formulas", json={}, headers=CSRF)
    assert missing.status_code == 404


def _template_id(engine: Engine) -> int:
    with engine.connect() as connection:
        value = connection.execute(text("SELECT id FROM bom_templates")).scalar_one()
    assert isinstance(value, int)
    return value


def test_qte04_seed_formulas_synthetic_only(test_engine: Engine) -> None:
    """QTE-04: 가상 산식 채우기는 synthetic 환경에서만(실제 데이터 DB에 가상 값을 넣지 않음)."""
    reference = get_settings().model_copy(update={"data_kind": "real"})
    with Session(test_engine) as db, pytest.raises(ValueError, match="synthetic"):
        seed_formulas(db, reference)


# ---------------------------------------------------------------- 외주 가공 (QTE-03)


def add_outsource_rate(engine: Engine, target: str, price: int, unit: str) -> None:
    execute(
        engine,
        "INSERT INTO quote_rates (rate_type, target_code, unit_price, price_unit, valid_from, "
        "data_source) VALUES ('외주 가공', :target, :price, :unit, '2026-01-01', 'synthetic')",
        target=target,
        price=price,
        unit=unit,
    )


def test_qte03_outsourced_process_without_rate_is_missing(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """QTE-03 실패 경로: 외주 공정이 있는데 외주 단가가 없으면 빠진 입력값, 합계 불완전.

    "외주 공정 없음"(0원 정상)과 구분한다. 외주 공정은 임률 대신 외주 가공비로 계산한다.
    """
    client = admin_client(make_client, test_engine)
    setup_baseline(client, test_engine)
    file_id = ready_drawing(client, test_engine)
    with override_settings(qte_outsourced_process_codes="VP-WELD"):
        bom = make_bom(client, file_id)
    result = quote(client, bom["id"])
    assert result["status"] == "incomplete" and result["total_amount"] is None
    kinds = [(line["kind"], line["target_code"]) for line in result["lines"]]
    assert ("labor", "VP-WELD") not in kinds and ("labor", "VP-CUT") in kinds
    outsource = [line for line in result["lines"] if line["kind"] == "outsource"]
    assert len(outsource) == 1
    assert outsource[0]["target_code"] == "VP-WELD" and outsource[0]["amount"] is None
    assert outsource[0]["missing"] == ["빠진 입력값: 외주 가공 단가(17, VP-WELD)"]


def test_qte03_outsourced_process_with_rate(make_client: MakeClient, test_engine: Engine) -> None:
    """QTE-03: 외주 단가가 있으면 원/set은 1대 1회, 원/md는 공수 ÷ 하루 공수로 계산한다."""
    client = admin_client(make_client, test_engine)
    setup_baseline(client, test_engine)
    add_outsource_rate(test_engine, "VP-WELD", 1500000, "원/set")
    add_outsource_rate(test_engine, "VP-CUT", 250000, "원/MD")
    file_id = ready_drawing(client, test_engine)
    with override_settings(qte_outsourced_process_codes="VP-WELD, VP-CUT"):
        bom = make_bom(client, file_id)
    result = quote(client, bom["id"])
    assert result["status"] == "complete"
    lines = {(line["kind"], line["target_code"]): line for line in result["lines"]}
    assert not any(kind == "labor" for kind, _ in lines)
    assert lines[("outsource", "VP-CUT")]["amount"] == "1250000"  # 40 h ÷ 8 × 250,000
    assert lines[("outsource", "VP-WELD")]["amount"] == "1500000"
    base = expected_quote(1100, 1400, 6)
    subtotal = base["subtotal"] - base["cut"] - base["weld"] + 1250000 + 1500000
    assert Decimal(result["subtotal_amount"]) == subtotal
    assert Decimal(result["total_amount"]) == subtotal + won(subtotal * 10 / 100)


def test_qte03_outsource_rates_without_designation_warns(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """QTE-03: 외주 공정 지정이 없는데 17에 외주 단가가 있으면 0원 + 확인 메모."""
    client = admin_client(make_client, test_engine)
    setup_baseline(client, test_engine)
    add_outsource_rate(test_engine, "외주-도장", 300000, "원/set")
    bom = make_bom(client, ready_drawing(client, test_engine))
    result = quote(client, bom["id"])
    outsource = next(line for line in result["lines"] if line["kind"] == "outsource")
    assert outsource["amount"] == "0" and outsource["missing"] == []
    assert outsource["notes"][0].startswith("외주 공정 지정 없음")
    assert "1건" in outsource["notes"][0]
    assert result["status"] == "complete"
    # 합계만 보는 사람도 알 수 있게 견적 합계에도 "확인 필요"
    assert result["needs_review"] is True
    assert result["review_notes"] == [outsource["notes"][0]]
