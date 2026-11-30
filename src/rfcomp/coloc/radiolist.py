"""Radio list files for `rfcomp coloc`: one row per radio, as YAML or CSV.

Columns (YAML keys are the same):

  tech                halow | wifi24 | wifi5 | cbrs | lte | gnss
  band                LTE band (B2, B4, B5, B12, B13, B66, B71), required for lte; GNSS receive
                      bands (L1, L5 or L1+L5, default both); empty for the others
  freq_mhz, bw_mhz    channel centre and bandwidth (one the preset offers), or whole_band: yes
  whole_band          yes = the radio may use any channel in its band
  tx                  yes / no: transmits at the same time as the others (default yes; GNSS no)
  pwr_dbm, gain_dbi   conducted power and antenna gain (mpe, plan)
  duty_pct            time-averaged duty cycle, 0–100 (mpe, plan); not given = exposure N/A
  sar_wkg             measured SAR, W/kg (mpe, portable; optional)
  device_class        LTE: mobile | portable | fixed; CBRS: eud | catA | catB (plan)
  impl                module | own (plan)
  fcc_id, grant_gain_dbi, same_antenna_type, grant_exposure (mobile | portable)
                      the module grant (plan, impl = module)
  separation_cm       distance to people, cm (mpe, plan)
  antenna_spacing_cm  distance between the antennas, cm (plan)

Product-level values (`separation_cm`, `antenna_spacing_cm`) may be given on any row and must agree
across rows. A YAML file may instead give them at the top level, with `product`, `use` and `mains`;
CSV files take those from the command line.
"""

from __future__ import annotations

import csv
import io
import math
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict

from rfcomp.coloc.radios import Radio, techs
from rfcomp.limits import load as load_limits

TECHS = ("halow", "wifi24", "wifi5", "cbrs", "lte", "gnss")
LTE_CLASSES = ("mobile", "portable", "fixed")
CBRS_CLASSES = ("eud", "catA", "catB")
USES = ("mobile", "portable")
ROW_KEYS = (
    "tech",
    "band",
    "freq_mhz",
    "bw_mhz",
    "whole_band",
    "tx",
    "pwr_dbm",
    "gain_dbi",
    "duty_pct",
    "sar_wkg",
    "device_class",
    "impl",
    "fcc_id",
    "grant_gain_dbi",
    "same_antenna_type",
    "grant_exposure",
    "separation_cm",
    "antenna_spacing_cm",
)
PRODUCT_KEYS = ("product", "use", "separation_cm", "antenna_spacing_cm", "mains")
SHARED_KEYS = ("separation_cm", "antenna_spacing_cm")
FLOAT_KEYS = (
    "freq_mhz",
    "bw_mhz",
    "pwr_dbm",
    "gain_dbi",
    "duty_pct",
    "sar_wkg",
    "grant_gain_dbi",
    "separation_cm",
    "antenna_spacing_cm",
)
BOOL_KEYS = ("whole_band", "tx", "same_antenna_type", "mains")
TRUE = {"yes", "y", "true", "1", "on"}
FALSE = {"no", "n", "false", "0", "off"}

Need = Literal["im", "mpe", "plan"]


class RadioListError(ValueError):
    """A radio list that cannot be used (reported as bad input, exit 2)."""


