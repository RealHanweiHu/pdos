"""Progress intake candidates (P149): routed facts reach the person as confirmable commands.

The skill ``progress_intake`` splits a pasted message, minutes or file into extracted
rows and routes each to a registered domain command. Without a qualification every
such write is a candidate. This adapter persists it in the existing domain_candidate
feed so the run's candidate area can show and confirm it; nothing here writes
business facts.

The model cites a row as ``line:N``. The server seals that citation only when the row
came from this run's own ``evidence.extract`` with the ``progress_fact`` contract, so a
routed fact can never cite a line the extraction did not return.
"""

import json
from copy import deepcopy
from hashlib import sha256
from uuid import NAMESPACE_URL, UUID, uuid5

from pydantic import ValidationError
from sqlalchemy import func, select

from pdos_next.agent.kernel.bindings import WriteSource, execution_key
from pdos_next.agent.session.model_binding import ModelBinding
from pdos_next.agent.session.models import AgentEvent, AgentRun, AgentToolCall
from pdos_next.agent.subtasks.extract_read_ledger import locator_from_text
from pdos_next.agent.subtasks.extract_sources import seal_for
from pdos_next.core.contracts import PAYLOADS, Command
from pdos_next.core.models import Receipt, RequestKey
from pdos_next.core.service import digest, receipt_view
from pdos_next.errors import DomainError

from .execution import check_run_binding, scope_for_run, validate_skill_load, verify_source

SKILL = "progress_intake"
KIND = "progress_intake"
ROW_SCHEMA = {"kind": "progress_fact", "version": "1"}
OPERATIONS = frozenset({
    "work.external_wait.record",
    "supply.commitment.record",
    "work.task.start",
    "work.task.submit",
    "build.sample.readiness.record",
    "scope_note.observation.record",
})
# A claim or a plan never becomes an actual start, submission or readiness (P149).
ACTUAL_ONLY = frozenset({"work.task.start", "work.task.submit", "build.sample.readiness.record"})


def _target(operation, payload):
    """The object revision a candidate changes; None when it changes none (an observation).

    Confirming one candidate moves its object's revision, so a second candidate for the
    same revision can only fail; a new supply commitment is keyed by its Build and material.
    """
    if operation == "work.external_wait.record" and payload.get("wait"):
        return ("wait", str(payload["wait"]["id"]), int(payload["wait"]["revision"]))
    if operation == "supply.commitment.record":
        if payload.get("commitment"):
            ref = payload["commitment"]
            return ("commitment", str(ref["id"]), int(ref["revision"]))
        record = payload.get("record") or {}
        if record.get("action") == "create":
            return ("material", str(record["build_id"]), str(record["material_id"]))
    if operation in {"work.task.start", "work.task.submit"}:
        return ("task", str(payload["task"]["id"]), int(payload["task"]["revision"]))
    if operation == "build.sample.readiness.record":
        return ("sample", str(payload["sample_id"]), int(payload["expected_sample_revision"]))
    return None


def _one_card_per_target(session, run, command, event_id):
    """Refuse a second candidate in this run for an object revision that already has one."""
    target = _target(command.operation, command.payload)
    if target is None:
        return
    for other in session.scalars(select(AgentEvent).where(
        AgentEvent.tenant_id == run.tenant_id,
        AgentEvent.run_id == run.id,
        AgentEvent.id != event_id,
        AgentEvent.body["type"].astext == "domain_candidate",
        AgentEvent.body["kind"].astext == KIND,
    )):
        frozen = other.body.get("command") or {}
        if (other.body.get("cancel_epoch") == run.cancel_epoch
                and _target(frozen.get("operation"), frozen.get("payload") or {}) == target):
            raise DomainError(
                "DUPLICATE_INTENT_CONFLICT",
                "本次已为这个对象的同一修订备过一张候选，同一对象只能有一张。"
                "这条不再备候选；它若有那张候选没写进去的内容，记为观察并写明对应哪张候选。",
                detail={"reason_key": "intake_same_target", "candidate_event_id": str(other.id)},
            )


