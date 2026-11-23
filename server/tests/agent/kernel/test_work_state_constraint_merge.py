"""D632: the same words said in several turns stay one constraint (no database)."""

from pdos_next.agent.session.work_state import constraint_key, merge_constraints


def item(identity, text, origin=None, run_id="r1"):
    value = {"id": identity, "run_id": run_id, "text": text}
    if origin:
        value["origin"] = origin
    return value


def test_repeated_acknowledgement_is_kept_once_and_reported():
    existing = [item("a", "知道就行", run_id="r1")]
    accepted = [item("b", "知道就行。", run_id="r2"), item("c", " 知道就行 ", run_id="r3"),
                item("d", "先不用做别的，知道就行", run_id="r3")]
    kept, repeated = merge_constraints(existing, accepted)
    assert [value["id"] for value in kept] == ["a", "d"]
    assert repeated == [{"reason": "duplicate_constraint", "id": "b"},
                        {"reason": "duplicate_constraint", "id": "c"}]


def test_reproposing_the_same_identity_is_not_a_repeat():
    existing = [item("a", "每项末尾标 [ME]")]
    kept, repeated = merge_constraints(existing, [item("a", "每项末尾标 [ME]")])
    assert kept == existing and repeated == []


def test_existing_pile_up_collapses_and_the_owners_copy_wins():
    existing = [item("a", "只看 B2 版本"), item("b", "只看 B2 版本", run_id="r2"),
                item("h", "只看B2版本", origin="human"), item("c", "只看 B2 版本！", run_id="r4")]
    kept, repeated = merge_constraints(existing, [])
    # Inner spacing still differs ("B2版本" vs "B2 版本"), so the owner's copy stays apart.
    assert [value["id"] for value in kept] == ["a", "h"] and repeated == []
    kept, _ = merge_constraints([item("a", "按欧标"), item("h", "按欧标", origin="human")], [])
    assert kept == [item("h", "按欧标", origin="human")]


def test_key_ignores_whitespace_and_edge_punctuation_only():
    assert constraint_key("  知道就行。 ") == constraint_key("知道就行") == "知道就行"
    assert constraint_key("不要\n用  Excel") == "不要 用 Excel"
    assert constraint_key("标注 [ME]") != constraint_key("标注 [EE]")


def test_wording_identities_cover_earlier_turns_and_edge_punctuation():
    from uuid import NAMESPACE_URL, uuid5

    from pdos_next.agent.session.work_state import wording_identities

    def identity(run, quote):
        return str(uuid5(NAMESPACE_URL, f"pdos-constraint:{run}:{quote}"))

    goals = {"r1": "样机今天寄到实验室了，知道就行。", "r2": "知道就行", "r3": "先列清单"}
    found = wording_identities(goals, "知道就行")
    assert {identity("r1", "知道就行"), identity("r1", "知道就行。"),
            identity("r1", "，知道就行。"), identity("r2", "知道就行")} <= found
    assert not any(value == identity("r3", "知道就行") for value in found)
    assert wording_identities(goals, "。") == set()
