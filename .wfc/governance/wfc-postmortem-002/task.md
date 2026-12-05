# Addendum to the engineering post-mortem: sources the first pass could not read

The first pass (docs/warm_storage/post-beta-planning/evidence-recovery-v2/engineering-post-mortem.adoc, read it first) states that it could not read the Level-1 handover and the evidence repository, so the token usage, the per-Hop model bindings from the archives and the analysis of the change of Level-1 orchestrator from Terra (Codex) to Sonnet (Claude) are weak or missing. This Commission supplies those sources INLINE below (they are outside your file-system view) and asks for ONE addendum document docs/warm_storage/post-beta-planning/evidence-recovery-v2/engineering-post-mortem-addendum.adoc: critical, evidence-based, referencing sections of the first pass, correcting or confirming its statements where the new sources allow (name each correction), and treating the inline material as the sources it is. Do not edit the first pass. Keep the same standards: evidence references, separation of fact and inference, honest limits. Cover at least: (1) token usage and cost structure per model, role and phase for the epic, with the cost of rework hops versus first-pass hops where the table allows, and the cost of the Fable review hops against the defects they found; (2) the per-Hop model binding facts against the first pass's model-choice assessment; (3) the Level-1 orchestrator change: what the handover contained and lacked, how the Sonnet Level-1 session used it (the self-report below is the new Level-1's own account and must be weighed as such; contrast it with Git/archive evidence), differences in behavior, errors of either side, continuity and quota effects, and what a better handover and a better takeover would look like; (4) a revised list of human interventions and avoidable ones if the new sources change it; (5) additions or reprioritization of the improvement list. Also include a short section on what this addendum still cannot establish. Run counts must come from the table, not from memory. No other file is changed; recommendations are not implemented.

## Source 1: usage and Hop table extracted by Level 1 from the evidence archives (28 archived Runs of the epic's Commissions; audit.json hops and usage.json; models as bound per Hop; usage figures are provider-reported, tokens)

