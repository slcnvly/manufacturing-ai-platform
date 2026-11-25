"""관리 CLI 테스트: create-admin, reset-password (ADM-01, ADM-02)."""

import io
import unicodedata
from collections.abc import Callable, Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from app.cli import main
from app.config import get_settings
from tests.helpers import audit_rows, audit_text, create_user, login, login_ok

NEW_PASSWORD = "Cli-Entered-Passphrase-01"
HANDOVER_ARGV = [
    "create-admin",
    "--login-id",
    "handover",
    "--display-name",
    "관리자",
    "--must-change-password",
]


def _getpass(*answers: str) -> Callable[[str], str]:
    it: Iterator[str] = iter(answers)
    return lambda prompt: next(it)


def _run(engine: Engine, argv: list[str], *answers: str) -> tuple[int, str]:
    out, err = io.StringIO(), io.StringIO()
    code = main(
        argv,
        getpass_fn=_getpass(*answers),
        engine=engine,
        settings=get_settings(),
        out=out,
        err=err,
    )
    return code, out.getvalue() + err.getvalue()


def _user_count(engine: Engine) -> int:
    with engine.connect() as connection:
        return int(connection.execute(text("SELECT count(*) FROM users")).scalar_one())


def test_create_admin(test_engine: Engine, client: TestClient) -> None:
    code, output = _run(
        test_engine,
        ["create-admin", "--login-id", "Root", "--display-name", "관리자"],
        NEW_PASSWORD,
        NEW_PASSWORD,
    )

    assert code == 0
    assert NEW_PASSWORD not in output
    me = login(client, "root", NEW_PASSWORD).json()
    assert me["role"] == "admin"
    assert me["must_change_password"] is False
    [row] = audit_rows(test_engine, "cli.admin_created")
    assert row["actor_user_id"] is None
    assert row["request_id"]
    assert NEW_PASSWORD not in audit_text(test_engine)


def test_create_admin_must_change_password(test_engine: Engine, client: TestClient) -> None:
    """ADM-01: 넘겨줄 관리자 계정은 첫 로그인에서 비밀번호를 바꿔야 다른 API를 쓸 수 있다."""
    code, output = _run(
        test_engine,
        HANDOVER_ARGV,
        NEW_PASSWORD,
        NEW_PASSWORD,
    )

    assert code == 0
    assert "첫 로그인에서 비밀번호를 바꿔야 합니다" in output
    assert NEW_PASSWORD not in output
    me = login(client, "handover", NEW_PASSWORD).json()
    assert me["role"] == "admin"
    assert me["must_change_password"] is True
    [row] = audit_rows(test_engine, "cli.admin_created")
    assert row["after"]["must_change_password"] is True

    # 실패 경로: 바꾸기 전에는 다른 API가 막힌다
    blocked = client.get("/admin/users")
    assert blocked.status_code == 403
    assert blocked.json()["code"] == "password_change_required"


def test_create_admin_must_change_password_rejects_bad_password(test_engine: Engine) -> None:
    """ADM-01: 옵션을 줘도 비밀번호 규칙은 그대로다(계정이 만들어지지 않는다)."""
    code, output = _run(
        test_engine,
        HANDOVER_ARGV,
        "x" * 9,
        "x" * 9,
    )

    assert code == 1
    assert "10자 이상" in output
    assert _user_count(test_engine) == 0


def test_create_admin_accepts_exactly_minimum_length(
    test_engine: Engine, client: TestClient
) -> None:
    """ADM-01: 최소 길이는 10자다. 딱 10자는 받고(경계), 그 비밀번호로 로그인된다."""
    assert get_settings().password_min_length == 10
    ten = "Ab3-ten-ch"
    assert len(ten) == 10
    code, _ = _run(
        test_engine, ["create-admin", "--login-id", "root", "--display-name", "관리자"], ten, ten
    )
    assert code == 0
    assert login(client, "root", ten).status_code == 200


@pytest.mark.parametrize(
    ("answers", "message"),
    [
        ((NEW_PASSWORD, NEW_PASSWORD + "x"), "일치하지 않습니다"),
        (("x" * 9, "x" * 9), "10자 이상"),
    ],
)
def test_create_admin_rejects_bad_password(
    test_engine: Engine, answers: tuple[str, str], message: str
) -> None:
    code, output = _run(
        test_engine, ["create-admin", "--login-id", "root", "--display-name", "관리자"], *answers
    )

    assert code == 1
    assert message in output
    assert _user_count(test_engine) == 0
    assert audit_rows(test_engine) == []


