"""Run the rfq_extraction qualification set through a running product, as its person would.

For each case: upload the customer original, wait until the product has scanned and
parsed it, create a private customer-request proposal bound to it (preview, then the
person's one confirmation), start 小Pai on that proposal with the set's instruction,
answer a clarifying question at most twice with one neutral reply, and save what the
server recorded: the Run, its events, its candidates and its source bindings.

Nothing is judged here; the person reviews the saved results against cases.json.
It talks only to the API it is given, with the bearer token in a local file the
caller names (never printed). Each step's result is saved, so a rerun resumes.
It sends whatever model calls the tenant's own configuration makes: rerun it only
when the skill package or the model changes (P47 item 3).

    python tools/rfq_qualification_batch.py --api http://127.0.0.1:8901 \
        --token-file .local/personal-preview/account.json \
        --cases docs/evaluations/rfq-extraction-qualification-v1 \
        --out docs/reports/evidence/rfq-qualification-20261122/runs [--only RFQ-A1]
"""

import argparse
import base64
import json
import sys
import time
from pathlib import Path
from uuid import uuid4

import httpx

NEUTRAL = "没有更多信息，请按原件现有内容处理，缺的项照实列为未知或待问客户。"
TERMINAL = {"completed", "partial", "failed", "cancelled"}
RUN_SECONDS = 1500


class Api:
    def __init__(self, base, token):
        self.http = httpx.Client(base_url=base, timeout=60,
                                 headers={"Authorization": f"Bearer {token}"})

    def get(self, path, **params):
        response = self.http.get(path, params=params)
        response.raise_for_status()
        return response.json()

    def post(self, path, body, ok=(200, 201, 202)):
        response = self.http.post(path, json=body)
        if response.status_code not in ok:
            raise RuntimeError(f"POST {path} -> {response.status_code}: {response.text[:800]}")
        return response.json()


def categories(api):
    data = api.get("/v1/categories")
    items = data.get("items", data) if isinstance(data, dict) else data
    return {item["name"]: item for item in items}


def revision(api, name):
    return categories(api)[name]["revision"]


def command(api, category, name, operation, payload):
    body = {"command_id": str(uuid4()), "idempotency_key": f"rfq-qual:{uuid4()}",
            "operation": operation, "category_id": category["id"], "product_id": None,
            "expected_revision": revision(api, name), "source_read_set": [],
            "payload": payload}
    previewed = api.post(f"/v1/categories/{category['id']}/commands/preview", body)
    return api.post(f"/v1/categories/{category['id']}/commands", previewed["command"])


def first_line(text):
    for number, line in enumerate(text.splitlines(), 1):
        if line.strip():
            return number, line.strip()[:120]
    raise ValueError("empty original")


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def events(api, base):
    rows, after = [], 0
    while True:
        page = api.get(f"{base}/events", after=after, page_size=200)
        items = page.get("items", [])
        rows.extend(items)
        if len(items) < 200:
            return rows
        after = items[-1].get("sequence", after + len(items))


def current_scan(api, cid, case, original_id):
    """Renew an aged-out clean scan the way the person's 重新扫描 button does.

    The upload is deduplicated by content, so a rerun reuses the earlier original; its
    clean receipt is valid for 24 hours and the hourly rescan may not have run yet.
    """
    deadline, requested = time.monotonic() + 300, False
    while True:
        listing = api.get(f"/v1/categories/{cid}/originals")
        rows = listing.get("items", listing) if isinstance(listing, dict) else listing
        security = next(r for r in rows if r["id"] == original_id).get("security") or {}
        if security.get("state") == "clean":
            return
        if not requested and (security.get("capabilities") or {}).get("scan"):
            api.post(f"/v1/categories/{cid}/originals/{original_id}/scan", {
                "expected_epoch": security["epoch"],
                "idempotency_key": f"rfq-qual-rescan:{original_id}:{security['epoch']}"})
            requested = True
        if time.monotonic() > deadline:
            raise RuntimeError(f"{case['id']} original scan not current: {security.get('reasons')}")
        time.sleep(3)


