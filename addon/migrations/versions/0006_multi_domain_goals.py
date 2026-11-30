"""Allow one active goal per domain for each profile."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006_multi_domain_goals"
down_revision: str | None = "0005_exercise_adjustment_preferences"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add a goal domain and scope the active-goal constraint to that domain."""
    op.add_column(
        "goals",
        sa.Column(
            "goal_domain",
            sa.String(24),
            nullable=False,
            server_default="weight",
        ),
    )
    op.drop_index("uq_goals_active_profile", table_name="goals")
    op.create_index(
        "uq_goals_active_profile_domain",
        "goals",
        ["profile_id", "goal_domain"],
        unique=True,
        sqlite_where=sa.text("status = 'active'"),
        postgresql_where=sa.text("status = 'active'"),
    )


def downgrade() -> None:
    """Restore the one-active-goal-per-profile constraint."""
    op.drop_index("uq_goals_active_profile_domain", table_name="goals")
    op.create_index(
        "uq_goals_active_profile",
        "goals",
        ["profile_id"],
        unique=True,
        sqlite_where=sa.text("status = 'active'"),
        postgresql_where=sa.text("status = 'active'"),
    )
    op.drop_column("goals", "goal_domain")
