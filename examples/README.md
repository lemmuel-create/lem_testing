# Examples

Run these from the repository root after `uv sync`. Exit code: 0 = PASS, 1 = FAIL, 2 = bad input. Each run also writes a results folder under `~/rfcomp-results` (see [Run outputs](#run-outputs)). These runs used `RFCOMP_OPERATOR=example`.

All traces here are synthetic (legacy simulations or golden shapes) in MHz and dBm per RBW, not bench measurements.

## HaLow (`examples/halow/`)

| File | What it is | RBW |
|---|---|---|
| `halow/halow_sim_1mhz_915_24dbm_pass.csv` | HaLow 1 MHz channel at 915 MHz, 24 dBm, simulated by the legacy RF Lab bandwidth page (golden case `sim-halow1-24dbm`, exact trace). Passes. | file header |
| `halow/halow_sim_1mhz_902p5_24dbm_fail.csv` | The same signal on the lowest channel, 902.5 MHz, generated with the legacy simulator (`rfmath.js` `simulateSignal`). Fails band edge and §15.215(c). | file header |
| `halow/halow_bw6_500p5khz_pass.csv` | Golden case `csv-bw6-500p5-pass`: flat top, 6 dB bandwidth 500.5 kHz (just above 500 kHz). | `--rbw` |
| `halow/halow_bw6_499p5khz_fail.csv` | Golden case `csv-bw6-499p5-fail`: the same shape at 499.5 kHz (just below). | `--rbw` |
| `halow/halow_bw6_500p5khz_pass_rbw_header.csv` | The 500.5 kHz trace with a Keysight-style header (`Resolution Bandwidth,100000,Hz`). | file header |
| `halow/vna_cable_example.csv` | Synthetic VNA sweep of a cable + attenuator path (not a real measurement). | — |

### Passing channel (915 MHz)

```console
$ uv run rfcomp analyze examples/halow/halow_sim_1mhz_915_24dbm_pass.csv --tech halow --antenna-gain 6 --center 915 --dut "HaLow module (example)"
rfcomp 0.3.0 · halow · halow_sim_1mhz_915_24dbm_pass.csv
2401 points, 913.9920–916.0080 MHz, RBW 100 kHz (from file), offset 0 dB, antenna 6 dBi, band edge peak method
Measured 6 dB centre 914.9990 MHz (-1.0 kHz from --center 915 MHz)

Check                                               Value                Limit         Margin  Result  Cite
----------------------------  ---------------------------  -------------------  -------------  ------  ----------------------------
6 dB bandwidth                                885.398 kHz          500.000 kHz    385.398 kHz  PASS    47 CFR §15.247(a)(2)
99% OBW                                       968.762 kHz                    —              —  INFO    ISED RSS-Gen (reported only)
Channel power (est.)                            24.00 dBm            30.00 dBm        6.00 dB  PASS    47 CFR §15.247(b)(3)
Peak PSD                                    0.40 dBm/3kHz        8.00 dBm/3kHz        7.60 dB  PASS    47 CFR §15.247(e)
Band edge (peak)                                        —                    —              —  N/A     47 CFR §15.247(d)
20 dB BW in band [RF review]  M1 914.438 / M2 915.565 MHz  902.000–928.000 MHz  12434.768 kHz  PASS    47 CFR §15.215(c)

Notes:
  Band edge (peak): Not evaluated: trace does not cross 902 or 928 MHz.

Overall: PASS (not evaluated: Band edge (peak))

Pre-compliance reference, not legal advice. Confirm against current eCFR and FCC KDB procedures.

Results: ~/rfcomp-results/20261130-122242_halow_sim_1mhz_915_24dbm_pass_de84e5
$ echo $?
0
```

![HaLow pass plot](../docs/img/halow_plot_pass.png)

### Failing edge channel (902.5 MHz)

```console
$ uv run rfcomp analyze examples/halow/halow_sim_1mhz_902p5_24dbm_fail.csv --tech halow --antenna-gain 6 --center 902.5 --dut "HaLow module (example)"
rfcomp 0.3.0 · halow · halow_sim_1mhz_902p5_24dbm_fail.csv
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

Results: ~/rfcomp-results/20261130-122243_halow_sim_1mhz_902p5_24dbm_fail_82447b
$ echo $?
1
```

![HaLow fail plot](../docs/img/halow_plot_fail.png)

The 20 dB markers sit at 901.938 MHz, below the 902 MHz edge (§15.215(c)). The skirt below 902 MHz rises above the band-edge limit line (peak − 20 dBc). The hatched span is the 99% OBW.

### 6 dB bandwidth boundary pair (`--rbw` required)

```console
$ uv run rfcomp analyze examples/halow/halow_bw6_500p5khz_pass.csv --tech halow --antenna-gain 6 --rbw 100 --no-plot
rfcomp 0.3.0 · halow · halow_bw6_500p5khz_pass.csv
2001 points, 914.0000–916.0000 MHz, RBW 100 kHz (from --rbw), offset 0 dB, antenna 6 dBi, band edge peak method
Measured 6 dB centre 915.0000 MHz

Check                                               Value                Limit         Margin  Result  Cite
----------------------------  ---------------------------  -------------------  -------------  ------  ----------------------------
6 dB bandwidth                                500.500 kHz          500.000 kHz      0.500 kHz  PASS    47 CFR §15.247(a)(2)
99% OBW                                       496.067 kHz                    —              —  INFO    ISED RSS-Gen (reported only)
Channel power (est.)                             6.95 dBm            30.00 dBm       23.05 dB  PASS    47 CFR §15.247(b)(3)
Peak PSD                                  -15.23 dBm/3kHz        8.00 dBm/3kHz       23.23 dB  PASS    47 CFR §15.247(e)
Band edge (peak)                                        —                    —              —  N/A     47 CFR §15.247(d)
20 dB BW in band [RF review]  M1 914.726 / M2 915.274 MHz  902.000–928.000 MHz  12726.417 kHz  PASS    47 CFR §15.215(c)

Notes:
  Band edge (peak): Not evaluated: trace does not cross 902 or 928 MHz.

Overall: PASS (not evaluated: Band edge (peak))

Pre-compliance reference, not legal advice. Confirm against current eCFR and FCC KDB procedures.

Results: ~/rfcomp-results/20261130-122244_halow_bw6_500p5khz_pass_aa2e8e
$ echo $?
0
```

```console
$ uv run rfcomp analyze examples/halow/halow_bw6_499p5khz_fail.csv --tech halow --antenna-gain 6 --rbw 100 --no-plot
rfcomp 0.3.0 · halow · halow_bw6_499p5khz_fail.csv
2001 points, 914.0000–916.0000 MHz, RBW 100 kHz (from --rbw), offset 0 dB, antenna 6 dBi, band edge peak method
Measured 6 dB centre 915.0000 MHz

Check                                               Value                Limit         Margin  Result  Cite
----------------------------  ---------------------------  -------------------  -------------  ------  ----------------------------
6 dB bandwidth                                499.500 kHz          500.000 kHz     -0.500 kHz  FAIL    47 CFR §15.247(a)(2)
99% OBW                                       495.126 kHz                    —              —  INFO    ISED RSS-Gen (reported only)
Channel power (est.)                             6.94 dBm            30.00 dBm       23.06 dB  PASS    47 CFR §15.247(b)(3)
Peak PSD                                  -15.23 dBm/3kHz        8.00 dBm/3kHz       23.23 dB  PASS    47 CFR §15.247(e)
Band edge (peak)                                        —                    —              —  N/A     47 CFR §15.247(d)
20 dB BW in band [RF review]  M1 914.727 / M2 915.273 MHz  902.000–928.000 MHz  12726.917 kHz  PASS    47 CFR §15.215(c)

Notes:
  Band edge (peak): Not evaluated: trace does not cross 902 or 928 MHz.

Overall: FAIL (not evaluated: Band edge (peak))

Pre-compliance reference, not legal advice. Confirm against current eCFR and FCC KDB procedures.

Results: ~/rfcomp-results/20261130-122244_halow_bw6_499p5khz_fail_c16a01
$ echo $?
1
```

### RBW from the file header

No `--rbw` is needed when the header states it. If both are given they must agree:

```console
$ uv run rfcomp analyze examples/halow/halow_bw6_500p5khz_pass_rbw_header.csv --tech halow --antenna-gain 6 --rbw 30
Error: examples/halow/halow_bw6_500p5khz_pass_rbw_header.csv: RBW mismatch: the file states 100 kHz but --rbw is 30 kHz.
$ echo $?
2
```

Without a header and without `--rbw`:

```console
$ uv run rfcomp analyze examples/halow/halow_bw6_500p5khz_pass.csv --tech halow --antenna-gain 6
Error: examples/halow/halow_bw6_500p5khz_pass.csv: the file does not state an RBW; pass --rbw <kHz>.
$ echo $?
2
```

### JSON output, 12.5 dBi antenna

With a 12.5 dBi antenna the conducted-power limit drops to 30 − (12.5 − 6) = 23.5 dBm (§15.247(b)(4)). First lines of the JSON:

```console
$ uv run rfcomp analyze examples/halow/halow_bw6_499p5khz_fail.csv --tech halow --antenna-gain 12.5 --rbw 100 --no-plot --json
{
  "run": {
    "run_name": "20261130-122245_halow_bw6_499p5khz_fail_b5e8bd",
    "run_id": "b5e8bd",
    "timestamp_local": "2026-11-30T12:22:45-08:00",
    "timestamp_utc": "2026-11-30T20:22:45+00:00",
    "operator": "example",
    "dut": "",
    "center_MHz": null,
    "notes": "",
    "tech": "halow",
    "input_file": "examples/halow/halow_bw6_499p5khz_fail.csv",
    "input_sha256": "291b94f0abd04c2f2cbce1fdb07a8284e90e458ab9c1d876d0b3f0b564876983",
    "points": 2001,
    "span_start_MHz": 914.0,
    "span_stop_MHz": 916.0,
    "rbw_kHz": 100.0,
    "rbw_source": "flag",
    "offset_dB": 0.0,
    "offset_source": "none",
    "offset_file": "",
    "offset_file_sha256": "",
    "antenna_gain_dBi": 12.5,
    "method": "peak",
    "device_class": "",
    "bw_mhz": null,
    "channel_low_MHz": null,
    "channel_high_MHz": null,
    "papr_db": null,
    "verdict": "FAIL",
    "n_fail": 1,
    "rfcomp_version": "0.3.0",
    "git_commit": "130ce69",
    "limits_version": "2026.11.5",
    "failed_checks": "6 dB bandwidth",
    "results_folder": "~/rfcomp-results/20261130-122245_halow_bw6_499p5khz_fail_b5e8bd",
    "outputDir": "~/rfcomp-results/20261130-122245_halow_bw6_499p5khz_fail_b5e8bd"
  },
  "settings": {
    "trace": "examples/halow/halow_bw6_499p5khz_fail.csv",
...
```

## Using a VNA sweep for the offset

`--offset-from <vna.csv>` sets the reference offset from a VNA export of the cable and attenuator path instead of a fixed `--offset`. The file has a `freq_MHz,S11_dB,S21_dB,S12_dB,S22_dB` header (the team's conducted-setup sweeps in Drive > Conducted > VNA use it). `examples/halow/vna_cable_example.csv` is a synthetic sweep, not a real measurement:

```console
$ head -6 examples/halow/vna_cable_example.csv
# Synthetic example VNA export (cable + 30 dB attenuator), not a real sweep
freq_MHz,S11_dB,S21_dB,S12_dB,S22_dB
900.000,-22.60,-33.40,-33.40,-23.60
902.000,-22.10,-33.50,-33.50,-23.10
904.000,-22.30,-33.60,-33.60,-23.30
906.000,-22.50,-33.70,-33.70,-23.50
...
```

The offset is −S21, linearly interpolated in dB: for HaLow at `--center` if given, else at the measured 6 dB centre; for CBRS at the assigned channel centre. Here the measured centre is 914.999 MHz:

```console
$ uv run rfcomp analyze examples/halow/halow_sim_1mhz_915_24dbm_pass.csv --tech halow --antenna-gain 6 --offset-from examples/halow/vna_cable_example.csv --no-plot
rfcomp 0.3.0 · halow · halow_sim_1mhz_915_24dbm_pass.csv
2401 points, 913.9920–916.0080 MHz, RBW 100 kHz (from file), offset 34.15 dB (from examples/halow/vna_cable_example.csv at 914.999 MHz), antenna 6 dBi, band edge peak method
Measured 6 dB centre 914.9990 MHz

Check                                               Value                Limit         Margin  Result  Cite
----------------------------  ---------------------------  -------------------  -------------  ------  ----------------------------
6 dB bandwidth                                885.398 kHz          500.000 kHz    385.398 kHz  PASS    47 CFR §15.247(a)(2)
99% OBW                                       968.762 kHz                    —              —  INFO    ISED RSS-Gen (reported only)
Channel power (est.)                            58.15 dBm            30.00 dBm      -28.15 dB  FAIL    47 CFR §15.247(b)(3)
Peak PSD                                   34.55 dBm/3kHz        8.00 dBm/3kHz      -26.55 dB  FAIL    47 CFR §15.247(e)
Band edge (peak)                                        —                    —              —  N/A     47 CFR §15.247(d)
20 dB BW in band [RF review]  M1 914.438 / M2 915.565 MHz  902.000–928.000 MHz  12434.768 kHz  PASS    47 CFR §15.215(c)

Notes:
  Band edge (peak): Not evaluated: trace does not cross 902 or 928 MHz.

Overall: FAIL (not evaluated: Band edge (peak))

Pre-compliance reference, not legal advice. Confirm against current eCFR and FCC KDB procedures.

Results: ~/rfcomp-results/20261130-122245_halow_sim_1mhz_915_24dbm_pass_3c5475
$ echo $?
1
```

The run is a FAIL only because the 34 dB offset takes this example's 24 dBm signal to 58 dBm. With `--center 908` the offset is read at 908 MHz instead:

```console
$ uv run rfcomp analyze examples/halow/halow_sim_1mhz_915_24dbm_pass.csv --tech halow --antenna-gain 6 --offset-from examples/halow/vna_cable_example.csv --center 908 --no-plot
rfcomp 0.3.0 · halow · halow_sim_1mhz_915_24dbm_pass.csv
2401 points, 913.9920–916.0080 MHz, RBW 100 kHz (from file), offset 33.80 dB (from examples/halow/vna_cable_example.csv at 908.000 MHz), antenna 6 dBi, band edge peak method
Measured 6 dB centre 914.9990 MHz (+6999.0 kHz from --center 908 MHz)
...
```

`--offset-col` picks another column (default `S21_dB`). Each of these is an error (exit 2):

```console
$ uv run rfcomp analyze examples/halow/halow_sim_1mhz_915_24dbm_pass.csv --tech halow --antenna-gain 6 --offset-from examples/halow/vna_cable_example.csv --offset 30
Error: use either --offset or --offset-from, not both.
$ echo $?
2
```

```console
$ uv run rfcomp analyze examples/halow/halow_sim_1mhz_915_24dbm_pass.csv --tech halow --antenna-gain 6 --offset-from examples/halow/vna_cable_example.csv --center 935
Error: 935.000 MHz is outside the VNA sweep 900–930 MHz in vna_cable_example.csv
$ echo $?
2
```

The runs log and `<run>_run.json` record `offset_source` (`flag`, `vna` or `none`), `offset_file` and `offset_file_sha256`.

## CBRS (`examples/cbrs/`)

| File | What it is | RBW |
|---|---|---|
| `cbrs/cbrs_eud_sensor_pass.csv` | EUD sensor-like signal, 10 MHz channel 3620–3630 MHz, 18 dBm conducted, spectral-regrowth shoulder −45 dBc; span 3525–3725 MHz so every mask segment is judged. Passes with a 2 dBi antenna. | file header (30 kHz) |
| `cbrs/cbrs_catA_gateway_psd_fail.csv` | Category A gateway-like signal, 10 MHz channel 3600–3610 MHz, 23.7 dBm conducted; same span. With a 6 dBi antenna the 10 MHz EIRP passes (29.69 dBm) but the 1 MHz EIRP is 20.29 dBm/MHz, over 20. | file header (30 kHz) |

Both were generated with the legacy simulator (`rfmath.js` `simulateSignal`, the cbrs-mask page's shape parameters).

### EUD sensor (passes)

```console
$ uv run rfcomp analyze examples/cbrs/cbrs_eud_sensor_pass.csv --tech cbrs --class eud --bw 10 --channel-low 3620 --antenna-gain 2 --dut "CBRS sensor (example)"
rfcomp 0.5.1 · cbrs · cbrs_eud_sensor_pass.csv
In RF review: CBRS 3550–3700 MHz (Part 96) limits await RF engineer sign-off (pre-compliance use only).
8001 points, 3525.0000–3725.0000 MHz, RBW 30 kHz (from file), offset 0 dB, antenna 2 dBi
End user device (EUD), 10 MHz channel 3620.000–3630.000 MHz

Check                                                       Value           Limit     Margin  Result  Cite
------------------------  ---------------------------------------  --------------  ---------  ------  ---------------------
Channel in 3550–3700 MHz                    3620.000–3630.000 MHz   3550–3700 MHz  70.00 MHz  PASS    47 CFR Part 96
Max EIRP in any 10 MHz                                  19.99 dBm       23.00 dBm    3.01 dB  PASS    47 CFR §96.41(b)
Max EIRP in any 1 MHz                               10.59 dBm/MHz               —          —  INFO    No PSD limit for EUDs
Total EIRP                                              20.00 dBm               —          —  INFO    47 CFR §96.41(b)
Emission mask             -30.01 dBm in 100.2 kHz (1% EBW window)  -13.00 dBm/MHz   17.01 dB  PASS    47 CFR §96.41(e)
ACLR                                                     44.22 dB        30.00 dB   14.22 dB  PASS    47 CFR §96.41(e)
99% OBW                                              9064.489 kHz               —          —  INFO    Reported only
26 dB EBW                                           10015.887 kHz               —          —  INFO    Reported only

Notes:
  Total EIRP: Not judged; reference 23 + 10·log10(10/10) = 23.00 dBm (the limit is a density, judged per 10 MHz)
  Emission mask: Worst at 3630.075 MHz: -13 dBm/MHz within 10 MHz above the channel

Overall: PASS

Pre-compliance reference, not legal advice. Confirm against current eCFR and FCC KDB procedures.

Results: ~/rfcomp-results/20261130-134904_cbrs_eud_sensor_pass_862516
$ echo $?
0
```

![CBRS pass plot](../docs/img/cbrs_plot_pass.png)

### Category A gateway (PSD over)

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

Results: ~/rfcomp-results/20261130-134905_cbrs_catA_gateway_psd_fail_8709ee
$ echo $?
1
```

![CBRS fail plot](../docs/img/cbrs_plot_fail.png)

### A span too short for the mask

The legacy page's own simulation (EUD, 20 MHz at 3615–3635 MHz) only spans ±35 MHz. Every judged window passes, but the −25/−40 dBm/MHz segments below 3540/3530 and above 3710/3720 MHz are outside the trace, so the mask is N/A and the overall line says so:

```console
$ uv run rfcomp analyze ~/legacy_sim_eud_20mhz.csv --tech cbrs --class eud --bw 20 --center 3625 --antenna-gain 1.5 --no-plot
rfcomp 0.3.0 · cbrs · legacy_sim_eud_20mhz.csv
4001 points, 3580.0000–3670.0000 MHz, RBW 30 kHz (from file), offset 0 dB, antenna 1.5 dBi
End user device (EUD), 20 MHz channel 3615.000–3635.000 MHz

Check                                     Value           Limit     Margin  Result  Cite
------------------------  ---------------------  --------------  ---------  ------  ---------------------
Channel in 3550–3700 MHz  3615.000–3635.000 MHz   3550–3700 MHz  65.00 MHz  PASS    47 CFR Part 96
Max EIRP in any 10 MHz                19.00 dBm       23.00 dBm    4.00 dB  PASS    47 CFR §96.41(b)
Max EIRP in any 1 MHz              9.11 dBm/MHz               —          —  INFO    No PSD limit for EUDs
Total EIRP                            21.50 dBm               —          —  INFO    47 CFR §96.41(b)
Emission mask                -26.98 dBm/200 kHz  -13.00 dBm/MHz   13.98 dB  N/A     47 CFR §96.41(e)
ACLR                                   42.60 dB        30.00 dB   12.60 dB  PASS    47 CFR §96.41(e)
99% OBW                           18124.313 kHz               —          —  INFO    Reported only
26 dB EBW                         20028.426 kHz               —          —  INFO    Reported only

Notes:
  Total EIRP: Not judged; reference 23 + 10·log10(20/10) = 26.01 dBm (the limit is a density, judged per 10 MHz)
  Emission mask: Not evaluated: no failure in the judged part. Widen the span to 3529.000–3721.000 MHz (trace 3580.000–3670.000 MHz); mask segments outside it are not judged.

Overall: PASS (not evaluated: Emission mask)

Pre-compliance reference, not legal advice. Confirm against current eCFR and FCC KDB procedures.

Results: ~/rfcomp-results/20261130-122247_cbrs_legacy_sim_eud_20mhz_bd93e3
$ echo $?
0
```

## Wi-Fi 2.4 GHz (`examples/wifi24/`)

| File | What it is | RBW |
|---|---|---|
| `wifi24/wifi24_ch6_ofdm20_17dbm_pass.csv` | 802.11 20 MHz OFDM on channel 6 (2437 MHz), 17 dBm conducted, shoulder −38 dBc; span 2300–2510 MHz so both restricted bands are covered. Passes with a 2 dBi antenna. | file header (100 kHz) |
| `wifi24/wifi24_ch11_ofdm20_22dbm_fail.csv` | The same shape on channel 11 (2462 MHz) at 22 dBm, shoulder −33 dBc. The 2483.5–2500 MHz restricted band fails by 5.24 dB. | file header (100 kHz) |

Both were generated with the legacy simulator (`scripts/make_wifi_examples.py`, the wifi-24 page's OFDM shape).

### Channel 6 (passes)

```console
$ uv run rfcomp analyze examples/wifi24/wifi24_ch6_ofdm20_17dbm_pass.csv --tech wifi24 --antenna-gain 2 --channel 6 --dut "Wi-Fi module (example)"
rfcomp 0.5.2 · wifi24 · wifi24_ch6_ofdm20_17dbm_pass.csv
In RF review: Wi-Fi 2.4 GHz (§15.247) limits await RF engineer sign-off (pre-compliance use only).
4201 points, 2300.0000–2510.0000 MHz, RBW 100 kHz (from file), offset 0 dB, antenna 2 dBi, band edge peak method, average detector
Measured 6 dB centre 2436.9788 MHz (-21.2 kHz from channel 6, 2437 MHz)

Check                                                           Value                  Limit         Margin  Result  Cite
--------------------------------------  -----------------------------  ---------------------  -------------  ------  ----------------------------------------
6 dB bandwidth                                          17801.368 kHz            500.000 kHz  17301.368 kHz  PASS    47 CFR §15.247(a)(2)
99% OBW                                                 18520.662 kHz                      —              —  INFO    ISED RSS-Gen (reported only)
Channel power (est.)                                        17.00 dBm              30.00 dBm       13.00 dB  PASS    47 CFR §15.247(b)(3)
Peak PSD                                              -19.98 dBm/3kHz          8.00 dBm/3kHz       27.98 dB  PASS    47 CFR §15.247(e)
Band edge < 2400 MHz (peak)                                 67.19 dBc              20.00 dBc       47.19 dB  PASS    47 CFR §15.247(d)
Band edge > 2483.5 MHz (peak)                               73.05 dBc              20.00 dBc       53.05 dB  PASS    47 CFR §15.247(d)
Restricted 2483.5–2500 (EIRP, average)                 -65.81 dBm/MHz         -41.23 dBm/MHz       24.58 dB  PASS    47 CFR §15.205(a), §15.209(a)
Restricted 2483.5–2500 (EIRP, peak)                                 —                      —              —  N/A     47 CFR §15.205(a), §15.209(a), §15.35(b)
Restricted 2310–2390 (EIRP, average)                   -66.05 dBm/MHz         -41.23 dBm/MHz       24.82 dB  PASS    47 CFR §15.205(a), §15.209(a)
Restricted 2310–2390 (EIRP, peak)                                   —                      —              —  N/A     47 CFR §15.205(a), §15.209(a), §15.35(b)
20 dB BW in band [RF review]            M1 2426.389 / M2 2447.669 MHz  2400.000–2483.500 MHz  26389.124 kHz  PASS    47 CFR §15.215(c)

Notes:
  Restricted 2483.5–2500 (EIRP, peak): Not evaluated: needs a peak-detector trace (--peak-trace FILE or rerun with --detector peak).
  Restricted 2310–2390 (EIRP, peak): Not evaluated: needs a peak-detector trace (--peak-trace FILE or rerun with --detector peak).

Overall: PASS (not evaluated: Restricted 2483.5–2500 (EIRP, peak), Restricted 2310–2390 (EIRP, peak))

Pre-compliance reference, not legal advice. Confirm against current eCFR and FCC KDB procedures.

Results: ~/rfcomp-results/20261130-140501_wifi24_ch6_ofdm20_17dbm_pass_34611b
$ echo $?
0
```

![Wi-Fi 2.4 GHz pass plot](../docs/img/wifi24_plot_pass.png)

### Channel 11 at 22 dBm (restricted band above 2483.5 MHz fails)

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

Results: ~/rfcomp-results/20261130-140501_wifi24_ch11_ofdm20_22dbm_fail_0a8c9e
$ echo $?
1
```

## Wi-Fi 5 GHz U-NII (`examples/unii/`)

| File | What it is | RBW |
|---|---|---|
| `unii/unii2c_ch100_18dbm_pass.csv` | U-NII-2C 20 MHz, channel 100 (5490–5510 MHz), 18 dBm conducted; span 5340–5740 MHz covers the 5350–5460 MHz restricted band and both §15.407(b) sides. Passes with a 3 dBi antenna; the 4500–5150 MHz restricted band is outside the span, so it is N/A and named on the Overall line. | file header (300 kHz) |
| `unii/unii2a_ch64_23dbm_fail.csv` | U-NII-2A 20 MHz, channel 64 (5310–5330 MHz), 23 dBm conducted, shoulder −30 dBc. Fails PSD (11.19 dBm/MHz) and the 5350–5460 MHz restricted band. | file header (300 kHz) |

Generated with `scripts/make_wifi_examples.py` (the wifi-unii page's 20 MHz shape).

### U-NII-2C channel 100, indoor AP (passes)

```console
$ uv run rfcomp analyze examples/unii/unii2c_ch100_18dbm_pass.csv --tech unii --class apIndoor --bw 20 --channel 100 --antenna-gain 3 --dut "Wi-Fi AP (example)"
rfcomp 0.5.2 · unii · unii2c_ch100_18dbm_pass.csv
In RF review: Wi-Fi 5 GHz U-NII (§15.407) limits await RF engineer sign-off (pre-compliance use only).
4001 points, 5340.0000–5740.0000 MHz, RBW 300 kHz (from file), offset 0 dB, antenna 3 dBi, average detector
U-NII-2C channel 100 (20 MHz, 5490–5510 MHz), apIndoor (limits: any device)

Check                                                 Value           Limit         Margin  Result  Cite
------------------------------------  ---------------------  --------------  -------------  ------  --------------------------------------------------------
26 dB EBW (B)                                 21028.089 kHz               —              —  INFO    47 CFR §15.407(a)(2) (reported)
99% OBW                                       17809.462 kHz               —              —  INFO    ISED RSS-Gen (reported only)
Channel in U-NII-2C                   5490.000–5510.000 MHz   5470–5725 MHz  20000.000 kHz  PASS    47 CFR §15.407(a)(2)
Channel power (est.)                              18.01 dBm       24.00 dBm        5.99 dB  PASS    47 CFR §15.407(a)(2)
Peak PSD                                       6.16 dBm/MHz   11.00 dBm/MHz        4.84 dB  PASS    47 CFR §15.407(a)(2)
Unwanted below 5470 MHz (EIRP)               -52.69 dBm/MHz  -27.00 dBm/MHz       25.69 dB  PASS    47 CFR §15.407(b)(3)
Unwanted above 5725 MHz (EIRP)               -78.81 dBm/MHz  -27.00 dBm/MHz       51.81 dB  PASS    47 CFR §15.407(b)(3)
Restricted 4500–5150 (EIRP, average)                      —               —              —  N/A     47 CFR §15.205(a), §15.209(a); §15.407(b)(10)
Restricted 4500–5150 (EIRP, peak)                         —               —              —  N/A     47 CFR §15.205(a), §15.209(a), §15.35(b); §15.407(b)(10)
Restricted 5350–5460 (EIRP, average)         -59.97 dBm/MHz  -41.23 dBm/MHz       18.75 dB  PASS    47 CFR §15.205(a), §15.209(a); §15.407(b)(10)
Restricted 5350–5460 (EIRP, peak)                         —               —              —  N/A     47 CFR §15.205(a), §15.209(a), §15.35(b); §15.407(b)(10)
EIRP (TPC)                                        21.01 dBm               —              —  INFO    47 CFR §15.407(h)(1)
DFS detection threshold                          -62.00 dBm               —              —  INFO    47 CFR §15.407(h)(2); KDB 905462

Notes:
  Restricted 4500–5150 (EIRP, average): Widen the span to cover 4500–5150 MHz.
  Restricted 4500–5150 (EIRP, peak): Not evaluated: needs a peak-detector trace (--peak-trace FILE or rerun with --detector peak).
  Restricted 5350–5460 (EIRP, peak): Not evaluated: needs a peak-detector trace (--peak-trace FILE or rerun with --detector peak).
  EIRP (TPC): TPC not required (EIRP < 27 dBm)
  DFS detection threshold: DFS required: detect radar at -62 dBm; 60 s channel check; stop traffic in 200 ms, all Tx in 10 s

Overall: PASS (not evaluated: Restricted 4500–5150 (EIRP, average), Restricted 4500–5150 (EIRP, peak), Restricted 5350–5460 (EIRP, peak))

Pre-compliance reference, not legal advice. Confirm against current eCFR and FCC KDB procedures.

Results: ~/rfcomp-results/20261130-140502_unii_unii2c_ch100_18dbm_pass_e56705
$ echo $?
0
```

![U-NII pass plot](../docs/img/unii_plot_pass.png)

### U-NII-2A channel 64, client (PSD and restricted band fail)

```console
$ uv run rfcomp analyze examples/unii/unii2a_ch64_23dbm_fail.csv --tech unii --class client --bw 20 --channel 64 --antenna-gain 3 --dut "Wi-Fi client (example)"
rfcomp 0.5.2 · unii · unii2a_ch64_23dbm_fail.csv
In RF review: Wi-Fi 5 GHz U-NII (§15.407) limits await RF engineer sign-off (pre-compliance use only).
2301 points, 5240.0000–5470.0000 MHz, RBW 300 kHz (from file), offset 0 dB, antenna 3 dBi, average detector
U-NII-2A channel 64 (20 MHz, 5310–5330 MHz), client (limits: any device)

Check                                                 Value           Limit         Margin  Result  Cite
------------------------------------  ---------------------  --------------  -------------  ------  --------------------------------------------------------
26 dB EBW (B)                                 21233.272 kHz               —              —  INFO    47 CFR §15.407(a)(2) (reported)
99% OBW                                       17820.443 kHz               —              —  INFO    ISED RSS-Gen (reported only)
Channel in U-NII-2A                   5310.000–5330.000 MHz   5250–5350 MHz  20000.000 kHz  PASS    47 CFR §15.407(a)(2)
Channel power (est.)                              23.00 dBm       24.00 dBm        1.00 dB  PASS    47 CFR §15.407(a)(2)
Peak PSD                                      11.19 dBm/MHz   11.00 dBm/MHz       -0.19 dB  FAIL    47 CFR §15.407(a)(2)
Unwanted below 5150 MHz (EIRP)                            —               —              —  N/A     47 CFR §15.407(b)(2)
Unwanted above 5350 MHz (EIRP)               -39.51 dBm/MHz  -27.00 dBm/MHz       12.51 dB  PASS    47 CFR §15.407(b)(2)
Restricted 4500–5150 (EIRP, average)                      —               —              —  N/A     47 CFR §15.205(a), §15.209(a); §15.407(b)(10)
Restricted 4500–5150 (EIRP, peak)                         —               —              —  N/A     47 CFR §15.205(a), §15.209(a), §15.35(b); §15.407(b)(10)
Restricted 5350–5460 (EIRP, average)         -39.51 dBm/MHz  -41.23 dBm/MHz       -1.71 dB  FAIL    47 CFR §15.205(a), §15.209(a); §15.407(b)(10)
Restricted 5350–5460 (EIRP, peak)                         —               —              —  N/A     47 CFR §15.205(a), §15.209(a), §15.35(b); §15.407(b)(10)
EIRP (TPC)                                        26.00 dBm               —              —  INFO    47 CFR §15.407(h)(1)
DFS detection threshold                          -64.00 dBm               —              —  INFO    47 CFR §15.407(h)(2); KDB 905462

Notes:
  Unwanted below 5150 MHz (EIRP): Widen the span to cover 5149–5150 MHz.
  Restricted 4500–5150 (EIRP, average): Widen the span to cover 4500–5150 MHz.
  Restricted 4500–5150 (EIRP, peak): Not evaluated: needs a peak-detector trace (--peak-trace FILE or rerun with --detector peak).
  Restricted 5350–5460 (EIRP, peak): Not evaluated: needs a peak-detector trace (--peak-trace FILE or rerun with --detector peak).
  EIRP (TPC): TPC not required (EIRP < 27 dBm)
  DFS detection threshold: DFS required: detect radar at -64 dBm; 60 s channel check; stop traffic in 200 ms, all Tx in 10 s

Overall: FAIL (not evaluated: Unwanted below 5150 MHz (EIRP), Restricted 4500–5150 (EIRP, average), Restricted 4500–5150 (EIRP, peak), Restricted 5350–5460 (EIRP, peak))

Pre-compliance reference, not legal advice. Confirm against current eCFR and FCC KDB procedures.

Results: ~/rfcomp-results/20261130-140503_unii_unii2a_ch64_23dbm_fail_9af3b8
$ echo $?
1
```

![U-NII fail plot](../docs/img/unii_plot_fail.png)

## LTE (`examples/lte/`)

| File | What it is | RBW |
|---|---|---|
| `lte/lte_b66_portable_pass.csv` | Band 66 module-like signal, 20 MHz channel 1720–1740 MHz, 21 dBm conducted, spectral-regrowth shoulder −40 dBc; span 1700–1760 MHz. Passes as a portable station with a 2 dBi antenna and 7.5 dB PAPR. | file header (30 kHz) |
| `lte/lte_b13_mobile_ps_fail.csv` | Band 13 telematics-like signal, 10 MHz channel 777–787 MHz, 23 dBm conducted, shoulder −20 dBc; span 755–810 MHz covers both public-safety ranges. The −13 dBm mask passes; the public-safety limit fails at 774.98 MHz. | file header (30 kHz) |

Both were generated with the legacy simulator (`rfmath.js` `simulateSignal`, the lte-mask page's shape parameters: order 28, 0.5 dB ripple, −75 dBm noise, seed 7, shoulder width 1.5, order 3; 10 kHz points).

### Band 66 portable (passes)

```console
$ uv run rfcomp analyze examples/lte/lte_b66_portable_pass.csv --tech lte --band B66 --device portable --bw 20 --channel-low 1720 --antenna-gain 2 --papr 7.5 --dut "LTE module (example)"
rfcomp 0.5.1 · lte · lte_b66_portable_pass.csv
In RF review: LTE device side (Parts 22, 24, 27) limits await RF engineer sign-off (pre-compliance use only).
6001 points, 1700.0000–1760.0000 MHz, RBW 30 kHz (from file), offset 0 dB, antenna 2 dBi
B66 AWS-1/3 (uplink 1710–1780 MHz), portable station, 20 MHz channel 1720.000–1740.000 MHz, PAPR 7.5 dB

Check                                                      Value                 Limit     Margin  Result  Cite
-----------------------  ---------------------------------------  --------------------  ---------  ------  -------------------
Channel in B66 uplink                      1720.000–1740.000 MHz         1710–1780 MHz  10.00 MHz  PASS    47 CFR Part 27
EIRP                                                   23.00 dBm             30.00 dBm    7.00 dB  PASS    47 CFR §27.50(d)(4)
Emission mask (-13 dBm)  -26.33 dBm in 200.1 kHz (1% EBW window)  -13.00 dBm/200.1 kHz   13.33 dB  PASS    47 CFR §27.53(h)
PAPR                                                     7.50 dB              13.00 dB    5.50 dB  PASS    47 CFR §27.50(d)(5)
Conducted power                                        21.00 dBm                     —          —  INFO    Reported only
99% OBW                                            18106.001 kHz                     —          —  INFO    Reported only
26 dB EBW                                          20012.838 kHz                     —          —  INFO    Reported only

Notes:
  Emission mask (-13 dBm): Worst at 1719.890 MHz: -13 dBm in 200.128 kHz within 1 MHz of the lower edge

Overall: PASS

Pre-compliance reference, not legal advice. Confirm against current eCFR and FCC KDB procedures.

Results: ~/rfcomp-results/20261130-134907_lte_b66_portable_pass_f13941
$ echo $?
0
```

![LTE pass plot](../docs/img/lte_plot_pass.png)

### Band 13 mobile (public-safety limit fails)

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

Results: ~/rfcomp-results/20261130-134907_lte_b13_mobile_ps_fail_250683
$ echo $?
1
```

![LTE fail plot](../docs/img/lte_plot_fail.png)

### The same trace as a fixed station

A fixed station in Band 13 falls under the fixed and base station power limits, which need site data, so ERP is N/A. Its public-safety limit is −46 dBm instead of −35:

```console
$ uv run rfcomp analyze examples/lte/lte_b13_mobile_ps_fail.csv --tech lte --band B13 --device fixed --bw 10 --center 782 --antenna-gain 0 --no-plot
rfcomp 0.5.1 · lte · lte_b13_mobile_ps_fail.csv
In RF review: LTE device side (Parts 22, 24, 27) limits await RF engineer sign-off (pre-compliance use only).
5501 points, 755.0000–810.0000 MHz, RBW 30 kHz (from file), offset 0 dB, antenna 0 dBi
B13 Upper 700 C (uplink 777–787 MHz), fixed station, 10 MHz channel 777.000–787.000 MHz

Check                                           Value                Limit     Margin  Result  Cite
--------------------------------  -------------------  -------------------  ---------  ------  ---------------------------
Channel in B13 uplink             777.000–787.000 MHz          777–787 MHz   0.00 MHz  PASS    47 CFR Part 27
ERP [RF review]                             20.83 dBm                    —          —  N/A     47 CFR §27.50(b)(4)–(5)
Emission mask (-13 dBm)            -16.82 dBm/100 kHz   -13.00 dBm/100 kHz    3.82 dB  PASS    47 CFR §27.53(c)
Public-safety mask [RF review]    -32.09 dBm/6.25 kHz  -46.00 dBm/6.25 kHz  -13.91 dB  FAIL    47 CFR §27.53(c)(3), (c)(6)
GNSS wideband (EIRP) [RF review]                    —                    —          —  N/A     47 CFR §27.53(f)
GNSS discrete (EIRP) [RF review]                    —                    —          —  N/A     47 CFR §27.53(f)
Conducted power                             22.98 dBm                    —          —  INFO    Reported only
99% OBW                                  9211.314 kHz                    —          —  INFO    Reported only
26 dB EBW                               15917.379 kHz                    —          —  INFO    Reported only

Notes:
  ERP: Not evaluated (fixed): Fixed stations in 776–787 MHz fall under the fixed and base station limits (1000 W/MHz ERP at ≤ 305 m HAAT; 2000 W/MHz in counties of ≤ 100 persons per square mile), which need site data.
  Emission mask (-13 dBm): Worst at 787.100 MHz: -13 dBm in 100 kHz beyond 100 kHz of the upper edge
  Public-safety mask: Worst at 774.980 MHz: -46 dBm in 6.25 kHz, 763–775 MHz
  GNSS wideband (EIRP): Not evaluated: the trace (755.000–810.000 MHz) does not cover 1559–1610 MHz and no antenna gain there is given; pass --gnss-trace and --gnss-antenna-gain.
  GNSS discrete (EIRP): Not evaluated: the trace (755.000–810.000 MHz) does not cover 1559–1610 MHz and no antenna gain there is given; pass --gnss-trace and --gnss-antenna-gain.

Overall: FAIL (not evaluated: ERP, GNSS wideband (EIRP), GNSS discrete (EIRP))

Pre-compliance reference, not legal advice. Confirm against current eCFR and FCC KDB procedures.

Results: ~/rfcomp-results/20261130-134908_lte_b13_mobile_ps_fail_462e02
$ echo $?
1
```

## Run outputs

After the runs above, `~/rfcomp-results` holds one folder per successful run (the option errors wrote nothing) and the runs log:

```console
$ cd ~/rfcomp-results && find . -mindepth 1 -maxdepth 1 | sort
./20261130-122242_halow_sim_1mhz_915_24dbm_pass_de84e5
./20261130-122243_halow_sim_1mhz_902p5_24dbm_fail_82447b
./20261130-122244_halow_bw6_499p5khz_fail_c16a01
./20261130-122244_halow_bw6_500p5khz_pass_aa2e8e
./20261130-122245_halow_bw6_499p5khz_fail_b5e8bd
./20261130-122245_halow_sim_1mhz_915_24dbm_pass_3c5475
./20261130-122245_halow_sim_1mhz_915_24dbm_pass_b8643a
./20261130-122246_cbrs_eud_sensor_pass_0acf2f
./20261130-122247_cbrs_catA_gateway_psd_fail_04cb7f
./20261130-122247_cbrs_legacy_sim_eud_20mhz_bd93e3
./runs_log.csv
```

Each folder is `<YYYYMMDD-HHMMSS>_<tech>_<file-stem>_<run_id>` (the tech isn't repeated when the stem already starts with it), and every file in it carries that prefix. `runs_log.csv` is rebuilt from the folders after every run, newest first:

```console
$ uv run rfcomp log rebuild
Rebuilt ~/rfcomp-results/runs_log.csv: 10 runs
$ # columns run_name, tech, device_class, verdict, failed_checks of ~/rfcomp-results/runs_log.csv
run_name,tech,device_class,verdict,failed_checks
20261130-122247_cbrs_legacy_sim_eud_20mhz_bd93e3,cbrs,eud,PASS,
20261130-122247_cbrs_catA_gateway_psd_fail_04cb7f,cbrs,catA,FAIL,Max EIRP in any 1 MHz
20261130-122246_cbrs_eud_sensor_pass_0acf2f,cbrs,eud,PASS,
20261130-122245_halow_sim_1mhz_915_24dbm_pass_b8643a,halow,,FAIL,Channel power (est.); Peak PSD
20261130-122245_halow_sim_1mhz_915_24dbm_pass_3c5475,halow,,FAIL,Channel power (est.); Peak PSD
20261130-122245_halow_bw6_499p5khz_fail_b5e8bd,halow,,FAIL,6 dB bandwidth
20261130-122244_halow_bw6_500p5khz_pass_aa2e8e,halow,,PASS,
20261130-122244_halow_bw6_499p5khz_fail_c16a01,halow,,FAIL,6 dB bandwidth
20261130-122243_halow_sim_1mhz_902p5_24dbm_fail_82447b,halow,,FAIL,Band edge (peak); 20 dB BW in band
20261130-122242_halow_sim_1mhz_915_24dbm_pass_de84e5,halow,,PASS,
```

The Category A gateway's checks file:

```console
$ cat ~/rfcomp-results/20261130-122247_cbrs_catA_gateway_psd_fail_04cb7f/20261130-122247_cbrs_catA_gateway_psd_fail_04cb7f_checks.csv
run_id,check,value,unit,limit,margin,result,cite,review,note
04cb7f,Channel in 3550–3700 MHz,50.0,MHz,0.0,50.0,PASS,47 CFR Part 96,false,
04cb7f,Max EIRP in any 10 MHz,29.688326587223905,dBm,30.0,0.31167341277609495,PASS,47 CFR §96.41(b),false,
04cb7f,Max EIRP in any 1 MHz,20.290696490949546,dBm/MHz,20.0,-0.2906964909495464,FAIL,47 CFR §96.41(b),false,
04cb7f,Total EIRP,29.699135183323712,dBm,,,INFO,47 CFR §96.41(b),false,"Not judged; reference 30 + 10·log10(10/10) = 30.00 dBm (the limit is a density, judged per 10 MHz)"
04cb7f,Emission mask,-24.337235018836083,dBm,-13.0,11.337235018836083,PASS,47 CFR §96.41(e),false,Worst at 3610.075 MHz: -13 dBm/MHz within 10 MHz above the channel
04cb7f,ACLR,44.249755834515916,dB,,,INFO,Reported only (CBSD),false,
04cb7f,PAPR,8.5,dB,13.0,4.5,PASS,47 CFR §96.41(g),false,
04cb7f,99% OBW,9065010.742409868,Hz,,,INFO,Reported only,false,
04cb7f,26 dB EBW,10014455.988242844,Hz,,,INFO,Reported only,false,
```
