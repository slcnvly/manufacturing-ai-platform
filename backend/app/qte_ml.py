"""견적 ML분석·영향요인분석 (QTE-05, QTE-06). 도면 값 → 원가 예측(LightGBM)과 예측별 기여도.

**구조를 보이려는 기능이다.** 지금 모델은 가상 견적 이력으로 학습한 것이며 실제 정확도가 아니다.
- 규칙 원가(QTE-03)와 견적서 금액을 대체하지 않는다. 화면에서 나란히 보여 주기만 한다.
- 모델 파일은 저장소에 두지 않는다. 학습 명령(`python -m simulator.qte_ml train`)으로 다시 만든다.
  저장 위치: <ml_model_dir>/<회사>/<데이터 종류>/ (회사·데이터 종류마다 따로).
- 실제 데이터 환경에는 학습 데이터가 없으므로 모델이 없다
  → "학습 데이터 없음"으로 답하고 예측하지 않는다.
  가상 데이터로 학습한 모델을 실제 환경에서 읽지 않는다(모델에 적힌 데이터 종류를 확인한다).
- 입력: 도면 Feature 가운데 숫자·유무 값과 주 재질.
  값이 없는 입력은 0이 아니라 "없음"(NaN)으로 넣고 화면에 빠진 입력으로 표시한다.
- 기여도: LightGBM 내장 기능(pred_contrib). 예측값 = 기준값 + 입력별 기여의 합.
  shap 라이브러리는 쓰지 않는다.
- 금액: 예측값·기여도·규칙 원가는 금액 열람 권한(can_view_prices) 역할에게만.
  오차율 같은 모델 지표는 금액이 아니므로 수주견적 읽기 역할이 모두 본다.
- 예측값은 모델 출력(부동소수)이라 원 단위로 반올림한 Decimal로 바꿔 내보낸다.
  원가 계산에 쓰지 않는다.
권한: QTE 읽기.
"""

import hashlib
import json
import math
import random
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth_deps import CurrentUser
from app.cad_features import DrawingSpec
from app.company import drawing_spec
from app.config import DataKind, Settings, get_settings
from app.db import get_db
from app.models import CadFeature, CadFile, GeneratedBom, RuleQuote
from app.permissions import can_view_prices, require_permission

router = APIRouter(prefix="/qte/ml", tags=["qte"])

ReadUser = Annotated[CurrentUser, Depends(require_permission("QTE", "read"))]
Db = Annotated[Session, Depends(get_db)]
AppSettings = Annotated[Settings, Depends(get_settings)]

MODEL_FILE = "quote_cost.txt"
META_FILE = "quote_cost.json"
CATEGORICAL = "material"


def input_names(spec: DrawingSpec) -> tuple[str, ...]:
    """모델 입력: 회사 도면 정의의 숫자·유무 항목과 주 재질(범주). 순서가 곧 모델의 열 순서다."""
    return tuple(
        f.name for f in spec.features if f.kind in ("number", "yn") or f.name == CATEGORICAL
    )


TOP_CONTRIBUTIONS = 5
VALID_RATIO = Decimal("0.2")
WITHIN_PERCENT = Decimal("5")
ONE_DECIMAL = Decimal("0.1")
WON = Decimal("1")
LIST_LIMIT = 50
PARAMS: dict[str, Any] = {
    "objective": "regression",
    "learning_rate": 0.05,
    "num_leaves": 15,
    "min_data_in_leaf": 5,
    "deterministic": True,
    "force_row_wise": True,
    "num_threads": 1,
    "verbosity": -1,
}
ROUNDS = 300
REASONS = {
    "no_training_data": "학습 데이터 없음",
    "no_model": "학습한 모델 없음(학습 명령을 실행해야 합니다)",
    "wrong_data_kind": "이 데이터 환경에서 학습한 모델이 아님",
}


def model_dir(settings: Settings) -> Path:
    return Path(settings.ml_model_dir) / settings.company / settings.data_kind


def _yn(value: str | None) -> float:
    if value is None:
        return math.nan
    return 1.0 if value.strip().upper() in ("Y", "YES", "TRUE", "1", "있음") else 0.0


def vector(values: dict[str, Any], categories: list[str], spec: DrawingSpec) -> list[float]:
    """입력 한 줄을 모델의 열 순서로. 없는 값은 NaN(0이 아니다)."""
    row: list[float] = []
    by_name = spec.by_name
    for name in input_names(spec):
        value = values.get(name)
        if name == CATEGORICAL:
            text = None if value is None else str(value).strip().upper()
            row.append(float(categories.index(text)) if text in categories else math.nan)
        elif by_name[name].kind == "yn":
            row.append(_yn(None if value is None else str(value)))
        else:
            row.append(math.nan if value is None else float(value))
    return row


