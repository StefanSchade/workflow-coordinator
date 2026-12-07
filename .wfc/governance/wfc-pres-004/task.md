# PRES-004 -- Fix the remaining table overflow of two glossary slides

Documentation only, one file: `docs/presentations/wfc-introduction/wfc-introduction.adoc`.

## Facts (found by the operator in the real rendering after the PRES-003 review)

In the built presentation, rendered in a real browser at 1280x720 (and scaled), the appendix slides **"Glossar (2): Rollen und Prüfung"** and **"Glossar (3): Mechanik"** still overflow the slide: their tables are taller than the space below the title and the last row is cut off at the bottom edge ("Glossar (2)" shows seven rows and the seventh is clipped). "Glossar (1)" with six one-line rows fits. At the theme's minimum text sizes one table row takes about 75 px of height on the 1280x720 canvas (more if a cell wraps to two lines), the title area takes about 150 px, so at most **six one-line rows** fit, or **five rows if any cell wraps to two lines**.

## Task

Rebalance the glossary slides ("Glossar (1)" to "Glossar (n)") so that **no slide has more rows than fit** by the rule above: keep the glossary content (all terms and their meanings, unchanged wording unless a row must be shortened to stay on one line), distribute the rows over as many glossary slides as needed (renumber the titles "Glossar (1)", "Glossar (2)", ... consistently with a short subtitle each, and update every place that refers to the number of glossary slides, for example the appendix overview or notes), and keep the speaker notes. Do not shrink the table text below the shared theme's sizes and do not change any CSS or any other file.

Also re-check the other table slides of the presentation ("Kennzahlen (1)", "Kennzahlen (2)", the boundary-guarantee slide) by the same rule and fix them if they exceed the limit; report what you counted.

## Rules for your Hop

* Run every Bash command with the **repository root as the working directory**; never `cd` into a subdirectory. Bash can write only to your scratch directory; edit repository files through the editor tools; do not create ignored files in the repository.
* You cannot render slides; the Coordinator's gates are authoritative (`lint`, `docs-render`, `presentations-check`, the full test suite). The operator re-renders afterwards.

## Acceptance

- Every glossary table has at most six one-line rows (five if a cell wraps); all terms are still present; titles, cross-references and notes are consistent; no other file changed; all gates pass.

## Withheld authority

No change to anything except the one presentation file; no push, tag or release; no Git mutation by an agent (provide a CommitIntent with the WorkItem and Hop IDs).

## Default escalation

Stop on genuinely necessary out-of-scope work.
