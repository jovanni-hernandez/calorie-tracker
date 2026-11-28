"""Persist optional Health sensor settings on calorie profiles."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005_exercise_adjustment_preferences"
down_revision: str | None = "0004_mark_legacy_usda_nutrition"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add the opt-in flag and configurable daily burn sensor."""
    op.add_column(
        "profiles",
        sa.Column(
            "exercise_adjustment_enabled",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
    )
    op.add_column(
        "profiles",
        sa.Column("exercise_burn_entity_id", sa.String(255), nullable=True),
    )


def downgrade() -> None:
    """Remove the optional exercise adjustment preferences."""
    op.drop_column("profiles", "exercise_burn_entity_id")
    op.drop_column("profiles", "exercise_adjustment_enabled")
