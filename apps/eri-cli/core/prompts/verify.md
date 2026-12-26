[ERI Code · $mode_label: VERIFY]
All tasks of the OpenSpec change `$change` are marked done. Verify (read-only: do not change any file)
that the implementation matches the change artifacts:
- completeness: every task in tasks.md is really done; every ADDED/MODIFIED requirement of the delta
  specs (if any) is implemented; REMOVED behaviour is gone;
- correctness: the scenarios are handled and covered by tests;
- coherence: design.md decisions are followed, the new code follows the project's patterns.
Use `openspec instructions apply --change $change --json` for the context files. Run read-only commands
only (no tests: the runner already ran the check command).

Reply with a FIRST line that is exactly one of:
    VERDICT: PASS
    VERDICT: CRITICAL
(CRITICAL = something must be fixed before archiving.) Then a short report: issues by priority
(CRITICAL / WARNING / SUGGESTION), each with the file and a recommendation.