class RadioRow(BaseModel):
    """One radio as given in the file (validated)."""

    model_config = ConfigDict(frozen=True)

    line: int  # CSV line or YAML list position (1-based), for messages
    tech: str
    band: str | None = None
    freq_mhz: float | None = None
    bw_mhz: float | None = None
    whole_band: bool = False
    tx: bool
    pwr_dbm: float | None = None
    gain_dbi: float | None = None
    duty_pct: float | None = None
    sar_wkg: float | None = None
    device_class: str | None = None
    impl: Literal["module", "own"] | None = None
    fcc_id: str = ""
    grant_gain_dbi: float | None = None
    same_antenna_type: bool | None = None
    grant_exposure: Literal["mobile", "portable"] | None = None

    @property
    def preset(self) -> str:
        """Key into rfcomp.coloc.radios.techs() (LTE bands are `lte<band>`)."""
        return f"lte{self.band}" if self.tech == "lte" else self.tech

    @property
    def receive_only(self) -> bool:
        return techs()[self.preset].tx is None

    @property
    def licensed(self) -> bool:
        return techs()[self.preset].licensed

    def to_radio(self) -> Radio:
        """The legacy RF.coloc radio row (plan fields kept as extras)."""
        t = techs()[self.preset]
        extra: dict[str, Any] = {}
        if self.tech == "gnss" and self.band:
            extra["rxBands"] = gnss_bands(self.band)
        if self.impl is not None:
            extra.update(
                impl=self.impl,
                fccId=self.fcc_id,
                grantGain=self.grant_gain_dbi,
                sameType=self.same_antenna_type,
                grantExp=self.grant_exposure,
                deviceClass=self.device_class,
            )
        return Radio(
            tech=self.preset,
            on=self.tx,
            fc=t.fc if self.receive_only or self.freq_mhz is None else self.freq_mhz,
            bw=t.bw if self.receive_only or self.bw_mhz is None else self.bw_mhz,
            whole=self.whole_band,
            pwr=self.pwr_dbm,
            gain=self.gain_dbi,
            duty=self.duty_pct,
            sar=self.sar_wkg,
            **extra,
        )


class RadioList(BaseModel):
    """A product's radios plus the product-level values the file gives (None = not given)."""

    model_config = ConfigDict(frozen=True)

    source: str
    rows: list[RadioRow]
    product: str | None = None
    use: Literal["mobile", "portable"] | None = None
    separation_cm: float | None = None
    antenna_spacing_cm: float | None = None
    mains: bool | None = None

    def radios(self) -> list[Radio]:
        return [r.to_radio() for r in self.rows]


def gnss_bands(spec: str) -> list[str]:
    """GNSS receive band names from 'L1', 'L5' or 'L1+L5'."""
    known = list(load_limits().fcc["gnss"]["bands"])
    names = [s.strip() for s in spec.replace(",", "+").split("+") if s.strip()]
    bad = [n for n in names if n not in known]
    if not names or bad:
        raise RadioListError(f"GNSS band must be {', '.join(known)} or {'+'.join(known)}")
    return names


def _bool(v: Any, key: str, where: str) -> bool | None:
    if v is None or isinstance(v, bool):
        return v
    s = str(v).strip().lower()
    if s == "":
        return None
    if s in TRUE:
        return True
    if s in FALSE:
        return False
    raise RadioListError(f"{where}: {key} must be yes or no, got {v!r}")


def _float(v: Any, key: str, where: str) -> float | None:
    if v is None or (isinstance(v, str) and not v.strip()):
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        raise RadioListError(f"{where}: {key} must be a number, got {v!r}") from None
    if not math.isfinite(x):
        raise RadioListError(f"{where}: {key} must be finite, got {v!r}")
    return x


def _text(v: Any) -> str | None:
    if v is None:
        return None
    s = str(v).strip()
    return s or None


def _clean(raw: dict[str, Any], where: str, allowed: tuple[str, ...]) -> dict[str, Any]:
    unknown = [k for k in raw if k not in allowed]
    if unknown:
        raise RadioListError(
            f"{where}: unknown column(s) {', '.join(map(str, unknown))} "
            f"(expected some of: {', '.join(allowed)})"
        )
    out: dict[str, Any] = {}
    for k, v in raw.items():
        if k in FLOAT_KEYS:
            out[k] = _float(v, k, where)
        elif k in BOOL_KEYS:
            out[k] = _bool(v, k, where)
        else:
            out[k] = _text(v)
    return out