def _deny(reason="binding"):
    raise DomainError(
        "FORBIDDEN_SCOPE", "进展候选与本次运行、模型或抽取行无法核对。", 403,
        detail={"reason_key": f"intake_{reason}"},
    )


def _event_id(command_id):
    return uuid5(UUID(str(command_id)), KIND)


def _source(session, run, intent_key):
    """The model call that produced this write, and its progress_intake binding."""
    try:
        prefix, rid, label, identity, index = intent_key.split(":")
        identity, index = UUID(identity), int(index)
        if (prefix != "agent" or rid != str(run.id) or label != "model" or index < 0
                or intent_key != execution_key(run.id, identity, index)):
            return None
        call = session.get(AgentToolCall, identity)
        if call is None or call.run_id != run.id:
            return None
        binding = ModelBinding.model_validate(call.execution_binding)
    except (ValueError, AttributeError, TypeError, ValidationError):
        return None
    skill = next((value for value in binding.loaded_skills if value.key == SKILL), None)
    if skill is None:
        return None
    return WriteSource(skill=skill, model_call_id=identity, response_index=index)


def _model_digest(session, run, source, operation, arguments):
    call = session.get(AgentToolCall, source.model_call_id)
    if (call is None or call.tenant_id != run.tenant_id or call.run_id != run.id
            or call.tool != "model" or call.state != "completed" or call.error_code is not None):
        _deny("model_call")
    binding = ModelBinding.model_validate(call.execution_binding)
    if (binding.isolation != "main" or binding.cancel_epoch != run.cancel_epoch
            or source.skill not in binding.loaded_skills):
        _deny("model_binding")
    try:
        actual = call.result["calls"][source.response_index]
    except (KeyError, TypeError, IndexError):
        _deny("model_output")
    if actual.get("name") != operation or digest(actual.get("arguments")) != digest(arguments):
        _deny("model_output")
    return digest(call.execution_binding)


def extracted_rows(session, run):
    """Rows this run's own settled progress_fact extractions returned."""
    rows = []
    for call in session.scalars(
        select(AgentToolCall).where(
            AgentToolCall.tenant_id == run.tenant_id,
            AgentToolCall.run_id == run.id,
            AgentToolCall.tool == "evidence.extract",
            AgentToolCall.state == "completed",
        ).order_by(AgentToolCall.created_at)
    ):
        result = call.result if isinstance(call.result, dict) else {}
        if result.get("row_schema") != ROW_SCHEMA:
            continue
        for index, row in enumerate(result.get("rows") or ()):
            needed = {"artifact_id", "revision", "locator", "quote"}
            if isinstance(row, dict) and needed <= row.keys():
                rows.append({**row, "call_id": str(call.id), "row_index": index})
    return rows


def _location(value):
    """A row locator or a citation as one original location: line, page or cell."""
    if isinstance(value, dict):
        if set(value) == {"at"}:
            value = value["at"]
        elif set(value) == {"line"} and str(value["line"]).isdigit():
            value = f"line:{int(value['line'])}"
        else:
            return None
    if not isinstance(value, str):
        return None
    try:
        return locator_from_text(value.split(";", 1)[0].strip())
    except ValueError:
        return None


def _wire(location):
    """The wire form the extraction itself uses for this location."""
    if location.kind == "line":
        return f"line:{location.line}"
    if location.kind == "page":
        return f"page:{location.page}"
    return "cell:" + json.dumps([location.sheet, location.cell], ensure_ascii=False)


def _line(locator):
    location = _location(locator)
    return location.line if location is not None and location.kind == "line" else None


def _overlaps(left, right):
    left, right = "".join((left or "").split()), "".join((right or "").split())
    return bool(left and right) and (left in right or right in left)