def _percent(value: float) -> Decimal:
    return Decimal(str(value)).quantize(ONE_DECIMAL, ROUND_HALF_UP)


def train(
    rows: list[dict[str, Any]],
    targets: list[Decimal],
    out_dir: Path,
    *,
    data_kind: str,
    source: str,
    seed: int,
    spec: DrawingSpec,
) -> dict[str, Any]:
    """학습·검증 분리(고정 시드) → 학습 → 검증 지표 → 모델과 설명 파일 저장.

    돌려주는 값은 설명(dict)이다. spec = 이 회사의 도면 정의(모델 입력 항목을 정한다).
    """
    import lightgbm as lgb
    import numpy as np

    INPUTS = input_names(spec)  # noqa: N806 (모델의 열 순서)

    if len(rows) != len(targets) or len(rows) < 50:
        raise ValueError("학습 데이터가 너무 적습니다(50건 이상 필요).")
    categories = sorted(
        {str(r[CATEGORICAL]).strip().upper() for r in rows if r.get(CATEGORICAL) is not None}
    )
    order = list(range(len(rows)))
    random.Random(seed).shuffle(order)
    valid_count = int(len(rows) * VALID_RATIO)
    valid_idx, train_idx = order[:valid_count], order[valid_count:]
    matrix = np.array([vector(r, categories, spec) for r in rows], dtype=float)
    y = np.array([float(t) for t in targets], dtype=float)
    dataset = lgb.Dataset(
        matrix[train_idx],
        label=y[train_idx],
        feature_name=list(INPUTS),
        categorical_feature=[CATEGORICAL],
        free_raw_data=False,
    )
    booster = lgb.train({**PARAMS, "seed": seed}, dataset, num_boost_round=ROUNDS)
    predicted = booster.predict(matrix[valid_idx])
    errors = [
        abs(float(p) - float(a)) / float(a) * 100
        for p, a in zip(predicted, y[valid_idx], strict=True)
        if float(a) > 0
    ]
    gains = [float(g) for g in booster.feature_importance(importance_type="gain")]
    total_gain = sum(gains)
    out_dir.mkdir(parents=True, exist_ok=True)
    model_path = out_dir / MODEL_FILE
    booster.save_model(str(model_path))
    meta: dict[str, Any] = {
        "trained_at": datetime.now(UTC).isoformat(),
        "data_kind": data_kind,
        "source": source,
        "seed": seed,
        "rows_train": len(train_idx),
        "rows_valid": len(valid_idx),
        # 평균 오차율(%) = 검증 건의 |예측 − 정답| ÷ 정답 평균, ±5% 안 비율(%)
        "mape_percent": str(_percent(sum(errors) / len(errors))),
        "within_5_percent": str(
            _percent(sum(1 for e in errors if e <= float(WITHIN_PERCENT)) * 100 / len(errors))
        ),
        "inputs": list(INPUTS),
        "categories": categories,
        "importance_percent": {
            name: str(_percent(gain * 100 / total_gain)) if total_gain > 0 else "0.0"
            for name, gain in zip(INPUTS, gains, strict=True)
        },
        "lightgbm_version": lgb.__version__,
        "model_sha256": hashlib.sha256(model_path.read_bytes()).hexdigest(),
    }
    (out_dir / META_FILE).write_text(json.dumps(meta, ensure_ascii=False, indent=2), "utf-8")
    return meta


@dataclass(frozen=True)
class Loaded:
    meta: dict[str, Any]
    booster: Any
    spec: DrawingSpec


def load(settings: Settings) -> tuple[Loaded | None, str | None]:
    """(모델, 없으면 사유 코드). 다른 데이터 종류로 학습한 모델은 쓰지 않는다."""
    spec = drawing_spec(settings)
    INPUTS = input_names(spec)  # noqa: N806
    folder = model_dir(settings)
    meta_path, model_path = folder / META_FILE, folder / MODEL_FILE
    if not meta_path.exists() or not model_path.exists():
        return None, "no_training_data" if settings.data_kind == "real" else "no_model"
    meta = json.loads(meta_path.read_text("utf-8"))
    if meta.get("data_kind") != settings.data_kind or list(meta.get("inputs", [])) != list(INPUTS):
        return None, "wrong_data_kind"
    if hashlib.sha256(model_path.read_bytes()).hexdigest() != meta.get("model_sha256"):
        return None, "no_model"
    import lightgbm as lgb

    return Loaded(meta=meta, booster=lgb.Booster(model_file=str(model_path)), spec=spec), None


