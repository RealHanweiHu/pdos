"""Foreign-key helpers shared by the pre-project models (D461).

Kept apart from models.py so category_models can import them while core.models is still
loading: these depend on SQLAlchemy only, never on another model module.
"""

from sqlalchemy import ForeignKeyConstraint


def category_fk():
    return ForeignKeyConstraint(
        ["tenant_id", "category_id"], ["categories.tenant_id", "categories.id"]
    )


def proposal_fk():
    return ForeignKeyConstraint(
        ["tenant_id", "category_id", "proposal_id"],
        ["proposals.tenant_id", "proposals.category_id", "proposals.id"],
    )


def principal_fk(column):
    return ForeignKeyConstraint(["tenant_id", column], ["principals.tenant_id", "principals.id"])
