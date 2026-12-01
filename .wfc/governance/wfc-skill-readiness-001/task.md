# Make Level-1 skill commissioning proportional and launch-ready

Minimally improve the shared Claude and Codex WFC Level-1 skill. Read and refine existing SKILL.md, references/setup.md and references/commission.md rather than adding a mechanism. For small low-risk tasks, advise considering simple@v1 and inexpensive models as a starting point; justify robust@v1 and expensive frontier models by risk, complexity or assurance. Human-authorized programs and model bindings are never automatically changed; introduce no cost policy or classification engine.

Make a concise, executable launch-readiness check mandatory before the first wfc run: explicitly match --executable to the effective provider adapter; check the selected WFC, provider executable and declared evidence tools in the actual launch environment; for bubblewrap check the installed Runtime's requirements including any required explicitly configured authentication path without reading credentials or guessing paths; check provider network from the Codex Level-1 tool shell; verify environment, Runtime identity and effective models against wfc plan. Check all prerequisites that can be checked without lifecycle consumption before launch, without promising immunity to all boundary failures. Present `codex -c 'sandbox_workspace_write.network_access=true'` only as a possible human-authorized remedy, never automatic escalation or global sandbox relaxation. Keep instructions applicable to both hosts, preserve existing authority and stop rules and consult Runtime's actual requirements rather than inventing flags. Update only necessary directly related skill-conformance tests, including any existing assertions affected by an edited section.

Development N+1 only; orchestrating Runtime N remains separately promoted 0.1.0b2. Do not mutate Git, including add or commit. Report a CommitIntent with exact changed leaves and Conventional Commit subject containing WI-WFC-SKILL-READINESS-001 and the actual Hop ID as separate tokens. Report stale or out-of-scope observations as notes in a completed result, not an escalation alongside a CommitIntent.

## Acceptance

Both proportional commissioning and the mandatory actionable launch-readiness check are accurately stated with the stated authorization and security limits. Relevant skill conformance tests cover the essential guidance; existing skill contracts and all declared gates pass. Changes are minimal and limited to the authorized scope.

## Withheld authority

No changes to Runtime code, Front Door, Execution Boundary, consumer configuration, unrelated features or documentation; no installation of the changed skill, Runtime promotion, push, tag or release. Do not read or print credentials or guess authentication paths. No Git mutations by agents.

## Default escalation

Stop if completing the bounded task requires changes outside the authorized scope or a human decision.
