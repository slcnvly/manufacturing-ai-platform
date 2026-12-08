"""도면 엔진이 회사 도면 정의대로 움직이는지 (QTE-01, QTE-02, QTE-04, QTE-05).

테스트 전용 회사의 도면 정의(tests/company_fixtures/testco/drawing.py)로 돈다. 항목 이름·규칙·
Vision 필드가 실제 회사 어느 것과도 다르므로, 공통 코드에 한 회사의 항목이 박혀 있으면 실패한다.
도면은 ezdxf로 만든 가상 도면이다.
"""

import dataclasses
import importlib
import io
from collections.abc import Callable, Iterator
from decimal import Decimal
from typing import Any

import pytest
from ezdxf.filemanagement import new as new_document
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import Engine

from app import cad_vision, qte_ml
from app.cad_features import NO_DRAWING_SPEC
from app.company import (
    drawing_kind_features,
    drawing_spec,
    drawing_table_labels,
    installed_companies,
    load_profile,
)
from app.config import get_settings
from app.qte_bom import allowed_variable_names, validate_formula
from app.qte_cad import NO_DRAWING_DEFINITION
from app.qte_formula import FormulaError
from tests.companies.kyungdong.test_qte_cad import detail, features, patch, run_worker, upload_ok
from tests.conftest import TEST_COMPANY
from tests.helpers import CSRF
from tests.order_helpers import admin_client

MakeClient = Callable[[], TestClient]
OWN_NAMES = ["drawing_no", "model_code", "material", "panel_width_mm", "panel_length_mm"]
OWN_NAMES.append("has_cover")


def panel_dxf(*texts: str) -> bytes:
    doc = new_document("R2010", setup=True)
    msp = doc.modelspace()
    msp.add_lwpolyline([(0, 0), (300, 0), (300, 1200), (0, 1200)], close=True)
    for row, text in enumerate(texts):
        msp.add_text(text, height=10, dxfattribs={"insert": (400, 100 + 40 * row)})
    stream = io.StringIO()
    doc.write(stream)
    return stream.getvalue().encode("utf-8")


SAMPLE = ("DWG NO : TD-2026-0001", "W=300", "L=1,200", "MAT:Q-STEEL-7", "WITH COVER")


@pytest.fixture
def no_definition() -> Iterator[None]:
    """도면 정의가 없는 회사인 것처럼(테스트 전용 회사 프로필에서 도면 정의를 뗀다)."""
    module: Any = importlib.import_module(f"app.companies.{TEST_COMPANY}.profile")
    original = module.PROFILE
    module.PROFILE = dataclasses.replace(original, drawing=NO_DRAWING_SPEC)
    try:
        yield
    finally:
        module.PROFILE = original


