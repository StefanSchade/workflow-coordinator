"""WI-WFC-EVIDENCE-RECOVERY-S3-001: restart-stable failed-gate context.

The repair Hop used to learn which evidence gate failed from a process-local
variable in ``operator.run_serial_hops`` (L3): real, but lost across a
restart, since nothing Python-local survives one. This slice sources the
same context from the durable Hop journal R-2 already writes, through
``hop_journal.last_completed_evidence_observations``
(``operator._restart_stable_failed_gate_context``). Plan section 5.4.

What is proven here, in order:

* The end-to-end case the task exists for: a Run interrupted between a
  failed-gate Hop and its repair gets exactly the same context an
  uninterrupted Run already built in one process -- because both now read
  it from the same durable source, not because a value survived a restart
  it never could.
* The fail-closed boundary: a Hop that genuinely reached acceptance owns a
  journal that must be able to name its own last completed evidence
  attempt; one that cannot (a corrupt record, a truncated attempt, a
  record naming a different Hop or Run) is refused rather than silently
  read as empty.
* The two cases that are *not* failures, so this slice changes no existing
  Run's behaviour: no Hop has run yet, and a Hop charged
  ``uncertain_dispatch`` (it never reached acceptance, so R-2's own O8
  guarantee is that the journal owes it no record at all) or a Run whose
  last Hop predates this Commission and never journaled anything ("a v1 Run
  without a journal").

Nothing here changes a route, a verdict or ``run.json``'s own reduction;
only where the repair Hop's prompt context comes from.
"""

from __future__ import annotations

import base64
import json
import re
import subprocess
from dataclasses import replace
from pathlib import Path

import pytest

from workflow_coordinator.adapter import AgentExecutionOutcome
from workflow_coordinator.hop_journal import HopIdentity, HopJournalWriter, hop_journal_path
from workflow_coordinator.model import UntrustedDiagnosticCapture, WorkflowRole
from workflow_coordinator.operator import (
    OperatorPreflightError,
    _restart_stable_failed_gate_context,
    run_serial_hops,
)
from workflow_coordinator.prompt import PromptComponent, load_agent_operating_contract
from workflow_coordinator.reducer import extend_hop_budget
from workflow_coordinator.slice4 import register_checkout
from tests.support import charge_hop, phase, prepared_evidence, profile, route, run_for, simulated_observation


def git(repository: Path, *args: str) -> str:
    return subprocess.run(
        ("git", "-C", str(repository), *args), text=True, capture_output=True, check=True,
    ).stdout.strip()


def _init_repository(repo: Path) -> None:
    subprocess.run(("git", "init", str(repo)), check=True, capture_output=True)
    subprocess.run(("git", "-C", str(repo), "config", "user.email", "fixture@example.invalid"), check=True)
    subprocess.run(("git", "-C", str(repo), "config", "user.name", "Fixture"), check=True)
    (repo / "PROOF.md").write_text("before\n")
    subprocess.run(("git", "-C", str(repo), "add", "PROOF.md"), check=True)
    subprocess.run(("git", "-C", str(repo), "commit", "-m", "docs: baseline"), check=True, capture_output=True)


def _components(baseline: str) -> dict[str, PromptComponent]:
    return {
        "worker": PromptComponent("worker", "worker", baseline, "worker"),
        "testing": PromptComponent("testing", "testing", baseline, "testing"),
    }


def _gated_profile():
    """A review-less, self-looping Worker phase whose evidence failure is a
    Coordinator-reserved bounded correction (section 5.5) -- the shape the
    repair Hop this slice fixes context for actually runs in. Built on
    ``tests.support.profile``'s default ``schema_version=2`` (``v1``-shaped,
    non-convergence), so the restart-equivalence test below doubles as the
    v1-compatibility proof the task asks for."""

    work = replace(
        phase({"done": route("complete"), "retry": route("goto", "work")}),
        authorized_scope=("PROOF.md",), evidence=("check",), evidence_failure_route="retry",
    )
    return profile({"work": work})


