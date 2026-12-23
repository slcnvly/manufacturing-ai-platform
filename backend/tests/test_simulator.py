"""synthetic 생성기 테스트 (HUB-01, HUB-02, MST-03): 결정성, 업무 키 유일성, 사례 파일 기대 결과."""

from pathlib import Path

import pytest

from app.order_excel import HEADERS, FileRejected, UploadLimits, read_sheet, validate_row
from simulator.orders import (
    CUSTOMERS,
    ITEMS,
    Case,
    case_normal,
    cases,
    main,
    many_rows,
    normal_rows,
    other_batch_rows,
)

# 경계 사례 상한. 정상 파일(30행)보다 커야 한다.
BOUNDARY = 40
LIMITS = UploadLimits(50 * 1024 * 1024, 100, BOUNDARY)


def _key(row: list[object]) -> tuple[object, object]:
    return row[HEADERS.index("수주번호")], row[HEADERS.index("행번호")]


def test_hub01_same_seed_same_rows() -> None:
    assert normal_rows() == normal_rows()
    assert normal_rows(seed=1) != normal_rows()


def test_hub01_same_seed_same_cell_values_in_file() -> None:
    """파일 바이트(생성 시각 포함)는 달라도 읽은 셀 값은 같다."""
    first = read_sheet(case_normal(), UploadLimits(50 * 1024 * 1024, 100, 100)).rows
    second = read_sheet(case_normal(), UploadLimits(50 * 1024 * 1024, 100, 100)).rows
    assert first == second


def test_hub01_normal_rows_unique_keys_and_valid_format() -> None:
    rows = normal_rows()
    assert len({_key(r) for r in rows}) == len(rows) == 30
    item_codes = {code for code, _, _ in ITEMS}
    customer_codes = {code for code, _ in CUSTOMERS}
    for row in rows:
        cells = dict(zip(HEADERS, row, strict=True))
        assert validate_row(cells).errors == []
        assert cells["품목코드"] in item_codes and cells["거래처코드"] in customer_codes


def test_hub01_generated_names_have_no_synthetic_word() -> None:
    """생성기의 품목·거래처 이름에 "가상"·"synthetic"이 없다 (HUB-01, 2026-12-23 PM 결정).

    화면에 표시하지 않기로 했다. 생성기 자료인지는 행의 data_source로 구분한다.
    """
    names = [name for _, name, _ in ITEMS] + [name for _, name in CUSTOMERS]
    assert names and all(name.strip() for name in names)
    assert not any("가상" in name or "synthetic" in name.lower() for name in names)


def test_hub01_other_batch_overlaps_two_keys() -> None:
    normal_keys = {_key(r) for r in normal_rows()}
    overlap = [_key(r) in normal_keys for r in other_batch_rows()]
    assert overlap == [True, True, False]


def test_hub01_many_rows_unique() -> None:
    assert len({_key(r) for r in many_rows(50)}) == 50


@pytest.mark.parametrize(
    "case", [c for c in cases(max_rows=BOUNDARY) if c.expect != "rows"], ids=lambda c: c.file_name
)
def test_hub01_case_file_level_expectation(case: Case) -> None:
    """파일 단위 기대(ok/file)가 실제 검사 결과와 맞는다(행 오류 사례는 API 테스트에서 검증)."""
    from app.order_excel import check_file_name, inspect_container

    content = case.build()
    try:
        check_file_name(case.file_name)
        inspect_container(content, LIMITS)
        read_sheet(content, LIMITS)
        outcome = "ok"
    except FileRejected:
        outcome = "file"
    assert outcome == case.expect


def test_hub01_write_files_cli(tmp_path: Path) -> None:
    assert main(["write-files", "--out", str(tmp_path), "--max-rows", "20"]) == 0
    names = sorted(p.name for p in tmp_path.iterdir())
    assert names == sorted(c.file_name for c in cases(20))
    assert len(names) == 16


def test_hub01_key_prefix_changes_only_order_numbers(tmp_path: Path) -> None:
    """시연용 접두어: 수주번호만 바뀌고, 파일 사이 키 겹침(01과 12)은 유지된다."""
    from simulator.orders import apply_key_prefix, case_header_whitespace, case_other_batch_key

    def order_nos(content: bytes) -> list[object]:
        return [cells["수주번호"] for _, cells in read_sheet(content, LIMITS).rows]

    normal = order_nos(apply_key_prefix(case_normal(), "DEMO1-"))
    other = order_nos(apply_key_prefix(case_other_batch_key(), "DEMO1-"))
    assert all(str(n).startswith("DEMO1-") for n in normal + other)
    assert other[:2] == normal[:2]
    assert order_nos(apply_key_prefix(case_header_whitespace(), "DEMO1-"))[0] == "DEMO1-2610-00001"
    assert order_nos(apply_key_prefix(case_normal(), "SO-")) == order_nos(case_normal())
    assert (
        main(["write-files", "--out", str(tmp_path), "--max-rows", "20", "--key-prefix", "D-"]) == 0
    )
    assert order_nos((tmp_path / "01_normal.xlsx").read_bytes())[0] == "D-2610-00001"
