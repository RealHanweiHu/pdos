"""我的工作 · 三块看板的服务端汇总（D794、D796）。

One definition of 要我决定 / 要我干活 / 等别人 for the page headline, the sidebar badge and
小Pai's ``my_work.read``: before this the page added the numbers up in the browser from
ten reads while the tool counted something else, so the two could not agree.

It only composes the existing personal reads in the caller's own read snapshot. Nothing
here decides, previews or writes.
"""

from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from datetime import UTC, datetime

from sqlalchemy import func, select

from pdos_next.core.database import tenant_session
from pdos_next.domain.my_work import attention, project_work, run_decisions, test_start_promises
from pdos_next.domain.my_work.views import _personal, projects, run_activity

VERSION = "personal-boards/v1"
QUEUE_PAGE = 100
EMBEDDED_QUEUE_PAGE = 20
ATTENTION_QUEUES = ("decide", "receive", "verify", "external")
CLOSED_ITEM_STATUSES = frozenset({"done", "closed", "cancelled"})
# Which board each kind of row sits on; the page lays its rows out by the same table.
BOARD_OF = {
    "decide": "decide", "pai": "decide",
    "receive": "do", "task": "do", "verify": "do", "risk": "do", "test": "do",
    "external": "wait",
    # P236: work I handed in is with its recipient now, so it waits on them, not on me.
    "submitted": "wait",
}
BOARDS = ("decide", "do", "wait")
# The sidebar reminder (D341): what waits on me; my own tasks and waiting on others do not.
REMINDER_KINDS = ("decide", "receive", "verify", "pai")
# The attention queues behind those kinds; the reminder-only read (D902) reads just these.
REMINDER_QUEUES = ("decide", "receive", "verify")


def _late(due, as_of):
    """A calendar date is late from the next day on; an instant is late once it has passed."""
    if not isinstance(due, str) or len(due) < 10:
        return False
    if len(due) == 10:
        return due < as_of.date().isoformat()
    try:
        moment = datetime.fromisoformat(due)
    except ValueError:
        return False
    return (moment if moment.tzinfo else moment.replace(tzinfo=UTC)) < as_of


def _row(
    kind, identity, title, *, project=None, category=None, due=None, state=None, late=None,
    key=None,
):
    return {
        "id": f"{kind}:{identity}",
        # The id the page gives the same row; it places its rows by this list (P236).
        "key": key or f"{kind}:{identity}",
        "kind": kind,
        "title": title,
        "project": project,
        "category": category,
        "due": due,
        "late": late,
        "state": state,
    }


def _attention_rows(pages):
    rows, tasks, reviewing = [], set(), set()
    for queue, page in pages.items():
        for item in page["items"]:
            details = item.get("details") or {}
            if item["kind"] == "task" or isinstance(details.get("task_id"), str):
                task_id = str(details.get("task_id") or item["source"]["id"])
                tasks.add(task_id)
                if queue == "verify":
                    reviewing.add(task_id)
            # A proposal item opens its proposal; every other item needs its project.
            if item.get("target") != "proposal" and not item.get("project"):
                continue
            rows.append(_row(
                queue, item["id"], item["title"],
                project=(item.get("project") or {}).get("name"),
                category=(item.get("category") or {}).get("name"),
                due=item.get("due_at"), state=item.get("state"),
                key=f"attention:{item['id']}",
            ))
    return rows, tasks, reviewing


