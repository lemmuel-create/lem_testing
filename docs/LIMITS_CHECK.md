# Limits check against the eCFR

Playbook step 1: every number in `src/rfcomp/limits/<tech>.yaml` compared with the current eCFR section it cites. A mismatch stops the phase (gate A).

## CBRS (`cbrs.yaml`), 47 CFR §96.41

- **Source:** eCFR renderer, `https://www.ecfr.gov/api/renderer/v1/content/enhanced/current/title-47?part=96&section=96.41`, read 2026-11-30. Section history: 81 FR 49068 (July 26, 2016), as amended at 83 FR 63096 (Dec. 7, 2018). No "up to date as of" date was shown.
- **Result: no mismatch.** Gate A not triggered.

| YAML value | eCFR text | Match |
|---|---|---|
| `classes.eud.eirpDbmPer10MHz: 23`, `psdDbmPerMHz: null` | §96.41(b) table: End User Device, max EIRP 23 dBm/10 MHz, max PSD n/a | ✓ |
| `classes.catA.eirpDbmPer10MHz: 30`, `psdDbmPerMHz: 20` | §96.41(b): Category A CBSD, 30 dBm/10 MHz, 20 dBm/MHz | ✓ |
| `classes.catB.eirpDbmPer10MHz: 47`, `psdDbmPerMHz: 37` | §96.41(b): Category B CBSD, 47 dBm/10 MHz, 37 dBm/MHz | ✓ |
| `mask.nearDbmPerMHz: -13`, `mask.nearWithinMHz.cbsd: 10` | §96.41(e)(1)(i): conducted, −13 dBm/MHz within 0–10 MHz of the SAS-assigned channel edges | ✓ |
| `mask.nearWithinMHz.eud: B` | §96.41(e)(1)(ii): −13 dBm/MHz within 0 to B MHz, B = the assigned bandwidth | ✓ |
| `mask.farDbmPerMHz: -25` | §96.41(e)(1)(i), (ii): −25 dBm/MHz beyond 10 MHz (CBSD) / B MHz (EUD) | ✓ |
| `mask.additional: −25 below 3540 / above 3710; −40 below 3530 / above 3720` | §96.41(e)(2): −25 dBm/MHz below 3540 or above 3710 MHz; −40 dBm/MHz below 3530 or above 3720 MHz | ✓ |
| `mask.nearEdgeWidthMHz: 1`, `nearEdgeRbwFracOfEbw: 0.01` | §96.41(e)(3)(i): RBW ≥ 1 MHz; in the 1 MHz bands adjacent to the channel, ≥ 1 % of the fundamental emission bandwidth | ✓ |
| `functions.cbrsMeasurement.ebwNDb: 26` | §96.41(e)(3)(i): fundamental emission bandwidth = points attenuated at least 26 dB below the transmitter power | ✓ |
| `functions.cbrsMeasurement.maskWindowMHz: 1`, `eirpWindowMHz: 10`, `psdWindowMHz: 1` | §96.41(b) units (dBm/10 MHz, dBm/MHz); §96.41(e)(3)(i) 1 MHz reference bandwidth | ✓ |
| `mask.eudAclrDb: 30` | §96.41(e)(1)(ii): "the Adjacent Channel Leakage Ratio for End User Devices shall be at least 30 dB" | ✓ |
| `paprDb: 13`, `paprAppliesTo: CBSD` | §96.41(g): PAPR of any CBSD transmitter output power must not exceed 13 dB | ✓ |

**Not stated in §96.41** (no mismatch; listed as open questions):
- **`functions.cbrsMeasurement.nearEdgeMinRbwHz: 1000`:** the 1 kHz floor comes from the legacy tool, not the CFR (`review: true`).
- **PAPR probability:** §96.41(g) names a CCDF instrument but no probability; the CLI help's "0.1 % CCDF" is a test-procedure convention.
- **How ACLR is measured:** §96.41(e)(1)(ii) gives no method. The port, like the page, uses channel power minus the higher adjacent channel of the same width.
- **`band` 3550–3700 MHz and `bwsMHz` [5, 10, 15, 20]:** these come from other Part 96 sections, not §96.41. Not checked here.
