"""Typed inputs of the service layer, shared by the CLI and the dashboard.

Each option field carries its command-line flag and help text (`json_schema_extra["flag"]`,
`description`). The CLI takes its help from here and the dashboard builds its forms from the same
fields and `TECH_SPEC`, so the two cannot drift apart.
"""

from __future__ import annotations

from enum import StrEnum
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from rfcomp.core import vna
from rfcomp.limits import load as load_limits

_LIMITS = load_limits()


class Tech(StrEnum):
    halow = "halow"
    cbrs = "cbrs"
    wifi24 = "wifi24"
    unii = "unii"
    lte = "lte"


class DeviceClass(StrEnum):
    eud = "eud"
    catA = "catA"
    catB = "catB"
    client = "client"
    apIndoor = "apIndoor"
    apOutdoor = "apOutdoor"


class Method(StrEnum):
    peak = "peak"
    average = "average"


class Use(StrEnum):
    mobile = "mobile"
    portable = "portable"


LteBand = StrEnum("LteBand", {k: k for k in _LIMITS.fcc["lte"]["bands"]})
LteDevice = StrEnum("LteDevice", {c: c for c in _LIMITS.lte_device_class.classes})

CBRS_CLASSES = (DeviceClass.eud, DeviceClass.catA, DeviceClass.catB)
UNII_CLASSES = (DeviceClass.client, DeviceClass.apIndoor, DeviceClass.apOutdoor)

TECH_TITLE = {
    Tech.halow: "HaLow (902–928 MHz, §15.247)",
    Tech.cbrs: "CBRS (3550–3700 MHz, Part 96)",
    Tech.wifi24: "Wi-Fi 2.4 GHz (§15.247)",
    Tech.unii: "Wi-Fi 5 GHz U-NII (§15.407)",
    Tech.lte: "LTE (Parts 22, 24, 27)",
}


def _opt(flag: str, help_: str, kind: str = "number", **extra: Any) -> dict[str, Any]:
    return {"description": help_, "json_schema_extra": {"flag": flag, "kind": kind, **extra}}


# ------------------------------------------------------------------------------------- help
OUT_HELP_TEMPLATE = "Results root: one folder per run plus runs_log.csv (default {root})."

