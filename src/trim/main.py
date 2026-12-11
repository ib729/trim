"""Entry point shared by the launcher script and ``python -m trim``."""

from __future__ import annotations

import gettext
import sys
from pathlib import Path


def _install_translations() -> None:
    for candidate in (
        Path("/app/share/locale"),
        Path(__file__).resolve().parents[3] / "share" / "locale",
        Path("/usr/share/locale"),
    ):
        if candidate.is_dir():
            gettext.bindtextdomain("trim", str(candidate))
            break
    gettext.textdomain("trim")


def main(argv: list[str] | None = None) -> int:
    _install_translations()
    from .application import TrimApplication

    return TrimApplication().run(argv if argv is not None else sys.argv)
