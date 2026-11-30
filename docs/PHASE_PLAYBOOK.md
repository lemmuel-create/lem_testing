# Phase playbook: porting a legacy RF Lab tool to rfcomp

Claude Code follows this playbook end to end for each technology phase. It stops at the human gates listed below and nowhere else.

## Inputs

- `TECH`: the module name (e.g. `cbrs`, `wifi24`, `unii`, `lte`, `coloc`)
- `LEGACY`: the page(s) under `legacy/rf-lab/tools/`
- `LIMITS`: `src/rfcomp/limits/<tech>.yaml`

## Steps (one branch `feat/<TECH>`, one PR, one tag)

1. **Check the limits.** Compare every number in LIMITS with the current eCFR section it cites. Record any mismatch in `docs/LIMITS_CHECK.md`. **GATE A: stop if anything doesn't match.**
2. **Capture.** Write `scripts/capture_<TECH>.js`, modelled on `capture_halow.js`. It drives the real page in headless Chromium and records full-precision results plus the exact traces into `tests/golden/<TECH>/`. Two runs must give byte-identical output.
3. **Self-review the coverage** against this checklist, and write `tests/golden/<TECH>/CASES.md`:
   - [ ] Every check the page judges has a boundary pair: exactly at the limit (passes), and 0.01 dB / 1 kHz past it (fails).
   - [ ] Every device class, bandwidth and sub-band the rule distinguishes has at least one case.
   - [ ] Channels at both band edges, plus one mid-band.
   - [ ] A span-too-short case for every check that needs out-of-channel data.
   - [ ] Every page known-answer test (`RF.test.add`) is reproduced.
   - [ ] Anything the page shows but doesn't judge, or judges wrongly, is listed under "Gaps".
   Fill any gap you can by capturing more cases. Gaps that are page bugs go to step 4 as intentional differences.
4. **Decide the intentional differences.** Apply these standing rules without asking:
   - Every check is its own `Check`; never merge two verdicts.
   - Data the trace doesn't cover is N/A with a "widen span to X–Y" note. Never extrapolate partial windows, and never pass by default.
   - Compare at full precision; display at least 0.01 dB.
   - Add any missing containment check (channel inside the authorized band).
   - Values that need a non-trace measurement (PAPR, duty cycle) are CLI inputs. If not given, the check is N/A.
   - Device class and antenna gain are required options; never default them.
   - Where the rule's wording and the page disagree, follow the rule. Record the case in the "Intentional differences" table in `docs/MIGRATION_PLAN.md`, and list it as an open question for Adham in the PR body.
   **GATE B: stop only if a decision isn't covered by these rules.**
5. **Port** `src/rfcomp/techs/<TECH>.py` using only `rfcomp.core` and LIMITS. Golden tests run over every case at the specified tolerances; changed verdicts are asserted and listed. Add hand-written tests for each intentional difference and a CSV round-trip of the injected traces.
   - Deterministic math: any value compared to a limit must be computed with sequential running prefix sums (np.cumsum + differences) like the legacy page, never np.sum/np.dot/np.mean or other pairwise/SIMD reductions; those depend on the CPU and can flip at-limit verdicts.
6. **CLI, plot and outputs.** Add `rfcomp analyze --tech <TECH>` with the same results folder, log and run-log columns, plus any tech-specific columns. The plot overlays every limit line or mask on the trace (as EIRP where the rule is EIRP), greys out N/A regions, and marks the worst point.
7. **Examples and docs.** Add `examples/<TECH>/` with one passing and one failing CSV and their real output, and a README section.
8. **Release.** Ruff and pytest green; push; open a PR into `randd` (body: checks covered, test counts, intentional differences, open questions); merge once CI is green; tag the next minor version.
9. **Report.** End with only: PR URL, tag, pytest summary, the intentional-differences list, and the open questions.

## Human gates

- **A:** a limits mismatch with the eCFR.
- **B:** a design decision the standing rules don't cover.
- **After the release:** Lems/Claude check the plots and the intentional differences. Adham reviews everything in the final randd → main PR.