H_TRACE = "Analyzer trace export (frequency, dBm per RBW)."
H_TECH = "Technology to evaluate."
H_ANTENNA_GAIN = "Antenna gain of the product, dBi (required)."
H_CENTER = (
    "Channel centre, MHz. HaLow and Wi-Fi 2.4 GHz: nominal, reported only. CBRS, "
    "LTE: sets the channel with --bw (or use --channel-low). Not for U-NII "
    "(use --channel)."
)
H_NDB = "HaLow: extra n-dB bandwidth to report: 6, 20 or 26 (default 6). The DTS check is 6 dB."
H_METHOD = "HaLow / Wi-Fi 2.4 GHz band-edge method: peak (default) or average."
H_CLASS = "Device class (required). CBRS: eud, catA or catB. U-NII: client, apIndoor or apOutdoor."
H_BW = (
    "Channel bandwidth, MHz. CBRS: 5, 10, 15 or 20. U-NII: 20, 40, 80 or 160. "
    "LTE: one the band lists."
)
H_BAND = "LTE band (uplink), required for lte: " + ", ".join(LteBand) + "."
H_DEVICE = (
    "LTE device type, required for lte: " + ", ".join(LteDevice) + ". Sets the "
    "power limit where the rule differs by station type."
)
H_CHANNEL = (
    "Wi-Fi channel number. U-NII: required, with --bw (sets the sub-band). "
    "2.4 GHz: optional (nominal centre, reported)."
)
H_EIRP30 = (
    "U-NII-1 outdoor AP: measured maximum EIRP at elevations above 30°, dBm "
    "(judged; N/A if not given)."
)
H_CHANNEL_LOW = "CBRS, LTE lower channel edge, MHz (or give --center)."
H_PAPR = (
    "CBRS, LTE measured PAPR at 0.1 % CCDF, dB (judged for CBSDs and LTE Bands 2, "
    "4, 66; N/A there when not given)."
)
H_DETECTOR = (
    "Wi-Fi (wifi24, unii): detector of the main trace, average (default) or peak. "
    "Restricted bands are judged against both §15.35(b) limits: the §15.209 average "
    "(−41.23 dBm/MHz EIRP) and the peak (−21.23 dBm/MHz EIRP). The limit for the other "
    "detector needs --average-trace or --peak-trace, else it is N/A (a peak trace within "
    "the average limit passes it)."
)
H_AVERAGE_TRACE = (
    "Wi-Fi, with --detector peak: average-detector trace of the same sweep, for the "
    "restricted-band average limit. RBW from its header, else --rbw; same offset."
)
H_PEAK_TRACE = (
    "Wi-Fi, with --detector average (default): peak-detector trace of the same "
    "sweep, for the restricted-band peak limit. RBW from its header, else --rbw; same "
    "offset."
)
H_GNSS_TRACE = (
    "LTE Band 13: second trace covering 1559–1610 MHz for the §27.53(f) GNSS checks "
    "(else they use the main trace, and are N/A unless it covers the range). Its RBW "
    "comes from its header, else --rbw."
)
H_GNSS_GAIN = "LTE Band 13: antenna gain in 1559–1610 MHz, dBi (GNSS checks are N/A without it)."
H_GNSS_OFFSET = (
    "LTE Band 13: reference offset for the GNSS trace, dB (default: the VNA sweep "
    "at 1584.5 MHz with --offset-from, else --offset)."
)
H_RBW = (
    "RBW the trace was taken with, kHz. Required unless the file header states it; "
    "must agree with the file when both are given."
)
H_OFFSET = "Reference offset added to the trace (cable/attenuator), dB."
H_OFFSET_FROM = (
    "VNA sweep CSV (freq_MHz,S11_dB,S21_dB,S12_dB,S22_dB): offset = −S21 at "
    "--center, else at the measured 6 dB centre. Not with --offset."
)
H_OFFSET_COL = f"VNA column to use with --offset-from (default {vna.DEFAULT_COL})."
H_UNITS = "Frequency units: auto, or a multiplier to Hz (1, 1e3, 1e6, 1e9)."
H_OUT_DIR_NAME = (
    "Run folder name instead of <YYYYMMDD-HHMMSS>_<tech>_<file-stem>_<run_id>; must not exist yet."
)
H_OPERATOR = "Who ran the measurement (default $RFCOMP_OPERATOR, else OS user)."
H_DUT = "Device under test (runs log, plot title)."
H_NOTES = "Free-text notes (runs log)."

H_RADIOS = (
    "Radio list, YAML or CSV (columns: tech, band, freq_mhz, bw_mhz, pwr_dbm, gain_dbi, "
    "duty_pct, separation_cm, ...; see examples/coloc/)."
)
H_COLOC_OUT_DIR_NAME = (
    "Run folder name instead of <YYYYMMDD-HHMMSS>_coloc-<cmd>_<file-stem>_<run_id>; "
    "must not exist yet."
)
H_COLOC_OPERATOR = "Who ran the analysis (default $RFCOMP_OPERATOR, else OS user)."
H_COLOC_DUT = "Product name (runs log, plot title)."
H_HARMONICS = "Highest harmonic, 2–10 (default 10, the §15.33(a) / §2.1057(a) search range)."
H_IM5 = "Include 5th-order IM products."
H_USE = (
    "How people use the product (required here or as `use:` in a YAML file): mobile "
    "(≥ 20 cm, MPE) or portable (< 20 cm, SAR exemption / measured SAR)."
)
H_SEPARATION = (
    "Distance from the antennas to people, cm, ≥ 0.5 (required here or as "
    "separation_cm in the file)."
)
H_SPACING = (
    "Distance between the radios' antennas, cm (required here or as "
    "antenna_spacing_cm in the file). Closer than 20 cm = co-located (KDB 447498)."
)
H_MAINS = "Powered from the AC mains (required here or as `mains:` in a YAML file)."

H_REPORT_DUT = "Device under test: the --dut name its runs were made with."
H_SINCE = "First run date to include, YYYY-MM-DD (local date)."
H_UNTIL = "Last run date to include, YYYY-MM-DD (local date)."
H_RUN = "Include only this run (folder name); repeat for several."
H_LATEST_ONLY = "Keep only the newest run per tech, band/channel and class."
H_FORMAT = "html, pdf (needs the 'pdf' extra) or both."
H_TITLE = "Report title."
H_PREPARED_BY = "Name on the cover (default $RFCOMP_OPERATOR, else the OS user)."