def predict(loaded: Loaded, values: dict[str, Any]) -> tuple[Decimal, Decimal, dict[str, Decimal]]:
    """(예측값, 기준값, 입력별 기여). 예측값 = 기준값 + 기여의 합(원 단위 반올림 전)."""
    import numpy as np

    row = np.array([vector(values, loaded.meta["categories"], loaded.spec)], dtype=float)
    contrib = loaded.booster.predict(row, pred_contrib=True)[0]

    def won(value: float) -> Decimal:
        return Decimal(str(float(value))).quantize(WON, ROUND_HALF_UP)

    parts = {name: won(contrib[i]) for i, name in enumerate(input_names(loaded.spec))}
    return won(float(sum(contrib))), won(contrib[-1]), parts


# ---------------------------------------------------------------- API


class InputImportance(BaseModel):
    name: str
    label: str
    # 모델 전체에서 이 입력이 차지하는 비중(%, gain 기준). 금액이 아니다
    importance_percent: Decimal


class ModelInfo(BaseModel):
    data_kind: DataKind
    available: bool
    # 모델이 없을 때의 사유(화면 문구)
    reason: str | None
    # 무엇으로 학습했나: synthetic이면 "가상 데이터 학습, 실제 정확도 아님"
    trained_on: str | None
    source: str | None
    trained_at: datetime | None
    rows_train: int | None
    rows_valid: int | None
    # 검증 건의 평균 오차율(%)과 ±5% 안에 든 비율(%)
    mape_percent: Decimal | None
    within_5_percent: Decimal | None
    inputs: list[InputImportance]
    notice: str


class InputValue(BaseModel):
    name: str
    label: str
    value: str | None
    unit: str | None
    missing: bool


class Contribution(BaseModel):
    name: str
    label: str
    value: str | None
    # 이 입력이 예측값을 기준값에서 얼마나 올리거나 내렸는가(원)
    amount: Decimal


class Prediction(BaseModel):
    file_id: int
    file_name: str
    drawing_no: str | None
    inputs: list[InputValue]
    missing_input_count: int
    # 아래 금액 칸은 금액 열람 권한 역할에게만(아니면 null이고 prices_hidden = true)
    predicted_amount: Decimal | None
    base_amount: Decimal | None
    rule_amount: Decimal | None
    # (예측 − 규칙 원가) ÷ 규칙 원가 × 100. 규칙 원가가 없으면 null
    difference_percent: Decimal | None
    top_contributions: list[Contribution]


class PredictionList(BaseModel):
    data_kind: DataKind
    available: bool
    reason: str | None
    prices_hidden: bool
    notice: str
    items: list[Prediction]


def _notice(settings: Settings, loaded: Loaded | None) -> str:
    if loaded is None:
        return "학습한 모델이 없어 예측하지 않습니다."
    if loaded.meta.get("data_kind") == "synthetic":
        return (
            "가상 데이터로 학습한 모델입니다. 실제 정확도가 아닙니다. "
            "규칙 원가와 견적서 금액을 대체하지 않습니다."
        )
    return "규칙 원가와 견적서 금액을 대체하지 않습니다."


def _label(spec: DrawingSpec, name: str) -> str:
    return spec.by_name[name].label


@router.get("/model")
def get_model(_: ReadUser, settings: AppSettings) -> ModelInfo:
    loaded, code = load(settings)
    if loaded is None:
        return ModelInfo(
            data_kind=settings.data_kind,
            available=False,
            reason=REASONS.get(code or "", code),
            trained_on=None,
            source=None,
            trained_at=None,
            rows_train=None,
            rows_valid=None,
            mape_percent=None,
            within_5_percent=None,
            inputs=[],
            notice=_notice(settings, None),
        )
    meta = loaded.meta
    importance = meta.get("importance_percent", {})
    inputs = [
        InputImportance(
            name=name,
            label=_label(loaded.spec, name),
            importance_percent=Decimal(importance.get(name, "0")),
        )
        for name in input_names(loaded.spec)
    ]
    inputs.sort(key=lambda item: (-item.importance_percent, item.name))
    return ModelInfo(
        data_kind=settings.data_kind,
        available=True,
        reason=None,
        trained_on=meta["data_kind"],
        source=meta.get("source"),
        trained_at=datetime.fromisoformat(meta["trained_at"]),
        rows_train=meta["rows_train"],
        rows_valid=meta["rows_valid"],
        mape_percent=Decimal(meta["mape_percent"]),
        within_5_percent=Decimal(meta["within_5_percent"]),
        inputs=inputs,
        notice=_notice(settings, loaded),
    )


