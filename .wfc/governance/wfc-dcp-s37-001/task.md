# Documentation curation step S37: Beta 4 readiness re-statement (programme Abschluss)

Execute step **S37** of the migration plan, `docs/warm_storage/post-beta-planning/doc-curation/migration-plan.adoc` (anchor `#s37`), exactly as the step's entry states it: scope, changes, gates, size. Read first, completely: the step entry, the plan's "How every step works" and "Gates" sections, `target-structure.adoc` (rules R1 to R9 and the release assignment), `maintainer-decisions-2026-12-14.adoc` (controlling) and `decisions-and-acceptance.adoc`. Execution is authorized by the maintainer's decisions of 2026-12-14; no further approval is needed for the steps of the entry.

## Operator's precondition check (done at the base)

Base: main a4453007 (S01 to S36 integrated, the documentation curation is complete). Establish the Beta-4 readiness again, after the full curation, as the maintainer's Abschluss order asks ('Nach vollstaendiger Kuratierung die Beta-4-Readiness erneut feststellen und vorlegen. Die noch offenen technischen Qualifikationsluecken separat beruecksichtigen. Tag, Push und Veroeffentlichung bleiben einer gesonderten Maintainer-Freigabe vorbehalten.'). Scope: docs/warm_storage/post-beta-planning/beta4-readiness/readiness-summary.adoc (update; keep its checklist structure), the status section of docs/backlog/FTR-WFC-BETA4-CONSOLIDATION-PROGRAM.adoc, and the facts in docs/backlog/_open.adoc. Facts the Operator verified at the base and that you may state (re-verify each in Git or the records yourself where you can): (1) the documentation curation row: the executed steps and their integration commits (git log --merges on main for WI-DCP; steps S01 to S36 with the restarts; S06 ran without the Context Sculpting trial because boundary bubblewrap is not configured; see FTR-WFC-CURATION-RESIDUALS); (2) final gates were green on e884d570 in a fresh checkout: make lint, format-check, docs-render, doc-catalog-check (current, 82 unresolved links, baseline 83 before the curation, no genuinely new link), make test, make build and make dist-audit all exit 0 (a wheel and sdist of the current tree WERE built and audited by the gates; no published release exists and no published-release smoke ran: keep that distinction exact); (3) src, tests, scripts, Makefile, pyproject.toml and .github have NO change since 98fde82f (git diff --stat 98fde82f..main on those paths is empty), so the promoted local Runtime 98fde82f matches the code of main (the Runtime is a local development Runtime, not a release); (4) every other checklist row of the existing readiness summary re-verified at the base; list which you could verify and which you carried unchanged with their source. List separately, as the order says, the open technical qualification gaps: the CX-L gaps LX-7, LX-8 and A-14 (see the CX-L results record), the deferred CG-1 to CG-5 and CS-ESC-2, the unverified release artefacts (no published-release smoke), the Context Sculpting trial of the curation that could not run (boundary bubblewrap), the open candidate-preservation cases C2 C3 C4b C5 C7 C6 (investigation of S19), the unfamiliar-user trial (an independent open requirement, no blocker), the Claude positive case (Layer 2 not performed). The acts reserved for the maintainer stay unchanged and are named: tag, push, publication, release, the Beta-1 follow-up acceptances, the maintainer decisions bundled in the Knowledge Service package and the Level-1 planning, the closure of the curation follow-up FTR (MD-15). State NO acceptance, closure, release or promotion that the maintainer has not stated. G4 baseline: 82 unresolved links, none new.


## Performing moves (mandatory method)

Perform every move with ordinary file tools only: create the new file with the identical content (apart from the link-target repairs), then delete the old file with the file tools or `rm`. **Never use `git mv`, `git rm`, `git add` or any other Git command that changes the index**: a staged or otherwise pre-existing index state stops the Run mechanically. Check with `git status --short` (not staged, only working-tree changes) that every old path is deleted and every new path exists **before** you write the CommitIntent, which lists every old path as a deletion and every new path as an addition.

## Scope and boundaries

Change **only** the files listed in the Commission scope. Moves are delete/add pairs, bodies unchanged apart from link targets the move breaks; nothing is deleted in content; nothing under `.wfc/`, `governance/`, `src/`, `tests/`, `.github/` or `project_memory/`. Do not state an acceptance, closure, qualification, promotion or release the maintainer has not stated; closures the maintainer stated on 2026-12-14 are recorded as the maintainer's statements with a link to the decision record. If a file or link outside the scope must change for the step to be correct, do not touch it: list it in your handoff. If the step's count exceeds its bound, stop and say so.

## Rules for your Hop (mechanical stops)

* **Never change directory in a Bash call**; use paths from the repository root.
* Leave no untracked or ignored file anywhere. If you run Python, set `PYTHONDONTWRITEBYTECODE=1` and `PYTHONPYCACHEPREFIX` to a directory in your scratch, use `python3 -B`, and never write into the repository.
* Commit only through the CommitIntent mechanism (moves as delete/add pairs naming both leaves); no Git write commands; no network.
* Keep `make docs-render` and `make lint` green; follow the repository's header-attribute conventions.

## Acceptance

The step's entry is carried out completely and only that; the gates of the entry hold (G1 to G4 and those it names); the handoff lists, for every changed or moved file, the classification and evidence the entry demands and every out-of-scope observation. The independent review samples the changes against the entry, the rules and the decision record.

## Withheld authority

No change outside the scope; no Runtime, adapter, launch, plan, archive or configuration change; no `.wfc/` change; no push, tag, release, integration into main or Runtime promotion.

## Default escalation

A real content uncertainty is recorded in the handoff and the rest of the step is done; stop only if the records contradict each other so that the step cannot be carried out, and say precisely where.
