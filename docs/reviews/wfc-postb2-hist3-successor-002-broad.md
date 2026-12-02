# Broad review — WI-WFC-POSTB2-HIST3-SUCCESSOR-002

- Run: RUN-cbf81572e788460c876261f394574e22
- Baseline: `a105576` (commission commit)
- Current Hop: **H002 (broad_review)** over `67d86694dee4a34892b0d35ae6f0869086863bb2`
  (the H001 port commit)
- Verdict: **accept** — the ported candidate matches the task and its
  acceptance; no blocking finding. Route: `accept`.
- This is also the renewed whole-candidate broad review that the old branch's
  H004 focused review (`WI-WFC-POSTB2-HIST3-001`) said was still owed and that
  never ran there; it runs here instead, against the ported material on `main`.

## What this Hop checked

The task is a port, not new authorship: bring the already-reviewed-and-corrected
HIST3 candidate from `wfc/postb2-hist3-001` onto `main` faithfully, excluding
the ancestor commit marked never-integrate, and complete the one thing the old
branch's review chain left undone (a renewed broad review of the whole
candidate). Everything below was re-derived in this Hop, not taken from the
Worker's summary.

| Check | How it was done | Result |
| --- | --- | --- |
| Port is byte-identical to the reviewed, corrected old-branch tip | `git diff 41013a8..HEAD` over every ported path (the eight `project_history` chapters/README, both review records, the input pack) | Empty diff |
| Never-integrate config excluded | `git show 9f027b9` confirms the excluded commit adds only `.wfc/config-phases.yaml`; `find` over the worktree and `grep -rl config-phases docs/` both find nothing | Confirmed absent |
| Merge-base matches the old branch's own account | `git merge-base main wfc/postb2-hist3-001` = `8f81659`, the commit chapters 14–18 name as their content cut-off and as the merge-base; `8f81659` is an ancestor of `HEAD` | Matches |
| F1 (readiness-report amendment count), independently re-verified | `git log --oneline d9035fd..8f81659 -- docs/warm_storage/post-beta-planning/wfc_beta2_release_readiness_report.adoc` returns 10 commits (`fc0c8cd` creates it, 9 amend it); chapter 14 (lines 347–351) reads "amended by *nine* later operator commits... returns *ten* commits of the period"; chapter 16's Records entry and the README index entry agree | Correction holds |
| F2 (content-cut-off document count), independently re-verified | `git ls-tree -r --name-only 8f81659 docs \| grep -c '[.]adoc$'` = 683; chapter 16 line 399 states "683" with the same command; chapter 9 and chapter 18 both state 683 for `main` and attribute 685/690 to the authoring checkout | Correction holds |
| Chapters 1–7 and 10–13 untouched since the merge-base | `git diff 8f81659..HEAD` over each of those eleven files | Empty for all eleven |
| Chapters 8 and 9 are pure dated appends, not rewrites | `git diff 8f81659..HEAD --stat` shows insertions only (1469 total, 0 deletions) for both files; line counts before/after (1093→1996, 1073→1639) match the stated addenda sizes | Pure append, confirmed |
| `docs/cold_storage/README.adoc` untouched | `git diff 8f81659..HEAD` | Empty |
| Input pack is new material added by the port, not altered | `git diff 8f81659..HEAD --stat` on `wfc_project_history_inputs_2026-12-01/` shows pure addition (120 lines), matching the H001 port's declared change set | Matches |
| History index (`README.adoc`) edit is the expected index update only | Read the full diff: new intro sentence for 0.1.0b2, new chapter-14–18 paragraph, five new `include::` lines, two section-heading edits for the dated addenda | No unrelated change |
| Strict docs render | `python3 scripts/wfc_docs_render.py docs` | 692 files, all pass |
| Doc catalog check | `python3 scripts/wfc_doc_catalog.py check` | 82 unresolved links / 4 Project Memory misses — the unchanged baseline; none of the entries is in the ported material |
| No unrelated/local-only change | `git status --short` shows no tracked change outside the port commit; the only untracked entries are host sandbox dotfiles, not repository material | Clean |

`ruff`/`pytest`-class evidence (`lint`, `format-check`) does not apply
substantively here: the candidate touches no Python, test or script. `make
lint` does not resolve `ruff` in this reviewer's shell, which is the same
agent-local environmental limitation the old branch's H002 and H004 already
recorded for this material; it is nonblocking, and the Coordinator's own
`task-check`/`docs-render` evidence remains authoritative.

## Findings

No new blocking Finding. The two historical blocking Findings (F1, F2) belonged
to `WI-WFC-POSTB2-HIST3-001` on the old branch; they were corrected there (H003)
and verified there (H004) before the port, and this Hop independently reproduced
both corrections against the current repository state above rather than
trusting that disposition. They are not re-opened or re-resolved as findings of
this Run; this Run has no finding ledger entry to disposition.

## Non-blocking observations

1. **One old non-blocking observation remains uncorrected, as expected.** H002
   (old branch) noted a garbled cross-reference in chapter 14: "three in
   chapter 15 and eight in chapter 15 and chapter 16" repeats the link to
   chapter 15 where the second occurrence should link only to chapter 16. The
   counts themselves are right (`26c97d9`, `252f8a5`, `a70608a` in chapter 15;
   the remaining eight in chapter 16). H004 correctly left it uncorrected since
   it was never blocking, and it is still present verbatim at lines 464–467 of
   `docs/cold_storage/project_history/post-0.1.0b1/14-git-policy-grants-and-the-first-formal-qualification.adoc`.
   One word and one link target away if anything ever touches that paragraph
   again.
2. **This Hop did not re-execute every recomputable figure in chapters 14–18.**
   The old branch's H002 broad review already did that exhaustively against a
   byte-identical text, and H004 reproduced the two corrections. This Hop
   re-derived the port's fidelity (identical bytes, excluded config, untouched
   neighbouring chapters, both corrections, and the gates) rather than
   repeating the full figure-by-figure sweep a second time against unchanged
   text.

## Scope

All six changed leaves of the H001 port commit are history, review-record and
input-pack material inside this WorkItem's declared scope: the history README,
chapters 8/9 (dated addenda), chapters 14–18, the two `wfc_postb2_hist3_*`
review records, and the `2026-12-01` input pack's two files. No runtime,
configuration or unrelated path was touched.

## Route

Accept. The renewed broad review of the whole candidate that the old branch's
H004 focused review called for, and that never ran there, has now run here
against the ported material, found both historical corrections sound and found
no new blocking issue.