[cols="3,1,1,5,2",options="header"]
|===
|Commission|Status|Hops|Hop sequence (phase:model/reasoning:outcome)|Usage out/reason/cache_read tokens
|wfc-skill-autonomy-friction-004 (03bed66b)|completed|5|H001 implement:sonnet-5/hig:completed; H002 broad_review:sonnet-5/hig:changes_r; H003 correct:sonnet-5/hig:completed; H004 focused_review:sonnet-5/hig:completed; H005 broad_review:sonnet-5/hig:completed|145583/79387/20114045
|wfc-project-history-005 (05228919)|completed|1|H001 implement:opus-5/hig:completed|43987/18303/5309709
|wfc-evidence-recovery-r1-004 (22dbb253)|completed|2|H001 implement:sonnet-5/hig:completed; H002 broad_review:opus-5/hig:completed|88045/48785/6185052
|wfc-evidence-recovery-r2-001 (22f11dea)|completed|2|H001 implement:opus-5/hig:completed; H002 broad_review:opus-5/hig:completed|240977/86641/73517594
|wfc-provider-boundary-003 (235081cb)|completed|5|H001 implement:sonnet-5/hig:completed; H002 broad_review:opus-5/hig:changes_r; H003 correct:sonnet-5/hig:completed; H004 focused_review:sonnet-5/hig:completed; H005 broad_review:opus-5/hig:completed|258515/135872/40704774
|wfc-provider-boundary-005 (36fda330)|completed|2|H001 implement:sonnet-5/hig:completed; H002 broad_review:opus-5/hig:completed|155587/79021/28985225
|wfc-evidence-recovery-s1-002 (394318aa)|completed|1|H001 implement:sonnet-5/hig:completed|105390/52544/19543943
|wfc-evidence-recovery-s1-review-001 (3bab7057)|completed|1|H001 implement:opus-5/hig:completed|80951/30542/7913082
|wfc-evidence-recovery-feature-review-001 (42aec642)|completed|1|H001 implement:fable-5-2/hig:completed|66778/41397/13631596
|wfc-evidence-recovery-journal-001 (44d787d5)|completed|8|H001 implement:sonnet-5/hig:completed; H002 broad_review:opus-5/hig:changes_r; H003 correct:sonnet-5/hig:completed; H004 focused_review:sonnet-5/hig:completed; H005 broad_review:opus-5/hig:changes_r; H006 correct:sonnet-5/hig:completed; H007 focused_review:sonnet-5/hig:completed; H008 broad_review:opus-5/hig:completed|377163/201628/32734979
|wfc-evidence-recovery-r1-001 (4de1bdb2)|completed|8|H001 implement:sonnet-5/hig:completed; H002 broad_review:opus-5/hig:changes_r; H003 correct:sonnet-5/hig:completed; H004 focused_review:sonnet-5/hig:completed; H005 broad_review:opus-5/hig:changes_r; H006 correct:sonnet-5/hig:completed; H007 focused_review:sonnet-5/hig:completed; H008 broad_review:opus-5/hig:completed|405789/194546/55052040
|wfc-provider-boundary-004 (5df5e069)|completed|9|H001 implement:sonnet-5/hig:completed; H002 broad_review:opus-5/hig:changes_r; H003 correct:sonnet-5/hig:completed; H004 focused_review:sonnet-5/hig:completed; H005 correct:sonnet-5/hig:completed; H006 focused_review:sonnet-5/hig:completed; H007 correct:sonnet-5/hig:completed; H008 focused_review:sonnet-5/hig:completed; H009 broad_review:opus-5/hig:completed|552160/272611/112242932
|wfc-evidence-recovery-fixes-002 (5e0c7d66)|completed|2|H001 implement:opus-5/hig:completed; H002 broad_review:opus-5/hig:completed|186646/61703/73934887
|wfc-evidence-recovery-journal-005 (5e604bfb)|completed|5|H001 implement:sonnet-5/hig:completed; H002 broad_review:opus-5/hig:changes_r; H003 correct:sonnet-5/hig:completed; H004 focused_review:sonnet-5/hig:completed; H005 broad_review:opus-5/hig:completed|270394/117223/36427811
|wfc-qualrec-001 (5f80fa19)|completed|1|H001 implement:sonnet-5/hig:completed|10126/633/818007
|wfc-evidence-recovery-r3-001 (642cc80e)|completed|5|H001 implement:opus-5/hig:completed; H002 broad_review:opus-5/hig:changes_r; H003 correct:opus-5/hig:completed; H004 focused_review:sonnet-5/hig:completed; H005 broad_review:opus-5/hig:completed|548028/190179/318612728
|wfc-postmortem-001 (6c0ebf7e)|completed|1|H001 implement:fable-5-2/hig:completed|93087/45273/12650196
|wfc-evidence-recovery-s1-001 (8d77a6e0)|completed|1|H001 implement:sonnet-5/hig:completed|128672/93654/18083590
|wfc-evidence-recovery-X (94802cee)|completed|1|H001 implement:fable-5-2/hig:completed|55123/29395/7297717
|wfc-evidence-recovery-s3-001 (a324cfa9)|completed|2|H001 implement:sonnet-5/hig:completed; H002 broad_review:sonnet-5/hig:completed|177562/93030/48764251
|wfc-evidence-recovery-r1-003 (a3c1a4e4)|completed|8|H001 implement:sonnet-5/hig:completed; H002 broad_review:opus-5/hig:changes_r; H003 correct:sonnet-5/hig:completed; H004 focused_review:sonnet-5/hig:completed; H005 broad_review:opus-5/hig:completed; H006 correct:sonnet-5/hig:completed; H007 focused_review:sonnet-5/hig:completed; H008 broad_review:opus-5/hig:completed|459072/223144/45341775
|wfc-evidence-reducer-architecture-001 (a71f4de4)|completed|1|H001 implement:fable/hig:completed|45104/24460/6632820
|wfc-evidence-recovery-r1fix-001 (aba8b2bf)|completed|1|H001 implement:sonnet-5/hig:completed|41571/13924/8287717
|wfc-evidence-recovery-s4-002 (b61a3176)|completed|5|H001 implement:sonnet-5/hig:completed; H002 broad_review:opus-5/hig:changes_r; H003 correct:sonnet-5/hig:completed; H004 focused_review:sonnet-5/hig:completed; H005 broad_review:opus-5/hig:completed|320470/113747/89211810
|wfc-evidence-recovery-s1-review-002 (ba97b733)|completed|1|H001 implement:opus-5/hig:completed|86122/39696/6305951
|wfc-evidence-recovery-checkpoint-001 (c39049a9)|completed|1|H001 implement:fable/hig:completed|104922/73301/7101846
|wfc-evidence-recovery-s2-001 (c99a7850)|completed|5|H001 implement:sonnet-5/hig:completed; H002 broad_review:opus-5/hig:changes_r; H003 correct:sonnet-5/hig:completed; H004 focused_review:sonnet-5/hig:completed; H005 broad_review:opus-5/hig:completed|220760/106048/41316975
|wfc-evidence-reducer-recovery-002 (d5743107)|completed|1|H001 implement:fable/hig:completed|111134/61524/8451940
|===

Per model (Hops with complete usage records): 
* claude-sonnet-5: hops=48 output=2506134 reasoning_output=1295728 cache_read=479731064
* claude-opus-5: hops=32 output=2397436 reasoning_output=957133 cache_read=609677813
* claude-fable-5-2: hops=6 output=476148 reasoning_output=275350 cache_read=55766115

## Source 2: the Level-1 handover from Terra (Codex) to Sonnet, 2026-12-04 (verbatim)

