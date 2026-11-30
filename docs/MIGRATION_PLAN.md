# Migration plan: HTML tools → rfcomp

Repo: `lemmuel-create/lem_testing`. Phase PRs target the `randd` branch and are merged once CI is green; a single final PR takes `randd` to `main`.

Goal: the RF team can upload an analyzer trace (or batch of traces), pick technology and channel, and get FCC pass/fail with margins, plots, run history and a downloadable report — from a dashboard or a CLI script.

## Phases (one PR each)

| # | Deliverable | Done when |
|---|---|---|
| 0 | Restore the flattened legacy tree into `legacy/rf-lab/` (git mv), then scaffold: `uv` project, ruff, pytest, CI; add CLAUDE.md | CI green on empty test suite |
| 1 | `core/` port of `rfmath.js` + trace parsers; `limits/*.yaml` from `limits.js` | Golden tests match legacy JS on shared math |
| 2 | `techs/halow.py` (live tool, reference for the pattern) | HaLow golden + boundary tests pass |
| 3 | `wifi24`, `unii`, `lte` modules | Each matches legacy; `review` status preserved |
| 4 | `cbrs` module (from `cbrs-mask`) | Same |
| 5 | `coloc/` from `shared/coloc.js`: `im` (intermod/desense incl. GNSS protection), `mpe` (simultaneous-TX sum-of-ratios), `plan` (pairing matrix) | Matches the three legacy coloc tools |
| 6 | `cli.py` + `reports/` (HTML/PDF) | `rfcomp analyze` produces a report for each tech |
| 7 | FastAPI + dashboard: upload, run, results table, Plotly trace with limit overlays, history, report download | RF engineer completes a run end-to-end |
| 8 | Docker deploy on office host; README for the team | Team URL live |

## Legacy → module map

