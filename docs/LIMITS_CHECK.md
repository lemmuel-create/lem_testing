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

## Wi-Fi 2.4 GHz (`wifi24.yaml`), 47 CFR §15.247 and §15.205

- **Source:** eCFR versioner API, `https://www.ecfr.gov/api/versioner/v1/full/2026-10-16/title-47.xml?part=15&section=15.247` (and `section=15.205`, `section=15.209`), read 2026-11-30. Part 15 latest issue date 2026-10-16. Latest substantive amendments: §15.247 none since the 2015 hybrid-system note; §15.205 2026-03-27 (its 2310–2390 and 2483.5–2500 MHz entries are unchanged).
- **Result: no mismatch.** Gate A not triggered.

| YAML value | eCFR text | Match |
|---|---|---|
| `band` 2400–2483.5 MHz | §15.247(a), (b)(3): "2400-2483.5 MHz" | ✓ |
| `dts.min6dBBwKHz: 500` | §15.247(a)(2): "the minimum 6 dB bandwidth shall be at least 500 kHz" | ✓ |
| `dts.maxConductedDbm: 30` | §15.247(b)(3): digital modulation in 2400–2483.5 MHz, 1 W | ✓ |
| `dts.antennaGainRefDbi: 6` | §15.247(b)(4): limit based on antennas of directional gain ≤ 6 dBi; above that, reduce conducted power by the excess (dB for dB) | ✓ |
| `dts.ptpGainNote` (1 dB per 3 dB above 6 dBi) | §15.247(c)(1)(i): fixed point-to-point in 2400–2483.5 MHz, reduce by 1 dB for every 3 dB above 6 dBi | ✓ |
| `dts.psdDbmPer3kHz: 8` | §15.247(e): "not … greater than 8 dBm in any 3 kHz band" | ✓ |
| `dts.bandEdgeDbc.peakMethod: 20`, `averageMethod: 30` | §15.247(d): at least 20 dB below the highest in-band 100 kHz; 30 dB when power is measured with RMS averaging under (b)(3) | ✓ |
| `restrictedBelow` 2310–2390 MHz, `restrictedAbove` 2483.5–2500 MHz | §15.205(a) table: "2310-2390", "2483.5-2500" | ✓ |
| `channelsUS` 1–11, 2412 + 5 MHz steps | 802.11 channel plan, not a CFR number (not checked) | — |