class _CommittingAdapter:
    """One trusted commit per Hop. Always requests ``done``; the
    Coordinator's own mechanical evidence-failure substitution is what picks
    ``retry`` instead -- the agent never selects the reserved route itself
    (section 5.5)."""

    def __init__(self, repository: Path):
        self.repository = repository
        self.requests: list = []

    def execute(self, request):
        self.requests.append(request)
        self.repository.joinpath("PROOF.md").write_text(f"hop {len(self.requests)}\n")
        envelope = {
            "schema_version": 1,
            "run_id": request.invocation.run_id,
            "hop_id": request.invocation.hop_id,
            "invocation_id": request.invocation.invocation_id,
            "result": {
                "schema_version": 1, "status": "completed", "requested_route": "done",
                "scope_changed": False, "requires_human": False, "escalation": None,
                "findings": [], "claimed_commits": [],
                "commit_intent": {
                    "paths": ["PROOF.md"],
                    "subject": f"docs(workflow): WI-1 {request.invocation.hop_id} fixture",
                },
                "evidence_refs": [], "summary": f"hop {len(self.requests)}",
            },
        }
        return AgentExecutionOutcome(json.dumps(envelope), 0, False, "", "")


#: What a failing gate printed, as the evidence runner would have captured it
#: (HED slice 1): the bounded untrusted tail that rides on the journal record.
_CAPTURE = UntrustedDiagnosticCapture(
    stdout_tail_base64=base64.b64encode(b"FAILED tests/test_x.py::test_y - assert 1 == 2\n").decode(),
    stdout_tail_truncated=False,
    stderr_tail_base64=base64.b64encode(b"warning: noisy\n").decode(),
    stderr_tail_truncated=False,
)


class _ScriptedEvidenceRunner:
    """A deterministic pass/fail sequence for the one ``check`` command. A
    non-passing Observation carries ``capture``, as the real runner attaches
    its bounded untrusted tail to every non-pass that drained a stream."""

    def __init__(self, statuses: list[str], capture: UntrustedDiagnosticCapture | None = None):
        self.statuses = list(statuses)
        self.capture = capture

    def observe(self, command):
        status = self.statuses.pop(0)
        observation = simulated_observation(command, status=status, summary=f"evidence {status}")
        return observation if status == "pass" else replace(observation, untrusted_diagnostic=self.capture)


def _trusted_evidence_lines(prompt: str) -> list[str]:
    context = prompt.split("[context]\n", 1)[1].split("\n\n[result_output_contract]", 1)[0]
    return [line for line in context.splitlines() if line.startswith("trusted_evidence=")]


def _diagnostic_block(prompt: str) -> str | None:
    """The untrusted block of ``prompt`` with its one fresh invocation id
    masked, or ``None``."""

    if "[context]\nuntrusted_evidence_diagnostic=" not in prompt:
        return None
    start = prompt.index("[context]\nuntrusted_evidence_diagnostic=") + len("[context]\n")
    invocation_id = re.search(r"^invocation_id=(INV-[0-9a-f]{32})$", prompt, re.MULTILINE).group(1)
    end_marker = f"END-UNTRUSTED-OUTPUT {invocation_id} stderr"
    return prompt[start:prompt.index(end_marker, start) + len(end_marker)].replace(invocation_id, "INV")


def _run_hop_dispatching_context(
    tmp_path: Path, *, repo_name: str, state_name: str, in_one_call: bool,
) -> list[str]:
    """The repair Hop's own ``trusted_evidence=`` prompt lines (see
    ``_run_hop_dispatching_prompt``)."""

    return _trusted_evidence_lines(_run_hop_dispatching_prompt(
        tmp_path, repo_name=repo_name, state_name=state_name, in_one_call=in_one_call,
    ))