# ------------------------------------------------------------------------------------ inputs
class RunOptions(BaseModel):
    """Where and how a run is recorded (shared by analyze and coloc)."""

    model_config = ConfigDict(frozen=True)

    out: Path | None = None
    out_dir_name: str | None = None
    operator: str | None = None
    dut: str = ""
    notes: str = ""
    plot: bool = True
    #: copy the input files into `<run>/inputs/` and record them as `inputs/<name>` (dashboard
    #: uploads); the CLI records the paths it was given
    keep_inputs: bool = False


class AnalyzeInput(BaseModel):
    """`rfcomp analyze`: one trace, one technology."""

    model_config = ConfigDict(frozen=True)

    trace: Path = Field(**_opt("TRACE", H_TRACE, "file"))
    tech: Tech = Field(**_opt("--tech", H_TECH, "choice"))
    antenna_gain: float = Field(**_opt("--antenna-gain", H_ANTENNA_GAIN))
    center: float | None = Field(None, **_opt("--center", H_CENTER))
    ndb: int | None = Field(None, **_opt("--ndb", H_NDB, "choice", choices=[6, 20, 26]))
    method: Method | None = Field(None, **_opt("--method", H_METHOD, "choice"))
    device_class: DeviceClass | None = Field(None, **_opt("--class", H_CLASS, "choice"))
    bw: float | None = Field(None, **_opt("--bw", H_BW))
    band: LteBand | None = Field(None, **_opt("--band", H_BAND, "choice"))  # type: ignore[valid-type]
    device: LteDevice | None = Field(None, **_opt("--device", H_DEVICE, "choice"))  # type: ignore[valid-type]
    channel: int | None = Field(None, **_opt("--channel", H_CHANNEL, "int"))
    eirp_above_30deg: float | None = Field(None, **_opt("--eirp-above-30deg", H_EIRP30))
    channel_low: float | None = Field(None, **_opt("--channel-low", H_CHANNEL_LOW))
    papr: float | None = Field(None, **_opt("--papr", H_PAPR))
    detector: Method | None = Field(None, **_opt("--detector", H_DETECTOR, "choice"))
    average_trace: Path | None = Field(None, **_opt("--average-trace", H_AVERAGE_TRACE, "file"))
    peak_trace: Path | None = Field(None, **_opt("--peak-trace", H_PEAK_TRACE, "file"))
    gnss_trace: Path | None = Field(None, **_opt("--gnss-trace", H_GNSS_TRACE, "file"))
    gnss_antenna_gain: float | None = Field(None, **_opt("--gnss-antenna-gain", H_GNSS_GAIN))
    gnss_offset: float | None = Field(None, **_opt("--gnss-offset", H_GNSS_OFFSET))
    rbw: float | None = Field(None, **_opt("--rbw", H_RBW))
    offset: float | None = Field(None, **_opt("--offset", H_OFFSET))
    offset_from: Path | None = Field(None, **_opt("--offset-from", H_OFFSET_FROM, "file"))
    offset_col: str | None = Field(None, **_opt("--offset-col", H_OFFSET_COL, "text"))
    units: str = Field("auto", **_opt("--units", H_UNITS, "text"))


def flag(model: type[BaseModel], name: str) -> str:
    return model.model_fields[name].json_schema_extra["flag"]  # type: ignore[index]


def help_text(model: type[BaseModel], name: str) -> str:
    return model.model_fields[name].description or ""


