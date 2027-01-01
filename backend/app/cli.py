"""관리 CLI (ADM-01).

  python -m app.cli create-admin --login-id <아이디> --display-name <이름> [--must-change-password]
      (--must-change-password: 넘겨줄 계정. 첫 로그인에서 비밀번호를 바꿔야 한다)
  python -m app.cli reset-password --login-id <아이디>
  python -m app.cli deactivate-user --login-id <아이디>
  python -m app.cli unlock-user --login-id <아이디>   (로그인 실패로 잠긴 계정을 바로 푼다)
  python -m app.cli check-data-environment [--before-migration]   (기동 시 DB 표식 확인, KD-1)
  python -m app.cli claim-company   (회사 표식이 비어 있는 DB에 COMPANY를 한 번 적는다)
  python -m app.cli import-status-bits --file <CSV>   (상태 워드 비트표 넣기, REQ-IOT)
  python -m app.cli ext-status probe health|status [--yes-connect]   (바깥 상태 서버 한 번 확인)
  python -m app.cli ext-status resume   (인증 문제로 멈춘 수집기를 다시 돌 수 있게 푼다)
  python -m app.cli ext-status prune    (보관 기간이 지난 원본을 요약하고 지우기, 전용 DB에서만)
  python -m app.cli ext-status prepare-db   (설비 상태 전용 DB 만들기·migration·표식 확인)
      비트표 넣기·resume·prune은 설비 상태 쪽 DB에서 한다(app/iot/ext_status/store.py).
  python -m app.cli autodesk setup      (Autodesk 저장소·작업 정의·월 상한 만들기, 한 번)
  python -m app.cli autodesk enqueue --file <목록>   (목록의 도면을 Autodesk로 읽는 대기열에 넣기)
      목록은 한 줄에 도면 파일의 SHA-256 하나. cad-worker 컨테이너에서 돌린다(키가 거기에만 있다).

비밀번호는 항상 대화형으로 두 번 입력받는다(명령행 인자·환경변수로 받지 않는다).
기본 비밀번호나 하드코딩된 계정은 없다. CLI 작업도 감사 로그에 남긴다(actor 없음, cli. 접두사).
"""

import argparse
import csv
import getpass
import io
import os
import re
import sys
from collections.abc import Callable, Sequence
from datetime import date
from pathlib import Path
from typing import TextIO

from sqlalchemy import Engine, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app import cad_autodesk, login_guard
from app.admin_users import LOGIN_ID_PATTERN
from app.audit import AuditContext, record_audit, user_snapshot
from app.config import Settings, get_settings
from app.data_environment import (
    DataEnvironmentMismatch,
    check_or_claim,
    claim_company,
    precheck,
)
from app.db import get_engine
from app.iot.ext_status import collector as ext_status
from app.iot.ext_status import retention
from app.iot.ext_status import store as ext_status_store
from app.iot.ext_status.source import (
    AuthExpired,
    AuthRejected,
    LineRejected,
    SourceConfigError,
    SourceError,
    SourceUnavailable,
    build_source,
)
from app.models import CadAutodeskRun, CadFile, EquipmentStatusBit, User
from app.permissions import ADMIN_ROLE, ROLES
from app.security import PasswordPolicyError, hash_password, normalize_password
from app.user_ops import revoke_sessions, set_password

GetPass = Callable[[str], str]


class CliError(Exception):
    """사용자에게 보여줄 고정 문구. 비밀번호를 넣지 않는다."""


def _read_new_password(getpass_fn: GetPass, settings: Settings) -> str:
    first = getpass_fn("새 비밀번호: ")
    second = getpass_fn("새 비밀번호 확인: ")
    # 확인 입력도 정규화 후 비교한다(완성형/조합형으로 입력해도 같은 비밀번호).
    if normalize_password(first) != normalize_password(second):
        raise CliError("두 비밀번호가 일치하지 않습니다.")
    try:
        return hash_password(first, settings)
    except PasswordPolicyError as exc:
        raise CliError(str(exc)) from None


