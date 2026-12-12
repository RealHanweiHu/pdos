"""Exercise the installed order trigger with matching proof, receipt and review rows."""

import json
from copy import deepcopy
from uuid import uuid4

import pytest
from builds.professional_authority.test_transactions import authority_work  # noqa: F401
from projects.test_project_first_plan import definition  # noqa: F401
from sqlalchemy.exc import IntegrityError


@pytest.mark.parametrize(
    ("snapshot", "prior_self", "allowed"),
    [
        ({"self_approved": True, "reason": "Only engineer on this project"}, False, True),
        ({"self_approved": True}, False, False),
        ({"self_approved": True, "reason": " \t\n"}, False, False),
        ({"self_approved": True, "reason": 42}, False, False),
        ({"reason": "Missing marker"}, False, False),
        ({"self_approved": "true", "reason": "Wrong marker type"}, False, False),
        ({"self_approved": True, "reason": "Already signed another discipline"}, True, False),
    ],
)
def test_self_approval_guard(setup, definition, snapshot, prior_self, allowed):  # noqa: F811
    run_guard(
        setup,
        setup.g0.project_id,
        setup.human,
        "Approved purpose",
        "2026-12-11T01:00:00Z",
        snapshot,
        prior_self=prior_self,
        allowed=allowed,
    )


def run_guard(setup, project_id, actor, purpose, when, snapshot, *, prior_self=False, allowed):
    change, old, new, decision, command, receipt = (str(uuid4()) for _ in range(6))
    actor = str(actor)
    scope = dict(
        tenant_id=str(setup.tenant), product_id=str(setup.product), project_id=str(project_id)
    )
    policy = {"purpose": purpose}
    tenant = {"tenant_id": scope["tenant_id"]}
    product = {**tenant, "product_id": scope["product_id"]}
    op = "change.order.approve"
    order_id, order_record_id = str(uuid4()), str(uuid4())
    order = {
        "id": order_id,
        "content_digest": "a" * 64,
        "required_disciplines": ["engineering", "manufacturing"],
        "implementations": [],
        "approvals": [],
    }
    if prior_self:
        order["approvals"].append(
            {
                "discipline": "manufacturing",
                "actor_id": actor,
                "self_approved": True,
                "reason": "Only manufacturing engineer",
            }
        )
    before = {"scope": scope, "id": change, "requester_id": actor, "history": [], "orders": [order]}
    after = deepcopy(before)
    approval = dict(
        snapshot,
        actor_id=actor,
        decision_id=decision,
        discipline="engineering",
        content_digest=order["content_digest"],
        at=when,
    )
    after["history"].append({"actor_id": actor, "command_id": command, "operation": op, "at": when})
    after["orders"][0]["approvals"].append(approval)
    proposed = deepcopy(after)
    proposed["history"][0]["at"] = "server_on_save"
    proposed["orders"][0]["approvals"][-1].update(
        at="server_on_save", decision_id="actual_consumed_named_proof_on_save"
    )
    review = dict(
        operation=op,
        proof_tier="T2",
        payload_semantic={},
        before=before,
        after=proposed,
        read_set=[{}],
        sources=[{}],
        authority={},
        policy=policy,
        source_basis={},
        selection=[],
        effect="approval",
        unknown=[],
    )
    binding = dict(scope, change_id=change, owner_id=actor, visibility="category")
    evidence = dict(
        sources=[{}], required_source_read_set=[{}], source_basis={}, authority_snapshot={}
    )
    result = dict(id=new, revision=2, status="approved" if prior_self else "review")
    group = dict(product, actor_id=actor, command_id=command, operation=op)
    rows = {
        "change_order_records": [
            dict(binding, id=order_record_id, order_id=order_id, policy_snapshot=policy)
        ],
        "change_request_versions": [
            dict(binding, id=old, revision=1, request_snapshot=before, status="review"),
            dict(
                binding,
                **result,
                previous_version_id=old,
                previous_revision=1,
                operation=op,
                request_snapshot=after,
                **evidence,
            ),
        ],
        "confirmations": [
            dict(
                product,
                id=decision,
                actor_id=actor,
                subject_id=scope["product_id"],
                operation=op,
                consumed=True,
                revision=1,
                snapshot=review,
                token_hash="b" * 64,
                payload_digest="c" * 64,
                created_at=when,
            )
        ],
        "action_receipts": [
            dict(
                group,
                id=receipt,
                subject_id=new,
                subject_revision=2,
                subject_type="change_request",
                requester_id=actor,
                visibility="category",
                result=result,
                request_digest="d" * 64,
            )
        ],
        "request_keys": [dict(tenant, actor_id=actor, receipt_id=receipt, digest="d" * 64)],
        "audit_entries": [dict(tenant, actor_id=actor, receipt_id=receipt, operation=op)],
        "outbox_events": [
            dict(
                tenant,
                actor_id=actor,
                receipt_id=receipt,
                type="change.approved",
                correlation_id=command,
                subject_id=new,
                subject_revision=2,
            )
        ],
    }
    atom = dict(
        binding,
        **evidence,
        actor_id=actor,
        command_id=command,
        operation=op,
        change_version_id=new,
        change_revision=2,
        shared_proof_id=decision,
        shared_proof_revision=1,
        proof_consumed_at=when,
        created_at=when,
        token_sha256="b" * 64,
        material_sha256="c" * 64,
        policy_snapshot=policy,
        input_snapshot={
            "review": review,
            "semantic": {},
            "shared_proof": {"id": decision, "tier": "T2"},
        },
        order_id=order_id,
        order_record_id=order_record_id,
        discipline="engineering",
        approval_snapshot=approval,
    )
    with setup.admin.connect() as conn:
        # Rollback removes these connection-local fixtures. The trigger is the live PG function.
        def insert(table, row):
            conn.exec_driver_sql(
                f"INSERT INTO pg_temp.{table} SELECT * FROM "
                f"jsonb_populate_record(NULL::pg_temp.{table}, %s::jsonb)",
                (json.dumps(row),),
            )

        for table in (*rows, "change_approval_records"):
            conn.exec_driver_sql(
                f"CREATE TEMP TABLE {table} AS SELECT * FROM public.{table} WITH NO DATA"
            )
            for row in rows.get(table, ()):
                insert(table, row)
        conn.exec_driver_sql(
            "CREATE CONSTRAINT TRIGGER approval_guard AFTER INSERT "
            "ON pg_temp.change_approval_records "
            "DEFERRABLE INITIALLY DEFERRED FOR EACH ROW "
            "EXECUTE FUNCTION public.require_change_order_atom()"
        )
        insert("change_approval_records", atom)
        if allowed:
            conn.exec_driver_sql("SET CONSTRAINTS approval_guard IMMEDIATE")
        else:
            with pytest.raises(IntegrityError, match="approval material mismatch") as error:
                conn.exec_driver_sql("SET CONSTRAINTS approval_guard IMMEDIATE")
            assert error.value.orig.sqlstate == "23514"


def test_database_refuses_self_approval_with_another_qualified_owner(setup, authority_work):  # noqa: F811
    from builds.professional_authority import test_transactions as authority_fixtures

    authority_fixtures.pair(
        setup, authority_work, role="engineering", operations=["change.order.approve"]
    )
    run_guard(
        setup,
        authority_work["project"],
        setup.peer,
        authority_fixtures.PURPOSE,
        authority_work["at"].isoformat(),
        {"self_approved": True, "reason": "Requested self approval"},
        allowed=False,
    )