----
= WFC Level-1: Operational Handover
:toc:

Stand: 2026-12-04; alle Lifecycle-, Git- und Prozessstände sind Momentaufnahmen. Vor Aktionen verifizieren. Dieses Dokument erteilt keine neue Autorisierung; maßgeblich sind Maintainerauftrag, tatsächliche Verträge und die jeweiligen Run-Artefakte.

== Ziel und Grenzen

B verbessert die Ausführbarkeit regulär installierter Claude-/Codex-Executables innerhalb der bestehenden Bubblewrap-Grenze. C führt vertrauenswürdige Evidence vor Broad Review sowie begrenzte Hop-Persistenz/Recovery ein. Beide betreffen Ausführungsumgebung und Sicherheitsinvarianten, sind aber fachlich unabhängig; B stellt Consumer-Toolchains nicht vollständig bereit. Beide waren parallel ausdrücklich zugelassen. Bestehende Mount-/Credential-/Git-Grenzen, unabhängige Reviews, Fail-fast und Coordinator-trusted Evidence beibehalten; keine pauschalen HOME- oder Credential-Freigaben, keine generische Dependency-DSL/Workflow-Engine, kein automatisches Wiederholen unsicherer Arbeit.

Der Maintainer hat nach früheren restriktiven Prompts ausdrücklich eine Vorwärtsstrategie autorisiert: B und C autonom bis zur Abnahme und Integration nach main führen; inhaltliche Sicherheits- und Architekturfragen bei Bedarf vorlegen. Danach Runtime und Skills erneut aus integriertem Stand qualifizieren und promoten, Code Breaker als Consumer prüfen und die Project History fortschreiben. Kein Push, Tag oder Release; kein Wegdefinieren offener kritischer Findings. Keine unautorisierte Ausweitung von Rechten. Neue Skill-Texte kompakt halten; nötige zielgerichtete Budgeterhöhungen sind autorisiert. Eine abschließende Engineering Retrospective erst nach Epic-Abschluss.

== Betriebsweise

WFC selbst orchestriert keine Folgecommissions. Level 1 prüft die tatsächliche Installation und den Skill, Auftrag/Scope/Versionierung und Launch-Umgebung; jede Commission erhält eigenen sauberen Checkout, Scratch, WorkItem, Run und Journal. Versionierte Config/Guidance an den erforderlichen Commit binden. `wfc plan` und die vor `wfc run` effektiven phasenbezogenen Bindings vergleichen; separate CLI-Overrides müssen beim Run erneut angegeben werden. Sachlich angemessene Programme verwenden: `simple@v1` für schmale Aufgaben, `robust@v1` mit unabhängiger Review für Sicherheits-/Persistenzänderungen. Bei Erfolg Status, unabhängige Reviews, Findings, Scope, sämtliche Coordinator-Gates und Evidence-Archiv unabhängig verifizieren; `completed` allein ist kein fachlicher Nachweis. Akzeptierte Zwischenstände per ff-only in den jeweiligen Entwicklungsbranch übernehmen, wenn möglich. Nach Stop Fakten und erlaubten Recovery-Weg prüfen, nicht in einem Checkout einen zweiten Lifecycle mit `wfc run` eröffnen, keine Journale oder Archive manipulieren. Scratch und Branches zur Nachvollziehbarkeit erhalten; keine Bereinigung beauftragt.

Benennung überwiegend `wfc/<thema>-NNN`, Checkout `$BASE/wfc-<thema>-NNN`, Scratch `...-scratch`, `WI-WFC-...-NNN`; Hops zählen pro Run neu. Scratch enthält Task, Request, Plan und Launch-Umgebung; kein autoritativer versionierter Config-Ersatz. Das akzeptierte Review kann zusätzliche Level-1-Prüfung nicht ersetzen; konkrete Bedenken als solche dokumentieren, keine Findings selbst schließen.

Monitoring: Richtwert ca. 15 Minuten, nicht minütlich; WFC-Prozess läuft getrennt, aber nach beendetem L1-Agent-Turn startet niemand automatisch eine Folgecommission. Wirkliche Fortsetzung braucht einen aktiven Operator oder ausdrücklich vorhandenen persistenten Mechanismus. Keine unbelegte Zusage für unattended chaining. R-2 wurde auf Maintainerwunsch vor dem Provider-Hop abgebrochen; ausdrücklich keine Veränderung an bestehenden Runzuständen.

== Git, Entwicklungsbranches und Worktrees

Basisverzeichnis `/home/stefan/repos/spreadsheet-handling` (`$BASE`); `workflow-coordinator` ist der Hauptworktree. `main` bei Übergabe: `478f65a39cbe7ac57a59fe2b1f465a0b58c52bb0`, sauber. Alle Worktrees bleiben erhalten; vor Aktionen `git worktree list` und `git status` erneut prüfen.