class _Original:
    """One fixed original: its parsed lines and where each page or cell sits in them."""

    def __init__(self, seal):
        self.lines = seal.text.splitlines()
        self.entries = tuple(seal.locator_map or ())

    def span(self, location):
        if location is None:
            return None
        if location.kind == "line":
            return (location.line, location.line) if location.line <= len(self.lines) else None
        found = [entry for entry in self.entries if entry.location == location]
        if len(found) != 1:
            return None
        return found[0].derived_line_start, found[0].derived_line_end

    def place(self, row):
        """The page or cell holding a row cited by parsed line, for the person to read.
        The row itself when it already names its page or cell, or the original has none."""
        own = _location(row["locator"])
        if own is None or own.kind != "line":
            return row
        for entry in self.entries:
            if (entry.location.kind != "line"
                    and entry.derived_line_start <= own.line <= entry.derived_line_end):
                return {**row, "place": _wire(entry.location)}
        return row

    def line_for(self, span, quote):
        """The parsed line inside ``span`` that holds the quote; its first line otherwise."""
        start, end = span
        for number in range(start, min(end, len(self.lines)) + 1):
            if _overlaps(self.lines[number - 1], quote):
                return number
        return start


def _row_matches(original, row, cited):
    own = _location(row["locator"])
    if own is None or cited is None:
        return False
    if own == cited:
        return True
    # A derived line number inside the row's own page or cell cites that row too.
    span = original.span(own)
    return cited.kind == "line" and span is not None and span[0] <= cited.line <= span[1]


def _verbatim(operation, arguments):
    """The command's own words from the original, when it has a field for them."""
    if operation not in {"supply.commitment.record", "work.external_wait.record"}:
        return None
    record = arguments.get("record") if isinstance(arguments.get("record"), dict) else {}
    text = record.get("text")
    return text if isinstance(text, str) and text.strip() else None


def seal_citations(session, ctx, run, operation, arguments, rows, *, native_sources=None):
    """Seal each citation of an extracted row to its exact parsed line, or refuse.

    A citation names the row's own locator (``line:N``, ``page:N`` or
    ``cell:["Sheet1","B4"]``) or a parsed line inside it. Returns the sealed arguments and
    the rows they rest on; a citation this run's extraction did not return is a tool
    error the model can correct.
    """
    sealed, used, originals = deepcopy(arguments), [], {}

    def original(artifact_id, revision):
        key = (str(artifact_id), int(revision))
        if key not in originals:
            seal, artifact = seal_for(session, ctx, run.product_id, UUID(key[0]), key[1])
            if native_sources is not None and artifact is not None and artifact.original_id is None:
                native_sources.add(key)
            originals[key] = _Original(seal)
        return originals[key]

    def refuse():
        raise DomainError(
            "MISSING_REQUIRED_EVIDENCE",
            "来源须是本次 evidence.extract 返回的行：position 照抄该行的 locator。",
            422, detail={"reason_key": "intake_citation_not_extracted"},
        )

    def cited_rows(artifact_id, revision, cited, quote=None):
        try:
            source = original(artifact_id, revision)
        except (DomainError, ValueError, TypeError):
            refuse()
        found = [row for row in rows
                 if str(row["artifact_id"]) == str(artifact_id)
                 and int(row["revision"]) == int(revision)
                 and _row_matches(source, row, cited)
                 and (quote is None or _overlaps(quote, row["quote"]))]
        return source, found

    def sealed_line(source, row):
        span = source.span(_location(row["locator"]))
        if span is None:
            refuse()
        number = source.line_for(span, row["quote"])
        text = source.lines[number - 1]
        return number, f"line:{number};quote_sha256:{sha256(text.encode()).hexdigest()}"

    if operation == "scope_note.observation.record":
        evidence = sealed.get("evidence") or []
        items = [item for item in evidence if isinstance(item, dict)
                 and item.get("source_type") == "original"]
        if not items:
            refuse()
        for item in items:
            cited = _location(item.get("locator"))
            artifact = item.get("source_id")
            revisions = sorted({int(row["revision"]) for row in rows
                                if str(row["artifact_id"]) == str(artifact)})
            if cited is None or len(revisions) != 1:
                refuse()
            source, found = cited_rows(artifact, revisions[0], cited, item.get("quote"))
            if not found:
                refuse()
            number, _ = sealed_line(source, found[0])
            own = _location(found[0]["locator"])
            item["locator"] = {"line": number, **(
                {"page": own.page} if own.kind == "page"
                else {"sheet": own.sheet, "cell": own.cell} if own.kind == "cell" else {})}
            item["quote"] = found[0]["quote"]
            used.append(source.place(found[0]))
        return sealed, used

    sources = sealed.get("sources")
    if not isinstance(sources, list) or not sources:
        refuse()
    verbatim = _verbatim(operation, arguments)
    for ref in sources:
        if (not isinstance(ref, dict) or ref.get("kind", "artifact") != "artifact"
                or ref.get("id") is None or ref.get("revision") is None):
            refuse()
        source, found = cited_rows(ref["id"], ref["revision"], _location(ref.get("position")))
        if not found:
            refuse()
        # Several facts may share a line, a page or a cell; keep the one this command
        # quotes, and seal the parsed line that holds it.
        supporting = [row for row in found if verbatim and _overlaps(verbatim, row["quote"])]
        chosen = supporting or ([] if verbatim else found[:1])
        _, ref["position"] = sealed_line(source, (chosen or found)[0])
        used.extend(source.place(row) for row in chosen)
    if verbatim and not used:
        raise DomainError(
            "MISSING_REQUIRED_EVIDENCE",
            "引用的行与 record.text 对不上：请引用 quote 与这条原话相符的那一行。",
            422, detail={"reason_key": "intake_citation_not_supporting"},
        )
    if operation in ACTUAL_ONLY and any(
        (row.get("fields") or {}).get("assertion") != "actual" for row in used
    ):
        raise DomainError(
            "VALIDATION_FAILED",
            "引用的行不是实际发生的事（assertion 不是 actual），不能登记开工、提交或就绪；"
            "请改记为观察。",
            422, detail={"reason_key": "intake_not_actual"},
        )
    return sealed, used


