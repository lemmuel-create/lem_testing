"""Forms built from the api input models, and form data parsed back into them.

The analyze form for a tech shows the fields `TECH_SPEC` lists for it, with the CLI flag, help
text, choices and required marks taken from `AnalyzeInput`. Values are parsed the way the CLI
parses them and errors use the CLI's wording.
"""

from __future__ import annotations

import enum
import math
from dataclasses import dataclass, field
from typing import Any, get_args

from pydantic import BaseModel

from rfcomp.api.errors import InputError
from rfcomp.api.models import (
    COMMON_ANALYZE,
    TECH_SPEC,
    AnalyzeInput,
    ColocImInput,
    ColocMpeInput,
    ColocPlanInput,
    Tech,
)

#: file fields: the kind of upload each takes (see uploads.py)
FILE_KINDS = {
    "trace": "trace",
    "average_trace": "trace",
    "peak_trace": "trace",
    "gnss_trace": "trace",
    "offset_from": "vna",
    "radios_file": "radios",
}


@dataclass
class FormField:
    name: str
    flag: str
    help: str
    kind: str  # file | number | int | choice | text | bool | tristate
    required: bool = False
    one_of: str = ""  # "exactly one of --channel-low or --center"
    choices: list[str] = field(default_factory=list)
    default: str = ""  # shown as the "(default …)" placeholder; never pre-filled

    @property
    def label(self) -> str:
        return self.flag


def _base_type(model: type[BaseModel], name: str) -> Any:
    ann = model.model_fields[name].annotation
    args = [a for a in get_args(ann) if a is not type(None)]
    return args[0] if args else ann


def _field(model: type[BaseModel], name: str, **over: Any) -> FormField:
    f = model.model_fields[name]
    extra: dict[str, Any] = f.json_schema_extra  # type: ignore[assignment]
    kind = extra["kind"]
    choices: list[str] = [str(c) for c in extra.get("choices", [])]
    t = _base_type(model, name)
    if kind == "choice" and not choices and isinstance(t, type) and issubclass(t, enum.Enum):
        choices = [str(e.value) for e in t]
    default = ""
    if not f.is_required() and f.default not in (None, False, ""):
        d = f.default
        default = str(d.value if isinstance(d, enum.Enum) else d)
    ff = FormField(
        name=name,
        flag=extra["flag"],
        help=f.description or "",
        kind=kind,
        required=f.is_required(),
        choices=choices,
        default=default,
    )
    for k, v in over.items():
        setattr(ff, k, v)
    return ff


def analyze_fields(tech: Tech) -> list[FormField]:
    """The analyze form for one technology: exactly its CLI options."""
    spec = TECH_SPEC[tech]
    one_of = {n: g for g in spec["one_of"] for n in g}
    names = ["trace", "antenna_gain", *spec["generic"], *spec["options"], *COMMON_ANALYZE]
    out = []
    for n in names:
        over: dict[str, Any] = {}
        if n in spec["required"]:
            over["required"] = True
        if n in spec["choices"]:
            over["choices"] = [_num_text(c) for c in spec["choices"][n]]
            over["kind"] = "choice"
        if n in one_of:
            flags = [AnalyzeInput.model_fields[x].json_schema_extra["flag"] for x in one_of[n]]  # type: ignore[index]
            over["one_of"] = "exactly one of " + " or ".join(flags)
        out.append(_field(AnalyzeInput, n, **over))
    return out


COLOC_MODELS: dict[str, type[BaseModel]] = {
    "im": ColocImInput,
    "mpe": ColocMpeInput,
    "plan": ColocPlanInput,
}


def coloc_fields(cmd: str) -> list[FormField]:
    """The options of `rfcomp coloc <cmd>` other than the radio list (picked separately)."""
    model = COLOC_MODELS[cmd]
    return [_field(model, n) for n in model.model_fields if n != "radios_file"]


def _num_text(v: Any) -> str:
    return f"{v:g}" if isinstance(v, float) else str(v)


# ------------------------------------------------------------------------------------ parsing
def _parse(ff: FormField, model: type[BaseModel], raw: str) -> Any:
    t = _base_type(model, ff.name)
    hint = f"Invalid value for '{ff.flag}'"
    if isinstance(t, type) and issubclass(t, enum.Enum):
        allowed = [str(e.value) for e in t]
        if raw not in allowed:
            raise InputError(
                f"{hint}: {raw!r} is not one of {', '.join(repr(a) for a in allowed)}."
            )
        return t(raw)
    if t is bool:
        if raw in ("yes", "true", "on", "1"):
            return True
        if raw in ("no", "false", "off", "0"):
            return False
        raise InputError(f"{hint}: {raw!r} is not a valid boolean.")
    if t is int:
        try:
            return int(raw)
        except ValueError:
            raise InputError(f"{hint}: {raw!r} is not a valid integer.") from None
    if t is float:
        try:
            v = float(raw)
        except ValueError:
            raise InputError(f"{hint}: {raw!r} is not a valid float.") from None
        if math.isnan(v):
            raise InputError(f"{hint}: {raw!r} is not a valid float.")
        return v
    return raw


def parse_values(
    fields: list[FormField], model: type[BaseModel], form: dict[str, str]
) -> dict[str, Any]:
    """Form strings -> model values. Empty = not given; required fields must be given."""
    values: dict[str, Any] = {}
    for ff in fields:
        if ff.kind == "file":
            continue
        raw = (form.get(ff.name) or "").strip()
        if ff.kind == "bool":
            values[ff.name] = raw in ("on", "true", "yes", "1")
            continue
        if raw == "":
            # options a tech requires are checked by the service (the CLI's wording)
            if ff.required and model.model_fields[ff.name].is_required():
                raise InputError(f"Missing option '{ff.flag}'.")
            continue
        values[ff.name] = _parse(ff, model, raw)
    return values


def validate(model: type[BaseModel], values: dict[str, Any], fields: list[FormField]) -> Any:
    """Build the model; range errors read like the CLI's."""
    from pydantic import ValidationError

    try:
        return model(**values)
    except ValidationError as e:
        err = e.errors()[0]
        name = str(err["loc"][0]) if err["loc"] else ""
        ff = next((f for f in fields if f.name == name), None)
        flag_ = ff.flag if ff else name
        ctx = err.get("ctx") or {}
        if "ge" in ctx or "le" in ctx:
            lo = model.model_fields[name].metadata
            ge = next(
                (getattr(x, "ge", None) for x in lo if getattr(x, "ge", None) is not None), None
            )
            le = next(
                (getattr(x, "le", None) for x in lo if getattr(x, "le", None) is not None), None
            )
            raise InputError(
                f"Invalid value for '{flag_}': {values.get(name)} is not in the range "
                f"{ge}<=x<={le}."
            ) from None
        raise InputError(f"Invalid value for '{flag_}': {err['msg']}.") from None
