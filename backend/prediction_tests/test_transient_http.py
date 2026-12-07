"""PostgreSQL fault cases at the authenticated Prediction HTTP boundary."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from datetime import UTC, datetime
import logging
from threading import Event
import time
from types import SimpleNamespace

from backend.prediction_api import router
from backend.prediction_tests.test_http_integration import service, user
from neuroknot_ml.production_repository import RowPredictionRepository


def _retryable(response, caplog, stage):
    assert response.status_code == 503
    assert response.headers["Retry-After"] == "1"
    assert response.json() == {
        "detail": {"code": "retry_request", "message": "같은 요청으로 잠시 후 다시 시도해 주세요."},
    }
    timings = dict(part.strip().split(";dur=") for part in response.headers["Server-Timing"].split(","))
    assert timings.keys() == {"server", "auth", "store"}
    assert float(timings["auth"]) > 0
    assert float(timings["server"]) >= float(timings["auth"]) + float(timings["store"]) - 0.01
    logs = [message for message in caplog.messages if response.headers["X-Request-ID"] in message]
    assert len(logs) == 1 and f"retry_stage={stage}" in logs[0]
    assert not any(term in logs[0] for term in ("SELECT", "OperationalError", "PoolTimeout", "Bearer"))
    return {label: float(value) for label, value in timings.items()}


def _occupy_pool(client, loans):
    pool = client.app.state.prediction_pool
    for _ in range(pool.max_size):
        loans.enter_context(pool.connection())


def test_real_pool_saturation_differs_from_expired_plan(service, caplog, monkeypatch):
    client, *_ = service
    headers = user(client)
    public = client.get("/prediction/next", headers=headers).json()["quiz"]
    payload = {"plan_token": public["plan_token"]}
    elapsed_clock = datetime.now(UTC).timestamp() + 20
    monkeypatch.setattr(router, "time", SimpleNamespace(time=lambda: elapsed_clock, perf_counter=time.perf_counter))
    with caplog.at_level(logging.INFO, logger="uvicorn.error"), ExitStack() as loans:
        _occupy_pool(client, loans)
        blocked = client.post("/prediction/exposures", headers=headers, json=payload)
        assert _retryable(blocked, caplog, "auth")["store"] == 0
    expired = client.post("/prediction/exposures", headers=headers, json=payload)
    assert expired.status_code == 409 and expired.json()["detail"]["code"] == "plan_expired"


def test_real_pool_saturation_during_first_registration_recovers(service, caplog, monkeypatch):
    client, _, _, _, _, connect = service
    headers = user(client)
    arrived, leases_held = Event(), Event()
    register = RowPredictionRepository.register_user

    def gated_registration(repository, *args, **kwargs):
        arrived.set()
        if not leases_held.wait(8):
            raise AssertionError("checkout gate did not run")
        return register(repository, *args, **kwargs)

    with monkeypatch.context() as gate, caplog.at_level(logging.INFO, logger="uvicorn.error"):
        gate.setattr(RowPredictionRepository, "register_user", gated_registration)
        with ThreadPoolExecutor(max_workers=1) as executor:
            pending = executor.submit(client.get, "/prediction/next", headers=headers)
            assert arrived.wait(8)
            with ExitStack() as loans:
                _occupy_pool(client, loans)
                leases_held.set()
                failure = pending.result(timeout=8)
                assert _retryable(failure, caplog, "registration")["store"] > 0
    with connect() as conn:
        assert conn.execute("SELECT count(*) FROM pred_user").fetchone()[0] == 0
    assert client.get("/prediction/next", headers=headers).status_code == 200
    with connect() as conn:
        assert conn.execute("SELECT level FROM pred_user").fetchone()[0] == "high_speed"


def test_real_disconnected_auth_query_recovers_and_expired_session_remains_401(service, caplog):
    client, _, _, _, _, connect = service
    headers = user(client)
    with caplog.at_level(logging.INFO, logger="uvicorn.error"):
        with connect() as blocker, ThreadPoolExecutor(max_workers=1) as executor:
            blocker.execute("LOCK TABLE sessions IN ACCESS EXCLUSIVE MODE")
            query = executor.submit(client.get, "/prediction/settings", headers=headers)
            deadline = time.monotonic() + 1.8
            victim = None
            while time.monotonic() < deadline:
                blocker.execute("SELECT pg_stat_clear_snapshot()")
                victim = blocker.execute("""
                    SELECT pid FROM pg_stat_activity
                    WHERE datname = current_database() AND backend_type = 'client backend'
                      AND wait_event_type = 'Lock' AND query LIKE '%%FROM sessions s JOIN users u%%'
                      AND pg_backend_pid() = ANY(pg_blocking_pids(pid))
                """).fetchone()
                if victim is not None:
                    break
                time.sleep(0.005)
            assert victim is not None, "auth lookup did not wait on the fixture's sessions table"
            assert blocker.execute("SELECT pg_terminate_backend(%s)", victim).fetchone()[0]
            assert _retryable(query.result(timeout=5), caplog, "auth")["store"] == 0
    assert client.get("/prediction/settings", headers=headers).status_code == 200
    with connect() as conn:
        conn.execute("UPDATE sessions SET expires=0")
    denied = client.get("/prediction/settings", headers=headers)
    assert denied.status_code == 401 and denied.json()["detail"]["code"] == "unauthenticated"
