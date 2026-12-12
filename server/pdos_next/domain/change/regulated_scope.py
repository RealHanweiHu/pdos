"""Server-derived regulatory/customer disciplines for a change's precise affected revisions."""

from sqlalchemy import bindparam, text
from sqlalchemy.dialects.postgresql import JSONB


def required_disciplines(s, product_id, refs):
    if not refs:
        return ()
    query = text("SELECT public.change_scope_disciplines(:product_id, :refs)").bindparams(
        bindparam("refs", type_=JSONB)
    )
    return tuple(s.scalar(query, {"product_id": product_id, "refs": refs}))


def routed_policy(s, product_id, request, policy):
    refs = set((*request.roots, *request.references))
    if request.assessments:
        refs.update(item.node.ref for item in request.assessments[-1].known)
    extra = required_disciplines(s, product_id, [ref.model_dump(mode="json") for ref in refs])
    # A previously required signature remains required for that immutable order.
    retained = ()
    if request.orders and request.status not in {"draft", "analysis"}:
        retained = tuple(
            d for d in request.orders[-1].required_disciplines if d in {"regulatory", "customer"}
        )
    roles = tuple(dict.fromkeys((*policy.required_disciplines, *retained, *extra)))
    return policy.model_copy(update={"required_disciplines": roles})