def _run(session, run, scope=None, *, creating=False):
    if (run is None or run.product_id is None or run.project_id is None
            or run.trigger != "conversation"):
        _deny("run_scope")
    check_run_binding(run, scope or scope_for_run(run), for_write=creating)
    return run


def prepare(owner, scope, spec, arguments, intent_key):
    """Persist a routed fact as a confirmable candidate; None if not an intake write."""
    if spec.name not in OPERATIONS or scope.isolation != "main":
        return None
    # The same session and agent context the generic candidate path uses (_record).
    with owner.commands.transaction(scope) as session:
        run = session.get(AgentRun, scope.run_id, with_for_update=True)
        if run is None:
            return None
        source = _source(session, run, intent_key)
        if source is None:
            return None
        _run(session, run, scope, creating=True)
        verify_source(
            session, scope, run, spec, arguments, source, catalog=owner.catalog,
            registry=owner.registry, route=owner.route(session, scope), prepare_only=True,
        )
        binding_digest = _model_digest(session, run, source, spec.name, arguments)
        ctx = owner.commands.context(scope)
        if "extraction_ref" in arguments:
            from pdos_next.agent.subtasks.extracted_progress import project_progress

            projected, row = project_progress(
                session, run, spec.name, arguments, source.model_call_id,
            )
            # Seal against exactly this row even if adjacent facts share a PDF page or line.
            rows = [row]
        else:
            projected, rows = arguments, extracted_rows(session, run)
        if not rows:
            raise DomainError(
                "MISSING_REQUIRED_EVIDENCE", "先用 evidence.extract 抽取本次原件，再分送事实。",
                422,
                detail={"reason_key": "intake_extraction_missing"},
            )
        native_sources = set()
        sealed, used = seal_citations(session, ctx, run, spec.name, projected, rows,
                                      native_sources=native_sources)
        if "extraction_ref" in arguments and spec.name == "work.task.submit":
            for outcome in sealed["results"]:
                outcome["sources"] = deepcopy(sealed["sources"])
        built = owner.commands.command(session, scope, spec.name, sealed, intent_key)
        command = Command(
            command_id=built.command_id,
            idempotency_key=str(uuid5(NAMESPACE_URL, "pdos:progress-intake:" + intent_key)),
            operation=built.operation,
            category_id=built.category_id,
            product_id=built.product_id,
            expected_revision=built.expected_revision,
            source_read_set=built.source_read_set,
            payload=built.payload,
        )
        if command.product_id != run.product_id or (
            "project_id" in command.payload
            and str(command.payload["project_id"]) != str(run.project_id)
        ):
            _deny("project_scope")
        # A candidate the person could not confirm goes back to the model to correct.
        _dry_run(owner, run, command)
        event_id = _event_id(command.command_id)
        previous = session.get(AgentEvent, event_id)
        frozen = command.model_dump(mode="json")
        if previous is not None:
            body = previous.body
            if previous.run_id != run.id or body.get("command") != frozen:
                raise DomainError("DUPLICATE_INTENT_CONFLICT", "原进展候选内容已变化。")
        else:
            _one_card_per_target(session, run, command, event_id)
            body = {
                "type": "domain_candidate",
                "kind": KIND,
                "version": 1,
                "intent_key": intent_key,
                "cancel_epoch": run.cancel_epoch,
                "command": frozen,
                "arguments": deepcopy(arguments),
                "source": source.model_dump(mode="json"),
                "model_binding_digest": binding_digest,
                "facts": [_fact(row) for row in used],
                "intake_rows": [
                    {"call_id": row["call_id"], "row_index": row["row_index"],
                     "native_text": (str(row["artifact_id"]), row["revision"]) in native_sources}
                    for row in used
                ],
            }
            session.add(AgentEvent(
                id=event_id,
                tenant_id=run.tenant_id,
                run_id=run.id,
                sequence=session.scalar(
                    select(func.coalesce(func.max(AgentEvent.sequence), 0))
                    .where(AgentEvent.run_id == run.id)
                ) + 1,
                body={**body, "digest": digest(body)},
            ))
            session.flush()
        return {
            "event_id": str(event_id),
            "command": frozen,
            "requires_human": True,
            "write_tier": "T1",
            "operation_tier": spec.tier,
            "state": "candidate",
            "next_action": "confirm_human_command",
            "intake_rows": body.get("intake_rows", []),
        }


