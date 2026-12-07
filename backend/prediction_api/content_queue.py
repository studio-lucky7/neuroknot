"""Single-host operator queue for reviewed Generation artifacts.

Generation stays in neuroknot_gen. This queue claims input and accepts its result
without invoking a model. Keep the database private: staged quiz JSON has keys.
"""

import hashlib
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path

from neuroknot_gen.schemas import GeneratedQuiz
from neuroknot_gen.validate import check_quiz

from .content import publish_validated


_SCHEMA = """
CREATE TABLE IF NOT EXISTS supply_job (
    id INTEGER PRIMARY KEY,
    passage_id TEXT NOT NULL,
    source_sha256 TEXT NOT NULL,
    prompt_version TEXT NOT NULL,
    model TEXT NOT NULL,
    generation_key TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'queued',
    attempt INTEGER NOT NULL DEFAULT 0,
    reviewer TEXT,
    released_version TEXT,
    UNIQUE(passage_id, source_sha256, prompt_version, model, generation_key)
);
CREATE TABLE IF NOT EXISTS supply_attempt (
    job_id INTEGER NOT NULL REFERENCES supply_job,
    attempt INTEGER NOT NULL,
    started_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    finished_at TEXT,
    artifact TEXT,
    error_code TEXT,
    cost_usd_micros INTEGER,
    reviewer TEXT,
    review_decision TEXT,
    reviewed_at TEXT,
    PRIMARY KEY(job_id, attempt)
);
"""