def _row(n: int, where: str, d: dict[str, Any]) -> RadioRow:
    tech = (d.get("tech") or "").strip()
    if tech not in TECHS:
        raise RadioListError(f"{where}: tech must be one of {', '.join(TECHS)}, got {tech!r}")
    band = d.get("band")
    lte_bands = load_limits().fcc["lte"]["bands"]
    if tech == "lte":
        if band is None:
            raise RadioListError(f"{where}: lte needs band ({', '.join(lte_bands)})")
        band = band.upper()
        if band not in lte_bands:
            raise RadioListError(f"{where}: band must be one of {', '.join(lte_bands)}, got {band}")
    elif tech == "gnss":
        if band is not None:
            try:
                band = "+".join(gnss_bands(band))
            except RadioListError as e:
                raise RadioListError(f"{where}: {e}") from None
    elif band is not None:
        raise RadioListError(f"{where}: band applies only to lte and gnss rows")
    rx_only = tech == "gnss"
    tx = d.get("tx")
    if rx_only:
        given = [
            k
            for k in ("freq_mhz", "bw_mhz", "whole_band", "pwr_dbm", "gain_dbi", "duty_pct")
            if d.get(k) not in (None, False)
        ]
        if tx or given:
            raise RadioListError(
                f"{where}: GNSS is receive-only; leave tx, {', '.join(given) or 'freq_mhz'} empty "
                "(band selects L1 / L5)"
            )
        tx = False
    elif tx is None:
        tx = True
    row = RadioRow(
        line=n,
        tech=tech,
        band=band,
        freq_mhz=d.get("freq_mhz"),
        bw_mhz=d.get("bw_mhz"),
        whole_band=bool(d.get("whole_band")),
        tx=tx,
        pwr_dbm=d.get("pwr_dbm"),
        gain_dbi=d.get("gain_dbi"),
        duty_pct=d.get("duty_pct"),
        sar_wkg=d.get("sar_wkg"),
        device_class=d.get("device_class"),
        impl=_choice(d.get("impl"), ("module", "own"), "impl", where),
        fcc_id=d.get("fcc_id") or "",
        grant_gain_dbi=d.get("grant_gain_dbi"),
        same_antenna_type=d.get("same_antenna_type"),
        grant_exposure=_choice(d.get("grant_exposure"), USES, "grant_exposure", where),
    )
    if not rx_only:
        t = techs()[row.preset]
        if row.whole_band:
            if row.freq_mhz is not None:
                raise RadioListError(f"{where}: give freq_mhz or whole_band, not both")
        elif row.freq_mhz is None or row.bw_mhz is None:
            raise RadioListError(f"{where}: give freq_mhz and bw_mhz (or whole_band: yes)")
        if row.bw_mhz is not None:
            if row.bw_mhz not in t.bws:
                ws = ", ".join(f"{w:g}" for w in t.bws)
                raise RadioListError(f"{where}: bw_mhz for {t.label} must be one of {ws}")
    if row.duty_pct is not None and not 0 <= row.duty_pct <= 100:
        raise RadioListError(f"{where}: duty_pct must be 0–100, got {row.duty_pct:g}")
    if row.sar_wkg is not None and row.sar_wkg < 0:
        raise RadioListError(f"{where}: sar_wkg must be ≥ 0")
    if row.device_class is not None:
        allowed = LTE_CLASSES if tech == "lte" else CBRS_CLASSES if tech == "cbrs" else ()
        if not allowed:
            raise RadioListError(f"{where}: device_class applies only to lte and cbrs rows")
        if row.device_class not in allowed:
            raise RadioListError(f"{where}: device_class for {tech} must be {' | '.join(allowed)}")
    return row


def _choice(v: str | None, allowed: tuple[str, ...], key: str, where: str) -> Any:
    if v is None:
        return None
    if v not in allowed:
        raise RadioListError(f"{where}: {key} must be {' | '.join(allowed)}, got {v!r}")
    return v


def _shared(rows: list[tuple[str, dict[str, Any]]], key: str) -> float | None:
    vals = {(where, d[key]) for where, d in rows if d.get(key) is not None}
    distinct = {v for _, v in vals}
    if len(distinct) > 1:
        raise RadioListError(
            f"{key} differs between rows ({', '.join(f'{v:g}' for v in sorted(distinct))}); "
            "the analysis uses one value for the product"
        )
    return distinct.pop() if distinct else None