def _dry_run(owner, run, command):
    """The owner's own checks, as the person who will confirm it; nothing is kept."""
    from pdos_next.core.database import tenant_session
    from pdos_next.core.service import Context, command_scope, handler

    ctx = Context(run.tenant_id, run.requester_id, run.requester_id,
                  category_id=run.category_id)
    with tenant_session(owner.engine, run.tenant_id, actor_id=run.requester_id,
                        requester_id=run.requester_id, category_id=run.category_id) as session:
        nested = session.begin_nested()
        try:
            product = command_scope(session, ctx, command)
            module = handler(command.operation)
            if module is not None and hasattr(module, "validate"):
                module.validate(session, ctx, command, product,
                                PAYLOADS[command.operation].model_validate(command.payload))
        finally:
            nested.rollback()
            session.rollback()


def _fact(row):
    fields = row.get("fields") if isinstance(row.get("fields"), dict) else {}
    return {
        "artifact_id": str(row["artifact_id"]),
        "revision": int(row["revision"]),
        # A PDF or Excel row cited by parsed line is shown by its page or cell.
        "locator": row.get("place") or row["locator"],
        "quote": row["quote"],
        "kind": fields.get("kind"),
        "assertion": fields.get("assertion"),
        "statement": fields.get("statement"),
    }


