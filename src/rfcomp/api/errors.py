"""Errors raised by the service layer."""

from __future__ import annotations


class InputError(ValueError):
    """Bad input: the CLI prints `Error: <message>` and exits 2; the dashboard shows it with 400.

    `param_hint` names the option for errors the CLI reports as an invalid option value.
    """

    def __init__(self, message: str, *, param_hint: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.param_hint = param_hint
