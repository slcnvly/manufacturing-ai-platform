"""회사별 도면 정의와 가상 도면: 읽은 값, BOM, 규칙 원가, 견적서 (QTE-01~04, HUB-05).

가상 도면 생성기가 "읽혀야 하는 값"(expected_features)을 함께 주는 회사 전부를 본다
(회사 이름은 적지 않는다). 도면과 숫자는 모두 가상이다. 인식 정확도를 재는 테스트가 아니라
"그 회사 도면 정의대로 흐름이 이어지는지"를 보는 테스트다.
"""

import io
from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from app.company import installed_companies, load_profile
from app.config import get_settings
from simulator.company_modules import company_module
from tests.conftest import TEST_COMPANY
from tests.order_helpers import admin_client, override_settings
from tests.test_qte_cad import detail, features, patch, run_worker, upload_ok
from tests.test_quote_flow import ClientCaller
from tests.trace_helpers import scalar

MakeClient = Callable[[], TestClient]
NOW = datetime(2026, 11, 29, 3, 0, tzinfo=UTC)


def companies_with_expected_values() -> list[str]:
    found = []
    for code in installed_companies():
        if code == TEST_COMPANY:
            continue
        cad: Any = company_module(code, "cad")
        if cad is not None and hasattr(cad, "expected_features"):
            found.append(code)
    return found


def _settings(code: str) -> Any:
    return get_settings().model_copy(update={"company": code})


def test_some_company_has_expected_values() -> None:
    """아래 테스트가 빈 목록으로 지나가지 않게 한다."""
    assert companies_with_expected_values()


@pytest.mark.parametrize("code", companies_with_expected_values())
def test_qte01_synthetic_drawings_are_read_as_defined(
    code: str, make_client: MakeClient, test_engine: Engine
) -> None:
    """QTE-01: 그 회사의 가상 도면을 올리면 회사 도면 정의의 항목이 생성기가 적은 값으로 읽힌다."""
    cad: Any = company_module(code, "cad")
    spec_names = [f.name for f in load_profile(code).drawing.features]
    client = admin_client(make_client, test_engine)
    with override_settings(company=code):
        for file_name, spec in cad.DEMO_SPECS:
            file_id = upload_ok(client, cad.profile_dxf_bytes(spec), file_name)["id"]
            assert run_worker(test_engine, _settings(code)) == 1
            body = detail(client, file_id)
            assert body["job"]["status"] == "succeeded", file_name
            assert [f["name"] for f in body["features"]] == spec_names
            found = features(body)
            for name, value in cad.expected_features(spec).items():
                assert found[name]["value"] == value, (file_name, name)
            # 글자로 읽은 수와 도형으로 센 수가 같으면 신뢰도가 높다
            if spec.holes:
                assert found["hole_count"]["confidence"] == "high", file_name
            assert found["model_code"]["value"] is None  # 사람이 정한다
            assert body["bom_ready"] is False


@pytest.mark.parametrize("code", companies_with_expected_values())
def test_qte01_written_count_wins_when_geometry_disagrees(
    code: str, make_client: MakeClient, test_engine: Engine
) -> None:
    """QTE-01 실패 경로: 글자의 홀 수와 도형의 홀 수가 다르면 값은 글자 그대로이고 신뢰도를
    올리지 않는다. 글자가 없으면 도형으로 센 수를 낮은 신뢰도로 넣는다."""
    cad: Any = company_module(code, "cad")
    spec = cad.DEMO_SPECS[0][1]
    document = cad.profile_document(spec)
    msp = document.modelspace()
    msp.add_circle((10, 10), 4.5, dxfattribs={"layer": "HOLE"})  # 글자에 없는 홀 하나
    stream = io.StringIO()
    document.write(stream)
    client = admin_client(make_client, test_engine)
    with override_settings(company=code):
        file_id = upload_ok(client, stream.getvalue().encode("utf-8"), "mismatch.dxf")["id"]
        run_worker(test_engine, _settings(code))
        hole = features(detail(client, file_id))["hole_count"]
        assert (hole["value"], hole["confidence"]) == (str(spec.holes), "medium")
        # 글자가 없는 도면: 원 3개만 있다
        from ezdxf.filemanagement import new as new_document

        bare = new_document("R2010", setup=True)
        for x in (0, 50, 100):
            bare.modelspace().add_circle((x, 0), 4.5)
        stream = io.StringIO()
        bare.write(stream)
        bare_id = upload_ok(client, stream.getvalue().encode("utf-8"), "bare.dxf")["id"]
        run_worker(test_engine, _settings(code))
        found = features(detail(client, bare_id))
        assert (found["hole_count"]["value"], found["hole_count"]["confidence"]) == ("3", "low")
        assert found["material"]["value"] is None and found["cut_length_mm"]["value"] is None