* C-Integrationsbranch `wfc/evidence-recovery-v2`, Checkout `$BASE/wfc-evidence-recovery-v2`, HEAD `7a01977c8c37a1c5633938aaf7526de27ea30309`: Architekturplan, akzeptiertes S1, Checkpoint, S2, Journal-001, R1-001/003/004 und Journal-005 in Git-Abstammung; nicht auf main.
* B-Integrationsbranch `wfc/provider-boundary-integration-004`, Checkout `$BASE/wfc-provider-boundary-integration-004`, HEAD `9847192a7d44b7b9ffb16930875b8942cc67e2c2`: B-003 als expliziter Kandidat, Nachfolger B-004 und B-005 sowie Friction-Log-Eintrag 43; nicht auf main. `wfc/provider-boundary-001` und Checkout unverändert lassen.
* R2 `wfc/evidence-recovery-r2-001`, `$BASE/wfc-evidence-recovery-r2-001`, Basis/HEAD `7a01977c`, Scratch `$BASE/wfc-evidence-recovery-r2-001-scratch`: `task.adoc`, `plan-args.txt`, `request.yaml`, `plan.txt`, `launch-env.sh`; Commission-Commit wurde noch nicht erzeugt. Laufende Entwicklung kann sich parallel nach dieser Momentaufnahme ändern.
* Architekturuntersuchungen: `wfc/evidence-reducer-architecture-001` (`ed38e77f`), `wfc/evidence-reducer-recovery-002` (`9a52304`); Ursprung/Revision des Plans, erhalten.
* S1-Serie `wfc/evidence-recovery-s1-001` (`cbed9f5c`), `s1-review-001` (`6cd048d3`), `s1-002` (`943a8d50`), `s1-review-002` (`8c43dafb`); Checkpoint `wfc/evidence-recovery-checkpoint-001` (`b06e75ed`); S2 `wfc/evidence-recovery-s2-001` (`e79b1e44`). Alle je eigener gleichnamiger Checkout `$BASE/wfc-...`; ihre akzeptierten Ergebnisse sind im C-Branch enthalten.
* C Journal `journal-001` (`be0931d8`, akzeptiert), `journal-002` (`d05122e8`, Checkout ohne Hook, kein Run), `journal-003` (`d05122e8`, Preflight abgelehnt/not_launched wegen falschem Executable/Bindings), `journal-004` (`d05122e8`, Baseline fehlgeschlagen, kein Provider), `journal-005` (`7a01977c`, akzeptiert). Jeweils Branch `wfc/evidence-recovery-<Name>` und `$BASE/wfc-evidence-recovery-<Name>`.
* C R1 `r1-001` (`06692bb6`, akzeptierter Run, zwei L1-Risiken führten zum Nachfolger), `r1-002` (`06692bb6`, Baselinefehler, kein Provider), `r1-003` (`d05122e8`, akzeptiert), `r1-004` (`fb0f0500`, akzeptierter Test-Follow-up). Eigene gleichnamige Branches/Checkouts; akzeptierte Ergebnisse im C-Branch.
* B `provider-boundary-001` (`e844e930`, gestoppt), `-002` (`0701f4d9`, früherer Versuch), `-003` (`d10f855b`, akzeptierter Run, aber später noch offene funktionale/Sicherheitsfragen), `-004` (`2155e202`, akzeptierter Nachfolger), `-005` (`70f44fe5`, akzeptierte Identitätstests). Alle auf separaten `wfc/`-Branches und `$BASE/wfc-provider-boundary-...`-Checkouts. `-003` nicht als abschließend abgenommen behandeln. B-004/005 und manuelle Smoke-Grenzen im B-Dossier.

Zum Inventurzeitpunkt waren oben genannte B/C-Worktrees sauber. Nicht blind auf alte Ergebnisse vertrauen; späterer Operator kann sie ändern. Ältere weitere Worktrees wie `wfc/postb2-hist3-001`, `wfc/postb2-rcs-001`, `wfc/phase-model-choice-001` und `salvage/*` sind historische, nicht automatisch überflüssige Artefakte. Keine Löschung.

== Runs und Evidence

Alle genannten Run-Archive liegen unter `$BASE/workflow-coordinator-run-evidence/archive/unclassified/workflow-coordinator-run-<run-uuid>/`; das Evidence-Repo selbst ist `$BASE/workflow-coordinator-run-evidence`. Status/Details im jeweiligen `audit.json` mit passender installierter Runtime via `wfc report` prüfen; `completed` plus grüne Gates nicht mit umfassender Produkt- oder Releasequalifikation gleichsetzen. Hops sind runlokal.

