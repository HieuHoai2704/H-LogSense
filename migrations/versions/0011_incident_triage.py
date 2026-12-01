"""Incident triage: a status, an assignee and notes for the anomalies of an incident."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None

TABLE = {"mysql_charset": "utf8mb4", "mysql_collate": "utf8mb4_0900_as_cs", "mysql_engine": "InnoDB"}


def upgrade():
    op.create_table(
        "anomaly_triage",
        sa.Column("anomaly_id", sa.BigInteger(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("assignee_id", sa.BigInteger(), nullable=True),
        sa.Column("updated_by", sa.BigInteger(), nullable=True),
        sa.Column("updated_at", mysql.DATETIME(fsp=6), nullable=False),
        sa.Column("dataset_id", sa.BigInteger(), nullable=False),
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.CheckConstraint("status IN ('new','open','resolved')", name=op.f("ck_anomaly_triage_status")),
        sa.ForeignKeyConstraint(
            ["dataset_id", "anomaly_id"],
            ["anomaly_outputs.dataset_id", "anomaly_outputs.id"],
            name="fk_triage_anomaly_scope",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["dataset_id"],
            ["datasets.id"],
            name=op.f("fk_anomaly_triage_dataset_id_datasets"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["assignee_id"],
            ["users.id"],
            name=op.f("fk_anomaly_triage_assignee_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by"], ["users.id"], name=op.f("fk_anomaly_triage_updated_by_users"), ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_anomaly_triage")),
        sa.UniqueConstraint("dataset_id", "anomaly_id", name=op.f("uq_anomaly_triage_dataset_id_anomaly_id")),
        **TABLE,
    )
    op.create_table(
        "anomaly_notes",
        sa.Column("anomaly_id", sa.BigInteger(), nullable=False),
        sa.Column("author_id", sa.BigInteger(), nullable=True),
        sa.Column("body", sa.String(length=1000), nullable=False),
        sa.Column("created_at", mysql.DATETIME(fsp=6), nullable=False),
        sa.Column("dataset_id", sa.BigInteger(), nullable=False),
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.ForeignKeyConstraint(
            ["dataset_id", "anomaly_id"],
            ["anomaly_outputs.dataset_id", "anomaly_outputs.id"],
            name="fk_note_anomaly_scope",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["dataset_id"],
            ["datasets.id"],
            name=op.f("fk_anomaly_notes_dataset_id_datasets"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["author_id"], ["users.id"], name=op.f("fk_anomaly_notes_author_id_users"), ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_anomaly_notes")),
        **TABLE,
    )
    op.create_index("ix_anomaly_notes_dataset_id_anomaly_id", "anomaly_notes", ["dataset_id", "anomaly_id"])


def downgrade():
    op.drop_index("ix_anomaly_notes_dataset_id_anomaly_id", table_name="anomaly_notes")
    op.drop_table("anomaly_notes")
    op.drop_table("anomaly_triage")