#: per technology: the tech-specific options (CLI flags; anything else given is an error),
#: the ones it requires, the groups it needs exactly one of, and the choices it allows
TECH_SPEC: dict[Tech, dict[str, Any]] = {
    Tech.halow: {
        "options": ("ndb", "method"),
        "generic": ("center",),
        "required": (),
        "one_of": (),
        "choices": {},
    },
    Tech.cbrs: {
        "options": ("device_class", "bw", "channel_low", "papr"),
        "generic": ("center",),
        "required": ("device_class", "bw"),
        "one_of": (("channel_low", "center"),),
        "choices": {
            "device_class": [c.value for c in CBRS_CLASSES],
            "bw": list(_LIMITS.fcc["cbrs"]["bwsMHz"]),
        },
    },
    Tech.wifi24: {
        "options": ("method", "channel", "detector", "average_trace", "peak_trace"),
        "generic": ("center",),
        "required": (),
        "one_of": (),
        "choices": {"channel": list(range(1, 14))},
    },
    Tech.unii: {
        "options": (
            "device_class",
            "bw",
            "channel",
            "eirp_above_30deg",
            "detector",
            "average_trace",
            "peak_trace",
        ),
        "generic": (),
        "required": ("device_class", "bw", "channel"),
        "one_of": (),
        "choices": {
            "device_class": [c.value for c in UNII_CLASSES],
            "bw": list(_LIMITS.function("uniiChecks")["channelPlan"]["widthsMHz"]),
        },
    },
    Tech.lte: {
        "options": (
            "band",
            "device",
            "bw",
            "channel_low",
            "papr",
            "gnss_trace",
            "gnss_antenna_gain",
            "gnss_offset",
        ),
        "generic": ("center",),
        "required": ("band", "device", "bw"),
        "one_of": (("channel_low", "center"),),
        "choices": {},
    },
}

#: options every technology takes (after the tech-specific ones)
COMMON_ANALYZE = ("rbw", "offset", "offset_from", "offset_col", "units")

#: tech -> CLI flags of its tech-specific options
TECH_OPTIONS: dict[Tech, tuple[str, ...]] = {
    t: tuple(flag(AnalyzeInput, n) for n in spec["options"]) for t, spec in TECH_SPEC.items()
}


class ColocImInput(BaseModel):
    """`rfcomp coloc im`."""

    model_config = ConfigDict(frozen=True)

    radios_file: Path = Field(**_opt("RADIOS_FILE", H_RADIOS, "file"))
    harmonics: int = Field(10, ge=2, le=10, **_opt("--harmonics", H_HARMONICS, "int"))
    im5: bool = Field(False, **_opt("--im5", H_IM5, "bool"))


class ColocMpeInput(BaseModel):
    """`rfcomp coloc mpe`."""

    model_config = ConfigDict(frozen=True)

    radios_file: Path = Field(**_opt("RADIOS_FILE", H_RADIOS, "file"))
    use: Use | None = Field(None, **_opt("--use", H_USE, "choice"))
    separation_cm: float | None = Field(None, **_opt("--separation-cm", H_SEPARATION))


class ColocPlanInput(BaseModel):
    """`rfcomp coloc plan`."""

    model_config = ConfigDict(frozen=True)

    radios_file: Path = Field(**_opt("RADIOS_FILE", H_RADIOS, "file"))
    use: Use | None = Field(None, **_opt("--use", H_USE, "choice"))
    separation_cm: float | None = Field(None, **_opt("--separation-cm", H_SEPARATION))
    antenna_spacing_cm: float | None = Field(None, **_opt("--antenna-spacing-cm", H_SPACING))
    mains: bool | None = Field(None, **_opt("--mains/--no-mains", H_MAINS, "tristate"))


COLOC_INPUTS: dict[str, type[BaseModel]] = {
    "im": ColocImInput,
    "mpe": ColocMpeInput,
    "plan": ColocPlanInput,
}


class ReportFormat(StrEnum):
    html = "html"
    pdf = "pdf"
    both = "both"


class ReportInput(BaseModel):
    """`rfcomp report`: a device report from runs already in the results root."""

    model_config = ConfigDict(frozen=True)

    dut: str = Field(**_opt("--dut", H_REPORT_DUT, "text"))
    since: str | None = Field(None, **_opt("--since", H_SINCE, "date"))
    until: str | None = Field(None, **_opt("--until", H_UNTIL, "date"))
    runs: tuple[str, ...] = Field((), **_opt("--run", H_RUN, "text"))
    latest_only: bool = Field(False, **_opt("--latest-only", H_LATEST_ONLY, "bool"))
    fmt: ReportFormat = Field(ReportFormat.html, **_opt("--format", H_FORMAT, "choice"))
    out: Path | None = None
    title: str | None = Field(None, **_opt("--title", H_TITLE, "text"))
    prepared_by: str | None = Field(None, **_opt("--prepared-by", H_PREPARED_BY, "text"))