def _feature_values(db: Session, file_ids: list[int]) -> dict[int, dict[str, CadFeature]]:
    values: dict[int, dict[str, CadFeature]] = {}
    for feature in db.scalars(select(CadFeature).where(CadFeature.file_id.in_(file_ids))):
        values.setdefault(feature.file_id, {})[feature.name] = feature
    return values


def _rule_amounts(db: Session, file_ids: list[int]) -> dict[int, Decimal]:
    """도면마다 가장 최근 BOM의 규칙 원가 합계(없거나 불완전하면 없음)."""
    amounts: dict[int, Decimal] = {}
    for file_id, total in db.execute(
        select(GeneratedBom.file_id, RuleQuote.total_amount)
        .join(RuleQuote, RuleQuote.bom_id == GeneratedBom.id)
        .where(GeneratedBom.file_id.in_(file_ids))
        .order_by(GeneratedBom.id, RuleQuote.id)
    ):
        # 뒤에 오는 행(최근 BOM의 최근 계산)이 앞의 값을 덮는다. 최근 계산이 불완전하면 "없음"이다.
        if total is not None:
            amounts[file_id] = total
        else:
            amounts.pop(file_id, None)
    return amounts


@router.get("/predictions")
def get_predictions(
    current: ReadUser,
    db: Db,
    settings: AppSettings,
    file_id: Annotated[int | None, Query(ge=1)] = None,
) -> PredictionList:
    """도면별 예측 원가와 상위 기여 입력 5개(최근 도면 50개, file_id를 주면 그 도면만)."""
    visible = can_view_prices(current.user.role)
    loaded, code = load(settings)
    if loaded is None:
        return PredictionList(
            data_kind=settings.data_kind,
            available=False,
            reason=REASONS.get(code or "", code),
            prices_hidden=not visible,
            notice=_notice(settings, None),
            items=[],
        )
    statement = select(CadFile.id, CadFile.file_name).order_by(CadFile.id.desc()).limit(LIST_LIMIT)
    if file_id is not None:
        statement = statement.where(CadFile.id == file_id)
    files = db.execute(statement).all()
    ids = [f.id for f in files]
    features = _feature_values(db, ids)
    rules = _rule_amounts(db, ids) if visible else {}
    spec = loaded.spec
    items = []
    for file in files:
        own = features.get(file.id, {})
        if not own:
            continue  # 아직 추출하지 않은 도면
        raw: dict[str, Any] = {}
        inputs = []
        for name in input_names(spec):
            feature = own.get(name)
            definition = spec.by_name[name]
            value: Any = None
            if feature is not None:
                value = feature.value_number if definition.kind == "number" else feature.value_text
            raw[name] = value
            inputs.append(
                InputValue(
                    name=name,
                    label=definition.label,
                    value=None
                    if value is None
                    else (f"{value.normalize():f}" if isinstance(value, Decimal) else str(value)),
                    unit=definition.unit,
                    missing=value is None,
                )
            )
        drawing = own.get("drawing_no")
        predicted = base = rule = difference = None
        top: list[Contribution] = []
        if visible:
            predicted, base, parts = predict(loaded, raw)
            rule = rules.get(file.id)
            if rule is not None and rule > 0:
                difference = ((predicted - rule) * 100 / rule).quantize(ONE_DECIMAL, ROUND_HALF_UP)
            by_name = {i.name: i for i in inputs}
            ranked = sorted(parts.items(), key=lambda item: (-abs(item[1]), item[0]))
            top = [
                Contribution(
                    name=name, label=_label(spec, name), value=by_name[name].value, amount=amount
                )
                for name, amount in ranked[:TOP_CONTRIBUTIONS]
            ]
        items.append(
            Prediction(
                file_id=file.id,
                file_name=file.file_name,
                drawing_no=None if drawing is None else drawing.value_text,
                inputs=inputs,
                missing_input_count=sum(1 for i in inputs if i.missing),
                predicted_amount=predicted,
                base_amount=base,
                rule_amount=rule,
                difference_percent=difference,
                top_contributions=top,
            )
        )
    return PredictionList(
        data_kind=settings.data_kind,
        available=True,
        reason=None,
        prices_hidden=not visible,
        notice=_notice(settings, loaded),
        items=items,
    )