def project_view(entry):
    from pdos_next.domain.projects.cockpit.rules import delay_days, slip

    project = entry["project"]
    governance = project.get("governance") or {}
    stage, health = governance.get("current_stage") or {}, governance.get("health") or {}
    plan, update = project.get("plan") or {}, project.get("latest_status_update") or {}
    return {
        "id": project["id"],
        "name": project["name"],
        "category": entry["category"]["name"],
        "product": entry["product"]["name"],
        "owner": project.get("owner_name"),
        "status": project["status"],
        "private": project.get("visibility") != "category",
        # None means the project has not adopted a stage framework yet, not an early stage.
        "stage": stage.get("name"),
        "health": health.get("label"),
        "health_reason": health.get("reason"),
        "delay_days": delay_days(governance.get("timeline")),
        # D880: the cockpit's reading of the next node (late / on_track / done / unknown); a
        # node already finished late is "done", not counted as a delayed project.
        "delay_state": slip(governance.get("timeline"))["state"],
        "next_gate": governance.get("next_gate_name"),
        "plan_state": project.get("plan_state"),
        "forecast_finish": (plan.get("forecast") or {}).get("latest_finish"),
        "last_status_update_at": update.get("created_at"),
        "status_update_missing": bool(project.get("status_update_missing")),
        "open_items": sum(
            1 for item in entry.get("openItems", ())
            if item["status"] not in CLOSED_ITEM_STATUSES
        ),
    }


def read(engine, ctx, *, with_projects=False, include_sources=False):
    """Counts and rows for the three boards, as of one personal read snapshot.

    ``truncated`` names what may be undercounted: a queue beyond QUEUE_PAGE rows or the
    run list beyond its own limit. Callers show that instead of presenting a total.
    """
    # P1-9: fan out independent read-only queue groups concurrently across read snapshots.
    with ThreadPoolExecutor(max_workers=5) as pool:
        f_decisions = pool.submit(copy_context().run, run_decisions.read, engine, ctx)
        f_attention = pool.submit(copy_context().run, _attention_group, engine, ctx)
        f_work = pool.submit(copy_context().run, _work_group, engine, ctx)
        f_meta = pool.submit(copy_context().run, _portfolio_meta, engine, ctx)
        f_projects = pool.submit(
            copy_context().run, _portfolio_projects, engine, ctx, with_projects
        )
        futures = (f_decisions, f_attention, f_work, f_meta, f_projects)
        for fut in futures:
            err = fut.exception()
            if err is not None:
                raise err
    decisions = f_decisions.result()
    pages = f_attention.result()
    work = f_work.result()
    as_of, starts, waiting = f_meta.result()
    portfolio = f_projects.result()
    return _compose(
        ctx,
        as_of,
        pages,
        work,
        starts,
        waiting,
        portfolio,
        decisions,
        with_projects,
        include_sources=include_sources,
    )


def _attention_group(engine, ctx, queues=ATTENTION_QUEUES):
    with tenant_session(
        engine, ctx.tenant_id, actor_id=ctx.actor_id, requester_id=ctx.requester_id,
        read_snapshot=True,
    ) as session:
        _personal(session, ctx)
        return attention.read_queues(session, ctx, queues, page_size=QUEUE_PAGE)


def _work_group(engine, ctx):
    with tenant_session(
        engine, ctx.tenant_id, actor_id=ctx.actor_id, requester_id=ctx.requester_id,
        read_snapshot=True,
    ) as session:
        _personal(session, ctx)
        return {
            queue: project_work.read(session, ctx, queue, page_size=QUEUE_PAGE)
            # P253 step 3: internal commitments are retired; only the tasks queue remains.
            for queue in ("tasks",)
        }


def _portfolio_meta(engine, ctx):
    with tenant_session(
        engine, ctx.tenant_id, actor_id=ctx.actor_id, requester_id=ctx.requester_id,
        read_snapshot=True,
    ) as session:
        _personal(session, ctx)
        as_of = session.scalar(select(func.transaction_timestamp()))
        starts = test_start_promises.read(session, ctx, page_size=QUEUE_PAGE)
        waiting = run_activity(session, ctx, page_size=QUEUE_PAGE, waiting=True)
        return as_of, starts, waiting


def _portfolio_projects(engine, ctx, with_projects):
    with tenant_session(
        engine, ctx.tenant_id, actor_id=ctx.actor_id, requester_id=ctx.requester_id,
        read_snapshot=True,
    ) as session:
        _personal(session, ctx)
        return projects(
            session, ctx, page_size=QUEUE_PAGE, view="full" if with_projects else "work"
        )


