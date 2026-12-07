"""Install the normalized Prediction schema after the shared Retrieval schema."""

from pathlib import Path

from alembic import op
import sqlalchemy as sa

revision = "ab84cd621d90"
down_revision = "9c9cf9c3b738"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("prediction_subject", sa.Uuid(), nullable=False,
                                     server_default=sa.text("gen_random_uuid()")))
    op.create_unique_constraint("uq_users_prediction_subject", "users", ["prediction_subject"])
    schema = Path(__file__).resolve().parents[3] / "ml" / "production" / "schema.sql"
    op.execute(schema.read_text(encoding="utf-8"))


def downgrade() -> None:
    for table in ("pred_completion", "pred_submission", "pred_exposure_item", "pred_exposure", "pred_event",
                  "pred_cursor", "pred_item", "pred_user_skill", "pred_user"):
        op.drop_table(table)
    op.drop_constraint("pred_active_release_fk", "pred_publication", type_="foreignkey")
    op.drop_table("pred_release")
    op.drop_table("pred_publication")
    op.drop_constraint("uq_users_prediction_subject", "users", type_="unique")
    op.drop_column("users", "prediction_subject")
