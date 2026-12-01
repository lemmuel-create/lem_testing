# rfcomp

FCC pre-compliance analysis for the RF team: upload an analyzer trace, pick a technology, get pass/fail with margins and CFR cites. It covers **Wi-Fi HaLow (902–928 MHz, §15.247)**, **CBRS (3550–3700 MHz, Part 96)**, **Wi-Fi 2.4 GHz (§15.247) and 5 GHz U-NII (§15.407)**, and **LTE device uplinks (Bands 2, 4, 5, 12, 13, 66, 71; Parts 22, 24, 27)**; GNSS and colocation follow (see `docs/MIGRATION_PLAN.md`).

> **Pre-compliance reference, not legal advice. Confirm against current eCFR and FCC KDB procedures.**

## HaLow analysis

### Install

Requires [uv](https://docs.astral.sh/uv/) and Python 3.12 (uv installs it if needed).

```console
git clone https://github.com/lemmuel-create/lem_testing.git
cd lem_testing
uv sync
uv run rfcomp --help
```

### Usage

```console
uv run rfcomp analyze <trace.csv> --tech halow --antenna-gain <dBi> --rbw <kHz> \
    [--center MHz] [--ndb 6|20|26] [--method peak|average] [--offset dB] [--units auto|1|1e3|1e6|1e9] [--json] \
    [--out DIR] [--out-dir-name NAME] [--operator NAME] [--dut NAME] [--notes TEXT] [--no-plot]
```

| Option | Meaning | Default |
|---|---|---|
| `<trace.csv>` | Analyzer export: frequency and amplitude (dBm per RBW) per line. Header lines and extra columns are ignored; at least 10 data rows. | required |
| `--antenna-gain` | Antenna gain of the product under test, dBi. Sets the conducted-power limit. | required |
| `--center` | Nominal channel centre, MHz. Reported next to the measured 6 dB centre; not a limit. | — |
| `--ndb` | Extra n-dB bandwidth to report (20 or 26). The DTS check is always 6 dB. | 6 |
| `--method` | Band-edge method: `peak` (20 dBc) or `average` (30 dBc). | peak |
| `--rbw` | RBW the trace was taken with, kHz. Used for PSD scaling and channel power. Required unless the file header states the RBW (e.g. Keysight `RBW,30000` or `Resolution Bandwidth,30000,Hz`); if both are given they must agree. | required* |
| `--offset` | Reference offset added to every point (cable / attenuator loss), dB. Not with `--offset-from`. | 0 |
| `--offset-from` | VNA sweep CSV (`freq_MHz,S11_dB,S21_dB,S12_dB,S22_dB`). The offset is −S21, interpolated at `--center` or the measured 6 dB centre; see [Using a VNA sweep for the offset](#using-a-vna-sweep-for-the-offset). | — |
| `--offset-col` | Column to use with `--offset-from`. | `S21_dB` |
| `--units` | Frequency units of the file: `auto` or a multiplier to Hz. | auto |
| `--json` | Print the full result as JSON instead of the table. | off |
| `--out` | Results root: one folder per run plus `runs_log.csv`. Created if missing; existing contents are never overwritten or deleted. `~` is expanded. | `~/rfcomp-results` |
| `--out-dir-name` | Use this folder name instead of the generated one; it must not exist yet. | `<YYYYMMDD-HHMMSS>_<tech>_<file-stem>_<run_id>` |
| `--operator` | Who ran the measurement (runs log). | `$RFCOMP_OPERATOR`, else your OS user name |
| `--dut`, `--notes` | Recorded in the runs log (`--dut` also in the plot title). | empty |
| `--no-plot` | Skip the plot PNG. | off |

\* `--rbw` may be left out only when the file states the RBW; the header line then reads `RBW 30 kHz (from file)`.

Exit code: **0** = PASS, **1** = FAIL, **2** = bad input (unreadable trace, invalid option, missing `--antenna-gain`, no RBW, or a file/`--rbw` RBW mismatch).

### Sample output

```console
$ uv run rfcomp analyze examples/halow/halow_sim_1mhz_902p5_24dbm_fail.csv --tech halow --antenna-gain 6 --center 902.5 --dut "HaLow module (example)"
rfcomp 0.2.1 · halow · halow_sim_1mhz_902p5_24dbm_fail.csv
2401 points, 901.4920–903.5080 MHz, RBW 100 kHz (from file), offset 0 dB, antenna 6 dBi, band edge peak method
Measured 6 dB centre 902.4990 MHz (-1.0 kHz from --center 902.5 MHz)

Check                                               Value                Limit       Margin  Result  Cite
----------------------------  ---------------------------  -------------------  -----------  ------  ----------------------------
6 dB bandwidth                                885.398 kHz          500.000 kHz  385.398 kHz  PASS    47 CFR §15.247(a)(2)
99% OBW                                       968.762 kHz                    —            —  INFO    ISED RSS-Gen (reported only)
Channel power (est.)                            24.00 dBm            30.00 dBm      6.00 dB  PASS    47 CFR §15.247(b)(3)
Peak PSD                                    0.40 dBm/3kHz        8.00 dBm/3kHz      7.60 dB  PASS    47 CFR §15.247(e)
Band edge (peak)                                12.11 dBc            20.00 dBc     -7.89 dB  FAIL    47 CFR §15.247(d)
20 dB BW in band [RF review]  M1 901.938 / M2 903.065 MHz  902.000–928.000 MHz  -62.414 kHz  FAIL    47 CFR §15.215(c)

Overall: FAIL

Pre-compliance reference, not legal advice. Confirm against current eCFR and FCC KDB procedures.

Results: ~/rfcomp-results/20261130-110308_halow_sim_1mhz_902p5_24dbm_fail_c250b6
$ echo $?
1
```

More examples are in [`examples/README.md`](examples/README.md): a passing channel, the 6 dB boundary pair, RBW from the file header, JSON output, and a results folder after several runs.

### Using a VNA sweep for the offset

Instead of a fixed `--offset`, read the path loss from a VNA export of the cable and attenuator (header `freq_MHz,S11_dB,S21_dB,S12_dB,S22_dB`, as in the conducted-setup sweeps in Drive > Conducted > VNA):

```console
$ uv run rfcomp analyze <trace.csv> --tech halow --antenna-gain 6 --center 908 --offset-from <vna.csv>
rfcomp 0.2.2 · halow · halow_sim_1mhz_915_24dbm_pass.csv
2401 points, 913.9920–916.0080 MHz, RBW 100 kHz (from file), offset 33.80 dB (from examples/halow/vna_cable_example.csv at 908.000 MHz), antenna 6 dBi, band edge peak method
Measured 6 dB centre 914.9990 MHz (+6999.0 kHz from --center 908 MHz)
```

- **Offset:** −S21 in dB (or `--offset-col`), linearly interpolated at `--center` if given, else at the measured 6 dB centre. The offset only shifts levels, so the centre is measured before it is applied.
- **Errors (exit 2):** both `--offset` and `--offset-from`; a frequency outside the sweep; a missing column.
- **Recorded:** `offset_source` (`flag`, `vna` or `none`), `offset_file` and `offset_file_sha256` in the runs log and `<run>_run.json`.

Full example: [`examples/README.md`](examples/README.md#using-a-vna-sweep-for-the-offset).

### Run outputs

Each run writes a folder under the results root (`~/rfcomp-results`, or `--out`):

```text
~/rfcomp-results/
├── runs_log.csv                                   one row per run, newest first
└── 20261130-110306_halow_sim_1mhz_902p5_24dbm_fail_e32a89/
    ├── 20261130-110306_halow_sim_1mhz_902p5_24dbm_fail_e32a89_plot.png         plot (1600×900)
    ├── 20261130-110306_halow_sim_1mhz_902p5_24dbm_fail_e32a89_checks.csv       one row per check
    ├── 20261130-110306_halow_sim_1mhz_902p5_24dbm_fail_e32a89_run.json         full result + metadata
    └── 20261130-110306_halow_sim_1mhz_902p5_24dbm_fail_e32a89_trace_used.csv   freq_MHz, amp_dBm (offset applied)
```

- **Run name:** `<YYYYMMDD-HHMMSS>_<tech>_<file-stem>_<run_id>`, where `run_id` is 6 random hex characters. The tech isn't repeated when the file stem already starts with it. Every file in the folder starts with the run name, so files stay identifiable when copied out.
- **Safe writes:** files go into a hidden temporary folder that is renamed into place when complete. If the name is taken, a new `run_id` is drawn. Existing folders and files in the root are never overwritten or deleted.
- **`<run>_checks.csv`:** `run_id, check, value, unit, limit, margin, result, cite, review, note`, at full precision.
- **`runs_log.csv`:** rebuilt from the `<run>_run.json` files after every run (via a temp file, then replace), newest first. Deleting a run folder and running `uv run rfcomp log rebuild [--out DIR]` removes it from the log. If a rebuild fails, the run still completes and prints a warning. Columns: `run_name, run_id, timestamp_local, timestamp_utc, operator, dut, center_MHz, notes, tech, input_file, input_sha256, points, span_start_MHz, span_stop_MHz, rbw_kHz, rbw_source (flag/file), offset_dB, offset_source (flag/vna/none), offset_file, offset_file_sha256, antenna_gain_dBi, method, verdict, n_fail, rfcomp_version, git_commit, limits_version, failed_checks, results_folder`.

The plot draws every limit from the result (none are hard-coded). It shows:
- the 902–928 MHz band, shaded, with its edge lines;
- the 6 dB M1/M2 markers, with the bandwidth against 500 kHz;
- the 20 dB M1/M2 markers;
- the band-edge limit outside the band, at peak − 20 dBc (− 30 dBc with `--method average`);
- the PSD limit at the trace RBW: 8 + 10·log10(RBW / 3 kHz) dBm;
- the 99% OBW, as an outlined, hatched span (distinct from the filled in-band shading);
- a results box, the verdict in the title, and a footer with the run ID, time, rfcomp version and input file.

Passing channel (915 MHz):

![HaLow pass plot](docs/img/halow_plot_pass.png)

Failing edge channel (902.5 MHz). The 20 dB M1 is below 902 MHz, and the skirt below 902 MHz rises above the band-edge limit:

![HaLow fail plot](docs/img/halow_plot_fail.png)

### Reading the output

- **Header:** trace name, number of points and span, RBW and where it came from (`from file` or `from --rbw`), reference offset, antenna gain, band-edge method, and the measured 6 dB centre (with its offset from `--center` if given).
- **Results:** the last line gives the run folder (see [Run outputs](#run-outputs)).
- **Columns:** *Value* is the measurement, *Limit* the regulatory limit from `halow.yaml`, *Margin* the headroom (positive = inside the limit, negative = over it; in dB for dBm/dBc checks; `<0.01 over` when a value is past its limit by less than 0.005 dB, so a FAIL never shows as `-0.00`), *Result* the verdict, *Cite* the CFR paragraph. Values are compared at full precision; the table rounds dB values to 0.01 dB and bandwidths to 1 Hz.
- **Overall:** FAIL if any evaluated check fails; checks that could not be evaluated are named, e.g. `Overall: PASS (not evaluated: Band edge (peak))`.
- **Result:** `PASS` / `FAIL`; `INFO` for a reported measurement with no limit (99% OBW, extra n-dB width); `N/A` for a check that could not be evaluated (band edge when the trace doesn't reach 902/928 MHz; §15.215(c) when the 20 dB points aren't in the span). INFO and N/A don't count towards the overall verdict.
- **20 dB BW in band:** *Value* shows the 20 dB markers (`M1 … / M2 … MHz`), *Limit* the band (902.000–928.000 MHz), and *Margin* the clearance in kHz to the nearer band edge.
- **`[RF review]`:** the check's limit is flagged `review: true` in `src/rfcomp/limits/halow.yaml` and still needs RF engineer sign-off.
- **Notes** below the table explain N/A rows and warn about short spans:
  - `Widen the span: 20 dB points not found`: the trace doesn't fall 20 dB on a side, so §15.215(c) is N/A (never PASS).
  - `Span may not contain the full signal; channel power may read low`: the 6 dB or 20 dB points were not found inside the span.
- **Short labels:** `Channel power (est.)` is the integrated channel power, a pre-compliance estimate; certification uses KDB 558074 methods. `Peak PSD` is the peak scaled to 3 kHz. The full description of each check is in the JSON output (`detail.description`) and in the table below.

### What each check means

All limits come from `src/rfcomp/limits/halow.yaml`; each has a cite there.

| Check | Rule | Limit | Cite |
|---|---|---|---|
| 6 dB bandwidth | Distance between the outermost points 6 dB below the peak (linear interpolation) must be at least the DTS minimum. Measure with RBW 100 kHz (KDB 558074). | ≥ 500 kHz | 47 CFR §15.247(a)(2) |
| 20 / 26 dB bandwidth (`--ndb 20/26`) | The 20 or 26 dB width, reported for information. | none | — |
| 99% OBW | Width containing 99% of the integrated trace power. Reported only. | none (ISED RSS-Gen) | — |
| Channel power (est.) | Trace power integrated across the span and divided by the RBW: a pre-compliance estimate of conducted power. Certification uses KDB 558074 methods. Noted when the span may not contain the full signal. | 30 dBm, minus (gain − 6) dB above 6 dBi | 47 CFR §15.247(b)(3), (b)(4) |
| Peak PSD | Highest trace point scaled from the RBW to 3 kHz: P − 10·log10(RBW / 3 kHz). Valid for an average (RMS) detector and a signal wider than the RBW. | ≤ 8 dBm / 3 kHz | 47 CFR §15.247(e) |
| Band edge (peak / average) | Highest level outside 902–928 MHz, in dB below the in-band peak, on the worse side. Not evaluated (N/A) when the trace does not extend past 902 or 928 MHz. A sample exactly on 902.000 or 928.000 MHz counts as in-band. | ≥ 20 dBc (peak method) or ≥ 30 dBc (average method) | 47 CFR §15.247(d) |
| 20 dB BW in band | The 20 dB bandwidth (always measured, whatever `--ndb` is) must lie inside the band: M1 ≥ 902.000 and M2 ≤ 928.000 MHz. Margin is the clearance in kHz to the nearer edge. N/A, never PASS, when the 20 dB points are not inside the span. | M1/M2 within 902–928 MHz | 47 CFR §15.215(c) |

The overall verdict is FAIL if any evaluated check fails. Informational rows (INFO) and band edge N/A do not count.

### Intentional differences from the legacy tool

Results match the legacy RF Lab bandwidth page (`legacy/rf-lab/tools/bandwidth/`) on all 67 golden cases, except where rfcomp deliberately differs:

| Difference | Legacy page |
|---|---|
| **Conducted-power check** added (30 dBm, reduced above 6 dBi). `--antenna-gain` is required. | Reports channel power with no limit and has no antenna-gain input. |
| **§15.215(c) 20 dB containment check** added (pending RF review). | Shows 20 dB markers with no verdict. |
| The 500 kHz minimum is checked on the **6 dB width only**; other n-dB widths are informational. | Compares whichever n-dB width is selected against 500 kHz. |
| **Limits come only from `halow.yaml`**; no per-run override. | Limit fields are editable on the page. |
| **RBW must be stated** (`--rbw` or the file header); no default. | Defaults to 100 kHz for loaded traces. |
| **Display precision ≥ 0.01 dB**, so a failing margin is never rounded to the limit. | Band edge shown to 0.1 dB (19.99 dBc reads "20.0 dBc" next to Fail). |

Details and the tests for each are in `docs/MIGRATION_PLAN.md` ("Intentional differences from the legacy tools").

### Known limits

- Golden cases are synthetic traces and legacy simulations; no real bench traces have been run through the tool yet.
- The conducted-power and §15.215(c) checks have no legacy equivalent and are pending RF review.
- Channel power is an integrated estimate, not a certification measurement.
- Like the legacy tool, the trace parser takes the first two numbers on any line as a data row. A header line with two numbers (e.g. `Start,914000000,Stop,916000000`) would be read as a data point, so check `points` and the span in the output header.

## CBRS analysis

CBRS devices under 47 CFR Part 96, 3550–3700 MHz: end user devices (EUD) and CBSD Category A / B. Ported from the legacy `tools/cbrs-mask` page (status `review`); all 91 golden cases match the page's values.

### Usage

```console
uv run rfcomp analyze <trace.csv> --tech cbrs --class eud|catA|catB --bw 5|10|15|20 \
    (--channel-low MHz | --center MHz) --antenna-gain <dBi> --rbw <kHz> [--papr dB] [--offset dB | --offset-from vna.csv]
```

| Option | Meaning |
|---|---|
| `--class` | Device class: `eud` (23 dBm/10 MHz), `catA` (30 dBm/10 MHz, 20 dBm/MHz), `catB` (47 dBm/10 MHz, 37 dBm/MHz). Required. |
| `--bw` | Channel bandwidth, MHz. Required. |
| `--channel-low` / `--center` | The SAS-assigned channel: its lower edge, or its centre. Exactly one. |
| `--antenna-gain` | Antenna gain, dBi; EIRP = conducted + gain. Cable loss goes in `--offset` or `--offset-from` (read at the channel centre). |
| `--rbw` | Trace RBW, kHz (or from the file header). |
| `--papr` | Measured PAPR at 0.1 % CCDF, dB. Judged for CBSDs (N/A without it); reported for EUDs. |

The other options (`--offset`, `--offset-from`, `--units`, `--json`, `--out`, `--operator`, `--dut`, `--notes`, `--no-plot`) work as for HaLow; `--ndb` is HaLow-only, and `--method` applies to HaLow and Wi-Fi 2.4 GHz only. The runs log adds `device_class`, `bw_mhz`, `channel_low_MHz`, `channel_high_MHz` and `papr_db`.

### Trace span

The emission mask has fixed steps at 3530/3540 MHz and 3710/3720 MHz, so **the trace must span 3529–3721 MHz** (one 1 MHz window past the outermost step) for the mask to PASS. Until it does, the mask is N/A with "Widen the span to …" (a failure in the part that is covered is still FAIL). EUD ACLR also needs both adjacent channels in the trace.

### Sample output

```console
$ uv run rfcomp analyze examples/cbrs/cbrs_catA_gateway_psd_fail.csv --tech cbrs --class catA --bw 10 --center 3605 --antenna-gain 6 --papr 8.5 --dut "CBRS gateway (example)"
rfcomp 0.5.1 · cbrs · cbrs_catA_gateway_psd_fail.csv
In RF review: CBRS 3550–3700 MHz (Part 96) limits await RF engineer sign-off (pre-compliance use only).
8001 points, 3525.0000–3725.0000 MHz, RBW 30 kHz (from file), offset 0 dB, antenna 6 dBi
CBSD Category A, 10 MHz channel 3600.000–3610.000 MHz, PAPR 8.5 dB

Check                                                       Value           Limit     Margin  Result  Cite
------------------------  ---------------------------------------  --------------  ---------  ------  --------------------
Channel in 3550–3700 MHz                    3600.000–3610.000 MHz   3550–3700 MHz  50.00 MHz  PASS    47 CFR Part 96
Max EIRP in any 10 MHz                                  29.69 dBm       30.00 dBm    0.31 dB  PASS    47 CFR §96.41(b)
Max EIRP in any 1 MHz                               20.29 dBm/MHz   20.00 dBm/MHz   -0.29 dB  FAIL    47 CFR §96.41(b)
Total EIRP                                              29.70 dBm               —          —  INFO    47 CFR §96.41(b)
Emission mask             -24.34 dBm in 100.1 kHz (1% EBW window)  -13.00 dBm/MHz   11.34 dB  PASS    47 CFR §96.41(e)
ACLR                                                     44.25 dB               —          —  INFO    Reported only (CBSD)
PAPR                                                      8.50 dB        13.00 dB    4.50 dB  PASS    47 CFR §96.41(g)
99% OBW                                              9065.011 kHz               —          —  INFO    Reported only
26 dB EBW                                           10014.456 kHz               —          —  INFO    Reported only

Notes:
  Total EIRP: Not judged; reference 30 + 10·log10(10/10) = 30.00 dBm (the limit is a density, judged per 10 MHz)
  Emission mask: Worst at 3610.075 MHz: -13 dBm/MHz within 10 MHz above the channel

Overall: FAIL

Pre-compliance reference, not legal advice. Confirm against current eCFR and FCC KDB procedures.

Results: ~/rfcomp-results/20261130-134903_cbrs_catA_gateway_psd_fail_286232
$ echo $?
1
```

![CBRS fail plot](docs/img/cbrs_plot_fail.png)

The plot shows the trace converted to EIRP, the assigned channel, the stepped Part 96 mask converted to the same units (EIRP per RBW, red), the 10 MHz and 1 MHz EIRP limits as flat-spectrum equivalents over the channel, the worst mask point, and greyed regions the mask could not judge. A passing EUD sensor, and a span too short for the mask, are in [`examples/README.md`](examples/README.md#cbrs-examplescbrs).

### What each check means

All limits come from `src/rfcomp/limits/cbrs.yaml`.

| Check | Rule | Limit | Cite |
|---|---|---|---|
| Channel in 3550–3700 MHz | Assigned channel edges inside the band; margin is the clearance to the nearer band edge. | lower ≥ 3550, upper ≤ 3700 MHz | 47 CFR Part 96 |
| Max EIRP in any 10 MHz | Highest power in a 10 MHz window sliding across the trace, plus antenna gain (the legacy page's method). | EUD 23, Cat A 30, Cat B 47 dBm | 47 CFR §96.41(b) |
| Max EIRP in any 1 MHz | Same, in a 1 MHz window. CBSDs only; INFO for EUDs. | Cat A 20, Cat B 37 dBm/MHz | 47 CFR §96.41(b) |
| Total EIRP | Channel power + gain. INFO; the bandwidth-scaled value (limit + 10·log10(B/10), e.g. 26.01 dBm for a 20 MHz EUD) is shown as a reference. | — | 47 CFR §96.41(b) |
| Emission mask | Worst margin outside the channel, conducted, per MHz: −13 dBm/MHz within 10 MHz of the edge (CBSD) or within B MHz (EUD), −25 beyond; −25 below 3540 / above 3710 and −40 below 3530 / above 3720 MHz. Measured in 1 % of the 26 dB EBW within 1 MHz of the edge, 1 MHz beyond. Reports where and which segment. When the worst point is in the near-edge window, the value reads `dBm in <W> kHz (1% EBW window)`: the per-MHz limit applies to the power in that narrower window (§96.41(e)). | per segment | 47 CFR §96.41(e) |
| ACLR (EUD) | Channel power minus the higher adjacent same-width channel. INFO for CBSDs. | ≥ 30 dB | 47 CFR §96.41(e) |
| PAPR (CBSD) | From `--papr`. | ≤ 13 dB | 47 CFR §96.41(g) |
| 99% OBW, 26 dB EBW | Reported. | — | — |

### Intentional differences from the legacy tool

| Difference | Legacy page |
|---|---|
| **Channel containment** check added. | Channels are always inside the band; no check. |
| **EIRP split**: the 10 MHz and 1 MHz checks are separate. | One card that fails if either fails. |
| **Mask coverage guard**: only fully covered windows are judged; N/A until the trace spans every mask segment. | Judges every point, scaling partial windows at the trace ends; PASS on whatever is covered. |
| **EUD ACLR** N/A without both adjacent channels in the trace. | Missing adjacent channel reads as no power. |
| **PAPR** from `--papr` (N/A for a CBSD without it). | A PAPR field defaulting to 8 dB. |

The golden cases each difference changes are listed in `docs/MIGRATION_PLAN.md`.

### Known limits

- Golden cases are the legacy page's simulations and synthetic injected traces; no bench traces yet.
- The tool is in RF review (`cbrs.yaml` `review: true`); the 1 kHz minimum near-edge window is the legacy tool's floor, not a CFR value.
- SAS registration and grants (§96.39, §96.45, §96.53–96.66) are outside the scope of trace analysis.

## Wi-Fi analysis

Two modules, ported from the legacy pages (both status `review`):

- **`--tech wifi24`:** 2.4 GHz DTS under 47 CFR §15.247 and the §15.205 restricted bands, from `tools/wifi-24`. All 67 golden cases match the page's values.
- **`--tech unii`:** 5 GHz U-NII-1, 2A, 2C and 3 under §15.407, from `tools/wifi-unii`. All 93 golden cases match the page's values.

U-NII-4 (5.850–5.895 GHz) and 6 GHz are out of scope.

### Usage

```console
uv run rfcomp analyze <trace.csv> --tech wifi24 --antenna-gain <dBi> [--channel 1-13] [--method peak|average] \
    [--detector average|peak] [--average-trace FILE | --peak-trace FILE] --rbw <kHz>
uv run rfcomp analyze <trace.csv> --tech unii --class client|apIndoor|apOutdoor --bw 20|40|80|160 --channel <n> \
    --antenna-gain <dBi> --rbw <kHz> [--eirp-above-30deg dBm] [--detector average|peak] [--average-trace FILE | --peak-trace FILE]
```

| Option | Meaning |
|---|---|
| `--antenna-gain` | Antenna gain, dBi. Required. It converts the conducted trace to EIRP for the restricted-band and U-NII out-of-band checks, and above 6 dBi it lowers the power and PSD limits dB for dB. |
| `--channel` | **wifi24:** optional; the header reports the measured centre against it, and the VNA offset is read there. **unii:** required; with `--bw` it gives the nominal channel (centre 5000 + 5·ch MHz) and the sub-band. |
| `--method` | **wifi24:** band-edge method, `peak` (20 dBc, default) or `average` (30 dBc). |
| `--detector` | **wifi24, unii:** the analyzer detector the main trace was taken with, `average` (default) or `peak`. Above 1 GHz both §15.35(b) limits apply, so every restricted band gets two checks: **(EIRP, average)** against −41.23 dBm/MHz EIRP (§15.209(a)) and **(EIRP, peak)** against −21.23 dBm/MHz EIRP (§15.35(b)). Each check is judged on its own detector's trace (see below). The detector is shown in the header and the runs log. The §15.247(d) floor always uses the average level. |
| `--average-trace` / `--peak-trace` | **wifi24, unii:** the other detector's trace of the same sweep, so both limits are judged in one run: `--average-trace` with `--detector peak`, `--peak-trace` with `--detector average`. Used for the restricted bands only. Its RBW comes from its header, else `--rbw`; the main trace's offset is applied. |
| `--class` | **unii:** device class. Required. In U-NII-1 it sets the limits (client 24 dBm and 11 dBm/MHz; indoor or outdoor AP 30 dBm and 17 dBm/MHz). In U-NII-2A, 2C and 3 every class has the same limits. |
| `--bw` | **unii:** channel width, MHz. Required. |
| `--eirp-above-30deg` | **unii**, U-NII-1 `apOutdoor` only: measured maximum EIRP above 30° elevation, judged ≤ 21 dBm. N/A without it. |

The other options (`--offset`, `--offset-from`, `--units`, `--json`, `--out`, `--operator`, `--dut`, `--notes`, `--no-plot`) work as for HaLow. A channel that straddles two sub-bands (e.g. 144, or 50 at 160 MHz), or reaches U-NII-4 or 6 GHz, is rejected with exit code 2. The runs log adds `channel`, `sub_band` and `eirp_above_30deg_dBm`, and fills `method` (wifi24), `device_class`, `bw_mhz` and `channel_low_MHz`/`channel_high_MHz` (unii), and `detector`, `second_trace_file` and `second_trace_sha256` (both).

**Restricted bands with one trace.** A check without its own detector's trace is never a PASS by default:

| Main trace | (EIRP, average) | (EIRP, peak) |
|---|---|---|
| `--detector average` | Judged. | N/A, "needs a peak-detector trace (--peak-trace FILE or rerun with --detector peak)", unless `--peak-trace` is given. |
| `--detector peak` | PASS if the peak trace is within −41.23 dBm/MHz (the average cannot exceed the peak). Otherwise N/A, "needs an average-detector trace (--average-trace FILE or rerun with --detector average)", unless `--average-trace` is given. | Judged. |

A peak trace above the average limit therefore never gives a plain `Overall: PASS`. It gives `Overall: PASS (not evaluated: Restricted … (EIRP, average))`, or FAIL. For example, the failing channel 11 trace below, read as a peak-detector trace:

```console
$ uv run rfcomp analyze examples/wifi24/wifi24_ch11_ofdm20_22dbm_fail.csv --tech wifi24 --antenna-gain 2 --channel 11 --detector peak --no-plot
rfcomp 0.5.2 · wifi24 · wifi24_ch11_ofdm20_22dbm_fail.csv
In RF review: Wi-Fi 2.4 GHz (§15.247) limits await RF engineer sign-off (pre-compliance use only).
4201 points, 2300.0000–2510.0000 MHz, RBW 100 kHz (from file), offset 0 dB, antenna 2 dBi, band edge peak method, peak detector
Measured 6 dB centre 2461.9833 MHz (-16.7 kHz from channel 11, 2462 MHz)

Check                                                           Value                  Limit         Margin  Result  Cite
--------------------------------------  -----------------------------  ---------------------  -------------  ------  ----------------------------------------
6 dB bandwidth                                          17908.404 kHz            500.000 kHz  17408.404 kHz  PASS    47 CFR §15.247(a)(2)
99% OBW                                                 18494.276 kHz                      —              —  INFO    ISED RSS-Gen (reported only)
Channel power (est.)                                        22.00 dBm              30.00 dBm        8.00 dB  PASS    47 CFR §15.247(b)(3)
Peak PSD                                              -15.05 dBm/3kHz          8.00 dBm/3kHz       23.05 dB  PASS    47 CFR §15.247(e)
Band edge < 2400 MHz (peak)                                 75.48 dBc              20.00 dBc       55.48 dB  PASS    47 CFR §15.247(d)
Band edge > 2483.5 MHz (peak)                               48.16 dBc              20.00 dBc       28.16 dB  PASS    47 CFR §15.247(d)
Restricted 2483.5–2500 (EIRP, average)                              —                      —              —  N/A     47 CFR §15.205(a), §15.209(a)
Restricted 2483.5–2500 (EIRP, peak)                    -35.98 dBm/MHz         -21.23 dBm/MHz       14.76 dB  PASS    47 CFR §15.205(a), §15.209(a), §15.35(b)
Restricted 2310–2390 (EIRP, average)                   -67.09 dBm/MHz         -41.23 dBm/MHz       25.86 dB  PASS    47 CFR §15.205(a), §15.209(a)
Restricted 2310–2390 (EIRP, peak)                      -67.09 dBm/MHz         -21.23 dBm/MHz       45.86 dB  PASS    47 CFR §15.205(a), §15.209(a), §15.35(b)
20 dB BW in band [RF review]            M1 2451.337 / M2 2472.633 MHz  2400.000–2483.500 MHz  10866.780 kHz  PASS    47 CFR §15.215(c)

Notes:
  Restricted 2483.5–2500 (EIRP, average): Not evaluated: the peak-detector trace reaches -35.98 dBm/MHz, above the average limit -41.23 dBm/MHz; needs an average-detector trace (--average-trace FILE or rerun with --detector average).
  Restricted 2310–2390 (EIRP, average): Judged on the peak-detector trace: it is within the average limit, and the average cannot exceed the peak.

Overall: PASS (not evaluated: Restricted 2483.5–2500 (EIRP, average))

Pre-compliance reference, not legal advice. Confirm against current eCFR and FCC KDB procedures.

Results: ~/rfcomp-results/20261130-140459_wifi24_ch11_ofdm20_22dbm_fail_d7f205
$ echo $?
0
```

### Trace span

Restricted bands are judged only when the trace covers them end to end: 2310–2390 and 2483.5–2500 MHz for wifi24; 4500–5150 and 5350–5460 MHz for every U-NII sub-band. Open-ended out-of-band regions need at least one reference bandwidth past the band edge: 100 kHz for §15.247(d), 1 MHz for §15.407(b). Until then a check is N/A with "Widen the span to cover X–Y MHz", and the overall line names it. A violation in the part that is covered is still a FAIL.

For U-NII-1 and 2A this means sweeping down to 4500 MHz to judge the 4500–5150 MHz restricted band; most band-edge traces leave it N/A.

### Sample output

```console
$ uv run rfcomp analyze examples/wifi24/wifi24_ch11_ofdm20_22dbm_fail.csv --tech wifi24 --antenna-gain 2 --channel 11 --dut "Wi-Fi module (example)"
rfcomp 0.5.2 · wifi24 · wifi24_ch11_ofdm20_22dbm_fail.csv
In RF review: Wi-Fi 2.4 GHz (§15.247) limits await RF engineer sign-off (pre-compliance use only).
4201 points, 2300.0000–2510.0000 MHz, RBW 100 kHz (from file), offset 0 dB, antenna 2 dBi, band edge peak method, average detector
Measured 6 dB centre 2461.9833 MHz (-16.7 kHz from channel 11, 2462 MHz)

Check                                                           Value                  Limit         Margin  Result  Cite
--------------------------------------  -----------------------------  ---------------------  -------------  ------  ----------------------------------------
6 dB bandwidth                                          17908.404 kHz            500.000 kHz  17408.404 kHz  PASS    47 CFR §15.247(a)(2)
99% OBW                                                 18494.276 kHz                      —              —  INFO    ISED RSS-Gen (reported only)
Channel power (est.)                                        22.00 dBm              30.00 dBm        8.00 dB  PASS    47 CFR §15.247(b)(3)
Peak PSD                                              -15.05 dBm/3kHz          8.00 dBm/3kHz       23.05 dB  PASS    47 CFR §15.247(e)
Band edge < 2400 MHz (peak)                                 75.48 dBc              20.00 dBc       55.48 dB  PASS    47 CFR §15.247(d)
Band edge > 2483.5 MHz (peak)                               48.16 dBc              20.00 dBc       28.16 dB  PASS    47 CFR §15.247(d)
Restricted 2483.5–2500 (EIRP, average)                 -35.98 dBm/MHz         -41.23 dBm/MHz       -5.24 dB  FAIL    47 CFR §15.205(a), §15.209(a)
Restricted 2483.5–2500 (EIRP, peak)                                 —                      —              —  N/A     47 CFR §15.205(a), §15.209(a), §15.35(b)
Restricted 2310–2390 (EIRP, average)                   -67.09 dBm/MHz         -41.23 dBm/MHz       25.86 dB  PASS    47 CFR §15.205(a), §15.209(a)
Restricted 2310–2390 (EIRP, peak)                                   —                      —              —  N/A     47 CFR §15.205(a), §15.209(a), §15.35(b)
20 dB BW in band [RF review]            M1 2451.337 / M2 2472.633 MHz  2400.000–2483.500 MHz  10866.780 kHz  PASS    47 CFR §15.215(c)

Notes:
  Restricted 2483.5–2500 (EIRP, peak): Not evaluated: needs a peak-detector trace (--peak-trace FILE or rerun with --detector peak).
  Restricted 2310–2390 (EIRP, peak): Not evaluated: needs a peak-detector trace (--peak-trace FILE or rerun with --detector peak).

Overall: FAIL (not evaluated: Restricted 2483.5–2500 (EIRP, peak), Restricted 2310–2390 (EIRP, peak))

Pre-compliance reference, not legal advice. Confirm against current eCFR and FCC KDB procedures.

Results: ~/rfcomp-results/20261130-140500_wifi24_ch11_ofdm20_22dbm_fail_ae4acd
$ echo $?
1
```

![Wi-Fi 2.4 GHz fail plot](docs/img/wifi24_plot_fail.png)

The plot puts everything on one EIRP axis: the trace is converted to EIRP per MHz (trace + 10·log10(1 MHz / RBW) + antenna gain). The restricted-band level (§15.209, −41.23 dBm/MHz) and the U-NII −27 dBm/MHz or U-NII-3 mask are drawn at their regulatory values. The §15.247(d) dBc line and the PSD limit are converted to the same axis. Regions a check could not judge are greyed, and the worst point of each region check is circled, with the lowest margin labelled. The U-NII examples, a pass for each tech, and their plots are in [`examples/README.md`](examples/README.md#wi-fi-24-ghz-exampleswifi24).

### What each check means

All limits come from `src/rfcomp/limits/wifi24.yaml`, `unii.yaml` and the §15.209 level in `common.yaml`.

**wifi24**

| Check | Rule | Limit | Cite |
|---|---|---|---|
| 6 dB bandwidth | Outermost 6 dB points of the whole trace. | ≥ 500 kHz | 47 CFR §15.247(a)(2) |
| Channel power (est.) | Integrated over 2400–2483.5 MHz. N/A if the signal is cut off by the span (FAIL if already over). | 30 dBm − (G − 6) | §15.247(b)(3), (b)(4) |
| Peak PSD | Highest in-band point scaled from RBW to 3 kHz. | 8 dBm/3 kHz − (G − 6) | §15.247(e) |
| Band edge < 2400 / > 2483.5 MHz | In-band peak minus the highest point at or beyond the edge. No attenuation below the §15.209 level is required, so the requirement is capped there. | ≥ 20 dBc (peak) or 30 dBc (average) | §15.247(d) |
| Restricted 2483.5–2500 / 2310–2390 (EIRP, average) | Every point as EIRP per MHz, on the average trace (or the peak trace as an upper bound). | ≤ −41.23 dBm/MHz | §15.205(a), §15.209(a) |
| Restricted 2483.5–2500 / 2310–2390 (EIRP, peak) | Every point as EIRP per MHz, on the peak trace. | ≤ −21.23 dBm/MHz | §15.205(a), §15.209(a), §15.35(b) |
| 20 dB BW in band | M1 ≥ 2400 and M2 ≤ 2483.5 MHz (RF review). | clearance ≥ 0 | §15.215(c) |
| 99% OBW | Reported. | — | — |

**unii**

| Check | Rule | Limit | Cite |
|---|---|---|---|
| 26 dB EBW (B) | Reported; B feeds the U-NII-2A/2C power limit. | — | §15.407(a)(2) |
| 6 dB bandwidth | U-NII-3 only. | ≥ 500 kHz | §15.407(e) |
| Channel in U-NII-x | Nominal channel edges inside the sub-band. | clearance ≥ 0 | §15.407(a) |
| Channel power (est.) | Integrated over the sub-band. | U-NII-1 client 24, AP 30; 2A/2C min(24, 11 + 10·log10(B)); U-NII-3 30 dBm; − (G − 6) | §15.407(a) |
| Peak PSD | Trace peak scaled to 1 MHz (500 kHz in U-NII-3). | 11 / 17 dBm/MHz; 30 dBm/500 kHz; − (G − 6) | §15.407(a) |
| Unwanted below / above | EIRP per MHz outside the out-of-band region (5150–5350, 5470–5725 or 5725–5850 MHz). | −27 dBm/MHz, or the U-NII-3 mask (27 → 15.6 → 10 → −27 dBm/MHz at 0, 5, 25, 75 MHz) | §15.407(b) |
| Restricted 4500–5150 / 5350–5460 (EIRP, average / peak) | EIRP per MHz; the same two checks as wifi24. | ≤ −41.23 / −21.23 dBm/MHz | §15.205(a), §15.209(a); §15.35(b) for peak |
| EIRP above 30° | U-NII-1 outdoor AP, from `--eirp-above-30deg` (RF review). | ≤ 21 dBm | §15.407(a)(1)(i) |
| EIRP (TPC), DFS | Reported: whether TPC is required (EIRP ≥ 27 dBm in 2A/2C) and the DFS detection threshold (−62 or −64 dBm). | — | §15.407(h) |

### Intentional differences from the legacy tools

| Difference | Legacy page |
|---|---|
| **wifi24 §15.247(d) on every out-of-band point**, as two checks (below 2400, above 2483.5 MHz), capped at the §15.209 level. | Judged 2390–2400 MHz only. |
| **Coverage rule**: restricted bands must be covered end to end; otherwise N/A, never PASS. | Judged whatever part of the band the trace had. |
| **U-NII out-of-band split**: §15.407(b) below and above, and each restricted band, are separate checks. | One merged card. |
| **Both §15.35(b) detectors** on every restricted band: an average check (−41.23) and a peak check (−21.23 dBm/MHz EIRP), each judged on its own detector's trace (`--detector`, `--average-trace`, `--peak-trace`). | Average limit only. |
| **TPC is INFO**, not FAIL. | The EIRP card turned red at ≥ 27 dBm. |
| **Containment** checks added (wifi24 §15.215(c) 20 dB width; U-NII nominal channel in its sub-band), and the U-NII-1 outdoor-AP elevation EIRP check. | None. |
| **Antenna gain and U-NII device class are required.** | Defaults (2 dBi / 3 dBi). |

The golden cases each difference changes are listed in `docs/MIGRATION_PLAN.md`.

### Known limits

- Golden cases are the legacy pages' simulations and synthetic traces (pasted or injected); no bench traces yet.
- Both tools are in RF review (`wifi24.yaml` and `unii.yaml` `review: true`).
- The fixed point-to-point antenna rules (§15.247(c)(1)(i) 1 dB per 3 dB; U-NII-1 up to 23 dBi; U-NII-3 no reduction) are not modelled. Above 6 dBi the limits always drop dB for dB, which is conservative for point-to-point.
- With one trace, the restricted-band check for the other detector is N/A (or, for a peak trace within the average limit, a PASS on the bound). Give both traces (`--average-trace` / `--peak-trace`) to judge both limits.
- DFS and TPC behaviour cannot be judged from a spectrum trace; only their thresholds are reported.

## LTE analysis

LTE device (uplink) emissions under 47 CFR Parts 22, 24 and 27 for Bands 2, 4, 5, 12, 13, 66 and 71. Ported from the legacy `tools/lte-mask` page (status `review`); all 127 golden cases match the page's values.

### Usage

```console
uv run rfcomp analyze <trace.csv> --tech lte --band B2|B4|B5|B12|B13|B66|B71 --device mobile|portable|fixed \
    --bw <MHz> (--channel-low MHz | --center MHz) --antenna-gain <dBi> --rbw <kHz> [--papr dB] [--offset dB | --offset-from vna.csv] \
    [--gnss-trace gnss.csv --gnss-antenna-gain <dBi> [--gnss-offset dB]]
```

| Option | Meaning |
|---|---|
| `--band` | LTE band; its uplink range sets the channel-containment check, the ERP/EIRP limit and the mask windows. Required. |
| `--device` | Station type. Required. It changes the result in Bands 12/13 (portable 3 W ERP, mobile 30 W ERP) and for fixed stations (below). |
| `--bw` | Channel bandwidth, MHz; one the band lists (Band 13: 5 or 10; Band 71: 5–20; Bands 5 and 12: 1.4–10; others 1.4–20). Required. |
| `--channel-low` / `--center` | The channel: its lower edge, or its centre. Exactly one. The channel edges are treated as the block edges, as when testing the lowest and highest channels. |
| `--antenna-gain` | Antenna gain, dBi. EIRP = conducted + gain; ERP = EIRP − 2.15 dB. Cable loss goes in `--offset` or `--offset-from` (read at the channel centre). |
| `--rbw` | Trace RBW, kHz (or from the file header). |
| `--papr` | Measured PAPR at 0.1 % CCDF, dB. Judged ≤ 13 dB in Bands 2, 4, 66 (N/A without it); reported in other bands. |
| `--gnss-trace` | Band 13 only: a second trace covering 1559–1610 MHz for the §27.53(f) GNSS checks. Its RBW comes from its header, else `--rbw`. Without it the GNSS checks use the main trace, and are N/A unless that covers the range. Needs `--gnss-antenna-gain`. |
| `--gnss-antenna-gain` | Band 13 only: antenna gain in 1559–1610 MHz, dBi. The GNSS checks are N/A without it. |
| `--gnss-offset` | Band 13 only: reference offset for the GNSS trace, dB. Default: the VNA sweep read at 1584.5 MHz with `--offset-from`, otherwise the `--offset` value. |

The other options work as for HaLow; `--ndb`, `--method` and `--class` belong to other techs. The runs log adds `band`; `device_class` holds the station type, plus `bw_mhz`, `channel_low_MHz`, `channel_high_MHz` and `papr_db`, and `gnss_trace_file`, `gnss_trace_sha256` and `gnss_antenna_gain_dBi` for Band 13 GNSS runs.

**Fixed stations.** The power check is N/A with a note where the rule sets no fixed-station uplink limit: Band 2 (§24.232(c)), Band 5 (§22.913(a)(5)) and Band 66 channels above 1755 MHz (§27.50(d)(4)). It is also N/A in Bands 12 and 13, whose fixed and base station limits (1000 W/MHz ERP at ≤ 305 m HAAT, §27.50(c)(3)–(4), (b)(4)–(5)) need site data. The masks are still judged. In Band 13 a fixed station's public-safety limit is −46 dBm (§27.53(c)(3)).

### Trace span

The −13 dBm mask is judged in full measurement windows only. It is N/A until the trace reaches one reference-bandwidth window past the near-edge zone on each side: 2 MHz past each channel edge in Bands 2, 4, 66 (1 MHz near zone + 1 MHz window), 1.1 MHz in Band 5, 0.2 MHz in Bands 12, 13, 71. Band 13's public-safety check needs 762.99375–805.00625 MHz. Band 13's GNSS checks need 1559–1610 MHz (discrete) and 1558.5–1610.5 MHz (wideband, half a 1 MHz window past each end), usually from `--gnss-trace`. A failure in the covered part is still FAIL.

### Sample output

```console
$ uv run rfcomp analyze examples/lte/lte_b13_mobile_ps_fail.csv --tech lte --band B13 --device mobile --bw 10 --center 782 --antenna-gain 0 --dut "LTE telematics unit (example)"
rfcomp 0.5.1 · lte · lte_b13_mobile_ps_fail.csv
In RF review: LTE device side (Parts 22, 24, 27) limits await RF engineer sign-off (pre-compliance use only).
5501 points, 755.0000–810.0000 MHz, RBW 30 kHz (from file), offset 0 dB, antenna 0 dBi
B13 Upper 700 C (uplink 777–787 MHz), mobile station, 10 MHz channel 777.000–787.000 MHz

Check                                           Value                Limit    Margin  Result  Cite
--------------------------------  -------------------  -------------------  --------  ------  ---------------------------
Channel in B13 uplink             777.000–787.000 MHz          777–787 MHz  0.00 MHz  PASS    47 CFR Part 27
ERP [RF review]                             20.83 dBm            44.77 dBm  23.94 dB  PASS    47 CFR §27.50(b)(9)
Emission mask (-13 dBm)            -16.82 dBm/100 kHz   -13.00 dBm/100 kHz   3.82 dB  PASS    47 CFR §27.53(c)
Public-safety mask                -32.09 dBm/6.25 kHz  -35.00 dBm/6.25 kHz  -2.91 dB  FAIL    47 CFR §27.53(c)(4), (c)(6)
GNSS wideband (EIRP) [RF review]                    —                    —         —  N/A     47 CFR §27.53(f)
GNSS discrete (EIRP) [RF review]                    —                    —         —  N/A     47 CFR §27.53(f)
Conducted power                             22.98 dBm                    —         —  INFO    Reported only
99% OBW                                  9211.314 kHz                    —         —  INFO    Reported only
26 dB EBW                               15917.379 kHz                    —         —  INFO    Reported only

Notes:
  Emission mask (-13 dBm): Worst at 787.100 MHz: -13 dBm in 100 kHz beyond 100 kHz of the upper edge
  Public-safety mask: Worst at 774.980 MHz: -35 dBm in 6.25 kHz, 763–775 MHz
  GNSS wideband (EIRP): Not evaluated: the trace (755.000–810.000 MHz) does not cover 1559–1610 MHz and no antenna gain there is given; pass --gnss-trace and --gnss-antenna-gain.
  GNSS discrete (EIRP): Not evaluated: the trace (755.000–810.000 MHz) does not cover 1559–1610 MHz and no antenna gain there is given; pass --gnss-trace and --gnss-antenna-gain.

Overall: FAIL (not evaluated: GNSS wideband (EIRP), GNSS discrete (EIRP))

Pre-compliance reference, not legal advice. Confirm against current eCFR and FCC KDB procedures.

Results: ~/rfcomp-results/20261130-134904_lte_b13_mobile_ps_fail_f74728
$ echo $?
1
```

![LTE fail plot](docs/img/lte_plot_fail.png)

The plot shows the conducted trace (left axis) with the same levels as ERP or EIRP on the right axis. On it are the channel and uplink band edge, the −13 dBm mask per RBW (narrower near-edge window close to the channel), Band 13's public-safety limits, and the ERP/EIRP limit as a flat-spectrum equivalent over the channel. It also marks the worst points and greys out regions that could not be judged. A passing Band 66 module, and the same Band 13 trace as a fixed station, are in [`examples/README.md`](examples/README.md#lte-exampleslte).

### What each check means

All limits come from `src/rfcomp/limits/lte.yaml`.

| Check | Rule | Limit | Cite |
|---|---|---|---|
| Channel in `<band>` uplink | Channel edges inside the band's uplink range; margin is the clearance to the nearer edge. | e.g. B66 1710–1780 MHz | 47 CFR Part 22/24/27 |
| ERP / EIRP | Channel power + antenna gain (− 2.15 dB for ERP). ERP in Bands 5, 12, 13, 71; EIRP in Bands 2, 4, 66. | B2 33 dBm EIRP; B4/B66 30 dBm EIRP; B5 38.45 dBm ERP; B12/B13 34.77 (portable) or 44.77 dBm ERP (mobile); B71 34.77 dBm ERP | §24.232(c), §27.50(d)(4), §22.913(a)(5), §27.50(c)(9)–(10), (b)(9)–(10) |
| Emission mask (−13 dBm) | Worst out-of-channel power in the measurement window: 1 MHz (Bands 2, 4, 66) or 100 kHz (Bands 5, 12, 13, 71); near the edge, 1 % of the 26 dB EBW within 1 MHz (Bands 2, 4, 5, 66) or 30 kHz within 100 kHz (Bands 12, 13, 71). Points within half a window of the channel are skipped. When the worst point is in a 1 % EBW near-edge window, the value reads `dBm in <W> kHz (1% EBW window)`. | −13 dBm (43 + 10·log10 P) | §24.238, §27.53(h), §22.917, §27.53(g), §27.53(c) |
| Public-safety mask (Band 13) | Worst power in 6.25 kHz over 763–775 and 793–805 MHz. | −35 dBm mobile/portable, −46 dBm fixed | §27.53(c)(3)–(4), (c)(6) |
| GNSS wideband (Band 13) | Worst power in a 1 MHz window centred on each point in 1559–1610 MHz, + GNSS antenna gain (RF review). | ≤ −70 dBW/MHz EIRP (−40 dBm/MHz) | §27.53(f) |
| GNSS discrete (Band 13) | Highest point in 1559–1610 MHz (one RBW), + GNSS antenna gain (RF review). With an RBW wider than 700 Hz the reading also holds any wideband power in that RBW, so it overstates a discrete emission. | ≤ −80 dBW EIRP (−50 dBm) | §27.53(f) |
| PAPR | From `--papr`. Bands 2, 4, 66 only. | ≤ 13 dB | §24.232(d), §27.50(d)(5) |
| Conducted power, 99% OBW, 26 dB EBW | Reported. | — | — |

### Intentional differences from the legacy tool

| Difference | Legacy page |
|---|---|
| **Channel containment** check added. | Channels are always inside the band; no check. |
| **Device type** required; mobile limits in Bands 12/13; fixed-station power N/A where the rule gives no judgeable uplink limit; −46 dBm public safety for fixed stations. | Portable limits only. |
| **Public safety split**: Band 13's 763–775 / 793–805 MHz limit is its own check, and the −13 dBm mask is judged there too. | One mask card; public-safety points judged only at −35 dBm. |
| **Mask coverage guard**: only fully covered windows are judged; N/A until the trace spans every mask segment. | Judges every point, scaling partial windows at the trace ends; PASS on whatever is covered. |
| **PAPR** from `--papr` (N/A in Bands 2, 4, 66 without it). | A PAPR field defaulting to 8 dB. |
| **Band 13 GNSS** (§27.53(f)) judged as two checks, wideband and discrete, from a second trace. | Mentioned in a note only. |
| **Antenna gain** required; cable loss via the offset. | Gain 2 dBi and loss 0.5 dB by default. |

The golden cases each difference changes are listed in `docs/MIGRATION_PLAN.md`.

### Known limits

- Golden cases are the legacy page's simulations and synthetic injected traces; no bench traces yet.
- The tool is in RF review (`lte.yaml` `review: true`). The device-class values, and the 1 kHz minimum near-edge window (the legacy tool's floor, not a CFR value), are flagged `review: true`.
- Band 13's GNSS checks (`functions.lteGnss`, `review: true`) are new, with no legacy equivalent. The GNSS trace is not drawn on the plot; its results are in the check table.
- Spurious emissions beyond the trace span (§2.1051, §2.1057) and frequency stability (§2.1055) need their own measurements.

## Co-location analysis

Several radios in one product: harmonics and intermodulation (`im`), simultaneous-transmission RF exposure (`mpe`), and a certification path and lab test matrix (`plan`). Ported from the legacy `tools/coloc-im`, `coloc-mpe` and `coloc-plan` pages (status `review`); all 139 golden cases match the pages' products, exposure values, paths and test-matrix text. The input is a radio list (YAML or CSV), not a trace. See [examples/README.md](examples/README.md#co-location-examplescoloc) for the format and the Specter sensor example.

### Usage

```console
uv run rfcomp coloc im   <radios.yaml|csv> [--harmonics 2-10] [--im5]
uv run rfcomp coloc mpe  <radios.yaml|csv> --use mobile|portable --separation-cm <cm>
uv run rfcomp coloc plan <radios.yaml|csv> --use mobile|portable --separation-cm <cm> --antenna-spacing-cm <cm> --mains|--no-mains
```

| Option | Meaning |
|---|---|
| `--harmonics` | Highest harmonic, 2–10. Default 10, the §15.33(a) / §2.1057(a) search range. |
| `--im5` | Also compute 5th-order IM (3f1 − 2f2, 3f2 − 2f1). |
| `--use` | Mobile (≥ 20 cm from people: MPE) or portable (< 20 cm: SAR test exemption, or measured SAR from `sar_wkg`). Required, here or as `use:` in a YAML file. |
| `--separation-cm` | Distance from the antennas to people, ≥ 0.5 cm. Required, here or as `separation_cm` in the file. |
| `--antenna-spacing-cm` | Distance between the radios' antennas. Closer than 20 cm with two or more radios transmitting together = co-located (KDB 447498). Required for `plan`. |
| `--mains/--no-mains` | Powered from the AC mains (adds the AC conducted rows). Required for `plan`. |

Values given both in the file and on the command line must agree. `--out`, `--out-dir-name`, `--operator`, `--dut`, `--notes`, `--json` and `--no-plot` work as for `analyze`. Exit code: 0 = PASS, 1 = FAIL, 2 = bad input. The run folder holds `radios_used.csv` (loads back as a radio list) and `products.csv`, `exposure.csv` or `paths.csv` + `plan.csv` instead of a trace. The runs log adds `radios`, `use_condition`, `separation_cm` and `antenna_spacing_cm`.

Required radio inputs are never defaulted: `freq_mhz` and `bw_mhz` (or `whole_band`) for transmitters; `pwr_dbm` and `gain_dbi` for `mpe` and `plan`; for `plan`, `impl`, `device_class` for LTE and CBRS, and the module grant (`grant_gain_dbi`, `same_antenna_type`, `grant_exposure`). A radio without `duty_pct` makes the exposure N/A.

### What each check means

All limits come from `src/rfcomp/limits/common.yaml`, `gnss.yaml`, `lte.yaml`, `cbrs.yaml` and `unii.yaml`.

| Command | Check | Rule | Limit | Cite |
|---|---|---|---|---|
| all | Channel in band | Channel edges inside the authorized band (Wi-Fi 5 GHz: 5150–5350 or 5470–5850 MHz); margin = clearance. | band edges | 47 CFR §15.247, §15.407, Part 22/24/27, Part 96 |
| im | Restricted band: `<product>` | Clearance (MHz) from the product's range to the nearest §15.205 band; ≤ 0 = in the band (band edges count). A product with a Part 15 source in a band is **MEASURE**: §15.205/§15.209 limit its level, which needs a radiated test; the note gives the §15.209 level to verify at 3 m for that band and the test action. Clear: PASS. LTE/CBRS-only products: INFO (the −13 dBm masks cover them). | MEASURE: ≤ §15.209 level (e.g. 43.5 dBµV/m QP at 88–216 MHz, 54 dBµV/m avg / 74 peak above 1 GHz) | §15.205(a), §15.209(a) |
| im | Receiver: `<product>` | The product lands on a host receive band (GNSS L1/L5, LTE downlink, another radio's band): a desense check, not an FCC limit. Products on GNSS L1 are also named in a "GNSS desense risk" header line. | — (INFO) | §27.53(f) for GNSS |
| mpe | Exposure ratio: `<radio>` | Mobile: power density at the separation / MPE at the radio's lowest frequency. Portable: max(conducted, ERP) / P_th, or measured SAR / 1.6 W/kg. Time-averaged by `duty_pct`. | ≤ 1 | §1.1310 Table 1, §1.1307(b)(3)(i)(B) |
| mpe, plan | Sum of exposure ratios | Σ ratios of the radios that transmit together. `plan` uses each band's lowest frequency (every channel). | ≤ 1 | §1.1307(b)(3)(ii)(B), §1.1310, §2.1091, §2.1093 |
| mpe | Minimum separation (MPE) | Where the mobile sum reaches 1 (√ of the sum at 1 cm). | — (INFO) | §1.1310 |
| plan | Antenna gain vs grant | Host antenna gain ≤ the grant's. | grant gain | §2.1043; KDB 996369 |
| plan | Antenna type vs grant | The antenna type is listed on the grant. | yes | §2.1043 |
| plan | Use condition vs grant | Portable use needs a portable grant. | — | §2.1043, §2.1091, §2.1093 |
| plan | ERP / EIRP | LTE: conducted + gain (− 2.15 dB for ERP) vs the band's limit for the device class (fixed: N/A where it needs site data). CBRS: EIRP vs the class limit per 10 MHz + 10·log10(B/10). | e.g. B13 34.77 dBm ERP portable, 44.77 mobile; EUD 23 dBm/10 MHz | §27.50, §24.232, §22.913, §96.41(b) |

**MEASURE** is a result of its own: not judgeable from the inputs, so it never counts as PASS or FAIL. `coloc im` reports `Overall: PASS (N products to measure)` and exits 0 when nothing fails; only a channel outside its band is a FAIL (exit 1). MEASURE is drawn in amber, listed in `checks.csv`/JSON as `MEASURE`, and counted in the runs log (`n_measure`).

The certification path per radio (module grant covers it / Class II permissive change or change in FCC ID / full certification) and the test matrix are reported with the legacy page's wording, in the console, `paths.csv`, `plan.csv` and the plot. The matrix adds one radiated-spurious row per product `coloc im` marks MEASURE on the configured channels, with its frequency, the radios to switch on and the §15.209 level (`plan.csv` columns `freq_MHz`, `radios_on`, `limit`).

![Co-location intermod plot](docs/img/coloc_im_plot.png)

### Intentional differences from the legacy tools

| Difference | Legacy pages |
|---|---|
| **Channel containment** check for every radio given a channel (Wi-Fi 5 GHz: the U-NII sub-bands, not 5350–5470 MHz). | Any channel centre accepted. |
| **Restricted-band products are MEASURE, not FAIL**: §15.205/§15.209 limit levels, which a radio list does not have. Each gives the §15.209 level to verify; `coloc plan` adds a test row for each. | Red "In restricted bands" count. |
| **§15.205 only for products with a Part 15 source**; LTE/CBRS-only products are INFO (judged against the −13 dBm mask instead). | Every product in a restricted band counts as "FCC: restricted". |
| **One check per product**, receiver hits as separate INFO checks. | Two count cards. |
| **Per-radio exposure ratio** judged as well as the sum; outside the P_th range FAIL with no value. | Red ratio cell; ∞. |
| **Required inputs**: power, gain, use, separation, antenna spacing, mains, device class, grant gain, antenna type, grant exposure. Missing duty cycle = N/A. Separation < 0.5 cm is rejected. | Preset values; 0.4 cm becomes 0.5 cm, 0 becomes 20 cm. |
| **Plan verdicts split** into antenna gain, antenna type, use condition, radiated power and exposure checks; licensed power uses the device class and is checked for own designs too. | One merged path; portable LTE and EUD CBRS limits only. |
| **GNSS band selection** (`band: L1`). | Always L1 and L5. |

The golden cases each difference changes are listed in `docs/MIGRATION_PLAN.md`.

### Known limits

- The tools and the RF exposure limits (`common.yaml`, `review: true`) are in RF review. The co-location spacing (20 cm, KDB 447498) is new in `common.yaml` and flagged `review: true`.
- The planner predicts where products can fall, not how strong they are; only a radiated measurement settles levels.
- Restricted bands below 30 MHz are not modelled (products under 30 MHz are dropped, as on the page).
- MPE below 300 MHz keeps the legacy curve (GitHub issue #2); no preset transmits there.
- The §1.1307(b)(3)(i)(A) 1 mW and (C) Table 1 ERP exemptions are not offered: outside the P_th formula's range a portable radio is "not exempt".

## Device reports

`rfcomp report` builds one self-contained document per device under test from runs already in the results root: for Adham, a test lab, or a certification file. Nothing is re-analysed; each run's `run.json`, plot and tables are read as they were written.

### Usage

```console
uv run rfcomp report --dut "<name>" [--since YYYY-MM-DD] [--until YYYY-MM-DD] [--run <run_name> ...] \
    [--latest-only] [--format html|pdf|both] [--out DIR] [--title TEXT] [--prepared-by NAME]
```

| Option | Meaning | Default |
|---|---|---|
| `--dut` | The `--dut` name the runs were made with (exact match). | required |
| `--since`, `--until` | First and last run date to include (local date, inclusive). | all dates |
| `--run` | Include only this run folder; repeat for several. Each must be for `--dut` and inside the dates. | all matching runs |
| `--latest-only` | Keep the newest run per tech, band/channel and class (co-location: radio list and use). | off |
| `--format` | `html`, `pdf` or `both`. The PDF is rendered from the same HTML and needs the `pdf` extra. | `html` |
| `--out` | Results root to read runs from and write the report into. | `~/rfcomp-results` |
| `--title` | Report title. | `Pre-compliance report: <dut>` |
| `--prepared-by` | Name on the cover. | `$RFCOMP_OPERATOR`, else the OS user |

Runs are selected from `runs_log.csv` (rebuilt first if missing). Exit code: 0 = no check FAILs, 1 = at least one included check FAILs (the report is still written), 2 = bad input (unknown DUT or run, bad dates, no runs, or `--format pdf|both` without the extra).

### What the report contains

1. **Cover:** DUT, date range, prepared by, the rfcomp version and git commit that built the report and made the runs, limits version, and the overall verdict. The verdict is FAIL if any check fails. It is "PASS with items not evaluated or to measure" if any check is N/A, MEASURE or a result type this version doesn't know. Otherwise it is PASS.
2. **Summary matrix:** one row per run with tech, band/channel, class, method/detector and verdict, and its FAIL, N/A, MEASURE and RF review counts.
3. **Action list:** every FAIL with its margin, every N/A with its "widen span / needs input" note, every MEASURE item (co-location intermod products to measure), and every check whose limit is in RF review. Unknown result types get their own list, shown by name.
4. **One section per run:** settings (RBW and its source, offset and its source, antenna gain, method/detector, band/channel, device class), the check table as the CLI prints it (value, limit, margin, result, cite, note), and the run's plot.
5. **Co-location:** `coloc im`, `mpe` and `plan` runs, with the exposure table, the certification path per radio and the plan's test matrix.
6. **Traceability:** for every run, the input file(s) with SHA-256, run name and ID, timestamps, operator, rfcomp version, git commit, limits version, results folder, and the SHA-256 of its `run.json`.
7. **Sign-off:** reviewed by, date, signature and notes, left blank.

Values are displayed as the CLI shows them (dB to 0.01 dB) from the runs' full-precision results.

### Output

```
<out>/reports/<YYYYMMDD-HHMMSS>_<dut-slug>_<id>/
  <name>.html             one file, plots base64-embedded, print-friendly, no network or external assets
  <name>.pdf              with --format pdf|both
  <name>_manifest.json    included run names with the SHA-256 of each run.json, selection, file hashes
```

Existing folders are never overwritten. The same runs and options give byte-identical HTML, except for the generation time, which appears once, in `<p class="generated" id="generated">`.

PDF output uses [WeasyPrint](https://weasyprint.org/) (on Linux it also needs Pango):

```console
uv sync --extra pdf
uv run rfcomp report --dut "Specter sensor" --format both
```

### Example

`examples/report/build_example_report.py` runs the HaLow, CBRS, Wi-Fi (2.4 GHz and U-NII), LTE and co-location examples under DUT "Specter sensor (example)" into a temporary results root and builds the report. Its output is [docs/img/example_report.html](docs/img/example_report.html) (13 runs: overall FAIL, with 7 FAIL, 14 N/A, 14 MEASURE and 18 RF review items).

```console
uv run --extra pdf --with pypdfium2 python examples/report/build_example_report.py
```

![Example report, first page](docs/img/example_report.png)

## Dashboard

`rfcomp serve` runs a web dashboard over the results root, for the RF team on the office network. It does what the CLI does (`analyze`, `coloc im|mpe|plan`, `report`, `log rebuild`) through the same code, so a run gives the same results, files and runs-log row from either.

> **Office network only.** The dashboard has no login. Bind it to the LAN, never to the internet: no port forwarding, no public host, no tunnel.

### Start

```console
uv run rfcomp serve --host 0.0.0.0 --port 8000 [--out DIR] [--max-upload-mb 50]
```

| Option | Meaning | Default |
|---|---|---|
| `--host` | Address to bind. `0.0.0.0` serves the office LAN; `127.0.0.1` this machine only. | `127.0.0.1` |
| `--port` | Port. | `8000` |
| `--out` | Results root. | `$RFCOMP_RESULTS`, else `~/rfcomp-results` of the user running the server |
| `--max-upload-mb` | Largest upload accepted: each file, and all files of one form together. Larger uploads get HTTP 413. | `50` |

Then open `http://<host-name>:8000/`. It needs no internet access: plain CSS and a few lines of JavaScript are served from the package, with no CDN or external fonts. `GET /healthz` returns JSON with the version, commit, limits version, results root and whether the root is writable.

### Pages

Every page carries the banner "Pre-compliance reference, not legal advice. Office network only."

- **Home:** the latest runs, a count by verdict, and links to the other pages.
- **Analyze:** pick a technology and the form shows that tech's `rfcomp analyze` options, with the CLI's flag names and help. The form is built from the same input models as the CLI, so the two can't drift. Required options (`--class`, `--bw`, `--band`, `--channel` and so on) are required in the form too and never defaulted. Upload the trace, plus the peak/average trace, GNSS trace and `--offset-from` VNA sweep where the tech takes them. Fill in DUT (suggested from the runs log) and operator (remembered by the browser). The run opens when it's done.
- **Run:** the Overall line, the settings, the checks table (value, limit, margin, result, cite, note, rounded as the console rounds them, with the same N/A notes), the plot, the co-location tables, and a download link for every file in the run folder.
- **Co-location:** upload a radio list (YAML or CSV) or pick one from an earlier co-location run, then run `im`, `mpe` or `plan` with their options.
- **History:** the runs log, newest first, filterable by DUT, tech, verdict and date range, 50 to a page. **Rebuild log** is `rfcomp log rebuild`.
- **Reports:** build a device report with the `rfcomp report` options (DUT, dates, runs, latest only, title, prepared by). The report shows inline, with download links for the HTML, the manifest, and the PDF when the server has the `pdf` extra (otherwise the PDF option isn't offered). Past reports are listed.

Bad input gets the CLI's error message on the form with HTTP 400. That covers a missing required option, an unparseable trace, a missing RBW, a bad radio list, and a file type the CLI doesn't read (traces: `.csv .txt .tsv .dat`; VNA sweeps: `.csv .txt`; radio lists: `.yaml .yml .csv .txt`).

| Analyze | Run |
|---|---|
| ![Analyze page](docs/img/dashboard_analyze.png) | ![Run page](docs/img/dashboard_run.png) |

| History | Reports |
|---|---|
| ![History page](docs/img/dashboard_history.png) | ![Reports page](docs/img/dashboard_reports.png) |

### Sharing a results root with the CLI

The CLI and the dashboard use the same folder layout, file names, `runs_log.csv` and report manifests, so one root serves both. Run `rfcomp analyze ... --out DIR` on the same host, or set `RFCOMP_RESULTS` for the server and pass the same folder to the CLI with `--out`. A CLI run shows up in the dashboard on the next page load, and dashboard runs are in `rfcomp log rebuild` and `rfcomp report`.

- **Uploads:** each run keeps its uploaded files in `<run>/inputs/`, under a sanitised name (letters, digits, `.`, `_`, `-`). `run.json` records them as `inputs/<name>`, with the SHA-256 of the uploaded bytes. Upload folders in flight are hidden (`.tmp-upload-*`) and removed after the run.
- **Older roots:** a `runs_log.csv` written by an older rfcomp (a different header) is rebuilt from the run folders the first time the dashboard or `rfcomp report` reads it, and one line is logged. On a read-only root it is read as is, with missing columns left empty.
- **Concurrency:** two runs started at the same moment get distinct run folders. The runs-log rebuild holds an exclusive lock on the root folder (`flock`), so CLI processes and dashboard requests never interleave their writes.
- **Responsiveness:** each analysis runs in a worker thread, so one slow trace doesn't block other pages. The plot is drawn as the CLI draws it (matplotlib, Agg backend).
- **URLs:** run, report and file names in URLs must name an existing folder or file in the root. `..`, absolute paths, hidden files and symlinks get 404.

### Demo root

`examples/dashboard/seed_example_root.py` fills a temporary root with the 13 example runs (the same ones as the [example report](#example)) and one report. Add `--serve` to open the dashboard on it:

```console
uv run python examples/dashboard/seed_example_root.py --serve --port 8765
```

The screenshots above come from `node scripts/dashboard_screenshots.js http://127.0.0.1:8765` (Playwright, headless) against that demo root.

## Development

```console
uv run pytest
uv run ruff check .
```

The legacy HTML tools in `legacy/` are the reference implementation and are not edited. Golden values are re-captured with `node scripts/capture_golden.js` and `node scripts/capture_halow.js` (Playwright, from `legacy/rf-lab`).

> Pre-compliance reference, not legal advice. Confirm against current eCFR and FCC KDB procedures.
