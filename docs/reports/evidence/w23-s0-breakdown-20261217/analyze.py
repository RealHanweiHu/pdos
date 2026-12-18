"""Derive S0 tables locally. No connection to services or application imports."""

import json
from collections import defaultdict
from pathlib import Path
from statistics import median

here = Path(__file__).resolve().parent


def read(name):
    return [json.loads(line) for line in (here / (name + ".jsonl")).read_text().splitlines()]


def stats(v):
    x = sorted(v)
    if not x:
        return None
    return [round(median(x), 4), round(x[round(0.95 * (len(x) - 1))], 4)]


def summary(rows):
    return {k: stats([r[k] for r in rows]) for k in rows[0]}


def ms(a, b):
    return (b - a) / 1000


def spans(r, act, name="", low=0, high=float("inf")):
    return [
        (s, e)
        for aid, n, s, e in r["spans"]
        if aid == act
        and (n.startswith(name) if name.endswith(":") else n == name)
        and low <= s < high
    ]


def cost(ss):
    return sum(ms(*pair) for pair in ss)


def segments(rows):
    data = []
    for r in rows:
        ev = defaultdict(list)
        for name, t in r["events"]:
            ev[name].append(t)
        for i, act in enumerate(r["activities"][2:5:2]):
            aid = act["id"]
            assert act["kind"] == "xiaopai.model"
            a, b, d = [ev[k][i] for k in ("model_started", "egress_checked", "context_observed")]
            ((t, u),) = spans(r, aid, "turn")
            assert a < b < t <= u < d
            line = {}
            for key, lo, hi in (("A", a, b), ("B", b, t), ("C", u, d)):
                line[key] = dict(wall=ms(lo, hi))
                for name, k in (("scope:", "scope"), ("_shared_authority", "auth"), ("tx", "tx")):
                    ss = spans(r, aid, name, lo, hi)
                    line[key][k] = len(ss)
                    if k == "auth":
                        line[key]["auth_ms"] = cost(ss)
            line["total"] = {k: sum(part[k] for part in line.values()) for k in line["A"]}
            assert abs(line["total"]["wall"] - (ms(a, d) - ms(t, u))) < 1e-6
            assert len(spans(r, aid, "_recheck_dispatch", b, t)) == 1
            line["other"] = dict(
                turn=ms(t, u),
                recheck=cost(spans(r, aid, "_recheck_dispatch")),
                route=cost(spans(r, aid, "route_for")),
                guard=cost(spans(r, aid, "context_guard")),
                record_call=cost(spans(r, aid, "record_call")),
                pre=ms(act["started"], a),
                post=ms(d, act["end"]),
                combined_tail=ms(b, d) - ms(t, u),
            )
            data.append(line)
    return data


def table_b(rows):
    data = segments(rows)
    return {
        name: {key: summary([line[key] for line in subset]) for key in data[0]}
        for name, subset in [("both", data), ("first", data[::2]), ("second", data[1::2])]
    }


def save(key, value):
    s = json.dumps(value, indent=2, ensure_ascii=False)
    (here / (key + ".json")).write_text(s + "\n")
    print(key, json.dumps(value, ensure_ascii=False))


def routes(rows):
    values = defaultdict(list)
    charges = []
    for r in rows:
        for i, act in enumerate(r["activities"]):
            aid = act["id"]
            found = spans(r, aid, "route_for")
            assert len(found) == {2: 2, 3: 1, 4: 2}.get(i, 0)
            for j, (lo, hi) in enumerate(found):

                def inside(name, r=r, aid=aid, lo=lo, hi=hi):
                    return spans(r, aid, name, lo, hi)

                position = "tools" if i == 3 else "dispatch" if j else "initial"
                if i != 3:
                    (check,) = spans(r, aid, "_recheck_dispatch")
                    assert (check[0] <= lo < hi <= check[1]) == (j == 1)
                (lock,) = inside("config_lock")
                (cfg,) = inside("route")
                currents, resolve = inside("current_secret"), inside("resolve")
                assert len(currents) == 2 and len(resolve) == 1
                assert cfg[0] < lock[0] <= currents[0][0] < resolve[0][0] < currents[1][0] <= cfg[1]
                cold = inside("kms_lookup")
                line = dict(
                    route=ms(lo, hi),
                    auth=cost(inside("_shared_authority")),
                    after_lock_to_route_return=ms(lock[0], cfg[1]),
                    current_x2=cost(currents),
                    resolve=cost(resolve),
                    secrets=cost(currents + resolve),
                    misses=len(cold),
                    cold=cost(cold),
                )
                values[position].append(line)
                values["cold" if cold else "warm"].append(line)
                if i != 3:
                    values["models"].append(line)
                    values["model_cold" if cold else "model_warm"].append(line)
                    for t in cold:
                        values["lookup"].append(dict(ms=ms(*t)))
            if i in (2, 4):
                charges.append({k: sum(v[k] for v in values["models"][-2:]) for k in line})
    data = segments(rows)
    for line, details in zip(charges, data, strict=True):
        assert abs(line["route"] - details["other"]["route"]) < 1e-6
        line["pct"] = 100 * line["route"] / details["total"]["wall"]
    result = {k: dict(n=len(v), **summary(v)) for k, v in values.items()}
    result["per_turn"] = summary(charges)
    result["share_pct"] = round(
        100 * sum(line["route"] for line in charges) / sum(part["total"]["wall"] for part in data),
        4,
    )
    return result


