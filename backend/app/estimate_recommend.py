"""견적 값 추천 (QTE-03): 지난 견적의 같은 항목 값으로 추천값과 근거를 만든다.

- 자료: 이 회사 DB에서 확정한 견적의 값(estimate_values.rec_key가 같은 것) 가운데
  견적일이 설정한 기간(estimate_history_days, 기본 2년) 안인 것. 그보다 오래된 것은 쓰지 않는다.
  회사 견적 도구가 다른 자료(단가표, 지난 견적 이력)의 값을 관찰값으로 더 넘길 수 있다.
- 방법: latest(가장 최근 값), median(가운데 값), nearest(크기 값이 가까운 지난 건 몇 개의
  가운데 값), linear(크기 값에 대한 직선 회귀).
  어느 항목에 어느 방법을 쓰는지는 회사 견적 도구가 정한다
  (저장소 밖에서 실제 자료로 겨뤄 고른다. 고른 근거는 회사별 결정 기록).
- 근거: 방법, 지난 견적 건수, 값의 범위(최소~최대), 견적번호. 건수가 기준보다 적으면 weak.
- 자료가 0건이면 추천하지 않는다(None → 호출한 쪽이 "없음"으로 둔다).
계산은 Decimal로만 한다.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import TYPE_CHECKING, Any, Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.estimate import ValueDraft
from app.models import Estimate, EstimateValue

if TYPE_CHECKING:
    from app.config import Settings

Method = Literal["latest", "median", "nearest", "linear"]
METHOD_LABELS: dict[str, str] = {
    "latest": "가장 최근 값",
    "median": "가운데 값",
    "nearest": "크기가 가까운 지난 건의 가운데 값",
    "linear": "크기에 따른 직선 추정",
}
# nearest가 보는 지난 건 수 [가정]
NEAREST_COUNT = 3
# 근거로 보여 주는 견적번호 수
MAX_SOURCES = 5


@dataclass(frozen=True)
class Observation:
    """지난 값 하나. feature = 크기 값(없으면 None), on = 그 견적의 날짜, source = 견적번호 등."""

    value: Decimal
    on: date
    source: str
    feature: Decimal | None = None


@dataclass(frozen=True)
class Recommendation:
    value: Decimal
    method: str
    count: int
    minimum: Decimal
    maximum: Decimal
    sources: tuple[str, ...]
    # 근거 건수가 기준보다 적다(화면에서 더 눈에 띄게)
    weak: bool

    def basis(self) -> dict[str, Any]:
        return {
            "method": self.method,
            "method_label": METHOD_LABELS.get(self.method, self.method),
            "count": self.count,
            "min": f"{self.minimum.normalize():f}",
            "max": f"{self.maximum.normalize():f}",
            "sources": list(self.sources),
            "weak": self.weak,
        }

    def reason(self) -> str:
        text = f"지난 견적 {self.count}건으로 추천한 값입니다({METHOD_LABELS[self.method]})."
        return text + (" 근거 건수가 적습니다." if self.weak else "")


NO_HISTORY = "추천할 지난 견적이 없습니다."


def fill(
    draft: ValueDraft, found: Recommendation | None, none_reason: str = NO_HISTORY
) -> ValueDraft:
    """추천이 있으면 추정(노랑)으로, 없으면 없음(빨강)으로 값을 채운다."""
    if found is None:
        draft.value, draft.state, draft.origin, draft.reason = None, "missing", "none", none_reason
    else:
        draft.value, draft.state, draft.origin = found.value, "estimated", "recommended"
        draft.reason, draft.basis = found.reason(), found.basis()
    return draft


def median(values: Sequence[Decimal]) -> Decimal:
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / 2


def _latest(observations: Sequence[Observation]) -> Decimal:
    return max(observations, key=lambda o: o.on).value


def _nearest(observations: Sequence[Observation], feature: Decimal) -> Decimal | None:
    sized = [o for o in observations if o.feature is not None]
    if not sized:
        return None
    sized.sort(key=lambda o: (abs((o.feature or Decimal(0)) - feature), -o.on.toordinal()))
    return median([o.value for o in sized[:NEAREST_COUNT]])


def _linear(observations: Sequence[Observation], feature: Decimal) -> Decimal | None:
    """최소제곱 직선. 크기 값이 다른 건이 3건 미만이거나 추정값이 음수이면 None."""
    points = [(o.feature, o.value) for o in observations if o.feature is not None]
    if len({x for x, _ in points}) < 3:
        return None
    n = Decimal(len(points))
    mean_x = sum((x for x, _ in points), Decimal(0)) / n
    mean_y = sum((y for _, y in points), Decimal(0)) / n
    spread = sum(((x - mean_x) ** 2 for x, _ in points), Decimal(0))
    if spread == 0:
        return None
    slope = sum(((x - mean_x) * (y - mean_y) for x, y in points), Decimal(0)) / spread
    value = mean_y + slope * (feature - mean_x)
    return value if value >= 0 else None


def recommend(
    observations: Sequence[Observation],
    method: Method,
    *,
    feature: Decimal | None = None,
    min_count: int = 3,
    quantum: Decimal = Decimal(1),
) -> Recommendation | None:
    """관찰값으로 추천값 하나. 관찰값이 없으면 None.

    크기 값이 필요한 방법(nearest, linear)을 쓸 수 없으면 가운데 값으로 내려간다
    (실제로 쓴 방법이 근거에 남는다).
    """
    if not observations:
        return None
    used: str = method
    value: Decimal | None = None
    if method == "latest":
        value = _latest(observations)
    elif method == "nearest" and feature is not None:
        value = _nearest(observations, feature)
    elif method == "linear" and feature is not None:
        value = _linear(observations, feature)
    if value is None:
        used, value = "median", median([o.value for o in observations])
    recent = sorted(observations, key=lambda o: o.on, reverse=True)
    sources: list[str] = []
    for o in recent:
        if o.source not in sources:
            sources.append(o.source)
    return Recommendation(
        value=value.quantize(quantum, rounding=ROUND_HALF_UP),
        method=used,
        count=len(observations),
        minimum=min(o.value for o in observations),
        maximum=max(o.value for o in observations),
        sources=tuple(sources[:MAX_SOURCES]),
        weak=len(observations) < min_count,
    )


class Recommender:
    """한 견적을 만드는 동안 쓰는 추천기(이 회사 DB의 확정 견적을 읽는다)."""

    def __init__(self, db: Session, settings: "Settings", on: date) -> None:
        self._db = db
        self._kind = settings.data_kind
        self._since = on - timedelta(days=settings.estimate_history_days)
        self._on = on
        self.min_count = settings.estimate_min_basis_count
        self._cache: dict[str, list[Observation]] = {}

    @property
    def since(self) -> date:
        """추천에 쓰는 가장 이른 견적일."""
        return self._since

    def history(self, rec_key: str) -> list[Observation]:
        """확정한 견적에서 이 묶음 이름으로 남은 값(기간 안, 견적일까지)."""
        if rec_key not in self._cache:
            rows = self._db.execute(
                select(
                    EstimateValue.value,
                    EstimateValue.rec_feature,
                    Estimate.quote_date,
                    Estimate.estimate_no,
                )
                .join(Estimate, Estimate.id == EstimateValue.estimate_id)
                .where(
                    EstimateValue.rec_key == rec_key,
                    EstimateValue.value.is_not(None),
                    Estimate.status == "confirmed",
                    Estimate.data_source == self._kind,
                    Estimate.quote_date >= self._since,
                    Estimate.quote_date <= self._on,
                )
                .order_by(Estimate.quote_date.desc(), Estimate.id.desc())
            ).all()
            self._cache[rec_key] = [
                Observation(value=value, on=on, source=number, feature=feature)
                for value, feature, on, number in rows
                if value is not None
            ]
        return self._cache[rec_key]

    def suggest(
        self,
        rec_keys: Sequence[str],
        method: Method,
        *,
        feature: Decimal | None = None,
        quantum: Decimal = Decimal(1),
        extra: Sequence[Observation] = (),
    ) -> Recommendation | None:
        """묶음 이름을 좁은 것부터 넓은 것 순서로 보고, 자료가 있는 첫 묶음으로 추천한다.

        extra = 회사 견적 도구가 다른 자료에서 가져온 관찰값(첫 묶음에 더한다). 기간 밖의 것은 뺀다.
        """
        more = [o for o in extra if self._since <= o.on <= self._on]
        for index, key in enumerate(rec_keys):
            observations = self.history(key) + (more if index == 0 else [])
            if observations:
                return recommend(
                    observations,
                    method,
                    feature=feature,
                    min_count=self.min_count,
                    quantum=quantum,
                )
        if more:
            return recommend(
                more, method, feature=feature, min_count=self.min_count, quantum=quantum
            )
        return None
