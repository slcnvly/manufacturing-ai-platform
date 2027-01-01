"""Autodesk 도면 읽기 비교 테스트 (QTE-01, QTE-02): 흉내 응답으로만 돈다(바깥 접속 없음).

키·비밀값은 지어낸 값이다. 흉내 서버는 요청을 그대로 적어 두고, 결과 DXF는 ezdxf로 만든다.
"""

import dataclasses
import hashlib
import io
import json
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from ezdxf.filemanagement import new as new_dxf
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from app import cad_autodesk, cad_worker, cli
from app.company import profile_for
from app.config import Settings, get_settings
from app.main import app
from app.models import CadAutodeskRun, CadFeature, CadFile, CadFileContent, CadJob
from tests.helpers import CSRF, audit_rows, create_user, login_ok

SECRET = "Aps-Test-Only-Secret-77"
FILE_NAME = "VD-9001_plate.dwg"
# 가상 환경에서는 생성기 표시가 있는 도면만 나간다
CONTENT = b"AC1032 test drawing EZDXF_META"
REAL_LIKE = b"AC1032 drawing saved by a CAD program"


def aps_settings(**changes: Any) -> Settings:
    base: dict[str, Any] = {
        "company": "testco",
        "aps_enabled": True,
        "aps_client_id": "Test-Client",
        "aps_client_secret": type(get_settings().aps_client_secret)(SECRET),
        # 추출 자식 프로세스가 테스트 컨테이너에서 뜰 만큼
        "cad_extract_max_memory_mb": 2048,
    }
    return get_settings().model_copy(update={**base, **changes})


def result_dxf() -> bytes:
    doc = new_dxf("R2018")
    msp = doc.modelspace()
    for row, line in enumerate(("W = 1200", "L = 2400", "MAT: SUS304", "COVER PLATE")):
        msp.add_text(line, dxfattribs={"insert": (0, row * 10)})
    out = io.StringIO()
    doc.write(out)
    return out.getvalue().encode("utf-8")


class FakeAps:
    """APS 흉내: 저장소(objects)와 작업 상태를 들고, 받은 요청을 적는다."""

    def __init__(self, job_status: str = "success", seconds: int = 12) -> None:
        self.calls: list[tuple[str, str]] = []
        self.objects: dict[str, bytes] = {}
        self.uploaded: list[bytes] = []
        self.bodies: list[dict[str, Any]] = []
        self.job_status = job_status
        self.seconds = seconds
        self.polls = 0
        self.fail: dict[str, int] = {}

    def request(
        self, method: str, url: str, headers: dict[str, str], body: bytes | None
    ) -> tuple[int, bytes]:
        self.calls.append((method, url))
        for part, status in self.fail.items():
            if part in f"{method} {url}":
                return status, b'{"developerMessage": "secret detail"}'
        if url.startswith("https://s3.example/"):
            assert "Authorization" not in headers  # 저장소 주소에는 토큰을 보내지 않는다
            assert method == "PUT" and body is not None
            self.objects[url.rsplit("/", 1)[1]] = body
            self.uploaded.append(body)
            return 200, b""
        if url.endswith("/authentication/v2/token"):
            assert headers["Authorization"].startswith("Basic ")
            return self._ok({"access_token": "t0ken", "expires_in": 3599})
        assert headers["Authorization"] == "Bearer t0ken"
        if body is not None:
            self.bodies.append(json.loads(body))
        path = url.split("?", 1)[0]
        if "/signeds3upload" in path:
            key = path.split("/")[-2]
            if method == "GET":
                return self._ok({"urls": [f"https://s3.example/{key}"], "uploadKey": f"u-{key}"})
            return self._ok({"objectKey": key})
        if "/signeds3download" in path:
            key = path.split("/")[-2]
            if key not in self.objects:
                return 404, b"{}"
            return self._ok({"status": "complete", "url": f"https://s3.example/{key}"})
        if method == "DELETE" and "/objects/" in path:
            return (200, b"") if self.objects.pop(path.split("/")[-1], None) else (404, b"{}")
        if method == "POST" and path.endswith("/workitems"):
            return self._ok({"id": "job-1", "status": "pending"})
        if method == "GET" and "/workitems/" in path:
            return self._workitem()
        return self._ok({})

    def _workitem(self) -> tuple[int, bytes]:
        self.polls += 1
        if self.polls == 1:
            return self._ok({"id": "job-1", "status": "inprogress"})
        if self.job_status == "success":
            result_url = self.bodies[-1]["arguments"]["Result"]["url"]
            self.objects[result_url.rsplit("/", 1)[1]] = result_dxf()
        stats = {
            "timeQueued": "2026-12-25T00:00:00.1234567Z",
            "timeDownloadStarted": "2026-12-25T00:00:10.0000000Z",
            "timeUploadEnded": f"2026-12-25T00:00:{10 + self.seconds}.5000000Z",
        }
        return self._ok({"id": "job-1", "status": self.job_status, "stats": stats})

    @staticmethod
    def _ok(body: dict[str, Any]) -> tuple[int, bytes]:
        return 200, json.dumps(body).encode()

    def download(self, url: str, target: Path, max_bytes: int) -> int:
        content = self.objects[url.rsplit("/", 1)[1]]
        if len(content) > max_bytes:
            raise cad_autodesk.ApsError("result_too_large")
        target.write_bytes(content)
        return len(content)