def create_admin(
    db: Session,
    settings: Settings,
    getpass_fn: GetPass,
    login_id: str,
    display_name: str,
    *,
    must_change_password: bool = False,
) -> None:
    """must_change_password=True: 만든 사람이 정한 비밀번호는 임시다(첫 로그인에서 바꿔야 한다)."""
    login_id = login_id.strip().lower()
    display_name = display_name.strip()
    if not re.fullmatch(LOGIN_ID_PATTERN, login_id):
        raise CliError("아이디 형식이 올바르지 않습니다(영문 소문자·숫자·._-, 3~64자).")
    if not 1 <= len(display_name) <= 100:
        raise CliError("이름은 1~100자여야 합니다.")
    if db.scalar(select(User.id).where(User.login_id == login_id)) is not None:
        raise CliError("이미 사용 중인 아이디입니다.")
    password_hash = _read_new_password(getpass_fn, settings)
    user = User(
        login_id=login_id,
        display_name=display_name,
        password_hash=password_hash,
        role=ADMIN_ROLE,
        must_change_password=must_change_password,
    )
    db.add(user)
    db.flush()
    db.refresh(user)
    record_audit(
        db,
        AuditContext.for_cli(),
        action="cli.admin_created",
        target_type="user",
        target_id=user.id,
        after=user_snapshot(user),
    )
    db.commit()


def reset_password(db: Session, settings: Settings, getpass_fn: GetPass, login_id: str) -> None:
    """비상 복구용. 운영자가 직접 정한 비밀번호이므로 변경 필요 상태로 만들지 않는다."""
    user = db.scalars(
        select(User).where(User.login_id == login_id.strip().lower()).with_for_update()
    ).one_or_none()
    if user is None:
        raise CliError("사용자를 찾을 수 없습니다.")
    password_hash = _read_new_password(getpass_fn, settings)
    before = user_snapshot(user)
    set_password(
        db,
        user_id=user.id,
        password_hash=password_hash,
        must_change_password=False,
        updated_by=None,
    )
    revoke_sessions(db, user_id=user.id)
    record_audit(
        db,
        AuditContext.for_cli(),
        action="cli.password_reset",
        target_type="user",
        target_id=user.id,
        before=before,
        after=user_snapshot(user),
    )
    db.commit()


def deactivate_user(db: Session, login_id: str) -> None:
    """계정 비활성화(임시 계정 정리용). 세션을 모두 무효화하고 감사 로그를 남긴다.

    API의 "마지막 관리자 보호"는 적용하지 않는다(관리자가 없어져도 create-admin으로 복구할 수 있다).
    """
    user = db.scalars(
        select(User).where(User.login_id == login_id.strip().lower()).with_for_update()
    ).one_or_none()
    if user is None:
        raise CliError("사용자를 찾을 수 없습니다.")
    if not user.is_active:
        raise CliError("이미 비활성화된 사용자입니다.")
    before = user_snapshot(user)
    user.is_active = False
    db.flush()
    revoke_sessions(db, user_id=user.id)
    record_audit(
        db,
        AuditContext.for_cli(),
        action="cli.user_deactivated",
        target_type="user",
        target_id=user.id,
        before=before,
        after=user_snapshot(user),
    )
    db.commit()


def unlock_user(db: Session, settings: Settings, login_id: str) -> None:
    """로그인 실패로 잠긴 계정을 바로 푼다(관리자 본인이 잠겼을 때의 복구용). 감사 로그를 남긴다."""
    user = db.scalars(
        select(User).where(User.login_id == login_id.strip().lower()).with_for_update()
    ).one_or_none()
    if user is None:
        raise CliError("사용자를 찾을 수 없습니다.")
    failures = login_guard.account_failures(db, settings, user.id)
    if failures < settings.login_max_failures_per_account:
        raise CliError("잠겨 있지 않은 계정입니다.")
    login_guard.unlock_account(db, user.id)
    record_audit(
        db,
        AuditContext.for_cli(),
        action="cli.user_login_unlocked",
        target_type="user",
        target_id=user.id,
        after={"failures": failures},
    )
    db.commit()