def _waiting_group(engine, ctx):
    with tenant_session(
        engine, ctx.tenant_id, actor_id=ctx.actor_id, requester_id=ctx.requester_id,
        read_snapshot=True,
    ) as session:
        _personal(session, ctx)
        return run_activity(session, ctx, page_size=QUEUE_PAGE, waiting=True)


def reminder(engine, ctx):
    """Only the sidebar badge's number (D902): the reminder kinds of ``read``, nothing else.

    The badge is read on every page the person opens and again on returning to the window;
    reading the whole boards for it cost each page about a second of database work. This
    reads only the queues the reminder counts (要我决定、要我验收、要我接收 and 小Pai runs
    waiting on me) and counts them with the same row builders as ``read``, so the badge and
    the page cannot disagree. Tasks, projects, test starts and 等别人 are not read.
    """
    with ThreadPoolExecutor(max_workers=3) as pool:
        f_decisions = pool.submit(copy_context().run, run_decisions.read, engine, ctx)
        f_attention = pool.submit(
            copy_context().run, _attention_group, engine, ctx, REMINDER_QUEUES
        )
        f_waiting = pool.submit(copy_context().run, _waiting_group, engine, ctx)
        futures = (f_decisions, f_attention, f_waiting)
        for fut in futures:
            err = fut.exception()
            if err is not None:
                raise err
    decisions, pages, waiting = (fut.result() for fut in futures)
    rows, _, _ = _attention_rows(pages)
    rows += _pai_rows(decisions, waiting)
    truncated = sorted(
        [queue for queue, page in pages.items() if page["next_cursor"]]
        + (["pai"] if decisions["truncated"] or waiting["next_cursor"] else [])
    )
    return {
        "version": VERSION,
        "principal_id": str(ctx.requester_id),
        "counts": {"reminder": sum(1 for row in rows if row["kind"] in REMINDER_KINDS)},
        "truncated": truncated,
    }


def _pai_rows(decisions, waiting):
    """小Pai runs waiting on me: decisions first, then runs waiting for my reply."""
    runs = {}
    aside = {item["run_id"] for item in decisions.get("set_aside_runs", ())}
    for run in decisions["runs"]:
        # D798: an aged package and an earlier package on the same proposal are folded
        # away on the page and are not counted as waiting on me.
        if run.get("aged") or run.get("superseded_by"):
            aside.add(run["run_id"])
            continue
        subject, waiting_count = run.get("subject"), len(run["candidates"]) + len(run["questions"])
        runs.setdefault(run["run_id"], _row(
            "pai", run["run_id"],
            # D797: name the proposal or project the candidates belong to, not the prompt.
            f"{subject['title']} · {waiting_count} 项待确认" if subject and waiting_count
            else run["goal"],
            category=(run.get("category") or {}).get("name"), state="waiting_decision",
        ))
    for run in waiting["items"]:
        if run["run_id"] in aside:
            continue
        runs.setdefault(run["run_id"], _row(
            "pai", run["run_id"], run["goal"], category=run.get("categoryName"),
            state="waiting_reply",
        ))
    return list(runs.values())


def _slice_embedded_page(page, cursor_for):
    """Trim an embedded queue page to the browser's 20-row window with a valid next_cursor."""
    items = page.get("items") or ()
    if len(items) <= EMBEDDED_QUEUE_PAGE:
        return page
    visible = list(items[:EMBEDDED_QUEUE_PAGE])
    return {
        **page,
        "items": visible,
        "next_cursor": cursor_for(visible[-1]),
    }