def _run_hop_dispatching_prompt(
    tmp_path: Path, *, repo_name: str, state_name: str, in_one_call: bool,
    capture: UntrustedDiagnosticCapture | None = None,
) -> str:
    """Drive the failed-gate Hop and its repair, either in one call (an
    uninterrupted Run) or across two independent calls separated by a
    budget extension (a restart between the two). Returns the repair Hop's
    whole prompt."""

    workflow = _gated_profile()
    repo = tmp_path / repo_name
    _init_repository(repo)
    head = git(repo, "rev-parse", "HEAD")
    state = tmp_path / state_name
    association = register_checkout(state, repo)
    components = _components(head)
    common = dict(
        agent_operating_contract=load_agent_operating_contract(), task_payload="fixture",
        governing={}, timeout_seconds=1, personas={WorkflowRole.WORKER: "fixture worker"},
        executable="local", evidence_commands=prepared_evidence(repo, ("check",)),
    )

    if in_one_call:
        run = replace(run_for(workflow, budget=2), current_head=head, baseline_head=head)
        adapter = _CommittingAdapter(repo)
        run_serial_hops(
            run, workflow, repo, components, state_root=state, association=association,
            adapter=adapter, evidence_runner=_ScriptedEvidenceRunner(["fail", "pass"], capture),
            **common,
        )
        assert len(adapter.requests) == 2
        return adapter.requests[1].prompt

    run1 = replace(run_for(workflow, budget=1), current_head=head, baseline_head=head)
    adapter1 = _CommittingAdapter(repo)
    final1, _ = run_serial_hops(
        run1, workflow, repo, components, state_root=state, association=association,
        adapter=adapter1, evidence_runner=_ScriptedEvidenceRunner(["fail"], capture), **common,
    )
    assert final1.status.value == "awaiting_human_budget"
    extended = extend_hop_budget(
        final1, additional_hops=1,
        authority="test fixture: human authorized one additional Hop",
        granted_at="2026-01-01T00:00:00Z", policy_max_autonomous_hops=10,
    )

    # The restart itself: a brand-new call, exactly as a freshly started
    # engine process would make it. Nothing Python-local from the call
    # above is passed in -- only ``extended``, which is what ``run.json``
    # would have held on disk.
    adapter2 = _CommittingAdapter(repo)
    run_serial_hops(
        extended, workflow, repo, components, state_root=state, association=association,
        adapter=adapter2, evidence_runner=_ScriptedEvidenceRunner(["pass"]), **common,
    )
    assert len(adapter2.requests) == 1
    return adapter2.requests[0].prompt


def test_restart_after_a_failed_gate_yields_the_same_untrusted_block_as_an_uninterrupted_run(
    tmp_path: Path,
):
    """HED slice 1: the block's bytes come from the same durable journal read
    the ``trusted_evidence=`` line does, so a Run restarted between the failed
    Hop and its successor builds the identical block, byte for byte (the one
    fresh invocation id masked)."""

    uninterrupted = _diagnostic_block(_run_hop_dispatching_prompt(
        tmp_path, repo_name="repo-block-uninterrupted", state_name="state-block-uninterrupted",
        in_one_call=True, capture=_CAPTURE,
    ))
    restarted = _diagnostic_block(_run_hop_dispatching_prompt(
        tmp_path, repo_name="repo-block-restarted", state_name="state-block-restarted",
        in_one_call=False, capture=_CAPTURE,
    ))

    assert uninterrupted is not None and "FAILED tests/test_x.py::test_y" in uninterrupted
    assert restarted == uninterrupted


def test_restart_after_a_failed_gate_yields_the_same_context_as_an_uninterrupted_run(
    tmp_path: Path,
):
    uninterrupted = _run_hop_dispatching_context(
        tmp_path, repo_name="repo-uninterrupted", state_name="state-uninterrupted", in_one_call=True,
    )
    restarted = _run_hop_dispatching_context(
        tmp_path, repo_name="repo-restarted", state_name="state-restarted", in_one_call=False,
    )

    assert uninterrupted == ['trusted_evidence=check|status=fail|summary="evidence fail"']
    assert restarted == uninterrupted


def test_no_hops_yet_needs_no_journal_at_all(tmp_path: Path):
    workflow = profile({"work": phase({"done": route("complete")})})
    run0 = run_for(workflow)
    assert _restart_stable_failed_gate_context(run0, tmp_path / "run") == ()


def test_an_uncertain_dispatch_charge_bypasses_the_journal_entirely(tmp_path: Path):
    """An ``uncertain_dispatch`` Hop never reached acceptance, so R-2's own
    O8 guarantee is that it owns no journal record at all. The run root
    below has no journal file either, and that absence must not raise --
    it is exactly what today's process-local variable already produced."""

    workflow = profile({"work": phase({"done": route("complete")})})
    run0 = run_for(workflow)
    run_after, _ = charge_hop(run0, role="uncertain_dispatch", outcome="uncertain")
    assert _restart_stable_failed_gate_context(run_after, tmp_path / "run") == ()


