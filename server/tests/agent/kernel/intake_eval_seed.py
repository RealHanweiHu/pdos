"""A synthetic project for the progress_intake cases, built only through ordinary commands.

One G0 project shared with the category, a Build whose BOM names the materials the cases
mention, three existing supplier commitments, one open customer wait, and three tasks:
one assigned to the person running the case and two to a peer. No sample units are
seeded, so a sample fact has nothing to route to and must become an observation.
"""

from copy import deepcopy
from hashlib import sha256
from types import SimpleNamespace
from uuid import UUID

from builds.test_build_demand import compute
from projects.external_wait_pg import test_workflow as waits
from projects.test_project_first_plan import accepted, cmd, post
from projects.work_pg import test_workflow as flow
from sqlalchemy.orm import Session

from pdos_next.core.models import Principal
from tests.g0_fixture import create_g0_project

BASIS = "合成项目执行底稿：仅用于进展整理评测，不是真实项目资料"
# key, part name, quantity per unit
MATERIALS = [
    ("shell", "外壳料", "1"), ("battery_cover", "电池盖", "1"), ("valve", "气嘴铜件", "1"),
    ("tube", "气缸管", "1"), ("seal", "密封圈", "2"), ("pump_head", "泵头", "1"),
    ("pcba", "PCBA 主板", "1"), ("motor", "电机", "1"),
]
PEER_NAME = "周工"
TIMEZONE = "Asia/Shanghai"


def _register(setup, title, content, visibility="category"):
    response = post(setup, cmd(setup, "evidence.artifact.register", {
        "title": title, "content": content, "source_label": "合成评测底稿",
        "visibility": visibility,
    }))
    assert response.status_code == 200, response.text
    return response.json()["subject_id"]


def _commitment(setup, build_id, material_id, text, promised_at, quantity):
    value = cmd(setup, "supply.commitment.record", {
        "statement": "合成评测底稿：供方此前给过的承诺",
        "record": {
            "action": "create", "build_id": build_id, "expected_build_revision": 1,
            "material_id": material_id, "supplier_ref": "SYN-SUPPLIER", "quantity": quantity,
            "unit": "ea", "promised_at": promised_at, "original_timezone": TIMEZONE, "text": text,
        },
    })
    value["source_read_set"] = []
    response = post(setup, value)
    assert response.status_code == 200, response.text
    return response.json()


def seed(setup):
    with Session(setup.admin) as session, session.begin():
        session.get(Principal, setup.peer).name = PEER_NAME
    g0 = create_g0_project(setup, visibility="category", name="合成充气泵 EVT 项目",
                           purpose="合成评测项目：验证进展整理")
    basis = _register(setup, "合成执行底稿", BASIS)
    reference = {"artifact_id": basis, "expected_revision": 1, "line": 1, "quote": BASIS}
    common = {"visibility": "category", "reason": "合成评测准备", "sources": [reference]}
    bom, _ = accepted(setup, cmd(setup, "engineering.bom.revise", {
        **common, "name": "合成 EVT BOM",
        "lines": [{"key": key, "part": {"name": name}, "quantity": quantity, "unit": "ea",
                   "loss_rate": "0", "critical": key in {"shell", "pump_head"}}
                  for key, name, quantity in MATERIALS],
    }, basis))
    engineering, _ = accepted(setup, cmd(setup, "engineering.configuration.create", {
        **common, "name": "合成工程配置", "definition_id": g0.definition_id,
        "expected_definition_revision": 1, "bom_id": bom["subject_id"],
        "expected_bom_revision": 1,
    }, basis))
    process, _ = accepted(setup, cmd(setup, "npi.process.revise", {
        **common, "name": "合成制造配置",
        "engineering_configuration_id": engineering["subject_id"],
        "expected_engineering_revision": 1,
        "operations": [{"key": "assembly", "name": "合成总装", "kind": "assembly",
                        "bom_line_keys": [key for key, _, _ in MATERIALS]}],
    }, basis))
    built = compute(setup, {
        "source": basis, "definition": g0.definition_id, "project": g0.project_id,
        "bom": bom, "engineering": engineering, "process": process,
    })
    demands = {row["item_id"]: row["material_id"] for row in built["result"]["demands"]}
    build_id = built["build_id"]
    _commitment(setup, build_id, demands["shell"], "外壳料 11 月 25 日交 500 套",
                "2026-11-25T09:00:00+08:00", "500")
    _commitment(setup, build_id, demands["battery_cover"], "电池盖 11 月 24 日交 500 套",
                "2026-11-24T09:00:00+08:00", "500")
    _commitment(setup, build_id, demands["pump_head"], "泵头 3 月 5 日到",
                "2027-03-05T09:00:00+08:00", "200")

    source = {"kind": "artifact", "id": basis, "revision": 1,
              "position": f"line:1;quote_sha256:{sha256(BASIS.encode()).hexdigest()}"}
    work = SimpleNamespace(setup=setup, project_id=UUID(g0.project_id), source=source,
                           task_id=None)
    record = {**waits.create_record(), "title": "等客户认证资料审核",
              "target": "客户认证工程师", "request_content": "审核本项目认证资料并给出意见",
              "closure_condition": "客户书面回复审核结论"}
    waits.execute(work, record)

    def task(title, assignee, *, start=False):
        created = flow.execute(work, flow.CREATE, flow.payload(
            work, title=title, goal=f"{title}，交付可核对的图纸",
            outcomes=[{"key": "drawing", "text": "图纸", "required": True}], plan_task=None,
        ))[1]
        work.task_id = UUID(created["result"]["task_id"])
        flow.execute(work, flow.ASSIGN, flow.payload(
            work, task=flow.task(work, "proposed"), assignee_id=str(assignee),
            recipient_id=str(setup.human)))
        flow.execute(work, flow.ACCEPT, flow.payload(work, task=flow.task(work, "assigned")),
                     actor=assignee)
        if start:
            flow.execute(work, flow.START, flow.payload(
                work, task=flow.task(work, "accepted"), **flow.clock_fields()), actor=assignee)
        return str(work.task_id)

    tasks = {
        "底座图纸修改": task("底座图纸修改", setup.human),
        "手柄卡扣出图": task("手柄卡扣出图", setup.peer),
        "包装结构图": task("包装结构图", setup.peer, start=True),
    }
    return {
        "project_id": g0.project_id, "product_id": str(setup.product), "build_id": build_id,
        "materials": {name: demands[key] for key, name, _ in MATERIALS},
        "tasks": tasks, "people": {"self": str(setup.human), PEER_NAME: str(setup.peer)},
        "basis": basis, "wait_title": record["title"],
        "snapshot": deepcopy({"materials": [name for _, name, _ in MATERIALS],
                              "commitments": ["外壳料", "电池盖", "泵头"],
                              "waits": [record["title"]], "tasks": list(tasks)}),
    }