The restricted-band level the page uses comes from `common.yaml` `generalLimits15209.above960MHz.avgDbuvPerM: 54` at `distanceM: 3`. §15.209(a) lists 500 µV/m at 3 m above 960 MHz, which is 53.98 dBµV/m. The 54 dBµV/m is the conventional rounded value, so it is not a mismatch (it is not in this phase's LIMITS file).

## Wi-Fi 5 GHz U-NII (`unii.yaml`), 47 CFR §15.407 and §15.205

- **Source:** eCFR versioner API, `…/full/2026-10-16/title-47.xml?part=15&section=15.407`, read 2026-11-30. §15.407 had substantive amendments on 2026-01-26, 2026-02-25, 2026-03-27 and 2026-04-27. Each value below was read from the text current on 2026-10-16. The amended text concerns U-NII-4 (5.850–5.895 GHz) and 6 GHz, which are out of scope for this phase.
- **Result: no mismatch.** Gate A not triggered.

| YAML value | eCFR text | Match |
|---|---|---|
| `U-NII-1` 5150–5250, `apOutdoor` 30 dBm / 17 dBm/MHz, note 125 mW (21 dBm) above 30° | §15.407(a)(1)(i): outdoor AP, 1 W, 17 dBm in any 1 MHz, e.i.r.p. above 30° elevation ≤ 125 mW (21 dBm) | ✓ |
| `U-NII-1.apIndoor` 30 dBm / 17 dBm/MHz | §15.407(a)(1)(ii): indoor AP, 1 W, 17 dBm in any 1 MHz | ✓ |
| `U-NII-1.client` 24 dBm / 11 dBm/MHz | §15.407(a)(1)(iv): client, 250 mW, 11 dBm in any 1 MHz | ✓ |
| `gainNote`: U-NII-1 fixed point-to-point up to 23 dBi without reduction | §15.407(a)(1)(iii) | ✓ |
| `antennaGainRefDbi: 6`, dB-for-dB reduction | §15.407(a)(1)(i), (ii), (iv), (a)(2), (a)(3)(i) | ✓ |
| `U-NII-2A` 5250–5350, `U-NII-2C` 5470–5725: 24 dBm, `11 + 10·log10(B)`, 11 dBm/MHz | §15.407(a)(2): lesser of 250 mW or 11 dBm + 10 log B (B = 26 dB emission bandwidth, MHz); 11 dBm in any 1 MHz | ✓ |
| `U-NII-3` 5725–5850: 30 dBm, 30 dBm/500 kHz; fixed point-to-point without reduction | §15.407(a)(3)(i) | ✓ |
| `U-NII-3.min6dBBwKHz: 500`, `cite6dB: §15.407(e)` | §15.407(e): minimum 6 dB bandwidth ≥ 500 kHz in 5.725–5.850 (and 5.850–5.895) GHz | ✓ |
| `oob` U-NII-1, U-NII-2A: −27 dBm/MHz EIRP outside 5150–5350 | §15.407(b)(1), (b)(2) | ✓ |
| `oob` U-NII-2C: −27 dBm/MHz EIRP outside 5470–5725 | §15.407(b)(3) | ✓ |
| `oob` U-NII-3 mask `[[0, 27], [5, 15.6], [25, 10], [75, −27]]` (MHz from band edge, dBm/MHz) | §15.407(b)(4)(i): −27 at ≥ 75 MHz, linearly to 10 at 25 MHz, to 15.6 at 5 MHz, to 27 at the band edge | ✓ |
| `restricted` 4500–5150, 5350–5460 MHz | §15.205(a) table: "4.5-5.15", "5.35-5.46" GHz; §15.407(b)(10) applies §15.205 | ✓ |
| `dfs.thresholdDbm` −62 (EIRP < 200 mW and PSD < 10 dBm/MHz) / −64 | §15.407(h)(2) | ✓ |
| `dfs.cacS: 60`, `channelMoveS: 10`, `closingTxMs: 200`, `nonOccupancyMin: 30` | §15.407(h)(2)(ii), (iii), (iv) | ✓ |
| `tpc.requiredAtEirpDbm: 27` (500 mW), `reduceDb: 6` below 30 dBm | §15.407(h)(1) | ✓ |

**Not stated in §15.407** (no mismatch):
- **Channel numbers and `functions.channelCenter` (5000 + 5·ch MHz):** these come from the 802.11 channel plan, not the CFR.
- **`U-NII-2C.channels` includes 144 (5710–5730 MHz at 20 MHz).** That channel straddles U-NII-2C and U-NII-3. Straddling channels are out of scope here (see `docs/MIGRATION_PLAN.md`).

## LTE (`lte.yaml`), 47 CFR Parts 22, 24, 27

- **Source:** eCFR renderer, `https://www.ecfr.gov/api/renderer/v1/content/enhanced/current/title-47?part=<p>&section=<s>` for §22.913, §22.917, §24.232, §24.238, §27.50 and §27.53, read 2026-11-30.
- **Result: no mismatch.** Gate A not triggered.

| YAML value | eCFR text | Match |
|---|---|---|
| `erpOffsetDb: 2.15` | ERP is referenced to a half-wave dipole (2.15 dBi) | ✓ |
| `mask.absDbm: -13`, `functions.maskAttenuation` 43 + 10·log10(P) | §22.917(a), §24.238(a), §27.53(c)(1)–(2), (g), (h)(1): attenuation ≥ 43 + 10 log(P) dB (= −13 dBm) | ✓ |
| B2 `ulLoMHz/ulHiMHz` 1850/1910, `limitType: EIRP`, `limitDbm: 33` | §24.232(c): mobile and portable stations limited to 2 W EIRP | ✓ |
| B2 `paprDb: 13`, `citePapr: §24.232(d)` | §24.232(d): PAR may not exceed 13 dB | ✓ |
| B2 `maskBwHz: 1000000`, `nearEdge` 1 MHz / 1 % EBW | §24.238(b): RBW ≥ 1 MHz; ≥ 1 % of the EBW in the 1 MHz bands adjacent to the block; EBW at 26 dB | ✓ |
| B4 1710–1755, B66 1710–1780, `EIRP`, `limitDbm: 30` | §27.50(d)(4): fixed, mobile and portable stations in 1710–1755 MHz and mobile and portable stations in 1695–1710 / 1755–1780 MHz limited to 1 W EIRP | ✓ |
| B4/B66 `paprDb: 13`, `citePapr: §27.50(d)(5)` | §27.50(d)(5): PAR may not exceed 13 dB | ✓ |
| B4/B66 `maskBwHz: 1000000`, `nearEdge` 1 MHz / 1 % EBW | §27.53(h)(3)(i) | ✓ |
| B5 824–849, `ERP`, `limitDbm: 38.45` | §22.913(a)(5): ERP of mobile transmitters ≤ 7 W (38.45 dBm) | ✓ |
| B5 `maskBwHz: 100000`, `nearEdge` 1 MHz / 1 % EBW | §22.917(b)(1): below 1 GHz ≥ 100 kHz; ≥ 1 % of the EBW in the 1 MHz bands adjacent to the block | ✓ |
| B12 699–716, `ERP`, `limitDbm: 34.77`, `citePower: §27.50(c)(10)` | §27.50(c)(10): portable stations in the 698–746 MHz band limited to 3 W ERP (34.77 dBm) | ✓ |
| B12 note: mobile 30 W ERP (§27.50(c)(9)) | §27.50(c)(9): control and mobile stations in 698–746 MHz limited to 30 W ERP | ✓ |
| B12/B71 `maskBwHz: 100000`, `nearEdge` 100 kHz / ≥ 30 kHz | §27.53(g) | ✓ |
| B13 777–787, `ERP`, `limitDbm: 34.77`, `citePower: §27.50(b)(10)` | §27.50(b)(10): portable stations in 776–788 MHz limited to 3 W ERP | ✓ |
| B13 note: mobile 30 W ERP (§27.50(b)(9)) | §27.50(b)(9): control and mobile stations in 776–788 MHz limited to 30 W ERP | ✓ |
| B13 `maskBwHz: 100000`, `nearEdge` 100 kHz / ≥ 30 kHz | §27.53(c)(5) | ✓ |
| B13 `extraMasks` 763–775 / 793–805 MHz, −35 dBm in 6.25 kHz | §27.53(c)(4), (c)(6): mobile and portable stations ≥ 65 + 10 log(P) dB in a 6.25 kHz segment (= −35 dBm) | ✓ |
| B13 note: GNSS −70 dBW/MHz EIRP wideband, −80 dBW discrete, 1559–1610 MHz | §27.53(f) | ✓ |
| `functions.lteGnss` (B13): 1559–1610 MHz, `widebandDbwPerMHz: -70`, `discreteDbw: -80`, `discreteMaxBwHz: 700` | §27.53(f): for 746–758, 775–788 and 805–806 MHz, emissions in 1559–1610 MHz limited to −70 dBW/MHz EIRP (wideband) and −80 dBW EIRP for discrete emissions of less than 700 Hz bandwidth | ✓ |
| B71 663–698, `ERP`, `limitDbm: 34.77`, `citePower: §27.50(c)(10)` | §27.50(c)(10): portable, fixed and mobile stations in the 600 MHz uplink band limited to 3 W ERP | ✓ |

**Values the rule sets that `lte.yaml` does not hold** (no mismatch; they depend on the device class, which the legacy page does not model):
- **B12/B13 mobile stations:** 30 W ERP (44.77 dBm), §27.50(c)(9) / (b)(9). Present only as note text.
- **B13 fixed and base stations in 763–775 / 793–805 MHz:** 76 + 10 log(P) dB in 6.25 kHz (−46 dBm), §27.53(c)(3).
- **Fixed stations in 698–746 / 776–787 MHz:** the fixed-and-base-station limits of §27.50(c)(1)–(4) / (b)(4)–(5) (1000 W or 1000 W/MHz ERP at ≤ 305 m HAAT; 2000 W in low-density counties).
- **No uplink power limit for fixed stations** in §24.232 (1850–1910 MHz), §22.913 (824–849 MHz) or §27.50(d)(4) for 1755–1780 MHz.