def test_a_normally_reduced_hop_with_no_journal_file_keeps_its_prior_behaviour(tmp_path: Path):
    """"A v1 Run without a journal keeps its current behavior exactly": a
    Run whose last Hop predates this Commission never journaled anything,
    so an absent file is kept as today's empty context rather than a
    refusal."""

    workflow = profile({"work": phase({"done": route("complete")})})
    run0 = run_for(workflow)
    run_after, _ = charge_hop(run0, role="worker", outcome="completed")
    assert _restart_stable_failed_gate_context(run_after, tmp_path / "run") == ()


def _charged_run_and_journal_path(tmp_path: Path):
    workflow = profile({"work": phase({"done": route("complete")})})
    run0 = run_for(workflow)
    run_after, hop_id = charge_hop(run0, role="worker", outcome="completed")
    run_root = tmp_path / "run"
    run_root.mkdir()
    return run0, run_after, hop_id, run_root


def test_a_journal_that_exists_but_never_names_the_last_hop_fails_closed(tmp_path: Path):
    """Unlike an *absent* file, a journal that is present yet holds no
    record at all for the Run's last Hop is inconsistent -- every Hop that
    reaches acceptance journals through the one engine entry point that
    always does so -- and must be refused rather than read as empty."""

    run0, run_after, _, run_root = _charged_run_and_journal_path(tmp_path)
    other = HopJournalWriter(
        hop_journal_path(run_root),
        identity=HopIdentity(run_id=run0.run_id, hop_id="H999", sequence=1, invocation_id="INV-X"),
    )
    other.record_hop_accepted(
        base_head="a" * 40, phase="work", workflow_role="worker",
        result_contract_kind="generic", result_contract_version=1,
        canonical_result="{}", returncode=0, timed_out=False, commit_plan=None,
    )

    with pytest.raises(OperatorPreflightError, match="restart-stable failed-gate context"):
        _restart_stable_failed_gate_context(run_after, run_root)


def test_a_corrupt_journal_fails_closed(tmp_path: Path):
    run0, run_after, hop_id, run_root = _charged_run_and_journal_path(tmp_path)
    path = hop_journal_path(run_root)
    writer = HopJournalWriter(
        path, identity=HopIdentity(run_id=run0.run_id, hop_id=hop_id, sequence=1, invocation_id="INV-1"),
    )
    writer.record_hop_accepted(
        base_head="a" * 40, phase="work", workflow_role="worker",
        result_contract_kind="generic", result_contract_version=1,
        canonical_result="{}", returncode=0, timed_out=False, commit_plan=None,
    )
    raw = bytearray(path.read_bytes())
    raw[len(raw) // 2] ^= 0xFF
    path.write_bytes(bytes(raw))

    with pytest.raises(OperatorPreflightError, match="restart-stable failed-gate context"):
        _restart_stable_failed_gate_context(run_after, run_root)


def test_a_truncated_journal_missing_its_completion_record_fails_closed(tmp_path: Path):
    """The shape a crash mid-evidence leaves behind (and a torn tail would
    silently drop to): the attempt was opened and a command observed, but
    the completion record this slice requires never became durable."""

    run0, run_after, hop_id, run_root = _charged_run_and_journal_path(tmp_path)
    writer = HopJournalWriter(
        hop_journal_path(run_root),
        identity=HopIdentity(run_id=run0.run_id, hop_id=hop_id, sequence=1, invocation_id="INV-1"),
    )
    writer.record_hop_accepted(
        base_head="a" * 40, phase="work", workflow_role="worker",
        result_contract_kind="generic", result_contract_version=1,
        canonical_result="{}", returncode=0, timed_out=False, commit_plan=None,
    )
    writer.record_commit_observed(
        base_head="a" * 40, end_head="b" * 40, actual_commits=("b" * 40,), changed_paths=(),
        commit_attempted=False, trusted_commit_error=None, anomalies=(),
    )
    writer.record_evidence_attempt_started(attempt=1, head="b" * 40, trigger="initial", plan=[])

    with pytest.raises(OperatorPreflightError, match="restart-stable failed-gate context"):
        _restart_stable_failed_gate_context(run_after, run_root)
