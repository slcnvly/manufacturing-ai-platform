"""동시성 테스트 (ADM-01 관리자 보호, HUB-01 수주 확정).

두 admin이 서로 다른 연결에서 동시에 상대를 강등하면 정확히 하나만 성공해야 한다.
테스트가 advisory lock을 먼저 잡아 두 요청을 lock 앞에서 대기시킨 뒤 풀어서 경합을 재현한다.
"""

import threading
import time
from collections.abc import Callable

from fastapi.testclient import TestClient
from sqlalchemy import Engine, func, select, text

from app.admin_users import ADMIN_GUARD_LOCK_KEY
from tests.helpers import CSRF, create_user, login_ok

WAIT_TIMEOUT_SECONDS = 10


def _wait_for_lock_waiters(engine: Engine, count: int) -> None:
    deadline = time.monotonic() + WAIT_TIMEOUT_SECONDS
    with engine.connect() as connection:
        while time.monotonic() < deadline:
            waiting = connection.execute(
                text("SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND NOT granted")
            ).scalar_one()
            connection.rollback()
            if waiting >= count:
                return
            time.sleep(0.05)
    raise AssertionError("두 요청이 advisory lock 대기 상태에 들어가지 않았습니다.")


def test_concurrent_mutual_demotion_only_one_succeeds(
    make_client: Callable[[], TestClient], test_engine: Engine
) -> None:
    a_id = create_user(test_engine, "admin_a", role="admin")
    b_id = create_user(test_engine, "admin_b", role="admin")
    client_a, client_b = make_client(), make_client()
    login_ok(client_a, "admin_a")
    login_ok(client_b, "admin_b")

    results: dict[str, int] = {}

    def demote(name: str, client: TestClient, target_id: int) -> None:
        response = client.patch(f"/admin/users/{target_id}", json={"role": "viewer"}, headers=CSRF)
        results[name] = response.status_code

    with test_engine.connect() as holder:
        holder.execute(select(func.pg_advisory_lock(ADMIN_GUARD_LOCK_KEY)))
        threads = [
            threading.Thread(target=demote, args=("a", client_a, b_id)),
            threading.Thread(target=demote, args=("b", client_b, a_id)),
        ]
        for t in threads:
            t.start()
        try:
            _wait_for_lock_waiters(test_engine, 2)
        finally:
            holder.execute(select(func.pg_advisory_unlock(ADMIN_GUARD_LOCK_KEY)))
            holder.commit()
        for t in threads:
            t.join(WAIT_TIMEOUT_SECONDS)

    assert sorted(results.values()) == [200, 403]
    with test_engine.connect() as connection:
        admins = connection.execute(
            text("SELECT count(*) FROM users WHERE role = 'admin' AND is_active")
        ).scalar_one()
    assert admins == 1


def test_hub01_concurrent_confirm_of_overlapping_batches_only_one_succeeds(
    make_client: Callable[[], TestClient], test_engine: Engine
) -> None:
    """HUB-01 규칙 8: 업무 키가 겹치는 두 배치를 동시에 확정하면 하나만 저장된다."""
    from app.order_import import ORDER_CONFIRM_LOCK_KEY
    from simulator.orders import case_normal, case_other_batch_key
    from tests.order_helpers import admin_client, confirm, seed_master, upload_ok

    seed_master(test_engine)
    client_a = admin_client(make_client, test_engine)
    client_b = make_client()
    login_ok(client_b, "admin1")
    first = upload_ok(client_a, case_normal())["id"]
    second = upload_ok(client_a, case_other_batch_key())["id"]

    results: dict[int, int] = {}

    def run(client: TestClient, batch_id: int) -> None:
        results[batch_id] = confirm(client, batch_id).status_code

    with test_engine.connect() as holder:
        holder.execute(select(func.pg_advisory_lock(ORDER_CONFIRM_LOCK_KEY)))
        threads = [
            threading.Thread(target=run, args=(client_a, first)),
            threading.Thread(target=run, args=(client_b, second)),
        ]
        for t in threads:
            t.start()
        try:
            _wait_for_lock_waiters(test_engine, 2)
        finally:
            holder.execute(select(func.pg_advisory_unlock(ORDER_CONFIRM_LOCK_KEY)))
            holder.commit()
        for t in threads:
            t.join(WAIT_TIMEOUT_SECONDS)

    assert sorted(results.values()) == [200, 409]
    with test_engine.connect() as connection:
        batches = connection.execute(
            text("SELECT count(DISTINCT batch_id) FROM sales_orders")
        ).scalar_one()
    assert batches == 1
