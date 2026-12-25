# Beta-5 planning: failure economics and governed candidate recovery (investigation and proposal, no implementation)

Read first `docs/warm_storage/post-beta-planning/beta5-failure-economics/inputs/latein-format-evidence-digest.adoc` (facts of a foreign-domain consumer campaign, with evidence levels). Two Runs (FORMAT-001, FORMAT-002) stopped at mechanical trusted-commit boundaries after a complete Worker Hop each; the candidates were preserved but the work was repeated in a fresh Commission. The maintainer wants this taken into Beta-5 planning. Principles to apply:
* make illegal states unrepresentable;
* deterministic ownership of mechanically derivable information;
* earliest possible detection of invalid or ambiguous authorization and execution states;
* preservation of completed work at mechanical refusals, with governance fully kept.

Hard constraints: no weakening of trusted commit, scope enforcement, evidence or review requirements; no automatic extension of the Beta-5 release scope by larger new functionality; documentation and planning only (no change to `src/`, `tests/`, `scripts/`, governance or configuration).

## What to produce (new documents in the scope directory; update the existing README)
1. `01-stop-semantics.adoc`: investigate FORMAT-001 and FORMAT-002 against this repository's source at `HEAD` (record the commit): where and in what order the engine decides (a) a directory-valued CommitIntent path, (b) an authorized-new-file entry that is an absent directory, (c) `commit intent path has no worktree mutation`, (d) the `mechanical_preemption` dirty-state checks, (e) why `wfc resume` refuses (recovery class), (f) what `wfc plan` and the admission checks validate about scope entries today. Cite file and symbol. State which of the digest's statements hold, are refined or are contradicted by the source. For FORMAT-001 answer the open question whether the Coordinator would have refused it for the missing `vorlage.adoc` alone, as far as the source decides it.
2. `02-existing-capabilities.adoc`: inventory what already exists for preserved candidates and salvage: the preserved refs, `prepare-successor`, `export-salvage`, `resume`, the scope-escalation continuation, and the backlog records on salvage, candidate preservation and recovery (search `docs/backlog/` and `docs/warm_storage/post-beta-planning/candidate-preservation-on-abort/`, the Level-1 skill references under `src/` or the shipped skill source). For each: what it does, which stop classes it applies to, what it would have done for the two stops (from the source, not by running anything), and what it cannot do. Link every related backlog record; do not duplicate their content.
3. `03-beta5-candidates.adoc`: small, clearly delimited prevention measures as *Beta-5 candidates* (for example provider-free admission validation of ambiguous scope entries, a clearer diagnostic or documentation at the point of the stop, skill guidance), each with: problem, the failure class it addresses, the smallest change, files likely touched, tests and the evidence it needs, risks, why it weakens nothing, and an estimated size (small / medium) with the reason. A candidate that is not demonstrably small does not belong here.
4. `04-architecture-proposals.adoc`: larger options, *as proposals for a separate decision only*: deterministic Coordinator ownership of the mechanical part of the CommitIntent (state precisely which parts require model judgement, which are derivable; note the explicit-subset case and do not replace the declared intent by all observed mutations), and governed candidate recovery (admission of a preserved candidate as untrusted input of a successor, invariants, failure classes A-D, recovery paths no-Hop / reconciliation Hop / correction Hop / reimplementation; how it relates to existing salvage and the preserved-candidate infrastructure without a parallel lifecycle). For each option: what it would change, trust impact, what must stay unchanged, alternatives including "skill guidance only", open questions, and an explicit recommendation whether to decide for Beta-5 or defer. No proposal of this document is a decision.
5. `05-claim-ledger.adoc`: the claim ledger required by the maintainer's current strategy: one row for every decision-relevant factual claim in documents 01-04 and the README that is absolute, negative, quantitative or labelled Verified, or that a recommendation relies on, with id, location, kind, source (file and line or symbol, or committed record), *examined state* (commit hash of `HEAD`), method (for absolute and negative claims the exact search or complete enumeration), result and status label (Verified / Hypothesis / Open). A claim keeps the label Verified only with source, examined state and method; otherwise relativise the text. Enumerate sets rather than sampling.
6. README: purpose, reading order, decision list for the maintainer (each architecture proposal as a decision with a recommendation), the list of Beta-5 candidates with their sizes, what is explicitly not decided, and the statement that private evidence (transcripts, operator material, provider sessions) is not part of this package.

Label statements as *empirical* (confirmed against source or committed record), *hypothesis* (plausible) or *open question*. Do not quote the private case beyond what the digest contains.

## Rules
No change outside the scope directory. Commit only through CommitIntent with file-exact paths (no directories); never change directory in a Bash call; no Git write commands; leave no untracked or ignored file. Write only files that exist or are named exactly in your CommitIntent; new files are allowed in the scope directory.

## Pre-scan before any edit (mandatory)
If the work requires editing anything outside the scope directory, do NOT edit: escalate with kind `scope` listing the files in ONE message; submit no CommitIntent.

## Acceptance

Documents 01-05 exist and satisfy the points above; every Beta-5 candidate is small and weakens no control; every larger option is labelled proposal and carries a recommendation; the ledger covers all absolute, negative, quantitative and Verified claims; no unlabelled absolute claim about the product remains; README updated; lint and docs-render pass.

## Withheld authority

No push, tag, release, publication, configuration change (`.wfc/config.yaml`), Runtime promotion, skill installation, external-setting change, integration into main, or authorization of another Work Item.

## Default escalation

Record an uncertainty in the handoff with a recommendation and continue; stop only if the Work Item cannot be completed inside scope and say precisely why. A durable review artifact is always written, also when escalating.
