"""브로커(mosquitto) 설정·계정·주제 권한 파일 생성(KD-IOT-01).

  python -m app.iot.broker_config --dir /iot --prefix <주제 접두어>

만드는 것(dir 아래):
  secrets/edge.password, secrets/ingest.password   무작위 비밀번호(없을 때만 만든다, 0600)
  broker/passwd   계정과 비밀번호 해시(평문 아님)
  broker/acl      주제 권한: <접두어>-edge는 <접두어>/equipment/# 쓰기만, <접두어>-ingest는 읽기만
  broker/mosquitto.conf

회사 분리: 계정 이름과 권한이 모두 접두어(회사별 값)에 묶인다.
목록에 없는 주제는 구독·발행할 수 없다
(mosquitto는 acl_file이 있으면 적히지 않은 주제를 모두 거부한다). 익명 접속은 막는다.
비밀번호는 저장소·환경변수·로그에 두지 않고 이 폴더(회사별 볼륨)에만 둔다.
"""

import argparse
import base64
import hashlib
import os
import secrets
from pathlib import Path

from app.iot.contract import check_level

PBKDF2_ITERATIONS = 101  # mosquitto 2.0의 mosquitto_passwd 기본값($7$ 형식)
ROLES = ("edge", "ingest")


def password_hash(password: str, *, salt: bytes | None = None) -> str:
    """mosquitto password_file 형식($7$ = PBKDF2-SHA512)."""
    salt = salt or secrets.token_bytes(12)
    digest = hashlib.pbkdf2_hmac("sha512", password.encode("utf-8"), salt, PBKDF2_ITERATIONS)
    return (
        f"$7${PBKDF2_ITERATIONS}${base64.b64encode(salt).decode()}"
        f"${base64.b64encode(digest).decode()}"
    )


def username(prefix: str, role: str) -> str:
    return f"{prefix}-{role}"


def acl_text(prefixes: list[str]) -> str:
    lines: list[str] = []
    for prefix in prefixes:
        lines += [
            f"user {username(prefix, 'edge')}",
            f"topic write {prefix}/equipment/#",
            "",
            f"user {username(prefix, 'ingest')}",
            f"topic read {prefix}/equipment/#",
            "",
        ]
    return "\n".join(lines)


def conf_text(*, port: int, broker_dir: str, data_dir: str | None, max_queued_messages: int) -> str:
    lines = [
        "# app/iot/broker_config.py가 만든 파일(직접 고치지 않는다)",
        "per_listener_settings false",
        f"listener {port} 0.0.0.0",
        "allow_anonymous false",
        f"password_file {broker_dir}/passwd",
        f"acl_file {broker_dir}/acl",
        # 수집 서비스가 멈춘 동안 QoS 1 메시지를 보관하는 상한(넘으면 새로 온 것을 버린다)
        f"max_queued_messages {max_queued_messages}",
        "log_dest stdout",
        "log_type error",
        "log_type warning",
        "log_type notice",
    ]
    if data_dir:
        lines += ["persistence true", f"persistence_location {data_dir}/", "autosave_interval 10"]
    else:
        lines += ["persistence false"]
    return "\n".join(lines) + "\n"


def _write(path: Path, text: str, mode: int) -> None:
    path.write_text(text, encoding="utf-8")
    os.chmod(path, mode)


def generate(
    directory: Path,
    prefixes: list[str],
    *,
    port: int = 1883,
    broker_dir: str | None = None,
    data_dir: str | None = "/mosquitto/data",
    max_queued_messages: int = 200_000,
) -> dict[str, Path]:
    """설정 파일을 만든다. 비밀번호 파일은 이미 있으면 그대로 둔다.

    계정 이름 → 비밀번호 파일 경로를 돌려준다.
    """
    for prefix in prefixes:
        check_level(prefix, "주제 접두어")
    secrets_dir = directory / "secrets"
    out_dir = directory / "broker"
    secrets_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(secrets_dir, 0o700)
    out_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(out_dir, 0o755)
    files: dict[str, Path] = {}
    passwd_lines = []
    for prefix in prefixes:
        for role in ROLES:
            # 접두어가 하나면 파일 이름에 접두어를 넣지 않는다(회사별 볼륨 안에 그 회사 것만 있다).
            name = f"{role}.password" if len(prefixes) == 1 else f"{prefix}-{role}.password"
            path = secrets_dir / name
            if not path.exists():
                _write(path, secrets.token_urlsafe(32) + "\n", 0o600)
            files[username(prefix, role)] = path
            password = path.read_text(encoding="utf-8").strip()
            passwd_lines.append(f"{username(prefix, role)}:{password_hash(password)}")
    # 브로커는 다른 사용자(mosquitto)로 돌 수 있어 읽기 권한을 준다. 해시와 권한 목록뿐이다.
    _write(out_dir / "passwd", "\n".join(passwd_lines) + "\n", 0o644)
    _write(out_dir / "acl", acl_text(prefixes), 0o644)
    _write(
        out_dir / "mosquitto.conf",
        conf_text(
            port=port,
            broker_dir=broker_dir or str(out_dir),
            data_dir=data_dir,
            max_queued_messages=max_queued_messages,
        ),
        0o644,
    )
    return files


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m app.iot.broker_config")
    parser.add_argument("--dir", required=True)
    parser.add_argument("--prefix", required=True)
    args = parser.parse_args()
    generate(Path(args.dir), [args.prefix])
    print("브로커 설정을 만들었습니다(계정 2개, 주제 권한).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