[cols="3,3,2,4",options="header"]
|===
|WorkItem-Suffix / Commission-ID `wfc-...` |Run-ID |Programm / Hops |Abschluss und Integration
|EVIDENCE-REDUCER-ARCH-001 |`RUN-a71f4de411414fb281565ef5ee1c9199` |simple, 1 |erster Architekturplan `ed38e77f`, nur Vorschlag
|EVIDENCE-RECOVERY-002 |`RUN-d574310749ac49dca66ddfa36b9ad945` |simple, 1 |zweite Fassung `9a52304`, Basis C
|EVIDENCE-RECOVERY-S1-001 |`RUN-8d77a6e05e1a4c6e9451afc034f28d38` |simple, 1 |Tests `cbed9f5c`, später korrigiert
|EVIDENCE-RECOVERY-S1-REVIEW-001 |`RUN-3bab7057be604e86aae0543e0e75fd14` |simple, 1 |unabhängiges Review changes required `6cd048d3`
|EVIDENCE-RECOVERY-S1-002 |`RUN-394318aa087e40e79dd9cc93e1482141` |simple, 1 |Korrektur `943a8d50`
|EVIDENCE-RECOVERY-S1-REVIEW-002 |`RUN-ba97b7333fe24aeaafa31185a8af98c2` |simple, 1 |Review accept mit Grenzen `8c43dafb`, C integriert
|EVIDENCE-RECOVERY-CHECKPOINT-001 |`RUN-c39049a9d37540e897b6dd0569fb909b` |simple, 1, Fable |Analyse `b06e75ed`, kein Security-Review; K1 entschieden
|EVIDENCE-RECOVERY-S2-001 |`RUN-c99a78502a854e9aa70bd1ba65ad4b70` |robust, 5 |H002 changes required, H004/H005 accept; Gates bestanden; `e79b1e44`, C integriert
|EVIDENCE-RECOVERY-JOURNAL-001 |`RUN-44d787d525114b83bebea0033d191a92` |robust, 8 |H008 accept, Gates bestanden `be0931d8`; C integriert
|EVIDENCE-RECOVERY-R1-001 |`RUN-4de1bdb22c0d45a2b081e9aa50a3c966` |robust, 8 |H007/H008 accept und Gates grün `06692bb6`; L1 sah zusätzliche Risiken, Nachfolger
|EVIDENCE-RECOVERY-R1-003 |`RUN-a3c1a4e417cd484ea462efda1ba07dce` |robust, 8 |H002 changes required, H005/H008 accept; H005 task-check fehlte, H007/H008 alle Gates grün; `d05122e8`
|EVIDENCE-RECOVERY-R1-004 |`RUN-22dbb2539b8e4ddea5ff85dd7816d23b` |robust, 2 |H002 accept, alle Gates grün; Test-Liveness-Nachbesserung `fb0f0500`; C integriert
|EVIDENCE-RECOVERY-JOURNAL-005 |`RUN-5e604bfb3018426685f470009c3ba676` |robust, 5 |H002 changes required, H004/H005 accept, alle Gates grün; `7a01977c`; C integriert
|PROVIDER-BOUNDARY-003 |`RUN-235081cb8dbb4b49bb886666f4ade8ce` |robust, 5 |Reviews/Gates akzeptiert, aber B-Gesamtanforderung noch offen; Kandidat
|PROVIDER-BOUNDARY-004 |`RUN-5df5e069b366485f8ebcc56fecc2c34a` |robust, 9 |H008/H009 accept, Gates grün, `2155e202`; B integriert
|PROVIDER-BOUNDARY-005 |`RUN-36fda330bc354f258a3ff734bd7e18a7` |robust, 2 |H002 accept, Gates grün, `70f44fe5`; B integriert
|===

Robust-Runs verwendeten grundsätzlich Sonnet High für Implementierung/Korrektur/Focused und unabhängiges Opus High Broad; für R2 ausdrücklich Opus High Implementierung/Korrektur/Broad, Sonnet High Focused, `robust@v1`, bis zwölf Hops. Frühere simple-S1-Worker Sonnet, Reviews Opus; die beiden Architekturarbeiten nutzten Fable über den Claude-Adapter. Details und tatsächliche Evidence jeweils im Audit, keine unbelegten zusätzlichen Gates behaupten. Archive der Tabellenruns sind im Evidence-Repo committed, konkrete Archive sind die oben abgeleiteten Verzeichnisse; u.a. `21d5c47` (Journal-005), `17a79c7` (R1-004), `dbec965` (B-004), `49dadcc` (R1-001).