TEST_USER_PREFIX = "e2e_"
TEST_PASSWORD_ENV = "E2E_PASSWORD"  # noqa: S105 (환경변수 이름이지 비밀번호가 아니다)


def ensure_test_user(
    db: Session, settings: Settings, login_id: str, display_name: str, role: str, password: str
) -> None:
    """브라우저 자동 테스트용 계정을 만들거나 다시 켠다(가상 데이터 환경에서만).

    비밀번호는 호출한 쪽이 환경변수로 넘긴다(인자·파일·로그에 남기지 않는다).
    아이디는 e2e_ 로 시작해야 한다. 이미 있으면 역할·비밀번호를 다시 정하고 활성화한다.
    끝나면 deactivate-user로 끈다.
    """
    if settings.data_kind != "synthetic":
        raise CliError("테스트 계정은 가상 데이터 환경(DATA_KIND=synthetic)에서만 만듭니다.")
    login_id = login_id.strip().lower()
    if not login_id.startswith(TEST_USER_PREFIX) or not re.fullmatch(LOGIN_ID_PATTERN, login_id):
        raise CliError(f"테스트 계정 아이디는 {TEST_USER_PREFIX}로 시작해야 합니다.")
    if role not in ROLES:
        raise CliError("없는 역할입니다.")
    if not 1 <= len(display_name.strip()) <= 100:
        raise CliError("이름은 1~100자여야 합니다.")
    try:
        password_hash = hash_password(password, settings)
    except PasswordPolicyError as exc:
        raise CliError(str(exc)) from None
    user = db.scalars(select(User).where(User.login_id == login_id).with_for_update()).one_or_none()
    before = None
    if user is None:
        user = User(
            login_id=login_id,
            display_name=display_name.strip(),
            password_hash=password_hash,
            role=role,
            must_change_password=False,
        )
        db.add(user)
        db.flush()
    else:
        before = user_snapshot(user)
        user.role = role
        user.is_active = True
        set_password(
            db,
            user_id=user.id,
            password_hash=password_hash,
            must_change_password=False,
            updated_by=None,
        )
        revoke_sessions(db, user_id=user.id)
    db.flush()
    db.refresh(user)
    record_audit(
        db,
        AuditContext.for_cli(),
        action="cli.test_user_ensured",
        target_type="user",
        target_id=user.id,
        before=before,
        after=user_snapshot(user),
    )
    db.commit()


STATUS_BIT_COLUMNS = (
    "line_code",
    "word",
    "bit",
    "code_name",
    "description",
    "is_alarm",
    "effective_from",
)
_TRUE_WORDS = frozenset({"true", "1", "y", "yes"})
_FALSE_WORDS = frozenset({"false", "0", "n", "no"})


def _status_bit_row(row: dict[str, str | None]) -> tuple[dict[str, object], list[str]]:
    """CSV 한 줄 → (값, 오류 문구들). 값은 오류가 없을 때만 쓴다."""
    cell = {name: (row.get(name) or "").strip() for name in STATUS_BIT_COLUMNS}
    problems: list[str] = []
    if not 1 <= len(cell["line_code"]) <= 64:
        problems.append("line_code는 1~64자여야 합니다")
    if not 1 <= len(cell["word"]) <= 8:
        problems.append("word는 1~8자여야 합니다")
    bit = int(cell["bit"]) if re.fullmatch(r"\d{1,2}", cell["bit"]) else -1
    if not 0 <= bit <= 15:
        problems.append("bit는 0~15의 정수여야 합니다")
    if not 1 <= len(cell["code_name"]) <= 64:
        problems.append("code_name은 1~64자여야 합니다")
    if len(cell["description"]) > 200:
        problems.append("description은 200자 이하여야 합니다")
    flag = cell["is_alarm"].lower()
    if flag not in _TRUE_WORDS | _FALSE_WORDS:
        problems.append("is_alarm은 true 또는 false여야 합니다")
    effective_from: date | None = None
    try:
        effective_from = date.fromisoformat(cell["effective_from"])
    except ValueError:
        problems.append("effective_from은 YYYY-MM-DD 날짜여야 합니다")
    values: dict[str, object] = {
        "line_code": cell["line_code"],
        "word": cell["word"],
        "bit": bit,
        "mask": 1 << max(bit, 0),
        "code_name": cell["code_name"],
        "description": cell["description"],
        "is_alarm": flag in _TRUE_WORDS,
        "effective_from": effective_from,
    }
    return values, problems