def nodes(rows):
    counts = defaultdict(list)
    parts = []
    by_name = defaultdict(list)
    openings = []
    for r in rows:
        for i, act in enumerate(r["activities"]):
            aid = act["id"]
            label = ["open", "prepare_context", "model1", "tools", "model2", "verify", "finalize"][
                i
            ]
            assert act["attempt"] == 1
            node = r["nodes"][i - 1] if i else None
            q = ms(act["scheduled"], act["started"])
            line = dict(
                activity=ms(act["started"], act["end"]),
                schedule=q,
                tx=len(spans(r, aid, "tx")),
                scope=len(spans(r, aid, "scope:")),
                auth=len(spans(r, aid, "_shared_authority")),
                non_pool=len(spans(r, aid, "non_pool_begin")),
            )
            if node:
                assert node["attempt"] == 1 and abs(node["queued_ms"] - q) <= 0.51
                line.update({k: node[k] for k in ("duration_ms", "queued_ms", "lease_ms")})
            else:
                line["body"] = cost(spans(r, aid, "_open"))
            counts[label].append(line)
            if i in (2, 4):
                counts["model"].append(line)
            for key, n, s, e in r["spans"]:
                if key == aid and (
                    n.startswith("scope:")
                    or n
                    in (
                        "scope",
                        "context_guard",
                        "record_call",
                        "_shared_authority",
                        "restore_loaded",
                    )
                ):
                    by_name[label + " " + n].append(ms(s, e))
        a, b = r["activities"][:2]
        start, end = [dict(r["events"])[k] for k in ("accepted", "context_projected")]
        assert start < a["started"] < a["end"] < b["started"] < end < b["end"]
        total = ms(start, end)
        o = ms(a["started"], a["end"])
        p = ms(b["started"], end)
        other = total - o - p
        openings.append(
            dict(
                open=o,
                prepare=p,
                other=other,
                total=total,
                open_pct=100 * o / total,
                prepare_pct=100 * p / total,
                other_pct=100 * other / total,
                before_open=ms(start, a["started"]),
                between=ms(a["end"], b["started"]),
            )
        )
        fixed = sum(line["total"]["wall"] for line in segments([r]))
        parts.append(
            dict(
                fixed=fixed,
                unattrib=r["time"]["unattributed_ms"],
                rest=r["time"]["unattributed_ms"] - fixed,
                e2e=ms(r["start"], r["end"]),
            )
        )
    return {
        "nodes": {k: summary(v) for k, v in counts.items()},
        "opening": summary(openings),
        "run": summary(parts),
        "by_caller": {k: [len(v), *stats(v)] for k, v in by_name.items()},
    }