R2-Momentaufnahme: der Maintainer untersagte vorerst den Start des noch nicht laufenden Provider-Hops. `wfc run` war bereits mit gepinnten Bindings und bestehender Runtime angestoßen; Level 1 stoppte die Prozessgruppe während `make test`. Beobachtung unmittelbar danach: `CLASSIFICATION: not_launched`, `authorized; launch not yet reached`, kein Commission-Commit und kein Provider-Hop. `plan.txt` manifest digest `23450ab3176a456c921a4ebbc33b0f2a71235efb50edf54afb2ae7934a229d03`, Envelope `2af8001541fa1ff15322cd53a4ff72f583bc33ea6b29171f4fc19ea3353b4056`. Vor jeder Fortsetzung aktuellen Zustand und die Runtimebindung prüfen; nicht Run-Journal bearbeiten, nicht blind `wfc run` wiederholen. Maintainer-Handoff an Sonnet ist die Delegation zur Fortführung, zeitgebundene Startanweisungen beachten.

== Architektur und offene Arbeit

Autoritative C-Einstiege im C-Checkout:

* `docs/warm_storage/post-beta-planning/wfc-evidence-reducer-architecture-plan.md`: zweite committed Fassung, historische erste/zweite Untersuchung sauber unterschieden; Ausgangsplan, einzelne Vorschläge durch Checkpoint präzisiert.
* `docs/warm_storage/post-beta-planning/evidence-recovery-v2/persistence-checkpoint.adoc`: technischer Vergleich, Durability, Git-Fenster, Prozess-Liveness, Wiederholbarkeit und K1–K6.
* `docs/warm_storage/post-beta-planning/evidence-recovery-v2/README.adoc`, `implementation-status.adoc`, `decisions.adoc` und Reviews: lebendes Dossier; Statusdatei ist noch nicht um die letzten R1-/Journal-Follow-ups ergänzt und daher nicht allein aktuell.
* `journal-read-broad-review.adoc`, `r1-followup-003-broad-review.adoc`, `r1-followup-004-broad-review.adoc`; B: `$BASE/wfc-provider-boundary-integration-004/docs/warm_storage/post-beta-planning/provider-executable-b/` und Reviews dort.

Verbindlich: separates Hop-Journal (Record-Typen nicht vorab durch Maintainer festgelegt), `run.json` autoritativ für vollständig reduzierte Workflow-Zustände, `dispatch.json` behält seine heutige Bedeutung; Journal belegt nur dauerhafte Zwischenfakten. Bestehende Journaltechnik wiederverwenden, wenn geeignet; keine konkurrierende Wahrheit, keine Consumer-Buchführungscommits. R2 zunächst ohne produktive Recovery, dann S3 dauerhafter Fehlerkontext, R3 begrenzte Hop-Completion-Recovery mit keinen doppelten Provideraufrufen/Commits/Reduktionen und fail-closed bei Zweifeln, R4 nicht pauschal in Auftrag, S4 erst danach `robust@v2` mit Worker-Evidence, unabhängigem Review, realistischen End-to-End-/Crash-Tests. `robust@v1` semantisch schützen. Beobachtung, Diagnose und autorisierte Disposition unterscheiden; keine automatische Ursachenklassifikation. Prozess-Liveness, Git-Reconciliation und Wiederholbarkeit sicherheitsrelevante offene K4–K6; K3 Prozess-Tod versus Stromausfall-Anspruch sauber definieren, keine empirischen Stromausfallbehauptungen. Maintainer bei materiell offener Architektur-/Sicherheitsentscheidung befragen. R1-Review dokumentiert enge verbleibende Crashfenster und Liveness-Grenzen; Journal-Review dokumentiert mögliche Selbstverklemmung bei künftig verschachteltem `read_all` unter exklusivem Lock. Vor Recovery-Zusagen berücksichtigen.

S4 umfasst die installierbaren Skill-Quellen `references/commission.md`, `references/stops-and-evidence.md`, ggf. `SKILL.md` und gezielte Tests; B-Abnahme `references/setup.md`, ggf. stops. Technische Referenz ist Operator Manual; keine Redundanz. Nötige maßvolle, dateispezifische Skill-Zeilenbudget-Erweiterungen autorisiert, kein Auffüllen auf das Limit.

B: reguläre Claude- und npm/nvm-Codex-Installationen ohne Sonderkopie und ohne zusätzliche manuelle Mountliste; bewusst expliziter breiterer RO-Grant ist anders als implizite Freigabe, Authentifizierung separat. Reale Bubblewrap-`--version`-Smokes: Claude 2.1.322, Codex 0.172.0; kein authentifizierter Live-Hop bewiesen, Codex meldete read-only PATH-alias Warnung. Identitätsreview beschreibt verbleibendes enges Zeitfenster zwischen letzter Prüfung und exec. Keine unbewiesene vollständige Run-weite Pinning-Garantie. B/C kompatibel integrieren und vor Runtime-Promotion qualifizieren.

== Friktionen und Orientierung