def import_status_bits(db: Session, path: str) -> int:
    """상태 워드 비트표 CSV를 넣는다(REQ-IOT). 돌려주는 값: 넣거나 갱신한 줄 수.

    열: line_code,word,bit,code_name,description,is_alarm,effective_from (머리글 필수).
    같은 (라인, 워드, 비트, 적용 시작일)이 있으면 갱신한다. 형식 오류가 하나라도 있으면 줄 번호와
    함께 모아서 알리고 아무것도 넣지 않는다. 감사 로그에는 줄 수만 남긴다.
    """
    try:
        content = Path(path).read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError):
        raise CliError("파일을 읽지 못했습니다(UTF-8 CSV인지 확인해 주세요).") from None
    reader = csv.DictReader(io.StringIO(content))
    header = [name.strip() for name in reader.fieldnames or []]
    missing = [name for name in STATUS_BIT_COLUMNS if name not in header]
    if missing:
        raise CliError("머리글에 없는 열이 있습니다: " + ", ".join(missing))
    reader.fieldnames = header
    rows: list[dict[str, object]] = []
    problems: list[str] = []
    seen: dict[tuple[object, ...], int] = {}
    for line_no, row in enumerate(reader, start=2):
        values, found = _status_bit_row(row)
        key = (values["line_code"], values["word"], values["bit"], values["effective_from"])
        if not found and key in seen:
            found.append(f"{seen[key]}번째 줄과 같은 비트·적용 시작일입니다")
        if found:
            problems.extend(f"{line_no}번째 줄: {message}" for message in found)
            continue
        seen[key] = line_no
        rows.append(values)
    if problems:
        raise CliError("형식 오류가 있어 아무것도 넣지 않았습니다.\n" + "\n".join(problems))
    if not rows:
        raise CliError("넣을 줄이 없습니다.")
    statement = pg_insert(EquipmentStatusBit)
    db.execute(
        statement.on_conflict_do_update(
            index_elements=["line_code", "word", "bit", "effective_from"],
            set_={
                name: statement.excluded[name]
                for name in ("mask", "code_name", "description", "is_alarm")
            },
        ),
        rows,
    )
    record_audit(
        db,
        AuditContext.for_cli(),
        action="cli.status_bits_imported",
        target_type="equipment_status_bits",
        after={"rows": len(rows)},
    )
    db.commit()
    return len(rows)


PROBE_PLAN = {
    "health": "바깥 상태 서버의 상태 확인 주소를 한 번 부릅니다(로그인하지 않습니다).",
    "status": (
        "바깥 상태 서버에 로그인 한 번 → 지금 상태 조회 한 번 → 로그아웃을 합니다. "
        "같은 계정으로 접속해 있는 다른 곳이 있으면 그쪽 접속이 끊길 수 있습니다."
    ),
}
PROBE_ERRORS: dict[type[SourceError], str] = {
    AuthExpired: "인증이 만료됐습니다(다른 곳에서 같은 계정으로 접속했을 수 있습니다).",
    AuthRejected: "로그인을 받지 않았습니다(비밀번호 또는 권한).",
    SourceUnavailable: "바깥 상태 서버에 연결하지 못했습니다.",
    LineRejected: "요청이 거절됐습니다.",
}


