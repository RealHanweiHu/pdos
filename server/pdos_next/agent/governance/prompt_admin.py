"""Local code review workflow for prompt drafts, activation and rollback."""

import difflib
import fcntl
import hashlib
import json
import os
import tempfile
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from pdos_next.agent.kernel.prompts import PromptCatalog, validate_version


def _load(directory):
    return json.loads((Path(directory) / "registry.json").read_text())


@contextmanager
def _locked(directory):
    with (Path(directory) / ".registry.lock").open("a+") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(stream, fcntl.LOCK_UN)


def _write(directory, data):
    directory = Path(directory)
    active = PromptCatalog(directory, data=data).active
    content = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    descriptor, temporary = tempfile.mkstemp(prefix=".registry-", suffix=".json", dir=directory)
    try:
        with os.fdopen(descriptor, "w") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, directory / "registry.json")
    except Exception:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
        raise
    return active


def _entry(data, version):
    return next((item for item in data["versions"] if item["version"] == version), None)


def create_draft(directory, version, *, source):
    validate_version(version)
    directory = Path(directory)
    with _locked(directory):
        data = _load(directory)
        if _entry(data, version) is not None:
            raise ValueError("Prompt version already exists")
        original = PromptCatalog(directory).version(source)
        source_entry = _entry(data, source)
        path = (directory / "versions" / f"{version}.md").resolve()
        if not path.is_relative_to((directory / "versions").resolve()):
            raise ValueError("Draft path must stay inside the package")
        path.parent.mkdir(parents=True, exist_ok=True)
        draft_entry = {
            "version": version,
            "file": f"versions/{version}.md",
            "digest": original.digest,
            "status": "draft",
            "created_at": datetime.now(UTC).date().isoformat(),
        }
        if source_entry and "capabilities" in source_entry:
            draft_entry["capabilities"] = dict(source_entry["capabilities"])
        data["versions"].append(draft_entry)
        created = False
        try:
            with path.open("x") as stream:
                created = True
                stream.write(original.content)
            candidate = PromptCatalog(directory, data=data).version(version)
            _write(directory, data)
        except Exception:
            if created:
                path.unlink(missing_ok=True)
            raise
        return candidate


def register_draft(directory, version):
    directory = Path(directory)
    with _locked(directory):
        data = _load(directory)
        entry = _entry(data, version)
        if entry is None or entry["status"] != "draft":
            raise ValueError("Only an editable draft can be registered")
        content = (directory / entry["file"]).read_text()
        if not content.strip():
            raise ValueError("A prompt cannot be empty")
        entry["digest"] = hashlib.sha256(content.encode()).hexdigest()
        candidate = PromptCatalog(directory, data=data).version(version)
        _write(directory, data)
        return candidate


def diff(directory, baseline, candidate):
    catalog = PromptCatalog(directory)
    before, after = catalog.version(baseline), catalog.version(candidate)
    return "".join(difflib.unified_diff(
        before.content.splitlines(keepends=True),
        after.content.splitlines(keepends=True),
        fromfile=f"{before.key}@{before.version}",
        tofile=f"{after.key}@{after.version}",
    ))


def assert_evaluation_current(report, source_root=None, *, current_hashes=None):
    hashes = report.get("inputs", {}).get("source_sha256")
    if not isinstance(hashes, dict) or not hashes:
        raise ValueError("Evaluation has no source fingerprint")
    if current_hashes is not None:
        if current_hashes != hashes:
            raise ValueError("Evaluation source fingerprint is stale")
        return
    if source_root is None:
        raise ValueError("A source root or complete current manifest is required")
    source_root = Path(source_root).resolve()
    for relative, expected in hashes.items():
        path = (source_root / relative).resolve()
        if (
            not isinstance(relative, str)
            or Path(relative).is_absolute()
            or not path.is_relative_to(source_root)
            or not path.is_file()
            or not isinstance(expected, str)
            or hashlib.sha256(path.read_bytes()).hexdigest() != expected
        ):
            raise ValueError("Evaluation source fingerprint is stale")


def _digest(value):
    return hashlib.sha256(json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
    ).encode()).hexdigest()