def test_qte01_features_come_from_company_definition(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """QTE-01: 읽는 항목·라벨·값은 회사 도면 정의와 그 규칙 모듈에서 온다(다른 회사 항목 없음)."""
    client = admin_client(make_client, test_engine)
    file_id = upload_ok(client, panel_dxf(*SAMPLE), "panel.dxf")["id"]
    assert run_worker(test_engine) == 1
    body = detail(client, file_id)
    assert body["job"]["status"] == "succeeded"
    assert [f["name"] for f in body["features"]] == OWN_NAMES
    found = features(body)
    assert found["drawing_no"]["value"] == "TD-2026-0001"
    assert (found["panel_width_mm"]["value"], found["panel_width_mm"]["label"]) == (
        "300",
        "판 너비 W",
    )
    assert found["panel_length_mm"]["value"] == "1200"
    assert found["material"]["value"] == "Q-STEEL-7"
    assert found["has_cover"]["value"] == "Y"
    # 실제 회사들의 도면 항목은 이 회사 화면에 나오지 않는다
    for code in installed_companies():
        if code == TEST_COMPANY:
            continue
        others = {f.name for f in load_profile(code).drawing.features} - set(OWN_NAMES)
        assert not others & set(found), code


def test_qte02_feature_outside_definition_is_not_found(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """QTE-02 실패 경로: 이 회사 도면 정의에 없는 항목은 수정할 수 없다(404, 값이 생기지 않는다)."""
    client = admin_client(make_client, test_engine)
    file_id = upload_ok(client, panel_dxf(*SAMPLE), "panel.dxf")["id"]
    run_worker(test_engine)
    others = sorted(
        {
            f.name
            for code in installed_companies()
            if code != TEST_COMPANY
            for f in load_profile(code).drawing.features
        }
        - set(OWN_NAMES)
    )
    for name in [*others, "no_such_feature"]:
        response = patch(client, file_id, name, value="1", set_value=True)
        assert response.status_code == 404, name
    ok = patch(client, file_id, "panel_width_mm", value="310", set_value=True)
    assert ok.status_code == 200, ok.text
    assert features(ok.json())["panel_width_mm"]["value"] == "310"
    assert set(features(detail(client, file_id))) == set(OWN_NAMES)


def test_qte01_company_without_definition_reads_nothing(
    make_client: MakeClient, test_engine: Engine, no_definition: None
) -> None:
    """QTE-01·QTE-04 실패 경로: 도면 정의가 없는 회사는 읽는 항목이 없고 BOM도 만들지 않는다."""
    client = admin_client(make_client, test_engine)
    file_id = upload_ok(client, panel_dxf(*SAMPLE), "panel.dxf")["id"]
    assert run_worker(test_engine) == 1
    body = detail(client, file_id)
    assert body["job"]["status"] == "succeeded"  # 미리보기·구조 요약은 그대로 된다
    assert body["features"] == []
    assert body["bom_ready"] is False and body["missing_for_bom"] == [NO_DRAWING_DEFINITION]
    refused = client.post(f"/qte/cad-files/{file_id}/bom", headers=CSRF)
    assert refused.status_code in (400, 409), refused.text
    settings = get_settings()
    vision_on = settings.model_copy(
        update={
            "cad_vision_enabled": True,
            "cad_vision_model": "fake-vision",
            "openai_api_key": SecretStr("sk-test-FAKE-KEY-not-real"),
        }
    )
    assert cad_vision.availability(vision_on) == "no_definition"
    assert drawing_table_labels(settings) == {} and drawing_kind_features(settings) == {}


def test_qte01_table_labels_and_kind_features_default_to_definition() -> None:
    """QTE-01: 표 라벨·도면 종류별 항목의 기본값은 회사 도면 정의, 설정값이 있으면 설정값이다."""
    settings = get_settings()
    spec = drawing_spec(settings)
    assert drawing_table_labels(settings) == spec.default_table_labels()
    assert drawing_table_labels(settings)["panel_width_mm"] == ["WIDTH", "너비"]
    assert drawing_kind_features(settings)["other"] == ["drawing_no", "model_code"]
    changed = settings.model_copy(
        update={
            "cad_table_labels": {"panel_width_mm": ["폭"]},
            "cad_drawing_kind_features": {"sheet": ["drawing_no"]},
        }
    )
    assert drawing_table_labels(changed) == {"panel_width_mm": ["폭"]}
    assert drawing_kind_features(changed) == {"sheet": ["drawing_no"]}


def test_qte02_vision_schema_and_reading_follow_definition() -> None:
    """QTE-02: Vision 응답 형식과 값 정리는 회사 도면 정의의 Vision 필드만 다룬다."""
    spec = drawing_spec(get_settings())
    schema = cad_vision.schema(spec)
    assert schema["required"] == ["drawing_kind", "drawing_no", "width"]
    assert schema["properties"]["drawing_kind"]["enum"] == ["sheet", "other"]
    item = {"value": "305 mm", "unit": "mm", "where": "치수선"}
    kind, values = cad_vision.parse_reading(
        {"drawing_kind": "sheet", "width": item, "capacity": item}, spec
    )
    assert kind == "sheet"
    assert set(values) == {"drawing_no", "panel_width_mm"}  # 정의에 없는 응답 필드는 버린다
    assert values["panel_width_mm"].value_number == Decimal(305)
    # 실패 경로: 이 회사 정의에 없는 도면 종류는 받지 않는다
    assert cad_vision.parse_reading({"drawing_kind": "fabrication"}, spec)[0] is None
    assert cad_vision.schema(NO_DRAWING_SPEC)["required"] == ["drawing_kind"]


def test_qte04_formula_variables_follow_definition() -> None:
    """QTE-04: BOM 산식에 쓸 수 있는 도면 변수는 회사 도면 정의의 것뿐이다."""
    settings = get_settings()
    names = allowed_variable_names(settings)
    assert {"W", "L"} <= names
    assert validate_formula(settings, " W * L / 1000 ") == "W * L / 1000"
    with pytest.raises(FormulaError):
        validate_formula(settings, "W * no_such_variable")
    with pytest.raises(FormulaError):
        validate_formula(settings, "panel_width_mm * 2")  # 항목 이름이 아니라 변수 이름을 쓴다


def test_qte05_model_inputs_follow_definition() -> None:
    """QTE-05: 원가 예측의 입력은 회사 도면 정의의 숫자·유무 항목과 재질이다(순서 = 정의 순서)."""
    spec = drawing_spec(get_settings())
    assert qte_ml.input_names(spec) == (
        "material",
        "panel_width_mm",
        "panel_length_mm",
        "has_cover",
    )
    values = {"material": "q", "panel_width_mm": Decimal(3), "has_cover": "Y"}
    row = qte_ml.vector(values, ["Q"], spec)
    assert row[0] == 0.0 and row[1] == 3.0 and row[3] == 1.0
    assert row[2] != row[2]  # 빠진 값은 0이 아니라 NaN
    assert qte_ml.input_names(NO_DRAWING_SPEC) == ()