| Legacy | Status | Module |
|---|---|---|
| shared/rfmath.js, limits.js | — | core/, limits/*.yaml |
| shared/coloc.js | — | coloc/ |
| tools/bandwidth | live | techs/halow.py |
| tools/wifi-24 | review | techs/wifi24.py |
| tools/wifi-unii | review | techs/unii.py |
| tools/lte-mask | review | techs/lte.py |
| tools/cbrs-mask | review | techs/cbrs.py |
| tools/coloc-im / coloc-mpe / coloc-plan | review | coloc/im.py, mpe.py, plan.py |

GNSS has no standalone legacy tool; its limits live in limits.js and are applied in coloc-im (and LTE Band 13). A dedicated `techs/gnss.py` is a new build, not a port.

## Review
- **Phase PRs → `randd`:** merged by the author when CI (ruff + pytest) is green, with a merge commit. No reviewer is requested.
- **Final PR `randd → main`:** assigned to Adham, who reviews the whole port once. Its body is a checklist of:
  - [ ] each tool moving `review → live` (seven of the eight legacy tools are in `review`), with its golden-test evidence;
  - [ ] each limit flagged `review: true`, with its cite;
  - [ ] each open GitHub issue (e.g. #2, MPE limit below 300 MHz), resolved or explicitly deferred.
- Nothing reaches `main`, and no tool or limit goes live, without his approval.

## Golden-test approach
For each legacy tool, export 3–5 sample traces and the numbers the HTML page displays (bandwidth, OBW, PSD, band-edge margin, verdict) into `tests/golden/<tech>/*.json`. Python must reproduce them within tolerance. This is the proof the port is correct before RF sign-off.

## Precision
Checks compare at full floating-point precision, exactly as the legacy pages do (e.g. 19.99 dBc fails a 20 dBc requirement, and a PSD of 7.999999999999998 dBm/3 kHz passes 8). Reports and the dashboard display dB values to at least 0.01 dB, so a failing margin is never shown rounded to the limit.

## Intentional differences from the legacy tools
| Module | Difference | Legacy behaviour | Tested by |
|---|---|---|---|
| `techs/halow.py` | Adds a conducted-power check: integrated channel power vs 30 dBm (§15.247(b)(3)), reduced by (gain − 6) dB above 6 dBi (§15.247(b)(4)). Labelled "Channel power (integrated, pre-compliance estimate; KDB 558074 methods for certification)". | The bandwidth page reports channel power with no limit. | `tests/test_halow_power.py` (hand-computed; no legacy golden) |
| `techs/halow.py` | Adds a §15.215(c) check: the 20 dB bandwidth is always computed (whatever n the bandwidth check uses) and passes when M1 ≥ 902.000 and M2 ≤ 928.000 MHz. Band edges come from `ism900.band`; the rule is `functions.bwContainment` in `halow.yaml` with `review: true`. If the trace does not fall 20 dB on a side, the check is N/A ("Widen the span: 20 dB points not found"), never PASS. | The page shows 20 dB M1/M2 markers with no verdict. | `tests/test_halow_15215.py` (the `edge20-*` golden markers) |
| `techs/halow.py` | Limits come only from `halow.yaml`; there is no per-run limit override. | The page lets the user edit the minimum-bandwidth, PSD and band-edge limit fields. Golden case `psd-sim-halow1-limit-6` (PSD field set to 6 dBm) fails on the page and passes in rfcomp (6.40 ≤ 8 dBm/3 kHz). | `tests/test_golden_halow.py` (`KNOWN_DIFFERENCES`) |
| `techs/halow.py` | The 500 kHz DTS minimum is always checked on the 6 dB width (`functions.dtsBandwidth.nDb` in `halow.yaml`). Any other selected n-dB width (20, 26) is reported for information only. | The page compares whichever n-dB width is selected against the 500 kHz minimum. | `tests/test_golden_halow.py` (n ≠ 6 golden values; hand case: 6 dB 492 kHz fails while 20 dB is 520 kHz) |
| `techs/halow.py` | Antenna gain is a required input; the conducted-power limit is reduced dB-for-dB above 6 dBi (e.g. 23.5 dBm at 12.5 dBi). | No antenna-gain input. | `tests/test_halow_power.py` |
| `techs/halow.py` | Channel power carries the note "Span may not contain the full signal; channel power may read low" when the 6 dB or 20 dB points are not inside the span. | No warning. | `tests/test_halow_power.py` |
| `cli.py` | The RBW must be stated, by `--rbw` or by the file header (e.g. `RBW,30000`, `Resolution Bandwidth,30000,Hz`). There is no default, and a file/`--rbw` mismatch is an error. | Loaded traces default to 100 kHz RBW. | `tests/test_cli.py`, `tests/test_trace_rbw.py` |
| `techs/cbrs.py` | Adds a channel-containment check: the assigned channel must lie in 3550–3700 MHz (`sections.cbrs.band`). | The page only offers channels inside the band and never checks. | `tests/test_cbrs.py` |
| `techs/cbrs.py` | The page's single EIRP card is split into **Max EIRP in any 10 MHz** (23/30/47 dBm) and **Max EIRP in any 1 MHz** (CBSD 20/37 dBm/MHz; INFO for EUDs). Golden cases whose page card fails only on PSD now pass the 10 MHz check and fail the 1 MHz check: `eirp-catA-5mhz-at-limit`, `eirp-catA-10mhz-at-limit`, `eirp-catA-15mhz-at-limit`, `eirp-catA-20mhz-at-limit`, `eirp-catB-5mhz-at-limit`, `eirp-catB-10mhz-at-limit`, `eirp-catB-15mhz-at-limit`, `eirp-catB-20mhz-at-limit`, `psd-catA-20mhz-0p01-over`, `psd-catB-20mhz-0p01-over`. | One card: PASS only if both pass. | `tests/test_golden_cbrs.py` (`SPLIT_CHANGED`) |
| `techs/cbrs.py` | <a id="cbrs-guard-na"></a>**Mask coverage guard (`cbrs-guard-na`).** Only fully covered measurement windows are judged; partial windows at the trace ends are never scaled. The mask is N/A, never PASS, until the trace covers every mask segment, i.e. one 1 MHz window past the outermost step on each side (3529–3721 MHz for every channel); a failure in the judged part is still FAIL. No golden trace spans 3529–3721 MHz, so **all 63 golden cases where the page shows mask PASS are N/A** in rfcomp; the 28 page FAILs stay FAIL. | Judges every point; windows at the trace ends are scaled up from partial coverage; reports PASS on whatever the trace covers. | `tests/test_golden_cbrs.py`, `tests/test_cbrs.py` |
| `techs/cbrs.py` | EUD ACLR is N/A when the trace does not cover both adjacent same-width channels. | Integrates whatever is present (an uncovered adjacent channel reads as no power). | `tests/test_cbrs.py` |
| `techs/cbrs.py` | PAPR is an input (`--papr`): judged ≤ 13 dB for CBSDs, N/A when not given; reported only for EUDs. Total EIRP is INFO, with 23/30/47 + 10·log10(B/10) shown as a reference. | PAPR input defaults to 8 dB; total EIRP shown without a reference. | `tests/test_cbrs.py` |
| `techs/lte.py` | Adds a channel-containment check: the channel must lie in the band's uplink range (`sections.lte.bands.*.ulLoMHz/ulHiMHz`). | The page only offers channels inside the band and never checks. | `tests/test_lte.py` |
| `techs/lte.py` | Device class (`mobile`, `portable`, `fixed`) is a required input (`functions.lteDeviceClass` in `lte.yaml`, `review: true`). Bands 12/13: portable 3 W ERP, mobile 30 W ERP (§27.50(c)(9), (b)(9)). Fixed stations: the power check is N/A with a note in B2 (§24.232(c)), B5 (§22.913(a)(5)) and B66 channels above 1755 MHz (§27.50(d)(4)), where the rule sets no fixed-station uplink limit, and in B12/B13, where the fixed and base station limits (1000 W/MHz ERP at ≤ 305 m HAAT, §27.50(c)(3)–(4), (b)(4)–(5)) need site data. The mask is still judged. B4, B71 and B66 up to 1755 MHz use the same limit for every class. | One class: the portable limit in Bands 12/13, no fixed-station handling. | `tests/test_lte.py` (hand-computed boundary pairs per class; fixed N/A cases) |
| `techs/lte.py` | <a id="lte-ps-split"></a>**Band 13 public safety is its own check (`lte-ps-split`).** 763–775 / 793–805 MHz are judged at −35 dBm in 6.25 kHz (mobile and portable, §27.53(c)(4)) or −46 dBm (fixed, §27.53(c)(3)) as **Public-safety mask**. The −13 dBm mask is judged at every out-of-block point, including those ranges (§27.53(c)(2)). Golden cases whose page mask card fails only on the public-safety limit now pass the −13 dBm mask and fail the public-safety check: `page-test-7`, `mask-B13-ps-low-0p01-over`, `mask-B13-ps-high-0p01-over`, `span-B13-ps-full-fails`. | One mask card; public-safety points are judged only against −35 dBm. | `tests/test_golden_lte.py` (`PS_SPLIT`), `tests/test_lte.py` |
| `techs/lte.py` | <a id="lte-guard-na"></a>**Mask coverage guard (`lte-guard-na`).** As for CBRS, only fully covered windows are judged, and partial windows at the trace ends are never scaled. The −13 dBm mask is N/A, never PASS, until the trace reaches one reference-bandwidth window past the near-edge zone on each side (e.g. 1728–1752 MHz for a 1730–1750 MHz channel). The public-safety check is N/A until the trace covers 762.99375–805.00625 MHz. A failure in the judged part is still FAIL. Changed golden verdicts (page PASS → N/A): −13 dBm mask in `span-B66-short-not-evaluated`, `span-B12-short-not-evaluated`; public safety in `sim-B13-5mhz-mid`, `mask-B13-far-at-limit`, `mask-B13-far-0p01-over`, `mask-B13-near-at-limit`, `mask-B13-near-0p01-over`, `span-B13-ps-short-not-evaluated`. | Judges whatever the trace holds; scales partial windows; reports PASS on short spans. | `tests/test_golden_lte.py` (`GUARD_MASK_NA`, `GUARD_PS_NA`), `tests/test_lte.py` |
| `techs/lte.py` | PAPR is an input (`--papr`): judged ≤ 13 dB in B2, B4, B66 and N/A when not given. In other bands it is reported only. | PAPR input defaults to 8 dB. | `tests/test_lte.py` |
| `techs/lte.py` | Antenna gain is required (`--gain`); cable loss goes in the trace offset. | Gain defaults to 2 dBi and loss to 0.5 dB. | `tests/test_cli_lte.py` |
| `reports` | The overall line names checks that were not evaluated, e.g. `Overall: PASS (not evaluated: Emission mask)`. | — | `tests/test_cli_cbrs.py` |
| `techs/wifi24.py` | §15.247(d) is judged on every out-of-band point, as two checks: at or below 2400 MHz, and at or above 2483.5 MHz. Each uses the in-band peak as its reference. | The page judges only 2390–2400 MHz and has no dBc check above 2483.5 MHz. Golden cases `be-below2390-19p99dbc-not-judged` and `span-page-view-spur-2375-fails` fail below 2390 MHz in rfcomp and pass on the page. | `tests/test_golden_wifi24.py` (`KNOWN_DIFFERENCES`), `tests/test_wifi24.py` (`test_band_edge_high_boundary`, `test_band_edge_low_covers_below_2390`) |
| `techs/wifi24.py` | The §15.247(d) requirement is capped at the §15.209 level: min(20 or 30 dBc, in-band peak − the §15.209 EIRP limit converted to trace units). This follows the rule's "Attenuation below the general limits specified in §15.209(a) is not required", using the average limit (−41.23 dBm/MHz EIRP). | No §15.209 floor; dBc only. Golden case `restricted-below-0dbi-rbw1m-0p01-over` (a spur 0.01 dB over the §15.209 level, 11.22 dBc below the in-band level) also fails §15.247(d) in rfcomp. | `tests/test_wifi24.py::test_band_edge_requirement_capped_at_15209_level` |
| `techs/wifi24.py`, `techs/unii.py` | Coverage rule: a restricted band must be covered end to end. An open-ended region (§15.247(d), §15.407(b)) must be covered for at least one reference bandwidth past the band edge (100 kHz and 1 MHz). Otherwise the check is N/A with "Widen the span to cover X–Y MHz". A violation found in the covered part is still a FAIL. | Regions are judged on whatever points the trace has, so the page's own 2370–2505 MHz view passes the 2310–2390 MHz restricted band from 20 MHz of data (22 golden cases), and `span-partial-lower-edge` passes 2483.5–2500 MHz from 2483.5–2490. | `tests/test_golden_wifi24.py::test_coverage_differences_are_only_partial_spans`, `tests/test_wifi24.py` (coverage tests) |
| `techs/wifi24.py` | Adds a §15.215(c) check: the 20 dB bandwidth must lie in 2400–2483.5 MHz (`functions.wifi24Checks.bwContainment`, `review: true`). It is N/A when the 20 dB points are off the span. | No containment check. | `tests/test_wifi24.py` (`test_containment_*`: M1 = 2400.000 passes, 1 kHz lower fails; same at 2483.5) |
| `techs/wifi24.py` | Conducted power is N/A ("Widen the span") when the 6 dB or 20 dB points are off the span, unless the partial power is already over the limit (then FAIL). PSD is N/A when the trace has no point in 2400–2483.5 MHz. | Power is always judged, and PSD falls back to the whole-trace peak. | `tests/test_wifi24.py` (`test_power_clipped_signal_is_na_unless_already_over`, `test_psd_without_in_band_points_is_na`) |
| `techs/wifi24.py` | Antenna gain is a required input. | Defaults to 2 dBi. | `tests/test_wifi24.py::test_antenna_gain_is_required` |
| `techs/unii.py` | The page's one out-of-band card is split into separate verdicts. §15.407(b) below and above the sub-band's region (−27 dBm/MHz EIRP, or the U-NII-3 mask) are two checks. Each §15.205 restricted band (4500–5150 and 5350–5460 MHz, −41.23 dBm/MHz EIRP) is its own check. Restricted bands must be covered end to end (see the coverage rule above). | One merged worst margin over both sides and both kinds of limit. A partly covered restricted band passes on the covered points. 34 golden cases (page tests, simulations, boundary and span cases whose traces cover only part of the 650 MHz-wide 4500–5150 MHz band) are N/A in rfcomp instead of PASS. | `tests/test_golden_unii.py::test_known_differences_only_partial_coverage`, `tests/test_unii.py` (coverage and restricted tests) |
| `techs/unii.py` | TPC is reported as INFO ("TPC required (EIRP ≥ 27 dBm)", §15.407(h)(1)), never FAIL. TPC is a feature the device must have, not a limit on the trace. DFS is INFO as on the page. | The EIRP card turns red at EIRP ≥ 27 dBm in U-NII-2A/2C (`tpc-unii2c-eirp-27`). | `tests/test_unii.py` (TPC test), `tests/test_golden_unii.py` (`required` flag equals the page's `tpc` in every case) |
| `techs/unii.py`, `cli.py` | Adds a channel-containment check: the nominal channel (centre 5000 + 5·ch MHz ± width/2) must lie in its sub-band. Channels that straddle two sub-bands (e.g. 144 at 20 MHz, 50 at 160 MHz), reach into U-NII-4 or 6 GHz, or lie in no sub-band are rejected (exit 2). | The page offers only channels from its own table and never checks. | `tests/test_unii.py` (ch 32 and 68 at 40 MHz fail; 144, 50, 169 and 28 rejected) |
| `techs/unii.py` | Adds the outdoor-AP limit of 125 mW (21 dBm) EIRP above 30° elevation (§15.407(a)(1)(i), `functions.uniiChecks.elevationEirpDbm`, `review: true`). It is judged from `--eirp-above-30deg`, a pattern measurement and not a trace value, and is N/A when that input is not given. | Shown as a note only. | `tests/test_unii.py` (N/A, 21.00 passes, 21.01 fails, absent for other classes) |
| `techs/unii.py` | Conducted power is compared exactly. It is N/A when the 26 dB points are off the span, unless the limit does not depend on B and the partial power already exceeds it. | The power card passes up to `limit + 1e-9` (no golden case lands in that sliver). Power is always judged. | `tests/test_unii.py` (power boundary and clipped-span tests) |
| `techs/unii.py`, `cli.py` | Device class (`--class client|apIndoor|apOutdoor`), channel, width and antenna gain are required inputs. In U-NII-2A/2C/3 the class does not change the limits (one "any device" class). | Dropdown defaults; antenna gain defaults to 3 dBi. | `tests/test_unii.py`, `tests/test_cli_wifi.py` |
| `techs/cbrs.py`, `techs/lte.py` | The sliding-window power (`core.measure.WindowPower`, shared by CBRS and LTE) uses scalar libm per point (`math.pow`, `math.log10`), so a trace gets the same verdict on every CPU. Golden case `psd-catB-20mhz-at-limit`, calibrated to sit exactly on 37 dBm/MHz in V8, computes 37.00000000000001 (7e-15 dB over), so it fails in rfcomp and passes on the page. No LTE golden verdict changes. | Vectorised numpy `power`/`log10` picked CPU-specific SIMD kernels: the same case passed on AVX-512 runners and failed on others (CI on PR #10). | `tests/test_golden_cbrs.py` (`ULP_DIFFERENCES`), `tests/test_golden_lte.py` (run with `NPY_DISABLE_CPU_FEATURES="AVX512_ICL X86_V4 X86_V3"` to check) |
| all | Display precision ≥ 0.01 dB. | Pages show band edge to 0.1 dB, so 19.99 dBc reads "20.0 dBc" next to a Fail. | report/dashboard tests |

## Open items
- Analyzer export formats in use (Keysight CSV, R&S .dat, Anritsu?) — collect one sample of each.
- Auth for the dashboard (office LAN only vs. SSO).
