# AR-1d: Architecture reconstruction -- test architecture: the map from tests to components, runtime structure, guard effectiveness, and the options for differentiated qualification

This is work package AR-1D of the maintainer-ordered initiative `FTR-WFC-ARCHITECTURE-RECONCILIATION-AND-CONSOLIDATION` (read `docs/backlog/FTR-WFC-ARCHITECTURE-RECONCILIATION-AND-CONSOLIDATION.adoc` completely first). AR-1a is integrated; this package continues the as-is reconstruction. Analysis and documentation only: no product code, tests, gates or configuration are changed.

## As-is reference

The code state to be reconstructed remains `a4743749` (full `a4743749385f8a3d48e1d1d59b5a2d481e527ac0`): `src/`, `tests/` and `scripts/` here are exactly that state; `main` has since moved only by documentation (the AR-1a package and its governance bundle). Every statement about the implementation is made about that state; name it in your documents. Reading `src/`, `tests/` and `scripts/` is required; only writing there is withheld.

## Maintainer requirements that bind this package (summary; the FTR and the order behind it are authoritative)

* The FTR's section 3 map is a *working draft and a hypothesis to test*, never a result to copy. Derive the real components, boundaries and dependency directions from the code and tests. Do not force a layered architecture, and do not force a one-to-one mapping of components to Python files.
* Distinguish three kinds of rule explicitly: *program-specific rules* (declared phases, roles, routes, sequences of a workflow program), *general interpreter rules* (how any program is interpreted, how state is reduced), and *overriding governance invariants* (hold whatever program is selected). Establish, with evidence, where each lives today and how explicit and secured the delimitation is. Treat the FTR section 4 "observation to verify" (compiler templates versus `governance/workflow-programs/` YAML versus the reducer) as a question to answer from the code, not a finding.
* Distinguish static dependencies, runtime call relations and data flows.
* Size (LOC) is an observation to explain, never a reason in itself. Judge architecture problems by their actual architectural effect. Missing current use is no sufficient reason to remove something; hypothetical future use is no sufficient reason to keep it.


## Lessons from AR-1a that bind this package

* AR-1a needed five corrections, all of one class: a cell or sentence claiming that a test *secures* a rule when the cited test did not exercise the rule's subject, and absolutes ("only", "never", "all") stated without an exhaustive check. For every "secured by" statement, open the cited test and confirm it exercises the subject; otherwise mark it `[H]` or name the real test or the gap. Qualify every absolute or back it with a stated exhaustive measurement.
* Reuse, do not redo: read the package documents already on `main` first (`README.adoc`, `01-method-and-static-survey.adoc`, `02-semantic-core-and-program-interpreter.adoc` and the two AR-1a review artifacts, including their open items). They hold the module inventory, the measurement script and the import graph. Cite them by section instead of repeating them; where your reading contradicts them, record the discrepancy explicitly (a section "Discrepancies against AR-1a and other documents") instead of silently overriding.
* Use the same per-component contract schema as AR-1a document 02: responsibility and delimitation; input and input contract; essential processing; output and error states; public interface; dependencies and permitted directions; side effects; trust and authority boundaries; realization in the repository; existing tests and guards; protection gaps.

## What to produce (files exactly as scoped)

Directory `docs/warm_storage/post-beta-planning/architecture-reconstruction/` (exists; documents 01 to 06 describe the components -- reuse their component names and identifiers). AsciiDoc; PlantUML as plain `[source,plantuml]` listing blocks; informative and non-authorizing (say so in each header).