def _compose(
    ctx,
    as_of,
    pages,
    work,
    starts,
    waiting,
    portfolio,
    decisions,
    with_projects,
    *,
    include_sources=False,
):
    rows, attention_tasks, _ = _attention_rows(pages)
    # P236 / P253 step 3: a task is one responsibility with one date, its effective due date
    # (own, else the date its assignee once promised); promises are not listed any more.
    task_ids = set()
    for item in work["tasks"]["items"]:
        task_ids.add(item["task"]["id"])
        # A task waiting on my acceptance is one responsibility, already an attention row.
        if item["task"]["state"] == "completed" or item["task"]["id"] in attention_tasks:
            continue
        due = item["task"].get("due_at")
        rows.append(_row(
            "submitted" if item["task"]["state"] == "submitted" else "task",
            item["id"], item["task"]["title"], project=item["project"]["name"],
            category=item["category"]["name"], state=item["task"]["state"],
            due=due,
            # Handed in: whether the date was kept is the recipient's review, not lateness.
            late=False if item["task"]["state"] == "submitted"
            else None,
            key=f"task:{item['id']}",
        ))
    for entry in portfolio["items"]:
        for item in entry.get("openItems", ()):
            if (
                item["owner_id"] != str(ctx.requester_id)
                or item["status"] in CLOSED_ITEM_STATUSES
                or item["id"] in task_ids
                or item["id"] in attention_tasks
            ):
                continue
            rows.append(_row(
                "task" if item["kind"] == "task" else "risk", item["id"], item["title"],
                project=entry["project"]["name"], category=entry["category"]["name"],
                due=item.get("due_date"), state=item["status"], key=f"plan:{item['id']}",
            ))
    for item in starts["items"]:
        rows.append(_row(
            "test", item["id"], f"{item['build']['name']} · 开始测试",
            project=item["project"]["name"], due=item["promise"].get("occurred_at"),
            state=item.get("timing"), late=item.get("timing") == "past_due_no_start_record",
        ))
    rows += _pai_rows(decisions, waiting)

    for row in rows:
        if row["late"] is None:
            row["late"] = _late(row["due"], as_of)
    kinds = {kind: 0 for kind in BOARD_OF}
    boards = {board: [] for board in BOARDS}
    for row in rows:
        kinds[row["kind"]] += 1
        boards[BOARD_OF[row["kind"]]].append(row)
    for items in boards.values():
        items.sort(key=lambda row: (row["due"] is None, row["due"] or "", row["id"]))
    truncated = sorted(
        [queue for queue, page in {**pages, **work}.items() if page["next_cursor"]]
        + (["test"] if starts["next_cursor"] else [])
        + (["pai"] if decisions["truncated"] or waiting["next_cursor"] else [])
        + (["projects"] if portfolio["next_cursor"] else [])
    )
    result = {
        "version": VERSION,
        "principal_id": str(ctx.requester_id),
        "as_of": as_of.isoformat(),
        "counts": {
            **{board: len(items) for board, items in boards.items()},
            "reminder": sum(kinds[kind] for kind in REMINDER_KINDS),
            "late": sum(1 for row in rows if row["late"]),
        },
        "kinds": kinds,
        "boards": boards,
        "truncated": truncated,
        "unavailable_runs": decisions["unavailable_runs"],
        # The page lists these runs' candidates; carrying them here saves it a second
        # run of the same per-category read.
        "run_decisions": decisions,
    }
    if include_sources:
        # Reuse already-fetched queues on the MyWork page so opening the page does not
        # fire 10+ duplicate HTTP reads against the same snapshot. Slice >20-item queues
        # to the browser's 20-row first-page window with a valid next_cursor so loadMore
        # continues seamlessly without a duplicate page-1 fetch.
        result["attention"] = {
            queue: _slice_embedded_page(
                page, lambda item, q=queue: attention.cursor_for_item(ctx, q, item)
            )
            for queue, page in pages.items()
        }
        result["project_work"] = {
            queue: _slice_embedded_page(page, lambda item: item["id"])
            for queue, page in work.items()
        }
        result["test_start_promises"] = _slice_embedded_page(starts, lambda item: item["id"])
        result["waiting_runs"] = waiting
        result["work_portfolio"] = portfolio
    if with_projects:
        result["projects"] = [project_view(entry) for entry in portfolio["items"]]
        result["unavailable_projects"] = portfolio["unavailable_count"]
    return result