def client_of(fake: FakeAps) -> cad_autodesk.ApsClient:
    return cad_autodesk.ApsClient("Test-Client", SECRET, fake)


def add_file(engine: Engine, name: str = FILE_NAME, content: bytes = CONTENT, **rule: Any) -> int:
    """올려서 지금 방식으로 읽기까지 끝난 도면. rule = {항목: 숫자 또는 글자}."""
    with Session(engine) as db:
        user = create_user(engine, f"u{hashlib.sha256(content).hexdigest()[:8]}", role="estimator")
        cad_file = CadFile(
            file_name=name,
            file_size=len(content),
            file_sha256=hashlib.sha256(content).hexdigest(),
            file_format=name.rsplit(".", 1)[1],
            data_source="synthetic",
            uploaded_by=user,
        )
        db.add(cad_file)
        db.flush()
        db.add(CadFileContent(file_id=cad_file.id, content=content))
        db.add(CadJob(file_id=cad_file.id, status="succeeded"))
        for feature, value in rule.items():
            number = value if isinstance(value, Decimal) else None
            db.add(
                CadFeature(
                    file_id=cad_file.id,
                    name=feature,
                    rule_value_text=str(value),
                    rule_value_number=number,
                    value_text="사람이 고친 값",
                    source="manual",
                    confidence="none",
                    evidence=[],
                    candidates=[],
                    status="confirmed",
                )
            )
        db.commit()
        return cad_file.id


def queue(engine: Engine, file_id: int) -> int:
    with Session(engine) as db:
        run = cad_autodesk.enqueue(db, file_id, None)
        assert run is not None
        db.commit()
        return run.id


def run_row(engine: Engine, run_id: int) -> CadAutodeskRun:
    with Session(engine) as db:
        run = db.get(CadAutodeskRun, run_id)
        assert run is not None
        db.expunge(run)
        return run


def run_next(engine: Engine, fake: FakeAps, **changes: Any) -> bool:
    return cad_autodesk.run_next(
        engine, aps_settings(**changes), client_of(fake), sleep=lambda _: None
    )


# ---------------------------------------------------------------- 한 건 돌리기