def load_data(rows):
    sizes = sorted({r["size"] for r in rows})
    result = {}
    for size in sizes:
        sample = [r for r in rows if r["size"] == size]
        batches = sorted({r["batch"] for r in sample})
        ac = [a for r in sample for a in r["activities"]]
        ns = [n for r in sample for n in r["nodes"]]
        assert len(sample) == size * 3 and len(batches) == 3
        assert len(ac) == 7 * len(sample) and len(ns) == 6 * len(sample)
        assert all(a["attempt"] == 1 for a in ac)
        assert all(n["attempt"] == 1 and n["outcome"] == "completed" for n in ns)
        assert all(
            abs(n["queued_ms"] - ms(a["scheduled"], a["started"])) <= 0.51
            for r in sample
            for n, a in zip(r["nodes"], r["activities"][1:], strict=True)
        )
        raw = [s for r in sample for s in r["spans"]]
        turns = [ms(s, e) for key, name, s, e in raw if name == "turn"]
        assert len(turns) == 2 * len(sample) and min(turns) >= 5000
        batch_data = []
        for batch in batches:
            group = [r for r in sample if r["batch"] == batch]
            assert len(group) == size
            start = min(r["start"] for r in group)
            batch_data.append(
                dict(
                    start_spread=ms(start, max(r["start"] for r in group)),
                    all_complete=ms(start, max(r["end"] for r in group)),
                    queue=stats([n["queued_ms"] for r in group for n in r["nodes"]]),
                    e2e=stats([ms(r["start"], r["end"]) for r in group]),
                )
            )

        def q(a):
            return ms(a["scheduled"], a["started"])

        def samples(name, raw=raw):
            return [ms(s, e) for key, n, s, e in raw if n == name]

        pool, blocked = samples("pool"), samples("blocking_get")
        assert len(pool) == len([n for key, n, s, e in raw if n.startswith("out:")])
        result[size] = dict(
            n=len(sample),
            nodes=len(ns),
            activities=len(ac),
            turn=stats(turns),
            e2e=stats([ms(r["start"], r["end"]) for r in sample]),
            submit=stats([ms(r["start"], r["sent"]) for r in sample]),
            queued=stats([n["queued_ms"] for n in ns]),
            lease=stats([n["lease_ms"] for n in ns]),
            schedule=stats([q(a) for a in ac]),
            graph_schedule=stats([q(a) for r in sample for a in r["activities"][1:]]),
            by_activity={
                name: stats([q(a) for a in ac if a["kind"] == name])
                for name in sorted({a["kind"] for a in ac})
            },
            by_position=[stats([q(r["activities"][i]) for r in sample]) for i in range(7)],
            run_queued=stats([r["time"]["queue_ms"] for r in sample]),
            sum_schedule=stats([sum(map(q, r["activities"])) for r in sample]),
            fixed=stats([x["total"]["wall"] for x in segments(sample)]),
            end_minus_wait=stats(
                [ms(r["start"], r["end"]) - sum(map(q, r["activities"])) for r in sample]
            ),
            pool_n=len(pool),
            pool=stats(pool),
            pool_max=max(pool),
            blocked_n=len(blocked),
            blocked=stats(blocked),
            blocked_per_acquire=stats([0] * (len(pool) - len(blocked)) + blocked),
            peak=max(int(n[4:]) for k, n, s, e in raw if n.startswith("out:")),
            batches=batch_data,
        )
    return result


def estimates(rows, kms):
    def finish_cost(r):
        verify, final = r["activities"][-2:]
        node = r["nodes"][-1]
        return ms(verify["end"], final["end"]) - node["duration_ms"] + node["lease_ms"]

    def removed_turn(r):
        return ms(r["activities"][2]["started"], r["activities"][4]["started"])

    def times(rs, name):
        return stats([ms(s, e) for r in rs for a, n, s, e in r["spans"] if n == name])

    return {
        "current": times(rows, "scope:scope_loader.current"),
        "final_boundary": stats(list(map(finish_cost, rows))),
        "first_model_to_second": stats(list(map(removed_turn, rows))),
        "outside_tool": stats([removed_turn(r) - r["time"]["tool_ms"] for r in rows]),
        "kms_prepare": {
            name: times(kms, name)
            for name in (
                "context_preferences",
                "frozen_catalog",
                "frozen_notes",
                "frozen_scope",
                "mount_context",
                "scope:host.skill_context",
            )
        },
    }


if __name__ == "__main__":
    rows, load, slots, kms = map(read, ("two", "load", "slots8", "kms"))
    assert list(map(len, (rows, load, slots, kms))) == [10, 39, 24, 6]
    for r in rows + load + slots + kms:
        assert r["turns"] == 2 and r["size"] <= 8
        assert [a["kind"] for a in r["activities"]] == ["open_xiaopai_graph_run"] + [
            "xiaopai." + n["node"] for n in r["nodes"]
        ]
        assert all(a["attempt"] == 1 for a in r["activities"])
        assert all(n["outcome"] == "completed" for n in r["nodes"])
        assert sum(n == "turn" for _, n, _, _ in r["spans"]) == 2
        assert sum(n == "route_for" for _, n, _, _ in r["spans"]) == 5
    save("B", table_b(rows))
    save("C", routes(rows))
    save("C_kms", routes(kms))
    save("D", nodes(rows))
    save("E", load_data(load))
    save("E_slots8", load_data(slots))
    save("estimates", estimates(rows, kms))
