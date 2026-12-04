"""Drop the counterparty role.

A counterparty is an organisation the entities contract with, recorded in the
counterparty register. It was never a kind of user: nothing granted or checked
the role. Any account still carrying it loses it here.

The downgrade does not restore it, because which accounts held a role that did
nothing is not worth keeping a record of.
"""

from alembic import op

revision = "0045"
down_revision = "0044"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "UPDATE app_user SET roles = array_remove(roles, 'counterparty') "
        "WHERE 'counterparty' = ANY(roles)"
    )


def downgrade() -> None:
    pass