1. `README.adoc` -- extend the index with the AR-1d rows and status.
2. `07-test-architecture-and-component-map.adoc` -- a reliable assignment of the tests (all 186 files under `tests/`, by directory, file, and where useful by test group) to the components and cross-component functions of documents 02 to 06. Establish it mechanically where possible (`ast`-based import and call analysis of the test files, fixtures and `conftest.py`, direct imports of `workflow_coordinator.*`, subprocess/CLI entry points, shared helper modules) and state per assignment how it was derived (`[M]`) or read (`[V]`). Cover: existing coverage of each identified component and interface (including components with weak or no direct tests); dependencies through shared fixtures, helper modules and indirect calls (a test that imports one module but drives many through the CLI or a lifecycle fixture is *not* local to that module); runtime-heavy groups; tests depending on processes, Git, bubblewrap, network sandboxes or inherited environment (SIGINT, `TMPDIR`, offline wheel bundle); the architecture tests under `tests/architecture/` and their actual effectiveness (what a violation would take to be caught); and the risks that a later change of the package structure creates for these guards and tests (what a rename, split or move would break, mechanically).
3. `08-differentiated-qualification-options.adoc` -- from that map, analyse under which conditions a change confined to a sufficiently isolated component could be qualified per Hop with a smaller, reliably determined test scope, while the full suite stays at the integration and release boundary. Develop options (for example a component-to-test-selection rule derived from the import/fixture closure, test tiers, change-scope determination) with their preconditions, failure modes, what each would require to be sound, and what evidence would show it unsound. Treat the fallback explicitly: how to fall back to the full suite when the change scope cannot be determined safely. Relate every option to the binding authorities (`scripts/gates.yaml`, the `make test` gate, the Commission evidence contract, the 1500 s per-command cap). **No change of the binding gate contract, the test selection or any timeout is authorized or proposed as decided**: present options, a recommendation and the open decisions for the maintainer, nothing more.
4. `ar1d-broad-review.adoc` and `ar1d-focused-review.adoc` -- the review artifacts.

## Operator measurement (data you cannot produce yourself: the suite cannot run in your view)

The Level-1 operator ran the complete required suite once, alone on the machine, at code state `a4743749`: `python3 -m pytest -q --durations=0` with the verified offline wheel bundle, exit 0, wall clock 1373 s, summed test-call time 1359 s over 7103 test cases in 186 files, single process; other users' background load was low (load average about 2 before the start). It is one measurement, not a benchmark: no repetition, the figures carry unknown run-to-run variation, and per-file sums are call times from the JUnit report (setup/teardown and collection are not attributed to files). Cite it as `[M-op]` with that provenance and never as a guarantee; where a conclusion depends on exact seconds, say so. The aggregates:

SUMMED test-call time 1359 s over 7103 test cases, 186 files; wall clock 1373 s (single process, run alone; machine load average ~2 from other users before start); suite exit 0

BY DIRECTORY (tests, seconds, share)
tests/unit                       6424      948  69.8%
tests/integration                 363      369  27.2%
tests/architecture                277       23   1.7%
tests/mcp_reference_server         39       18   1.3%

TOP 40 FILES by time (tests, seconds, share, cumulative share)
tests/unit/test_quiescent_interruption_lifecycle.py                       65     101   7.5%   7.5%
tests/integration/test_consumer_demo_kit.py                               34      98   7.2%  14.7%
tests/integration/test_release_rehearsal.py                               49      72   5.3%  20.0%
tests/integration/test_release_q1_rehearsal.py                             6      67   4.9%  24.9%
tests/unit/test_lifecycle_controller.py                                   73      63   4.6%  29.5%
tests/unit/test_hop_completion_lifecycle.py                               20      63   4.6%  34.2%
tests/unit/test_operator.py                                              162      60   4.4%  38.6%
tests/unit/test_mechanical_recovery_lifecycle.py                          34      58   4.3%  42.9%
tests/unit/test_budget_extension_lifecycle.py                             35      53   3.9%  46.8%
tests/unit/test_unstarted_continuation_redrive.py                         37      53   3.9%  50.7%
tests/unit/test_postrun_lifecycle.py                                      35      38   2.8%  53.5%
tests/unit/test_evidence_process_lifecycle.py                             18      28   2.0%  55.5%
tests/unit/test_lifecycle_crash_matrix.py                                 22      27   2.0%  57.5%
tests/unit/test_mcp_bridge.py                                             55      24   1.8%  59.3%
tests/integration/test_beta_e2e_fake_provider.py                           9      21   1.6%  60.9%
tests/integration/test_robust_v2_e2e_fake_provider.py                      6      21   1.5%  62.4%
tests/unit/test_execution_expectation_launch.py                           40      20   1.5%  63.9%
tests/unit/test_claude_adapter_conformance.py                             34      16   1.2%  65.1%
tests/integration/test_git_read_bwrap.py                                  59      16   1.2%  66.3%
tests/unit/test_frontdoor_init_plan.py                                    47      16   1.2%  67.4%
tests/unit/test_archive_port.py                                           55      14   1.1%  68.5%
tests/unit/test_preservation_lifecycle.py                                 11      14   1.0%  69.5%
tests/integration/test_retrieval_bwrap.py                                 17      14   1.0%  70.5%
tests/unit/test_pacing_lifecycle.py                                       20      13   1.0%  71.5%
tests/unit/test_hop_evidence_diagnostic_context.py                        92      13   1.0%  72.5%
tests/mcp_reference_server/test_reference_server.py                       28      13   0.9%  73.4%
tests/unit/test_mcp_bridge_server.py                                      32      13   0.9%  74.4%
tests/unit/test_frontdoor_skill.py                                        54      12   0.9%  75.3%
tests/unit/test_release_state.py                                         135      12   0.9%  76.2%
tests/integration/test_execution_boundary_dispatch.py                     22      12   0.9%  77.1%
tests/unit/test_mcp_bridge_client.py                                      30      12   0.9%  77.9%
tests/unit/test_release_q1_prepare.py                                     46      11   0.8%  78.7%
tests/unit/test_evidence_recovery_characterization_s1.py                  10      10   0.8%  79.5%
tests/unit/test_archive_retention.py                                      31      10   0.7%  80.2%
tests/unit/test_retrieval_core.py                                         80      10   0.7%  80.9%
tests/unit/test_slice5b.py                                                54       9   0.6%  81.6%
tests/unit/test_wfc_test_inputs.py                                        79       8   0.6%  82.2%
tests/unit/test_api_access.py                                            152       8   0.6%  82.7%
tests/integration/test_work_area_bwrap.py                                  6       7   0.5%  83.3%
tests/architecture/test_bp1_identity.py                                    4       7   0.5%  83.8%