def test_create_admin_rejects_duplicate_and_bad_login_id(test_engine: Engine) -> None:
    create_user(test_engine, "root")

    dup, _ = _run(test_engine, ["create-admin", "--login-id", "root", "--display-name", "x"])
    bad, _ = _run(test_engine, ["create-admin", "--login-id", "a b", "--display-name", "x"])

    assert (dup, bad) == (1, 1)
    assert _user_count(test_engine) == 1


def test_reset_password_revokes_sessions(
    test_engine: Engine, make_client: Callable[[], TestClient]
) -> None:
    create_user(test_engine, "root", role="admin", must_change_password=True)
    old_session = make_client()
    login_ok(old_session, "root")

    code, output = _run(
        test_engine, ["reset-password", "--login-id", "root"], NEW_PASSWORD, NEW_PASSWORD
    )

    assert code == 0
    assert NEW_PASSWORD not in output
    assert old_session.get("/auth/me").status_code == 401
    me = login(make_client(), "root", NEW_PASSWORD).json()
    assert me["must_change_password"] is False
    [row] = audit_rows(test_engine, "cli.password_reset")
    assert row["actor_user_id"] is None
    assert "argon2" not in audit_text(test_engine)


def test_reset_password_unknown_user(test_engine: Engine) -> None:
    code, output = _run(test_engine, ["reset-password", "--login-id", "ghost"])

    assert code == 1
    assert "찾을 수 없습니다" in output
    assert audit_rows(test_engine) == []


def test_deactivate_user_revokes_sessions_and_blocks_login(
    test_engine: Engine, make_client: Callable[[], TestClient]
) -> None:
    """ADM-01: CLI 비활성화는 세션을 끊고 로그인을 막으며 감사 로그를 남긴다."""
    create_user(test_engine, "temp-admin", role="admin")
    session = make_client()
    login_ok(session, "temp-admin")

    code, _ = _run(test_engine, ["deactivate-user", "--login-id", "Temp-Admin"])

    assert code == 0
    assert session.get("/auth/me").status_code == 401
    [row] = audit_rows(test_engine, "cli.user_deactivated")
    assert row["actor_user_id"] is None
    with test_engine.connect() as connection:
        active = connection.execute(
            text("SELECT is_active FROM users WHERE login_id = 'temp-admin'")
        ).scalar_one()
    assert active is False


def test_deactivate_user_unknown_or_already_inactive(test_engine: Engine) -> None:
    """ADM-01 실패 경로: 없는 계정과 이미 비활성인 계정은 오류, 감사 로그를 더 남기지 않는다."""
    create_user(test_engine, "temp-admin", role="admin")
    ghost, ghost_out = _run(test_engine, ["deactivate-user", "--login-id", "ghost"])
    first, _ = _run(test_engine, ["deactivate-user", "--login-id", "temp-admin"])
    again, again_out = _run(test_engine, ["deactivate-user", "--login-id", "temp-admin"])

    assert (ghost, first, again) == (1, 0, 1)
    assert "찾을 수 없습니다" in ghost_out
    assert "이미 비활성화" in again_out
    assert len(audit_rows(test_engine, "cli.user_deactivated")) == 1


def test_unlock_user_lets_locked_account_log_in(test_engine: Engine, client: TestClient) -> None:
    """ADM-01: CLI 잠금 해제. 잠긴 계정이 바로 로그인되고 감사 로그가 남는다."""
    create_user(test_engine, "temp-admin", role="admin")
    for _ in range(get_settings().login_max_failures_per_account):
        login(client, "temp-admin", "Wrong-Passphrase-000")
    assert login(client, "temp-admin").status_code == 401

    code, output = _run(test_engine, ["unlock-user", "--login-id", "Temp-Admin"])

    assert code == 0 and "잠금을 풀었습니다" in output
    assert login(client, "temp-admin").status_code == 200
    [row] = audit_rows(test_engine, "cli.user_login_unlocked")
    assert row["actor_user_id"] is None and row["after"] == {"failures": 5}


def test_unlock_user_unknown_or_not_locked(test_engine: Engine) -> None:
    """ADM-01 실패 경로: 없는 계정과 잠기지 않은 계정은 오류, 감사 로그를 남기지 않는다."""
    create_user(test_engine, "temp-admin", role="admin")
    ghost, ghost_out = _run(test_engine, ["unlock-user", "--login-id", "ghost"])
    idle, idle_out = _run(test_engine, ["unlock-user", "--login-id", "temp-admin"])

    assert (ghost, idle) == (1, 1)
    assert "찾을 수 없습니다" in ghost_out and "잠겨 있지 않은" in idle_out
    assert audit_rows(test_engine, "cli.user_login_unlocked") == []


# --- NFKC 정규화: CLI ---

