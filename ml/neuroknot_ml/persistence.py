"""Transactional checkout adapter for the bounded Prediction pilot."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime
from threading import Lock
from typing import TYPE_CHECKING, Protocol, TypeVar

from .learning_events import parse_timestamp
from .service_workflow import PredictionService

if TYPE_CHECKING:
    from psycopg import Connection

T = TypeVar("T")


def _application_time(state: dict, clock: datetime) -> str:
    journal = state["history"]["journal"]
    if journal:
        last = parse_timestamp(journal[-1]["envelope"]["applied_at"], "applied_at")
        clock = max(clock, last)
    return clock.astimezone(UTC).isoformat()


class PredictionRepository(Protocol):
    """Only pass trusted domain functions. Reads discard mutations and writes publish after commit."""

    def read(self, query: Callable[[PredictionService], T]) -> T: ...

    def execute(self, command: Callable[[PredictionService], T]) -> T: ...
    def execute_timed(self, command: Callable[[PredictionService, str], T]) -> T: ...


class MemoryPredictionRepository:
    """In-process adapter for isolated integration and rollback tests."""

    def __init__(self, initial: PredictionService | None = None) -> None:
        self._state = (initial or PredictionService()).checkpoint()
        self._lock = Lock()

    def read(self, query: Callable[[PredictionService], T]) -> T:
        with self._lock:
            service = PredictionService.from_checkpoint(self._state)
        return query(service)

    def execute(self, command: Callable[[PredictionService], T]) -> T:
        return self._execute(lambda service, _: command(service))

    def execute_timed(self, command: Callable[[PredictionService, str], T]) -> T:
        """Supply server application time under the stream lock."""
        return self._execute(lambda service, state: command(service, _application_time(state, datetime.now(UTC))))

    def _execute(self, command: Callable[[PredictionService, dict], T]) -> T:
        with self._lock:
            service = PredictionService.from_checkpoint(self._state)
            result = command(service, self._state)
            self._state = service.checkpoint()
        return result


class PostgresPredictionRepository:
    """One PostgreSQL row serializes updates to a shared-item Elo stream.

    The factory must return a new psycopg connection in its default non-autocommit
    mode. SQL creation and authentication are owned by the integration caller.
    """

    def __init__(self, connect: Callable[[], Connection], stream_id: str = "learning") -> None:
        self._connect = connect
        self._stream_id = stream_id

    def initialize(self, initial: PredictionService | None = None) -> None:
        """Initialize a new stream and its journal from a trusted snapshot once."""
        state = (initial or PredictionService()).checkpoint()
        history = state["history"]
        with self._connect() as connection:
            created = connection.execute(
                """
                INSERT INTO prediction_heads (stream_id, checkpoint) VALUES (%s, %s::jsonb)
                ON CONFLICT (stream_id) DO NOTHING
                RETURNING stream_id
                """,
                (self._stream_id, json.dumps(state, allow_nan=False)),
            ).fetchone()
            if created is not None:
                self._append_records(connection, history["journal"])

    def read(self, query: Callable[[PredictionService], T]) -> T:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT checkpoint FROM prediction_heads WHERE stream_id = %s",
                (self._stream_id,),
            ).fetchone()
        return query(PredictionService.from_checkpoint(self._checkpoint(row)))

    def execute(self, command: Callable[[PredictionService], T]) -> T:
        return self._execute(lambda service, _state, _connection: command(service))

    def execute_timed(self, command: Callable[[PredictionService, str], T]) -> T:
        """Read the database wall clock after acquiring the stream row lock."""
        def timed(service: PredictionService, state: dict, connection: Connection) -> T:
            (clock,) = connection.execute("SELECT clock_timestamp()").fetchone()
            return command(service, _application_time(state, clock))

        return self._execute(timed)

    def _execute(self, command: Callable[[PredictionService, dict, Connection], T]) -> T:
        with self._connect() as connection:
            connection.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
            row = connection.execute(
                "SELECT checkpoint FROM prediction_heads WHERE stream_id = %s FOR UPDATE",
                (self._stream_id,),
            ).fetchone()
            before = self._checkpoint(row)
            service = PredictionService.from_checkpoint(before)
            result = command(service, before, connection)
            after = service.checkpoint()
            if after != before:
                journal = before["history"]["journal"]
                updated = after["history"]["journal"]
                if updated[:len(journal)] != journal:
                    raise ValueError("Prediction command rewrote the existing journal")
                self._append_records(connection, updated[len(journal):])
                connection.execute(
                    "UPDATE prediction_heads SET checkpoint = %s::jsonb WHERE stream_id = %s",
                    (json.dumps(after, allow_nan=False), self._stream_id),
                )
        return result

    @staticmethod
    def _checkpoint(row: tuple | None) -> dict:
        if row is None:
            raise LookupError("Prediction stream has not been initialized")
        return row[0]

    def _append_records(self, connection: Connection, records: list[dict]) -> None:
        if records:
            entries = []
            for record in records:
                envelope = record["envelope"]
                entries.append((
                    self._stream_id, int(envelope["sequence"]), envelope["event"]["event_id"],
                    json.dumps(record, allow_nan=False),
                ))
            with connection.cursor() as cursor:
                cursor.executemany(
                    """
                    INSERT INTO prediction_events (stream_id, sequence, event_id, record)
                    VALUES (%s, %s, %s, %s::jsonb)
                    """,
                    entries,
                )
