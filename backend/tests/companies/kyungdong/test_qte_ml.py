"""견적 ML분석·영향요인분석 테스트 (QTE-05, QTE-06). 데이터는 모두 synthetic(가상)이다.

모델은 테스트마다 임시 폴더에 가상 데이터로 학습한다(저장소에 모델 파일을 두지 않는다).
"""

import json
import math
from collections.abc import Callable, Iterator
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from app import qte_ml
from app.config import Settings, get_settings
from app.db import get_engine
from app.main import app
from app.models import CadFeature, GeneratedBom, RuleQuote, User
from tests.companies.kyungdong.company_generators import (
    SEED,
    NoBaselineError,
    rule_cost,
    synthetic_rows,
    train_command,
)
from tests.companies.kyungdong.drawing_helpers import company_drawing_spec
from tests.companies.kyungdong.scenario import scenario_company
from tests.companies.kyungdong.test_quote_flow import generate
from tests.conftest import TEST_BASE_URL, company_drawing_attached, truncate_all
from tests.order_helpers import admin_client, override_settings, role_client
from tests.trace_helpers import scalar

MakeClient = Callable[[], TestClient]
# 도면 정의가 있는 회사의 항목으로 시험한다(같은 폴더의 drawing_helpers.py)
SPEC = company_drawing_spec()
INPUTS = qte_ml.input_names(SPEC)
ROWS = 300


def _scenario_settings(**update: Any) -> Settings:
    return get_settings().model_copy(update={"company": scenario_company(), **update})


@pytest.fixture(scope="module")
def training_data(test_engine: Engine) -> tuple[list[dict[str, Any]], list[Decimal], int]:
    """시스템 규칙 원가 계산으로 만든 가상 학습 데이터(모듈에서 한 번).

    가상 표준 BOM·단가가 있어야 하므로 가상 견적 흐름을 한 건 만든 뒤 계산하고, 표를 다시 비운다.
    """
    truncate_all(test_engine)
    app.dependency_overrides[get_engine] = lambda: test_engine
    try:
        # 모듈에서 한 번 도는 준비라 테스트마다 붙는 도면 정의(conftest)가 아직 없다. 여기서 붙인다
        with company_drawing_attached(), TestClient(app, base_url=TEST_BASE_URL) as client:
            generate(admin_client(lambda: client, test_engine), test_engine, 1)
        with Session(test_engine) as db:
            data: tuple[list[dict[str, Any]], list[Decimal], int] = synthetic_rows(
                db, _scenario_settings(), ROWS
            )
            return data
    finally:
        app.dependency_overrides.clear()
        truncate_all(test_engine)


@pytest.fixture(scope="module")
def trained(
    tmp_path_factory: pytest.TempPathFactory,
    training_data: tuple[list[dict[str, Any]], list[Decimal], int],
) -> tuple[Path, dict[str, Any]]:
    """가상 데이터로 한 번 학습한 모델(모듈 안에서 함께 쓴다)."""
    root = tmp_path_factory.mktemp("ml")
    settings = _scenario_settings(ml_model_dir=str(root))
    rows, targets, _skipped = training_data
    meta = qte_ml.train(
        rows,
        targets,
        qte_ml.model_dir(settings),
        data_kind="synthetic",
        source="테스트",
        seed=SEED,
        spec=SPEC,
    )
    return root, meta


def _use_model(root: Path) -> None:
    """요청 처리에 쓰는 설정을 학습한 모델 폴더로 돌린다(테스트가 끝나면 make_client가 지운다)."""
    settings = get_settings().model_copy(
        update={"ml_model_dir": str(root), "company": scenario_company()}
    )
    app.dependency_overrides[get_settings] = lambda: settings


def _drawings(client: TestClient, engine: Engine, count_: int, root: Path) -> None:
    """가상 도면·견적 건을 만든다. 생성기가 설정 덮어쓰기를 되돌리므로 모델 폴더를 다시 건다."""
    generate(client, engine, count_)
    _use_model(root)


@pytest.fixture
def with_model(
    make_client: MakeClient, trained: tuple[Path, dict[str, Any]]
) -> Iterator[dict[str, Any]]:
    root, meta = trained
    _use_model(root)
    yield meta