def test_reads_drawing_and_deletes_uploads(test_engine: Engine) -> None:
    """QTE-01: 도면을 올려 읽고, 값을 따로 남기고, 올린 도면과 결과를 지운다."""
    file_id = add_file(test_engine, panel_width_mm=Decimal(1200))
    run_id = queue(test_engine, file_id)
    fake = FakeAps()
    assert run_next(test_engine, fake) is True
    run = run_row(test_engine, run_id)
    assert (run.status, run.reason) == ("ok", None)
    assert run.features is not None
    assert run.features["panel_width_mm"]["value_number"] == "1200"
    assert run.features["material"]["value_text"] == "SUS304"
    # 처리 시간은 내려받기 시작 ~ 올리기 끝이다
    assert run.processing_seconds == Decimal("12.5")
    # 저장소가 비었다
    assert run.uploads_deleted is True and fake.objects == {}
    assert fake.uploaded == [CONTENT]
    # 파일 이름·회사 이름·비밀값은 어디에도 보내지 않는다
    sent = json.dumps([fake.calls, fake.bodies])
    assert "VD-9001" not in sent and "testco" not in sent and SECRET not in sent
    # 지금 방식의 값과 사람이 확정한 값은 그대로다
    with Session(test_engine) as db:
        feature = db.scalars(select(CadFeature)).one()
        assert (feature.value_text, feature.status) == ("사람이 고친 값", "confirmed")
    # 더 할 일이 없다
    assert run_next(test_engine, fake) is False


@pytest.mark.parametrize(
    ("fail", "job_status", "reason"),
    [
        ({"authentication": 401}, "success", "auth"),
        ({"PUT https://s3": 403}, "success", "upload_403"),
        ({"/workitems": 500}, "success", "workitem_500"),
        ({"/workitems": 429}, "success", "rate_limited"),
        ({}, "failedInstructions", "job_failedInstructions"),
        ({}, "failedLimitProcessingTime", "job_failedLimitProcessingTime"),
    ],
)
def test_failure_keeps_reason_code_and_still_deletes(
    test_engine: Engine,
    caplog: pytest.LogCaptureFixture,
    fail: dict[str, int],
    job_status: str,
    reason: str,
) -> None:
    """QTE-01 실패 경로: 사유 코드만 남기고, 올린 도면은 실패해도 지운다."""
    run_id = queue(test_engine, add_file(test_engine))
    fake = FakeAps(job_status)
    fake.fail = fail
    assert run_next(test_engine, fake) is True
    run = run_row(test_engine, run_id)
    assert (run.status, run.reason, run.features) == ("error", reason, None)
    assert fake.objects == {}
    assert SECRET not in caplog.text and "secret detail" not in caplog.text
    if reason in ("auth", "upload_403"):
        assert run.processing_seconds == 0  # 작업을 걸지 못했으면 한도를 쓰지 않았다


def test_delete_failure_is_recorded(test_engine: Engine) -> None:
    """QTE-01 실패 경로: 지우지 못하면 지웠다고 적지 않는다(값은 남는다)."""
    run_id = queue(test_engine, add_file(test_engine))
    fake = FakeAps()
    fake.fail = {"DELETE ": 500}
    run_next(test_engine, fake)
    run = run_row(test_engine, run_id)
    assert run.status == "ok" and run.uploads_deleted is False


def test_never_finishing_job_is_cancelled(test_engine: Engine) -> None:
    """QTE-01 실패 경로: 끝나지 않는 작업은 취소하고, 상한만큼 쓴 것으로 센다."""
    run_id = queue(test_engine, add_file(test_engine))
    fake = FakeAps("inprogress")
    run_next(test_engine, fake)
    run = run_row(test_engine, run_id)
    assert (run.status, run.reason) == ("error", "timeout")
    assert run.processing_seconds == 300
    assert any(m == "DELETE" and u.endswith("/workitems/job-1") for m, u in fake.calls)


# ---------------------------------------------------------------- 한도와 연결 상태


