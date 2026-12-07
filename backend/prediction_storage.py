"""Export the row store or import a trusted snapshot into an empty migrated database."""

import argparse
import json
import os
from pathlib import Path

import psycopg

from neuroknot_ml.production_repository import RowPredictionRepository


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("export", "import-checkpoint", "import-backup"))
    parser.add_argument("file", type=Path)
    args = parser.parse_args()
    dsn = os.environ.get("PREDICTION_DATABASE_URL") or os.environ.get("DATABASE_URL")
    if not dsn:
        parser.error("PREDICTION_DATABASE_URL or DATABASE_URL is required")
    dsn = dsn.replace("postgresql+psycopg://", "postgresql://", 1)
    repo = RowPredictionRepository(lambda: psycopg.connect(dsn, connect_timeout=5))
    if args.operation == "export":
        snapshot = repo.export_backup()
        # Refuse to overwrite a previous recovery point.
        with args.file.open("x", encoding="utf-8") as output:
            json.dump(snapshot, output, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
            output.write("\n")
    else:
        with args.file.open(encoding="utf-8") as source:
            snapshot = json.load(source)
        handler = repo.import_checkpoint if args.operation == "import-checkpoint" else repo.import_backup
        handler(snapshot)
    print("Prediction recovery command completed")


if __name__ == "__main__":
    main()