def real_model_verdict(quality, current, candidate):
    """What a same-question real-model A/B says about exactly this prompt change (P195).

    The report is optional. When one is given it must be a complete rule-scored
    run whose baseline arm ran the active prompt and exactly one other arm ran this
    candidate; the candidate is refused when that arm was found worse. Only prompt
    text is matched: skills, model and code stay bound by the offline control report.
    """
    arms = quality.get("arms") if isinstance(quality, dict) else None
    if (
        not isinstance(arms, dict)
        or quality.get("schema") != "xiaopai-prompt-ab-real/v1"
        or quality.get("quality_status") != "rule_scored"
        or quality.get("complete") is not True
    ):
        raise ValueError("The real-model comparison is not a complete rule-scored report")

    def ran(arm, prompt):
        identity = (arm or {}).get("identity") or {}
        return (identity.get("prompt_version"), identity.get("prompt_digest")) == (
            prompt.version, prompt.digest)

    baseline = quality.get("baseline")
    if not ran(arms.get(baseline), current):
        raise ValueError("The real-model comparison's baseline is not the active prompt")
    tried = [name for name, arm in arms.items() if name != baseline and ran(arm, candidate)]
    if len(tried) != 1:
        raise ValueError("The real-model comparison did not run this candidate")
    verdict = ((quality.get("comparisons") or {}).get(tried[0]) or {}).get("verdict")
    if verdict not in {"candidate_better", "candidate_worse", "mixed",
                       "no_consistent_difference"}:
        raise ValueError("The real-model comparison has no verdict for this candidate")
    if verdict == "candidate_worse":
        raise ValueError("The real-model comparison found the candidate worse")
    return verdict


def semantic_verdict(semantic, current, candidate, *, quality):
    """Verify a position-debiased LLM-as-a-Judge report bound to ``quality`` (P1-3b).

    Semantic scoring complements rule scoring and never overrides a rule failure.
    It must match the exact ``ab.json`` digest, active baseline and candidate prompt;
    a candidate judged semantically worse is refused.
    """
    arms = semantic.get("arms") if isinstance(semantic, dict) else None
    if (
        not isinstance(arms, dict)
        or semantic.get("schema") != "xiaopai-prompt-ab-semantic/v1"
        or semantic.get("quality_status") != "semantic_scored"
        or semantic.get("complete") is not True
    ):
        raise ValueError("The semantic evaluation is not a complete semantic_scored report")
    if semantic.get("ab_evaluation_digest") != _digest(quality):
        raise ValueError("The semantic evaluation does not match this rule-scored comparison")
    judge_model = semantic.get("judge_model")
    rubric_digest = ((semantic.get("rubric") or {}).get("sha256"))
    if (
        not isinstance(judge_model, str)
        or not judge_model.strip()
        or not isinstance(rubric_digest, str)
        or len(rubric_digest) != 64
    ):
        raise ValueError("The semantic evaluation is missing judge model or rubric fingerprint")

    def ran(arm, prompt):
        identity = (arm or {}).get("identity") or {}
        return (identity.get("prompt_version"), identity.get("prompt_digest")) == (
            prompt.version, prompt.digest)

    baseline = semantic.get("baseline")
    if not ran(arms.get(baseline), current):
        raise ValueError("The semantic evaluation's baseline is not the active prompt")
    tried = [name for name, arm in arms.items() if name != baseline and ran(arm, candidate)]
    if len(tried) != 1:
        raise ValueError("The semantic evaluation did not score this candidate")
    verdict = ((semantic.get("comparisons") or {}).get(tried[0]) or {}).get("verdict")
    if verdict not in {"candidate_better", "candidate_worse", "mixed",
                       "no_consistent_difference"}:
        raise ValueError("The semantic evaluation has no verdict for this candidate")
    if verdict == "candidate_worse":
        raise ValueError("The semantic evaluation found the candidate worse")
    return verdict, judge_model.strip(), rubric_digest


