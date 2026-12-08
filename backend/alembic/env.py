import os
import sys
from logging.config import fileConfig
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import engine_from_config
from sqlalchemy import pool

from alembic import context

# backend/ 를 경로에 넣어야 models.py 를 읽을 수 있습니다.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from models import Base  # noqa: E402  경로를 넣은 뒤라 여기서 가져옵니다

# this is the Alembic Config object, which provides
# access to the values within the .ini file in use.
config = context.config

# 주소는 backend/.env 의 DATABASE_URL 에서 읽습니다.
# Prisma 는 postgresql:// 를 쓰고 SQLAlchemy 는 드라이버 이름이 필요하므로 +psycopg 를 붙입니다.
load_dotenv(Path(__file__).resolve().parents[1] / ".env")
config.set_main_option(
    "sqlalchemy.url",
    os.environ["DATABASE_URL"].replace("postgresql://", "postgresql+psycopg://", 1),
)

# Interpret the config file for Python logging.
# This line sets up loggers basically.
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# add your model's MetaData object here
# for 'autogenerate' support
# from myapp import mymodel
# target_metadata = mymodel.Base.metadata
target_metadata = Base.metadata


def include_object(object_, name, type_, reflected, compare_to):
    # Prediction tables are managed by reviewed SQL revisions, outside Base.metadata.
    return not (type_ == "table" and reflected and compare_to is None and name.startswith("pred_"))

# other values from the config, defined by the needs of env.py,
# can be acquired:
# my_important_option = config.get_main_option("my_important_option")
# ... etc.


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode.

    This configures the context with just a URL
    and not an Engine, though an Engine is acceptable
    here as well.  By skipping the Engine creation
    we don't even need a DBAPI to be available.

    Calls to context.execute() here emit the given string to the
    script output.

    """
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        include_object=include_object,
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode.

    In this scenario we need to create an Engine
    and associate a connection with the context.

    """
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    with connectable.connect() as connection:
        context.configure(
            connection=connection, target_metadata=target_metadata, include_object=include_object
        )

        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