def ext_status_probe(settings: Settings, target: str, yes_connect: bool, out: TextIO) -> None:
    """바깥 상태 서버를 사람이 한 번 확인한다(REQ-IOT). DB에 아무것도 쓰지 않는다.

    수집기의 "한 곳에서만"·데이터 종류 검사를 하지 않는다. 대신 --yes-connect가 없으면 무엇을
    할지만 알리고 접속하지 않는다. 결과에는 라인 코드·상태·수집지연·수집 시각·줄 수만 찍는다.
    """
    try:
        source = build_source(settings)
    except SourceConfigError as exc:
        raise CliError(str(exc)) from None
    if source is None:
        raise CliError("이 회사에는 상태 원본 모듈이 없습니다.")
    if not yes_connect:
        print(PROBE_PLAN[target], file=out)
        print("접속하지 않았습니다. 실제로 하려면 --yes-connect 를 붙여 주세요.", file=out)
        return
    try:
        if target == "health":
            print("정상" if source.health() else "정상이 아님", file=out)
            return
        source.login()
        try:
            current = source.current()
        finally:
            source.logout()
    except SourceError as exc:
        raise CliError(PROBE_ERRORS.get(type(exc), "바깥 상태 서버 오류입니다.")) from None
    for line in current:
        at = "수집 시각 없음" if line.collected_at is None else line.collected_at.isoformat()
        print(
            f"{line.line_code}\t{line.line_state}\t"
            f"{'수집지연' if line.stale else '정상'}\t{at}\t줄 {line.item_count}개",
            file=out,
        )
    print(f"라인 {len(current)}개", file=out)


def ext_status_resume(db: Session) -> int:
    """멈춘 수집기를 다시 돌 수 있게 푼다(감사 로그). 수집기는 따로 다시 띄운다."""
    count = ext_status.resume(db)
    if count == 0:
        raise CliError("멈춘 상태가 아닙니다.")
    record_audit(
        db,
        AuditContext.for_cli(),
        action="cli.ext_status_resumed",
        target_type="ext_status_cursors",
        after={"lines": count},
    )
    db.commit()
    return count