def activate(
    directory, version, *, expected_active, evaluation, reviewer, current_sources,
    quality=None, semantic=None,
):
    if not reviewer or not reviewer.strip():
        raise ValueError("A named code reviewer is required")
    directory = Path(directory)
    with _locked(directory):
        data = _load(directory)
        if data["active"] != expected_active:
            raise ValueError("Active prompt changed; reread before activation")
        catalog = PromptCatalog(directory)
        current = catalog.active
        candidate_entry = _entry(data, version)
        if candidate_entry is None or candidate_entry["status"] not in {"draft", "published"}:
            raise ValueError("Only a draft or previously published prompt can be activated")
        candidate = catalog.version(version)
        from pdos_next.agent.domain_bindings.skill_catalog import SkillCatalog

        index = SkillCatalog().index
        _, current_identity = current.compose(index)
        _, candidate_identity = candidate.compose(index)
        baseline = evaluation.get("baseline", {})
        if (
            evaluation.get("schema") != "xiaopai-prompt-ab/v1"
            or evaluation.get("control_status") != "passed"
            or baseline.get("key") != current.key
            or baseline.get("version") != current.version
            or baseline.get("content_digest") != current.digest
            or baseline.get("system_digest") != current_identity["system_digest"]
            or evaluation.get("candidate", {}).get("version") != version
            or evaluation.get("candidate", {}).get("content_digest") != candidate.digest
            or evaluation.get("candidate", {}).get("system_digest")
            != candidate_identity["system_digest"]
        ):
            raise ValueError("Activation requires a passing evaluation of this exact prompt")
        assert_evaluation_current(
            evaluation,
            current_hashes=current_sources() if callable(current_sources) else current_sources,
        )
        if semantic is not None and quality is None:
            raise ValueError(
                "Semantic evaluation requires the matching rule-scored real-model comparison"
            )
        measured = {}
        if quality is not None:
            measured = {
                "quality_status": "rule_scored",
                "quality_verdict": real_model_verdict(quality, current, candidate),
                "quality_evaluation_digest": _digest(quality),
            }
            if semantic is not None:
                sem_verdict, judge_model, rubric_digest = semantic_verdict(
                    semantic, current, candidate, quality=quality,
                )
                measured.update({
                    "quality_status": "rule_and_semantic_scored",
                    "semantic_verdict": sem_verdict,
                    "semantic_evaluation_digest": _digest(semantic),
                    "semantic_judge_model": judge_model,
                    "semantic_rubric_digest": rubric_digest,
                })
        previous = data["active"]
        _entry(data, previous)["status"] = "published"
        candidate_entry["status"] = "active"
        data["active"] = version
        data["history"].append({
            "kind": "activate",
            "version": version,
            "previous": previous,
            "at": datetime.now(UTC).isoformat(),
            "reviewer": reviewer.strip(),
            "quality_status": evaluation.get("quality_status", "not_scored"),
            "evaluation_digest": _digest(evaluation),
            **measured,
        })
        return _write(directory, data)


def rollback(directory, version, *, expected_active, reviewer, reason):
    if not reviewer or not reviewer.strip() or not reason or not reason.strip():
        raise ValueError("Rollback requires a named reviewer and reason")
    directory = Path(directory)
    with _locked(directory):
        data = _load(directory)
        if data["active"] != expected_active:
            raise ValueError("Active prompt changed; reread before rollback")
        catalog = PromptCatalog(directory)
        current = catalog.active
        if current.version != expected_active:
            raise ValueError("Active prompt changed; reread before rollback")
        target_entry = _entry(data, version)
        historical = any(
            version in {item.get("version"), item.get("previous")}
            for item in data["history"]
            if isinstance(item, dict)
        )
        if target_entry is None or target_entry["status"] != "published" or not historical:
            raise ValueError("Rollback target must be a previously active published prompt")
        catalog.version(version)
        previous = data["active"]
        _entry(data, previous)["status"] = "published"
        target_entry["status"] = "active"
        data["active"] = version
        data["history"].append({
            "kind": "rollback",
            "version": version,
            "previous": previous,
            "at": datetime.now(UTC).isoformat(),
            "reviewer": reviewer.strip(),
            "reason": reason.strip(),
        })
        return _write(directory, data)