def test_stops_before_eighty_percent_of_free_hours(test_engine: Engine) -> None:
    """QTE-01: 이번 달 처리 시간이 무료 5시간의 80%에 닿기 전에 부르지 않고 멈춘다."""
    file_id = add_file(test_engine)
    settings = aps_settings()
    assert cad_autodesk.stop_seconds(settings) == 4 * 3600
    now = datetime.now(UTC)
    with Session(test_engine) as db:
        # 지난달 사용량은 세지 않는다
        db.add_all(
            [
                CadAutodeskRun(
                    file_id=file_id,
                    status="ok",
                    processing_seconds=Decimal(99999),
                    started_at=datetime(2020, 1, 1, tzinfo=UTC),
                ),
                CadAutodeskRun(
                    file_id=file_id,
                    status="ok",
                    processing_seconds=Decimal(4 * 3600 - 300),
                    started_at=now,
                ),
            ]
        )
        db.commit()
        assert cad_autodesk.quota_left(db, settings, now) is True
    first = queue(test_engine, file_id)
    assert run_next(test_engine, FakeAps()) is True
    assert run_row(test_engine, first).status == "ok"
    second = queue(test_engine, file_id)
    fake = FakeAps()
    assert run_next(test_engine, fake) is True
    run = run_row(test_engine, second)
    assert (run.status, run.reason) == ("skipped", "quota") and fake.calls == []


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        # 이 기능을 켜지 않은 회사는 키가 있어도 부르지 않는다
        ({"company": "testplant"}, "not_offered"),
        ({"aps_enabled": False}, "disabled"),
        ({"aps_client_id": " "}, "no_key"),
        ({"data_kind": "real"}, "environment"),
    ],
)
def test_not_connected_calls_nothing(
    test_engine: Engine, changes: dict[str, Any], reason: str
) -> None:
    """QTE-01 실패 경로: 꺼짐·키 없음·허락하지 않은 환경에서는 부르지 않고 대기열도 그대로다."""
    run_id = queue(test_engine, add_file(test_engine))
    fake = FakeAps()
    assert cad_autodesk.availability(aps_settings(**changes)) == reason
    assert run_next(test_engine, fake, **changes) is False
    # 도면 처리 worker도 같다
    assert cad_worker.run_once(test_engine, aps_settings(**changes), "w") is False
    assert fake.calls == [] and run_row(test_engine, run_id).status == "queued"


def test_dxf_uses_its_own_activity(test_engine: Engine) -> None:
    """QTE-01: DXF 도면도 읽는다. 입력 확장자가 dxf인 작업을 부른다."""
    run_id = queue(test_engine, add_file(test_engine, "VD-9002.dxf", result_dxf()))
    fake = FakeAps()
    assert run_next(test_engine, fake) is True
    run = run_row(test_engine, run_id)
    assert (run.status, run.reason, run.uploads_deleted) == ("ok", None, True)
    [job] = [b for b in fake.bodies if "activityId" in b]
    assert job["activityId"] == "Test-Client.MesDxfToDxf+prod"


def test_synthetic_environment_sends_only_generated_drawings(test_engine: Engine) -> None:
    """QTE-01 실패 경로: 가상 환경에 CAD 프로그램이 저장한 도면이 올라와도 밖으로 보내지 않는다."""
    run_id = queue(test_engine, add_file(test_engine, content=REAL_LIKE))
    fake = FakeAps()
    assert run_next(test_engine, fake) is True
    run = run_row(test_engine, run_id)
    assert (run.status, run.reason) == ("error", "not_demo_drawing")
    assert fake.calls == [] and run.processing_seconds == 0
    # 허락된 실제 자료 환경에서는 표시가 없는 도면도 보낸다
    real = aps_settings(data_kind="real", aps_allowed_data_environments="synthetic,real")
    assert cad_autodesk.availability(real) is None
    assert cad_autodesk.blocked_drawing(real, REAL_LIKE) is None


