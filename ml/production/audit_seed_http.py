"""Seed synthetic copies of reviewed fixtures in a disposable HTTP benchmark database."""

import argparse
import os

import psycopg

from backend.prediction_api.content import RetrievalCatalog, publish_validated
from backend.prediction_api.publish import ROOT, seed_development_passage
from neuroknot_gen.loader import load_passage
from neuroknot_gen.schemas import GeneratedQuiz
from neuroknot_ml.production_repository import RowPredictionRepository


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--count", type=int, default=100)
    args = parser.parse_args()
    dsn = os.environ.get("PREDICTION_API_TEST_DSN")
    if not dsn or not 1 <= args.count <= 1000:
        parser.error("set a disposable PREDICTION_API_TEST_DSN and a catalog size from 1 to 1000")

    def connect():
        return psycopg.connect(dsn, connect_timeout=3)

    catalog, repository = RetrievalCatalog(connect), RowPredictionRepository(connect)
    for index in range(args.count):
        source_id = f"fx-{index % 10 + 1:03d}"
        passage_id = f"audit-load-{index:04d}"
        passage = load_passage(source_id).model_copy(update={"id": passage_id})
        fixture = ROOT / "gen" / "eval" / "runs" / "v3" / "quiz" / f"{source_id}.json"
        generated = GeneratedQuiz.model_validate_json(fixture.read_bytes()).model_copy(update={"passage_id": passage_id})
        seed_development_passage(connect, passage)
        publish_validated(repository, catalog, generated)
    print(f"Published {args.count} synthetic benchmark passages")


if __name__ == "__main__":
    main()
