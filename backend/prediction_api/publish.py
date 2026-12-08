"""Publish validated, developer-approved quiz artifacts into the database."""

import argparse
import os
from pathlib import Path

import psycopg
from neuroknot_gen.schemas import GeneratedQuiz, Passage
from neuroknot_ml.production_repository import RowPredictionRepository

from .content import RetrievalCatalog, publish_validated


ROOT = Path(__file__).resolve().parents[2]


def seed_development_passage(connect, passage: Passage) -> None:
    data = passage.model_dump()
    with connect() as connection:
        connection.execute("""
            INSERT INTO passages(id,title,category,source,source_url,license,body)
            VALUES (%(id)s,%(title)s,%(category)s,%(source)s,%(source_url)s,%(license)s,%(body)s)
            ON CONFLICT (id) DO NOTHING
        """, data)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--quiz", type=Path, help="Verified Generation JSON with a registered passage ID")
    group.add_argument("--fixtures-v3", action="store_true", help="Load archived v3 artifacts into a development DB")
    args = parser.parse_args()
    dsn = os.environ.get("PREDICTION_DATABASE_URL") or os.environ.get("DATABASE_URL")
    if not dsn:
        parser.error("PREDICTION_DATABASE_URL or DATABASE_URL is required")
    dsn = dsn.replace("postgresql+psycopg://", "postgresql://", 1)

    def connect():
        return psycopg.connect(dsn, connect_timeout=3)

    repository, catalog = RowPredictionRepository(connect), RetrievalCatalog(connect)
    if args.fixtures_v3:
        paths = sorted((ROOT / "gen" / "eval" / "runs" / "v3" / "quiz").glob("*.json"))
        if not paths:
            parser.error("No archived Generation v3 artifacts were found")
    else:
        paths = [args.quiz]
    for path in paths:
        generated = GeneratedQuiz.model_validate_json(path.read_text(encoding="utf-8"))
        if args.fixtures_v3:
            passage_path = ROOT / "gen" / "fixtures" / f"{generated.passage_id}.json"
            if passage_path.parent != (ROOT / "gen" / "fixtures") or generated.passage_id != path.stem:
                parser.error("Archived Generation artifact has an unexpected passage ID")
            seed_development_passage(connect, Passage.model_validate_json(passage_path.read_text(encoding="utf-8")))
        published = publish_validated(repository, catalog, generated)
        print(f"Published {published['passage_id']} / {published['quiz_version']}")


if __name__ == "__main__":
    main()
