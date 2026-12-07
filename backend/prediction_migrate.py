"""Run the shared Alembic chain without assuming the console's INI encoding."""

import argparse
import os
from pathlib import Path

from alembic import command
from alembic.config import Config


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("heads", "current", "upgrade", "check"))
    parser.add_argument("--revision", default="head")
    parser.add_argument("--sql", action="store_true")
    args = parser.parse_args()
    config = Config()
    config.set_main_option("script_location", str(Path(__file__).resolve().with_name("alembic")))
    # Use the same database precedence as the app and publication/recovery commands.
    override = os.environ.get("PREDICTION_DATABASE_URL")
    if override and args.operation != "heads":
        os.environ["DATABASE_URL"] = override
    if args.operation == "heads":
        command.heads(config)
    elif args.operation == "current":
        command.current(config)
    elif args.operation == "check":
        command.check(config)
    else:
        command.upgrade(config, args.revision, sql=args.sql)


if __name__ == "__main__":
    main()