@pytest.mark.parametrize("code", companies_with_expected_values())
def test_qte03_04_drawing_to_bom_cost_and_quote_document(
    code: str, make_client: MakeClient, test_engine: Engine
) -> None:
    """QTE-03·QTE-04: 가상 도면 → 항목 확정 → BOM → 규칙 원가 → 견적서가 이어진다.

    원가는 그 회사의 원가 구조(자재 + 공정별)로 계산되고, 다시 돌려도 건수가 늘지 않는다.
    """
    flow: Any = company_module(code, "quote_flow")
    assert flow is not None
    client = admin_client(make_client, test_engine)
    with override_settings(company=code), Session(test_engine) as db:
        lines = flow.run(ClientCaller(client), db, 3, NOW, settings=_settings(code))
        again = flow.run(ClientCaller(client), db, 3, NOW, settings=_settings(code))
    assert len(lines) == 4 and len(again) == 3  # 첫 줄은 기준정보를 넣었다는 안내
    assert scalar(test_engine, "SELECT count(*) FROM cad_files") == 3
    assert scalar(test_engine, "SELECT count(*) FROM generated_boms") == 3
    assert scalar(test_engine, "SELECT count(*) FROM quote_documents") == 3
    incomplete_boms = "SELECT count(*) FROM generated_boms WHERE status <> 'complete'"
    assert scalar(test_engine, incomplete_boms) == 0
    assert scalar(test_engine, "SELECT count(*) FROM rule_quotes WHERE status <> 'complete'") == 0
    kinds = scalar(
        test_engine,
        "SELECT string_agg(DISTINCT kind, ',' ORDER BY kind) FROM rule_quote_lines",
    )
    # 자재 + 공정별 원가뿐이다. 간접비·관리비·이윤 같은 줄은 없다.
    # "외주 가공" 줄은 공통 엔진이 늘 넣는 안내 줄이고, 외주 공정이 없어 0원이다.
    assert kinds == "labor,material,outsource"
    outsourced = "SELECT coalesce(sum(amount), 0) FROM rule_quote_lines WHERE kind = 'outsource'"
    assert scalar(test_engine, outsourced) == Decimal(0)
    assert scalar(test_engine, "SELECT min(total_amount) FROM rule_quotes") > Decimal(0)
    # 자재 중량은 도면 값에서 나온다: 길이가 긴 도면의 소재 줄이 더 무겁다
    weights = scalar(
        test_engine,
        "SELECT count(DISTINCT weight_kg) FROM generated_bom_lines WHERE weight_kg IS NOT NULL",
    )
    assert weights >= 2


@pytest.mark.parametrize("code", companies_with_expected_values())
def test_qte05_synthetic_training_rows_use_system_rule_cost(
    code: str, make_client: MakeClient, test_engine: Engine
) -> None:
    """QTE-05: 가상 학습 데이터의 원가는 시스템 규칙 원가에서 나오고 DB에 남지 않는다(고정 시드).

    실패 경로: 가상 표준 BOM이 없으면 만들지 않는다. 값이 빠져 원가가 불완전한 건은 0으로 채우지
    않고 뺀다.
    """
    from app import qte_ml

    flow: Any = company_module(code, "quote_flow")
    ml: Any = company_module(code, "qte_ml")
    assert ml is not None
    settings = _settings(code)
    client = admin_client(make_client, test_engine)  # 사용자 계정이 하나 있어야 한다
    assert client is not None
    with Session(test_engine) as db, pytest.raises(ml.NoBaselineError):
        ml.synthetic_rows(db, settings, 10)
    with Session(test_engine) as db, db.begin():
        flow.seed_masters(db, settings)
    with Session(test_engine) as db:
        rows, targets, skipped = ml.synthetic_rows(db, settings, 80)
    with Session(test_engine) as db:
        assert (rows, targets, skipped) == ml.synthetic_rows(db, settings, 80)
    assert len(rows) == len(targets) == 80 - skipped and skipped > 0
    assert all(target > 0 for target in targets)
    assert all(row["hole_count"] is not None and row["slot_count"] is not None for row in rows)
    assert scalar(test_engine, "SELECT count(*) FROM cad_files") == 0
    assert scalar(test_engine, "SELECT count(*) FROM rule_quotes") == 0
    # 모델 입력은 그 회사 도면 정의의 숫자 항목과 재질이다
    spec = load_profile(code).drawing
    assert set(qte_ml.input_names(spec)) <= {f.name for f in spec.features}
    assert set(qte_ml.input_names(spec)) <= set(rows[0])


@pytest.mark.parametrize("code", companies_with_expected_values())
def test_qte04_unknown_product_code_has_no_template(
    code: str, make_client: MakeClient, test_engine: Engine
) -> None:
    """QTE-04 실패 경로: 표준 BOM이 없는 제품 코드면 BOM은 "템플릿 없음"이고 원가가 불완전하다."""
    cad: Any = company_module(code, "cad")
    flow: Any = company_module(code, "quote_flow")
    file_name, spec = cad.DEMO_SPECS[0]
    client = admin_client(make_client, test_engine)
    with override_settings(company=code):
        with Session(test_engine) as db, db.begin():
            flow.seed_masters(db, _settings(code))
        file_id = upload_ok(client, cad.profile_dxf_bytes(spec), file_name)["id"]
        run_worker(test_engine, _settings(code))
        ok = patch(client, file_id, "model_code", value="NO-SUCH", set_value=True, confirm=True)
        assert ok.status_code == 200, ok.text
        for name in flow.REQUIRED:
            assert patch(client, file_id, name, confirm=True).status_code == 200
        made = client.post(f"/qte/cad-files/{file_id}/bom", headers={"X-CSRF-Protection": "1"})
        assert made.status_code == 201, made.text
        assert made.json()["status"] == "no_template"
    assert scalar(test_engine, "SELECT count(*) FROM rule_quotes WHERE status = 'complete'") == 0
