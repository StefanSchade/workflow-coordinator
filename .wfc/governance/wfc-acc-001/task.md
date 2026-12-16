# Beta 4: record the maintainer's acceptance of the Codex qualification and three release decisions

The release notes are frozen by `make release-prepare`; before that happens, every statement that the maintainer has *not* accepted the Codex qualification must be corrected, because on 2026-12-16 the maintainer accepted it, with limits. Record the acceptance and the three release decisions faithfully, bring the five affected documents into agreement, and change nothing else. Use only the facts here and in the files you read.

## The maintainer's statements of 2026-12-16 (verbatim, transliterated to ASCII; they control)

Statement A:

> Ich akzeptiere die bisherige Codex-Qualifikation als durchgefuehrte technische Untersuchung mit dokumentierten Einschraenkungen und den daraus abgeleiteten Folgeanforderungen.
>
> Die Akzeptanz stellt keine uneingeschraenkte Qualifikation saemtlicher Codex-Funktionalitaeten dar und ersetzt nicht Q1-B des Beta-4-Release-Artefakts.

Statement B (answers to the three questions of the readiness decision list):

> Zu 1: Alle genannten technischen Luecken bleiben als dokumentierte Einschraenkungen in Beta 4 bestehen. Keine weiteren Implementierungen oder Qualifikationen dieser Luecken vor dem Release.
>
> Zu 2: Q1-A und Q1-B fuehren wir wie vorgeschrieben auf dem gehosteten Release-Artefakt durch.
>
> Zu 3: Sobald die laufenden Abschluss-Gates vollstaendig gruen sind, fuehre `make release-prepare VERSION=0.1.0b4` aus. [...] Die uebrigen Maintainer-Entscheidungen behandeln wir nach Beta 4. Kein eigenstaendiger Tag, Push oder Veroeffentlichung.

("Zu 1" answers the question whether the open technical gaps (CX-L LX-7, LX-8, A-14; CG-1 to CG-5 and CS-ESC-2; the candidate-preservation cases; the unfamiliar-user trial; the Claude positive case; the Context Sculpting trial of the curation) are carried as documented limitations or qualified before the release. The `[...]` marks the part of statement 3 that only orders the Operator's local checks and the push command; it needs no record beyond "the maintainer ordered the preparation after green closing gates".)

## What to do

1. **New record** `docs/warm_storage/post-beta-planning/beta4-readiness/maintainer-decisions-2026-12-16.adoc`: header in the style of `docs/warm_storage/post-beta-planning/doc-curation/maintainer-decisions-2026-12-14.adoc` (read it for form; maturity "maintainer decision record, verbatim"), the two statements above verbatim, then a short Level-1 reading of what each controls, labelled as the Operator's reading (not the maintainer's words): the Codex qualification is accepted as a *technical investigation carried out*, with its documented limitations and the follow-up requirements derived from them (the FTR `FTR-WFC-PROVIDER-EXECUTABLE-EARLY-REFUSAL`, the operator measures of the release note, the operator-side findings); the acceptance is *not* an unrestricted qualification of all Codex functionality and does *not* replace Q1-B of the Beta 4 release artifact (gate G7); the technical gaps stay as documented limitations of Beta 4; Q1-A and Q1-B run on the hosted release artifact; `make release-prepare VERSION=0.1.0b4` is to be run once the closing gates are green; all other maintainer decisions are treated after Beta 4; no tag, push or publication without the maintainer's own act.
2. **Correct the five documents** so that none says the Codex qualification is un-accepted, and each says the accepted-with-limits status instead, linking the new record and keeping the limits visible:
   * `docs/release_notes/release_notes.adoc`, section `[[b4-codex-operator-setup]]` ("it records no acceptance by the maintainer"): state that the maintainer accepted the qualification on 2026-12-16 as a technical investigation carried out, with documented limitations and the follow-up requirements derived from them; that this is not an unrestricted qualification of Codex and does not replace Q1-B on the Beta 4 release artifact; keep the already stated limits of the observation (one Run, one consumer, `0.178.0`, `terra`/`sol`, no cross-review). Keep the section's "Level-1 observation" for the Run itself, and its anchors.
   * `docs/backlog/FTR-WFC-PROVIDER-EXECUTABLE-EARLY-REFUSAL.adoc`: the three places that say no formal maintainer acceptance is recorded (problem section and the third evidence-table row) now state the acceptance with its limits; the status line "Nothing here is acceptance, qualification or release of anything" refers to the FTR itself and stays, but make it unambiguous that it concerns this record's own design, not the Codex qualification.
   * `docs/backlog/_open.adoc`: the card of this FTR (the clause "no formal maintainer acceptance of the qualification is recorded").
   * `docs/warm_storage/post-beta-planning/wfc_level1_operator_friction_log.adoc`, row 86 ("No maintainer acceptance is recorded").
   * `docs/warm_storage/post-beta-planning/beta4-readiness/readiness-summary.adoc`: the Codex checklist rows (the "maintainer-ordered ... no formal maintainer acceptance" row and the "no formal maintainer acceptance" entries, including the "evidence not delivered" row, which keeps its other entries and Q1-B), the Codex gap row, the `fc-limitations` and `fc-decisions` lists and `[[reserved]]`: replace "whether the maintainer accepts or qualifies Codex further" by the accepted state; the decisions the maintainer has now taken (Statement B) leave the open-decision lists: the technical gaps are *carried as documented limitations* (state it, keep them listed as limitations), Q1 runs as prescribed, the preparation is ordered after green gates; everything else stays open and is, by the maintainer, treated after Beta 4. Update the "Updated" line and the in-one-paragraph summary. Keep every non-claim: nothing is released; no tag, push or publication happened; Q1-A and Q1-B have not run on a release artifact.
3. Do **not** touch the historical chapter `0.1.0b3/21a-*`, the other release-notes sections, source, skills or any other file.

## Rules for your Hop

* Change only the six files above (the new record and the five documents) and your review artifacts. Keep `make docs-render` and `make lint` green; every new link target must exist; keep all anchors.
* Commit only through the CommitIntent mechanism; no Git write commands; never change directory in a Bash call; leave no untracked or ignored file anywhere.
* The maintainer's acceptance is limited exactly as Statement A limits it; never widen it (not "qualified", not "Codex is supported", not a release statement); never narrow it back to "no acceptance".

## Acceptance

The new record holds both statements verbatim; the five documents agree with Statement A and B and with each other; no sentence remains that says the Codex qualification is un-accepted; no sentence widens the acceptance; nothing else changed; `make docs-render` and `make lint` pass. The independent review searches all six files for "acceptance" and "accept" in the Codex context and checks each against Statement A.

## Withheld authority

No change outside the six files and the review artifacts; no source, skill, test, configuration or `.wfc/` change; no Runtime, adapter, launch, plan or archive action; no push, tag, release, integration into main or Runtime promotion.

## Default escalation

A real uncertainty is recorded in the handoff and the rest is done; stop only if the statements contradict each other, and say precisely where.