def _sha256(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _source_hash(passage):
    return _sha256(passage.model_dump_json())


def _required(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 128:
        raise ValueError("expected a nonempty identifier of at most 128 characters")
    return value.strip()


class ContentQueue:
    def __init__(self, path: Path, catalog, repository):
        self.path = path
        self.catalog = catalog
        self.repository = repository
        with closing(sqlite3.connect(path)) as db:
            db.executescript(_SCHEMA)

    @contextmanager
    def _write(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys = ON")
            db.execute("BEGIN IMMEDIATE")
            yield db

    @staticmethod
    def _job(db, job_id):
        job = db.execute("SELECT * FROM supply_job WHERE id = ?", (job_id,)).fetchone()
        if job is None:
            raise LookupError("generation job not found")
        return job

    def enqueue(self, passage_id, prompt_version, model, *, generation_key="initial"):
        passage = self.catalog.get_passage(_required(passage_id))
        key = (passage.id, _source_hash(passage), _required(prompt_version),
               _required(model), _required(generation_key))
        with self._write() as db:
            db.execute("""INSERT INTO supply_job (passage_id, source_sha256, prompt_version, model, generation_key)
                          VALUES (?, ?, ?, ?, ?) ON CONFLICT DO NOTHING""", key)
            return db.execute("""SELECT id FROM supply_job WHERE passage_id=? AND source_sha256=?
                                 AND prompt_version=? AND model=? AND generation_key=?""", key).fetchone()["id"]

    def inspect(self, job_id):
        with closing(sqlite3.connect(self.path)) as db:
            db.row_factory = sqlite3.Row
            job = dict(self._job(db, job_id))
            attempts = db.execute("""SELECT attempt, started_at, finished_at, error_code, cost_usd_micros,
                                            artifact, reviewer, review_decision, reviewed_at
                                     FROM supply_attempt WHERE job_id=? ORDER BY attempt""", (job_id,))
            summaries = []
            for row in attempts:
                summary = dict(row)
                artifact = summary.pop("artifact")
                summary["artifact_sha256"] = _sha256(artifact) if artifact is not None else None
                summaries.append(summary)
            return {**job, "attempts": summaries}

    def claim(self, job_id):
        with self._write() as db:
            job = self._job(db, job_id)
            if job["status"] not in ("queued", "failed", "rejected"):
                raise ValueError("generation job cannot be claimed in its current state")
            passage = self.catalog.get_passage(job["passage_id"])
            if _source_hash(passage) != job["source_sha256"]:
                raise ValueError("Retrieval source changed. Enqueue the current source")
            attempt = job["attempt"] + 1
            db.execute("UPDATE supply_job SET status='generating', attempt=?, reviewer=NULL WHERE id=?",
                       (attempt, job_id))
            db.execute("INSERT INTO supply_attempt (job_id, attempt) VALUES (?, ?)", (job_id, attempt))
            return {"job_id": job_id, "attempt": attempt, "passage_id": passage.id,
                    "prompt_version": job["prompt_version"], "model": job["model"]}

    @staticmethod
    def _finish_attempt(db, job, status, *, artifact=None, error_code=None, cost=None):
        db.execute("""UPDATE supply_attempt SET finished_at=CURRENT_TIMESTAMP, artifact=?, error_code=?,
                      cost_usd_micros=? WHERE job_id=? AND attempt=?""",
                   (artifact, error_code, cost, job["id"], job["attempt"]))
        db.execute("UPDATE supply_job SET status=? WHERE id=?", (status, job["id"]))

    def submit(self, job_id, attempt, *, generated: GeneratedQuiz | None = None, error_code=None, cost=None):
        if cost is not None and (type(cost) is not int or not 0 <= cost <= 2**63 - 1):
            raise ValueError("cost must be nonnegative integer USD micros or omitted")
        if (generated is None) == (error_code is None):
            raise ValueError("provide either a Generation artifact or a failure code")
        if error_code is not None:
            error_code = _required(error_code)
        with self._write() as db:
            job = self._job(db, job_id)
            if job["status"] != "generating" or job["attempt"] != attempt:
                raise ValueError("attempt is no longer active")
            issues = []
            if generated is not None:
                passage = self.catalog.get_passage(job["passage_id"])
                if _source_hash(passage) != job["source_sha256"]:
                    error_code = "source_changed"
                elif (generated.passage_id, generated.prompt_version, generated.model) != (
                    job["passage_id"], job["prompt_version"], job["model"],
                ):
                    error_code = "artifact_identity_mismatch"
                else:
                    issues = check_quiz(generated.quiz, passage)
                    if issues:
                        error_code = "structure_validation"
            status = "failed" if error_code else "review_pending"
            self._finish_attempt(db, job, status, artifact=generated.model_dump_json() if generated else None,
                                 error_code=error_code, cost=cost)
            return {"status": status, "error_code": error_code, "issues": issues}

    def review(self, job_id, reviewer, *, attempt, artifact_sha256, approved):
        reviewer = _required(reviewer)
        with self._write() as db:
            job = self._job(db, job_id)
            if job["status"] != "review_pending" or job["attempt"] != attempt:
                raise ValueError("attempt is not awaiting content review")
            artifact, = db.execute("SELECT artifact FROM supply_attempt WHERE job_id=? AND attempt=?",
                                   (job_id, attempt)).fetchone()
            if _sha256(artifact) != artifact_sha256:
                raise ValueError("artifact does not match the reviewed result")
            status = "approved" if approved else "rejected"
            db.execute("""UPDATE supply_attempt SET reviewer=?, review_decision=?, reviewed_at=CURRENT_TIMESTAMP
                          WHERE job_id=? AND attempt=?""", (reviewer, status, job_id, attempt))
            db.execute("UPDATE supply_job SET status=?, reviewer=? WHERE id=?", (status, reviewer, job_id))

    def publish(self, job_id):
        # Serialize operator transitions. PostgreSQL publication is independently
        # idempotent for this immutable version if the local receipt fails to commit.
        with self._write() as db:
            job = self._job(db, job_id)
            if job["status"] == "published":
                return job["released_version"]
            if job["status"] != "approved":
                raise ValueError("publication requires an approved review")
            artifact, = db.execute("SELECT artifact FROM supply_attempt WHERE job_id=? AND attempt=?",
                                   (job_id, job["attempt"])).fetchone()
            expected_source = job["source_sha256"]

            def approved_passage(passage_id):
                passage = self.catalog.get_passage(passage_id)
                if _source_hash(passage) != expected_source:
                    raise ValueError("Retrieval source changed after review")
                return passage

            released = publish_validated(self.repository, self.catalog, GeneratedQuiz.model_validate_json(artifact),
                                         read_passage=approved_passage)["quiz_version"]
            db.execute("UPDATE supply_job SET status='published', released_version=? WHERE id=?", (released, job_id))
            return released

def main():
    import argparse
    import json
    import os

    import psycopg
    from psycopg.conninfo import conninfo_to_dict
    from pydantic import ValidationError

    from neuroknot_ml.production_repository import RowPredictionRepository
    from .content import RetrievalCatalog

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--queue", type=Path, required=True, help="Private local SQLite queue file")
    commands = parser.add_subparsers(dest="command", required=True)
    enqueue = commands.add_parser("enqueue")
    enqueue.add_argument("passage_id")
    enqueue.add_argument("prompt_version")
    enqueue.add_argument("model")
    enqueue.add_argument("--generation-key", default="initial")
    for command in ("inspect", "claim", "stage", "review", "publish"):
        subparser = commands.add_parser(command)
        subparser.add_argument("job", type=int)
        if command == "stage":
            subparser.add_argument("attempt", type=int)
            result = subparser.add_mutually_exclusive_group(required=True)
            result.add_argument("--artifact", type=Path)
            result.add_argument("--error-code")
            subparser.add_argument("--cost-usd-micros", type=int)
        if command == "review":
            subparser.add_argument("attempt", type=int)
            subparser.add_argument("artifact_sha256")
            subparser.add_argument("reviewer")
            subparser.add_argument("decision", choices=("approve", "reject"))
    args = parser.parse_args()
    dsn = os.getenv("PREDICTION_DATABASE_URL") or os.getenv("DATABASE_URL")
    if not dsn:
        parser.error("PREDICTION_DATABASE_URL or DATABASE_URL is required")
    dsn = dsn.replace("postgresql+psycopg://", "postgresql://", 1)

    options = (conninfo_to_dict(dsn).get("options", "") + " -c statement_timeout=8000").strip()

    def connect():
        return psycopg.connect(dsn, connect_timeout=3, options=options)

    queue = ContentQueue(args.queue, RetrievalCatalog(connect), RowPredictionRepository(connect))
    match args.command:
        case "enqueue":
            output = queue.enqueue(args.passage_id, args.prompt_version, args.model, generation_key=args.generation_key)
        case "inspect":
            output = queue.inspect(args.job)
        case "claim":
            output = queue.claim(args.job)
        case "stage":
            try:
                artifact = GeneratedQuiz.model_validate_json(args.artifact.read_bytes()) if args.artifact else None
                error_code = args.error_code
            except ValidationError:
                artifact, error_code = None, "artifact_schema"
            output = queue.submit(args.job, args.attempt, generated=artifact,
                                  error_code=error_code, cost=args.cost_usd_micros)
        case "review":
            queue.review(args.job, args.reviewer, attempt=args.attempt, artifact_sha256=args.artifact_sha256,
                         approved=args.decision == "approve")
            output = queue.inspect(args.job)
        case "publish":
            output = queue.publish(args.job)
    print(json.dumps(output, ensure_ascii=False))


if __name__ == "__main__":
    main()