HANGUL_PASSWORD = "가나다라마바사아자차카타파하한글"  # 15음절
NFC = unicodedata.normalize("NFC", HANGUL_PASSWORD)
NFD = unicodedata.normalize("NFD", HANGUL_PASSWORD)


def test_cli_hangul_password_nfc_nfd(
    test_engine: Engine, make_client: Callable[[], TestClient]
) -> None:
    # 생성: 첫 입력은 조합형, 확인 입력은 완성형 → 같은 비밀번호로 인정
    code, _ = _run(
        test_engine, ["create-admin", "--login-id", "root", "--display-name", "관리자"], NFD, NFC
    )
    assert code == 0
    assert login(make_client(), "root", NFC).status_code == 200

    # 재설정: 완성형으로 설정 → 조합형으로 로그인
    code, _ = _run(test_engine, ["reset-password", "--login-id", "root"], NFC + "끝", NFC + "끝")
    assert code == 0
    assert login(make_client(), "root", unicodedata.normalize("NFD", NFC + "끝")).status_code == 200


def test_cli_counts_length_after_normalization(test_engine: Engine) -> None:
    # 조합형으로는 10자를 넘지만 정규화하면 9자다(최소 10자에 못 미친다)
    nfd_14 = unicodedata.normalize("NFD", HANGUL_PASSWORD[:9])
    assert len(nfd_14) > 10

    code, output = _run(
        test_engine,
        ["create-admin", "--login-id", "root", "--display-name", "관리자"],
        nfd_14,
        nfd_14,
    )

    assert code == 1
    assert "10자 이상" in output


def test_ensure_test_user_creates_reactivates_and_logs_no_password(
    test_engine: Engine,
    make_client: Callable[[], TestClient],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ADM-01: 자동 테스트 계정은 환경변수의 비밀번호로 만들고, 다시 부르면 다시 켠다."""
    argv = ["ensure-test-user", "--login-id", "e2e_prod", "--display-name", "테스트 생산"]
    monkeypatch.setenv("E2E_PASSWORD", NEW_PASSWORD)
    code, output = _run(test_engine, [*argv, "--role", "production"])
    assert code == 0 and NEW_PASSWORD not in output
    first = make_client()
    login_ok(first, "e2e_prod", NEW_PASSWORD)
    me = first.get("/auth/me").json()
    assert me["role"] == "production" and me["must_change_password"] is False

    assert _run(test_engine, ["deactivate-user", "--login-id", "e2e_prod"])[0] == 0
    assert login(make_client(), "e2e_prod", NEW_PASSWORD).status_code == 401
    second_password = "Another-E2E-Passphrase-02"
    monkeypatch.setenv("E2E_PASSWORD", second_password)
    assert _run(test_engine, [*argv, "--role", "viewer"])[0] == 0
    again = make_client()
    assert login(again, "e2e_prod", NEW_PASSWORD).status_code == 401
    login_ok(again, "e2e_prod", second_password)
    assert again.get("/auth/me").json()["role"] == "viewer"
    assert _user_count(test_engine) == 1
    assert len(audit_rows(test_engine, "cli.test_user_ensured")) == 2
    logs = audit_text(test_engine)
    assert NEW_PASSWORD not in logs and second_password not in logs


def test_ensure_test_user_refuses_outside_rules(
    test_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ADM-01: 실제 데이터 환경, e2e_ 가 아닌 아이디, 없는 역할, 빈·짧은 비밀번호는 거부한다."""
    monkeypatch.setenv("E2E_PASSWORD", NEW_PASSWORD)
    base = ["ensure-test-user", "--display-name", "테스트"]
    cases = [
        ([*base, "--login-id", "admin", "--role", "admin"], "e2e_"),
        ([*base, "--login-id", "e2e_x1", "--role", "owner"], "없는 역할"),
    ]
    for argv, expected in cases:
        code, output = _run(test_engine, argv)
        assert code == 1 and expected in output, output
    ok = [*base, "--login-id", "e2e_x1", "--role", "viewer"]
    monkeypatch.setenv("E2E_PASSWORD", "short")
    code, output = _run(test_engine, ok)
    assert code == 1 and "10자 이상" in output
    monkeypatch.delenv("E2E_PASSWORD")
    code, output = _run(test_engine, ok)
    assert code == 1 and "E2E_PASSWORD" in output
    monkeypatch.setenv("E2E_PASSWORD", NEW_PASSWORD)
    out, err = io.StringIO(), io.StringIO()
    real = get_settings().model_copy(update={"data_kind": "real"})
    code = main(ok, engine=test_engine, settings=real, out=out, err=err)
    assert code == 1 and "가상 데이터 환경" in err.getvalue()
    assert _user_count(test_engine) == 0