def read(session, run, event):
    """Recheck a stored candidate against its run, model output and skill load."""
    body = event.body
    if (event.tenant_id != run.tenant_id or event.run_id != run.id
            or body.get("type") != "domain_candidate" or body.get("kind") != KIND
            or body.get("version") != 1 or body.get("cancel_epoch") != run.cancel_epoch
            or body.get("digest") != digest({k: v for k, v in body.items() if k != "digest"})):
        _deny("event")
    command = Command.model_validate(body["command"])
    source = WriteSource.model_validate(body["source"])
    validate_skill_load(session, scope_for_run(run), source.skill)
    if (command.operation not in OPERATIONS
            or command.category_id != run.category_id
            or command.product_id != run.product_id
            or event.id != _event_id(command.command_id)
            or body["intent_key"] != execution_key(run.id, source.model_call_id,
                                                   source.response_index)
            or command.idempotency_key
            != str(uuid5(NAMESPACE_URL, "pdos:progress-intake:" + body["intent_key"]))
            or body["model_binding_digest"]
            != _model_digest(session, run, source, command.operation, body["arguments"])):
        _deny("event")
    PAYLOADS[command.operation].model_validate(command.payload)
    return command


def item(session, ctx, run, event):
    """One feed row: pending, adopted (with receipt), cancelled or unavailable."""
    result = {
        "event_id": str(event.id),
        "sequence": event.sequence,
        "kind": KIND,
        "operation": event.body.get("command", {}).get("operation"),
        "command_id": None,
        "idempotency_key": None,
        "state": "unavailable",
        "command": None,
        "receipt": None,
        "facts": deepcopy(event.body.get("facts") or []),
    }
    if (run.reverted_at or run.state == "cancelled"
            or event.body.get("cancel_epoch") != run.cancel_epoch):
        return {**result, "state": "cancelled"}
    try:
        _run(session, run)
        command = read(session, run, event)
    except (DomainError, KeyError, TypeError, ValueError, ValidationError):
        return result
    key = session.scalar(select(RequestKey).where(
        RequestKey.tenant_id == ctx.tenant_id,
        RequestKey.actor_id == ctx.requester_id,
        RequestKey.key == command.idempotency_key,
    ))
    receipt = session.get(Receipt, key.receipt_id) if key else None
    if key is not None and (
        receipt is None or receipt.command_id != command.command_id
        or receipt.requester_id != ctx.requester_id or receipt.operation != command.operation
        or receipt.product_id != run.product_id
    ):
        return result
    result.update(
        operation=command.operation,
        command_id=str(command.command_id),
        idempotency_key=command.idempotency_key,
        command=command.model_dump(mode="json"),
        state="adopted" if receipt else "pending",
        receipt=receipt_view(receipt) if receipt else None,
    )
    return result


def check_command(session, ctx, command):
    """Inside the common command path: a submitted intake candidate must still hold.

    An ordinary human command has no intake event and keeps its own contract. A
    candidate from a cancelled or reverted run, or one whose content changed, is refused.
    """
    if command.operation not in OPERATIONS or ctx.agent_run_id:
        return
    event = session.get(AgentEvent, _event_id(command.command_id))
    if (event is None or event.tenant_id != ctx.tenant_id
            or event.body.get("type") != "domain_candidate" or event.body.get("kind") != KIND):
        return
    run = session.get(AgentRun, event.run_id, with_for_update=True)
    if (run is None or run.tenant_id != ctx.tenant_id or run.requester_id != ctx.requester_id
            or run.category_id != ctx.category_id):
        _deny("requester")
    if (run.reverted_at or run.state == "cancelled"
            or event.body.get("cancel_epoch") != run.cancel_epoch):
        raise DomainError("CANCELLED_RUN", "原进展候选所在的运行已取消或撤回。")
    frozen = read(session, run, event)

    def comparable(value):
        data = value.model_dump(mode="json")
        data["payload"] = {k: v for k, v in data["payload"].items() if k != "confirmation_token"}
        return data

    if comparable(frozen) != comparable(command):
        _deny("command_changed")