def test_real_drawings_need_approval_in_company_profile(
    test_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """QTE-01 실패 경로: 승인받지 않은 회사의 실제 자료 환경은 설정을 모두 켜도 부르지 않는다."""
    monkeypatch.setattr(
        cad_autodesk,
        "profile_for",
        lambda settings: dataclasses.replace(profile_for(settings), autodesk_real_drawings=False),
    )
    changes = {"data_kind": "real", "aps_allowed_data_environments": "synthetic,real"}
    run_id = queue(test_engine, add_file(test_engine))
    fake = FakeAps()
    assert cad_autodesk.availability(aps_settings(**changes)) == "real_not_approved"
    assert cad_autodesk.default_client(aps_settings(**changes)) is None
    assert run_next(test_engine, fake, **changes) is False
    assert fake.calls == [] and run_row(test_engine, run_id).status == "queued"


def test_object_names_differ_between_servers() -> None:
    """QTE-01: 같은 키를 쓰는 서버끼리 실행 번호가 같아도 저장소의 이름이 겹치지 않는다."""
    made = datetime(2027, 1, 1, tzinfo=UTC)
    first = CadAutodeskRun(id=1, file_id=1, status="queued", created_at=made)
    later = CadAutodeskRun(id=1, file_id=1, status="queued", created_at=made.replace(microsecond=1))
    names = {
        *cad_autodesk.object_keys(aps_settings(), first),
        *cad_autodesk.object_keys(aps_settings(), later),
        *cad_autodesk.object_keys(aps_settings(company="testplant"), first),
    }
    assert len(names) == 6


def test_stale_run_is_closed_and_objects_removed(test_engine: Engine) -> None:
    """QTE-01 실패 경로: worker가 죽어 남은 실행은 실패로 닫고, 남은 도면을 지운다."""
    file_id = add_file(test_engine)
    with Session(test_engine) as db:
        run = CadAutodeskRun(
            file_id=file_id,
            status="running",
            processing_seconds=Decimal(300),
            started_at=datetime(2026, 1, 1, tzinfo=UTC),
        )
        db.add(run)
        db.commit()
        run_id = run.id
    fake = FakeAps()
    source_key, _ = cad_autodesk.object_keys(aps_settings(), run_row(test_engine, run_id))
    fake.objects[source_key] = CONTENT
    assert run_next(test_engine, fake) is False
    closed = run_row(test_engine, run_id)
    assert (closed.status, closed.reason, closed.uploads_deleted) == ("error", "stale", True)
    assert fake.objects == {}


# ---------------------------------------------------------------- 명령


def test_cli_setup_and_enqueue(test_engine: Engine, tmp_path: Path) -> None:
    """QTE-01: 준비 명령(저장소·작업 정의·월 상한)과 목록 명령(없는 도면이 있으면 멈춘다)."""
    fake = FakeAps()
    assert cli.autodesk_setup(aps_settings(), client_of(fake)) == 4
    [bucket, activity, alias, dxf_activity, _, limit] = fake.bodies
    assert bucket["policyKey"] == "transient"
    assert "accoreconsole.exe" in activity["commandLine"][0] and alias["version"] == 1
    # 형식마다 작업이 따로 있고 입력 파일의 확장자가 다르다
    assert activity["parameters"]["HostDwg"]["localName"] == "input.dwg"
    assert dxf_activity["parameters"]["HostDwg"]["localName"] == "input.dxf"
    assert activity["id"] != dxf_activity["id"]
    assert limit == {"frontendLimits": {"limitMonthlyProcessingTimeInHours": 4}}
    with pytest.raises(cli.CliError, match="no_key"):
        cli.autodesk_setup(aps_settings(aps_client_id=""))

    add_file(test_engine)
    listing = tmp_path / "list.txt"
    digest = hashlib.sha256(CONTENT).hexdigest()
    listing.write_text(f"{digest}\n{'0' * 64}\n", "utf-8")
    out, err = io.StringIO(), io.StringIO()
    argv = ["autodesk", "enqueue", "--file", str(listing)]
    assert cli.main(argv, engine=test_engine, settings=aps_settings(), out=out, err=err) == 1
    assert "1개가 올린 도면(DWG·DXF)에 없습니다" in err.getvalue()
    listing.write_text(f"{digest}\n", "utf-8")
    assert cli.main(argv, engine=test_engine, settings=aps_settings(), out=out, err=err) == 0
    assert cli.main(argv, engine=test_engine, settings=aps_settings(), out=out, err=err) == 0
    assert "1개를 넣었습니다(건너뜀 0개)" in out.getvalue()
    assert "0개를 넣었습니다(건너뜀 1개)" in out.getvalue()


# ---------------------------------------------------------------- 조회 API


@pytest.fixture
def estimator(client: TestClient, test_engine: Engine) -> TestClient:
    create_user(test_engine, "est1", role="estimator")
    login_ok(client, "est1")
    return client


@pytest.fixture
def connected() -> Any:
    app.dependency_overrides[get_settings] = lambda: aps_settings()
    yield
    app.dependency_overrides.pop(get_settings, None)


def test_api_shows_not_connected_without_key(estimator: TestClient, test_engine: Engine) -> None:
    """QTE-02 실패 경로: 키가 없으면 "연결되지 않음"이고, 읽기 요청은 503이다."""
    file_id = add_file(test_engine)
    body = estimator.get("/qte/autodesk/status").json()
    assert (body["connected"], body["reason"]) == (False, "disabled")
    page = estimator.get(f"/qte/cad-files/{file_id}/autodesk").json()
    assert page["run"] is None and all(r["match"] is None for r in page["rows"])
    response = estimator.post(f"/qte/cad-files/{file_id}/autodesk", headers=CSRF)
    assert response.status_code == 503 and "연결되지 않았습니다" in response.json()["detail"]
    assert estimator.get("/qte/cad-files/999999/autodesk").status_code == 404


def test_api_request_compare_and_summary(
    connected: None, estimator: TestClient, test_engine: Engine, make_client: Any
) -> None:
    """QTE-02: 요청 → 읽기 → 항목별 두 값과 일치 여부, 전체 요약."""
    file_id = add_file(test_engine, panel_width_mm=Decimal(1200), panel_length_mm=Decimal(999))
    url = f"/qte/cad-files/{file_id}/autodesk"
    first = estimator.post(url, headers=CSRF)
    assert first.status_code == 202 and first.json()["run"]["status"] == "queued"
    assert estimator.post(url, headers=CSRF).status_code == 409
    assert len(audit_rows(test_engine, "cad_file.autodesk_requested")) == 1
    assert run_next(test_engine, FakeAps()) is True

    page = estimator.get(url).json()
    assert page["run"]["status"] == "ok" and page["run"]["uploads_deleted"] is True
    rows = {r["name"]: r for r in page["rows"]}
    assert rows["panel_width_mm"]["match"] == "agree"
    length = rows["panel_length_mm"]
    assert (length["current_value"], length["autodesk_value"]) == ("999", "2400")
    assert length["match"] == "differ"
    assert rows["material"]["match"] == "autodesk_only" and rows["model_code"]["match"] == "none"

    summary = estimator.get("/qte/autodesk/summary").json()
    assert (summary["files"], summary["succeeded"]) == (1, 1)
    found = {r["name"]: r for r in summary["rows"]}
    assert found["panel_width_mm"]["agree"] == 1 and found["panel_length_mm"]["agree"] == 0
    assert found["material"]["current_found"] == 0 and found["material"]["autodesk_found"] == 1
    status = estimator.get("/qte/autodesk/status").json()
    assert status["connected"] is True and Decimal(status["used_seconds"]) == Decimal("12.5")
    assert Decimal(status["stop_seconds"]) == 14400

    # DWG·DXF가 아닌 도면과 시연용이 아닌 도면은 읽지 않는다. 조회만 하는 역할은 요청할 수 없다
    pdf = add_file(test_engine, "VD-1.pdf", b"%PDF-1 EZDXF_META")
    assert estimator.post(f"/qte/cad-files/{pdf}/autodesk", headers=CSRF).status_code == 400
    other = add_file(test_engine, "VD-2.dwg", REAL_LIKE)
    refused = estimator.post(f"/qte/cad-files/{other}/autodesk", headers=CSRF)
    assert refused.status_code == 400 and "시연용 도면만" in refused.json()["detail"]
    viewer = make_client()
    create_user(test_engine, "view1", role="viewer")
    login_ok(viewer, "view1")
    assert viewer.post(url, headers=CSRF).status_code == 403