TOP 25 TESTS
   21.3 tests.integration.test_consumer_demo_kit::test_throwaway_home_stays_empty_through_a_full_rehearsal_sequence
   21.0 tests.integration.test_release_rehearsal::test_the_rehearsal_drives_every_state_of_the_target_process
   20.2 tests.integration.test_release_rehearsal::test_every_injected_fault_ends_in_its_named_halt[Staged wheel replaced by a diff
   13.7 tests.integration.test_release_q1_rehearsal::test_two_accepted_runs_pass_and_the_record_is_deterministic_and_path_free
   13.6 tests.integration.test_release_q1_rehearsal::test_the_verifier_fails_each_tampered_run_and_names_the_check
   10.9 tests.integration.test_release_q1_rehearsal::test_a_non_accepting_review_is_failed_and_never_passed
   10.7 tests.integration.test_release_q1_rehearsal::test_the_scripted_provider_is_the_only_provider_and_no_network_is_used
   10.1 tests.integration.test_release_q1_rehearsal::test_a_scope_stop_is_failed_and_never_passed
    8.5 tests.integration.test_retrieval_bwrap::test_a_snapshot_at_the_text_limit_builds_and_one_more_byte_refuses
    8.2 tests.integration.test_release_q1_rehearsal::test_a_refused_probe_is_not_run_and_never_passed
    8.0 tests.unit.test_evidence_process_lifecycle::test_timeout_does_not_hang_on_a_descendant_that_escaped_the_group_holding_the_pi
    7.3 tests.integration.test_consumer_demo_kit::test_t2_farewell_end_state_matches_ac5
    7.2 tests.integration.test_consumer_demo_kit::test_rehearsal_does_not_depend_on_a_host_git_identity[t2-farewell]
    6.9 tests.architecture.test_offline_distribution::test_clean_isolated_distribution_and_wheel_install
    6.1 tests.architecture.test_bp1_identity::test_installed_identity_and_real_preflight
    6.0 tests.integration.test_consumer_demo_kit::test_rehearse_each_scenario_returns_zero_with_the_expected_classification_and_ex
    6.0 tests.integration.test_consumer_demo_kit::test_rehearse_refuses_when_wfc_is_not_found_and_a_retry_with_a_working_wfc_still
    5.9 tests.integration.test_consumer_demo_kit::test_t3_scope_stop_and_probe_refusal_end_states_match_ac6
    5.6 tests.integration.test_consumer_demo_kit::test_robust_phase_choices_match_preview_provider_argv_and_archived_evidence
    5.1 tests.unit.test_claude_adapter_conformance::test_nonzero_valid_looking_output_and_timeout_partial_output_are_transport_only
    5.0 tests.unit.test_evidence_process_lifecycle::test_timeout_ends_a_sigterm_ignoring_descendant_and_drains_partial_output
    5.0 tests.unit.test_claude_adapter_conformance::test_subprocess_tmpdir_is_cleaned_up_even_on_timeout
    5.0 tests.unit.test_claude_adapter_conformance::test_network_profile_never_retries_with_weaker_permissions[timeout]
    4.7 tests.integration.test_consumer_demo_kit::test_rehearsal_does_not_depend_on_a_host_git_identity[t3-scope-stop]
    4.5 tests.integration.test_beta_e2e_fake_provider::test_happy_path_cli_init_plan_run_yes_status_audit_report_archives_automatically

DISTRIBUTION: tests >=10 s: 8  >=1 s: 385  <0.1 s: 5391

The complete per-file table (seconds, test count, file), sorted by time:

  101.3s   65 tests/unit/test_quiescent_interruption_lifecycle.py
   98.3s   34 tests/integration/test_consumer_demo_kit.py
   71.9s   49 tests/integration/test_release_rehearsal.py
   67.1s    6 tests/integration/test_release_q1_rehearsal.py
   62.7s   73 tests/unit/test_lifecycle_controller.py
   62.7s   20 tests/unit/test_hop_completion_lifecycle.py
   60.3s  162 tests/unit/test_operator.py
   58.4s   34 tests/unit/test_mechanical_recovery_lifecycle.py
   53.2s   35 tests/unit/test_budget_extension_lifecycle.py
   53.0s   37 tests/unit/test_unstarted_continuation_redrive.py
   38.0s   35 tests/unit/test_postrun_lifecycle.py
   27.5s   18 tests/unit/test_evidence_process_lifecycle.py
   26.6s   22 tests/unit/test_lifecycle_crash_matrix.py
   24.3s   55 tests/unit/test_mcp_bridge.py
   21.5s    9 tests/integration/test_beta_e2e_fake_provider.py
   20.9s    6 tests/integration/test_robust_v2_e2e_fake_provider.py
   20.0s   40 tests/unit/test_execution_expectation_launch.py
   16.2s   34 tests/unit/test_claude_adapter_conformance.py
   16.1s   59 tests/integration/test_git_read_bwrap.py
   15.8s   47 tests/unit/test_frontdoor_init_plan.py
   14.3s   55 tests/unit/test_archive_port.py
   14.2s   11 tests/unit/test_preservation_lifecycle.py
   13.9s   17 tests/integration/test_retrieval_bwrap.py
   13.5s   20 tests/unit/test_pacing_lifecycle.py
   13.4s   92 tests/unit/test_hop_evidence_diagnostic_context.py
   12.6s   28 tests/mcp_reference_server/test_reference_server.py
   12.6s   32 tests/unit/test_mcp_bridge_server.py
   12.4s   54 tests/unit/test_frontdoor_skill.py
   12.1s  135 tests/unit/test_release_state.py
   12.0s   22 tests/integration/test_execution_boundary_dispatch.py
   11.6s   30 tests/unit/test_mcp_bridge_client.py
   11.4s   46 tests/unit/test_release_q1_prepare.py
   10.4s   10 tests/unit/test_evidence_recovery_characterization_s1.py
    9.8s   31 tests/unit/test_archive_retention.py
    9.6s   80 tests/unit/test_retrieval_core.py
    8.6s   54 tests/unit/test_slice5b.py
    8.0s   79 tests/unit/test_wfc_test_inputs.py
    7.6s  152 tests/unit/test_api_access.py
    7.1s    6 tests/integration/test_work_area_bwrap.py
    6.9s    4 tests/architecture/test_bp1_identity.py
    6.9s    1 tests/architecture/test_offline_distribution.py
    6.9s   27 tests/unit/test_durable_artifact_semantic_stop.py
    6.7s  104 tests/architecture/test_gate_coverage.py
    6.6s   56 tests/unit/test_release_q1_verify.py
    6.4s   19 tests/integration/test_retrieval_dispatch.py
    5.9s   17 tests/integration/test_git_read_dispatch.py
    5.6s   16 tests/integration/test_retrieval_server_process.py
    5.6s    9 tests/integration/test_required_inputs_prelaunch.py
    5.6s   11 tests/mcp_reference_server/test_conformance_cases.py
    4.8s   54 tests/unit/test_execution_expectation_handover.py
    4.8s   55 tests/unit/test_hop_journal.py
    4.6s  104 tests/unit/test_wfc_presentations.py
    4.6s   11 tests/unit/test_mcp_service_dispatch_frame.py
    4.4s   22 tests/unit/test_development_dispatch.py
    4.4s   13 tests/integration/test_git_read_server_process.py
    4.3s   30 tests/unit/test_slice4.py
    4.3s   52 tests/unit/test_claude_api_usage_execute_s4.py
    4.2s   10 tests/unit/test_frontdoor_emit_request.py
    4.2s   35 tests/unit/test_retrieval_server.py
    4.1s    2 tests/integration/test_s5_ignored_state_e2e.py
    4.1s   49 tests/unit/test_wfc_hed_baseline.py
    4.0s   15 tests/unit/test_work_area_lifecycle.py
    3.9s   52 tests/unit/test_frontdoor_prepare_checkout.py
    3.5s    6 tests/unit/test_retrieval_dispatch_frame.py
    3.5s    6 tests/integration/test_mcp_bridge_process.py
    3.3s   33 tests/unit/test_slice4b_git_authority.py
    3.3s   52 tests/unit/test_git_facts.py
    3.3s   47 tests/unit/test_slice3_vertical.py
    3.3s    9 tests/unit/test_report_repository_resolution.py
    3.1s   71 tests/unit/test_a2_evidence_commands.py
    2.7s    6 tests/unit/test_git_read_dispatch_frame.py
    2.6s   10 tests/unit/test_context_view_lifecycle.py
    2.5s   70 tests/unit/test_context_view.py
    2.5s   90 tests/unit/test_report.py
    2.5s   40 tests/unit/test_s5_ignored_state.py
    2.4s   65 tests/unit/test_release_tooling.py
    2.4s   68 tests/unit/test_release_closure.py
    2.4s    8 tests/unit/test_s3_restart_context.py
    2.3s    8 tests/unit/test_hop_context_authorization_facts.py
    2.2s   26 tests/unit/test_effective_read_view_rendering.py
    2.1s  111 tests/unit/test_consumer_compiler.py
    2.1s   10 tests/architecture/test_package_boundaries.py
    2.1s   23 tests/unit/test_evidence_journal_durability.py
    2.0s   72 tests/unit/test_structured_commit_messages.py
    2.0s    4 tests/unit/test_execution_binding_drift_reproduction.py
    2.0s   49 tests/integration/test_execution_boundary_bwrap.py
    1.9s    6 tests/unit/test_context_view_dispatch_frame.py
    1.8s   13 tests/unit/test_wfc_self_development.py
    1.7s   14 tests/unit/test_git_read_runner_pin.py
    1.7s  122 tests/unit/test_agent_skill_content.py
    1.6s    7 tests/unit/test_init_evidence.py
    1.6s   66 tests/unit/test_git_read_integration.py
    1.6s   63 tests/unit/test_launch_golden_baseline.py
    1.5s    4 tests/unit/test_pytest_temp_storage.py
    1.5s   14 tests/unit/test_postrun_archive.py
    1.5s   12 tests/integration/test_context_view_bwrap.py
    1.3s   25 tests/unit/test_bounded_path_commit.py
    1.2s  117 tests/unit/test_mcp_service_declaration.py
    1.1s   14 tests/unit/test_memory_workbook.py
    1.1s   46 tests/unit/test_retrieval_integration.py
    1.1s   30 tests/unit/test_git_read_server.py
    1.0s   36 tests/unit/test_boundary_is_config_only.py
    1.0s   19 tests/unit/test_wfc_doc_catalog.py
    0.9s    4 tests/unit/test_wfc_docs_render.py
    0.9s   56 tests/unit/test_hop_completion_planner.py
    0.9s   18 tests/unit/test_candidate_preservation.py
    0.9s   91 tests/unit/test_release_gate.py
    0.8s   14 tests/unit/test_operator_admit_parsed.py
    0.8s  185 tests/unit/test_git_read_core.py
    0.8s   34 tests/unit/test_execution_boundary_dispatch_preflight.py
    0.7s    3 tests/unit/test_archive_equivalence.py
    0.7s    6 tests/unit/test_proof_harness.py
    0.7s   70 tests/unit/test_report_status_coverage.py
    0.7s   53 tests/unit/test_required_inputs.py
    0.7s   17 tests/unit/test_audit_privacy.py
    0.7s   21 tests/unit/test_claude_working_directory_variable.py
    0.6s  163 tests/unit/test_serialization.py
    0.5s   62 tests/unit/test_mcp_service_dispatch.py
    0.5s   10 tests/unit/test_archive_retry_integrity.py
    0.5s    1 tests/integration/test_context_view_dispatch.py
    0.4s   12 tests/unit/test_archive_safety.py
    0.4s   10 tests/unit/test_codex_adapter_smoke.py
    0.4s   27 tests/unit/test_commit_intent_schema_description.py
    0.3s    3 tests/integration/test_api_key_bwrap.py
    0.3s   22 tests/unit/test_implementation_identity_provenance.py
    0.3s    2 tests/architecture/test_historical_governance_parse.py
    0.3s   33 tests/unit/test_codex_adapter_conformance.py
    0.3s   66 tests/unit/test_context_view_boundary.py
    0.3s   10 tests/unit/test_robust_v2_program.py
    0.3s   72 tests/unit/test_release_credential.py
    0.3s   61 tests/unit/test_provider_state.py
    0.3s   96 tests/unit/test_audit_projection.py
    0.2s    5 tests/architecture/test_product_invariants.py
    0.2s   87 tests/unit/test_execution_boundary_config.py
    0.2s   17 tests/unit/test_lifecycle_journal.py
    0.2s  130 tests/unit/test_development_environment.py
    0.2s    6 tests/unit/test_index_copy_mtime.py
    0.2s   32 tests/unit/test_wfc_skill_host_probe.py
    0.2s   95 tests/unit/test_reducer.py
    0.2s    2 tests/integration/test_development_resources_bwrap.py
    0.2s  186 tests/unit/test_environment_composition.py
    0.2s  103 tests/architecture/test_runnable_shell_examples.py
    0.2s    1 tests/integration/test_provider_state_bwrap.py
    0.1s   53 tests/unit/test_persistence.py
    0.1s    3 tests/unit/test_wfc_snapshot.py
    0.1s  125 tests/unit/test_credential_selectors.py
    0.1s   32 tests/unit/test_audit_usage_accounting_s4.py
    0.1s   54 tests/unit/test_execution_launcher.py
    0.1s   79 tests/unit/test_dispatch_hold.py
    0.0s   10 tests/unit/test_wfc_gate_timing.py
    0.0s   13 tests/unit/test_usage_persistence.py
    0.0s    2 tests/integration/test_nested_claude_bwrap_qualification.py
    0.0s    1 tests/unit/test_neutral_consumer_evidence.py
    0.0s   91 tests/unit/test_provider_limits.py
    0.0s   18 tests/architecture/test_replays.py
    0.0s   27 tests/unit/test_artifact_directory_preparation.py
    0.0s   74 tests/unit/test_resource_plan.py
    0.0s   28 tests/unit/test_work_area.py
    0.0s   22 tests/unit/test_evidence_config.py
    0.0s   12 tests/unit/test_self_development_consumer_config.py
    0.0s    3 tests/architecture/test_manual_standalone_links.py
    0.0s   22 tests/unit/test_mcp_sidecar_common.py
    0.0s   15 tests/unit/test_codex_native_sandbox.py
    0.0s   88 tests/unit/test_pacing.py
    0.0s   37 tests/unit/test_hop_completion_reducer.py
    0.0s   51 tests/unit/test_budget_extension_reducer.py
    0.0s    4 tests/unit/test_quickstart_commands.py
    0.0s   11 tests/unit/test_evidence_resolution_diagnostics.py
    0.0s   19 tests/unit/test_a1_admission.py
    0.0s   19 tests/unit/test_archive_conformance.py
    0.0s    3 tests/unit/test_archive_provider_channel.py
    0.0s    4 tests/unit/test_release_version_surface.py
    0.0s    4 tests/architecture/test_tutorial_kit_quotes.py
    0.0s   11 tests/unit/test_audit_user_name_match.py
    0.0s   23 tests/unit/test_claude_adapter_usage.py
    0.0s   15 tests/unit/test_codex_adapter_usage.py
    0.0s    7 tests/architecture/test_consumer_tutorial_pages.py
    0.0s   16 tests/architecture/test_operator_notes_convention.py
    0.0s    7 tests/unit/test_git_read_server_g2.py
    0.0s   17 tests/unit/test_a3_operating_contract.py
    0.0s   24 tests/unit/test_quiescent_interruption_reducer.py
    0.0s   23 tests/unit/test_recovery_routing_reducer.py
    0.0s    5 tests/unit/test_review_route_semantics_prompt.py
    0.0s    3 tests/integration/test_claude_adapter_live_smoke.py
    0.0s   46 tests/unit/test_claude_usage_extraction_s4.py
    0.0s   42 tests/unit/test_usage_model.py

Observations to test, not to inherit: the measurement contradicts the working hypothesis that the cost sits mainly in process-spawning integration tests -- `tests/unit` accounts for about 70 percent of the summed time and the *lifecycle* test files (many tests of the lifecycle controller, each building run state) form the largest cluster; the integration directory carries about 27 percent, concentrated in a few rehearsal files. Establish what a lifecycle test actually exercises (which components it drives) before drawing component-level conclusions from file names.

## Evidence labels (use on every non-trivial statement)

* `[V]` verified by reading the cited source: give `path:line`.
* `[M]` measured by a script you ran: state the command (an `ast`-based analysis run with the provided Python, output to stdout only; write no scratch file inside the checkout) so a reviewer can rerun it.
* `[H]` working hypothesis, not verified; say what would verify it.
* `[G]` evidence gap: something relevant you could not establish.

A reviewer will check claims against the source independently. A confident wrong statement is a defect; an honest `[H]` or `[G]` is not. Cite line numbers from the files as they are here. Do not copy statements from earlier documents without verifying them: documents (including the FTR, `docs/technical_model/`, `docs/architecture.md` and the handoff-style notes) may be stale. Where they differ from the code, record the discrepancy explicitly in a section "Discrepancies against existing documents".

## How to work

* The source is large (about 39,000 lines in `src/workflow_coordinator`); read selectively and systematically. Use `ast` to compute imports, public names and definitions; read the cores (`model.py`, `reducer.py`, `commissioning.py`) closely, others by interface and entry points. State in the method section what you read closely and what you only surveyed mechanically, so the review can target the weakly covered parts.
* Use the provided Python for read-only analysis. Do not run `make`, the test suite or any gate: the Coordinator runs the declared evidence (`make lint`, `make format-check`, `make docs-render`) after your Hop. Do not report `blocked` because a tool is missing from your view.
* Keep each document coherent and navigable (table of contents, stable section anchors, cross-references with `xref:` or relative `link:` that resolve). A broken reference or an AsciiDoc warning fails the strict render.
* No company-specific content. No credentials. German is not required; write in English like the other documents of the repository.

## Rules

Commit only through a `CommitIntent`, with file-exact paths naming only files you changed in that Hop, one regular file per path, never a directory. Its `subject` is one Conventional-Commit line (for example `docs(architecture): static survey and semantic core of the as-is architecture`); the Coordinator adds the work-item and Hop suffix and trailers. Run no Git write command, and do not change directory in a Bash call. Leave no untracked or ignored file other than the scoped ones. A stale or out-of-scope statement you uncover is reported as a note in a `completed` result, never as an escalation combined with a `CommitIntent` (that combination stops the Run mechanically). If you change nothing in a file, do not name it in a CommitIntent.

Reviewers: verify independently against source and tests, not against plausibility of the text. For each document check a meaningful sample of the `[V]` claims by reading the cited lines, rerun at least the import-graph measurements, and test the central structural claims (component boundaries, the program-versus-interpreter inventory, the guard descriptions) against the code. Record in your review artifact: verified statements, deviations found, open hypotheses, and evidence gaps. A defect is a false or misleading design-relevant claim, an unsupported absolute, an inconsistency between the documents, a missing required element of the structure above, or a render failure. Observations that need no change are non-blocking. Always write the review artifact, also when escalating.

## Acceptance

README, documents 07 and 08 and the review artifacts exist, render strictly, state the as-is reference and the provenance of the operator measurement, carry evidence labels, contain a test-to-component map covering all 186 test files with a stated derivation, the analysis of shared-fixture and indirect dependencies, the analysis of the architecture guards and of the risks of a later package-structure change, and the qualification options with preconditions, fallback to the full suite and open maintainer decisions -- without proposing any change to a gate, test selection or timeout as decided. The independent broad review verified the central claims (the map's derivation, the guard analysis, the measurement use) against the repository and found no remaining blocking defect; `make lint`, `make format-check` and `make docs-render` pass.

## Withheld authority

No push, tag, release, publication, configuration change, Runtime promotion, skill installation, integration into `main`, change of any gate or test, change to `src/`, `tests/` or `scripts/`, widening of scope, or authorization of another Work Item.

## Default escalation

Record an uncertainty in the handoff with a recommendation and continue. Stop only if the Work Item cannot be completed inside scope, and say precisely why. A durable review artifact is always written, also when escalating.
