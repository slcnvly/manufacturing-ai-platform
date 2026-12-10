"""요청 템플릿의 회사별 예시값.

템플릿 정의(specs.py)에는 회사 제품·설비의 말을 적지 않고 "{ex:이름}" 자리표로 둔다. 문서와 엑셀을
만들 때 그 회사의 예시값(app/companies/<회사>/request_examples.py의 EXAMPLES)으로 바꾼다.
예시값은 모두 가상이다. 회사에 예시값이 없거나 자리표의 이름이 없으면 만들지 않는다(다른 회사의
말로 대신하지 않는다).
"""

import dataclasses
import importlib
import re
from collections.abc import Mapping
from typing import Any

from data_requests.specs import DATASETS, DatasetSpec, FieldSpec

TOKEN = re.compile(r"\{ex:([a-z_]+)\}")


class ExampleError(ValueError):
    """회사 예시값이 없거나 모자란다(고정 문구만 담는다)."""


def token_names(datasets: tuple[DatasetSpec, ...] = DATASETS) -> set[str]:
    """템플릿 정의에 쓰인 자리표 이름 전체."""
    names: set[str] = set()
    for spec in datasets:
        for field in spec.fields:
            for value in dataclasses.astuple(field):
                if isinstance(value, str):
                    names.update(TOKEN.findall(value))
        for row in spec.examples:
            for value in row:
                if isinstance(value, str):
                    names.update(TOKEN.findall(value))
    return names


def company_examples(company: str) -> Mapping[str, str]:
    """그 회사의 예시값. 회사 폴더에 예시 파일이 없으면 ExampleError."""
    try:
        module = importlib.import_module(f"app.companies.{company}.request_examples")
    except ModuleNotFoundError as exc:
        raise ExampleError("이 회사의 요청 템플릿 예시값이 없습니다.") from exc
    examples: Mapping[str, str] = module.EXAMPLES
    return examples


def _fill(value: Any, examples: Mapping[str, str]) -> Any:
    if not isinstance(value, str):
        return value

    def replace(match: re.Match[str]) -> str:
        name = match.group(1)
        if name not in examples:
            raise ExampleError(f"요청 템플릿 예시값이 없습니다: {name}")
        return examples[name]

    return TOKEN.sub(replace, value)


def _fill_field(field: FieldSpec, examples: Mapping[str, str]) -> FieldSpec:
    changes = {f.name: _fill(getattr(field, f.name), examples) for f in dataclasses.fields(field)}
    return dataclasses.replace(field, **changes)


def localized(company: str) -> tuple[DatasetSpec, ...]:
    """자리표를 그 회사의 예시값으로 바꾼 템플릿 정의."""
    examples = company_examples(company)
    return tuple(
        dataclasses.replace(
            spec,
            fields=tuple(_fill_field(field, examples) for field in spec.fields),
            examples=tuple(tuple(_fill(v, examples) for v in row) for row in spec.examples),
        )
        for spec in DATASETS
    )
