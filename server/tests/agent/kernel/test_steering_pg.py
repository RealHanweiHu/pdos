"""P180: committing and reading the messages a person adds while their run works."""

from uuid import uuid4

from sqlalchemy.orm import Session

from pdos_next.agent.domain_bindings.node_host import PluginHooks
from pdos_next.agent.session.models import AgentInput, AgentRun
from pdos_next.agent.session.run_store import KernelStore
from tests.agent.kernel.test_api import client


def _start(api, setup, goal="Synthetic working run"):
    path = f"/v1/categories/{setup.category}/agent-runs"
    created = api.post(path, json={"goal": goal, "idempotency_key": "api:" + str(uuid4())})
    assert created.status_code == 202
    return path + "/" + created.json()["run_id"], created.json()["run_id"]


def _steer(api, path, text, key=None):
    return api.post(path + "/steer", json={
        "text": text, "idempotency_key": key or "k-" + str(uuid4()),
    })


def _scope(setup, run_id):
    return KernelStore(setup.engine).scope(
        tenant_id=setup.tenant, requester_id=setup.human, writer_id=setup.agent,
        category_id=setup.category, run_id=run_id,
    )


def test_a_working_run_takes_a_mid_run_message_once_and_reads_it_back(setup):
    api, calls = client(setup)
    path, run_id = _start(api, setup)
    key = "steer-" + str(uuid4())
    sent = _steer(api, path, "  只看华东  ", key)
    assert sent.status_code == 202 and sent.json()["status"] == "accepted"
    again = _steer(api, path, "只看华东", key)
    assert again.json()["steer_id"] == sent.json()["steer_id"]
    other = _steer(api, path, "换一个说法", key)
    assert other.status_code == 409
    assert other.json()["detail"]["reason"] == "DUPLICATE_INTENT_CONFLICT"
    # Committed only: nothing is signalled, and the text never reaches the transport.
    assert [name for name, _ in calls] == ["start"]
    assert api.get(path).json()["steers"] == [{
        "id": sent.json()["steer_id"], "text": "只看华东",
        "created_at": api.get(path).json()["steers"][0]["created_at"], "state": "pending",
    }]

    store = KernelStore(setup.engine)
    scope = _scope(setup, run_id)
    hooks = PluginHooks(store, setup.engine, {})
    assert hooks.steers(scope, []) == [{"id": sent.json()["steer_id"], "text": "只看华东"}]
    assert hooks.steers(scope, [sent.json()["steer_id"]]) == []
    store.emit(scope, {"type": "steer_applied", "input_ids": [sent.json()["steer_id"]]})
    assert [item["state"] for item in api.get(path).json()["steers"]] == ["applied"]
    api.close()


def test_only_the_owner_of_a_working_conversation_run_may_add_a_message(setup):
    api, _ = client(setup)
    path, run_id = _start(api, setup)
    assert _steer(api, path, "   ").status_code == 422
    # An ordinary answer cannot carry the mid-run type, whatever the run's state.
    forged = api.post(path + "/answers", json={
        "answers": {"type": "steer", "text": "Synthetic forged"},
        "idempotency_key": "answer:" + str(uuid4()),
    })
    assert forged.status_code == 403
    forged = api.post(path + "/answers", json={
        "answers": {"question": "US"}, "idempotency_key": "steer:" + str(uuid4()),
    })
    assert forged.status_code == 403

    assert _steer(api, path, "停下前说的").status_code == 202
    assert api.post(path + "/cancel").json()["status"] == "cancelled"
    late = _steer(api, path, "停下后说的")
    assert late.status_code == 409
    assert late.json()["detail"]["reason_key"] == "run_not_working"
    assert late.json()["detail"]["status"] == "cancelled"
    # What the run never read stays on it as pending, for the page to offer again.
    assert [(item["text"], item["state"]) for item in api.get(path).json()["steers"]] == [
        ("停下前说的", "pending"),
    ]
    with Session(setup.admin) as s:
        assert s.query(AgentInput).filter(AgentInput.run_id == run_id).count() == 1
        assert s.get(AgentRun, run_id).state == "cancelled"
    api.close()


def test_a_waiting_run_refuses_a_mid_run_message(setup):
    from tests.agent.kernel.graph_inline import InlineRun

    api, calls = client(setup)
    path, _ = _start(api, setup)
    # No model is configured in this fixture: the run opens into its waiting state.
    assert InlineRun(setup.engine).advance(calls[0][1])["status"] == "waiting_input"
    refused = _steer(api, path, "等待时说的")
    assert refused.status_code == 409
    assert refused.json()["detail"]["status"] == "waiting_input"
    api.close()
