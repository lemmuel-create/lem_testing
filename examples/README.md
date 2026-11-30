# Examples

Run these from the repository root after `uv sync`. Exit code: 0 = PASS, 1 = FAIL, 2 = bad input. Each run also writes a results folder under `~/rfcomp-results` (see [Run outputs](#run-outputs)). These runs used `RFCOMP_OPERATOR=example`.

## HaLow (`examples/halow/`)

| File | What it is | RBW |
|---|---|---|
| `halow/halow_sim_1mhz_915_24dbm_pass.csv` | HaLow 1 MHz channel at 915 MHz, 24 dBm, simulated by the legacy RF Lab bandwidth page (golden case `sim-halow1-24dbm`, exact trace). Passes. | file header |
| `halow/halow_sim_1mhz_902p5_24dbm_fail.csv` | The same signal on the lowest channel, 902.5 MHz, generated with the legacy simulator (`rfmath.js` `simulateSignal`). Fails band edge and §15.215(c). | file header |
| `halow/halow_bw6_500p5khz_pass.csv` | Golden case `csv-bw6-500p5-pass`: flat top, 6 dB bandwidth 500.5 kHz (just above 500 kHz). | `--rbw` |
| `halow/halow_bw6_499p5khz_fail.csv` | Golden case `csv-bw6-499p5-fail`: the same shape at 499.5 kHz (just below). | `--rbw` |
| `halow/halow_bw6_500p5khz_pass_rbw_header.csv` | The 500.5 kHz trace with a Keysight-style header (`Resolution Bandwidth,100000,Hz`). | file header |

All traces are synthetic (legacy simulations or golden shapes) in MHz and dBm per RBW, not bench measurements.

### Passing channel (915 MHz)

```console
$ uv run rfcomp analyze examples/halow/halow_sim_1mhz_915_24dbm_pass.csv --tech halow --antenna-gain 6 --center 915 --dut "HaLow module (example)"
rfcomp 0.2.1 · halow · halow_sim_1mhz_915_24dbm_pass.csv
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

Overall: PASS

Pre-compliance reference, not legal advice. Confirm against current eCFR and FCC KDB procedures.

Results: ~/rfcomp-results/20261130-110306_halow_sim_1mhz_915_24dbm_pass_d26394
$ echo $?
0
```

![HaLow pass plot](../docs/img/halow_plot_pass.png)

### Failing edge channel (902.5 MHz)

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

Results: ~/rfcomp-results/20261130-110306_halow_sim_1mhz_902p5_24dbm_fail_e32a89
$ echo $?
1
```

![HaLow fail plot](../docs/img/halow_plot_fail.png)

The 20 dB markers sit at 901.938 MHz, below the 902 MHz edge (§15.215(c)). The skirt below 902 MHz rises above the band-edge limit line (peak − 20 dBc). The hatched span is the 99% OBW.

### 6 dB bandwidth boundary pair (`--rbw` required)

```console
$ uv run rfcomp analyze examples/halow/halow_bw6_500p5khz_pass.csv --tech halow --antenna-gain 6 --rbw 100 --no-plot
rfcomp 0.2.1 · halow · halow_bw6_500p5khz_pass.csv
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

Overall: PASS

Pre-compliance reference, not legal advice. Confirm against current eCFR and FCC KDB procedures.

Results: ~/rfcomp-results/20261130-110307_halow_bw6_500p5khz_pass_d1a51b
$ echo $?
0
```

```console
$ uv run rfcomp analyze examples/halow/halow_bw6_499p5khz_fail.csv --tech halow --antenna-gain 6 --rbw 100 --no-plot
rfcomp 0.2.1 · halow · halow_bw6_499p5khz_fail.csv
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

Overall: FAIL

Pre-compliance reference, not legal advice. Confirm against current eCFR and FCC KDB procedures.

Results: ~/rfcomp-results/20261130-110307_halow_bw6_499p5khz_fail_af32f5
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
    "run_name": "20261130-110308_halow_bw6_499p5khz_fail_0baf45",
    "run_id": "0baf45",
    "timestamp_local": "2026-11-30T11:03:08-08:00",
    "timestamp_utc": "2026-11-30T19:03:08+00:00",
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
    "antenna_gain_dBi": 12.5,
    "method": "peak",
    "verdict": "FAIL",
    "n_fail": 1,
    "rfcomp_version": "0.2.1",
    "git_commit": "558e29d",
    "limits_version": "2026.11.5",
    "failed_checks": "6 dB bandwidth",
    "results_folder": "~/rfcomp-results/20261130-110308_halow_bw6_499p5khz_fail_0baf45",
    "outputDir": "~/rfcomp-results/20261130-110308_halow_bw6_499p5khz_fail_0baf45"
  },
  "settings": {
    "trace": "examples/halow/halow_bw6_499p5khz_fail.csv",
    "points": 2001,
    "spanMHz": [
      914.0,
      916.0
    ],
    "rbwKHz": 100.0,
    "rbwSource": "flag",
    "offsetDb": 0.0,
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

The offset is −S21, linearly interpolated in dB at `--center` if given, else at the measured 6 dB centre. Here the measured centre is 914.999 MHz:

```console
$ uv run rfcomp analyze examples/halow/halow_sim_1mhz_915_24dbm_pass.csv --tech halow --antenna-gain 6 --offset-from examples/halow/vna_cable_example.csv --no-plot
rfcomp 0.2.2 · halow · halow_sim_1mhz_915_24dbm_pass.csv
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

Overall: FAIL

Pre-compliance reference, not legal advice. Confirm against current eCFR and FCC KDB procedures.

Results: ~/rfcomp-results/20261130-113943_halow_sim_1mhz_915_24dbm_pass_ade5e3
$ echo $?
1
```

The run is a FAIL only because the 34 dB offset takes this example's 24 dBm signal to 58 dBm. With `--center 908` the offset is read at 908 MHz instead:

```console
$ uv run rfcomp analyze examples/halow/halow_sim_1mhz_915_24dbm_pass.csv --tech halow --antenna-gain 6 --offset-from examples/halow/vna_cable_example.csv --center 908 --no-plot
rfcomp 0.2.2 · halow · halow_sim_1mhz_915_24dbm_pass.csv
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

## Run outputs

After the runs above, `~/rfcomp-results` holds one folder per successful run (the RBW errors wrote nothing) and the runs log:

```console
$ cd ~/rfcomp-results && find . -mindepth 1 | sort
./20261130-110306_halow_sim_1mhz_902p5_24dbm_fail_e32a89
./20261130-110306_halow_sim_1mhz_902p5_24dbm_fail_e32a89/20261130-110306_halow_sim_1mhz_902p5_24dbm_fail_e32a89_checks.csv
./20261130-110306_halow_sim_1mhz_902p5_24dbm_fail_e32a89/20261130-110306_halow_sim_1mhz_902p5_24dbm_fail_e32a89_plot.png
./20261130-110306_halow_sim_1mhz_902p5_24dbm_fail_e32a89/20261130-110306_halow_sim_1mhz_902p5_24dbm_fail_e32a89_run.json
./20261130-110306_halow_sim_1mhz_902p5_24dbm_fail_e32a89/20261130-110306_halow_sim_1mhz_902p5_24dbm_fail_e32a89_trace_used.csv
./20261130-110306_halow_sim_1mhz_915_24dbm_pass_d26394
./20261130-110306_halow_sim_1mhz_915_24dbm_pass_d26394/20261130-110306_halow_sim_1mhz_915_24dbm_pass_d26394_checks.csv
./20261130-110306_halow_sim_1mhz_915_24dbm_pass_d26394/20261130-110306_halow_sim_1mhz_915_24dbm_pass_d26394_plot.png
./20261130-110306_halow_sim_1mhz_915_24dbm_pass_d26394/20261130-110306_halow_sim_1mhz_915_24dbm_pass_d26394_run.json
./20261130-110306_halow_sim_1mhz_915_24dbm_pass_d26394/20261130-110306_halow_sim_1mhz_915_24dbm_pass_d26394_trace_used.csv
./20261130-110307_halow_bw6_499p5khz_fail_af32f5
./20261130-110307_halow_bw6_499p5khz_fail_af32f5/20261130-110307_halow_bw6_499p5khz_fail_af32f5_checks.csv
./20261130-110307_halow_bw6_499p5khz_fail_af32f5/20261130-110307_halow_bw6_499p5khz_fail_af32f5_run.json
./20261130-110307_halow_bw6_499p5khz_fail_af32f5/20261130-110307_halow_bw6_499p5khz_fail_af32f5_trace_used.csv
./20261130-110307_halow_bw6_500p5khz_pass_d1a51b
./20261130-110307_halow_bw6_500p5khz_pass_d1a51b/20261130-110307_halow_bw6_500p5khz_pass_d1a51b_checks.csv
./20261130-110307_halow_bw6_500p5khz_pass_d1a51b/20261130-110307_halow_bw6_500p5khz_pass_d1a51b_run.json
./20261130-110307_halow_bw6_500p5khz_pass_d1a51b/20261130-110307_halow_bw6_500p5khz_pass_d1a51b_trace_used.csv
./20261130-110308_halow_bw6_499p5khz_fail_0baf45
./20261130-110308_halow_bw6_499p5khz_fail_0baf45/20261130-110308_halow_bw6_499p5khz_fail_0baf45_checks.csv
./20261130-110308_halow_bw6_499p5khz_fail_0baf45/20261130-110308_halow_bw6_499p5khz_fail_0baf45_run.json
./20261130-110308_halow_bw6_499p5khz_fail_0baf45/20261130-110308_halow_bw6_499p5khz_fail_0baf45_trace_used.csv
./runs_log.csv
```

Each folder is `<YYYYMMDD-HHMMSS>_<tech>_<file-stem>_<run_id>` (here the stems already start with `halow`, so it isn't repeated), and every file in it carries that prefix. `runs_log.csv` is rebuilt from the folders after every run, newest first:

```console
$ uv run rfcomp log rebuild
Rebuilt ~/rfcomp-results/runs_log.csv: 5 runs
$ cut -d, -f1,5,20,21,25 ~/rfcomp-results/runs_log.csv
run_name,operator,verdict,n_fail,failed_checks
20261130-110308_halow_bw6_499p5khz_fail_0baf45,example,FAIL,1,6 dB bandwidth
20261130-110307_halow_bw6_500p5khz_pass_d1a51b,example,PASS,0,
20261130-110307_halow_bw6_499p5khz_fail_af32f5,example,FAIL,1,6 dB bandwidth
20261130-110306_halow_sim_1mhz_915_24dbm_pass_d26394,example,PASS,0,
20261130-110306_halow_sim_1mhz_902p5_24dbm_fail_e32a89,example,FAIL,2,Band edge (peak); 20 dB BW in band
```

The failing edge channel's checks file:

```console
$ cat ~/rfcomp-results/20261130-110306_halow_sim_1mhz_902p5_24dbm_fail_e32a89/20261130-110306_halow_sim_1mhz_902p5_24dbm_fail_e32a89_checks.csv
run_id,check,value,unit,limit,margin,result,cite,review,note
e32a89,6 dB bandwidth,885398.1967051823,Hz,500000.0,385398.1967051823,PASS,47 CFR §15.247(a)(2),false,
e32a89,99% OBW,968761.5881439343,Hz,,,INFO,ISED RSS-Gen (reported only),false,
e32a89,Channel power (est.),24.000275270900925,dBm,30.0,5.999724729099075,PASS,47 CFR §15.247(b)(3),false,
e32a89,Peak PSD,0.40351512416332724,dBm/3kHz,8.0,7.596484875836673,PASS,47 CFR §15.247(e),false,
e32a89,Band edge (peak),12.109691619379289,dBc,20.0,-7.890308380620711,FAIL,47 CFR §15.247(d),false,
e32a89,20 dB BW in band,-62.4138495003308,kHz,0.0,-62.4138495003308,FAIL,47 CFR §15.215(c),true,
```