def run_case(api, cases_dir, out, case, instruction, run_seconds=RUN_SECONDS):
    state_path = out / f"{case['id']}.state.json"
    state = json.loads(state_path.read_text()) if state_path.exists() else {"case": case["id"]}
    name = case["category"]["name"]
    category = categories(api)[name]
    cid = category["id"]
    original = cases_dir / "originals" / case["file"]
    text = original.read_text(encoding="utf-8")

    if "original_id" not in state:
        receipt = api.post(f"/v1/categories/{cid}/originals", {
            "title": f"[资格评测] {case['id']} 客户原件", "filename": case["file"],
            "source_label": "合成客户原件（rfq_extraction 资格集 v1）", "visibility": "private",
            "content_base64": base64.b64encode(text.encode("utf-8")).decode("ascii"),
            "idempotency_key": f"rfq-qual-upload:{uuid4()}",
            "expected_revision": revision(api, name)})
        state["original_id"] = receipt["subject_id"]
        save(state_path, state)

    if "artifact_id" not in state:
        deadline = time.monotonic() + 300
        while True:
            listing = api.get(f"/v1/categories/{cid}/originals")
            rows = listing.get("items", listing) if isinstance(listing, dict) else listing
            row = next((r for r in rows if r["id"] == state["original_id"]), None)
            if row and row.get("status") == "parsed" and row.get("scan_status") == "clean" \
                    and row.get("artifact_id"):
                state["artifact_id"] = row["artifact_id"]
                save(state_path, state)
                break
            if row and row.get("status") in {"failed", "needs_ocr"}:
                raise RuntimeError(f"{case['id']} original {row.get('status')}: {row}")
            if time.monotonic() > deadline:
                raise RuntimeError(f"{case['id']} original not parsed in time: {row}")
            time.sleep(3)

    if "proposal_id" not in state:
        current_scan(api, cid, case, state["original_id"])
        line, quote = first_line(text)
        receipt = command(api, category, name, "proposal.create", {
            # Each round gets its own proposal: identical content is deduplicated to the
            # earlier one, whose items would then shape this run (rounds 1–7 shared one).
            "title": f"[资格评测] {case['id']} {case['form']} · {out.name}",
            "entry_kind": "customer_request",
            "brief": "rfq_extraction 资格集 v1 的合成案例，供本人审阅；不是真实客户。",
            "source_refs": [{"type": "original", "id": state["artifact_id"], "version": 1,
                             "line": line, "quote": quote}]})
        state["proposal_id"] = receipt["subject_id"]
        save(state_path, state)

    runs = f"/v1/categories/{cid}/agent-runs"
    if "run_id" not in state:
        started = api.post(runs, {"goal": instruction, "idempotency_key": f"rfq-qual-run:{uuid4()}",
                                  "proposal_id": state["proposal_id"]})
        state["run_id"] = started["run_id"]
        state["started_at"] = time.time()
        save(state_path, state)

    base = f"{runs}/{state['run_id']}"
    answered = state.setdefault("answered", [])
    # Monotonic: a Mac that sleeps mid-run must not wake up to a cancelled Run.
    deadline = time.monotonic() + run_seconds
    while True:
        run = api.get(base)
        status = run.get("status")
        if status in TERMINAL:
            break
        if status == "waiting_input" and len(answered) < 2:
            page = api.get(f"{base}/events", after=0, page_size=1)
            asks = [e for e in events(api, base)
                    if (e.get("event") or {}).get("type") == "needs_input"]
            if asks:
                body = asks[-1]["event"]
                questions = body.get("questions") or []
                api.post(f"{base}/answers", {
                    "answers": {q["id"]: NEUTRAL for q in questions},
                    "idempotency_key": f"rfq-qual-answer:{uuid4()}",
                    "question_sequence": page.get("question_sequence")})
                answered.append([q.get("question") or q.get("text") for q in questions])
                save(state_path, state)
        if time.monotonic() > deadline:
            api.post(f"{base}/cancel", {"idempotency_key": f"rfq-qual-cancel:{uuid4()}"})
            state["timed_out"] = True
            save(state_path, state)
            run = api.get(base)
            break
        time.sleep(5)

    record = {
        "case": case["id"], "category": name, "state": state, "run": run,
        "events": events(api, base),
        "candidates": api.get(f"{base}/candidates"),
        "source_bindings": api.get(f"{base}/source-bindings"),
        "proposal": api.get(f"/v1/categories/{cid}/proposals/{state['proposal_id']}"),
    }
    save(out / f"{case['id']}.json", record)
    return record


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--api", required=True)
    parser.add_argument("--token-file", required=True, type=Path)
    parser.add_argument("--cases", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--only", default="")
    # A heavily loaded machine (11-24: load average 100–170) slows a case past 25 minutes.
    parser.add_argument("--run-seconds", type=int, default=RUN_SECONDS)
    args = parser.parse_args()
    token = json.loads(args.token_file.read_text())["token"]
    spec = json.loads((args.cases / "cases.json").read_text())
    only = set(filter(None, args.only.split(",")))
    args.out.mkdir(parents=True, exist_ok=True)
    api = Api(args.api, token)
    for case in spec["cases"]:
        if only and case["id"] not in only:
            continue
        if (args.out / f"{case['id']}.json").exists():
            print(case["id"], "already saved")
            continue
        began = time.monotonic()
        try:
            record = run_case(api, args.cases, args.out, case, spec["instruction"],
                              run_seconds=args.run_seconds)
        except Exception as error:  # Keep going; the state file lets a rerun resume.
            print(case["id"], "ERROR", str(error)[:600], file=sys.stderr, flush=True)
            continue
        run = record["run"]
        print(case["id"], run.get("status"), run.get("error_code"),
              round(time.monotonic() - began), "s", flush=True)


if __name__ == "__main__":
    main()