def autodesk_setup(settings: Settings, client: cad_autodesk.ApsClient | None = None) -> int:
    """Autodesk 쪽 준비(저장소, 작업 정의, 월 처리 시간 상한). 건 상한(시간)을 돌려준다."""
    client = client or cad_autodesk.default_client(settings)
    if client is None:
        reason = cad_autodesk.availability(settings)
        raise CliError(f"Autodesk가 아직 연결되지 않았습니다(사유: {reason}).")
    hours = int(cad_autodesk.stop_seconds(settings) // 3600)
    if hours < 1:
        raise CliError("멈춤 선이 1시간보다 작아 Autodesk 쪽 월 상한을 걸 수 없습니다.")
    try:
        client.setup(hours)
    except cad_autodesk.ApsError as exc:
        raise CliError(f"Autodesk 준비에 실패했습니다(사유: {exc.reason}).") from None
    return hours


def autodesk_enqueue(db: Session, path: str) -> tuple[int, int]:
    """목록(SHA-256)의 도면을 대기열에 넣는다. (넣은 수, 건너뛴 수). 없는 도면이 있으면 멈춘다."""
    try:
        lines = Path(path).read_text("utf-8").split()
    except OSError:
        raise CliError("목록 파일을 읽을 수 없습니다.") from None
    wanted = list(dict.fromkeys(lines))
    found = {
        row.file_sha256: row.id
        for row in db.execute(
            select(CadFile.file_sha256, CadFile.id).where(
                CadFile.file_sha256.in_(wanted),
                CadFile.file_format.in_(list(cad_autodesk.ACTIVITIES)),
            )
        )
    }
    missing = len(wanted) - len(found)
    if not wanted or missing:
        raise CliError(f"목록 {len(wanted)}개 가운데 {missing}개가 올린 도면(DWG·DXF)에 없습니다.")
    added = 0
    for digest in wanted:
        file_id = found[digest]
        done = db.scalar(
            select(CadAutodeskRun.id).where(
                CadAutodeskRun.file_id == file_id, CadAutodeskRun.status == "ok"
            )
        )
        if done is None and cad_autodesk.enqueue(db, file_id, None) is not None:
            added += 1
    record_audit(
        db,
        AuditContext.for_cli(),
        action="cli.autodesk_enqueued",
        target_type="cad_file",
        after={"listed": len(wanted), "queued": added},
    )
    db.commit()
    return added, len(wanted) - added


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m app.cli")
    sub = parser.add_subparsers(dest="command", required=True)
    create = sub.add_parser("create-admin", help="관리자 계정 생성")
    create.add_argument("--login-id", required=True)
    create.add_argument("--display-name", required=True)
    create.add_argument(
        "--must-change-password",
        action="store_true",
        help="첫 로그인에서 비밀번호를 바꾸게 한다(남에게 넘겨줄 계정)",
    )
    reset = sub.add_parser("reset-password", help="비상 복구: 사용자 비밀번호 재설정")
    reset.add_argument("--login-id", required=True)
    deactivate = sub.add_parser("deactivate-user", help="계정 비활성화(세션 무효화, 감사 로그)")
    deactivate.add_argument("--login-id", required=True)
    unlock = sub.add_parser("unlock-user", help="로그인 실패로 잠긴 계정 바로 풀기(감사 로그)")
    unlock.add_argument("--login-id", required=True)
    test_user = sub.add_parser(
        "ensure-test-user",
        help=f"자동 테스트 계정 만들기·다시 켜기(가상 환경만, 비밀번호는 {TEST_PASSWORD_ENV})",
    )
    test_user.add_argument("--login-id", required=True)
    test_user.add_argument("--display-name", required=True)
    test_user.add_argument("--role", required=True)
    check = sub.add_parser(
        "check-data-environment", help="DB 표식(회사·데이터 종류) 확인(없으면 생성, 다르면 실패)"
    )
    check.add_argument(
        "--before-migration",
        action="store_true",
        help="migration 전에 하는 사전 검사(표식을 만들지 않고, 이전 스키마에서도 동작)",
    )
    sub.add_parser(
        "claim-company", help="회사 표식이 비어 있는 DB에 설정된 회사(COMPANY)를 한 번 적는다"
    )
    bits = sub.add_parser("import-status-bits", help="상태 워드 비트표 CSV 넣기(감사 로그)")
    bits.add_argument("--file", required=True)
    ext = sub.add_parser("ext-status", help="바깥 상태 서버 수집(확인·다시 돌리기·정리)")
    ext_sub = ext.add_subparsers(dest="ext_command", required=True)
    probe = ext_sub.add_parser("probe", help="바깥 상태 서버를 한 번 확인한다(DB에 쓰지 않는다)")
    probe.add_argument("target", choices=sorted(PROBE_PLAN))
    probe.add_argument(
        "--yes-connect",
        action="store_true",
        help="실제로 접속한다(없으면 무엇을 할지만 알린다)",
    )
    ext_sub.add_parser("resume", help="인증 문제로 멈춘 수집기를 다시 돌 수 있게 푼다(감사 로그)")
    ext_sub.add_parser(
        "prune",
        help="보관 기간이 지난 원본을 분 단위로 요약한 뒤 지운다(상태가 바뀐 것은 남긴다)",
    )
    ext_sub.add_parser(
        "prepare-db",
        help="설비 상태 전용 DB를 쓸 수 있게 한다(없으면 생성, migration, 표식 확인)",
    )
    autodesk = sub.add_parser("autodesk", help="Autodesk 도면 읽기 비교(준비·대기열)")
    autodesk_sub = autodesk.add_subparsers(dest="autodesk_command", required=True)
    autodesk_sub.add_parser("setup", help="Autodesk 저장소·작업 정의·월 상한을 만든다(한 번)")
    queue = autodesk_sub.add_parser("enqueue", help="목록의 도면을 대기열에 넣는다(감사 로그)")
    queue.add_argument("--file", required=True, help="한 줄에 도면 파일의 SHA-256 하나")
    return parser


def main(
    argv: Sequence[str] | None = None,
    *,
    getpass_fn: GetPass = getpass.getpass,
    engine: Engine | None = None,
    settings: Settings | None = None,
    out: TextIO = sys.stdout,
    err: TextIO = sys.stderr,
) -> int:
    args = _parser().parse_args(argv)
    settings = settings or get_settings()
    engine = engine or get_engine()
    try:
        if args.command == "check-data-environment":
            check = precheck if args.before_migration else check_or_claim
            print(check(engine, settings.company, settings.data_kind), file=out)
            return 0
        if args.command == "claim-company":
            print(claim_company(engine, settings.company, settings.data_kind), file=out)
            return 0
        if args.command == "ext-status" and args.ext_command == "probe":
            # DB를 쓰지 않는다(세션을 열지 않는다)
            ext_status_probe(settings, args.target, args.yes_connect, out)
            return 0
        if args.command == "ext-status" and args.ext_command == "prepare-db":
            try:
                print(ext_status_store.prepare(settings, engine), file=out)
            except ValueError as exc:
                raise CliError(str(exc)) from None
            return 0
        if args.command in ("ext-status", "import-status-bits"):
            # 설비 상태 표는 설비 상태 쪽 DB에 있다(전용 DB를 쓰지 않으면 지금 DB)
            try:
                engine = ext_status_store.status_engine(settings, engine)
            except ValueError as exc:
                raise CliError(str(exc)) from None
        if args.command == "autodesk" and args.autodesk_command == "setup":
            hours = autodesk_setup(settings)
            print(f"Autodesk 준비를 마쳤습니다. 월 처리 시간 상한 {hours}시간.", file=out)
            return 0
        with Session(engine) as db:
            if args.command == "autodesk":
                added, skipped = autodesk_enqueue(db, args.file)
                print(f"대기열에 {added}개를 넣었습니다(건너뜀 {skipped}개).", file=out)
            elif args.command == "import-status-bits":
                count = import_status_bits(db, args.file)
                print(f"비트표 {count}줄을 넣었습니다.", file=out)
            elif args.command == "ext-status" and args.ext_command == "resume":
                count = ext_status_resume(db)
                print(
                    f"멈춘 상태를 풀었습니다(라인 {count}개). 수집기를 다시 띄워 주세요.", file=out
                )
            elif args.command == "ext-status":
                try:
                    pruned = retention.prune(db, settings)
                except retention.NotStatusDatabase as exc:
                    raise CliError(str(exc)) from None
                db.commit()
                print(
                    f"분 단위 요약 {pruned.minutes}건을 만들고, 보관 기간이 지난 원본 "
                    f"{pruned.snapshots}건과 측정값 {pruned.telemetry}건을 지웠습니다.",
                    file=out,
                )
            elif args.command == "create-admin":
                create_admin(
                    db,
                    settings,
                    getpass_fn,
                    args.login_id,
                    args.display_name,
                    must_change_password=args.must_change_password,
                )
                if args.must_change_password:
                    print(
                        "관리자 계정을 만들었습니다. 첫 로그인에서 비밀번호를 바꿔야 합니다.",
                        file=out,
                    )
                else:
                    print("관리자 계정을 만들었습니다.", file=out)
            elif args.command == "ensure-test-user":
                password = os.environ.get(TEST_PASSWORD_ENV, "")
                if not password:
                    raise CliError(f"환경변수 {TEST_PASSWORD_ENV}가 비어 있습니다.")
                ensure_test_user(
                    db, settings, args.login_id, args.display_name, args.role, password
                )
                print("테스트 계정을 준비했습니다.", file=out)
            elif args.command == "deactivate-user":
                deactivate_user(db, args.login_id)
                print("계정을 비활성화했습니다. 기존 세션은 모두 무효화되었습니다.", file=out)
            elif args.command == "unlock-user":
                unlock_user(db, settings, args.login_id)
                print("로그인 잠금을 풀었습니다. 비밀번호와 세션은 그대로입니다.", file=out)
            else:
                reset_password(db, settings, getpass_fn, args.login_id)
                print("비밀번호를 재설정했습니다. 기존 세션은 모두 무효화되었습니다.", file=out)
    except (CliError, DataEnvironmentMismatch) as exc:
        print(f"오류: {exc}", file=err)
        return 1
    except Exception as exc:
        # 예외 원문에는 접속 정보가 들어 있을 수 있으므로 클래스 이름만 출력한다.
        print(f"오류: 작업에 실패했습니다 ({type(exc).__name__}).", file=err)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