def parse_text(text: str, source: str, fmt: Literal["csv", "yaml"]) -> RadioList:
    """Parse a radio list (CSV with a header row, or YAML with a `radios:` list)."""
    top: dict[str, Any] = {}
    raw_rows: list[tuple[str, dict[str, Any]]] = []
    if fmt == "yaml":
        try:
            doc = yaml.safe_load(text)
        except yaml.YAMLError as e:
            raise RadioListError(f"{source}: not valid YAML ({e})") from None
        if isinstance(doc, list):
            doc = {"radios": doc}
        if not isinstance(doc, dict) or not isinstance(doc.get("radios"), list):
            raise RadioListError(f"{source}: expected a mapping with a `radios:` list")
        top = _clean(
            {k: v for k, v in doc.items() if k != "radios"}, f"{source} (top level)", PRODUCT_KEYS
        )
        for i, item in enumerate(doc["radios"], 1):
            where = f"{source}: radio {i}"
            if not isinstance(item, dict):
                raise RadioListError(f"{where}: expected a mapping")
            raw_rows.append((where, _clean(item, where, ROW_KEYS)))
    else:
        lines = [ln for ln in text.splitlines() if ln.strip() and not ln.lstrip().startswith("#")]
        reader = csv.DictReader(io.StringIO("\n".join(lines)))
        if not reader.fieldnames:
            raise RadioListError(f"{source}: empty file")
        reader.fieldnames = [f.strip() for f in reader.fieldnames]
        for i, rec in enumerate(reader, 2):
            where = f"{source}: row {i - 1}"
            if None in rec:
                raise RadioListError(f"{where}: more cells than header columns")
            raw_rows.append((where, _clean(rec, where, ROW_KEYS)))
    if not raw_rows:
        raise RadioListError(f"{source}: no radios")
    rows = [_row(i, where, d) for i, (where, d) in enumerate(raw_rows, 1)]
    shared: dict[str, float | None] = {}
    for key in SHARED_KEYS:
        v_rows = _shared(raw_rows, key)
        v_top = top.get(key)
        if v_rows is not None and v_top is not None and v_rows != v_top:
            raise RadioListError(
                f"{source}: {key} is {v_top:g} at the top level but {v_rows:g} in rows"
            )
        shared[key] = v_top if v_top is not None else v_rows
    return RadioList(
        source=source,
        rows=rows,
        product=top.get("product"),
        use=_choice(top.get("use"), USES, "use", source),
        separation_cm=shared["separation_cm"],
        antenna_spacing_cm=shared["antenna_spacing_cm"],
        mains=top.get("mains"),
    )


def load_file(path: Path) -> RadioList:
    fmt: Literal["csv", "yaml"] = "csv" if path.suffix.lower() in (".csv", ".txt") else "yaml"
    return parse_text(path.read_text(encoding="utf-8-sig"), str(path), fmt)


def require(rl: RadioList, need: Need) -> None:
    """Check the inputs each analysis needs are present (never defaulted)."""
    missing: list[str] = []
    for r in rl.rows:
        where = f"{rl.source}: radio {r.line} ({r.tech}{' ' + r.band if r.band else ''})"
        if r.receive_only:
            continue
        if need == "mpe" and r.tx:
            missing += [f"{where}: {k}" for k in ("pwr_dbm", "gain_dbi") if getattr(r, k) is None]
        if need == "plan":
            keys = ("pwr_dbm", "gain_dbi", "impl")
            missing += [f"{where}: {k}" for k in keys if getattr(r, k) is None]
            if r.licensed and r.device_class is None:
                allowed = LTE_CLASSES if r.tech == "lte" else CBRS_CLASSES
                missing.append(f"{where}: device_class ({' | '.join(allowed)})")
            if r.tech == "cbrs" and r.bw_mhz is None:
                missing.append(f"{where}: bw_mhz (the CBRS EIRP limit scales with it)")
            if r.impl == "module":
                missing += [
                    f"{where}: {k}"
                    for k in ("grant_gain_dbi", "same_antenna_type", "grant_exposure")
                    if getattr(r, k) is None
                ]
    if need == "plan" and not any(not r.receive_only for r in rl.rows):
        missing.append(f"{rl.source}: at least one transmitting radio")
    if missing:
        raise RadioListError("missing input(s):\n  " + "\n  ".join(missing))