def test_qte05_synthetic_rows_use_system_rule_cost_and_leave_no_data(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """가상 학습 데이터의 원가는 시스템 규칙 원가 계산 그대로이고 DB에 남지 않는다 (QTE-05).

    고정 시드로 같은 결과, 규칙 원가가 나오지 않는 건(노즐 수 없음)은 0으로 채우지 않고 뺀다.
    """
    client = admin_client(make_client, test_engine)
    generate(client, test_engine, 1)
    settings = _scenario_settings()
    counts = "SELECT (SELECT count(*) FROM cad_files) * 1000 + (SELECT count(*) FROM rule_quotes)"
    before = scalar(test_engine, counts)
    with Session(test_engine) as db:
        rows, targets, skipped = synthetic_rows(db, settings, 80)
        again = synthetic_rows(db, settings, 80)
        other_seed = synthetic_rows(db, settings, 80, seed=2)
    assert (rows, targets, skipped) == again and targets != other_seed[1]
    assert skipped > 0 and len(rows) + skipped == 80 and len(targets) == len(rows)
    assert all(r["nozzle_count"] is not None for r in rows)  # 규칙 원가가 안 나오는 건은 빠졌다
    assert any(r["capacity_l"] is None for r in rows) and all(t > 0 for t in targets)
    assert scalar(test_engine, counts) == before  # 계산에 쓴 가상 도면·원가는 저장하지 않는다

    # 잡음을 끄면 정답 = 시스템이 그 도면에 낸 규칙 원가 합계와 정확히 같다
    file_id = scalar(test_engine, "SELECT min(file_id) FROM generated_boms")
    with Session(test_engine) as db:
        features = {
            f.name: f for f in db.scalars(select(CadFeature).where(CadFeature.file_id == file_id))
        }
        row: dict[str, Any] = {}
        for name in INPUTS:
            feature = features.get(name)
            if feature is not None and feature.value_number is not None:
                row[name] = feature.value_number
            elif feature is not None and feature.value_text is not None:
                row[name] = feature.value_text
        stored = db.scalar(
            select(RuleQuote.total_amount)
            .join(GeneratedBom, GeneratedBom.id == RuleQuote.bom_id)
            .where(GeneratedBom.file_id == file_id)
            .order_by(RuleQuote.id.desc())
        )
        user_id = db.scalar(select(User.id))
        assert user_id is not None and stored is not None and stored > 0
        assert rule_cost(db, settings, user_id, 1, row) == stored
        db.rollback()


def test_qte05_training_data_needs_baseline_and_synthetic_environment(
    test_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """가상 표준 BOM·단가가 없거나 실제 환경이면 학습 데이터를 만들지 않는다 (QTE-05)."""
    with Session(test_engine) as db:
        with pytest.raises(NoBaselineError):
            synthetic_rows(db, _scenario_settings(), 60)
        with pytest.raises(ValueError, match="가상 데이터 환경"):
            synthetic_rows(db, _scenario_settings(data_kind="real"), 60)
    monkeypatch.setattr("app.db.get_engine", lambda: test_engine)
    monkeypatch.setattr("app.config.get_settings", lambda: _scenario_settings())
    assert train_command(["train", "--rows", "60"]) == 1


def test_qte05_training_is_reproducible_and_reports_both_metrics(
    trained: tuple[Path, dict[str, Any]],
    training_data: tuple[list[dict[str, Any]], list[Decimal], int],
    tmp_path: Path,
) -> None:
    """학습·검증 분리(고정 시드), 평균 오차율과 ±5% 안 비율을 둘 다 남긴다. 다시 학습해도 같다."""
    _root, meta = trained
    rows, targets, skipped = training_data
    assert len(rows) == ROWS - skipped and skipped > 0
    valid = len(rows) // 5
    assert (meta["rows_train"], meta["rows_valid"]) == (len(rows) - valid, valid)
    mape, within = Decimal(meta["mape_percent"]), Decimal(meta["within_5_percent"])
    assert Decimal(0) < mape < Decimal(30) and Decimal(0) <= within <= Decimal(100)
    assert meta["data_kind"] == "synthetic" and meta["inputs"] == list(INPUTS)
    assert sum(Decimal(v) for v in meta["importance_percent"].values()) == pytest.approx(
        Decimal(100), abs=Decimal("0.5")
    )
    again = qte_ml.train(
        rows, targets, tmp_path, data_kind="synthetic", source="테스트", seed=SEED, spec=SPEC
    )
    assert again["mape_percent"] == meta["mape_percent"]
    assert again["model_sha256"] == meta["model_sha256"]
    with pytest.raises(ValueError, match="50건"):
        qte_ml.train(
            rows[:10], targets[:10], tmp_path, data_kind="synthetic", source="x", seed=1, spec=SPEC
        )


def test_qte06_contributions_sum_to_prediction_and_missing_is_not_zero(
    trained: tuple[Path, dict[str, Any]],
) -> None:
    """예측값 = 기준값 + 입력별 기여의 합. 빠진 입력은 0으로 넣지 않는다 (QTE-06)."""
    root, _meta = trained
    settings = get_settings().model_copy(
        update={"ml_model_dir": str(root), "company": scenario_company()}
    )
    loaded, reason = qte_ml.load(settings)
    assert loaded is not None and reason is None
    values: dict[str, Any] = {
        "material": "sus316l",  # 대소문자는 가리지 않는다
        "shell_inner_diameter_mm": Decimal(1200),
        "shell_height_mm": Decimal(1500),
        "shell_thickness_mm": Decimal(6),
        "capacity_l": Decimal(1700),
        "nozzle_count": Decimal(4),
        "has_jacket": "Y",
        "has_agitator": "N",
    }
    predicted, base, parts = qte_ml.predict(loaded, values)
    assert set(parts) == set(INPUTS) and predicted > 0
    assert abs(predicted - base - sum(parts.values(), Decimal(0))) <= len(parts) + 1  # 반올림 차이
    bigger = qte_ml.predict(loaded, {**values, "shell_inner_diameter_mm": Decimal(1900)})[0]
    assert bigger > predicted  # 지름이 크면 원가가 오른다(가상 식의 방향)

    # 빠진 값·모르는 재질은 0이 아니라 NaN으로 들어간다(모델이 "없음"으로 다룬다)
    row = qte_ml.vector({**values, "nozzle_count": None, "material": "UNKNOWN"}, ["SUS316L"], SPEC)
    assert math.isnan(row[INPUTS.index("nozzle_count")])
    assert math.isnan(row[INPUTS.index("material")])
    assert row[INPUTS.index("has_jacket")] == 1.0
    assert row[INPUTS.index("has_agitator")] == 0.0
    # 값이 빠져도 예측은 나온다(화면에는 빠진 입력으로 표시한다)
    assert qte_ml.predict(loaded, {**values, "capacity_l": None})[0] > 0


def test_qte05_model_info_and_predictions_for_drawings(
    make_client: MakeClient,
    test_engine: Engine,
    with_model: dict[str, Any],
    trained: tuple[Path, dict[str, Any]],
) -> None:
    """모델 지표와 도면별 예측·규칙 원가 비교, 상위 기여 5개 (QTE-05, QTE-06)."""
    client = admin_client(make_client, test_engine)
    info = client.get("/qte/ml/model").json()
    assert info["available"] is True, info
    assert info["trained_on"] == "synthetic"
    # 2026-12-23 PM 결정: 학습 자료의 종류는 화면 글(안내·학습 데이터 줄)에 표시하지 않는다
    assert "규칙 원가와 견적서 금액을 대체하지 않습니다" in info["notice"]
    shown = f"{info['notice']} {info['source']}"
    assert "가상" not in shown and "synthetic" not in shown.lower()
    assert info["mape_percent"] == with_model["mape_percent"]
    assert info["within_5_percent"] == with_model["within_5_percent"]
    assert info["rows_train"] == with_model["rows_train"]
    assert [i["name"] for i in info["inputs"]] != [] and len(info["inputs"]) == len(INPUTS)
    shares = [Decimal(i["importance_percent"]) for i in info["inputs"]]
    assert shares == sorted(shares, reverse=True)

    assert client.get("/qte/ml/predictions").json()["items"] == []  # 도면이 없다
    _drawings(client, test_engine, 2, trained[0])
    page = client.get("/qte/ml/predictions").json()
    assert page["available"] is True and page["prices_hidden"] is False
    assert len(page["items"]) == 2
    for item in page["items"]:
        assert Decimal(item["predicted_amount"]) > 0 and Decimal(item["rule_amount"]) > 0
        assert item["difference_percent"] is not None and item["drawing_no"]
        assert len(item["top_contributions"]) == 5
        amounts = [abs(Decimal(c["amount"])) for c in item["top_contributions"]]
        assert amounts == sorted(amounts, reverse=True)
        assert len(item["inputs"]) == len(INPUTS)
        assert item["missing_input_count"] == sum(1 for i in item["inputs"] if i["missing"])
    one = client.get("/qte/ml/predictions", params={"file_id": page["items"][0]["file_id"]})
    assert [i["file_id"] for i in one.json()["items"]] == [page["items"][0]["file_id"]]
    assert client.get("/qte/ml/predictions", params={"file_id": 0}).status_code == 422


def test_qte05_amounts_hidden_without_price_permission(
    make_client: MakeClient,
    test_engine: Engine,
    with_model: dict[str, Any],
    trained: tuple[Path, dict[str, Any]],
) -> None:
    """금액 권한이 없으면 예측값·기여도·규칙 원가가 나가지 않는다. 지표는 본다 (QTE-05, QTE-06)."""
    admin = admin_client(make_client, test_engine)
    _drawings(admin, test_engine, 1, trained[0])
    full = admin.get("/qte/ml/predictions").json()["items"][0]
    viewer = role_client(make_client, test_engine, "viewer1", "viewer")
    page = viewer.get("/qte/ml/predictions").json()
    assert page["prices_hidden"] is True and len(page["items"]) == 1
    hidden = page["items"][0]
    assert hidden["predicted_amount"] is None and hidden["rule_amount"] is None
    assert hidden["base_amount"] is None and hidden["difference_percent"] is None
    assert hidden["top_contributions"] == []
    text = json.dumps(page)
    assert full["predicted_amount"] not in text and full["rule_amount"] not in text
    assert hidden["inputs"] == full["inputs"]  # 도면 값(금액 아님)은 보인다
    assert viewer.get("/qte/ml/model").json()["mape_percent"] == with_model["mape_percent"]
    # 수주견적 메뉴 권한이 없는 역할은 접근할 수 없다
    logistics = role_client(make_client, test_engine, "logi1", "logistics")
    assert logistics.get("/qte/ml/model").status_code == 403
    assert logistics.get("/qte/ml/predictions").status_code == 403
    assert make_client().get("/qte/ml/model").status_code == 401


def test_qte05_no_model_means_no_prediction(
    make_client: MakeClient,
    test_engine: Engine,
    trained: tuple[Path, dict[str, Any]],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """모델이 없으면 예측하지 않는다. 실제 환경에서는 "학습 데이터 없음" (QTE-05)."""
    client = admin_client(make_client, test_engine)
    generate(client, test_engine, 1)
    with override_settings(ml_model_dir=str(tmp_path), company=scenario_company()):
        info = client.get("/qte/ml/model").json()
        assert info["available"] is False and "학습한 모델 없음" in info["reason"]
        assert info["mape_percent"] is None and info["inputs"] == []
        page = client.get("/qte/ml/predictions").json()
        assert page["available"] is False and page["items"] == []

    root, _meta = trained
    # 실제 데이터 환경: 가상 데이터로 학습한 모델이 옆 폴더에 있어도 읽지 않는다
    real = get_settings().model_copy(
        update={"ml_model_dir": str(root), "company": scenario_company(), "data_kind": "real"}
    )
    assert qte_ml.load(real) == (None, "no_training_data")
    # 모델 파일을 실제 환경 폴더에 옮겨 놓아도(설명에 적힌 데이터 종류가 다르다) 쓰지 않는다
    source = qte_ml.model_dir(real.model_copy(update={"data_kind": "synthetic"}))
    target = tmp_path / scenario_company() / "real"
    target.mkdir(parents=True)
    for name in (qte_ml.MODEL_FILE, qte_ml.META_FILE):
        (target / name).write_bytes((source / name).read_bytes())
    moved = real.model_copy(update={"ml_model_dir": str(tmp_path)})
    assert qte_ml.load(moved) == (None, "wrong_data_kind")
    # 학습 명령은 실제 환경에서 돌지 않는다
    monkeypatch.setattr("app.config.get_settings", lambda: real)
    assert train_command(["train", "--rows", "60"]) == 2