`docs/warm_storage/post-beta-planning/wfc_level1_operator_friction_log.adoc` im B-Integrationsbranch enthält Einträge 37–43: Scope-Fehleinschätzung und ungültiger Worker-CommitIntent bei Eskalation; wiederholte unnötige Autorisierungsnachfragen trotz Delegation; Rollen-/Phaseninterferenz, config migration; äußere Codex-Sandbox und verschachteltes Bubblewrap; zu enges Polling; mangelhafte Fortsetzung nach Turn-Ende. Kein monokausaler Schluss auf WFC oder Modell. Ein Journal-Baseline-Test schlug vor Provideraufruf fehl und war nach gezielter Analyse inkonsistenter PID-Liveness-Oracle / Exit-Zeitpunkt; R1-004 hat den Test eng verbessert, Review nennt verbleibende Zombie-Latenz.

Für Sonnet: zuerst installierten Skill und Operator Manual `ch05_self_development` und `ch10_level1_orchestration`, danach dieses Dokument, Dossier/Checkpoint/Entscheidungen, relevante Review-Artefakte sowie R2-Task/Plan lesen. `git worktree list`, Status/HEAD beider Integrationsbranches, main, Runtime-Digest und Lifecycle R2 erneut lesen; Handover-Zeitstand ist nicht verbindlich. R2 anhand tatsächlicher Autorisierung und Recoveryvertrag fortsetzen, bereits akzeptierte S1/S2/R1/Journal-Arbeiten nicht neu beauftragen. Offene Sicherheits- und Kompatibilitätsfragen explizit dokumentieren; Resultate und nächste Aktion vor jedem Turn-Ende zutreffend benennen.

== Weitere vereinbarte Folgeaufgaben

Nach den relevanten History-Arbeiten ist der seit November nicht gepflegte `project_memory/run_ledger.adoc` im separaten Evidence-Repository anhand der vorhandenen Archive und Projektgeschichte fortzuschreiben; den separaten Repo- und Commission-Vertrag sowie keine konkurrierenden Archivschritte beachten. Eine spätere gemeinsame Skill-Konsolidierung nach B und C ist unabhängig von den technischen Skill-Pflichtänderungen bei B/S4 vorgesehen; dabei Operator-Autonomie, ausreichende Scope-Ermittlung, vermeiden unnötiger Freigabe-Nachfragen, menschliche Entscheidungen und realistische Turn-/Polling-Grenzen prüfen, mit maßvollem Textwachstum. Die vom Maintainer übertragene History-Fortschreibung wird separat und mit fixem Cut-off durchgeführt; Integration ihres Branches fällt dem übernehmenden Operator zu. Abschließende Engineering Retrospective erst nach dem Epic. Bereits verworfene ältere `workflow-coordinator-autonomy-001/002` nicht ungefragt wiederbeleben.

== Runtime und Skills nach Promotion (2026-12-04)

* Stabiler Runtime-Quellcommit `478f65a39cbe7ac57a59fe2b1f465a0b58c52bb0` (damaliger aktueller main); eigene saubere, detached Clone `$BASE/workflow-coordinator-runtime-478f65a`, eigener Git-Objektspeicher, Pushurl `DISABLED`.
* Nicht editierbare Installation `$BASE/wfc-runtime-venv-478f65a/bin/wfc`, Paketversion `0.1.0b2`, `implementation_tree_sha256=a8144ae24ee91a90264b623f8fa7cb848935f1876d074eb0eb7a605bf1bbbdcc`. `source_commit` im CLI-JSON ist `null`; Quellzuordnung ist durch den Build und 46 übereinstimmende Dateien nachgewiesen. `source ~/wfc-runtime-env/use-runtime.sh stable` selektiert den Build nur für diese Shell.
* Claude-Skill `/home/stefan/.claude/skills/wfc`, Codex-Skill `/home/stefan/.agents/skills/wfc`: beide aus der neuen Runtime installiert, `wfc skill status` meldet `current`; beide Payload-Verzeichnisse stimmen abgesehen von Installationsmetadaten `.wfc-skill.json` byteweise mit dem Skill-Quellbaum des Commits überein. Für Sonnet beim neuen Host beachten, dass eine bereits laufende Agent-Session Skills möglicherweise nur beim Start lädt; tatsächliche Host-Sicht prüfen.
* Qualifikation: `make lint`, `make format-check`, vollständiges `make test` und `make docs-render` bestanden. Die erste Testsuite lief ohne externes TMPDIR und schlug fehl, da temporäre Consumer-Repos im Git-Checkout lagen; die vollständige Wiederholung mit separatem Scratch bestand. Logs: `$BASE/wfc-runtime-qualification-scratch-478f65a/`. Kein gesonderter authentifizierter Live-Provider-Smoke. Vollständiger Bericht `~/wfc-runtime-env/PROMOTION-478f65a.md`.
* Alte Runtime `$BASE/wfc-runtime-venv-d869379/bin/wfc`, Version 0.1.0b2, Tree `2c7e89cbcc18fbc6fc9599b1bfcfc6efbb23b18c289b9753625955f3cdb55453`, bleibt unverändert. Alter Selector `~/wfc-runtime-env/use-runtime-before-478f65a.sh`. Bei bereits autorisierten, vorbereiteten oder unterbrochenen Lifecycles, insbesondere R2, alte Runtime-Identität beibehalten, bis die konkrete Kompatibilität geprüft ist; nie Envelope/Journal still anpassen. Neue Runtime enthält keine nicht integrierten B/C-Produktänderungen.
* Repository-Konfiguration am jeweiligen Commit lesen; am damaligen `main`: `.wfc/config.yaml`, schema 2, `claude_cli`, Default Sonnet High, Scope-Decke src/tests/scripts/docs/README/pyproject/Makefile/examples, Hop-Decke 32, Evidence `../workflow-coordinator-run-evidence`, raw commit. Bindings sind phasenbezogen, Overrides bei `wfc run` wiederholen. Die R2-Planung sah Opus High implement/correct/broad, Sonnet High focused vor.
* Per frischem Checkout `wfc prepare-checkout --hook scripts/wfc_prepare_checkout_env.sh` und `WFC_TEST_INPUTS=$BASE/wfc-o1-wheel-bundle`; Launch-Env korrekt sourcen, Shell-`PATH` und `--executable` prüfen. Für volle real-Bubblewrap-Tests bei äußerer Codex-Sandbox war ausdrücklich autorisierte gezielte Eskalation nötig; das ist nicht notwendig dieselbe Umgebung wie bei Claude. Keine Credentials ausgeben, Boundary nicht lockern. Archivschritte im gemeinsamen Evidence-Repository nicht überlappen.
----

## Source 3: self-report of the Sonnet Level-1 session (2026-12-04 to 2026-12-05; written by that session, an interested party)

* Took over with the handover, verified git/runtime/lifecycle, found R2 launched but in `not_launched`; a re-run of `wfc run` in the used checkout was refused by the runtime without change (the handover had warned against it, the session did it anyway first and admitted it), then used `wfc resume --preview`/`resume`.
* A wrong PATH order (runtime venv before the scratch venv with ruff) made the baseline probe fail before any provider ran (no `ruff`); fixed by sourcing only the launch environment and calling the runtime `wfc` by absolute path. The handover did not state this trap.
* The first monitor loop exited on the classification `engine_active` (not in the continue list); monitors expire after 30 minutes and were re-armed repeatedly; one completion was noticed late because it happened between expiry and re-arm.
* S-4 was first launched with Opus bindings, then the maintainer asked for Sonnet worker and focused review with Opus only as broad review; the session terminated the process group during the baseline phase (verified `not_launched`, no commit, no provider call), kept the checkout and relaunched as S-4-002. The merge of B and C had a conflict in a line-budget test; resolved by keeping both budgets. The B acceptance was documented as a Level-1 acceptance without a separate robust run, on the maintainer's instruction that no authenticated live smoke is a pre-main condition.
* The maintainer was away for hours and gave a long autonomy authorization; quota concerns twice paused new launches ("bitte nichts neues starten") and released them again; the session did not end work on hypothetical quota shortage as instructed.
* The independent Fable feature review (ordered by the maintainer) found B1 and B2 which seven earlier slice reviews had not; the session proposed the fix scope, the maintainer decided (one joint robust Commission with Opus for implement/correct/broad and Sonnet for focused, then Fable requalification, which found R1, fixed by a Sonnet simple Commission).
* Smaller own errors in the closure program: a typo in a template gave the requalification Commission the id `wfc-evidence-recovery-X`; execution flags were given to `wfc request` instead of `wfc run`; a launch script used a bash array under `sh`; a wait loop with `pgrep -f` matched itself and a `pkill -f` ended the agent's own shell; consumer config migration was needed for Code Breaker (clear refusal text); the Codex adapter did not start under the Bubblewrap boundary (separate bug entry).
* The session could not itself check the Fable output by running tests (the Fable agent shell refused pytest), so the final gates were Coordinator-run only.
* Observations the session considers its own: the handover was dense and accurate on lifecycle states and authorization but did not list launch-environment traps (PATH, absolute runtime path, executable/auth path variable) or monitor limits; the maintainer's standing authorizations were decisive for autonomy; quota information was only available through the maintainer's messages.

## Acceptance

One addendum document with the sections above, evidence references (table rows, handover sections), corrections to the first pass named, limits stated; docs-render passes; no other file changed.

## Withheld authority

No product, test, configuration or governance change, no implementation of recommendations, no runtime promotion, push, tag, release, or Git mutation by an agent.

## Default escalation

Stop on genuinely necessary out-of-scope work.
